import type { AppConfig } from "../api/types";

export interface PriceEstimate {
  sampleFrames: number;
  remainingFrames: number;
  gpuSeconds: number;
  maxSeconds: number;
  priceCents: number;
  isMinimumPrice: boolean;
}

/**
 * Same formula as backend/app/services/pricing_service.py, for the price calculator only.
 * The amount charged always comes from the server, measured on the customer's own scene.
 */
export function estimatePrice(
  totalFrames: number,
  secondsPerFrame: number,
  config: AppConfig,
): PriceEstimate {
  // Animations render first, middle and last frame for the preview, and those are reused.
  // A still image is previewed at 25% size, so its only frame still has to be rendered.
  const sampleFrames = totalFrames <= 1 ? 0 : Math.min(totalFrames, 3);
  const remainingFrames = totalFrames - sampleFrames;
  const gpuSeconds = remainingFrames * secondsPerFrame + config.fixed_overhead_sec;
  // Rounding to 4 places first keeps 1.10 * 100 from becoming 111 cents.
  const computedCents = Math.ceil(
    Number((gpuSeconds * config.gpu_second_price_brl * 100).toFixed(4)),
  );
  return {
    sampleFrames,
    remainingFrames,
    gpuSeconds,
    maxSeconds: gpuSeconds * config.budget_cap_multiplier,
    priceCents: Math.max(config.min_price_centavos, computedCents),
    isMinimumPrice: computedCents <= config.min_price_centavos,
  };
}
