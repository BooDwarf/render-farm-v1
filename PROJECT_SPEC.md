# PROJECT_SPEC.md — Mini Render Farm Self-Serve para Blender (v1.0)

> **Instrução para o agente de código:** Este documento é a fonte única de verdade do projeto. Siga o escopo da v1.0 estritamente. Não adicione recursos listados em "Fora de Escopo" sem solicitação explícita.

## 1. Visão Geral e Convenções

* **Produto:** Plataforma web self-serve de renderização sob demanda focada exclusivamente em **Blender (Cycles)** para o público brasileiro, com diagnóstico automático prévio, prévia visual reaproveitada na entrega e pagamento via **Pix**.
* **Objetivo duplo:** (1) Projeto de portfólio backend sólido (sistemas assíncronos, storage via URLs pré-assinadas, execução isolada em GPU, webhooks idempotentes, testes e CI); (2) MVP funcional de custo fixo inicial R$ 0 pronto para validação comercial.
* **Idioma:**
  * **Código, variáveis, tabelas, endpoints, logs e commits:** Inglês.
  * **Interface do usuário (UI) e mensagens de erro/validação ao cliente:** Português do Brasil (PT-BR).

---

## 2. Escopo Fechado da v1.0 vs. Fora de Escopo

### O que ENTRA na v1.0
1. Upload direto de arquivos **`.blend`** (até 1 GB) para Cloudflare R2 via URL pré-assinada.
2. Inspeção headless (`inspect.py`) validando Cycles, versão do Blender, texturas empacotadas, contagem de frames e detecção básica de simulações sem *bake*.
3. Máquina de estados persistida em PostgreSQL (Neon).
4. **Teste que vira entrega:** renderizar frames espaçados limpos no R2, gerar cópias leves com marca d'água para a tela de aprovação, calcular o preço usando **apenas o tempo puro de render do Cycles** (descontando startup/BVH) e reutilizar os frames limpos já prontos quando o job completo rodar.
5. **1 GPU por job** através de uma interface limpa `RenderProvider` com duas implementações:
   * `LocalProvider`: executa localmente via Blender CLI (desenvolvimento no Windows 11 com RTX 4050 6 GB).
   * `ModalProvider`: executa serverless na nuvem via Modal.com (Linux + GPU L4/L40S).
6. Pagamento via **Pix** (gateway abstraído por interface `PaymentGateway`, começando em modo Sandbox — Mercado Pago ou AbacatePay) com **webhook idempotente** + **polling ativo de fallback**.
7. Teto rígido de tempo/saldo (**overdraft = 0**): se o tempo exceder o limite contratado, o worker interrompe com segurança preservando os frames já salvos.
8. Limpeza ativa dos arquivos no R2 após 24 horas (script/endpoint agendável).
9. Frontend enxuto em fluxo único: `Upload -> Diagnóstico -> Prévias e Orçamento -> Pix -> Acompanhamento e Download`.
10. Testes automatizados (`pytest`), CI (GitHub Actions), `README.md` com diagrama Mermaid e ADRs.

### O que está EXPLICITAMENTE FORA da v1.0 (NÃO implementar)
* Suporte a EEVEE, SketchUp, V-Ray, Cinema 4D, 3ds Max ou outros softwares.
* Upload de arquivos `.zip` (evita *zip bomb* e *path traversal* na v1).
* Modo "Turbo" multi-GPU paralelo, failover automático entre provedores ou circuit breaker.
* `RunPodProvider` ou `VastProvider` (apenas manter a interface `RenderProvider` desacoplada).
* Assinatura mensal, planos recorrentes ou add-on nativo do Blender.
* Outras ferramentas (`/upscale-4k`, `/tour-3d`, transcrição).

---

## 3. Stack e Ambiente

| Camada | Tecnologia | Observações |
| :--- | :--- | :--- |
| **Backend API** | Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2 (async) + Alembic | Tipagem estrita, arquitetura em camadas (`api`, `services`, `providers`, `workers`). |
| **Banco de Dados** | PostgreSQL (Neon Free em nuvem / Docker Postgres ou SQLite opcional só em testes unitários) | Usar Postgres real para migrations e locks/constraints de idempotência. |
| **Storage** | Cloudflare R2 (API S3 via `boto3`) | Suportar MinIO ou modo local em disco (`LocalStorageProvider`) para dev offline sem cartão se necessário, mantendo interface idêntica ao R2. |
| **Worker Local (Dev)** | Windows 11 + Blender CLI + NVIDIA RTX 4050 (OptiX/CUDA) | Caminho do executável via `BLENDER_BIN_PATH` no `.env`. |
| **Worker Cloud (Demo)** | Modal.com (container Linux headless com Blender LTS) | `ModalProvider` aciona função remota passando apenas URLs pré-assinadas. |
| **Pagamentos** | Interface `PaymentGateway` (`MockPixGateway` para dev + `MercadoPagoPixGateway` ou `AbacatePayGateway` sandbox) | Sempre validar assinatura do webhook e garantir idempotência por `provider_event_id`. |
| **Frontend** | React + Vite + TypeScript + Tailwind CSS | SPA leve, responsiva, sem autenticação complexa na v1 (identificação por e-mail + token de sessão do job via link/UUID). |
| **Testes e CI** | `pytest`, `pytest-asyncio`, `httpx`, `ruff`, GitHub Actions | Cobertura obrigatória em máquina de estados, parser de logs, cálculo de preço e idempotência. |

---

## 4. Estrutura de Pastas Alvo

```text
render-farm-v1/
├── PROJECT_SPEC.md
├── README.md
├── .github/workflows/ci.yml
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/          # config (.env), logging, security
│   │   ├── db/            # session, models, repositories
│   │   ├── schemas/       # Pydantic DTOs
│   │   ├── services/      # job_service, pricing_service, cleanup_service
│   │   ├── providers/
│   │   │   ├── storage/   # base.py, r2.py, local.py
│   │   │   ├── render/    # base.py, local.py, modal_provider.py
│   │   │   └── payment/   # base.py, mock_pix.py, mercadopago_pix.py
│   │   └── api/routes/    # jobs.py, webhooks.py, health.py
│   ├── worker/
│   │   ├── inspect.py     # script bpy executado pelo Blender headless
│   │   ├── render_worker.py # execução isolada, parser de tempo Cycles, watermark
│   │   └── modal_app.py   # definição do container e função serverless no Modal
│   └── tests/
└── frontend/
    ├── package.json
    └── src/
        ├── api/
        ├── components/    # UploadZone, InspectionReport, PreviewApproval, PixCheckout, JobStatus
        └── pages/
```

---

## 5. Modelagem de Dados e Máquina de Estados

### Estados válidos de `RenderJob`
Transições inválidas DEVEM lançar erro de domínio (nunca sobrescrever status livremente):

```text
CREATED
  -> UPLOADED
  -> INSPECTING
  -> INSPECTED | REJECTED
  -> PREVIEWING
  -> AWAITING_PAYMENT | FAILED
  -> PAID (via webhook idempotente ou polling confirmado)
  -> QUEUED
  -> RENDERING
  -> PACKAGING
  -> DONE | PAUSED_BUDGET_CAP | FAILED
  -> EXPIRED (após limpeza de 24h)
```

### Tabelas Principais
1. **`render_jobs`**: `id (UUID)`, `customer_email`, `access_token_hash`, `status`, `original_filename`, `file_size_bytes`, `r2_input_key`, `r2_output_key`, `inspection_json (JSONB)`, `frame_start`, `frame_end`, `sample_frames_json`, `pure_render_sec_per_frame (Float)`, `estimated_total_gpu_sec`, `quoted_price_cents`, `max_budget_sec`, `provider_name`, `provider_job_id`, `error_message`, `expires_at`, `created_at`, `updated_at`.
2. **`job_frames`**: `id`, `job_id (FK)`, `frame_number`, `status (PENDING | RENDERED | FAILED)`, `is_sample (Bool)`, `r2_clean_key`, `r2_watermarked_key`, `pure_render_sec`, `created_at`. *(Unique constraint em `(job_id, frame_number)` — garante reaproveitamento dos frames de teste na entrega final).*
3. **`payments`**: `id`, `job_id (FK)`, `gateway`, `external_payment_id (Unique)`, `amount_cents`, `status (PENDING | APPROVED | REFUNDED | EXPIRED)`, `pix_qr_code`, `pix_copy_paste`, `paid_at`, `created_at`.
4. **`webhook_events`**: `id`, `gateway`, `provider_event_id (Unique)`, `payload_hash`, `processed_at`. *(Garante idempotência estrita em retries do gateway).*

---

## 6. Regras de Negócio Críticas

### 6.1 Upload e Validação de Arquivo
* Aceitar apenas `.blend`. Máximo `1073741824` bytes (1 GB).
* Validar *magic bytes* (`BLENDER` ou arquivo gzip/zstd contendo header `.blend` válido) antes de acionar o Blender.

### 6.2 Inspeção (`worker/inspect.py`)
Rodar sempre com:
```bash
blender --background --factory-startup --disable-autoexec <file.blend> --python inspect.py
```
Saída estruturada em JSON (marcada entre delimitadores claros no stdout, ex.: `<<<INSPECT_JSON>>>...<<<END_INSPECT_JSON>>>`):
* `blender_version`: string
* `render_engine`: deve ser `CYCLES` (caso contrário, `REJECTED` com mensagem clara em PT-BR explicando que EEVEE não é suportado).
* `frame_start`, `frame_end`, `total_frames`, `resolution_x`, `resolution_y`, `resolution_percentage`, `samples`.
* `missing_files`: lista de imagens/texturas externas não empacotadas (se houver, bloquear com instrução passo a passo de *File > External Data > Pack Resources*).
* `unbaked_physics_warnings`: checar modificadores de Fluid/Smoke/Cloth/SoftBody com cache não empacotado/externo e alertar/bloquear conforme gravidade.

### 6.3 Teste que Vira Entrega e Precificação
* **Animação (`total_frames > 1`):** escolher 2 ou 3 frames espaçados (ex.: início, meio, fim; máximo 3).
* **Imagem estática (`total_frames == 1`):** renderizar prévia em resolução reduzida (ex.: 25% ou 20%) e medir **exclusivamente o tempo de render do Cycles** no log (ex.: `Time: 00:12.45`), separando do tempo de carga/BVH, antes de extrapolar para 100% + tempo fixo de overhead (1x). *(Para estática, o frame final em 100% precisa ser renderizado após o pagamento).*
* **Animação:** os frames de teste são renderizados **limpos em resolução cheia** e salvos em `r2_clean_key`; uma cópia JPEG redimensionada + marca d'água (Pillow) é salva em `r2_watermarked_key` para exibir no navegador.
* **Ao aprovar e pagar:** o worker consulta `job_frames` e renderiza **apenas** os frames com `status != RENDERED`, juntando todos os frames limpos no `.zip` final (ou `.mp4` opcional via FFmpeg se disponível).
* **Fórmula transparente de preço (`pricing_service.py`):**
  * `estimated_gpu_hours = (pure_render_sec_per_frame * remaining_frames + fixed_overhead_sec) / 3600`
  * `gpu_cost_brl = estimated_gpu_hours * provider_hourly_usd * usd_to_brl_rate`
  * Aplicar fator de margem de segurança (`1.20`) + margem comercial configurável via `.env` + preço mínimo por job (ex.: R$ 15,00).
  * `max_budget_sec = estimated_total_gpu_sec * 1.35` (overdraft zero: timeout rígido mata o processo se passar do teto e muda status para `PAUSED_BUDGET_CAP`).

### 6.4 Idempotência de Pagamento e Fallback
* O endpoint `/webhooks/pix/{gateway}` deve inserir `provider_event_id` em `webhook_events` dentro da mesma transação que atualiza `payments` e `render_jobs` (`AWAITING_PAYMENT -> PAID -> QUEUED`). Se `provider_event_id` já existir, retornar `200 OK` sem re-enfileirar.
* Como backends gratuitos podem hibernar, a rota `GET /jobs/{id}` (ou um botão "Já paguei, verificar agora") deve acionar um **polling ativo** no `PaymentGateway` caso o job ainda esteja em `AWAITING_PAYMENT` há mais de 15 segundos.

---

## 7. Requisitos de Segurança Obrigatórios

1. **Nunca executar scripts embutidos:** `--disable-autoexec` e `--factory-startup` obrigatórios em TODA invocação do Blender.
2. **Isolamento de credenciais:** o `render_worker.py` (especialmente no Modal) NUNCA recebe `DATABASE_URL`, chaves da API de Pix ou credenciais master do R2. Recebe apenas URLs pré-assinadas específicas daquele job e um callback token efêmero.
3. **Timeouts rígidos:** `inspect.py` máximo 30s; preview máximo 180s; render principal limitado a `max_budget_sec`.
4. **Rate limiting de prévias:** máximo 2 prévias por e-mail/IP a cada 24h para evitar abuso de GPU.
5. **Autorização por job:** downloads e status só acessíveis mediante `access_token` secreto entregue na criação do job (salvo como hash no banco).
6. **Limpeza garantida:** endpoint interno protegido por token (`POST /internal/cleanup`) + script CLI que deleta objetos no R2 de jobs expirados (`expires_at < now()`) e marca o job como `EXPIRED`.