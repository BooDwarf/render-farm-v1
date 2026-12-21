# ADR 0003 — Webhooks Pix Idempotentes e Polling Ativo de Fallback

* **Status:** Aceito (v1.0)
* **Data:** 2026-12-04

## Contexto

Gateways de pagamento como o Mercado Pago realizam *retries* automáticos de webhooks quando há latência ou falhas temporárias, podendo entregar o mesmo evento múltiplas vezes. Em paralelo, backends hospedados em infraestrutura de baixo custo ou tiers gratuitos podem hibernar, perder temporariamente a janela do webhook ou receber o clique simultâneo do usuário no botão "Já paguei". Disparar o worker GPU duas vezes para o mesmo pagamento dobraria o custo de nuvem e corromperia o fluxo de estados do job.

## Decisão

1. **Validação criptográfica e idempotência por `provider_event_id`:**
   * Todo webhook em `/api/v1/webhooks/mercadopago` ou `/api/v1/webhooks/pix/{gateway}` valida assinatura HMAC (`x-signature` oficial `ts=...,v1=...` do Mercado Pago ou `X-Mock-Signature` no modo mock) antes de qualquer escrita.
   * O evento é inserido na tabela `webhook_events` (com `UNIQUE(provider_event_id)`) **dentro da mesma transação** que atualiza `payments` e `render_jobs`. Retries duplicados retornam `200 OK` (`duplicate_ignored`) sem re-enfileirar.
   * O status do pagamento nunca é confiado cegamente ao corpo do webhook: o serviço consulta autoritativamente `gateway.get_payment_status(external_payment_id)`.
2. **Proteção atômica contra corrida entre Webhook e Sync/Polling:**
   * A transição `AWAITING_PAYMENT → PAID` executa um `UPDATE render_jobs SET status = 'PAID' WHERE id = :id AND status = 'AWAITING_PAYMENT'`.
   * Apenas a chamada que obtém `rowcount == 1` vence a transição e invoca `dispatch_full_render()` (`PAID → QUEUED` + `RenderProvider.submit_render`). Qualquer corrida simultânea vê `rowcount == 0` e encerra sem disparar GPU novamente.
3. **Polling ativo de fallback (> 15 segundos):**
   * Além do botão manual `POST /api/v1/jobs/{id}/payments/sync`, a consulta `GET /api/v1/jobs/{id}` verifica automaticamente se o job está em `AWAITING_PAYMENT` com pagamento `PENDING` há mais de 15 segundos e consulta diretamente o `PaymentGateway`, recuperando pagamentos confirmados mesmo se o webhook falhou ou atrasou.

## Consequências

* **Positivas:** garantia *strictly-once* no despacho de GPU sob retries e concorrência; experiência instantânea para o cliente mesmo sem infraestrutura dedicada de filas/Redis na v1.0.
* **Trade-offs:** consultas `GET /api/v1/jobs/{id}` após 15 segundos em `AWAITING_PAYMENT` realizam uma chamada HTTP extra ao gateway até a confirmação do Pix (protegida contra falhas transitórias para nunca quebrar a leitura do job).
