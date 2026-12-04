import { AlertCircle, FileBox, Loader2, ShieldCheck, UploadCloud } from "lucide-react";
import { useRef, useState } from "react";
import {
  ApiError,
  confirmUpload,
  createJob,
  inspectJob,
  saveJobSession,
  uploadToPresignedUrl,
} from "../api/client";
import { formatBytes } from "../utils/format";

const MAX_FILE_SIZE_BYTES = 1_073_741_824; // 1 GB

type UploadPhase = "idle" | "creating" | "uploading" | "confirming" | "inspecting";

interface UploadZoneProps {
  onJobReady: (jobId: string, accessToken: string) => void;
}

export function UploadZone({ onJobReady }: UploadZoneProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [customerEmail, setCustomerEmail] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [phase, setPhase] = useState<UploadPhase>("idle");
  const [uploadPercent, setUploadPercent] = useState(0);
  const [uploadedBytes, setUploadedBytes] = useState(0);
  const [error, setError] = useState<string | null>(null);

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
        "Arquivos .zip não são aceitos. No Blender, empacote as texturas em File > External Data > Pack Resources e envie diretamente o arquivo .blend.",
      );
      return;
    }
    if (!lower.endsWith(".blend")) {
      setSelectedFile(null);
      setError("Formato inválido. Apenas arquivos .blend do Blender (Cycles) são aceitos.");
      return;
    }
    if (file.size <= 0) {
      setSelectedFile(null);
      setError("O arquivo selecionado está vazio.");
      return;
    }
    if (file.size > MAX_FILE_SIZE_BYTES) {
      setSelectedFile(null);
      setError(
        `O arquivo (${formatBytes(file.size)}) excede o limite máximo de 1 GB permitido na v1.0.`,
      );
      return;
    }
    setSelectedFile(file);
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);

    const trimmedEmail = customerEmail.trim().toLowerCase();
    if (!trimmedEmail || !trimmedEmail.includes("@") || !trimmedEmail.split("@")[1]?.includes(".")) {
      setError("Informe um endereço de e-mail válido para acompanhar seu pedido.");
      return;
    }
    if (!selectedFile) {
      setError("Selecione um arquivo .blend antes de continuar.");
      return;
    }

    try {
      setPhase("creating");
      setUploadPercent(0);
      setUploadedBytes(0);

      const created = await createJob({
        customerEmail: trimmedEmail,
        originalFilename: selectedFile.name,
        fileSizeBytes: selectedFile.size,
      });

      saveJobSession(created.job_id, created.access_token);

      setPhase("uploading");
      await uploadToPresignedUrl(
        created.upload.url,
        selectedFile,
        created.upload.headers,
        (pct, loaded) => {
          setUploadPercent(pct);
          setUploadedBytes(loaded);
        },
      );

      setPhase("confirming");
      await confirmUpload(created.job_id, created.access_token);

      setPhase("inspecting");
      await inspectJob(created.job_id, created.access_token);

      onJobReady(created.job_id, created.access_token);
    } catch (err) {
      setPhase("idle");
      if (err instanceof ApiError) {
        setError(err.message);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Ocorreu um erro inesperado ao enviar o arquivo.");
      }
    }
  };

  const isBusy = phase !== "idle";

  const phaseLabel: Record<UploadPhase, string> = {
    idle: "",
    creating: "Preparando link seguro de upload...",
    uploading: `Enviando .blend diretamente ao storage (${uploadPercent}%)...`,
    confirming: "Validando integridade e assinatura do arquivo .blend...",
    inspecting: "Inspecionando cena no Blender headless (Cycles, texturas e frames)...",
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div>
        <label
          htmlFor="customer-email"
          className="mb-2 block text-sm font-medium text-slate-200"
        >
          Seu e-mail para identificação e link de acompanhamento
        </label>
        <input
          id="customer-email"
          type="email"
          required
          disabled={isBusy}
          placeholder="voce@estudio.com.br"
          value={customerEmail}
          onChange={(e) => setCustomerEmail(e.target.value)}
          className="w-full rounded-xl border border-slate-700 bg-slate-900/90 px-4 py-3 text-sm text-slate-100 placeholder-slate-500 outline-none transition focus:border-orange-500 focus:ring-2 focus:ring-orange-500/20 disabled:opacity-60"
        />
      </div>

      <div>
        <span className="mb-2 block text-sm font-medium text-slate-200">
          Arquivo do projeto Blender (.blend, até 1 GB)
        </span>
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
            const dropped = e.dataTransfer.files?.[0] ?? null;
            validateAndPickFile(dropped);
          }}
          onClick={() => !isBusy && inputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if ((e.key === "Enter" || e.key === " ") && !isBusy) {
              inputRef.current?.click();
            }
          }}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed p-8 text-center transition ${
            isDragging
              ? "border-orange-400 bg-orange-500/10"
              : selectedFile
                ? "border-emerald-500/60 bg-emerald-500/5"
                : "border-slate-700 bg-slate-900/50 hover:border-slate-500 hover:bg-slate-900"
          } ${isBusy ? "pointer-events-none opacity-60" : ""}`}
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
              <FileBox className="mb-3 h-10 w-10 text-emerald-400" />
              <p className="text-sm font-semibold text-slate-100">{selectedFile.name}</p>
              <p className="mt-1 font-mono text-xs text-slate-400">
                {formatBytes(selectedFile.size)} • Clique ou arraste outro .blend para trocar
              </p>
            </>
          ) : (
            <>
              <UploadCloud className="mb-3 h-10 w-10 text-orange-400" />
              <p className="text-sm font-semibold text-slate-100">
                Arraste seu arquivo <code className="text-orange-400">.blend</code> aqui ou clique para selecionar
              </p>
              <p className="mt-1 text-xs text-slate-400">
                Exclusivo para Blender Cycles • Máximo 1 GB • Empacote texturas via{" "}
                <span className="text-slate-300">File &gt; External Data &gt; Pack Resources</span>
              </p>
            </>
          )}
        </div>
      </div>

      {isBusy && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 font-medium text-orange-300">
              <Loader2 className="h-4 w-4 animate-spin" />
              {phaseLabel[phase]}
            </span>
            {phase === "uploading" && selectedFile && (
              <span className="font-mono text-xs text-slate-400">
                {formatBytes(uploadedBytes)} / {formatBytes(selectedFile.size)}
              </span>
            )}
          </div>
          <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className={`h-full rounded-full bg-gradient-to-r from-orange-500 to-amber-400 transition-all duration-200 ${
                phase !== "uploading" ? "animate-pulse" : ""
              }`}
              style={{
                width:
                  phase === "creating"
                    ? "10%"
                    : phase === "uploading"
                      ? `${Math.max(5, uploadPercent)}%`
                      : phase === "confirming"
                        ? "88%"
                        : "96%",
              }}
            />
          </div>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-3 rounded-xl border border-rose-500/40 bg-rose-950/40 p-4 text-sm text-rose-200">
          <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
          <p>{error}</p>
        </div>
      )}

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="flex items-center gap-2 text-xs text-slate-400">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          Scripts embutidos bloqueados automaticamente (<code className="text-slate-300">--disable-autoexec</code>).
        </p>
        <button
          type="submit"
          disabled={isBusy || !selectedFile}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-orange-500 px-6 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-orange-500/20 transition hover:bg-orange-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isBusy ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Processando...
            </>
          ) : (
            "Enviar e diagnosticar cena"
          )}
        </button>
      </div>
    </form>
  );
}
