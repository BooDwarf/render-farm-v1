# Plano Arquitetural v2 — Recuperação de Pedidos, Contas Opcionais e Créditos

**Projeto:** `render-farm-v1` (RenderFarm Cycles)
**Base:** Pós-PR #7 (Hardening C1–C8, M1–M12, Provedores Neutros, Frontend V3)
**Objetivo:** Eliminar qualquer risco de perda de acesso a pedidos pagos, oferecer histórico permanente via conta opcional pós-entrega, introduzir carteira de créditos com livro-razão auditável e concluir os ajustes pendentes da V3 + ergonomia local.

---

## 1. Princípios de Produto e Segurança Inegociáveis

1. **Zero atrito na primeira venda:** o fluxo convidado (sem login) continua completo — enviar `.blend` → diagnóstico → prévias + preço fechado → Pix → download `.zip`.
2. **Conta como convite pós-valor:** após concluir e entregar o `.zip` (ou a qualquer momento pelo header), o cliente pode criar/entrar na conta apenas confirmando o e-mail com código de 6 dígitos (OTP), sem senha.
3. **Recuperação em 3 camadas:** fechar a aba nunca pode significar perder o pedido:
   - Camada 1: lista persistente de pedidos recentes no `localStorage` do navegador (com botão "Esquecer neste dispositivo" e purga automática de expirados).
   - Camada 2: e-mails transacionais automáticos (pagamento confirmado, render concluído, pausa por teto / falha com estorno).
   - Camada 3: recuperação por e-mail dentro do modal "Retomar pedido" (envia link seguro de acesso aos pedidos ativos daquele e-mail).
4. **Isolamento do worker intocado:** `backend/worker/` continua 100% isolado (teste AST verde), sem importar `app.*`, SQLAlchemy ou credenciais.
5. **Overdraft = 0 e saldo nunca negativo:** valores financeiros em centavos inteiros (`BIGINT`), livro-razão append-only, lock `SELECT ... FOR UPDATE` e `CHECK (credit_balance_centavos >= 0)` no PostgreSQL.
6. **Retenção de arquivos vs. Histórico:** arquivos `.blend` e `.zip` continuam expirando em 24h após conclusão (custo de storage próximo de zero); metadados do pedido no histórico da conta permanecem permanentemente.

---

## 2. Arquitetura por Frente

### Frente A — Recuperação de Pedidos, EmailProvider, Polimento V3 e Dev UX

#### A.1 `EmailProvider` plugável (`backend/app/providers/email/`)
- Interface `EmailProvider` com `send_email(to_email, subject, html_body, text_body)`.
- Implementações:
  - `DevEmailProvider` (`EMAIL_PROVIDER=dev`): grava e-mails em memória/disco local (`storage/.dev_emails.jsonl`) e imprime o link/código OTP no terminal do `uvicorn`. Em `APP_ENV=development`, expor rota dev-only `GET /api/v1/dev/emails` para inspecionar e-mails disparados sem configurar SMTP.
  - `ResendEmailProvider` (`EMAIL_PROVIDER=resend`): envia via API HTTPS da Resend (`RESEND_API_KEY`, `EMAIL_FROM`).
  - `SMTPEmailProvider` (`EMAIL_PROVIDER=smtp`): suporte opcional via SMTP padrão.
- **Segurança (`validate_runtime_security`):** em `production`/`staging`, recusar subir com `EMAIL_PROVIDER=dev`.
- **Disparos automáticos (best-effort com retry leve, nunca travam a transação do DB):**
  - Job pago (`PAID` / início do render): link seguro de acompanhamento + aviso de retenção de 24h.
  - Job concluído (`DONE`): link seguro de download + horário exato de expiração + convite para criar conta e guardar histórico.
  - `PAUSED_BUDGET_CAP`: link para `.zip` parcial + informação de estorno (se aplicável).
  - `FAILED` após pagamento: aviso transparente + confirmação de estorno automático.

#### A.2 Recuperação segura sem vazar token em logs
- Nova tabela `recovery_tokens` (`id`, `token_hash` SHA-256 único, `email`, `job_id` nullable, `expires_at` 15 min, `used_at`, `created_at`).
- Rota `POST /api/v1/recovery/request-email` (`{ email, turnstile_token? }`):
  - Rate limit rígido: 3 requisições / 15 min por IP e por e-mail.
  - Busca jobs não expirados (`expires_at > NOW()`) do e-mail (ordenados por mais recente, limite 10).
  - Se existirem, gera `recovery_token` de uso único (15 min) e envia por e-mail.
  - **Anti-enumeração:** sempre responde `200 OK` com mensagem genérica `"Se houver pedidos ativos para este e-mail, enviamos um link de acesso."`.
- Rota `POST /api/v1/recovery/exchange` (`{ code }`):
  - Consome atomicamente (`UPDATE ... WHERE token_hash = :h AND used_at IS NULL AND expires_at > NOW()`).
  - Retorna lista de pedidos ativos com novos/atuais tokens de acesso para o frontend salvar localmente e abrir o pedido mais recente (ou lista de escolha).
- **Link compartilhável ("Copiar link do pedido"):**
  - Formato `https://<host>/jobs/<job_id>#token=<access_token>` (fragmento `#` nunca é enviado ao servidor nem a logs/Referer).
  - Aceitar tanto `#token=` quanto `?token=` (retrocompatibilidade) na leitura do `JobPage.tsx`, removendo ambos imediatamente via `window.history.replaceState`.

#### A.3 Modal "Retomar pedido" redesenhado + `localStorage`
- Persistir pedidos recentes em `localStorage` (`rf_recent_jobs`, máximo 10 entradas, removendo automaticamente itens expirados): `{ jobId, filename, status, createdAt, expiresAt, accessToken }`.
- O modal **Retomar pedido** exibe 3 blocos limpos na estética V3:
  1. **Neste navegador:** cards clicáveis dos pedidos recentes (nome do arquivo truncado, ID curto, status, tempo restante até expirar) + ação discreta "Limpar lista deste dispositivo".
  2. **Receber por e-mail:** campo de e-mail para receber o link de acesso aos pedidos ativos (resolve 100% o caso de aba fechada / troca de celular↔PC).
  3. **Colar link do pedido (avançado / recolhível):** input com `autoComplete="off"`, `name="rf_manual_link_paste"`, `spellCheck={false}` (elimina o dropdown do Chrome com URLs velhas) e texto explícito: *"Links ficam válidos por 24 h após a conclusão do render."*
- Copy explícita na Etapa 1 (`Seu e-mail`): *"Usamos seu e-mail para enviar o link de acompanhamento e avisar quando os quadros ficarem prontos."*

#### A.4 Polimento V3, Segurança HTTP e Atalho Local
- `backend/worker/watermark.py`: reposicionar o selo `PRÉVIA` do canto inferior direito para o **centro inferior** (sem colidir com os cantos em L do `.preview_frame` da V3).
- Frontend V3 Modal **Preços**: garantir que exibe o piso calibrado de **R$ 4,90** e valores coerentes com o backend (remover qualquer menção estática a R$ 14,90 ou R$ 15,00).
- **Security Headers Middleware** (`backend/app/core/security_headers.py`): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Strict-Transport-Security` em produção.
- **Atalho Windows 1 clique:** criar `scripts/dev_up.ps1` e `iniciar_local.bat` na raiz de `C:\render-farm-v1` que validam `.venv`, rodam `alembic upgrade head`, sobem backend + frontend em janelas limpas (ou jobs gerenciados) e abrem `http://localhost:5173` automaticamente.

---

### Frente B — Contas Opcionais (Passwordless OTP) e Histórico de Pedidos

#### B.1 Schema de Banco (Alembic)
- `users`:
  - `id` (UUID PK)
  - `email` (VARCHAR UNIQUE NOT NULL, sempre normalizado em `lower().strip()`)
  - `credit_balance_centavos` (`BIGINT NOT NULL DEFAULT 0`, `CHECK (credit_balance_centavos >= 0)`)
  - `created_at`, `updated_at`, `last_login_at`
- `auth_otp_codes`:
  - `id` (UUID PK), `email` (indexed), `code_hash` (`HMAC-SHA256`), `attempts` (INT DEFAULT 0), `max_attempts` (INT DEFAULT 5), `expires_at` (10 min), `used_at`, `created_at`
- `user_sessions`:
  - `id` (UUID PK), `user_id` (FK `users.id` ON DELETE CASCADE), `session_token_hash` (SHA-256 UNIQUE), `user_agent`, `ip_prefix`, `expires_at` (30 dias), `revoked_at`, `created_at`
- Alteração em `jobs`:
  - `user_id` (UUID nullable FK `users.id`, indexed)
  - `payment_method` (VARCHAR nullable: `pix_direct` | `credits`)

#### B.2 Autenticação Passwordless + Proteção CSRF
- `POST /api/v1/auth/request-otp` (`{ email, turnstile_token? }`):
  - Gera código CSPRNG de 6 dígitos (`secrets.randbelow(1_000_000)`), grava `HMAC-SHA256(SECRET_KEY, f"{email}:{code}")`, invalida OTPs anteriores não usados do mesmo e-mail, envia via `EmailProvider`.
  - Rate limit: 3/15min por IP e por e-mail. Resposta genérica `200 OK`.
- `POST /api/v1/auth/verify-otp` (`{ email, code, claim_jobs?: [{ job_id, access_token }] }`):
  - Valida com `hmac.compare_digest`, incrementa `attempts` em erro (queima ao chegar em 5), consome atomicamente em sucesso.
  - Cria `users` se não existir (get-or-create atômico).
  - Cria nova `user_sessions` (anti-session-fixation) e define cookie `rf_session` (`HttpOnly=True`, `SameSite="lax"`, `Secure=(app_env != "development")`, `Path="/"`).
  - **Claim seguro automático:** vincula `jobs` onde `user_id IS NULL AND lower(email) = lower(user.email)` E qualquer item em `claim_jobs` cujo `access_token` passe na validação SHA-256.
- `POST /api/v1/auth/logout`: revoga sessão no DB e limpa cookie.
- `GET /api/v1/auth/me`: retorna `{ id, email, credit_balance_centavos }` ou `401`.
- **CSRF Guard + CORS estrito:**
  - `allow_credentials=True` exige origens explícitas em `CORS_ORIGINS` (proibir `*` no `validate_runtime_security()`).
  - Middleware/dependência valida cabeçalho `Origin` (ou `Referer`) contra `CORS_ORIGINS` em toda requisição mutante (`POST`, `PUT`, `PATCH`, `DELETE`) autenticada por cookie.

#### B.3 UX de Conta Opcional e Histórico ("Meus pedidos")
- **Card pós-entrega na Tela 5b (Concluído):** se o usuário não estiver logado, exibir painel discreto abaixo do card de download:
  - *"Guarde seu histórico e ganhe agilidade nos próximos renders — crie sua conta sem senha usando o e-mail deste pedido (`voce@estudio.com.br`)."*
  - Botão *"Criar conta com 1 código no e-mail"* (já envia OTP direto pro e-mail do job e abre input de 6 dígitos inline).
- **Header V3:**
  - Deslogado: `Retomar pedido` | `Entrar` | `Novo envio`
  - Logado: `Meus pedidos` | Pill discreta de saldo (`R$ 0,00`) | Menu da conta (`e-mail` / `Sair`) | `Novo envio`
- **Página `/conta/pedidos` (Meus pedidos):**
  - Tabela/lista na estética V3 (fundo claro, divisores 1px) com todos os jobs da conta: arquivo, data, quadros, valor pago, forma (`Pix` ou `Créditos`), status e ação contextual:
    - Se `DONE` e não expirado: botão **"Baixar .zip"** + badge *"Disponível por Xh"*.
    - Se `EXPIRED` (após 24h): status **"Concluído (arquivos removidos após 24h)"** — histórico preservado.
    - Se ativo (`RENDERING`, `AWAITING_PAYMENT`, etc.): botão **"Abrir pedido"**.
- **Acesso autenticado a jobs:** `GET /api/v1/jobs/{id}` (e demais rotas de leitura/ação do job) aceita **OU** `X-Job-Token` válido **OU** cookie `rf_session` cujo `user_id == job.user_id`. Assim, usuário logado nunca mais precisa de token na URL para ver seus pedidos!

---

### Frente C — Sistema de Créditos com Livro-Razão Imutável

#### C.1 Schema de Banco (Alembic)
- `credit_ledger_entries` (append-only — nunca dar `UPDATE` ou `DELETE`):
  - `id` (UUID PK)
  - `user_id` (FK `users.id`, indexed)
  - `entry_type` (ENUM/VARCHAR): `TOPUP_PIX`, `TOPUP_CARD`, `JOB_HOLD`, `JOB_REFUND`, `JOB_PARTIAL_REFUND`, `CHARGEBACK_REVERSAL`, `ADMIN_ADJUSTMENT`
  - `amount_centavos` (`BIGINT NOT NULL`, positivo para crédito, negativo para débito, `CHECK (amount_centavos != 0)`)
  - `balance_after_centavos` (`BIGINT NOT NULL`)
  - `job_id` (UUID nullable FK `jobs.id`)
  - `topup_id` (UUID nullable FK `credit_topups.id`)
  - `idempotency_key` (VARCHAR UNIQUE NOT NULL)
  - `description` (TEXT)
  - `created_at` (TIMESTAMPTZ NOT NULL)
  - Índices únicos parciais:
    - `UNIQUE (job_id) WHERE entry_type = 'JOB_HOLD'` (impede cobrança dupla do mesmo job)
    - `UNIQUE (job_id) WHERE entry_type IN ('JOB_REFUND', 'JOB_PARTIAL_REFUND')` (impede estorno duplo)
- `credit_topups`:
  - `id` (UUID PK), `user_id` (FK `users.id`), `amount_centavos` (`BIGINT NOT NULL`, `CHECK (amount_centavos >= 1000)` — mínimo R$ 10,00), `gateway` (`mock` | `mercadopago`), `payment_method` (`pix` | `card`), `external_payment_id` (UNIQUE nullable), `status` (`PENDING` | `PAID` | `EXPIRED` | `REFUNDED` | `FAILED`), `qr_code`, `qr_code_base64`, `expires_at`, `idempotency_key` (UNIQUE), `created_at`, `paid_at`.

#### C.2 Regras Financeiras e Concorrência (`credit_service.py`)
- Toda movimentação de saldo roda dentro de uma única transação SQL:
  1. `SELECT * FROM users WHERE id = :uid FOR UPDATE` (serializa concorrência por conta).
  2. Verifica idempotência (`idempotency_key`): se já existe lançamento, retorna o existente sem duplicar.
  3. Calcula `new_balance = user.credit_balance_centavos + amount_centavos`. Se `< 0` (exceto `CHARGEBACK_REVERSAL` administrativo), lança `InsufficientCreditsError` (`409` / `402`).
  4. Insere em `credit_ledger_entries` e atualiza `users.credit_balance_centavos = new_balance` (garantido pelo `CHECK >= 0` no DB).
- **Pagamento de Job com Créditos (`POST /api/v1/jobs/{id}/pay-with-credits`):**
  - Requer sessão autenticada (`rf_session`) e ownership do job (`job.user_id == user.id`, ou reivindicação atômica se `job.user_id IS NULL` e `access_token`/e-mail válido).
  - Usa `claim_transition` atômico `AWAITING_PAYMENT -> PAID` + grava `payment_method = "credits"` + lança `JOB_HOLD` (`-quoted_price_centavos`) **na mesma transação** antes de despachar o render!
  - Se o despacho para o worker falhar depois do commit, o job permanece em `PAID` para o `reconcile_service.py` reenviar ou estornar.
- **Estorno automático no `reconcile_service.py` e falhas:**
  - Se `job.payment_method == "credits"`:
    - Falha total sem entrega (`FAILED` / `EXPIRED`): lança `JOB_REFUND` (`+quoted_price_centavos`) no livro-razão (idempotente) — **não** chama `payment_gateway.refund_payment`.
    - `PAUSED_BUDGET_CAP` com entrega parcial: se `rendered_frames == 0`, estorno integral (`JOB_REFUND`); se `0 < rendered_frames < total_frames`, estorno proporcional aos quadros não entregues (`JOB_PARTIAL_REFUND`), mantendo o `.zip` parcial disponível.
  - Se `job.payment_method == "pix_direct"`: mantém o fluxo existente de estorno via gateway.
- **Recarga de Créditos via Pix (`POST /api/v1/credits/topups/pix`):**
  - Pacotes sugeridos: **R$ 20**, **R$ 50**, **R$ 100** ou valor livre (R$ 10 a R$ 2.000).
  - Reutiliza `MercadoPagoPixGateway` / `MockPixGateway` (com rota dev-only `mock-approve` para testar recarga instantaneamente no local!).
  - Webhook do Mercado Pago + `reconcile_service.py` reconhecem tanto `payments` (Pix direto de job) quanto `credit_topups` (recarga de créditos), creditando com idempotência transacional.
- **Preparação para Cartão (Fase 2 segura):**
  - Feature flag `ENABLE_CARD_PAYMENTS=false` em `config.py`.
  - Interface pronta para checkout hospedado (PCI SAQ-A, nunca receber número de cartão na API) + tipo `CHARGEBACK_REVERSAL` já modelado no livro-razão. UI exibe cartão apenas quando a flag estiver `true` (sem cards de "em breve").

#### C.3 UX de Créditos na V3
- **Tela 3 (Prévias e Orçamento):**
  - Se deslogado: mantém exatamente o card grafite atual (**"Aprovar e pagar com Pix"**).
  - Se logado com saldo suficiente: botão primário **"Pagar com créditos (R$ X,XX)"** + subtítulo *"Seu saldo atual: R$ Y,YY (restará R$ Z,ZZ)"* + link secundário *"Ou pagar este pedido via Pix avulso"*.
  - Se logado com saldo insuficiente: botão primário **"Aprovar e pagar com Pix"** + ação secundária **"Recarregar créditos"** (abre modal/página de recarga).
- **Página `/conta/creditos`:**
  - Card grafite `.quote` com saldo atual em destaque (`44px`), botões de recarga rápida via Pix (R$ 20 / R$ 50 / R$ 100 / Outro valor) e tabela limpa de **Extrato do livro-razão** (data, tipo, pedido relacionado, valor `+`/`-`, saldo após).

---

## 3. Verificação Obrigatória de Qualidade (em cada PR)

- Backend: `ruff check app worker alembic tests scripts` e `pytest tests -q` (100% verde, incluindo teste AST de isolamento do worker e testes de concorrência/segurança).
- Frontend: `npx tsc --noEmit` e `npm run build` (0 erros).
- Validação E2E real no navegador (`http://localhost:5173`) com `animacao_teste_15f.blend` na RTX 4050 local (incluindo confirmar que M8 `Content-Length` no PUT está 100% funcional no upload real).