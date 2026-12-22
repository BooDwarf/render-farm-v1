import { createContext, type ReactNode, useContext, useEffect, useState } from "react";
import { getAppConfig } from "../api/client";
import type { AppConfig } from "../api/types";

/** Used until the server answers. They match the defaults in backend/app/core/config.py. */
const DEFAULT_CONFIG: AppConfig = {
  demo: false,
  uploads_enabled: true,
  email_enabled: true,
  max_upload_size_bytes: 1_073_741_824,
  max_frames: 1000,
  retention_hours: 24,
  pix_expiration_minutes: 30,
  gpu_second_price_brl: 0.004,
  fixed_overhead_sec: 25,
  min_price_centavos: 490,
  budget_cap_multiplier: 1.35,
};

const RETRY_DELAY_MS = 3000;

interface AppConfigState {
  config: AppConfig;
  /** False while the defaults are showing, so pages can wait before choosing demo or upload. */
  ready: boolean;
}

const AppConfigContext = createContext<AppConfigState>({ config: DEFAULT_CONFIG, ready: false });

export function AppConfigProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AppConfigState>({ config: DEFAULT_CONFIG, ready: false });

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    const load = async () => {
      try {
        const config = await getAppConfig();
        if (!cancelled) setState({ config, ready: true });
      } catch {
        if (!cancelled) timer = window.setTimeout(() => void load(), RETRY_DELAY_MS);
      }
    };

    void load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, []);

  return <AppConfigContext.Provider value={state}>{children}</AppConfigContext.Provider>;
}

/** Accounts need e-mail to deliver login codes; the demo has throwaway accounts instead. */
export function canSignIn(config: AppConfig): boolean {
  return config.demo || config.email_enabled;
}

export function useAppConfig(): AppConfigState {
  return useContext(AppConfigContext);
}
