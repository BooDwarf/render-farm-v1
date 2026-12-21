# Mini Render Farm Self-Serve para Blender (Cycles) — v1.0

Plataforma web self-serve de renderização sob demanda focada exclusivamente em **Blender (Cycles)** para o público brasileiro, com diagnóstico automático prévio, **teste que vira entrega**, pagamento instantâneo via **Pix** e custo fixo inicial R\$ 0.

---

## Escopo Fechado da v1.0

* **Upload direto via URL pré-assinada:** aceita exclusivamente arquivos `.blend` (até 1 GB) enviados diretamente ao Cloudflare R2 (ou storage local assinado HMAC em dev), com validação de *magic bytes* (`raw`, `gzip` e `zstd`).
* **Diagnóstico headless seguro (`inspect.py`):** executa o Blender sempre com `--background --factory-startup --disable-autoexec`, validando motor `CYCLES`, versão do Blender (4.2+ / 5.x), câmera ativa, texturas externas não empacotadas (*Pack Resources*) e caches de física.
* **Teste que vira entrega:** renderiza 2–3 frames espaçados limpos em resolução cheia para animações (ou prévia 25% para imagem estática), gera cópias leves JPEG com marca d'água (Pillow), precifica usando **apenas o tempo puro do Cycles** (descontando startup/BVH) e reaproveita os frames já prontos no render completo em `.zip`.
* **1 GPU por job (`RenderProvider`):** `LocalRenderProvider` (Windows 11 + RTX 4050 com fallback `OPTIX → CUDA → CPU`) e `ModalRenderProvider` (Linux serverless no Modal.com com GPU `L4` / `L40S`), mantendo o worker 100% isolado sem credenciais de banco, storage master ou Pix.
* **Pagamentos Pix resilientes (`PaymentGateway`):** `MockPixGateway` (dev/testes) + `MercadoPagoPixGateway` (Sandbox/Prod) com assinatura HMAC, tabela `webhook_events` idempotente, disparo atômico e polling ativo de fallback (> 15s).
* **Overdraft = 0 e Retenção 24h:** teto rígido `max_budget_sec` (`PAUSED_BUDGET_CAP` preservando frames concluídos), rate limit de 2 prévias / 24h por e-mail ou IP no PostgreSQL e rotina de limpeza ativa (`EXPIRED`).

> **Fora de escopo na v1.0:** EEVEE, SketchUp, V-Ray, Cinema 4D, 3ds Max, upload de `.zip`, render multi-GPU paralelo, failover entre provedores, `RunPodProvider`/`VastProvider` e assinaturas recorrentes.

> **Add-on do Blender:** veja [`blender-addon/README.md`](blender-addon/README.md) para enviar cenas direto do Blender 4.2+ / 5.x (painel `N` → *RenderFarm*).

---

## Arquitetura

```mermaid
flowchart LR
    UI["Frontend SPA (React + Vite + Tailwind)"]
    API["FastAPI Backend (Python 3.13)"]
    DB[("PostgreSQL 16 / Neon")]
    R2[("Cloudflare R2 / Local HMAC Storage")]
    PIX["Gateway Pix (Mercado Pago / Mock)"]
    GPU["Worker Isolado GPU (Local RTX / Modal L4-L40S)"]

    UI -->|"1. Cria job (POST /api/v1/jobs)"| API
    API -->|"2. Gera URL presigned PUT"| UI
    UI -->|"3. PUT direto do .blend"| R2
    UI -->|"4. Confirma e inspeciona"| API
    API <-->|"Estado, frames, webhooks, rate limit"| DB
    API -->|"5. Despacha payload (apenas URLs presigned + token efêmero)"| GPU
    GPU -->|"6. Baixa .blend / Sobe frames, previews e .zip"| R2
    GPU -->|"7. Callbacks Bearer (/api/v1/internal/jobs/...)"| API
    UI -->|"8. Gera Pix / Polling ativo > 15s"| API
    API <-->|"Cria cobrança e consulta status"| PIX
    PIX -->|"9. Webhook assinado e idempotente"| API
```

---

## Máquina de Estados (`RenderJob`)

Transições inválidas lançam `InvalidStateTransitionError` (`HTTP 409`) — o status nunca é sobrescrito livremente:

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> UPLOADED
    CREATED --> FAILED
    CREATED --> EXPIRED

    UPLOADED --> INSPECTING
    UPLOADED --> FAILED
    UPLOADED --> EXPIRED

    INSPECTING --> INSPECTED
    INSPECTING --> REJECTED
    INSPECTING --> FAILED

    INSPECTED --> PREVIEWING
    INSPECTED --> FAILED
    INSPECTED --> EXPIRED

    REJECTED --> EXPIRED

    PREVIEWING --> AWAITING_PAYMENT
    PREVIEWING --> FAILED

    AWAITING_PAYMENT --> PAID
    AWAITING_PAYMENT --> FAILED
    AWAITING_PAYMENT --> EXPIRED

    PAID --> QUEUED
    PAID --> FAILED

    QUEUED --> RENDERING
    QUEUED --> FAILED

    RENDERING --> PACKAGING
    RENDERING --> PAUSED_BUDGET_CAP
    RENDERING --> FAILED

    PACKAGING --> DONE
    PACKAGING --> PAUSED_BUDGET_CAP
    PACKAGING --> FAILED

    DONE --> EXPIRED
    PAUSED_BUDGET_CAP --> EXPIRED
    FAILED --> EXPIRED
    EXPIRED --> [*]
```

---

## Stack Tecnológica

| Camada | Tecnologia |
| :--- | :--- |
| **Backend API** | Python 3.11+ (testado em 3.13), FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic |
| **Banco de Dados** | PostgreSQL 16 (Docker Compose local / Neon Free em nuvem; SQLite in-memory para unit tests) |
| **Storage** | Cloudflare R2 (API S3v4 via `boto3`) + `LocalStorageProvider` (URLs assinadas HMAC em dev) |
| **Worker GPU** | Blender CLI headless (`LocalRenderProvider` Windows/Linux + `ModalRenderProvider` L4/L40S), Pillow, `httpx` |
| **Pagamentos Pix** | `MockPixGateway` (dev/CI) + `MercadoPagoPixGateway` (Sandbox/Prod) |
| **Frontend** | React 19, Vite 6, TypeScript, Tailwind CSS |
| **Qualidade & CI** | `pytest`, `pytest-asyncio`, `ruff`, `tsc --noEmit`, GitHub Actions com `postgres:16` |

---

## Como Rodar Localmente (Windows PowerShell / Linux)

### 1. Configurar variáveis de ambiente

Copie os exemplos na raiz e no frontend:

```powershell
Copy-Item .env.example .env
Copy-Item frontend\.env.example frontend\.env
```

No arquivo `.env` da raiz, ajuste:
* `DATABASE_URL`: conexão do **Neon Free** (formato `postgresql://...?sslmode=require` — normalizado automaticamente para `asyncpg`) **ou** deixe o padrão do Docker Compose (`docker compose up -d`).
* `BLENDER_EXECUTABLE`: caminho completo do `blender.exe` no Windows (ex.: `C:\Program Files\Blender Foundation\Blender 5.3\blender.exe`) ou `blender` no Linux.
* `STORAGE_PROVIDER=local`, `RENDER_PROVIDER=local`, `PAYMENT_GATEWAY=mock` para rodar 100% offline/local.

### 2. Subir o Backend (Terminal 1)

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Aplicar migrations no PostgreSQL (Neon ou Docker)
alembic upgrade head

# Subir API em http://localhost:8000
uvicorn app.main:app --reload
```

### 3. Subir o Frontend (Terminal 2)

```powershell
Set-Location frontend
npm install
npm run dev
```

Acesse **`http://localhost:5173`** no navegador.

---

## Testes, Lint e Limpeza 24h

```powershell
# Backend (unitários + integração)
Set-Location backend
.\.venv\Scripts\Activate.ps1
pytest -v
ruff check app worker alembic tests scripts

# Rodar teste real contra PostgreSQL 16 (opcional local; automático no CI)
$env:TEST_DATABASE_URL = "postgresql+asyncpg://renderfarm:renderfarm@localhost:5432/renderfarm"
pytest tests/test_postgres_persistence.py -v

# Limpeza manual de jobs expirados (> 24h)
python -m scripts.run_cleanup

# Frontend (typecheck + build de produção)
Set-Location ..\frontend
npx tsc --noEmit
npm run build
```

---

## Architecture Decision Records (ADRs)

* [ADR 0001 — URLs Pré-Assinadas e Isolamento Estrito do Worker](docs/adr/0001-presigned-urls-and-worker-isolation.md)
* [ADR 0002 — Reaproveitamento de Frames de Prévia e Precificação por Tempo Puro do Cycles](docs/adr/0002-preview-frame-reuse-and-pure-cycles-pricing.md)
* [ADR 0003 — Webhooks Pix Idempotentes e Polling Ativo de Fallback](docs/adr/0003-idempotent-pix-webhooks-and-active-polling.md)
