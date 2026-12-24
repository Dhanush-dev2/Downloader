/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional absolute base URL for the API (defaults to the proxied `/api`). */
  readonly VITE_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
