import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Film,
  Image as ImageIcon,
  Layers,
  Loader2,
  Sparkles,
  XCircle,
} from "lucide-react";
import type { JobDetail } from "../api/types";

interface InspectionReportProps {
  job: JobDetail;
  isStartingPreview: boolean;
  actionError: string | null;
  onStartPreview: () => void;
  onStartNewUpload: () => void;
}

export function InspectionReport({
  job,
  isStartingPreview,
  actionError,
  onStartPreview,
  onStartNewUpload,
}: InspectionReportProps) {
  const report = job.inspection;
  const isRejected = job.status === "REJECTED";
  const isInspecting = job.status === "INSPECTING";

  if (isInspecting || !report) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 py-12 text-center">
        <Loader2 className="h-8 w-8 animate-spin text-orange-400" />
        <h2 className="text-lg font-semibold text-slate-100">
          Inspecionando arquivo .blend no Blender...
        </h2>
        <p className="max-w-md text-sm text-slate-400">
          Validando motor Cycles, versão do Blender, câmera ativa, texturas empacotadas e caches de
          simulação.
        </p>
      </div>
    );
  }

  const effectiveResX = Math.round((report.resolution_x * report.resolution_percentage) / 100);
  const effectiveResY = Math.round((report.resolution_y * report.resolution_percentage) / 100);
  const isStill = report.total_frames === 1;

  return (
    <div className="space-y-6">
      <div
        className={`flex items-start gap-3 rounded-2xl border p-5 ${
          isRejected
            ? "border-rose-500/40 bg-rose-950/30"
            : "border-emerald-500/40 bg-emerald-950/25"
        }`}
      >
        {isRejected ? (
          <XCircle className="mt-0.5 h-6 w-6 shrink-0 text-rose-400" />
        ) : (
          <CheckCircle2 className="mt-0.5 h-6 w-6 shrink-0 text-emerald-400" />
        )}
        <div className="space-y-1">
          <h2 className="text-base font-semibold text-slate-100">
            {isRejected
              ? "Projeto bloqueado no diagnóstico automático"
              : "Diagnóstico aprovado — pronto para gerar prévia grátis"}
          </h2>
          <p className="text-sm text-slate-300">
            {isRejected
              ? "Corrija os itens abaixo no Blender, salve o arquivo e faça um novo envio."
              : isStill
                ? "Imagem estática detectada. Vamos renderizar uma prévia em 25% para validar iluminação e calcular o orçamento fechado."
                : `Animação de ${report.total_frames} frames detectada. Os frames de amostra da prévia serão renderizados limpos e reaproveitados na entrega final.`}
          </p>
        </div>
      </div>

      {/* Technical metadata grid */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Cpu className="h-3.5 w-3.5 text-orange-400" />
            Motor de Render
          </div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {report.render_engine}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Layers className="h-3.5 w-3.5 text-orange-400" />
            Versão do Blender
          </div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {report.file_blender_version || report.blender_version}
          </p>
          <p className="text-[11px] text-slate-500">Inspetor: {report.blender_version}</p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <ImageIcon className="h-3.5 w-3.5 text-orange-400" />
            Resolução Efetiva
          </div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {effectiveResX} × {effectiveResY}
          </p>
          <p className="text-[11px] text-slate-500">
            {report.resolution_x}×{report.resolution_y} ({report.resolution_percentage}%)
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Film className="h-3.5 w-3.5 text-orange-400" />
            Frames
          </div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {report.total_frames} {report.total_frames === 1 ? "frame" : "frames"}
          </p>
          <p className="text-[11px] text-slate-500">
            Intervalo {report.frame_start} até {report.frame_end}
            {report.frame_step > 1 ? ` (passo ${report.frame_step})` : ""}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Amostras (Cycles Samples)</div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {report.samples}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Formato de Saída</div>
          <p className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
            {report.effective_output_format}
          </p>
          {report.output_format_overridden && (
            <p className="text-[11px] text-amber-400">Convertido de {report.file_format}</p>
          )}
        </div>
      </div>

      {/* Rejection details */}
      {isRejected && report.rejection_reasons.length > 0 && (
        <div className="space-y-2 rounded-2xl border border-rose-500/40 bg-rose-950/30 p-5">
          <h3 className="text-sm font-semibold text-rose-200">Motivos do bloqueio</h3>
          <ul className="list-disc space-y-2 pl-5 text-sm text-rose-100/90">
            {report.rejection_reasons.map((reason, idx) => (
              <li key={idx}>{reason}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Non-blocking warnings */}
      {report.warnings.length > 0 && (
        <div className="space-y-2 rounded-2xl border border-amber-500/40 bg-amber-950/25 p-5">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-amber-200">
            <AlertTriangle className="h-4 w-4 text-amber-400" />
            Avisos importantes detectados
          </h3>
          <ul className="list-disc space-y-1.5 pl-5 text-sm text-amber-100/90">
            {report.warnings.map((warning, idx) => (
              <li key={idx}>{warning}</li>
            ))}
          </ul>
        </div>
      )}

      {actionError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-4 text-sm text-rose-200">
          {actionError}
        </div>
      )}

      <div className="flex flex-col gap-3 border-t border-slate-800 pt-5 sm:flex-row sm:items-center sm:justify-between">
        <button
          type="button"
          onClick={onStartNewUpload}
          className="rounded-xl border border-slate-700 px-4 py-2.5 text-sm font-medium text-slate-300 transition hover:border-slate-500 hover:text-white"
        >
          Enviar outro arquivo
        </button>

        {!isRejected && (
          <button
            type="button"
            disabled={isStartingPreview}
            onClick={onStartPreview}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-orange-500 px-6 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-orange-500/20 transition hover:bg-orange-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isStartingPreview ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Iniciando prévia...
              </>
            ) : (
              <>
                <Sparkles className="h-4 w-4" />
                Gerar prévia grátis e calcular orçamento
              </>
            )}
          </button>
        )}
      </div>
    </div>
  );
}
