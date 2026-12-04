/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_ENABLE_DEV_MOCK_PAY?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
