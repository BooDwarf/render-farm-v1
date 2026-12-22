export type JobStatus =
  | "CREATED"
  | "UPLOADED"
  | "INSPECTING"
  | "INSPECTED"
  | "REJECTED"
  | "PREVIEWING"
  | "AWAITING_PAYMENT"
  | "PAID"
  | "QUEUED"
  | "RENDERING"
  | "PACKAGING"
  | "DONE"
  | "PAUSED_BUDGET_CAP"
  | "FAILED"
  | "EXPIRED";

export interface PresignedUpload {
  url: string;
  method: string;
  expires_in_seconds: number;
  headers: Record<string, string>;
}

export interface CreateJobResponse {
  job_id: string;
  access_token: string;
  status: JobStatus;
  original_filename: string;
  file_size_bytes: number;
  upload: PresignedUpload;
  expires_at: string;
}

export interface ConfirmUploadResponse {
  job_id: string;
  status: JobStatus;
  compression: "raw" | "gzip" | "zstd";
  file_size_bytes: number;
}

export interface MissingFileItem {
  type?: string;
  name?: string;
  filepath?: string;
}

export interface PhysicsFinding {
  object?: string;
  modifier?: string;
  physics_type?: string;
  severity?: "error" | "warning";
  reason?: string;
  filepath?: string;
}

export interface InspectionReportData {
  blender_version: string;
  file_blender_version: string;
  scene_name?: string | null;
  render_engine: string;
  has_camera: boolean;
  frame_start: number;
  frame_end: number;
  frame_step: number;
  total_frames: number;
  resolution_x: number;
  resolution_y: number;
  resolution_percentage: number;
  samples: number;
  file_format: string;
  effective_output_format: string;
  output_format_overridden: boolean;
  missing_files: MissingFileItem[];
  unbaked_physics_warnings: PhysicsFinding[];
  warnings: string[];
  rejection_reasons: string[];
  accepted: boolean;
}

export interface InspectJobResponse {
  job_id: string;
  status: JobStatus;
  accepted: boolean;
  inspection: InspectionReportData;
  error_message: string | null;
}

export interface StartPreviewResponse {
  job_id: string;
  status: JobStatus;
  sample_frames: number[];
  provider_name: string;
  provider_job_id: string;
}

export interface JobFrameItem {
  frame_number: number;
  status: "PENDING" | "RENDERED" | "FAILED";
  is_sample: boolean;
  pure_render_sec: number | null;
  watermarked_url: string | null;
  /** Finished frame without watermark; only sent once the order is delivered. */
  image_url?: string | null;
}

export interface PixPayment {
  payment_id: string;
  job_id: string;
  gateway: "mock" | "mercadopago" | string;
  external_payment_id: string;
  amount_cents: number;
  status: "PENDING" | "APPROVED" | "REFUNDED" | "EXPIRED";
  pix_qr_code: string | null;
  pix_copy_paste: string | null;
  paid_at: string | null;
  created_at: string;
}

export interface PaymentSyncResponse {
  job_id: string;
  job_status: JobStatus;
  payment_id: string;
  payment_status: string;
  dispatched: boolean;
}

export interface JobDetail {
  id: string;
  status: JobStatus;
  customer_email: string;
  original_filename: string;
  file_size_bytes: number;
  inspection: InspectionReportData | null;
  frame_start: number | null;
  frame_end: number | null;
  sample_frames: number[] | null;
  pure_render_sec_per_frame: number | null;
  estimated_total_gpu_sec: number | null;
  quoted_price_cents: number | null;
  max_budget_sec: number | null;
  provider_name: string | null;
  payment_method?: "pix_direct" | "credits" | string | null;
  output_download_url: string | null;
  error_message: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
  frames: JobFrameItem[];
  latest_payment: PixPayment | null;
  is_sample?: boolean;
}

export interface RecoveryRequestEmailResponse {
  message: string;
}

export interface RecoveredJobItem {
  job_id: string;
  filename: string;
  status: JobStatus;
  created_at: string;
  expires_at: string | null;
  access_token: string;
}

export interface RecoveryExchangeResponse {
  email: string;
  jobs: RecoveredJobItem[];
}

export interface AuthUser {
  id: string;
  email: string;
  credit_balance_centavos: number;
  created_at: string;
  last_login_at: string | null;
}

export interface RequestOtpResponse {
  message: string;
}

export interface ClaimJobPayload {
  job_id: string;
  access_token: string;
}

export interface VerifyOtpResponse {
  user: AuthUser;
  claimed_job_ids: string[];
  rejected_claim_count: number;
}

export interface AccountJobItem {
  id: string;
  original_filename: string;
  status: JobStatus;
  total_frames: number;
  rendered_frames: number;
  quoted_price_cents: number | null;
  paid_amount_cents: number | null;
  payment_method: "pix_direct" | "credits" | string | null;
  refunded_amount_cents?: number | null;
  refund_type?: "full" | "partial" | string | null;
  files_available: boolean;
  had_delivered_output: boolean;
  output_download_url: string | null;
  expires_at: string | null;
  created_at: string;
}

export interface AccountJobsPage {
  items: AccountJobItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CreditBalanceResponse {
  credit_balance_centavos: number;
  enable_card_payments: boolean;
  min_topup_centavos: number;
  max_topup_centavos: number;
}

export interface CreditLedgerItem {
  id: string;
  entry_type:
    | "TOPUP_PIX"
    | "TOPUP_CARD"
    | "JOB_HOLD"
    | "JOB_REFUND"
    | "JOB_PARTIAL_REFUND"
    | "CHARGEBACK_REVERSAL"
    | "ADMIN_ADJUSTMENT"
    | "DEMO_GRANT"
    | string;
  amount_centavos: number;
  balance_after_centavos: number;
  job_id: string | null;
  topup_id: string | null;
  description: string | null;
  created_at: string;
}

export interface CreditLedgerPage {
  items: CreditLedgerItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CreditTopup {
  id: string;
  amount_centavos: number;
  gateway: string;
  payment_method: string;
  external_payment_id: string | null;
  status: "PENDING" | "PAID" | "EXPIRED" | "REFUNDED" | "FAILED" | string;
  qr_code: string | null;
  qr_code_base64: string | null;
  expires_at: string | null;
  created_at: string;
  paid_at: string | null;
  credit_balance_centavos: number;
}

export interface PayWithCreditsResponse {
  job_id: string;
  job_status: JobStatus;
  payment_method: string;
  debited_centavos: number;
  balance_after_centavos: number;
  dispatched: boolean;
}

export interface AdminOverview {
  jobs_by_status: Record<string, number>;
  total_jobs: number;
  pix_revenue_centavos: number;
  credits_revenue_centavos: number;
  total_revenue_centavos: number;
  failed_jobs_count: number;
  stuck_jobs_count: number;
  total_user_credit_liability_centavos: number;
}

export interface AdminJobItem {
  id: string;
  user_id: string | null;
  user_email: string;
  original_filename: string;
  status: JobStatus;
  quoted_price_centavos: number | null;
  estimated_gpu_seconds: number | null;
  provider: string | null;
  payment_method: string | null;
  error_message: string | null;
  is_stuck: boolean;
  created_at: string;
  updated_at: string;
}

export interface AdminJobsPage {
  items: AdminJobItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface AdminJobFilters {
  status?: string;
  email?: string;
  userId?: string;
  provider?: string;
  stuckOnly?: boolean;
}

export interface AdminReconcileResult {
  synced_payments: number;
  synced_topups: number;
  retried_paid_dispatches: number;
  failed_stuck_jobs: number;
  refunded_payments: number;
  refunded_credit_jobs: number;
  cancelled_provider_jobs: number;
  actions: string[];
}

export interface AdminCleanupResult {
  expired_jobs_count: number;
  deleted_objects_count: number;
  expired_job_ids: string[];
}

export interface AdminCreditAdjustment {
  ledger_entry_id: string;
  user_id: string;
  amount_centavos: number;
  balance_after_centavos: number;
  description: string | null;
  idempotency_key: string;
  created: boolean;
  created_at: string;
}

/** Public server settings, so the site never repeats a limit or price by hand. */
export interface AppConfig {
  demo: boolean;
  uploads_enabled: boolean;
  email_enabled: boolean;
  max_upload_size_bytes: number;
  max_frames: number;
  retention_hours: number;
  pix_expiration_minutes: number;
  gpu_second_price_brl: number;
  fixed_overhead_sec: number;
  min_price_centavos: number;
  budget_cap_multiplier: number;
}

export interface SampleScene {
  id: string;
  title: string;
  description: string;
  filename: string;
  total_frames: number;
  resolution_x: number;
  resolution_y: number;
  samples: number;
  average_frame_seconds: number;
}

export interface SampleOrderResponse {
  job_id: string;
  access_token: string;
  original_filename: string;
  status: JobStatus;
}
