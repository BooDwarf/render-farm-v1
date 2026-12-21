import { AlertCircle, AlertTriangle, Check, Loader2 } from "lucide-react";
import type { JobDetail } from "../api/types";
import { formatBytes } from "../utils/format";
import { Button } from "./ui/Button";
import { KeyValueList } from "./ui/KeyValueList";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Stepper } from "./ui/Stepper";

interface InspectionReportProps {
  job: JobDetail;
  isStartingPreview: boolean;
  actionError: string | null;
  onStartPreview: () => void;
  onStartNewUpload: () => void;
}

interface ChecklistRow {
  id: string;
  state: "ok" | "warning" | "error";
  title: string;
  detail: string;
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

  const effectiveResX = report
    ? Math.round((report.resolution_x * report.resolution_percentage) / 100)
    : null;
  const effectiveResY = report
    ? Math.round((report.resolution_y * report.resolution_percentage) / 100)
    : null;

  const summaryItems = [
    {
      label: "Arquivo",
      value: (
        <span className="kv__filename" title={job.original_filename}>
          {job.original_filename}
        </span>
      ),
    },
    {
      label: "Tamanho",
      value: formatBytes(job.file_size_bytes),
    },
    {
      label: "Blender",
      value: report ? report.file_blender_version || report.blender_version : "Verificando",
    },
    {
      label: "Resolução",
      value: effectiveResX && effectiveResY ? `${effectiveResX} × ${effectiveResY}` : "—",
    },
    {
      label: "Quadros",
      value: report
        ? report.total_frames === 1
          ? "1 quadro"
          : `${report.total_frames} quadros`
        : "—",
    },
  ];

  if (isInspecting || !report) {
    return (
      <>
        <div className="pagehead">
          <p className="eyebrow">Etapa 2 de 5</p>
          <h1 className="h1">Analisando seu arquivo</h1>
          <p className="lead">
            Verificando motor Cycles, quadros, resolução e arquivos empacotados.
          </p>
        </div>

        <Stepper currentStep={2} />

        <div className="layout">
          <main className="layout__main">
            <Panel>
              <div className="flex items-center gap-3">
                <Loader2
                  size={18}
                  strokeWidth={1.5}
                  className="animate-spin"
                  style={{ color: "var(--accent)", flexShrink: 0 }}
                />
                <span style={{ color: "var(--text-2)" }}>
                  Lendo informações de <span className="mono">{job.original_filename}</span>
                </span>
              </div>
            </Panel>
          </main>

          <aside className="aside">
            <section className="sidecard" aria-label="Resumo do arquivo">
              <h2 className="h2">Resumo do arquivo</h2>
              <KeyValueList items={summaryItems} />
            </section>
          </aside>
        </div>
      </>
    );
  }

  const isCycles = report.render_engine === "CYCLES";
  const missingCount = report.missing_files?.length ?? 0;
  const physicsErrors = (report.unbaked_physics_warnings ?? []).filter(
    (item) => item.severity === "error",
  );
  const physicsWarnings = (report.unbaked_physics_warnings ?? []).filter(
    (item) => item.severity !== "error",
  );

  const checklist: ChecklistRow[] = [
    {
      id: "engine",
      state: isCycles ? "ok" : "error",
      title: isCycles ? "Cycles detectado" : "Motor de renderização incompatível",
      detail: isCycles
        ? `Blender ${report.file_blender_version || report.blender_version} · ${report.samples} amostras`
        : "Altere o motor da cena para Cycles nas propriedades de cena do Blender, salve e envie novamente.",
    },
    {
      id: "frames",
      state: report.total_frames > 0 ? "ok" : "error",
      title:
        report.total_frames === 1
          ? "1 quadro (imagem estática)"
          : `${report.total_frames} quadros (${report.frame_start} a ${report.frame_end})`,
      detail:
        report.total_frames === 1
          ? "Faremos uma prévia em escala reduzida para calcular o valor fechado do quadro final."
          : "Renderizaremos amostras espaçadas em qualidade final, já descontadas da entrega.",
    },
    {
      id: "resolution",
      state: report.output_format_overridden ? "warning" : "ok",
      title: `Resolução ${effectiveResX} × ${effectiveResY} · Saída em ${report.effective_output_format}`,
      detail: report.output_format_overridden
        ? `A cena estava configurada para vídeo (${report.file_format}). Os quadros serão entregues em sequência PNG dentro do .zip.`
        : `Escala da cena em ${report.resolution_percentage}%.`,
    },
    {
      id: "camera",
      state: report.has_camera ? "ok" : "error",
      title: report.has_camera ? "Câmera ativa encontrada" : "Nenhuma câmera ativa na cena",
      detail: report.has_camera
        ? "Pronto para renderização."
        : "Defina uma câmera ativa nas propriedades de cena do Blender, salve e envie novamente.",
    },
    {
      id: "assets",
      state: missingCount > 0 ? "error" : "ok",
      title:
        missingCount > 0
          ? `${missingCount} arquivo(s) externo(s) fora do .blend`
          : "Texturas e arquivos externos empacotados",
      detail:
        missingCount > 0
          ? "No Blender, acesse File > External Data > Pack Resources, salve o arquivo .blend e envie novamente."
          : "Nenhum arquivo ausente encontrado.",
    },
  ];

  if (physicsErrors.length > 0 || physicsWarnings.length > 0) {
    checklist.push({
      id: "physics",
      state: physicsErrors.length > 0 ? "error" : "warning",
      title:
        physicsErrors.length > 0
          ? "Cache externo de simulação ausente"
          : "Simulação sem bake salvo detectada",
      detail:
        physicsErrors.length > 0
          ? "Remova a dependência de cache externo em disco no Blender ou converta a simulação antes de enviar."
          : "O movimento pode variar entre quadros. Você pode continuar mesmo assim ou fazer o bake antes no Blender.",
    });
  }

  return (
    <>
      <div className="pagehead">
        <p className="eyebrow">Etapa 2 de 5</p>
        <h1 className="h1">Diagnóstico</h1>
        <p className="lead">
          <span className="mono">{job.original_filename}</span> ·{" "}
          <span style={{ whiteSpace: "nowrap" }}>{formatBytes(job.file_size_bytes)}</span>
        </p>
      </div>

      <Stepper currentStep={2} />

      <div className="layout">
        <main className="layout__main">
          <Panel>
            <div>
              <h2 className="h2">Verificação da cena</h2>
              <ul className="checklist">
                {checklist.map((item) => (
                  <li key={item.id} className="checklist__item">
                    <span style={{ marginTop: 2, flexShrink: 0 }}>
                      {item.state === "ok" && (
                        <Check size={16} strokeWidth={1.75} style={{ color: "var(--success)" }} />
                      )}
                      {item.state === "warning" && (
                        <AlertTriangle
                          size={16}
                          strokeWidth={1.75}
                          style={{ color: "var(--accent)" }}
                        />
                      )}
                      {item.state === "error" && (
                        <AlertCircle
                          size={16}
                          strokeWidth={1.75}
                          style={{ color: "var(--danger)" }}
                        />
                      )}
                    </span>
                    <div>
                      <p className="checklist__title">{item.title}</p>
                      <p className="checklist__detail">{item.detail}</p>
                    </div>
                  </li>
                ))}
              </ul>
            </div>

            {report.warnings.length > 0 && (
              <div className="space-y-3">
                {report.warnings.map((warning, idx) => (
                  <Message key={idx} variant="info">
                    {warning}
                  </Message>
                ))}
              </div>
            )}

            {isRejected && report.rejection_reasons.length > 0 && (
              <div className="space-y-3">
                {report.rejection_reasons.map((reason, idx) => (
                  <Message key={idx} variant="danger">
                    {reason}
                  </Message>
                ))}
              </div>
            )}

            {actionError && <Message variant="danger">{actionError}</Message>}

            <div className="actions actions--between">
              <Button type="button" variant="secondary" onClick={onStartNewUpload}>
                Enviar outro arquivo
              </Button>

              {!isRejected && (
                <Button
                  type="button"
                  variant="primary"
                  loading={isStartingPreview}
                  onClick={onStartPreview}
                >
                  Continuar
                </Button>
              )}
            </div>
          </Panel>
        </main>

        <aside className="aside">
          <section className="sidecard" aria-label="Resumo do arquivo">
            <h2 className="h2">Resumo do arquivo</h2>
            <KeyValueList items={summaryItems} />
          </section>
        </aside>
      </div>
    </>
  );
}
