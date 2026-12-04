import {
  CheckCircle2,
  Clock,
  Eye,
  Loader2,
  QrCode,
  Recycle,
  Shield,
  X,
} from "lucide-react";
import { useState } from "react";
import type { JobDetail, JobFrameItem } from "../api/types";
import { formatBrlFromCents, formatDurationSec } from "../utils/format";

interface PreviewApprovalProps {
  job: JobDetail;
  isCreatingPix: boolean;
  actionError: string | null;
  onGeneratePix: () => void;
}

export function PreviewApproval({
  job,
  isCreatingPix,
  actionError,
  onGeneratePix,
}: PreviewApprovalProps) {
  const [zoomFrame, setZoomFrame] = useState<JobFrameItem | null>(null);

  const isPreviewing = job.status === "PREVIEWING";
  const sampleFrames = job.frames.filter((f) => f.is_sample);
  const renderedSampleFrames = sampleFrames.filter((f) => f.status === "RENDERED");
  const previewImages = sampleFrames.filter((f) => f.watermarked_url);
  const totalFrames = job.inspection?.total_frames ?? job.frames.length;
  const isStill = totalFrames === 1;
  const remainingFrames = isStill ? 1 : Math.max(0, totalFrames - renderedSampleFrames.length);

  if (isPreviewing) {
    const doneSamples = sampleFrames.filter((f) => f.watermarked_url || f.status === "RENDERED").length;
    const expectedSamples = job.sample_frames?.length || sampleFrames.length || 1;
    return (
      <div className="space-y-6 py-8 text-center">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-orange-500/15 text-orange-400">
          <Loader2 className="h-7 w-7 animate-spin" />
        </div>
        <div className="space-y-1">
          <h2 className="text-lg font-semibold text-slate-100">
            Renderizando prévias visuais na GPU...
          </h2>
          <p className="mx-auto max-w-lg text-sm text-slate-400">
            Estamos medindo o tempo puro do Cycles (descontando abertura e BVH) para calcular seu
            orçamento transparente. Esta página atualiza automaticamente.
          </p>
        </div>
        <div className="mx-auto max-w-sm rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex justify-between text-xs text-slate-400">
            <span>Frames de amostra</span>
            <span className="font-mono text-slate-200">
              {doneSamples} / {expectedSamples}
            </span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full rounded-full bg-orange-500 transition-all duration-300"
              style={{
                width: `${Math.max(12, Math.round((doneSamples / expectedSamples) * 100))}%`,
              }}
            />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-slate-100">
          Prévias com marca d&apos;água e orçamento transparente
        </h2>
        <p className="mt-1 text-sm text-slate-400">
          Confira iluminação, materiais e enquadramento antes de pagar. Clique em uma prévia para
          ampliar.
        </p>
      </div>

      {/* Watermarked previews gallery */}
      {previewImages.length > 0 ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          {previewImages.map((frame) => (
            <button
              key={frame.frame_number}
              type="button"
              onClick={() => setZoomFrame(frame)}
              className="group overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 text-left transition hover:border-orange-500/60"
            >
              <div className="relative aspect-video w-full overflow-hidden bg-slate-950">
                <img
                  src={frame.watermarked_url!}
                  alt={`Prévia do frame ${frame.frame_number}`}
                  className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
                />
                <div className="absolute right-2 top-2 rounded-lg bg-slate-950/80 px-2 py-1 text-[11px] font-medium text-slate-200 opacity-0 backdrop-blur transition group-hover:opacity-100">
                  <Eye className="inline h-3.5 w-3.5" /> Ampliar
                </div>
              </div>
              <div className="flex items-center justify-between px-3.5 py-2.5 text-xs">
                <span className="font-mono font-semibold text-slate-200">
                  Frame #{frame.frame_number}
                </span>
                <span className="font-mono text-slate-400">
                  {frame.pure_render_sec != null
                    ? `${frame.pure_render_sec.toFixed(2)}s Cycles`
                    : "Medido"}
                </span>
              </div>
            </button>
          ))}
        </div>
      ) : (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm text-slate-400">
          As imagens de prévia foram processadas com sucesso.
        </div>
      )}

      {/* Transparent budget breakdown */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="flex flex-col gap-4 border-b border-slate-800 pb-5 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <span className="text-xs font-medium uppercase tracking-wider text-orange-400">
              Valor fechado via Pix
            </span>
            <p className="mt-1 font-mono text-3xl font-bold text-white">
              {formatBrlFromCents(job.quoted_price_cents)}
            </p>
          </div>
          <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-300">
            <Shield className="h-4 w-4 shrink-0" />
            <span>
              <strong>Overdraft = 0:</strong> você nunca paga além do orçamento fechado.
            </span>
          </div>
        </div>

        <dl className="mt-4 grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
          <div className="flex items-center justify-between rounded-xl bg-slate-950/60 px-4 py-3">
            <dt className="flex items-center gap-2 text-slate-400">
              <Clock className="h-4 w-4 text-orange-400" />
              Tempo puro Cycles / frame
            </dt>
            <dd className="font-mono font-semibold text-slate-100">
              {formatDurationSec(job.pure_render_sec_per_frame)}
            </dd>
          </div>

          <div className="flex items-center justify-between rounded-xl bg-slate-950/60 px-4 py-3">
            <dt className="flex items-center gap-2 text-slate-400">
              <Recycle className="h-4 w-4 text-emerald-400" />
              {isStill ? "Prévia em escala reduzida" : "Frames já reaproveitados"}
            </dt>
            <dd className="font-mono font-semibold text-slate-100">
              {isStill
                ? "25% → 100% final"
                : `${renderedSampleFrames.length} de ${totalFrames}`}
            </dd>
          </div>

          <div className="flex items-center justify-between rounded-xl bg-slate-950/60 px-4 py-3">
            <dt className="text-slate-400">Frames restantes a renderizar</dt>
            <dd className="font-mono font-semibold text-slate-100">{remainingFrames}</dd>
          </div>

          <div className="flex items-center justify-between rounded-xl bg-slate-950/60 px-4 py-3">
            <dt className="text-slate-400">Teto rígido de GPU contratado</dt>
            <dd className="font-mono font-semibold text-slate-100">
              {formatDurationSec(job.max_budget_sec)}
            </dd>
          </div>
        </dl>

        {!isStill && renderedSampleFrames.length > 0 && (
          <p className="mt-4 flex items-center gap-2 text-xs text-emerald-300/90">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            Teste que vira entrega: os {renderedSampleFrames.length} frames limpos da prévia já
            estão salvos e não serão cobrados nem renderizados novamente.
          </p>
        )}
      </div>

      {actionError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-4 text-sm text-rose-200">
          {actionError}
        </div>
      )}

      <div className="flex justify-end">
        <button
          type="button"
          disabled={isCreatingPix}
          onClick={onGeneratePix}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-orange-500 px-6 py-3.5 text-sm font-semibold text-slate-950 shadow-lg shadow-orange-500/20 transition hover:bg-orange-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isCreatingPix ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Gerando cobrança Pix...
            </>
          ) : (
            <>
              <QrCode className="h-4 w-4" />
              Aprovar prévia e gerar Pix ({formatBrlFromCents(job.quoted_price_cents)})
            </>
          )}
        </button>
      </div>

      {/* Lightbox modal */}
      {zoomFrame && zoomFrame.watermarked_url && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/90 p-4 backdrop-blur-sm"
          onClick={() => setZoomFrame(null)}
        >
          <div
            className="relative max-h-[90vh] max-w-5xl overflow-hidden rounded-2xl border border-slate-700 bg-slate-900"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 text-sm">
              <span className="font-mono font-semibold text-slate-200">
                Prévia — Frame #{zoomFrame.frame_number}
              </span>
              <button
                type="button"
                onClick={() => setZoomFrame(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <img
              src={zoomFrame.watermarked_url}
              alt={`Prévia ampliada do frame ${zoomFrame.frame_number}`}
              className="max-h-[80vh] w-auto object-contain"
            />
          </div>
        </div>
      )}
    </div>
  );
}
