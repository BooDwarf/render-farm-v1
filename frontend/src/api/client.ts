import type {
  AccountJobsPage,
  AdminCleanupResult,
  AdminCreditAdjustment,
  AdminJobFilters,
  AdminJobsPage,
  AdminOverview,
  AdminReconcileResult,
  AppConfig,
  AuthUser,
  ClaimJobPayload,
  ConfirmUploadResponse,
  CreateJobResponse,
  CreditBalanceResponse,
  CreditLedgerPage,
  CreditTopup,
  InspectJobResponse,
  JobDetail,
  PaymentSyncResponse,
  PayWithCreditsResponse,
  PixPayment,
  RecoveryExchangeResponse,
  RecoveryRequestEmailResponse,
  RequestOtpResponse,
  SampleOrderResponse,
  SampleScene,
  StartPreviewResponse,
  VerifyOtpResponse,
} from "./types";
import { getRecentJobToken } from "../utils/recentJobs";

// In production the API serves this site, so the default is the same origin.
const DEFAULT_API_BASE = import.meta.env.DEV ? "http://localhost:8000" : "";
const API_BASE = (import.meta.env.VITE_API_BASE_URL || DEFAULT_API_BASE).replace(/\/+$/, "");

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
    token?: string | null;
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
      credentials: "include",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(
      "Não foi possível conectar ao servidor. Confira sua internet e tente de novo.",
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

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function getAppConfig(): Promise<AppConfig> {
  return requestJson<AppConfig>("/api/v1/config");
}

export async function listSampleScenes(): Promise<SampleScene[]> {
  return requestJson<SampleScene[]>("/api/v1/demo/scenes");
}

export async function orderSampleScene(sceneId: string): Promise<SampleOrderResponse> {
  return requestJson<SampleOrderResponse>(`/api/v1/demo/scenes/${sceneId}/order`, {
    method: "POST",
  });
}

export function sampleBlendUrl(sceneId: string): string {
  return `${API_BASE}/api/v1/demo/scenes/${sceneId}/blend`;
}

/** Opens a throwaway demo account. The session arrives as a cookie. */
export async function startDemoSession(): Promise<void> {
  await requestJson<void>("/api/v1/demo/session", { method: "POST" });
}

export async function createJob(params: {
  customerEmail: string;
  originalFilename: string;
  fileSizeBytes: number;
  turnstileToken?: string | null;
}): Promise<CreateJobResponse> {
  return requestJson<CreateJobResponse>("/api/v1/jobs", {
    method: "POST",
    body: {
      customer_email: params.customerEmail,
      original_filename: params.originalFilename,
      file_size_bytes: params.fileSizeBytes,
      cf_turnstile_token: params.turnstileToken || undefined,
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
      const lower = key.toLowerCase();
      // Browser manages Content-Length & Host automatically (prevents XHR unsafe-header warnings)
      if (lower === "content-length" || lower === "host") return;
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
            `Não foi possível enviar o arquivo (código ${xhr.status}).`,
            xhr.status,
          ),
        );
      }
    };

    xhr.onerror = () => {
      reject(
        new ApiError(
          "Falha de conexão durante o envio do arquivo .blend.",
          0,
        ),
      );
    };

    xhr.send(file);
  });
}

export async function confirmUpload(
  jobId: string,
  token?: string | null,
): Promise<ConfirmUploadResponse> {
  return requestJson<ConfirmUploadResponse>(`/api/v1/jobs/${jobId}/confirm-upload`, {
    method: "POST",
    token,
  });
}

export async function inspectJob(
  jobId: string,
  token?: string | null,
): Promise<InspectJobResponse> {
  return requestJson<InspectJobResponse>(`/api/v1/jobs/${jobId}/inspect`, {
    method: "POST",
    token,
  });
}

export async function startPreview(
  jobId: string,
  token?: string | null,
): Promise<StartPreviewResponse> {
  return requestJson<StartPreviewResponse>(`/api/v1/jobs/${jobId}/preview`, {
    method: "POST",
    token,
  });
}

export async function getJob(jobId: string, token?: string | null): Promise<JobDetail> {
  return requestJson<JobDetail>(`/api/v1/jobs/${jobId}`, {
    method: "GET",
    token,
  });
}

export async function createPixPayment(
  jobId: string,
  token?: string | null,
): Promise<PixPayment> {
  return requestJson<PixPayment>(`/api/v1/jobs/${jobId}/payments/pix`, {
    method: "POST",
    token,
  });
}

export async function syncPixPayment(
  jobId: string,
  token?: string | null,
): Promise<PaymentSyncResponse> {
  return requestJson<PaymentSyncResponse>(`/api/v1/jobs/${jobId}/payments/sync`, {
    method: "POST",
    token,
  });
}

export async function mockApprovePixPayment(
  jobId: string,
  token?: string | null,
): Promise<PaymentSyncResponse> {
  return requestJson<PaymentSyncResponse>(`/api/v1/jobs/${jobId}/payments/mock-approve`, {
    method: "POST",
    token,
  });
}

export async function requestRecoveryEmail(
  email: string,
  turnstileToken?: string | null,
): Promise<RecoveryRequestEmailResponse> {
  return requestJson<RecoveryRequestEmailResponse>("/api/v1/recovery/request-email", {
    method: "POST",
    body: { email, turnstile_token: turnstileToken || undefined },
  });
}

export async function exchangeRecoveryCode(code: string): Promise<RecoveryExchangeResponse> {
  return requestJson<RecoveryExchangeResponse>("/api/v1/recovery/exchange", {
    method: "POST",
    body: { code },
  });
}

export async function requestAuthOtp(
  email: string,
  turnstileToken?: string | null,
): Promise<RequestOtpResponse> {
  return requestJson<RequestOtpResponse>("/api/v1/auth/request-otp", {
    method: "POST",
    body: { email, turnstile_token: turnstileToken || undefined },
  });
}

export async function verifyAuthOtp(
  email: string,
  code: string,
  claimJobs: ClaimJobPayload[] = [],
): Promise<VerifyOtpResponse> {
  return requestJson<VerifyOtpResponse>("/api/v1/auth/verify-otp", {
    method: "POST",
    body: {
      email,
      code,
      claim_jobs: claimJobs,
    },
  });
}

export async function logoutAuth(): Promise<void> {
  await requestJson<{ status: string }>("/api/v1/auth/logout", {
    method: "POST",
  });
}

export async function getAuthMe(): Promise<AuthUser | null> {
  try {
    return await requestJson<AuthUser>("/api/v1/auth/me", { method: "GET" });
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      return null;
    }
    throw err;
  }
}

export async function getAccountJobs(page = 1, pageSize = 20): Promise<AccountJobsPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return requestJson<AccountJobsPage>(`/api/v1/account/jobs?${params.toString()}`, {
    method: "GET",
  });
}

export async function getCreditBalance(): Promise<CreditBalanceResponse> {
  return requestJson<CreditBalanceResponse>("/api/v1/credits/balance", {
    method: "GET",
  });
}

export async function getCreditLedger(page = 1, pageSize = 20): Promise<CreditLedgerPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return requestJson<CreditLedgerPage>(`/api/v1/credits/ledger?${params.toString()}`, {
    method: "GET",
  });
}

export async function createPixTopup(amountCentavos: number): Promise<CreditTopup> {
  return requestJson<CreditTopup>("/api/v1/credits/topups/pix", {
    method: "POST",
    body: { amount_centavos: amountCentavos },
  });
}

export async function getCreditTopup(topupId: string): Promise<CreditTopup> {
  return requestJson<CreditTopup>(`/api/v1/credits/topups/${topupId}`, {
    method: "GET",
  });
}

export async function syncCreditTopup(topupId: string): Promise<CreditTopup> {
  return requestJson<CreditTopup>(`/api/v1/credits/topups/${topupId}/sync`, {
    method: "POST",
  });
}

export async function mockApproveCreditTopup(topupId: string): Promise<CreditTopup> {
  return requestJson<CreditTopup>(`/api/v1/credits/topups/${topupId}/mock-approve`, {
    method: "POST",
  });
}

export async function payJobWithCredits(
  jobId: string,
  token?: string | null,
): Promise<PayWithCreditsResponse> {
  return requestJson<PayWithCreditsResponse>(`/api/v1/jobs/${jobId}/pay-with-credits`, {
    method: "POST",
    token,
  });
}

export async function getAdminOverview(): Promise<AdminOverview> {
  return requestJson<AdminOverview>("/api/v1/admin/overview", { method: "GET" });
}

export async function getAdminJobs(
  filters: AdminJobFilters = {},
  page = 1,
  pageSize = 25,
): Promise<AdminJobsPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (filters.status) params.set("status", filters.status);
  if (filters.email?.trim()) params.set("email", filters.email.trim());
  if (filters.userId?.trim()) params.set("user_id", filters.userId.trim());
  if (filters.provider?.trim()) params.set("provider", filters.provider.trim());
  if (filters.stuckOnly) params.set("stuck_only", "true");
  return requestJson<AdminJobsPage>(`/api/v1/admin/jobs?${params.toString()}`, {
    method: "GET",
  });
}

export async function reconcileAdminJob(jobId: string): Promise<AdminReconcileResult> {
  return requestJson<AdminReconcileResult>(
    `/api/v1/admin/jobs/${encodeURIComponent(jobId)}/reconcile`,
    { method: "POST" },
  );
}

export async function runAdminReconcile(): Promise<AdminReconcileResult> {
  return requestJson<AdminReconcileResult>("/api/v1/admin/maintenance/reconcile", {
    method: "POST",
  });
}

export async function runAdminCleanup(): Promise<AdminCleanupResult> {
  return requestJson<AdminCleanupResult>("/api/v1/admin/maintenance/cleanup", {
    method: "POST",
  });
}

export async function adjustAdminCredits(
  userId: string,
  params: { amountCentavos: number; reason: string; idempotencyKey: string },
): Promise<AdminCreditAdjustment> {
  return requestJson<AdminCreditAdjustment>(
    `/api/v1/admin/users/${encodeURIComponent(userId)}/adjust-credits`,
    {
      method: "POST",
      body: {
        amount_centavos: params.amountCentavos,
        reason: params.reason,
        idempotency_key: params.idempotencyKey,
      },
    },
  );
}

// Session & URL fragment helpers (keeps secrets out of query strings & server logs)
const TOKEN_PREFIX = "rf_job_token:";
const LAST_JOB_KEY = "rf_last_job";

export function buildShareJobUrl(jobId: string, token: string): string {
  return `${window.location.origin}/jobs/${jobId}#token=${encodeURIComponent(token)}`;
}

export function extractFragmentParam(hash: string, key: string): string | null {
  const cleaned = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!cleaned) return null;
  const params = new URLSearchParams(cleaned);
  const val = params.get(key);
  return val && val.trim() ? val.trim() : null;
}

export function extractTokenFromLocation(hash: string, search: string): string | null {
  const fromHash = extractFragmentParam(hash, "token");
  if (fromHash) return fromHash;
  const fromQuery = new URLSearchParams(search).get("token");
  return fromQuery && fromQuery.trim() ? fromQuery.trim() : null;
}

export function parseManualJobLink(raw: string): { jobId: string; token: string | null } | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = /^https?:\/\//i.test(trimmed)
      ? new URL(trimmed)
      : new URL(trimmed.startsWith("/") ? trimmed : `/${trimmed}`, window.location.origin);
    const match = /^\/jobs\/([^/]+)\/?$/.exec(parsed.pathname);
    if (!match?.[1]) return null;
    const jobId = decodeURIComponent(match[1]);
    const token = extractTokenFromLocation(parsed.hash, parsed.search);
    return { jobId, token };
  } catch {
    return null;
  }
}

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
    const fromSession = sessionStorage.getItem(`${TOKEN_PREFIX}${jobId}`);
    if (fromSession) return fromSession;
  } catch {
    // Ignore sessionStorage restrictions
  }
  return getRecentJobToken(jobId);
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
