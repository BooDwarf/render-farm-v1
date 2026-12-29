import { ArrowRight, ChevronDown, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ApiError,
  parseManualJobLink,
  requestRecoveryEmail,
  saveJobSession,
} from "../api/client";
import { useAppConfig } from "../context/AppConfigContext";
import { formatHoursPt } from "../utils/format";
import {
  clearRecentJobs,
  formatJobStatusLabelPt,
  formatTimeRemainingPt,
  listRecentJobs,
  RECENT_JOBS_UPDATED_EVENT,
  type RecentJobEntry,
} from "../utils/recentJobs";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "./TurnstileWidget";
import { Button } from "./ui/Button";
import { Input } from "./ui/Input";
import { Message } from "./ui/Message";

/** Ways back to an order: this browser's list, an access link by e-mail, or a pasted link. */
export function ResumeOrderModal({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const { config } = useAppConfig();
  const [recentJobs, setRecentJobs] = useState<RecentJobEntry[]>(() => listRecentJobs());

  // Email recovery state
  const [recoveryEmail, setRecoveryEmail] = useState("");
  const [recoveryError, setRecoveryError] = useState<string | null>(null);
  const [recoverySuccess, setRecoverySuccess] = useState<string | null>(null);
  const [isSendingRecovery, setIsSendingRecovery] = useState(false);
  const [recoveryTurnstileToken, setRecoveryTurnstileToken] = useState<string | null>(null);
  const recoveryTurnstileRef = useRef<TurnstileWidgetHandle | null>(null);

  // Manual link fallback state
  const [resumeLinkInput, setResumeLinkInput] = useState("");
  const [resumeLinkError, setResumeLinkError] = useState<string | null>(null);

  useEffect(() => {
    const syncRecent = () => setRecentJobs(listRecentJobs());
    window.addEventListener(RECENT_JOBS_UPDATED_EVENT, syncRecent);
    window.addEventListener("storage", syncRecent);
    return () => {
      window.removeEventListener(RECENT_JOBS_UPDATED_EVENT, syncRecent);
      window.removeEventListener("storage", syncRecent);
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const handleOpenRecentJob = (entry: RecentJobEntry) => {
    saveJobSession(entry.jobId, entry.accessToken);
    onClose();
    navigate(`/jobs/${entry.jobId}`);
  };

  const handleClearRecent = () => {
    clearRecentJobs();
    setRecentJobs([]);
  };

  const handleRecoveryEmailSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setRecoveryError(null);
    setRecoverySuccess(null);

    const trimmed = recoveryEmail.trim().toLowerCase();
    if (!trimmed || !trimmed.includes("@") || !trimmed.split("@")[1]?.includes(".")) {
      setRecoveryError("Informe um endereço de e-mail válido.");
      return;
    }
    if (isTurnstileEnabled() && !recoveryTurnstileToken) {
      setRecoveryError(TURNSTILE_PENDING_MESSAGE);
      return;
    }

    setIsSendingRecovery(true);
    try {
      const res = await requestRecoveryEmail(trimmed, recoveryTurnstileToken);
      setRecoverySuccess(res.message);
    } catch (err) {
      if (err instanceof ApiError) {
        setRecoveryError(err.message);
      } else {
        setRecoveryError("Não foi possível enviar o link agora. Tente novamente.");
      }
    } finally {
      setIsSendingRecovery(false);
      recoveryTurnstileRef.current?.reset();
    }
  };

  const handleResumeSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setResumeLinkError(null);
    const trimmed = resumeLinkInput.trim();
    if (!trimmed) {
      setResumeLinkError("Cole o link completo do pedido.");
      return;
    }
    const parsed = parseManualJobLink(trimmed);
    if (!parsed) {
      setResumeLinkError("Esse link não parece ser de um pedido válido.");
      return;
    }
    if (parsed.token) {
      saveJobSession(parsed.jobId, parsed.token);
    }
    onClose();
    setResumeLinkInput("");
    navigate(
      parsed.token
        ? `/jobs/${parsed.jobId}#token=${encodeURIComponent(parsed.token)}`
        : `/jobs/${parsed.jobId}`,
    );
  };

  return (
    <div className="overlay" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Retomar pedido"
        className="overlay__box overlay__box--narrow"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="overlay__header">
          <span>Retomar pedido</span>
          <button
            type="button"
            aria-label="Fechar janela"
            className="btn btn--secondary"
            style={{ height: 36, width: 36, padding: 0 }}
            onClick={onClose}
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>
        <div className="overlay__body">
          <div className="modal-stack">
            <section className="modal-section" aria-label="Pedidos salvos neste navegador">
              <div className="modal-section__head">
                <h3 className="label">Neste navegador</h3>
                {recentJobs.length > 0 && (
                  <button
                    type="button"
                    className="btn btn--ghost"
                    style={{ height: "auto", padding: 0, fontSize: 13 }}
                    onClick={handleClearRecent}
                  >
                    Limpar lista deste dispositivo
                  </button>
                )}
              </div>

              {recentJobs.length > 0 ? (
                <div className="recent-jobs">
                  {recentJobs.map((item) => (
                    <button
                      key={item.jobId}
                      type="button"
                      className="recent-job"
                      onClick={() => handleOpenRecentJob(item)}
                    >
                      <div className="recent-job__main">
                        <span className="recent-job__name mono" title={item.filename}>
                          {item.filename}
                        </span>
                        <span className="recent-job__meta">
                          <span className="mono">{item.jobId.slice(0, 8)}</span>
                          <span>·</span>
                          <span>{formatJobStatusLabelPt(item.status)}</span>
                          <span>·</span>
                          <span>{formatTimeRemainingPt(item.expiresAt)}</span>
                        </span>
                      </div>
                      <ArrowRight
                        size={16}
                        strokeWidth={1.5}
                        className="recent-job__arrow"
                        aria-hidden="true"
                      />
                    </button>
                  ))}
                </div>
              ) : (
                <p className="caption">Nenhum pedido ativo salvo neste navegador.</p>
              )}
            </section>

            {config.email_enabled && (
              <>
                <hr className="divider" />

                <section className="modal-section" aria-label="Receber meus pedidos por e-mail">
                  <h3 className="label">Receber meus pedidos por e-mail</h3>
                  <p style={{ margin: 0, fontSize: 14, color: "var(--text-2)" }}>
                    Fechou a aba ou trocou de aparelho? Enviamos um link de acesso para os seus
                    pedidos ativos.
                  </p>
                  <form onSubmit={handleRecoveryEmailSubmit} className="space-y-3" noValidate>
                    <Input
                      id="recovery-email"
                      type="email"
                      label="E-mail usado no envio"
                      placeholder="voce@estudio.com.br"
                      value={recoveryEmail}
                      onChange={(e) => {
                        setRecoveryEmail(e.target.value);
                        if (recoveryError) setRecoveryError(null);
                      }}
                      error={recoveryError}
                    />
                    {recoverySuccess && <Message variant="success">{recoverySuccess}</Message>}
                    <TurnstileWidget
                      ref={recoveryTurnstileRef}
                      onToken={setRecoveryTurnstileToken}
                    />
                    <div className="actions">
                      <Button type="submit" variant="primary" loading={isSendingRecovery}>
                        Enviar link de acesso
                      </Button>
                    </div>
                  </form>
                </section>
              </>
            )}

            <details className="faq-item modal-manual">
              <summary>
                <span>Colar link do pedido</span>
                <ChevronDown size={16} strokeWidth={1.5} />
              </summary>
              <form onSubmit={handleResumeSubmit} className="space-y-3" style={{ marginTop: 12 }}>
                <Input
                  id="resume-link"
                  name="rf_manual_link_paste"
                  type="text"
                  autoComplete="off"
                  spellCheck={false}
                  label="Link do pedido"
                  placeholder="https://.../jobs/...#token=..."
                  helper={`O link funciona por até ${formatHoursPt(config.retention_hours)}.`}
                  value={resumeLinkInput}
                  onChange={(e) => {
                    setResumeLinkInput(e.target.value);
                    if (resumeLinkError) setResumeLinkError(null);
                  }}
                  error={resumeLinkError}
                />
                <div className="actions">
                  <Button type="submit" variant="secondary">
                    Abrir pedido
                  </Button>
                </div>
              </form>
            </details>
          </div>
        </div>
      </div>
    </div>
  );
}
