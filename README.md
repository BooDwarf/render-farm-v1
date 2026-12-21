# RenderFarm

**English summary.** A self-serve render farm for Blender (Cycles) artists in Brazil. You upload a `.blend`, the
system inspects it, renders a few real frames, measures how long they take and turns that into a fixed price in
BRL. After a Pix payment or a prepaid-credits payment, an isolated worker renders the rest and you download the
frames. Built with FastAPI, SQLAlchemy (async), PostgreSQL, React, TypeScript and a Blender add-on. The public
demo runs the same code with a simulated payment and three sample scenes.

---

Render farm self-serve para artistas de Blender no Brasil: prévias reais, preço fechado em reais antes de pagar e
entrega dos quadros em `.zip`.

![Página inicial](docs/images/home.jpg)

| Prévias e preço fechado | Resultado no navegador |
| --- | --- |
| ![Orçamento](docs/images/orcamento.jpg) | ![Resultado](docs/images/resultado.jpg) |

## O que dá para fazer

* **Enviar um `.blend`** pelo site ou direto do Blender, com o [add-on](blender-addon/README.md).
* **Receber um diagnóstico** antes de pagar: câmera, texturas, motor de renderização, quadros e física.
* **Ver prévias da própria cena.** Os quadros da prévia de uma animação já contam na entrega.
* **Pagar um valor fechado** com Pix (Mercado Pago) ou com créditos pré-pagos.
* **Acompanhar quadro a quadro**, assistir ao resultado no navegador e baixar o `.zip`.
* **Receber o dinheiro de volta sem pedir** quando o render falha.
* **Operar o serviço** por um painel com receita, pedidos travados e rotinas de recuperação.

## Rodar a demonstração

É o mesmo código do serviço completo, com Pix simulado, sem e-mails e com cenas prontas. Não precisa de Blender,
GPU nem PostgreSQL.

```bash
docker build -t renderfarm .
docker run --rm -p 8000:8000 --env-file demo.env renderfarm
```

Abra `http://localhost:8000`. O arquivo [`demo.env`](demo.env) tem só valores de teste, para uso local.

### Publicar de graça no Render

1. Crie uma conta em [render.com](https://render.com) com o GitHub.
2. Escolha **New > Blueprint**, selecione este repositório e clique em **Apply**. O [`render.yaml`](render.yaml)
   já tem toda a configuração, e as chaves secretas são geradas pelo Render.

No plano gratuito o site dorme depois de 15 minutos sem visitas, e a próxima visita espera cerca de um minuto.
Os dados da demonstração somem quando o serviço reinicia.

Para operar de verdade, com GPU, Mercado Pago e armazenamento em nuvem, siga
[docs/DEPLOY-PRODUCTION.md](docs/DEPLOY-PRODUCTION.md).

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

## Estados de um pedido

Transições inválidas lançam `InvalidStateTransitionError` (`HTTP 409`): o status nunca é sobrescrito livremente:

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

## Tecnologias

| Parte | Tecnologia |
| --- | --- |
| API | Python 3.13, FastAPI, Pydantic 2, SQLAlchemy 2 assíncrono, Alembic |
| Banco | PostgreSQL 16 em produção, SQLite na demonstração e nos testes |
| Arquivos | Cloudflare R2 ou disco local, sempre por URLs assinadas |
| Worker | Blender em linha de comando, local, no Modal ou em qualquer máquina com Docker |
| Pagamento | Mercado Pago (Pix) ou simulador |
| Site | React 19, TypeScript, Vite 6, Tailwind CSS 3 |
| Testes | pytest, Playwright, ruff, GitHub Actions |

## Rodar para desenvolver

Você precisa de Python 3.13, Node 22, Docker (para o PostgreSQL) e Blender 4.2 ou mais novo.

```powershell
Copy-Item .env.example .env
Copy-Item frontend\.env.example frontend\.env
docker compose up -d
```

No `.env`, ajuste `BLENDER_EXECUTABLE` para o caminho do seu Blender. O resto já vem pronto para uso local.

```powershell
# Terminal 1: API em http://localhost:8000
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload

# Terminal 2: site em http://localhost:5173
Set-Location frontend
npm install
npm run dev
```

No Windows, `iniciar_local.bat` faz tudo isso de uma vez.

## Testes

```powershell
# API, regras de dinheiro, worker e demonstração
Set-Location backend
pytest
ruff check app worker alembic tests scripts demo

# Add-on (usa um Blender de mentira)
Set-Location ..\blender-addon
pytest

# Site: tipos, build e a demonstração inteira em um navegador
Set-Location ..\frontend
npm run build
npm run test:demo
```

Os testes de navegador com Blender de verdade (`npm run test:e2e`) pedem um banco descartável em
`E2E_DATABASE_URL`. O teste do modo em lote do worker roda com `RUN_REAL_BLENDER=1`.

## Para entender o código

Comece por [docs/COMO-O-CODIGO-FUNCIONA.md](docs/COMO-O-CODIGO-FUNCIONA.md), que segue um pedido do clique até o
download.

## Decisões de arquitetura (ADRs)

* [ADR 0001: URLs Pré-Assinadas e Isolamento Estrito do Worker](docs/adr/0001-presigned-urls-and-worker-isolation.md)
* [ADR 0002: Reaproveitamento de Frames de Prévia e Precificação por Tempo Puro do Cycles](docs/adr/0002-preview-frame-reuse-and-pure-cycles-pricing.md)
* [ADR 0003: Webhooks Pix Idempotentes e Polling Ativo de Fallback](docs/adr/0003-idempotent-pix-webhooks-and-active-polling.md)
