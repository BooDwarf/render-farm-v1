import { Download, Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  ApiError,
  buildShareJobUrl,
  createPixPayment,
  extractTokenFromLocation,
  getJob,
  loadJobToken,
  mockApprovePixPayment,
  payJobWithCredits,
  saveJobSession,
  startPreview,
  syncPixPayment,
} from "../api/client";
import type { JobDetail, PixPayment } from "../api/types";
import { InspectionReport } from "../components/InspectionReport";
import { JobStatusView } from "../components/JobStatus";
import { PixCheckout } from "../components/PixCheckout";
import { PreviewApproval } from "../components/PreviewApproval";
import { Button, LinkButton } from "../components/ui/Button";
import { Message } from "../components/ui/Message";
import { type MobileBarConfig, PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents } from "../utils/format";
import { saveRecentJob } from "../utils/recentJobs";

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
  const navigate = useNavigate();
  const location = useLocation();
  const { user, loading: authLoading, openAuthModal, refreshUser } = useAuth();
  const navState = location.state as { initialError?: string } | null;

  const tokenFromUrl = extractTokenFromLocation(location.hash, location.search);
  const token = tokenFromUrl || (jobId ? loadJobToken(jobId) : null);
  const canAuthorize = Boolean(token || user);

  const [job, setJob] = useState<JobDetail | null>(null);
  const [activePayment, setActivePayment] = useState<PixPayment | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [isStartingPreview, setIsStartingPreview] = useState(false);
  const [isCreatingPix, setIsCreatingPix] = useState(false);
  const [isPayingWithCredits, setIsPayingWithCredits] = useState(false);
  const [preferQuoteView, setPreferQuoteView] = useState(false);
  const [isSyncing, setIsSyncing] = useState(false);
  const [isMockApproving, setIsMockApproving] = useState(false);
  const [actionError, setActionError] = useState<string | null>(navState?.initialError ?? null);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);

  useEffect(() => {
    if (jobId && tokenFromUrl) {
      saveJobSession(jobId, tokenFromUrl);
      // Scrub #token= and ?token= from the address bar so the secret never lingers in history
      window.history.replaceState(window.history.state, "", `/jobs/${jobId}`);
    }
  }, [jobId, tokenFromUrl]);

  const fetchJob = useCallback(async () => {
    if (!jobId) {
      setLoadError("Link do pedido incompleto.");
      setLoading(false);
      return;
    }
    if (!token && authLoading) {
      return;
    }
    if (!token && !user) {
      setLoadError(
        "Link do pedido incompleto. Verifique se o endereço foi copiado por inteiro ou entre na sua conta.",
      );
      setLoading(false);
      return;
    }

    try {
      const data = await getJob(jobId, token);
      setJob(data);
      if (token) {
        saveJobSession(data.id, token);
        saveRecentJob({
          jobId: data.id,
          filename: data.original_filename,
          status: data.status,
          createdAt: data.created_at,
          expiresAt: data.expires_at,
          accessToken: token,
        });
      }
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
  }, [jobId, token, user, authLoading]);

  useEffect(() => {
    void fetchJob();
  }, [fetchJob]);

  useEffect(() => {
    if (!job || !POLLING_STATUSES.has(job.status)) return;
    const intervalMs = job.status === "AWAITING_PAYMENT" && !activePayment ? 10000 : 3000;
    const timer = window.setInterval(() => {
      void fetchJob();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [job, activePayment, fetchJob]);

  const handleStartPreview = async () => {
    if (!jobId || !canAuthorize) return;
    setActionError(null);
    setIsStartingPreview(true);
    try {
      await startPreview(jobId, token);
      await fetchJob();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Não foi possível iniciar a prévia.");
    } finally {
      setIsStartingPreview(false);
    }
  };

  const handleGeneratePix = async () => {
    if (!jobId || !canAuthorize) return;
    setActionError(null);
    setSyncMessage(null);
    setIsCreatingPix(true);
    try {
      const payment = await createPixPayment(jobId, token);
      setActivePayment(payment);
      setPreferQuoteView(false);
      await fetchJob();
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Não foi possível gerar a cobrança Pix.",
      );
    } finally {
      setIsCreatingPix(false);
    }
  };

  const handlePayWithCredits = async () => {
    if (!jobId || !user) return;
    setActionError(null);
    setSyncMessage(null);
    setIsPayingWithCredits(true);
    try {
      await payJobWithCredits(jobId, token);
      await Promise.all([fetchJob(), refreshUser()]);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Não foi possível pagar com créditos.",
      );
    } finally {
      setIsPayingWithCredits(false);
    }
  };

  const handleSyncPayment = async () => {
    if (!jobId || !canAuthorize) return;
    setActionError(null);
    setSyncMessage(null);
    setIsSyncing(true);
    try {
      const result = await syncPixPayment(jobId, token);
      if (result.payment_status === "APPROVED") {
        setSyncMessage("Pagamento confirmado. Iniciando renderização.");
      } else {
        setSyncMessage(
          "Pagamento ainda não confirmado. Se você acabou de pagar, aguarde alguns segundos e tente novamente.",
        );
      }
      await fetchJob();
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Não foi possível verificar o pagamento.",
      );
    } finally {
      setIsSyncing(false);
    }
  };

  const handleMockApprove = async () => {
    if (!jobId || !canAuthorize) return;
    setActionError(null);
    setSyncMessage(null);
    setIsMockApproving(true);
    try {
      await mockApprovePixPayment(jobId, token);
      await fetchJob();
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Não foi possível simular a aprovação.",
      );
    } finally {
      setIsMockApproving(false);
    }
  };

  if (loading) {
    return (
      <PageShell>
        <div className="space-y-3 py-20 text-center">
          <Loader2
            size={20}
            strokeWidth={1.5}
            className="mx-auto animate-spin"
            style={{ color: "var(--accent)" }}
          />
          <p className="caption">Carregando pedido</p>
        </div>
      </PageShell>
    );
  }

  if (loadError || !job) {
    return (
      <PageShell>
        <div className="pagehead">
          <p className="eyebrow">Pedido</p>
          <h1 className="h1">Pedido indisponível</h1>
          <p className="lead">Não encontramos os dados solicitados para este link.</p>
        </div>

        <div style={{ marginTop: 32, maxWidth: 680 }}>
          <Panel>
            <Message variant="danger">{loadError || "Pedido não encontrado."}</Message>
            <div className="actions">
              {!user && (
                <Button type="button" variant="secondary" onClick={() => openAuthModal()}>
                  Entrar na conta
                </Button>
              )}
              <Button type="button" variant="primary" onClick={() => navigate("/")}>
                Iniciar novo envio
              </Button>
            </div>
          </Panel>
        </div>
      </PageShell>
    );
  }

  const paymentForCheckout = activePayment ?? job.latest_payment;
  const hasActivePendingPix =
    job.status === "AWAITING_PAYMENT" && paymentForCheckout !== null && !preferQuoteView;
  const shareUrl = jobId && token ? buildShareJobUrl(jobId, token) : null;

  const showDevMockStrip =
    hasActivePendingPix &&
    paymentForCheckout?.gateway === "mock" &&
    (import.meta.env.DEV || import.meta.env.VITE_ENABLE_DEV_MOCK_PAY === "true");

  const totalFrames = job.frames.length || job.inspection?.total_frames || 0;

  let mobileBar: MobileBarConfig | null = null;
  if (job.status === "AWAITING_PAYMENT" && !hasActivePendingPix) {
    const canPayCredits = Boolean(
      user &&
        job.quoted_price_cents != null &&
        user.credit_balance_centavos >= job.quoted_price_cents,
    );
    mobileBar = {
      caption: canPayCredits ? "Pagar com créditos" : "Valor fechado",
      value: formatBrlFromCents(job.quoted_price_cents),
      action: canPayCredits ? (
        <Button
          type="button"
          variant="primary"
          loading={isPayingWithCredits}
          onClick={handlePayWithCredits}
        >
          Pagar com créditos
        </Button>
      ) : (
        <Button
          type="button"
          variant="primary"
          loading={isCreatingPix}
          onClick={handleGeneratePix}
        >
          Aprovar e pagar
        </Button>
      ),
    };
  } else if (
    (job.status === "DONE" || job.status === "PAUSED_BUDGET_CAP") &&
    job.output_download_url
  ) {
    const renderedCount = job.frames.filter((f) => f.status === "RENDERED").length || totalFrames;
    mobileBar = {
      caption: job.status === "DONE" ? "Pronto para baixar" : "Quadros parciais prontos",
      value: renderedCount === 1 ? "1 quadro" : `${renderedCount} quadros`,
      action: (
        <LinkButton href={job.output_download_url} download variant="primary">
          <Download size={16} strokeWidth={1.75} />
          {job.status === "DONE" ? "Baixar quadros (.zip)" : "Baixar prontos (.zip)"}
        </LinkButton>
      ),
    };
  }

  const devStripNode = showDevMockStrip ? (
    <aside aria-label="Controles de desenvolvimento" className="devstrip">
      <span>Modo de desenvolvimento · Pix simulado ativo</span>
      <Button
        type="button"
        variant="secondary"
        loading={isMockApproving}
        onClick={handleMockApprove}
      >
        Simular aprovação
      </Button>
    </aside>
  ) : null;

  return (
    <PageShell mobileBar={mobileBar}>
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
          isPayingWithCredits={isPayingWithCredits}
          actionError={actionError}
          onGeneratePix={handleGeneratePix}
          onPayWithCredits={handlePayWithCredits}
        />
      )}

      {hasActivePendingPix && paymentForCheckout && (
        <PixCheckout
          job={job}
          payment={paymentForCheckout}
          isSyncing={isSyncing}
          isPayingWithCredits={isPayingWithCredits}
          statusMessage={syncMessage}
          actionError={actionError}
          onSyncPayment={handleSyncPayment}
          onBackToQuote={() => {
            setSyncMessage(null);
            setActionError(null);
            setPreferQuoteView(true);
          }}
          onPayWithCredits={handlePayWithCredits}
          devStrip={devStripNode}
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
        <JobStatusView
          job={job}
          shareUrl={shareUrl}
          accessToken={token}
          onStartNewUpload={() => navigate("/")}
        />
      )}
    </PageShell>
  );
}
