import type { AppConfig } from "../api/types";

/** The button that approves a fake Pix exists only in the public demo and in development. */
export function canSimulatePayments(config: AppConfig): boolean {
  return (
    config.demo ||
    import.meta.env.DEV ||
    import.meta.env.VITE_ENABLE_DEV_MOCK_PAY === "true"
  );
}
