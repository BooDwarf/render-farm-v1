# ADR 0002 — Reaproveitamento de Frames de Prévia e Precificação por Tempo Puro do Cycles

* **Status:** Aceito (v1.0)
* **Data:** 2026-12-04

## Contexto

Renderizar animações em Cycles sem validação visual prévia gera frustração (textura faltando, câmera errada, ruído excessivo) e prejuízo. Por outro lado, cobrar o tempo total de parede (*wall-clock*) da prévia — que inclui *cold start* do container, download do `.blend` e compilação de kernels/BVH — inflaria artificialmente o orçamento proporcional ao número de frames. Além disso, descartar frames já renderizados em resolução cheia na prévia desperdiça GPU.

## Decisão

1. **Parser de tempo puro do Cycles (`worker/cycles_parser.py`):**
   * O worker analisa o `stdout` do Blender frame a frame, separando fases de preparação (`Initializing`, `Synchronizing`, `Updating`, `Building BVH`, `Loading render kernels`) e salvamento (`Saving:`) do tempo puro de renderização do Cycles (`Sample ...` até `Finished`).
   * A precificação (`pricing_service.py`) multiplica **apenas** `pure_render_sec_per_frame` pelo número de frames restantes e soma o overhead fixo (`fixed_overhead_sec`) apenas uma vez por job.
2. **Teste que vira entrega (Animações vs. Imagem Estática):**
   * **Animações (`total_frames > 1`):** seleciona 2–3 frames espaçados (início, meio e fim), renderiza em resolução cheia salvando em `r2_clean_key`, gera cópia leve JPEG redimensionada (≤ 1280px) com marca d'água via Pillow em `r2_watermarked_key` e marca esses `job_frames` como `RENDERED` (garantido por unique constraint em `(job_id, frame_number)`). Ao aprovar e pagar, o render completo pula qualquer frame `RENDERED`, baixa os frames limpos já prontos e empacota todos no `.zip` final.
   * **Imagem estática (`total_frames == 1`):** renderiza prévia em escala linear de 25% (1/16 dos pixels), extrapola o tempo puro por fator quadrático (`16x`) + overhead fixo e mantém o frame final 100% como `PENDING` para renderização pós-pagamento.
3. **Teto rígido (`overdraft = 0`):**
   * `max_budget_sec = estimated_total_gpu_sec * 1.35`. O worker monitora o relógio acumulado e interrompe imediatamente o processo Blender caso atinja o teto, marcando o job como `PAUSED_BUDGET_CAP` e preservando todos os frames já enviados ao storage. No Modal.com, `retries=0` impede reexecuções silenciosas.

## Consequências

* **Positivas:** orçamento justo e auditável em Reais; zero desperdício de GPU em animações; proteção financeira absoluta tanto para o cliente quanto para o operador.
* **Trade-offs:** cenas com grande variação de complexidade entre o trecho inicial e o trecho intermediário podem atingir `PAUSED_BUDGET_CAP`, mitigado pela amostragem espaçada (início/meio/fim) e pela margem de segurança de `1.35x`.
