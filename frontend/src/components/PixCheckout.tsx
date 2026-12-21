import { ArrowLeft, Check, Copy, Loader2 } from "lucide-react";
import type { ReactNode } from "react";
import { useState } from "react";
import type { JobDetail, PixPayment } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents } from "../utils/format";
import { Button } from "./ui/Button";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Stepper } from "./ui/Stepper";

interface PixCheckoutProps {
  job: JobDetail;
  payment: PixPayment;
  isSyncing: boolean;
  isPayingWithCredits?: boolean;
  statusMessage: string | null;
  actionError: string | null;
  onSyncPayment: () => void;
  onBackToQuote?: () => void;
  onPayWithCredits?: () => void;
  devStrip?: ReactNode;
}

export function PixCheckout({
  job,
  payment,
  isSyncing,
  isPayingWithCredits = false,
  statusMessage,
  actionError,
  onSyncPayment,
  onBackToQuote,
  onPayWithCredits,
  devStrip = null,
}: PixCheckoutProps) {
  const { user } = useAuth();
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    if (!payment.pix_copy_paste) return;
    try {
      await navigator.clipboard.writeText(payment.pix_copy_paste);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // Clipboard blocked
    }
  };

  const qrSrc = payment.pix_qr_code
    ? payment.pix_qr_code.startsWith("data:")
      ? payment.pix_qr_code
      : `data:image/png;base64,${payment.pix_qr_code}`
    : null;

  const totalFrames = job.inspection?.total_frames ?? job.frames.length;
  const amountCents = payment.amount_cents || job.quoted_price_cents;
  const canSwitchToCredits = Boolean(
    user &&
      onPayWithCredits &&
      amountCents != null &&
      user.credit_balance_centavos >= amountCents,
  );

  return (
    <>
      <div className="pagehead">
        <p className="eyebrow">Etapa 4 de 5</p>
        <h1 className="h1">Pague com Pix</h1>
        <p className="lead">
          Assim que o pagamento for confirmado, a renderização começa automaticamente.
        </p>
      </div>

      <Stepper currentStep={4} />

      <div className="layout layout--pix">
        <main className="layout__main">
          <Panel>
            <div className="pix">
              <div className="pix__qr">
                {qrSrc ? (
                  <img src={qrSrc} alt="QR Code Pix" />
                ) : (
                  <span className="caption">QR Code indisponível</span>
                )}
              </div>

              <div>
                <p className="label">PIX COPIA E COLA</p>
                <div className="pix__code">
                  {payment.pix_copy_paste || "Código indisponível"}
                </div>
                <Button type="button" variant="secondary" onClick={handleCopy}>
                  {copied ? (
                    <>
                      <Check size={16} strokeWidth={1.75} style={{ color: "var(--success)" }} />
                      Código copiado
                    </>
                  ) : (
                    <>
                      <Copy size={16} strokeWidth={1.5} />
                      Copiar código
                    </>
                  )}
                </Button>
              </div>
            </div>

            <hr className="divider" />

            <div className="space-y-3">
              <div
                className="flex items-center gap-2"
                style={{ fontSize: 14, color: "var(--text-2)" }}
                aria-live="polite"
              >
                <Loader2
                  size={16}
                  strokeWidth={1.5}
                  className="animate-spin"
                  style={{ color: "var(--accent)", flexShrink: 0 }}
                />
                <span>Aguardando confirmação do pagamento</span>
              </div>

              <div className="flex flex-wrap items-center gap-4">
                <Button
                  type="button"
                  variant="ghost"
                  style={{ paddingLeft: 0 }}
                  loading={isSyncing}
                  onClick={onSyncPayment}
                >
                  Já paguei, verificar
                </Button>

                {onBackToQuote && (
                  <Button
                    type="button"
                    variant="ghost"
                    style={{ paddingLeft: 0, color: "var(--text-2)" }}
                    onClick={onBackToQuote}
                  >
                    <ArrowLeft size={15} strokeWidth={1.6} />
                    Voltar para prévias e orçamento
                  </Button>
                )}
              </div>

              {statusMessage && <Message variant="info">{statusMessage}</Message>}
              {actionError && <Message variant="danger">{actionError}</Message>}
            </div>
          </Panel>

          {devStrip}
        </main>

        <aside className="aside">
          <section className="quote" aria-label="Resumo do pagamento">
            <p className="label">TOTAL A PAGAR</p>
            <p className="price">{formatBrlFromCents(amountCents)}</p>
            <p className="quote__note">
              Valor fechado para{" "}
              {totalFrames === 1 ? "1 quadro" : `${totalFrames} quadros`} em Cycles.
            </p>

            {canSwitchToCredits && amountCents != null && user && onPayWithCredits && (
              <>
                <Button
                  type="button"
                  variant="primary"
                  loading={isPayingWithCredits}
                  onClick={onPayWithCredits}
                >
                  Pagar com créditos ({formatBrlFromCents(amountCents)})
                </Button>
                <p className="caption">
                  Prefere usar seu saldo de {formatBrlFromCents(user.credit_balance_centavos)}? O
                  Pix acima expira automaticamente se não for pago.
                </p>
              </>
            )}

            <ul className="quote__steps">
              <li>
                <strong>O que acontece depois</strong>
                A confirmação do Pix é automática e inicia a renderização em seguida.
              </li>
              <li>
                <strong>Entrega por 24 horas</strong>
                Você acompanha quadro a quadro e baixa tudo pronto em .zip.
              </li>
            </ul>
          </section>
        </aside>
      </div>
    </>
  );
}
