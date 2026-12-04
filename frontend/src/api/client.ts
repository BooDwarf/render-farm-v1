import type {
  ConfirmUploadResponse,
  CreateJobResponse,
  InspectJobResponse,
  JobDetail,
  PaymentSyncResponse,
  PixPayment,
  StartPreviewResponse,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  options: {
    method?: string;
    token?: string;
    body?: unknown;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.token) {
    headers["X-Job-Token"] = options.token;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(
      "Não foi possível conectar à API do servidor. Verifique se o backend está em execução.",
      0,
    );
  }

  if (!response.ok) {
    let detail = `Erro na requisição (${response.status}).`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string" && payload.detail.trim()) {
        detail = payload.detail;
      } else if (Array.isArray(payload.detail) && payload.detail.length > 0) {
        const first = payload.detail[0] as { msg?: string };
        if (first?.msg) detail = first.msg;
      }
    } catch {
      // Ignore invalid JSON error bodies
    }
    throw new ApiError(detail, response.status);
  }

  return (await response.json()) as T;
}

export async function createJob(params: {
  customerEmail: string;
  originalFilename: string;
  fileSizeBytes: number;
}): Promise<CreateJobResponse> {
  return requestJson<CreateJobResponse>("/api/v1/jobs", {
    method: "POST",
    body: {
      customer_email: params.customerEmail,
      original_filename: params.originalFilename,
      file_size_bytes: params.fileSizeBytes,
    },
  });
}

export function uploadToPresignedUrl(
  url: string,
  file: File,
  headers: Record<string, string>,
  onProgress: (percent: number, loadedBytes: number, totalBytes: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url, true);

    Object.entries(headers).forEach(([key, value]) => {
      xhr.setRequestHeader(key, value);
    });

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress(pct, event.loaded, event.total);
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(100, file.size, file.size);
        resolve();
      } else {
        reject(
          new ApiError(
            `Falha ao enviar o arquivo para o storage (HTTP ${xhr.status}).`,
            xhr.status,
          ),
        );
      }
    };

    xhr.onerror = () => {
      reject(
        new ApiError(
          "Erro de rede durante o envio do arquivo .blend para o storage.",
          0,
        ),
      );
    };

    xhr.send(file);
  });
}

export async function confirmUpload(jobId: string, token: string): Promise<ConfirmUploadResponse> {
  return requestJson<ConfirmUploadResponse>(`/api/v1/jobs/${jobId}/confirm-upload`, {
    method: "POST",
    token,
  });
}

export async function inspectJob(jobId: string, token: string): Promise<InspectJobResponse> {
  return requestJson<InspectJobResponse>(`/api/v1/jobs/${jobId}/inspect`, {
    method: "POST",
    token,
  });
}

export async function startPreview(jobId: string, token: string): Promise<StartPreviewResponse> {
  return requestJson<StartPreviewResponse>(`/api/v1/jobs/${jobId}/preview`, {
    method: "POST",
    token,
  });
}

export async function getJob(jobId: string, token: string): Promise<JobDetail> {
  return requestJson<JobDetail>(`/api/v1/jobs/${jobId}`, {
    method: "GET",
    token,
  });
}

export async function createPixPayment(jobId: string, token: string): Promise<PixPayment> {
  return requestJson<PixPayment>(`/api/v1/jobs/${jobId}/payments/pix`, {
    method: "POST",
    token,
  });
}

export async function syncPixPayment(jobId: string, token: string): Promise<PaymentSyncResponse> {
  return requestJson<PaymentSyncResponse>(`/api/v1/jobs/${jobId}/payments/sync`, {
    method: "POST",
    token,
  });
}

export async function mockApprovePixPayment(
  jobId: string,
  token: string,
): Promise<PaymentSyncResponse> {
  return requestJson<PaymentSyncResponse>(`/api/v1/jobs/${jobId}/payments/mock-approve`, {
    method: "POST",
    token,
  });
}

// Session persistence helpers so F5 never loses the job access token
const TOKEN_PREFIX = "rf_job_token:";
const LAST_JOB_KEY = "rf_last_job";

export function saveJobSession(jobId: string, token: string): void {
  try {
    sessionStorage.setItem(`${TOKEN_PREFIX}${jobId}`, token);
    sessionStorage.setItem(LAST_JOB_KEY, JSON.stringify({ jobId, token }));
  } catch {
    // Ignore storage quota / private mode restrictions
  }
}

export function loadJobToken(jobId: string): string | null {
  try {
    return sessionStorage.getItem(`${TOKEN_PREFIX}${jobId}`);
  } catch {
    return null;
  }
}

export function loadLastJobSession(): { jobId: string; token: string } | null {
  try {
    const raw = sessionStorage.getItem(LAST_JOB_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { jobId?: string; token?: string };
    if (parsed.jobId && parsed.token) {
      return { jobId: parsed.jobId, token: parsed.token };
    }
    return null;
  } catch {
    return null;
  }
}
