import {
  AlertOctagon,
  Archive,
  CheckCircle2,
  Clock,
  Download,
  Loader2,
  PauseCircle,
  Recycle,
  XCircle,
} from "lucide-react";
import type { JobDetail } from "../api/types";
import { formatDateTimeBr } from "../utils/format";

interface JobStatusProps {
  job: JobDetail;
  onStartNewUpload: () => void;
}

const STATUS_LABEL_PT: Record<string, string> = {
  PAID: "Pagamento confirmado — preparando fila",
  QUEUED: "Na fila de GPU — iniciando worker",
  RENDERING: "Renderizando frames no Cycles...",
  PACKAGING: "Empacotando frames limpos em .zip...",
  DONE: "Renderização concluída!",
  PAUSED_BUDGET_CAP: "Interrompido no teto de orçamento (Overdraft = 0)",
  FAILED: "Falha no processamento",
  EXPIRED: "Arquivos expirados após 24 horas",
};

export function JobStatusView({ job, onStartNewUpload }: JobStatusProps) {
  const totalFrames = job.frames.length || job.inspection?.total_frames || 0;
  const renderedFrames = job.frames.filter((f) => f.status === "RENDERED").length;
  const progressPct =
    job.status === "DONE"
      ? 100
      : totalFrames > 0
        ? Math.round((renderedFrames / totalFrames) * 100)
        : 0;

  const isActive = ["PAID", "QUEUED", "RENDERING", "PACKAGING"].includes(job.status);
  const isDone = job.status === "DONE";
  const isPausedCap = job.status === "PAUSED_BUDGET_CAP";
  const isFailed = job.status === "FAILED";
  const isExpired = job.status === "EXPIRED";

  return (
    <div className="space-y-6">
      {/* Main status banner */}
      <div
        className={`flex items-start gap-4 rounded-2xl border p-5 ${
          isDone
            ? "border-emerald-500/40 bg-emerald-950/25"
            : isPausedCap
              ? "border-amber-500/40 bg-amber-950/25"
              : isFailed || isExpired
                ? "border-rose-500/40 bg-rose-950/30"
                : "border-orange-500/30 bg-orange-950/20"
        }`}
      >
        <div className="mt-0.5 shrink-0">
          {isDone && <CheckCircle2 className="h-7 w-7 text-emerald-400" />}
          {isPausedCap && <PauseCircle className="h-7 w-7 text-amber-400" />}
          {isFailed && <XCircle className="h-7 w-7 text-rose-400" />}
          {isExpired && <AlertOctagon className="h-7 w-7 text-rose-400" />}
          {isActive &&
            (job.status === "PACKAGING" ? (
              <Archive className="h-7 w-7 animate-pulse text-orange-400" />
            ) : (
              <Loader2 className="h-7 w-7 animate-spin text-orange-400" />
            ))}
        </div>

        <div className="space-y-1">
          <h2 className="text-lg font-semibold text-slate-100">
            {STATUS_LABEL_PT[job.status] || job.status}
          </h2>
          {isDone && (
            <p className="text-sm text-slate-300">
              Todos os {totalFrames} frames limpos estão prontos para download no pacote{" "}
              <code className="text-emerald-300">.zip</code>.
            </p>
          )}
          {isActive && (
            <p className="text-sm text-slate-300">
              Acompanhamento em tempo real (atualização automática). Você pode recarregar a página
              ou salvar o link atual sem perder o progresso.
            </p>
          )}
          {isPausedCap && (
            <p className="text-sm text-amber-100/90">
              {job.error_message ||
                "O teto rígido de tempo contratado foi atingido (overdraft = 0). O worker foi interrompido com segurança e todos os frames já concluídos foram preservados."}
            </p>
          )}
          {isFailed && (
            <p className="text-sm text-rose-200">
              {job.error_message || "Ocorreu um erro durante a renderização deste job."}
            </p>
          )}
          {isExpired && (
            <p className="text-sm text-rose-200">
              Por segurança e privacidade, os arquivos deste pedido foram removidos automaticamente
              após 24 horas.
            </p>
          )}
        </div>
      </div>

      {/* Progress bar */}
      {totalFrames > 0 && !isExpired && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-slate-200">Progresso frame a frame</span>
            <span className="font-mono text-slate-300">
              {renderedFrames} / {totalFrames} frames ({progressPct}%)
            </span>
          </div>
          <div className="mt-3 h-2.5 overflow-hidden rounded-full bg-slate-800">
            <div
              className={`h-full rounded-full transition-all duration-300 ${
                isDone
                  ? "bg-emerald-500"
                  : isPausedCap
                    ? "bg-amber-500"
                    : "bg-gradient-to-r from-orange-500 to-amber-400"
              }`}
              style={{ width: `${Math.max(isActive ? 4 : 0, progressPct)}%` }}
            />
          </div>

          {/* Frame status pills */}
          <div className="mt-4 flex flex-wrap gap-1.5">
            {job.frames.map((frame) => {
              const isRendered = frame.status === "RENDERED";
              const isFrameFailed = frame.status === "FAILED";
              return (
                <div
                  key={frame.frame_number}
                  title={
                    frame.is_sample && isRendered
                      ? `Frame #${frame.frame_number} — Prévia reaproveitada`
                      : `Frame #${frame.frame_number} — ${frame.status}`
                  }
                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-mono text-[11px] ${
                    isRendered
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                      : isFrameFailed
                        ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                        : "border-slate-700 bg-slate-950 text-slate-500"
                  }`}
                >
                  #{frame.frame_number}
                  {frame.is_sample && isRendered && (
                    <Recycle className="h-3 w-3 text-emerald-400" />
                  )}
                </div>
              );
            })}
          </div>
          <p className="mt-3 flex items-center gap-1.5 text-[11px] text-slate-400">
            <Recycle className="h-3.5 w-3.5 text-emerald-400" />
            Frames marcados com ícone de reciclagem foram reaproveitados diretamente da prévia.
          </p>
        </div>
      )}

      {/* Download CTA + 24h retention notice */}
      {isDone && job.output_download_url && (
        <div className="flex flex-col items-start justify-between gap-4 rounded-2xl border border-emerald-500/40 bg-emerald-500/10 p-5 sm:flex-row sm:items-center">
          <div className="space-y-1">
            <p className="text-sm font-semibold text-emerald-200">
              Download direto dos frames finais (.zip)
            </p>
            <p className="flex items-center gap-1.5 text-xs text-slate-300">
              <Clock className="h-3.5 w-3.5 text-amber-400" />
              Os arquivos expiram automaticamente em 24h ({formatDateTimeBr(job.expires_at)}).
            </p>
          </div>
          <a
            href={job.output_download_url}
            download
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-500 px-6 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 transition hover:bg-emerald-400"
          >
            <Download className="h-4 w-4" />
            Baixar pacote .zip
          </a>
        </div>
      )}

      {(isDone || isPausedCap || isFailed || isExpired) && (
        <div className="flex justify-end border-t border-slate-800 pt-4">
          <button
            type="button"
            onClick={onStartNewUpload}
            className="rounded-xl border border-slate-700 px-5 py-2.5 text-sm font-medium text-slate-200 transition hover:border-orange-500/60 hover:text-white"
          >
            Iniciar novo render
          </button>
        </div>
      )}
    </div>
  );
}
