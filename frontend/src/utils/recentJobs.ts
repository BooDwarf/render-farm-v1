import type { JobStatus } from "../api/types";

export const RECENT_JOBS_STORAGE_KEY = "rf_recent_jobs";
export const MAX_RECENT_JOBS = 10;
export const RECENT_JOBS_UPDATED_EVENT = "rf_recent_jobs_updated";

export interface RecentJobEntry {
  jobId: string;
  filename: string;
  status: JobStatus;
  createdAt: string;
  expiresAt: string | null;
  accessToken: string;
}

const STATUS_LABEL_PT: Record<JobStatus, string> = {
  CREATED: "Preparando",
  UPLOADED: "Enviado",
  INSPECTING: "Analisando",
  INSPECTED: "Verificado",
  REJECTED: "Rejeitado",
  PREVIEWING: "Gerando prévias",
  AWAITING_PAYMENT: "Aguardando pagamento",
  PAID: "Na fila",
  QUEUED: "Na fila",
  RENDERING: "Renderizando",
  PACKAGING: "Empacotando",
  DONE: "Concluído",
  PAUSED_BUDGET_CAP: "Parcial pronto",
  FAILED: "Falhou",
  EXPIRED: "Expirado",
};

export function formatJobStatusLabelPt(status: JobStatus): string {
  return STATUS_LABEL_PT[status] ?? status;
}

export function isRecentJobExpired(entry: RecentJobEntry, nowMs = Date.now()): boolean {
  if (entry.status === "EXPIRED") return true;
  if (!entry.expiresAt) return false;
  const parsed = Date.parse(entry.expiresAt);
  if (Number.isNaN(parsed)) return false;
  return parsed <= nowMs;
}

export function formatTimeRemainingPt(expiresAt: string | null, nowMs = Date.now()): string {
  if (!expiresAt) return "Prazo não definido";
  const parsed = Date.parse(expiresAt);
  if (Number.isNaN(parsed)) return "Prazo não definido";
  const diffMs = parsed - nowMs;
  if (diffMs <= 0) return "Expirado";
  const totalMinutes = Math.max(1, Math.round(diffMs / 60_000));
  if (totalMinutes < 60) {
    return `Expira em ${totalMinutes} min`;
  }
  const hours = Math.floor(totalMinutes / 60);
  const mins = totalMinutes % 60;
  if (mins === 0 || hours >= 6) {
    return `Expira em ${hours} h`;
  }
  return `Expira em ${hours} h ${mins} min`;
}

function notifyUpdated(): void {
  try {
    window.dispatchEvent(new Event(RECENT_JOBS_UPDATED_EVENT));
  } catch {
    // Ignore non-browser environments
  }
}

function writeRawList(items: RecentJobEntry[]): void {
  try {
    localStorage.setItem(RECENT_JOBS_STORAGE_KEY, JSON.stringify(items));
  } catch {
    // Ignore quota or private-mode restrictions
  }
}

export function listRecentJobs(nowMs = Date.now()): RecentJobEntry[] {
  try {
    const raw = localStorage.getItem(RECENT_JOBS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];

    const valid: RecentJobEntry[] = [];
    for (const item of parsed) {
      if (
        item &&
        typeof item === "object" &&
        typeof item.jobId === "string" &&
        typeof item.accessToken === "string" &&
        item.jobId.trim() &&
        item.accessToken.trim()
      ) {
        const entry: RecentJobEntry = {
          jobId: item.jobId,
          filename: typeof item.filename === "string" ? item.filename : "cena.blend",
          status: (typeof item.status === "string" ? item.status : "CREATED") as JobStatus,
          createdAt:
            typeof item.createdAt === "string" ? item.createdAt : new Date(nowMs).toISOString(),
          expiresAt: typeof item.expiresAt === "string" ? item.expiresAt : null,
          accessToken: item.accessToken,
        };
        if (!isRecentJobExpired(entry, nowMs)) {
          valid.push(entry);
        }
      }
    }

    const capped = valid.slice(0, MAX_RECENT_JOBS);
    if (capped.length !== parsed.length) {
      writeRawList(capped);
    }
    return capped;
  } catch {
    return [];
  }
}

export function saveRecentJob(entry: RecentJobEntry): RecentJobEntry[] {
  const nowMs = Date.now();
  const current = listRecentJobs(nowMs);
  const existing = current.find((item) => item.jobId === entry.jobId);
  const merged: RecentJobEntry = {
    jobId: entry.jobId,
    filename: entry.filename || existing?.filename || "cena.blend",
    status: entry.status,
    createdAt: entry.createdAt || existing?.createdAt || new Date(nowMs).toISOString(),
    expiresAt: entry.expiresAt ?? existing?.expiresAt ?? null,
    accessToken: entry.accessToken || existing?.accessToken || "",
  };

  const withoutDup = current.filter((item) => item.jobId !== entry.jobId);
  const next = isRecentJobExpired(merged, nowMs)
    ? withoutDup
    : [merged, ...withoutDup].slice(0, MAX_RECENT_JOBS);

  writeRawList(next);
  notifyUpdated();
  return next;
}

export function getRecentJobToken(jobId: string): string | null {
  const found = listRecentJobs().find((item) => item.jobId === jobId);
  return found?.accessToken ?? null;
}

export function clearRecentJobs(): void {
  try {
    localStorage.removeItem(RECENT_JOBS_STORAGE_KEY);
    sessionStorage.removeItem("rf_last_job");
  } catch {
    // Ignore storage restrictions
  }
  notifyUpdated();
}
