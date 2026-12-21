# ADR 0001 — URLs Pré-Assinadas e Isolamento Estrito do Worker

* **Status:** Aceito (v1.0)
* **Data:** 2026-12-04

## Contexto

Arquivos `.blend` podem chegar a 1 GB e contêm cenas enviadas por terceiros não confiáveis. Além disso, o worker de renderização roda em ambientes heterogêneos (processo local na máquina de desenvolvimento Windows ou container GPU serverless no Modal.com). Fazer proxy de uploads de 1 GB pela API FastAPI saturaria memória/largura de banda de tiers gratuitos, e expor `DATABASE_URL`, credenciais master do Cloudflare R2 ou chaves da API de Pix ao container que executa o Blender ampliaria criticamente a superfície de ataque caso houvesse vulnerabilidade no motor de renderização.

## Decisão

1. **Upload e download diretos via URLs pré-assinadas:**
   * A API nunca recebe o binário `.blend` no corpo de requisições de negócio. Ela gera URLs pré-assinadas S3v4 no Cloudflare R2 (`R2StorageProvider`) — ou URLs assinadas por HMAC-SHA256 em modo dev offline (`LocalStorageProvider`) — mantendo contrato idêntico.
   * A validação de *magic bytes* (`BLENDER` raw, `gzip` e `zstd`) lê apenas o prefixo de 64 KB via `Range: bytes=0-65535` (com limite de 64 bytes descomprimidos contra *decompression bombs*).
2. **Isolamento total do `worker/`:**
   * `worker/inspect.py`, `worker/render_worker.py` e `worker/modal_app.py` são estritamente proibidos de importar `app.*`, SQLAlchemy ou `boto3` (invariante garantido por teste AST automatizado no CI).
   * O worker recebe apenas um payload JSON com allowlist contendo URLs pré-assinadas específicas daquele job e um `callback_token` HMAC efêmero com escopo restrito ao `job_id`, reportando progresso para `/api/v1/internal/jobs/{job_id}/...`.
   * Em `LocalRenderProvider`, o subprocesso é iniciado com variáveis de ambiente sanitizadas (sem `DATABASE_URL`, `SECRET_KEY`, `R2_*` ou `MERCADOPAGO_*`).
3. **Execução endurecida do Blender:**
   * Toda invocação do Blender exige `--background --factory-startup --disable-autoexec` e timeouts rígidos matando o processo filho em caso de estouro.

## Consequências

* **Positivas:** custo de egress/proxy zero na API; comprometimento do container GPU não vaza banco, carteira Pix nem objetos de outros clientes; mesmo `render_worker.py` funciona sem alterações no Windows local e no Modal.com.
* **Trade-offs:** o backend precisa pré-gerar URLs por frame ao despachar o job e manter endpoints internos autenticados para callbacks de progresso.
