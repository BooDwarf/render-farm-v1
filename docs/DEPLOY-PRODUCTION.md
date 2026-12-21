# Deploy de produção — render-farm-v1

## Resumo operacional

A API roda em um container com **um processo Uvicorn**. Escala horizontal é responsabilidade da plataforma (Fly.io, Render ou Kubernetes). Antes de liberar tráfego, execute migrações, o preflight e um render de ponta a ponta.

```bash
docker build -t renderfarm-api backend/
docker run --rm --env-file backend/.env renderfarm-api python -m scripts.preflight_check --live
docker run --rm --env-file backend/.env renderfarm-api alembic upgrade head
docker run --rm -p 8000:8000 --env-file backend/.env renderfarm-api
```

> O contexto do build é `backend/`. Não use `docker build -f backend/Dockerfile .`; os caminhos de COPY e `.dockerignore` foram escritos para esse contexto.

## 1. Variáveis de ambiente

### Obrigatórias em produção

| Grupo | Variável | Valor/observação |
|---|---|---|
| Aplicação | `APP_ENV` | `production` |
| Aplicação | `APP_DEBUG` | `false` |
| URLs | `APP_BASE_URL` | URL HTTPS pública da API |
| URLs | `FRONTEND_BASE_URL` | URL HTTPS pública do frontend |
| CORS | `CORS_ORIGINS` | Origens explícitas separadas por vírgula; nunca `*` |
| Banco | `DATABASE_URL` | URL do Neon (normalizada para asyncpg) |
| Segurança | `SECRET_KEY` | Aleatória, mínimo 32 caracteres |
| Segurança | `INTERNAL_CLEANUP_TOKEN` | Aleatório, mínimo 24 caracteres |
| Segurança | `ADMIN_EMAILS` | Lista de admins; vazio bloqueia todas as rotas admin |
| Proxy | `TRUST_PROXY_HEADERS` | `true` apenas atrás de proxy conhecido |
| Proxy | `TRUSTED_PROXY_IPS` | IPs dos proxies que fornecem `X-Forwarded-For` |
| Turnstile | `TURNSTILE_SECRET_KEY` | Chave secreta do widget de produção |
| Storage | `STORAGE_PROVIDER` | `r2` |
| Storage | `R2_ACCOUNT_ID` | ID da conta Cloudflare (ou `R2_ENDPOINT_URL`) |
| Storage | `R2_ACCESS_KEY_ID` | Chave S3 do R2 |
| Storage | `R2_SECRET_ACCESS_KEY` | Segredo S3 do R2 |
| Storage | `R2_BUCKET_NAME` | Bucket de produção |
| Render | `RENDER_PROVIDER` | `modal` |
| Inspeção | `INSPECTION_PROVIDER` | `modal` |
| Modal | `MODAL_APP_NAME` | Padrão: `render-farm-cycles-worker` |
| Modal | `MODAL_GPU_TYPE` | `L4` ou `L40S` |
| Pagamento | `PAYMENT_GATEWAY` | `mercadopago` |
| Pagamento | `MERCADOPAGO_ACCESS_TOKEN` | Token de produção |
| Pagamento | `MERCADOPAGO_WEBHOOK_SECRET` | Segredo de assinatura |
| E-mail | `EMAIL_PROVIDER` | `resend` |
| E-mail | `RESEND_API_KEY` | Chave de produção |
| E-mail | `EMAIL_FROM` | Remetente em domínio verificado |

### Ajustes recomendados

| Variável | Padrão | Observação |
|---|---:|---|
| `PRESIGNED_URL_EXPIRES_SECONDS` | 3600 | Deve cobrir o maior render + folga |
| `MODAL_FUNCTION_TIMEOUT_SECONDS` | 3600 | Deve ser menor que o TTL das URLs assinadas |
| `MODAL_BLENDER_SHA256` | vazio | Recomenda-se fixar para verificar o binário |
| `RENDER_STRICT_GPU` | automático | `true` para falha rápida em GPU remota |
| `RATE_LIMIT_ENABLED` | automático | `true` em produção |

`validate_runtime_security()` bloqueia startup com segredos padrão, storage/render/pagamento/e-mail de dev, CORS aberto, rate limit desligado ou URL localhost.

### Frontend

```dotenv
VITE_API_BASE_URL=https://api.exemplo.com
VITE_ENABLE_DEV_MOCK_PAY=false
VITE_TURNSTILE_SITE_KEY=<site-key-de-producao>
```

A site key é embutida no bundle durante o build. A secret key existe apenas na API.

## 2. Neon PostgreSQL

1. Crie o projeto e o banco de produção.
2. Use a connection string com SSL; `postgres://` e `sslmode=require` são normalizados automaticamente.
3. Execute as migrações uma vez por release, antes de subir a nova imagem:

```bash
alembic upgrade head
python -m scripts.preflight_check --only db
```

Não execute migrações em paralelo em todas as réplicas; use um release command ou job único.

## 3. Cloudflare R2

1. Crie um bucket privado.
2. Crie credenciais S3 limitadas a esse bucket.
3. Configure `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` e `R2_BUCKET_NAME`.
4. Aplique CORS ao bucket para o upload direto do navegador:

```json
[
  {
    "AllowedOrigins": ["https://app.exemplo.com"],
    "AllowedMethods": ["GET", "PUT", "HEAD"],
    "AllowedHeaders": ["Content-Type"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

O navegador não deixa JavaScript definir `Content-Length`, então ele não entra em `AllowedHeaders`. Restrinja `AllowedOrigins` ao domínio real. Valide com:

```bash
python -m scripts.preflight_check --only storage
```

## 4. Cloudflare Turnstile

1. Crie um widget Managed para o domínio do frontend (produção e staging separados).
2. Defina a site key em `VITE_TURNSTILE_SITE_KEY` no build do frontend.
3. Defina a secret em `TURNSTILE_SECRET_KEY` na API.

Com a secret vazia, o backend não verifica tokens. O preflight emite **WARN** (não FAIL) nesse caso; trate o aviso como bloqueante para o go-live. Chaves de teste da Cloudflare (`1x0000…`, `2x0000…`) também geram aviso.

O widget aparece em: envio de arquivo (`UploadZone`), login (`AuthModal`), conta rápida pós-render (`JobStatus`), recuperação no cabeçalho (`PageShell`) e página de recuperação (`RecoveryPage`). O token é de uso único e é renovado após cada envio e cada erro.

## 5. Modal (L4/L40S)

A partir de `backend/`:

```bash
modal deploy worker/modal_app.py
```

Confira que `MODAL_APP_NAME`, `MODAL_FUNCTION_NAME` e `MODAL_INSPECT_FUNCTION_NAME` batem com o app publicado. `L4` é a opção de menor custo; `L40S` é mais rápida e usa `MODAL_GPU_HOURLY_USD_L40S` no preço. Após o deploy, renderize um `.blend` real e confirme callbacks por quadro e download final.

## 6. Mercado Pago

Webhook de produção:

```text
https://api.exemplo.com/api/v1/webhooks/mercadopago
```

A assinatura é validada com `MERCADOPAGO_WEBHOOK_SECRET`. Para testar o token sem criar cobrança:

```bash
python -m scripts.preflight_check --only payment --live
```

`--live` faz `GET /v1/payment_methods`. Antes do go-live, faça um Pix de valor baixo e confirme entrega HTTP 200 no painel.

## 7. Resend

1. Verifique o domínio de envio (SPF/DKIM).
2. Defina `EMAIL_PROVIDER=resend`, `RESEND_API_KEY` e `EMAIL_FROM` no domínio verificado.
3. Teste OTP, recuperação e aviso de render concluído em caixas reais; confira spam e links HTTPS.

## 8. Container da API

`backend/Dockerfile`: Python 3.13 slim, instalação não editável em `/opt/venv`, usuário não-root `appuser`, healthcheck em `GET /health` via `urllib`, um worker Uvicorn.

```bash
docker build -t renderfarm-api backend/
docker run --rm -p 8000:8000 --env-file backend/.env renderfarm-api
```

O Uvicorn roda **sem** `--proxy-headers`. A aplicação resolve `X-Forwarded-For` em `extract_client_ip()` e só confia no cabeçalho quando `TRUST_PROXY_HEADERS=true` e o peer está em `TRUSTED_PROXY_IPS`. Se o Uvicorn reescrevesse `request.client` antes, essa checagem perderia o IP real do proxy.

Na plataforma:

- exponha a porta 8000 e use `/health` como liveness/readiness;
- escale por réplicas, não por workers dentro do container;
- injete segredos pelo secret manager, nunca na imagem;
- rode `alembic upgrade head` uma vez por release.

## 9. Preflight

```bash
cd backend
python -m scripts.preflight_check
python -m scripts.preflight_check --live
python -m scripts.preflight_check --only security,db,storage
```

Seções: `security`, `db`, `storage`, `email`, `payment`, `render`, `turnstile`. Exit **0** sem falhas, **1** com ao menos uma falha. Avisos não alteram o exit code e precisam de revisão humana. Checagens de rede: `SELECT 1`, `list_objects_v2(MaxKeys=1)` e, com `--live`, a API do Mercado Pago.

## 10. Cron e manutenção

### Opção A: CLI no mesmo ambiente da API

| Rotina | Frequência sugerida | Comando |
|---|---:|---|
| Reconciliação | a cada 2 min | `python -m scripts.run_reconcile` |
| Limpeza | a cada 15 min | `python -m scripts.run_cleanup` |

O job precisa das mesmas variáveis da API. Evite sobreposição: timeout menor que o intervalo e `concurrencyPolicy: Forbid` no Kubernetes.

### Opção B: endpoints internos

```bash
curl -fsS -X POST -H "X-Internal-Token: $INTERNAL_CLEANUP_TOKEN" \
  https://api.exemplo.com/api/v1/internal/reconcile

curl -fsS -X POST -H "X-Internal-Token: $INTERNAL_CLEANUP_TOKEN" \
  https://api.exemplo.com/api/v1/internal/cleanup
```

`Authorization: Bearer <INTERNAL_CLEANUP_TOKEN>` também é aceito. Use HTTPS, limite retries e alerte em resposta não-2xx.

## 11. Sequência de deploy

1. Provisione Neon, R2, Turnstile, Modal, Mercado Pago e Resend.
2. Configure os segredos da API e as variáveis de build do frontend.
3. Publique o worker: `modal deploy worker/modal_app.py` (a partir de `backend/`).
4. Construa a imagem: `docker build -t renderfarm-api backend/`.
5. Rode `python -m scripts.preflight_check --live` com os segredos finais.
6. Rode `alembic upgrade head` em um único job.
7. Suba uma réplica e confirme `GET /health`.
8. Publique o frontend com a site key e a URL final da API.
9. Configure o webhook do Mercado Pago e os dois crons.
10. Execute o smoke test antes de abrir tráfego.

## 12. Checklist de go-live

- [ ] `APP_ENV=production`, `APP_DEBUG=false`, URLs HTTPS.
- [ ] Segredos fortes e distintos; nenhum valor padrão.
- [ ] CORS só com os domínios reais.
- [ ] Proxy headers aceitos apenas dos IPs do load balancer.
- [ ] Neon responde `SELECT 1`; migrações em `head`.
- [ ] R2 responde `list_objects_v2`; CORS permite PUT do frontend.
- [ ] TTL das URLs assinadas cobre o maior timeout de render.
- [ ] Turnstile visível e enviando token em upload, login e recuperação.
- [ ] Modal renderiza em L4/L40S com callback por quadro.
- [ ] Mercado Pago aceita o token, valida webhook e processa Pix real.
- [ ] Resend entrega OTP, recuperação e aviso de conclusão.
- [ ] Crons de reconciliação e limpeza rodam sem sobreposição.
- [ ] Logs não expõem tokens, URLs assinadas ou segredos.
- [ ] Download completo e parcial (`PAUSED_BUDGET_CAP`) testados.
- [ ] Interface revisada em 1440 px e 390 px com o widget ativo.
- [ ] Plano de rollback compatível com a migração aplicada.

## 13. Smoke test pós-deploy

1. Abra o frontend em 390 px e 1440 px; o Turnstile não pode estourar o painel.
2. Peça OTP e recuperação; após cada envio o widget deve gerar token novo.
3. Envie um `.blend` pequeno com texturas empacotadas.
4. Confirme inspeção, prévia, orçamento, Pix, render e progresso por quadro.
5. Baixe o ZIP e confira os nomes dos quadros.
6. Confira o e-mail de conclusão e a expiração em 24 h.
7. Dispare reconcile e cleanup manualmente e confira resposta e logs.
8. Monitore 5xx, latência, fila do Modal, custo de GPU e falhas de webhook por ao menos 1 h.
