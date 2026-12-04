import { AlertCircle, Check, FileBox, Link2, Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  ApiError,
  createPixPayment,
  getJob,
  loadJobToken,
  mockApprovePixPayment,
  saveJobSession,
  startPreview,
  syncPixPayment,
} from "../api/client";
import type { JobDetail, PixPayment } from "../api/types";
import { InspectionReport } from "../components/InspectionReport";
import { JobStatusView } from "../components/JobStatus";
import { PixCheckout } from "../components/PixCheckout";
import { PreviewApproval } from "../components/PreviewApproval";
import { getActiveStepFromStatus, StepIndicator } from "../components/StepIndicator";
import { formatBytes } from "../utils/format";

const POLLING_STATUSES = new Set([
  "INSPECTING",
  "PREVIEWING",
  "AWAITING_PAYMENT",
  "PAID",
  "QUEUED",
  "RENDERING",
  "PACKAGING",
]);

export function JobPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const tokenFromUrl = searchParams.get("token");
  const token = tokenFromUrl || (jobId ? loadJobToken(jobId) : null);

  const [job, setJob] = useState<JobDetail | null>(null);
  const [activePayment, setActivePayment] = useState<PixPayment | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [isStartingPreview, setIsStartingPreview] = useState(false);
  const [isCreatingPix, setIsCreatingPix] = useState(false);
  const [isSyncing, setIsSyncing] = useState(false);
  const [isMockApproving, setIsMockApproving] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [linkCopied, setLinkCopied] = useState(false);

  useEffect(() => {
    if (jobId && tokenFromUrl) {
      saveJobSession(jobId, tokenFromUrl);
    }
  }, [jobId, tokenFromUrl]);

  const fetchJob = useCallback(async () => {
    if (!jobId || !token) {
      setLoadError(
        "Link de acompanhamento incompleto: token de acesso ausente para este pedido.",
      );
      setLoading(false);
      return;
    }

    try {
      const data = await getJob(jobId, token);
      setJob(data);
      if (data.latest_payment) {
        setActivePayment(data.latest_payment);
      }
      setLoadError(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setLoadError(err.message);
      } else {
        setLoadError("Não foi possível carregar os dados do pedido.");
      }
    } finally {
      setLoading(false);
    }
  }, [jobId, token]);

  useEffect(() => {
    void fetchJob();
  }, [fetchJob]);

  // Auto-poll while job is running or waiting for payment confirmation
  useEffect(() => {
    if (!job || !POLLING_STATUSES.has(job.status)) return;
    const intervalMs = job.status === "AWAITING_PAYMENT" && !activePayment ? 10000 : 3000;
    const timer = window.setInterval(() => {
      void fetchJob();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [job, activePayment, fetchJob]);

  const handleStartPreview = async () => {
    if (!jobId || !token) return;
    setActionError(null);
    setIsStartingPreview(true);
    try {
      await startPreview(jobId, token);
      await fetchJob();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Erro ao iniciar prévia.");
    } finally {
      setIsStartingPreview(false);
    }
  };

  const handleGeneratePix = async () => {
    if (!jobId || !token) return;
    setActionError(null);
    setSyncMessage(null);
    setIsCreatingPix(true);
    try {
      const payment = await createPixPayment(jobId, token);
      setActivePayment(payment);
      await fetchJob();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Erro ao gerar cobrança Pix.");
    } finally {
      setIsCreatingPix(false);
    }
  };

  const handleSyncPayment = async () => {
    if (!jobId || !token) return;
    setActionError(null);
    setSyncMessage(null);
    setIsSyncing(true);
    try {
      const result = await syncPixPayment(jobId, token);
      if (result.payment_status === "APPROVED") {
        setSyncMessage("Pagamento confirmado! Iniciando renderização na GPU...");
      } else {
        setSyncMessage(
          "Pagamento ainda pendente no gateway. Se você acabou de pagar, aguarde alguns segundos e tente novamente.",
        );
      }
      await fetchJob();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Erro ao consultar pagamento.");
    } finally {
      setIsSyncing(false);
    }
  };

  const handleMockApprove = async () => {
    if (!jobId || !token) return;
    setActionError(null);
    setSyncMessage(null);
    setIsMockApproving(true);
    try {
      await mockApprovePixPayment(jobId, token);
      await fetchJob();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Erro ao simular aprovação Pix.");
    } finally {
      setIsMockApproving(false);
    }
  };

  const handleCopyShareLink = async () => {
    if (!jobId || !token) return;
    const shareUrl = `${window.location.origin}/jobs/${jobId}?token=${encodeURIComponent(token)}`;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setLinkCopied(true);
      setTimeout(() => setLinkCopied(false), 2500);
    } catch {
      // Ignore clipboard failure
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 py-20">
        <Loader2 className="h-8 w-8 animate-spin text-orange-400" />
        <p className="text-sm text-slate-400">Carregando pedido...</p>
      </div>
    );
  }

  if (loadError || !job) {
    return (
      <div className="mx-auto max-w-xl rounded-3xl border border-rose-500/40 bg-rose-950/30 p-8 text-center">
        <AlertCircle className="mx-auto h-10 w-10 text-rose-400" />
        <h2 className="mt-4 text-lg font-semibold text-white">Não foi possível abrir o pedido</h2>
        <p className="mt-2 text-sm text-rose-200">{loadError || "Pedido não encontrado."}</p>
        <button
          type="button"
          onClick={() => navigate("/")}
          className="mt-6 rounded-xl bg-orange-500 px-5 py-2.5 text-sm font-semibold text-slate-950 hover:bg-orange-400"
        >
          Voltar para novo envio
        </button>
      </div>
    );
  }

  const paymentForCheckout = activePayment ?? job.latest_payment;
  const hasActivePendingPix =
    job.status === "AWAITING_PAYMENT" && paymentForCheckout !== null;
  const activeStep = getActiveStepFromStatus(job.status, hasActivePendingPix);

  return (
    <div className="space-y-6">
      {/* Job header strip */}
      <div className="flex flex-col gap-3 rounded-2xl border border-slate-800 bg-slate-900/70 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-orange-500/15 text-orange-400">
            <FileBox className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white sm:text-base">
              {job.original_filename}
            </h1>
            <p className="font-mono text-xs text-slate-400">
              {formatBytes(job.file_size_bytes)} • {job.customer_email} • ID{" "}
              {job.id.slice(0, 8)}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={handleCopyShareLink}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2 text-xs font-medium text-slate-200 transition hover:border-orange-500/60 hover:text-white"
        >
          {linkCopied ? (
            <>
              <Check className="h-3.5 w-3.5 text-emerald-400" />
              Link copiado!
            </>
          ) : (
            <>
              <Link2 className="h-3.5 w-3.5 text-orange-400" />
              Copiar link deste pedido
            </>
          )}
        </button>
      </div>

      {/* Main Flow Card */}
      <div className="rounded-3xl border border-slate-800 bg-slate-900/60 p-6 shadow-2xl shadow-black/40 sm:p-8">
        <div className="mb-8 border-b border-slate-800 pb-6">
          <StepIndicator currentStep={activeStep} />
        </div>

        {(job.status === "INSPECTING" ||
          job.status === "INSPECTED" ||
          job.status === "REJECTED") && (
          <InspectionReport
            job={job}
            isStartingPreview={isStartingPreview}
            actionError={actionError}
            onStartPreview={handleStartPreview}
            onStartNewUpload={() => navigate("/")}
          />
        )}

        {(job.status === "PREVIEWING" ||
          (job.status === "AWAITING_PAYMENT" && !hasActivePendingPix)) && (
          <PreviewApproval
            job={job}
            isCreatingPix={isCreatingPix}
            actionError={actionError}
            onGeneratePix={handleGeneratePix}
          />
        )}

        {hasActivePendingPix && paymentForCheckout && (
          <PixCheckout
            job={job}
            payment={paymentForCheckout}
            isSyncing={isSyncing}
            isMockApproving={isMockApproving}
            statusMessage={syncMessage}
            actionError={actionError}
            onSyncPayment={handleSyncPayment}
            onMockApprove={handleMockApprove}
          />
        )}

        {(job.status === "PAID" ||
          job.status === "QUEUED" ||
          job.status === "RENDERING" ||
          job.status === "PACKAGING" ||
          job.status === "DONE" ||
          job.status === "PAUSED_BUDGET_CAP" ||
          job.status === "FAILED" ||
          job.status === "EXPIRED" ||
          job.status === "CREATED" ||
          job.status === "UPLOADED") && (
          <JobStatusView job={job} onStartNewUpload={() => navigate("/")} />
        )}
      </div>
    </div>
  );
}
