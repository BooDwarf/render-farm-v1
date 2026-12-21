import { ArrowRight, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  ApiError,
  exchangeRecoveryCode,
  extractFragmentParam,
  requestRecoveryEmail,
  saveJobSession,
} from "../api/client";
import type { RecoveredJobItem } from "../api/types";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "../components/TurnstileWidget";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { Message } from "../components/ui/Message";
import { PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import {
  formatJobStatusLabelPt,
  formatTimeRemainingPt,
  saveRecentJob,
} from "../utils/recentJobs";

// Prevent React 18 StrictMode double-effect in dev from consuming a single-use code twice.
const inFlightExchanges = new Map<string, Promise<RecoveredJobItem[]>>();

function extractCodeFromLocation(hash: string, search: string): string | null {
  const fromHash = extractFragmentParam(hash, "code");
  if (fromHash) return fromHash;
  const fromQuery = new URLSearchParams(search).get("code");
  return fromQuery && fromQuery.trim() ? fromQuery.trim() : null;
}

export function RecoveryPage() {
  const location = useLocation();
  const navigate = useNavigate();

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [recoveredJobs, setRecoveredJobs] = useState<RecoveredJobItem[]>([]);

  const [resendEmail, setResendEmail] = useState("");
  const [resendError, setResendError] = useState<string | null>(null);
  const [resendSuccess, setResendSuccess] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileWidgetHandle | null>(null);

  useEffect(() => {
    const code = extractCodeFromLocation(location.hash, location.search);
    if (location.hash || location.search) {
      window.history.replaceState(window.history.state, "", "/recuperar");
    }

    if (!code) {
      setError("Link de recuperação incompleto. Solicite um novo link por e-mail abaixo.");
      setLoading(false);
      return;
    }

    let cancelled = false;

    const runExchange = () => {
      let pending = inFlightExchanges.get(code);
      if (!pending) {
        pending = exchangeRecoveryCode(code).then((res) => {
          // Persist oldest-to-newest so newest ends up first in localStorage
          for (const item of [...res.jobs].reverse()) {
            saveJobSession(item.job_id, item.access_token);
            saveRecentJob({
              jobId: item.job_id,
              filename: item.filename,
              status: item.status,
              createdAt: item.created_at,
              expiresAt: item.expires_at,
              accessToken: item.access_token,
            });
          }
          if (res.jobs[0]) {
            saveJobSession(res.jobs[0].job_id, res.jobs[0].access_token);
          }
          return res.jobs;
        });
        inFlightExchanges.set(code, pending);
      }
      return pending;
    };

    runExchange()
      .then((jobs) => {
        if (cancelled) return;
        if (jobs.length === 1 && jobs[0]) {
          navigate(`/jobs/${jobs[0].job_id}`, { replace: true });
          return;
        }
        setRecoveredJobs(jobs);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError) {
          setError(err.message);
        } else {
          setError("Não foi possível validar este link de recuperação. Solicite um novo por e-mail.");
        }
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [location.hash, location.search, navigate]);

  const handleOpenRecoveredJob = (item: RecoveredJobItem) => {
    saveJobSession(item.job_id, item.access_token);
    navigate(`/jobs/${item.job_id}`);
  };

  const handleResendSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setResendError(null);
    setResendSuccess(null);

    const trimmed = resendEmail.trim().toLowerCase();
    if (!trimmed || !trimmed.includes("@") || !trimmed.split("@")[1]?.includes(".")) {
      setResendError("Informe um endereço de e-mail válido.");
      return;
    }
    if (isTurnstileEnabled() && !turnstileToken) {
      setResendError(TURNSTILE_PENDING_MESSAGE);
      return;
    }

    setIsSending(true);
    try {
      const res = await requestRecoveryEmail(trimmed, turnstileToken);
      setResendSuccess(res.message);
    } catch (err) {
      setResendError(
        err instanceof Error ? err.message : "Não foi possível enviar o link agora.",
      );
    } finally {
      setIsSending(false);
      turnstileRef.current?.reset();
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
          <p className="caption">Validando acesso aos seus pedidos</p>
        </div>
      </PageShell>
    );
  }

  return (
    <PageShell>
      <div className="pagehead">
        <p className="eyebrow">Recuperação de pedidos</p>
        <h1 className="h1">
          {error
            ? "Link expirado ou já utilizado"
            : recoveredJobs.length > 0
              ? "Seus pedidos ativos"
              : "Nenhum pedido ativo"}
        </h1>
        <p className="lead">
          {error
            ? "Links enviados por e-mail são de uso único. Solicite outro link abaixo."
            : recoveredJobs.length > 0
              ? "Os pedidos abaixo foram salvos neste navegador. Escolha qual deseja abrir."
              : "Não há pedidos dentro do prazo de 24 horas para este e-mail."}
        </p>
      </div>

      <div style={{ marginTop: 32, maxWidth: 680 }}>
        <Panel>
          {error && <Message variant="danger">{error}</Message>}

          {!error && recoveredJobs.length > 0 && (
            <div className="recent-jobs">
              {recoveredJobs.map((item) => (
                <button
                  key={item.job_id}
                  type="button"
                  className="recent-job"
                  onClick={() => handleOpenRecoveredJob(item)}
                >
                  <div className="recent-job__main">
                    <span className="recent-job__name mono" title={item.filename}>
                      {item.filename}
                    </span>
                    <span className="recent-job__meta">
                      <span className="mono">{item.job_id.slice(0, 8)}</span>
                      <span>·</span>
                      <span>{formatJobStatusLabelPt(item.status)}</span>
                      <span>·</span>
                      <span>{formatTimeRemainingPt(item.expires_at)}</span>
                    </span>
                  </div>
                  <ArrowRight size={16} strokeWidth={1.5} className="recent-job__arrow" />
                </button>
              ))}
            </div>
          )}

          {!error && recoveredJobs.length === 0 && (
            <div className="space-y-4">
              <Message variant="info">
                Arquivos enviados e quadros finais são removidos automaticamente 24 horas após a
                conclusão do render.
              </Message>
              <div className="actions">
                <Button type="button" variant="primary" onClick={() => navigate("/")}>
                  Iniciar novo envio
                </Button>
              </div>
            </div>
          )}

          {error && (
            <form onSubmit={handleResendSubmit} className="space-y-4" noValidate>
              <Input
                id="recovery-page-email"
                type="email"
                label="Seu e-mail"
                placeholder="voce@estudio.com.br"
                value={resendEmail}
                onChange={(e) => {
                  setResendEmail(e.target.value);
                  if (resendError) setResendError(null);
                }}
                error={resendError}
              />
              {resendSuccess && <Message variant="success">{resendSuccess}</Message>}
              <TurnstileWidget ref={turnstileRef} onToken={setTurnstileToken} />
              <div className="actions">
                <Button type="button" variant="secondary" onClick={() => navigate("/")}>
                  Novo envio
                </Button>
                <Button type="submit" variant="primary" loading={isSending}>
                  Enviar novo link
                </Button>
              </div>
            </form>
          )}
        </Panel>
      </div>
    </PageShell>
  );
}
