import { X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { JobDetail, JobFrameItem } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents, formatDurationSec, formatSecondsPt } from "../utils/format";
import { Button } from "./ui/Button";
import { KeyValueList } from "./ui/KeyValueList";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Progress } from "./ui/Progress";
import { Stepper } from "./ui/Stepper";

interface PreviewApprovalProps {
  job: JobDetail;
  isCreatingPix: boolean;
  isPayingWithCredits?: boolean;
  actionError: string | null;
  onGeneratePix: () => void;
  onPayWithCredits?: () => void;
}

export function PreviewApproval({
  job,
  isCreatingPix,
  isPayingWithCredits = false,
  actionError,
  onGeneratePix,
  onPayWithCredits,
}: PreviewApprovalProps) {
  const { user } = useAuth();
  const [zoomFrame, setZoomFrame] = useState<JobFrameItem | null>(null);

  const isPreviewing = job.status === "PREVIEWING";
  const report = job.inspection;
  const sampleFrames = job.frames.filter((f) => f.is_sample);
  const renderedSampleFrames = sampleFrames.filter((f) => f.status === "RENDERED");
  const previewImages = sampleFrames.filter((f) => f.watermarked_url);
  const totalFrames = report?.total_frames ?? job.frames.length;
  const isStill = totalFrames === 1;
  const remainingFrames = isStill ? 1 : Math.max(0, totalFrames - renderedSampleFrames.length);

  const effectiveResX = report
    ? Math.round((report.resolution_x * report.resolution_percentage) / 100)
    : null;
  const effectiveResY = report
    ? Math.round((report.resolution_y * report.resolution_percentage) / 100)
    : null;

  const sceneSummaryLine = report
    ? [
        report.render_engine === "CYCLES" ? "Cycles" : report.render_engine,
        `Blender ${report.file_blender_version || report.blender_version}`,
        effectiveResX && effectiveResY ? `${effectiveResX} × ${effectiveResY}` : null,
        totalFrames === 1 ? "1\u00A0quadro" : `${totalFrames}\u00A0quadros`,
      ]
        .filter(Boolean)
        .join(" · ")
    : job.original_filename;

  if (isPreviewing) {
    const doneSamples = sampleFrames.filter(
      (f) => f.watermarked_url || f.status === "RENDERED",
    ).length;
    const expectedSamples = job.sample_frames?.length || sampleFrames.length || 1;
    const pct = Math.max(10, Math.round((doneSamples / expectedSamples) * 100));

    return (
      <>
        <div className="pagehead">
          <p className="eyebrow">Etapa 3 de 5</p>
          <h1 className="h1">Gerando prévias</h1>
          <p className="lead">{sceneSummaryLine}</p>
        </div>

        <Stepper currentStep={3} />

        <div className="layout">
          <main className="layout__main">
            <Panel>
              <Progress
                label={`${doneSamples} de ${expectedSamples} quadros de amostra`}
                percent={pct}
              />
              <p className="caption" style={{ color: "var(--text-2)" }}>
                Medindo o tempo real de renderização para calcular o valor fechado. Esta página
                atualiza automaticamente.
              </p>
            </Panel>
          </main>

          <aside className="aside">
            <section className="sidecard" aria-label="Resumo do arquivo">
              <h2 className="h2">Resumo do arquivo</h2>
              <KeyValueList
                items={[
                  {
                    label: "Arquivo",
                    value: (
                      <span className="kv__filename" title={job.original_filename}>
                        {job.original_filename}
                      </span>
                    ),
                  },
                  {
                    label: "Resolução",
                    value:
                      effectiveResX && effectiveResY
                        ? `${effectiveResX} × ${effectiveResY}`
                        : "—",
                  },
                  {
                    label: "Amostras",
                    value: report ? String(report.samples) : "—",
                  },
                  {
                    label: "Quadros",
                    value: totalFrames === 1 ? "1 quadro" : `${totalFrames} quadros`,
                  },
                ]}
              />
            </section>
          </aside>
        </div>
      </>
    );
  }

  const kvItems = [
    {
      label: "Tempo por quadro",
      value: formatSecondsPt(job.pure_render_sec_per_frame),
    },
    {
      label: "Quadros já prontos",
      value: isStill ? "Prévia em 25%" : `${renderedSampleFrames.length} de ${totalFrames}`,
    },
    {
      label: "Quadros restantes",
      value: String(remainingFrames),
    },
    {
      label: "Tempo máximo contratado",
      value: formatDurationSec(job.max_budget_sec),
    },
  ];

  return (
    <>
      <div className="pagehead">
        <p className="eyebrow">Etapa 3 de 5</p>
        <h1 className="h1">Prévias e orçamento</h1>
        <p className="lead">{sceneSummaryLine}</p>
      </div>

      <Stepper currentStep={3} />

      <div className="layout">
        <main className="layout__main">
          <Panel>
            <div>
              <h2 className="h2">Prévias da cena</h2>
              <p className="caption">
                Clique em qualquer quadro para ampliar e conferir luz, câmera e materiais.
              </p>
            </div>

            {previewImages.length > 0 && (
              <div
                className={
                  previewImages.length === 1 ? "previews previews--single" : "previews"
                }
              >
                {previewImages.map((frame) => (
                  <button
                    key={frame.frame_number}
                    type="button"
                    className="preview"
                    onClick={() => setZoomFrame(frame)}
                  >
                    <figure style={{ margin: 0 }}>
                      <div className="preview__frame">
                        <img
                          src={frame.watermarked_url!}
                          alt={`Prévia do quadro ${frame.frame_number}`}
                        />
                      </div>
                      <figcaption>
                        <b>Quadro {frame.frame_number}</b>
                        {frame.pure_render_sec != null && (
                          <span>{formatSecondsPt(frame.pure_render_sec)}</span>
                        )}
                      </figcaption>
                    </figure>
                  </button>
                ))}
              </div>
            )}

            {!isStill && renderedSampleFrames.length > 0 && (
              <Message variant="success">
                {renderedSampleFrames.length}{" "}
                {renderedSampleFrames.length === 1
                  ? "quadro limpo da prévia já está salvo e não será cobrado de novo."
                  : "quadros limpos da prévia já estão salvos e não serão cobrados de novo."}
              </Message>
            )}

            {actionError && <Message variant="danger">{actionError}</Message>}
          </Panel>
        </main>

        <aside className="aside">
          <section className="quote" aria-label="Resumo do orçamento">
            <p className="label">VALOR FECHADO</p>
            <p className="price">{formatBrlFromCents(job.quoted_price_cents)}</p>
            <p className="quote__note">Você nunca paga além do valor fechado.</p>

            <KeyValueList items={kvItems} />

            {user &&
            onPayWithCredits &&
            job.quoted_price_cents != null &&
            user.credit_balance_centavos >= job.quoted_price_cents ? (
              <>
                <Button
                  type="button"
                  variant="primary"
                  loading={isPayingWithCredits}
                  disabled={isCreatingPix}
                  onClick={onPayWithCredits}
                >
                  Pagar com créditos ({formatBrlFromCents(job.quoted_price_cents)})
                </Button>
                <p className="caption">
                  Seu saldo atual: {formatBrlFromCents(user.credit_balance_centavos)} (restará{" "}
                  {formatBrlFromCents(user.credit_balance_centavos - job.quoted_price_cents)}).
                </p>
                <button
                  type="button"
                  className="quote__sublink"
                  disabled={isCreatingPix || isPayingWithCredits}
                  onClick={onGeneratePix}
                >
                  {isCreatingPix ? "Gerando Pix..." : "Ou pagar este pedido via Pix avulso"}
                </button>
              </>
            ) : (
              <>
                <Button
                  type="button"
                  variant="primary"
                  loading={isCreatingPix}
                  onClick={onGeneratePix}
                >
                  Aprovar e pagar com Pix
                </Button>

                {user ? (
                  <p className="caption">
                    Saldo atual: {formatBrlFromCents(user.credit_balance_centavos)}.{" "}
                    <Link to="/conta/creditos" className="quote__inline-link">
                      Recarregar créditos
                    </Link>
                  </p>
                ) : (
                  <p className="caption">
                    Liberação automática após o Pix. Arquivos disponíveis por 24 h.
                  </p>
                )}
              </>
            )}
          </section>
        </aside>
      </div>

      {zoomFrame && zoomFrame.watermarked_url && (
        <div className="overlay" onClick={() => setZoomFrame(null)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`Prévia do quadro ${zoomFrame.frame_number}`}
            className="overlay__box"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="overlay__header">
              <span>
                Quadro {zoomFrame.frame_number}
                {zoomFrame.pure_render_sec != null
                  ? ` · ${formatSecondsPt(zoomFrame.pure_render_sec)}`
                  : ""}
              </span>
              <button
                type="button"
                aria-label="Fechar prévia ampliada"
                className="btn btn--secondary"
                style={{ height: 36, width: 36, padding: 0 }}
                onClick={() => setZoomFrame(null)}
              >
                <X size={16} strokeWidth={1.5} />
              </button>
            </div>
            <img
              src={zoomFrame.watermarked_url}
              alt={`Prévia ampliada do quadro ${zoomFrame.frame_number}`}
              className="overlay__img"
            />
          </div>
        </div>
      )}
    </>
  );
}
