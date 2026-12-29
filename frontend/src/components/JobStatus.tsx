import { Check, Download, Link2 } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, requestAuthOtp, verifyAuthOtp } from "../api/client";
import type { ClaimJobPayload, JobDetail } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useAppConfig } from "../context/AppConfigContext";
import { formatBrlFromCents, formatDateTimeBr, formatHoursPt, formatSecondsPt } from "../utils/format";
import { listRecentJobs } from "../utils/recentJobs";
import { FramePlayer } from "./FramePlayer";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "./TurnstileWidget";
import { Button, LinkButton } from "./ui/Button";
import { Input } from "./ui/Input";
import { KeyValueList } from "./ui/KeyValueList";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Progress } from "./ui/Progress";
import { Stepper } from "./ui/Stepper";

interface JobStatusProps {
  job: JobDetail;
  shareUrl: string | null;
  accessToken?: string | null;
  onStartNewUpload: () => void;
}

const HEADLINE_BY_STATUS: Record<string, string> = {
  PAID: "Na fila",
  QUEUED: "Na fila",
  RENDERING: "Renderizando seus quadros",
  PACKAGING: "Preparando seus arquivos",
  DONE: "Concluído",
  PAUSED_BUDGET_CAP: "Tempo contratado atingido",
  FAILED: "Não foi possível concluir",
  EXPIRED: "Arquivos removidos",
};

export function JobStatusView({
  job,
  shareUrl,
  accessToken = null,
  onStartNewUpload,
}: JobStatusProps) {
  const { user, setUser } = useAuth();
  const { config } = useAppConfig();
  const [linkCopied, setLinkCopied] = useState(false);

  // Post-delivery 10-second passwordless account CTA state (Tela 5b)
  const [ctaStep, setCtaStep] = useState<"idle" | "otp" | "done">("idle");
  const [otpCode, setOtpCode] = useState("");
  const [ctaBusy, setCtaBusy] = useState(false);
  const [ctaError, setCtaError] = useState<string | null>(null);
  const [ctaInfo, setCtaInfo] = useState<string | null>(null);
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileWidgetHandle | null>(null);

  const handleSendQuickOtp = async () => {
    setCtaError(null);
    setCtaInfo(null);
    if (isTurnstileEnabled() && !turnstileToken) {
      setCtaError(TURNSTILE_PENDING_MESSAGE);
      return;
    }
    setCtaBusy(true);
    try {
      const res = await requestAuthOtp(job.customer_email, turnstileToken);
      setCtaInfo(res.message);
      setCtaStep("otp");
    } catch (err) {
      setCtaError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível enviar o código agora. Tente novamente.",
      );
    } finally {
      setCtaBusy(false);
      turnstileRef.current?.reset();
    }
  };

  const handleVerifyQuickOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setCtaError(null);
    const digits = otpCode.replace(/\D/g, "");
    if (digits.length !== 6) {
      setCtaError("Digite o código de 6 dígitos enviado para o seu e-mail.");
      return;
    }

    const claimMap = new Map<string, string>();
    for (const item of listRecentJobs()) {
      claimMap.set(item.jobId, item.accessToken);
    }
    if (accessToken) {
      claimMap.set(job.id, accessToken);
    }
    const claimJobs: ClaimJobPayload[] = Array.from(claimMap.entries()).map(
      ([job_id, access_token]) => ({ job_id, access_token }),
    );

    setCtaBusy(true);
    try {
      const res = await verifyAuthOtp(job.customer_email, digits, claimJobs);
      setUser(res.user);
      setCtaStep("done");
    } catch (err) {
      setCtaError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível confirmar o código. Tente novamente.",
      );
    } finally {
      setCtaBusy(false);
    }
  };

  const totalFrames = job.frames.length || job.inspection?.total_frames || 0;
  const renderedFrames = job.frames.filter((f) => f.status === "RENDERED").length;
  const progressPct =
    job.status === "DONE"
      ? 100
      : totalFrames > 0
        ? Math.round((renderedFrames / totalFrames) * 100)
        : 0;

  const finishedFrames = job.frames.flatMap((frame) =>
    frame.image_url ? [{ number: frame.frame_number, url: frame.image_url }] : [],
  );

  const isDone = job.status === "DONE";
  const isPausedCap = job.status === "PAUSED_BUDGET_CAP";
  const isFailed = job.status === "FAILED";
  const isExpired = job.status === "EXPIRED";
  const isActive = ["PAID", "QUEUED", "RENDERING", "PACKAGING"].includes(job.status);

  const shortJobId = job.id.slice(0, 8);
  const paidCents = job.latest_payment?.amount_cents ?? job.quoted_price_cents;

  const handleCopyLink = async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setLinkCopied(true);
      setTimeout(() => setLinkCopied(false), 2500);
    } catch {
      // Clipboard blocked
    }
  };

  const orderSummaryItems = [
    {
      label: "Arquivo",
      value: (
        <span className="kv__filename" title={job.original_filename}>
          {job.original_filename}
        </span>
      ),
    },
    {
      label: "Pedido",
      value: <span className="mono">{shortJobId}</span>,
    },
    {
      label: "Quadros",
      value: totalFrames > 0 ? `${renderedFrames} de ${totalFrames}` : "—",
    },
    {
      label: "Valor pago",
      value: formatBrlFromCents(paidCents),
    },
  ];

  const doneSummaryItems = [
    {
      label: "Arquivo",
      value: (
        <span className="kv__filename" title={job.original_filename}>
          {job.original_filename}
        </span>
      ),
    },
    {
      label: "Pedido",
      value: <span className="mono">{shortJobId}</span>,
    },
    {
      label: "Valor pago",
      value: formatBrlFromCents(paidCents),
    },
  ];

  return (
    <>
      <div className="pagehead">
        <p className="eyebrow">Etapa 5 de 5</p>
        <h1 className="h1">{HEADLINE_BY_STATUS[job.status] || "Acompanhamento"}</h1>
        <p className="lead">
          <span className="mono">{job.original_filename}</span>
        </p>
      </div>

      <Stepper currentStep={5} />

      <div className="layout">
        <main className="layout__main">
          <Panel>
            {/* Single allowed exclamation mark in the entire app */}
            {isDone && <Message variant="success">Renderização concluída!</Message>}

            {finishedFrames.length > 0 && <FramePlayer frames={finishedFrames} />}

            {job.is_sample && isActive && (
              <p className="caption">
                Cena de exemplo: os quadros já foram renderizados com o Blender e são entregues aqui
                em ritmo acelerado. O tempo de cada quadro na tabela é o real.
              </p>
            )}

            {isPausedCap && (
              <Message variant="info">
                O tempo máximo contratado foi atingido. Os quadros já finalizados foram preservados
                e não há cobrança adicional.
              </Message>
            )}

            {isFailed && (
              <Message variant="danger">
                {job.error_message || "Não foi possível concluir a renderização deste arquivo."}
              </Message>
            )}

            {isExpired && (
              <p style={{ margin: 0, color: "var(--text-2)" }}>
                Os arquivos deste pedido foram excluídos automaticamente após o prazo de{" "}
                {formatHoursPt(config.retention_hours)}.
              </p>
            )}

            {totalFrames > 0 && !isExpired && (
              <Progress
                label={`${renderedFrames} de ${totalFrames} ${totalFrames === 1 ? "quadro" : "quadros"}`}
                percent={progressPct}
                done={isDone}
              />
            )}

            {job.frames.length > 0 && !isExpired && (
              <div className="frames-table">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Quadro</th>
                      <th>Situação</th>
                      <th>Observação</th>
                    </tr>
                  </thead>
                  <tbody>
                    {job.frames.map((frame) => {
                      const isRendered = frame.status === "RENDERED";
                      const isFrameFailed = frame.status === "FAILED";
                      const note =
                        frame.is_sample && isRendered
                          ? "Já pronto da prévia"
                          : frame.pure_render_sec != null
                            ? formatSecondsPt(frame.pure_render_sec)
                            : "—";

                      return (
                        <tr key={frame.frame_number}>
                          <td>Quadro {frame.frame_number}</td>
                          <td style={{ color: "var(--text-2)" }}>
                            {isRendered ? (
                              <span className="inline-flex items-center gap-1.5">
                                <Check
                                  size={16}
                                  strokeWidth={1.75}
                                  style={{ color: "var(--success)" }}
                                />
                                Pronto
                              </span>
                            ) : isFrameFailed ? (
                              <span style={{ color: "var(--danger)" }}>Erro</span>
                            ) : (
                              "Pendente"
                            )}
                          </td>
                          <td style={{ color: "var(--text-3)" }}>{note}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            <hr className="divider" />

            <div className="space-y-3">
              {isActive && (
                <Message variant="info">
                  Você pode fechar esta página; o link do pedido continua funcionando.
                </Message>
              )}

              <div className="flex flex-wrap items-center gap-4">
                {isDone && shareUrl && (
                  <Button
                    type="button"
                    variant="ghost"
                    style={{ paddingLeft: 0 }}
                    onClick={handleCopyLink}
                  >
                    <Link2 size={16} strokeWidth={1.5} />
                    {linkCopied ? "Link copiado" : "Copiar link do pedido"}
                  </Button>
                )}

                {(isDone || isPausedCap || isFailed || isExpired) && (
                  <Button
                    type="button"
                    variant="ghost"
                    style={{ paddingLeft: 0 }}
                    onClick={onStartNewUpload}
                  >
                    Iniciar novo render
                  </Button>
                )}
              </div>
            </div>
          </Panel>

          {isDone && config.email_enabled && (!user || ctaStep === "done") && (
            <section
              className="sidecard post-render-cta"
              aria-label="Salvar histórico da conta"
            >
              {ctaStep === "done" ? (
                <div className="space-y-3">
                  <Message variant="success">
                    Conta confirmada. Este pedido foi salvo em Meus pedidos.
                  </Message>
                  <div>
                    <Link to="/conta/pedidos" className="btn btn--secondary">
                      Abrir Meus pedidos
                    </Link>
                  </div>
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="space-y-1">
                    <h2 className="h2" style={{ marginBottom: 4 }}>
                      Guarde seu histórico sem senha
                    </h2>
                    <p style={{ margin: 0, fontSize: 14, lineHeight: "20px", color: "var(--text-2)" }}>
                      Guarde seu histórico e ganhe agilidade nos próximos renders: crie sua conta
                      sem senha usando o e-mail deste pedido (
                      <span className="mono">{job.customer_email}</span>).
                    </p>
                  </div>

                  {ctaStep === "idle" ? (
                    <div className="space-y-3">
                      {ctaError && <Message variant="danger">{ctaError}</Message>}
                      <div>
                        <Button
                          type="button"
                          variant="secondary"
                          loading={ctaBusy}
                          onClick={() => void handleSendQuickOtp()}
                        >
                          Criar conta com 1 código no e-mail
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <form onSubmit={handleVerifyQuickOtp} className="space-y-3" noValidate>
                      {ctaInfo && <Message variant="success">{ctaInfo}</Message>}
                      <Input
                        id="quick-otp-code"
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        maxLength={6}
                        label="Código de 6 dígitos"
                        placeholder="000000"
                        className="mono otp-input"
                        value={otpCode}
                        onChange={(e) => {
                          setOtpCode(e.target.value.replace(/\D/g, "").slice(0, 6));
                          if (ctaError) setCtaError(null);
                        }}
                        error={ctaError}
                      />
                      <div className="actions actions--between">
                        <Button
                          type="button"
                          variant="ghost"
                          style={{ paddingLeft: 0 }}
                          disabled={ctaBusy}
                          onClick={() => void handleSendQuickOtp()}
                        >
                          Reenviar código
                        </Button>
                        <Button type="submit" variant="primary" loading={ctaBusy}>
                          Confirmar código
                        </Button>
                      </div>
                    </form>
                  )}

                  <TurnstileWidget ref={turnstileRef} onToken={setTurnstileToken} />
                </div>
              )}
            </section>
          )}
        </main>

        <aside className="aside">
          {isDone || (isPausedCap && job.output_download_url) ? (
            <section className="quote" aria-label="Download dos quadros">
              <p className="label">{isDone ? "ARQUIVOS PRONTOS" : "QUADROS PRESERVADOS"}</p>
              <p className="price">
                {isDone ? totalFrames : renderedFrames}{" "}
                {(isDone ? totalFrames : renderedFrames) === 1 ? "quadro" : "quadros"}
              </p>
              <p className="quote__note">
                Disponível até {formatDateTimeBr(job.expires_at)}. Depois disso os arquivos
                são apagados.
              </p>

              <KeyValueList items={doneSummaryItems} />

              {job.output_download_url && (
                <LinkButton href={job.output_download_url} download variant="primary">
                  <Download size={16} strokeWidth={1.75} />
                  {isDone ? "Baixar quadros (.zip)" : "Baixar quadros prontos (.zip)"}
                </LinkButton>
              )}
            </section>
          ) : (
            <section className="sidecard" aria-label="Resumo do pedido">
              <h2 className="h2">Resumo do pedido</h2>
              <KeyValueList items={orderSummaryItems} />

              {shareUrl && !isExpired && (
                <Button
                  type="button"
                  variant="secondary"
                  block
                  style={{ marginTop: 20 }}
                  onClick={handleCopyLink}
                >
                  <Link2 size={16} strokeWidth={1.5} />
                  {linkCopied ? "Link copiado" : "Copiar link do pedido"}
                </Button>
              )}
            </section>
          )}
        </aside>
      </div>
    </>
  );
}
