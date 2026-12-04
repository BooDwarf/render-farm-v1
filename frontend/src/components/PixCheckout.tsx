import { Check, Copy, FlaskConical, Loader2, RefreshCw } from "lucide-react";
import { useState } from "react";
import type { JobDetail, PixPayment } from "../api/types";
import { formatBrlFromCents } from "../utils/format";

interface PixCheckoutProps {
  job: JobDetail;
  payment: PixPayment;
  isSyncing: boolean;
  isMockApproving: boolean;
  statusMessage: string | null;
  actionError: string | null;
  onSyncPayment: () => void;
  onMockApprove: () => void;
}

export function PixCheckout({
  job,
  payment,
  isSyncing,
  isMockApproving,
  statusMessage,
  actionError,
  onSyncPayment,
  onMockApprove,
}: PixCheckoutProps) {
  const [copied, setCopied] = useState(false);

  const showDevMockButton =
    payment.gateway === "mock" &&
    (import.meta.env.VITE_ENABLE_DEV_MOCK_PAY === "true" || import.meta.env.DEV);

  const handleCopy = async () => {
    if (!payment.pix_copy_paste) return;
    try {
      await navigator.clipboard.writeText(payment.pix_copy_paste);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // Fallback ignored if clipboard permission denied
    }
  };

  const qrSrc = payment.pix_qr_code
    ? payment.pix_qr_code.startsWith("data:")
      ? payment.pix_qr_code
      : `data:image/png;base64,${payment.pix_qr_code}`
    : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-100">Pagamento instantâneo via Pix</h2>
          <p className="text-sm text-slate-400">
            Escaneie o QR Code ou copie o código Pix abaixo. Assim que o pagamento for confirmado, a
            renderização inicia automaticamente.
          </p>
        </div>
        <div className="rounded-xl border border-orange-500/30 bg-orange-500/10 px-4 py-2 text-right">
          <span className="block text-[11px] uppercase tracking-wider text-orange-300">Total</span>
          <span className="font-mono text-xl font-bold text-white">
            {formatBrlFromCents(payment.amount_cents || job.quoted_price_cents)}
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 rounded-2xl border border-slate-800 bg-slate-900/80 p-6 md:grid-cols-[220px_1fr]">
        {/* QR Code */}
        <div className="flex flex-col items-center justify-center rounded-2xl bg-white p-4">
          {qrSrc ? (
            <img
              src={qrSrc}
              alt="QR Code Pix"
              className="h-44 w-44 object-contain"
            />
          ) : (
            <div className="flex h-44 w-44 items-center justify-center text-xs text-slate-500">
              QR Code indisponível
            </div>
          )}
          <span className="mt-2 font-mono text-[11px] font-semibold text-slate-700">
            Pix • {payment.gateway.toUpperCase()}
          </span>
        </div>

        {/* Copy-paste & controls */}
        <div className="flex flex-col justify-between gap-4">
          <div className="space-y-2">
            <label className="text-xs font-medium uppercase tracking-wider text-slate-400">
              Pix Copia e Cola
            </label>
            <div className="flex gap-2">
              <textarea
                readOnly
                rows={3}
                value={payment.pix_copy_paste || ""}
                className="w-full resize-none rounded-xl border border-slate-700 bg-slate-950 p-3 font-mono text-xs text-slate-200 outline-none"
              />
            </div>
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-100 transition hover:border-orange-500/60 hover:bg-slate-700"
            >
              {copied ? (
                <>
                  <Check className="h-4 w-4 text-emerald-400" />
                  Código Pix copiado!
                </>
              ) : (
                <>
                  <Copy className="h-4 w-4" />
                  Copiar código Pix
                </>
              )}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-3 border-t border-slate-800 pt-4">
            <button
              type="button"
              disabled={isSyncing}
              onClick={onSyncPayment}
              className="inline-flex items-center gap-2 rounded-xl bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
            >
              {isSyncing ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Verificando...
                </>
              ) : (
                <>
                  <RefreshCw className="h-4 w-4" />
                  Já paguei / Verificar pagamento
                </>
              )}
            </button>

            <span className="flex items-center gap-1.5 text-xs text-slate-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-orange-400" />
              Aguardando confirmação automática...
            </span>
          </div>
        </div>
      </div>

      {statusMessage && (
        <div className="rounded-xl border border-sky-500/40 bg-sky-950/30 p-3.5 text-sm text-sky-200">
          {statusMessage}
        </div>
      )}

      {actionError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-3.5 text-sm text-rose-200">
          {actionError}
        </div>
      )}

      {/* Discreet Dev/Mock-only Pix approval trigger */}
      {showDevMockButton && (
        <div className="flex items-center justify-between rounded-xl border border-dashed border-slate-700 bg-slate-900/40 px-4 py-3">
          <span className="flex items-center gap-2 text-xs text-slate-400">
            <FlaskConical className="h-4 w-4 text-amber-400" />
            Modo desenvolvimento local (gateway mock ativo)
          </span>
          <button
            type="button"
            disabled={isMockApproving}
            onClick={onMockApprove}
            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-50"
          >
            {isMockApproving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FlaskConical className="h-3.5 w-3.5" />
            )}
            Simular aprovação Pix (Dev)
          </button>
        </div>
      )}
    </div>
  );
}
