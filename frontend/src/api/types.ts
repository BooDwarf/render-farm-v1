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
  output_download_url: string | null;
  error_message: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
  frames: JobFrameItem[];
  latest_payment: PixPayment | null;
}
