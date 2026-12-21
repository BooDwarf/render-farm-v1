import { Download } from "lucide-react";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import type { InspectionReportData, JobDetail, PixPayment } from "../api/types";
import { InspectionReport } from "../components/InspectionReport";
import { JobStatusView } from "../components/JobStatus";
import { PixCheckout } from "../components/PixCheckout";
import { PreviewApproval } from "../components/PreviewApproval";
import { Button, LinkButton } from "../components/ui/Button";
import { type MobileBarConfig, PageShell } from "../components/ui/PageShell";
import { formatBrlFromCents } from "../utils/format";
import { HomePage } from "./HomePage";

/**
 * Generates a realistic neutral Cycles-style studio render thumbnail (SVG data URI)
 * with subtle watermark matching backend/worker/watermark.py, purely for dev visual verification.
 */
function makeSamplePreviewDataUri(frameNum: number, shiftX: number): string {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 400">
    <rect width="640" height="400" fill="#2A2927"/>
    <polygon points="0,280 640,280 640,400 0,400" fill="#3B3935"/>
    <line x1="0" y1="280" x2="640" y2="280" stroke="#4D4A45" stroke-width="1"/>
    <ellipse cx="${320 + shiftX}" cy="296" rx="110" ry="22" fill="#1E1D1B" opacity="0.72"/>
    <polygon points="${320 + shiftX},104 ${404 + shiftX},152 ${320 + shiftX},200 ${236 + shiftX},152" fill="#D9D4CC"/>
    <polygon points="${236 + shiftX},152 ${320 + shiftX},200 ${320 + shiftX},290 ${236 + shiftX},242" fill="#8E8980"/>
    <polygon points="${404 + shiftX},152 ${320 + shiftX},200 ${320 + shiftX},290 ${404 + shiftX},242" fill="#5D5953"/>
    <circle cx="${200 - shiftX}" cy="244" r="38" fill="#B8500E"/>
    <circle cx="${188 - shiftX}" cy="232" r="10" fill="#D98348" opacity="0.55"/>
    <line x1="0" y1="400" x2="640" y2="0" stroke="#FFFFFF" stroke-opacity="0.14" stroke-width="1"/>
    <text x="320" y="206" text-anchor="middle" font-family="system-ui,sans-serif" font-size="22" font-weight="600" letter-spacing="4" fill="#FFFFFF" fill-opacity="0.18">PRÉVIA</text>
    <text x="320" y="378" text-anchor="middle" font-family="system-ui,sans-serif" font-size="11" font-weight="600" letter-spacing="1.6" fill="#FFFFFF" fill-opacity="0.45">PRÉVIA · QUADRO ${frameNum}</text>
  </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** Crisp deterministic QR-code matrix SVG data URI for Pix dev preview. */
function makeSampleQrDataUri(): string {
  const modules: string[] = [];
  const size = 21;
  const isFinder = (r: number, c: number) =>
    (r < 7 && c < 7) || (r < 7 && c >= size - 7) || (r >= size - 7 && c < 7);

  for (let r = 0; r < size; r += 1) {
    for (let c = 0; c < size; c += 1) {
      let dark = false;
      if (isFinder(r, c)) {
        const lr = r < 7 ? r : r - (size - 7);
        const lc = c < 7 ? c : c - (size - 7);
        dark =
          lr === 0 ||
          lr === 6 ||
          lc === 0 ||
          lc === 6 ||
          (lr >= 2 && lr <= 4 && lc >= 2 && lc <= 4);
      } else if (r === 6 || c === 6) {
        dark = (r + c) % 2 === 0;
      } else {
        dark = ((r * 7 + c * 13 + r * c) % 5) < 2;
      }
      if (dark) {
        modules.push(`<rect x="${(c + 2) * 8}" y="${(r + 2) * 8}" width="8" height="8" fill="#1C1B19"/>`);
      }
    }
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">
    <rect width="200" height="200" fill="#FFFFFF"/>
    ${modules.join("")}
  </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

const SAMPLE_INSPECTION: InspectionReportData = {
  blender_version: "5.3.0",
  file_blender_version: "5.3",
  scene_name: "Scene",
  render_engine: "CYCLES",
  has_camera: true,
  frame_start: 1,
  frame_end: 15,
  frame_step: 1,
  total_frames: 15,
  resolution_x: 1920,
  resolution_y: 1080,
  resolution_percentage: 100,
  samples: 128,
  file_format: "FFMPEG",
  effective_output_format: "PNG",
  output_format_overridden: true,
  missing_files: [],
  unbaked_physics_warnings: [
    {
      object: "TecidoMesa",
      modifier: "Cloth",
      physics_type: "CLOTH",
      severity: "warning",
      reason: "Simulação sem bake salvo.",
    },
  ],
  warnings: [
    "A cena estava configurada para vídeo (FFMPEG). Entregaremos todos os quadros em sequência PNG dentro do .zip.",
  ],
  rejection_reasons: [],
  accepted: true,
};

const SAMPLE_PAYMENT: PixPayment = {
  payment_id: "pay-preview-001",
  job_id: "7f4b2c91-6e82-4a91-9b34-3a1f78c491d2",
  gateway: "mock",
  external_payment_id: "mock-pix-98234",
  amount_cents: 1490,
  status: "PENDING",
  pix_qr_code: makeSampleQrDataUri(),
  pix_copy_paste:
    "00020126580014BR.GOV.BCB.PIX01367f4b2c91-6e82-4a91-9b34-3a1f78c491d2520400005303986540514.905802BR5919RENDERFARM CYCLES6009SAO PAULO62120508RF7F4B2C6304A1B2",
  paid_at: null,
  created_at: new Date().toISOString(),
};

function makeBaseJob(overrides: Partial<JobDetail>): JobDetail {
  const now = new Date();
  const expires = new Date(now.getTime() + 24 * 60 * 60 * 1000);
  return {
    id: "7f4b2c91-6e82-4a91-9b34-3a1f78c491d2",
    status: "INSPECTED",
    customer_email: "artista@estudio.com.br",
    original_filename: "cena_estudio_produto_v3.blend",
    file_size_bytes: 48_400_000,
    inspection: SAMPLE_INSPECTION,
    frame_start: 1,
    frame_end: 15,
    sample_frames: [1, 8, 15],
    pure_render_sec_per_frame: 4.9,
    estimated_total_gpu_sec: 58.8,
    quoted_price_cents: 1490,
    max_budget_sec: 108,
    provider_name: "modal",
    output_download_url: null,
    error_message: null,
    expires_at: expires.toISOString(),
    created_at: now.toISOString(),
    updated_at: now.toISOString(),
    frames: [
      {
        frame_number: 1,
        status: "RENDERED",
        is_sample: true,
        pure_render_sec: 4.8,
        watermarked_url: makeSamplePreviewDataUri(1, -24),
      },
      {
        frame_number: 8,
        status: "RENDERED",
        is_sample: true,
        pure_render_sec: 5.1,
        watermarked_url: makeSamplePreviewDataUri(8, 0),
      },
      {
        frame_number: 15,
        status: "RENDERED",
        is_sample: true,
        pure_render_sec: 4.9,
        watermarked_url: makeSamplePreviewDataUri(15, 24),
      },
    ],
    latest_payment: null,
    ...overrides,
  };
}

export function DevPreviewPage() {
  const { step = "envio" } = useParams<{ step: string }>();
  const navigate = useNavigate();
  const [syncNotice, setSyncNotice] = useState<string | null>(null);

  if (step === "envio") {
    return <HomePage />;
  }

  if (step === "diagnostico") {
    const job = makeBaseJob({ status: "INSPECTED" });
    return (
      <PageShell>
        <InspectionReport
          job={job}
          isStartingPreview={false}
          actionError={null}
          onStartPreview={() => navigate("/preview/orcamento")}
          onStartNewUpload={() => navigate("/")}
        />
      </PageShell>
    );
  }

  if (step === "orcamento") {
    const job = makeBaseJob({ status: "AWAITING_PAYMENT" });
    const mobileBar: MobileBarConfig = {
      caption: "Valor fechado",
      value: formatBrlFromCents(job.quoted_price_cents),
      action: (
        <Button type="button" variant="primary" onClick={() => navigate("/preview/pix")}>
          Aprovar e pagar
        </Button>
      ),
    };
    return (
      <PageShell mobileBar={mobileBar}>
        <PreviewApproval
          job={job}
          isCreatingPix={false}
          actionError={null}
          onGeneratePix={() => navigate("/preview/pix")}
        />
      </PageShell>
    );
  }

  if (step === "pix") {
    const job = makeBaseJob({
      status: "AWAITING_PAYMENT",
      latest_payment: SAMPLE_PAYMENT,
    });
    const devStrip = (
      <aside aria-label="Controles de desenvolvimento" className="devstrip">
        <span>Modo de desenvolvimento · Pix simulado ativo</span>
        <Button
          type="button"
          variant="secondary"
          onClick={() => navigate("/preview/acompanhar")}
        >
          Simular aprovação
        </Button>
      </aside>
    );
    return (
      <PageShell>
        <PixCheckout
          job={job}
          payment={SAMPLE_PAYMENT}
          isSyncing={false}
          statusMessage={syncNotice}
          actionError={null}
          onSyncPayment={() =>
            setSyncNotice("Pagamento ainda não confirmado. Aguarde alguns segundos e verifique novamente.")
          }
          devStrip={devStrip}
        />
      </PageShell>
    );
  }

  if (step === "concluido") {
    const frames = Array.from({ length: 15 }, (_, idx) => {
      const n = idx + 1;
      const isSample = n === 1 || n === 8 || n === 15;
      return {
        frame_number: n,
        status: "RENDERED" as const,
        is_sample: isSample,
        pure_render_sec: 4.7 + (n % 5) * 0.1,
        watermarked_url: null,
      };
    });
    const job = makeBaseJob({
      status: "DONE",
      frames,
      latest_payment: { ...SAMPLE_PAYMENT, status: "APPROVED" },
      output_download_url: "#download-simulado",
    });
    const mobileBar: MobileBarConfig = {
      caption: "Pronto para baixar",
      value: "15 quadros",
      action: (
        <LinkButton href="#download-simulado" variant="primary">
          <Download size={16} strokeWidth={1.75} />
          Baixar quadros (.zip)
        </LinkButton>
      ),
    };
    return (
      <PageShell mobileBar={mobileBar}>
        <JobStatusView
          job={job}
          shareUrl={`${window.location.origin}/jobs/${job.id}#token=exemplo`}
          onStartNewUpload={() => navigate("/")}
        />
      </PageShell>
    );
  }

  // Default: acompanhar (RENDERING em andamento)
  const frames = Array.from({ length: 15 }, (_, idx) => {
    const n = idx + 1;
    const isSample = n === 1 || n === 8 || n === 15;
    const isRendered = isSample || n <= 7;
    return {
      frame_number: n,
      status: isRendered ? ("RENDERED" as const) : ("PENDING" as const),
      is_sample: isSample,
      pure_render_sec: isRendered ? 4.7 + (n % 4) * 0.1 : null,
      watermarked_url: null,
    };
  });
  const job = makeBaseJob({
    status: "RENDERING",
    frames,
    latest_payment: { ...SAMPLE_PAYMENT, status: "APPROVED" },
  });

  return (
    <PageShell>
      <JobStatusView
        job={job}
        shareUrl={`${window.location.origin}/jobs/${job.id}#token=exemplo`}
        onStartNewUpload={() => navigate("/")}
      />
    </PageShell>
  );
}
