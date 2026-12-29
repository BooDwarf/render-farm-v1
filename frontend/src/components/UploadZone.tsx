import { File, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  confirmUpload,
  createJob,
  inspectJob,
  saveJobSession,
  startPreview,
  uploadToPresignedUrl,
} from "../api/client";
import { useAppConfig } from "../context/AppConfigContext";
import { useAuth } from "../context/AuthContext";
import { formatBytes, formatHoursPt } from "../utils/format";
import { saveRecentJob } from "../utils/recentJobs";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "./TurnstileWidget";
import { Button } from "./ui/Button";
import { Input } from "./ui/Input";
import { Message } from "./ui/Message";
import { Panel } from "./ui/Panel";
import { Progress } from "./ui/Progress";

type UploadPhase =
  | "idle"
  | "creating"
  | "uploading"
  | "confirming"
  | "inspecting"
  | "starting_preview";

interface UploadZoneProps {
  onJobReady: (jobId: string, accessToken: string, initialError?: string) => void;
}

export function UploadZone({ onJobReady }: UploadZoneProps) {
  const { user } = useAuth();
  const { config } = useAppConfig();
  const sizeLimit = formatBytes(config.max_upload_size_bytes);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const turnstileRef = useRef<TurnstileWidgetHandle | null>(null);
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const [customerEmail, setCustomerEmail] = useState(user?.email ?? "");
  const [emailError, setEmailError] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [phase, setPhase] = useState<UploadPhase>("idle");
  const [uploadPercent, setUploadPercent] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (user?.email && !customerEmail) {
      setCustomerEmail(user.email);
    }
  }, [user, customerEmail]);

  const validateAndPickFile = (file: File | null) => {
    setError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }

    const lower = file.name.toLowerCase();
    if (lower.endsWith(".zip")) {
      setSelectedFile(null);
      setError(
        "Arquivos .zip não são aceitos. No Blender, empacote as texturas em File > External Data > Pack Resources e envie apenas o arquivo .blend.",
      );
      return;
    }
    if (!lower.endsWith(".blend")) {
      setSelectedFile(null);
      setError("Formato não aceito. Envie um arquivo .blend salvo no Blender com Cycles.");
      return;
    }
    if (file.size <= 0) {
      setSelectedFile(null);
      setError("O arquivo selecionado está vazio.");
      return;
    }
    if (file.size > config.max_upload_size_bytes) {
      setSelectedFile(null);
      setError(`O arquivo tem ${formatBytes(file.size)} e ultrapassa o limite de ${sizeLimit}.`);
      return;
    }
    setSelectedFile(file);
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setEmailError(null);

    if (!selectedFile) {
      setError("Escolha um arquivo .blend para continuar.");
      return;
    }

    const trimmedEmail = customerEmail.trim().toLowerCase();
    if (!trimmedEmail || !trimmedEmail.includes("@") || !trimmedEmail.split("@")[1]?.includes(".")) {
      setEmailError("Informe um endereço de e-mail válido.");
      return;
    }

    if (isTurnstileEnabled() && !turnstileToken) {
      setError(TURNSTILE_PENDING_MESSAGE);
      return;
    }

    try {
      setPhase("creating");
      setUploadPercent(0);

      const created = await createJob({
        customerEmail: trimmedEmail,
        originalFilename: selectedFile.name,
        fileSizeBytes: selectedFile.size,
        turnstileToken,
      });
      // Turnstile tokens are single-use: always request a fresh one for the next attempt
      turnstileRef.current?.reset();

      saveJobSession(created.job_id, created.access_token);
      saveRecentJob({
        jobId: created.job_id,
        filename: created.original_filename,
        status: created.status,
        createdAt: new Date().toISOString(),
        expiresAt: created.expires_at,
        accessToken: created.access_token,
      });

      setPhase("uploading");
      await uploadToPresignedUrl(
        created.upload.url,
        selectedFile,
        created.upload.headers,
        (pct) => {
          setUploadPercent(pct);
        },
      );

      setPhase("confirming");
      await confirmUpload(created.job_id, created.access_token);

      setPhase("inspecting");
      const inspected = await inspectJob(created.job_id, created.access_token);
      saveRecentJob({
        jobId: created.job_id,
        filename: created.original_filename,
        status: inspected.status,
        createdAt: new Date().toISOString(),
        expiresAt: created.expires_at,
        accessToken: created.access_token,
      });

      const report = inspected.inspection;
      const hasWarnings =
        (report.warnings?.length ?? 0) > 0 ||
        (report.unbaked_physics_warnings?.length ?? 0) > 0 ||
        report.output_format_overridden === true;
      const isCleanInspection =
        inspected.accepted && inspected.status === "INSPECTED" && !hasWarnings;

      if (isCleanInspection) {
        setPhase("starting_preview");
        try {
          const started = await startPreview(created.job_id, created.access_token);
          saveRecentJob({
            jobId: created.job_id,
            filename: created.original_filename,
            status: started.status,
            createdAt: new Date().toISOString(),
            expiresAt: created.expires_at,
            accessToken: created.access_token,
          });
        } catch (previewErr) {
          const previewMsg =
            previewErr instanceof Error
              ? previewErr.message
              : "Não foi possível iniciar a prévia automaticamente.";
          onJobReady(created.job_id, created.access_token, previewMsg);
          return;
        }
      }

      onJobReady(created.job_id, created.access_token);
    } catch (err) {
      setPhase("idle");
      turnstileRef.current?.reset();
      if (err instanceof ApiError) {
        setError(err.message);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Não foi possível concluir o envio. Tente novamente.");
      }
    }
  };

  const isBusy = phase !== "idle";

  const phaseLabel: Record<UploadPhase, string> = {
    idle: "",
    creating: "Preparando envio",
    uploading: "Enviando arquivo .blend",
    confirming: "Verificando integridade do arquivo",
    inspecting: "Analisando cena no Blender",
    starting_preview: "Cena aprovada. Gerando prévias e calculando orçamento",
  };

  const progressPercent =
    phase === "creating"
      ? 10
      : phase === "uploading"
        ? Math.max(12, Math.round(uploadPercent * 0.7))
        : phase === "confirming"
          ? 78
          : phase === "inspecting"
            ? 88
            : 96;

  return (
    <form onSubmit={handleSubmit} noValidate>
      <Panel className="upload-panel">
        <div className="panel-heading">
          <div>
            <p className="label">Etapa 1 de 5 · Envio</p>
            <h2 className="h2">Comece pela sua cena</h2>
          </div>
          <span className="panel-heading__meta">.blend · até {sizeLimit}</span>
        </div>

        <div className="space-y-3">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              if (!isBusy) setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              if (isBusy) return;
              validateAndPickFile(e.dataTransfer.files?.[0] ?? null);
            }}
            onClick={() => !isBusy && inputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if ((e.key === "Enter" || e.key === " ") && !isBusy) {
                e.preventDefault();
                inputRef.current?.click();
              }
            }}
            className={`dropzone ${isDragging ? "dropzone--over" : ""}`}
            style={isBusy ? { pointerEvents: "none", opacity: 0.65 } : undefined}
          >
            <input
              ref={inputRef}
              type="file"
              accept=".blend"
              className="hidden"
              onChange={(e) => validateAndPickFile(e.target.files?.[0] ?? null)}
            />

            {selectedFile ? (
              <>
                <File
                  size={24}
                  strokeWidth={1.5}
                  style={{ color: "var(--accent)", flexShrink: 0 }}
                  aria-hidden="true"
                />
                <strong className="mono">{selectedFile.name}</strong>
                <p className="dropzone__hint">
                  {formatBytes(selectedFile.size)} · Clique ou arraste outro arquivo para trocar
                </p>
              </>
            ) : (
              <>
                <Upload
                  size={24}
                  strokeWidth={1.5}
                  style={{ color: "var(--text-2)", flexShrink: 0 }}
                  aria-hidden="true"
                />
                <strong>Arraste o arquivo .blend aqui ou clique para escolher</strong>
                <p className="dropzone__hint">
                  Empacote texturas externas no Blender antes de enviar: File &gt; External Data
                  &gt; Pack Resources.
                </p>
              </>
            )}
          </div>

          <p className="caption">Até {sizeLimit} · Apenas Cycles · Arquivos removidos após{" "}
            {formatHoursPt(config.retention_hours)}</p>
        </div>

        <Input
          id="customer-email"
          type="email"
          required
          disabled={isBusy}
          label="Seu e-mail"
          placeholder="voce@estudio.com.br"
          helper={
            config.email_enabled
              ? "Usamos seu e-mail para enviar o link de acompanhamento e avisar quando os quadros ficarem prontos."
              : "Vai na cobrança do Pix. Este site não envia e-mails, então guarde o link do seu pedido."
          }
          value={customerEmail}
          onChange={(e) => {
            setCustomerEmail(e.target.value);
            if (emailError) setEmailError(null);
          }}
          error={emailError}
        />

        {isBusy && <Progress label={phaseLabel[phase]} percent={progressPercent} />}

        {error && <Message variant="danger">{error}</Message>}

        <TurnstileWidget ref={turnstileRef} onToken={setTurnstileToken} />

        <div className="actions">
          <Button type="submit" variant="primary" loading={isBusy}>
            Enviar e analisar
          </Button>
        </div>
      </Panel>
    </form>
  );
}
