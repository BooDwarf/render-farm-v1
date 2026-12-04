import { ArrowRight, Cpu, Eye, QrCode, ShieldCheck } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { loadLastJobSession } from "../api/client";
import { StepIndicator } from "../components/StepIndicator";
import { UploadZone } from "../components/UploadZone";

export function HomePage() {
  const navigate = useNavigate();
  const lastJob = loadLastJobSession();

  return (
    <div className="space-y-8">
      {/* Hero */}
      <section className="space-y-3 text-center">
        <span className="inline-flex items-center gap-2 rounded-full border border-orange-500/30 bg-orange-500/10 px-3.5 py-1 text-xs font-semibold text-orange-300">
          <Cpu className="h-3.5 w-3.5" />
          Exclusivo para Blender Cycles • Pagamento via Pix
        </span>
        <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">
          Renderize suas cenas <span className="text-orange-400">Cycles</span> sem surpresas
        </h1>
        <p className="mx-auto max-w-2xl text-sm text-slate-400 sm:text-base">
          Diagnóstico automático antes de gastar GPU, prévia visual com reaproveitamento dos frames
          na entrega final e orçamento transparente em Reais com teto rígido.
        </p>
      </section>

      {lastJob && (
        <div className="flex flex-col items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/60 px-5 py-3.5 text-sm sm:flex-row">
          <span className="text-slate-300">
            Você tem um pedido recente salvo nesta sessão (<code className="text-orange-300">{lastJob.jobId.slice(0, 8)}...</code>).
          </span>
          <button
            type="button"
            onClick={() =>
              navigate(`/jobs/${lastJob.jobId}?token=${encodeURIComponent(lastJob.token)}`)
            }
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-orange-400 hover:text-orange-300"
          >
            Retomar acompanhamento
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Main Card */}
      <div className="rounded-3xl border border-slate-800 bg-slate-900/60 p-6 shadow-2xl shadow-black/40 sm:p-8">
        <div className="mb-8 border-b border-slate-800 pb-6">
          <StepIndicator currentStep={1} />
        </div>

        <UploadZone
          onJobReady={(jobId, accessToken) => {
            navigate(`/jobs/${jobId}?token=${encodeURIComponent(accessToken)}`);
          }}
        />
      </div>

      {/* Key guarantees (strictly v1.0 scope) */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-2xl border border-slate-800/80 bg-slate-900/40 p-5">
          <Eye className="h-5 w-5 text-orange-400" />
          <h3 className="mt-3 text-sm font-semibold text-slate-100">Teste que vira entrega</h3>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">
            Em animações, os frames de amostra da prévia já ficam prontos em resolução cheia e são
            reaproveitados no pacote final.
          </p>
        </div>
        <div className="rounded-2xl border border-slate-800/80 bg-slate-900/40 p-5">
          <QrCode className="h-5 w-5 text-emerald-400" />
          <h3 className="mt-3 text-sm font-semibold text-slate-100">Orçamento fechado em Pix</h3>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">
            Calculado apenas sobre o tempo puro de render do Cycles, descontando abertura do
            arquivo e construção de BVH.
          </p>
        </div>
        <div className="rounded-2xl border border-slate-800/80 bg-slate-900/40 p-5">
          <ShieldCheck className="h-5 w-5 text-sky-400" />
          <h3 className="mt-3 text-sm font-semibold text-slate-100">Execução isolada e segura</h3>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">
            Upload direto via URL pré-assinada, scripts embutidos desativados e exclusão automática
            dos arquivos após 24 horas.
          </p>
        </div>
      </section>
    </div>
  );
}
