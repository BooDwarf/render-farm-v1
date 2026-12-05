import { Check, Download, Link2 } from "lucide-react";
import { useState } from "react";
import type { JobDetail } from "../api/types";
import { formatBrlFromCents, formatDateTimeBr, formatSecondsPt } from "../utils/format";
import { Button, LinkButton } from "./ui/Button";
import { KeyValueList } from "./ui/KeyValueList";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Progress } from "./ui/Progress";
import { Stepper } from "./ui/Stepper";

interface JobStatusProps {
  job: JobDetail;
  shareUrl: string | null;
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

export function JobStatusView({ job, shareUrl, onStartNewUpload }: JobStatusProps) {
  const [linkCopied, setLinkCopied] = useState(false);

  const totalFrames = job.frames.length || job.inspection?.total_frames || 0;
  const renderedFrames = job.frames.filter((f) => f.status === "RENDERED").length;
  const progressPct =
    job.status === "DONE"
      ? 100
      : totalFrames > 0
        ? Math.round((renderedFrames / totalFrames) * 100)
        : 0;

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
                Os arquivos deste pedido foram excluídos automaticamente após o prazo de 24 horas.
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
              <div className="overflow-x-auto">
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
                Disponível até {formatDateTimeBr(job.expires_at)}. Os arquivos são removidos
                automaticamente após 24 h.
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
