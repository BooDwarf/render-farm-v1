# 01 — Tooling & Inventory Audit

## Project Context (Observed from Inspected Files)

- **What the app does:** Self-serve Blender Cycles mini render farm. Users upload `.blend` files (via web UI or Blender 4.2+/5.x add-on) to presigned storage, run headless Blender inspection and watermarked preview renders to compute a BRL quote, pay via Pix (Mercado Pago) or pre-paid credits wallet, and download the rendered frames `.zip`.
- **Stack:** FastAPI + SQLAlchemy 2 (async) + Alembic + PostgreSQL 16 (backend); React 19 + TypeScript 5.7 + Vite 6 + Tailwind CSS 3 (frontend); Python 3.11+ Blender Cycles worker (local, Modal.com, or vendor-neutral HTTP Docker); Python stdlib Blender extension (`blender-addon/`).
- **Critical flows:** (1) Job upload → magic-byte validation → headless Blender inspection → watermarked preview → pricing quote; (2) Pix payment (webhook + active polling) or atomic credits-ledger hold/topup → full render dispatch → budget-cap / partial-output refund; (3) Passwordless OTP auth (`rf_session` HttpOnly cookie + CSRF check), single-use recovery links, and admin reconciliation/credit adjustments.
- **Production scope:** Public internet, real money (BRL via Mercado Pago Pix + user credit balances), untrusted user-uploaded `.blend` files, and admin operational controls.

---

## A. Read-Only Checks & Strictness Audit

### A.1 Configured Read-Only Checks Executed

| Check | Exact Command | Result | Errors / Warnings | Notes |
| --- | --- | --- | --- | --- |
| Backend lint | `cd backend; .\.venv\Scripts\ruff.exe check app worker alembic tests scripts` | PASS | 0 errors, 0 warnings | Matches `.github/workflows/ci.yml:55`. |
| Backend unit tests | `cd backend; $env:TEST_DATABASE_URL=""; $env:RUN_REAL_BLENDER=""; .\.venv\Scripts\pytest.exe -v` | FAIL (1 sandbox proxy interference) → PASS on re-run | 148 passed, 1 failed, 2 skipped, 11 warnings (1st run); failing test re-run with `NO_PROXY=127.0.0.1,localhost`: 1 passed, 0 failed | 1st run failed `tests/test_security_and_hardening.py::test_section8_neutral_http_worker_registry_and_remote_inspection` because `httpx` routed loopback `127.0.0.1` through the sandbox HTTP proxy (`400 Bad Request: Direct IP access is not allowed`). Re-running that test with `NO_PROXY=127.0.0.1,localhost` and empty `HTTP_PROXY`/`HTTPS_PROXY` passed (`149/149` unit tests pass). 2 skipped tests are opt-in: `test_postgres_persistence.py` (requires real Postgres `TEST_DATABASE_URL`) and `test_real_blender_smoke.py` (requires `RUN_REAL_BLENDER=1`). All 11 warnings are `StarletteDeprecationWarning` (`httpx` in `starlette.testclient` deprecated in favor of `httpx2`, and `timeout` arg on `TestClient`). |
| Blender add-on lint | `cd blender-addon; ..\backend\.venv\Scripts\ruff.exe check render_farm_addon tests build_zip.py smoke_test_blender.py` | PASS | 0 errors, 0 warnings | Not executed in `.github/workflows/ci.yml`. |
| Blender add-on tests | `cd blender-addon; ..\backend\.venv\Scripts\pytest.exe -v` | PASS | 28 passed, 0 failed, 0 warnings | Uses fake `bpy` in `blender-addon/tests/conftest.py`. Not executed in `.github/workflows/ci.yml`. |
| Frontend typecheck | `cd frontend; npx tsc --noEmit` | PASS | 0 errors, 0 warnings | Matches `.github/workflows/ci.yml:85`. |
| Frontend E2E typecheck | `cd frontend; npx tsc -p e2e/tsconfig.json --noEmit` | PASS | 0 errors, 0 warnings | Configured in `frontend/package.json:10`; not executed in `.github/workflows/ci.yml`. |

**Checks NOT run (by Rule 1 / not configured):**
- `frontend/package.json:11` (`playwright test`): **Not run** — E2E suite hits a live backend/database and mutates state.
- `frontend/package.json:8` (`npm run build` / `vite build`): **Not run** — writes build output to `frontend/dist/`.
- `backend/tests/test_postgres_persistence.py`: **Skipped** — requires a real PostgreSQL instance (`TEST_DATABASE_URL`).
- `backend/tests/test_real_blender_smoke.py`: **Skipped** — invokes local Blender binary (`RUN_REAL_BLENDER=1`).
- `mypy`, `pyright`, `eslint`, `knip`, `vulture`, `bandit`, `pip-audit`, `npm audit`: **Not installed or configured** in `backend/pyproject.toml`, `frontend/package.json`, or `.github/workflows/ci.yml`.

---

### A.2 Strictness, Dependencies, `.env`, Secrets & Build Script Findings

#### P0
None found. (No live secrets committed to git; `.env` and `frontend/.env` are untracked per `git ls-files` and ignored by `.gitignore:15`; secret pattern scan matched only synthetic test fixtures in `backend/tests/`.)

#### P1
1. **`[P1][CONFIRMED]` `INSPECTION_PROVIDER=local` is not blocked in staging/production**
   - `backend/app/core/config.py:61` (`Settings.inspection_provider`) and `backend/app/core/config.py:266-330` (`Settings.validate_runtime_security`)
   - `validate_runtime_security()` blocks `RENDER_PROVIDER=local` (lines 288–292) because it executes untrusted `.blend` files on the API host, but omits any check on `inspection_provider` (default `"local"`). `create_inspection_provider()` (`backend/app/providers/factory.py:86-89`) instantiates `LocalInspectionProvider`, which spawns Blender locally (`backend/app/services/inspection_service.py:369-446`). In `backend/Dockerfile` (which does not install Blender), leaving `INSPECTION_PROVIDER` unset lets the API boot cleanly and then fail every `POST /api/v1/jobs/{job_id}/inspect` with 422; on any host with Blender installed, it executes untrusted `.blend` files on the API host.

2. **`[P1][CONFIRMED]` `POST /api/v1/webhooks/pix/mock` remains enabled in `staging`**
   - `backend/app/api/routes/webhooks.py:19-33` (`_resolve_gateway_for_webhook`)
   - Line 30 only checks `if settings.app_env == "production":`, allowing `POST /api/v1/webhooks/pix/mock` in `staging` even though `Settings.validate_runtime_security()` (`backend/app/core/config.py:293-297`) and `create_payment_gateway()` (`backend/app/providers/factory.py:114-117`) forbid `PAYMENT_GATEWAY=mock` in both `staging` and `production`.

3. **`[P1][CONFIRMED]` `Settings.validate_runtime_security()` omits production guards for default `DATABASE_URL`, `FRONTEND_BASE_URL=localhost`, and R2 credentials**
   - `backend/app/core/config.py:266-330` (`Settings.validate_runtime_security`)
   - Does not reject default `database_url` (`postgresql+asyncpg://renderfarm:renderfarm@localhost:5432/renderfarm`, line 31–33), does not reject `frontend_base_url` pointing to `localhost` in `production` (only `app_base_url` is checked at lines 319–324, yet `effective_frontend_base_url` is embedded in recovery/notification emails and CSRF allowed origins), and does not fail-fast on missing `R2_*` credentials at startup (deferred until first request calls `create_storage_provider()` at `backend/app/providers/factory.py:52-66`).

4. **`[P1][CONFIRMED]` Unpinned Python dependencies with no lockfile, already causing runtime deprecation drift**
   - `backend/pyproject.toml:10-34` (`[project].dependencies`, `[project.optional-dependencies]`), `backend/Dockerfile:37-38`, `backend/worker/Dockerfile:41`
   - All backend dependencies use wide ranges (`<1.0.0` / `<3.0.0`), and `cloud = ["modal>=0.65.0"]` (`backend/pyproject.toml:33`) has no upper bound at all. Neither `backend/Dockerfile:38` (`pip install ".[cloud]"`) nor `backend/worker/Dockerfile:41` installs from a hash-pinned lockfile, making builds non-reproducible. Already observed in `.venv`: `fastapi 0.165.1` + `starlette 1.10.0` were pulled against `httpx 0.29.0`, emitting 11 `StarletteDeprecationWarning`s during `pytest`.

5. **`[P1][CONFIRMED]` `CreatePixTopupRequest` hardcodes min/max bounds instead of reading `Settings`**
   - `backend/app/schemas/credits.py:33-34` (`CreatePixTopupRequest`)
   - `amount_centavos: int = Field(..., ge=1000, le=200_000)` hardcodes limits that duplicate `Settings.credit_topup_min_centavos` / `credit_topup_max_centavos` (`backend/app/core/config.py:160-161`). Changing those env vars in production will still be rejected at FastAPI request validation if widened beyond `1000..200000`.

6. **`[P1][CONFIRMED]` `admin_jobs` loads all matching rows into memory before paginating**
   - `backend/app/api/routes/admin.py:175-220` (`admin_jobs`)
   - Executes `rows = list((await session.execute(stmt)).all())` (line 209) with no SQL `LIMIT`/`OFFSET`, materializes every matching `RenderJob` in Python, and slices `materialized[offset : offset + page_size]` (line 220) even when `stuck_only=False`. Will degrade memory and latency linearly with total historical job count.

7. **`[P1][CONFIRMED]` Optional Blender tarball SHA-256 verification defaults to empty**
   - `backend/worker/Dockerfile:6,33-34`, `backend/app/core/config.py:72` (`Settings.modal_blender_sha256`), `backend/worker/modal_app.py:29` (`MODAL_BLENDER_SHA256`)
   - `BLENDER_SHA256=""` skips checksum verification when building the GPU worker image unless explicitly passed as a build arg/env var.

#### P2
1. **`[P2][CONFIRMED]` No Python static type checker (`mypy`/`pyright`) or frontend linter (`eslint`) configured**
   - `backend/pyproject.toml:25-31`, `frontend/package.json:6-32`, `.github/workflows/ci.yml:8-88`
   - 51 `# type: ignore[...]` annotations exist in Python files (`backend/app`: 3, `backend/worker`: 2, `backend/scripts`: 1, `backend/tests`: 21, `blender-addon`: 24), yet no type checker runs in CI or dev dependencies. `backend/app` has 69 `Any` references and `backend/worker` has 27. Frontend has 0 `any`, 0 `@ts-ignore`/`@ts-expect-error`, 0 `eslint-disable`, and `tsconfig.json:14-17` enables `strict`, `noUnusedLocals`, `noUnusedParameters`, `noFallthroughCasesInSwitch`, but omits `noUncheckedIndexedAccess` and `noImplicitReturns`, and has no ESLint ruleset.
2. **`[P2][CONFIRMED]` CI does not run `blender-addon` ruff/pytest or `frontend` `typecheck:e2e`**
   - `.github/workflows/ci.yml:8-88`
   - `blender-addon/pyproject.toml` and `frontend/package.json:10` (`typecheck:e2e`) are configured locally but absent from CI.
3. **`[P2][CONFIRMED]` `backend/app/schemas/job.py` types `inspection` as untyped `dict[str, Any]`**
   - `backend/app/schemas/job.py:56` (`InspectJobResponse.inspection`), `backend/app/schemas/job.py:82` (`JobDetailResponse.inspection`)
   - Also `backend/app/services/inspection_service.py:248,267,352-353` (`evaluate_inspection_report`) passes `raw_report["missing_files"]` and `raw_report["unbaked_physics_warnings"]` through without coercing non-dict items, whereas frontend expects `MissingFileItem[]` and `PhysicsFinding[]`.
4. **`[P2][CONFIRMED]` `scripts/dev_up.ps1` references nonexistent `requirements.txt`**
   - `scripts/dev_up.ps1:79`
   - Error message instructs `.\.venv\Scripts\pip install -r requirements.txt`, but the project uses `backend/pyproject.toml` (`pip install -e ".[dev]"`).
5. **`[P2][CONFIRMED]` `/styleguide` route is mounted unconditionally in production frontend builds**
   - `frontend/src/App.tsx:23` (`App`)
   - Unlike `/preview/:step` (gated by `import.meta.env.DEV` at line 24), `/styleguide` is exposed in production bundles.
6. **`[P2][CONFIRMED]` Ruff `select` ruleset is minimal and `B008` is ignored globally**
   - `backend/pyproject.toml:49-51`, `blender-addon/pyproject.toml:15-17`
   - Only `["E", "F", "I", "UP", "B", "SIM"]` are enabled; security rules (`S` / Bandit) and `ASYNC` rules are not enabled.

### A.3 Type-Ignore, `# noqa`, and `Any` Inventory

| Scope | `# type: ignore` | `# noqa` | `Any` (Py) / `any` (TS) | `@ts-ignore` / `@ts-expect-error` |
| --- | ---: | ---: | ---: | ---: |
| `backend/app/` | 3 (`http_provider.py:144`, `modal_provider.py:56,71`) | 0 | 69 | — |
| `backend/worker/` | 2 (`inspect.py:20`, `modal_app.py:191`) | 3 | 27 | — |
| `backend/scripts/` | 1 (`preflight_check.py:130`) | 4 | 5 | — |
| `backend/alembic/` | 0 | 1 | 0 | — |
| `backend/tests/` | 21 | 1 | 52 | — |
| `blender-addon/` | 24 | 3 | 7 | — |
| `frontend/` (`src/` + `e2e/`) | — | — | 0 | 0 |

### A.4 `.env` Handling Summary
- Root `.env` and `frontend/.env` exist locally, are gitignored (`.gitignore:15`), and are not tracked (`git ls-files` empty).
- Root `.env` currently has `APP_ENV=development`, `STORAGE_PROVIDER=local`, `RENDER_PROVIDER=local`, `PAYMENT_GATEWAY=mock`, dev defaults for `SECRET_KEY` and `INTERNAL_CLEANUP_TOKEN`, and a non-localhost `DATABASE_URL` (length 149, likely remote Postgres/Neon).
- `Settings.model_config` (`backend/app/core/config.py:16-21`) loads `(PROJECT_ROOT / ".env", ".env")` with `extra="ignore"`.

---

## B. Architecture & Contract Inventory

### B.1 Directory Tree (Top-Level & Key Packages)

```text
render-farm-v1/
├── .github/workflows/ci.yml
├── docker-compose.yml              # Local Postgres 16 bound to 127.0.0.1:5432
├── iniciar_local.bat               # Wrapper calling scripts/dev_up.ps1
├── scripts/dev_up.ps1              # Local dev launcher (alembic + uvicorn + vite)
├── backend/
│   ├── Dockerfile                  # Multi-stage python:3.13-slim API image (uvicorn --workers 1)
│   ├── pyproject.toml              # Package metadata, deps, pytest & ruff config
│   ├── alembic.ini & alembic/      # 4 migrations (0001..0004)
│   ├── app/
│   │   ├── main.py                 # FastAPI factory create_app(), lifespan, middleware, exception handlers
│   │   ├── api/                    # deps.py + 11 route modules under routes/
│   │   ├── core/                   # config.py, csrf.py, exceptions.py, logging.py, security.py, security_headers.py
│   │   ├── db/                     # base.py, models.py, repositories.py, session.py
│   │   ├── providers/              # factory.py + email/, inspect/, payment/, render/, storage/
│   │   ├── schemas/                # admin.py, auth.py, credits.py, job.py, payment.py, recovery.py, worker.py
│   │   └── services/               # 13 domain services
│   ├── scripts/                    # preflight_check.py, run_cleanup.py, run_reconcile.py, smoke_persistent_batch.py
│   ├── tests/                      # 20 pytest files + conftest.py
│   └── worker/                     # Isolated worker: Dockerfile, http_server.py, modal_app.py, render_worker.py, inspect.py, cycles_parser.py, watermark.py
├── blender-addon/
│   ├── pyproject.toml & build_zip.py
│   ├── render_farm_addon/          # Blender 4.2+/5.x extension (stdlib client.py, preflight.py, bpy_adapter.py, UI)
│   └── tests/                      # 2 pytest files + fake bpy conftest.py
├── frontend/
│   ├── package.json, tsconfig.json, vite.config.ts, playwright.config.ts
│   ├── e2e/                        # 5 Playwright specs + helpers + fixtures
│   └── src/                        # main.tsx, App.tsx, api/, context/, components/, pages/, utils/
└── docs/                           # DEPLOY-PRODUCTION.md, PLAN-V2-*.md, adr/0001..0003
```

### B.2 Entry Points

| Component | Entry Point | Purpose |
| --- | --- | --- |
| Backend API | `backend/app/main.py:130` (`app = create_app()`) | FastAPI ASGI app (`uvicorn app.main:app --workers 1`). Runs `configure_logging` + `validate_runtime_security` in `lifespan`. |
| Cleanup CLI | `backend/scripts/run_cleanup.py:40` (`main`) | Purges expired non-active job artifacts (>24h) and marks jobs `EXPIRED`. |
| Reconcile CLI | `backend/scripts/run_reconcile.py:74` (`main`) | Syncs pending Pix payments/topups, retries stuck `PAID` dispatches, cancels/refunds stuck jobs. |
| Preflight CLI | `backend/scripts/preflight_check.py` | Read-only production configuration & live connectivity check (`python -m scripts.preflight_check`). |
| HTTP Worker | `backend/worker/http_server.py` (`python3 -m worker.http_server`) | Vendor-neutral GPU/CPU HTTP server (`ThreadingHTTPServer`) for remote Docker deployments (`backend/worker/Dockerfile:47`). |
| Modal Worker | `backend/worker/modal_app.py` (`modal deploy worker/modal_app.py`) | Serverless Modal.com GPU render & CPU inspect functions. |
| Blender Inspect | `backend/worker/inspect.py` | Headless Blender script invoked with `--background --factory-startup --disable-autoexec`. |
| Frontend SPA | `frontend/src/main.tsx:6` → `frontend/src/App.tsx:12` | React 19 SPA with `AuthProvider` and `BrowserRouter`. |
| Blender Add-on | `blender-addon/render_farm_addon/__init__.py:28` (`register`) | Blender 4.2+/5.x extension registering preferences, properties, operators, and panel. |

### B.3 Database Models (`backend/app/db/models.py`)

| Model | Table | Key Columns & Constraints |
| --- | --- | --- |
| `User` | `users` | `id` (UUID PK), `email` (unique, idx), `credit_balance_centavos` (BigInt, `CHECK >= 0`), `last_login_at`, timestamps. |
| `AuthOtpCode` | `auth_otp_codes` | `id` (UUID PK), `email` (idx), `code_hash` (64), `attempts`, `max_attempts`, `expires_at` (idx), `used_at`. |
| `UserSession` | `user_sessions` | `id` (UUID PK), `user_id` (FK `users.id` CASCADE), `session_token_hash` (unique, idx), `user_agent`, `ip_prefix`, `expires_at` (idx), `revoked_at`. |
| `RenderJob` | `render_jobs` | `id` (UUID PK), `user_id` (FK `users.id` SET NULL, nullable), `payment_method`, `customer_email` (idx), `client_ip_hash` (idx), `access_token_hash`, `status` (idx, 15-state `JobStatus`), `original_filename`, `file_size_bytes` (BigInt), `r2_input_key`, `r2_output_key`, `inspection_json` (JSONB), `frame_start`/`frame_end`, `sample_frames_json` (JSONB), pricing fields (`pure_render_sec_per_frame`, `estimated_total_gpu_sec`, `quoted_price_cents`, `max_budget_sec`), `provider_name`, `provider_job_id`, `error_message`, `preview_requested_at` (idx), `expires_at` (idx). |
| `JobFrame` | `job_frames` | `id` (UUID PK), `job_id` (FK `render_jobs.id` CASCADE), `frame_number`, `status` (`FrameStatus`), `is_sample`, `r2_clean_key`, `r2_watermarked_key`, `pure_render_sec`. Unique `(job_id, frame_number)`. |
| `Payment` | `payments` | `id` (UUID PK), `job_id` (FK `render_jobs.id` CASCADE), `gateway`, `external_payment_id` (unique), `amount_cents`, `status` (`PaymentStatus`), `pix_qr_code`, `pix_copy_paste`, `paid_at`. |
| `WebhookEvent` | `webhook_events` | `id` (UUID PK), `gateway`, `provider_event_id` (unique), `payload_hash`, `processed_at`. |
| `RecoveryToken` | `recovery_tokens` | `id` (UUID PK), `token_hash` (unique, idx), `email` (idx), `job_id` (FK `render_jobs.id` CASCADE, nullable), `expires_at` (idx), `used_at`. |
| `CreditTopup` | `credit_topups` | `id` (UUID PK), `user_id` (FK `users.id` CASCADE), `amount_centavos` (BigInt, `CHECK >= 1000`), `gateway`, `payment_method`, `external_payment_id` (unique, nullable), `status` (`CreditTopupStatus`), `qr_code`, `qr_code_base64`, `expires_at`, `idempotency_key` (unique), `paid_at`. |
| `CreditLedgerEntry` | `credit_ledger_entries` | `id` (UUID PK), `user_id` (FK `users.id` CASCADE), `entry_type` (`CreditLedgerEntryType`), `amount_centavos` (BigInt, `CHECK != 0`), `balance_after_centavos` (BigInt), `job_id` (FK SET NULL), `topup_id` (FK SET NULL), `idempotency_key` (unique), `description`. Partial unique indexes `uq_credit_ledger_job_hold` and `uq_credit_ledger_job_refund` on `job_id`. |

### B.4 Core Services (`backend/app/services/`)

| Module | Primary Role (from inspected code) |
| --- | --- |
| `auth_service.py` | Passwordless 6-digit OTP issuance/verification, session rotation, anti-IDOR guest job claiming. |
| `blend_validator.py` | `.blend` filename sanitization/extension check, 1 GB size check, raw/gzip/zstd magic-byte validation. |
| `cleanup_service.py` | Collects job storage keys & prefixes, deletes expired non-active artifacts (>24h), transitions jobs to `EXPIRED`. |
| `credit_service.py` | Integer-centavo wallet ledger, `SELECT ... FOR UPDATE` balance updates, Pix topups, atomic job credit holds, proportional/full credit refunds, admin adjustments. |
| `email_notification_service.py` | Best-effort lifecycle emails with single-use `recovery_tokens` (`#code=...`) links and retry. |
| `inspection_service.py` | Hardened local Blender headless inspection (`--background --factory-startup --disable-autoexec`, sanitized env, concurrency semaphore, POSIX `RLIMIT_AS`), JSON marker extraction, Cycles-only & resource-cap evaluation. |
| `job_service.py` | Core job orchestration (creation, upload confirm, inspect, preview dispatch, worker callbacks, full render dispatch). |
| `payment_service.py` | Pix charge creation, idempotent webhook processing, 15s active polling fallback, dev-only mock approval. |
| `pricing_service.py` | Sample frame selection (1 for still, 2–3 for animation), pure Cycles timing extrapolation, BRL quote & overdraft-0 `max_budget_sec`. |
| `rate_limit_service.py` | Cloudflare Turnstile verification; per-IP job-create cap, per-email/IP preview cap, global daily preview cap. |
| `reconcile_service.py` | Periodic recovery of pending Pix payments/topups, stuck `PAID`/`PREVIEWING`/`RENDERING` jobs, provider cancellation, and automatic refunds. |
| `recovery_service.py` | Anti-enumeration email recovery with in-memory sliding-window `RecoveryRateLimiter` (also reused by `auth.py` for OTPs) and atomic single-use token exchange. |
| `state_machine.py` | Explicit `ALLOWED_TRANSITIONS` table for all 15 `JobStatus` states and `transition_job()` guard. |

### B.5 Complete Backend API Route Inventory

Global dependency on all routes: `enforce_csrf_for_cookie_auth` (`backend/app/main.py:52`, `backend/app/core/csrf.py:38-59`) enforces Origin/Referer allowlist on mutating requests carrying `rf_session`.

| Method | Path | Auth | Handler (`file:line`) | Response Model |
| --- | --- | --- | --- | --- |
| `GET` | `/health` | Public | `routes/health.py:8` (`health_check`) | `dict[str, str]` |
| `POST` | `/api/v1/auth/request-otp` | Public + Turnstile + OTP rate limit | `routes/auth.py:35` (`request_otp`) | `RequestOtpResponse` |
| `POST` | `/api/v1/auth/verify-otp` | Public (sets `rf_session` cookie) | `routes/auth.py:59` (`verify_otp`) | `VerifyOtpResponse` |
| `POST` | `/api/v1/auth/logout` | Optional cookie (clears cookie) | `routes/auth.py:105` (`logout`) | `LogoutResponse` |
| `GET` | `/api/v1/auth/me` | `rf_session` (`CurrentUserDep`) | `routes/auth.py:129` (`get_me`) | `UserMeResponse` |
| `GET` | `/api/v1/account/jobs` | `rf_session` (`CurrentUserDep`) | `routes/account.py:39` (`list_account_jobs`) | `AccountJobsPageResponse` |
| `GET` | `/api/v1/credits/balance` | `rf_session` (`CurrentUserDep`) | `routes/credits.py:65` (`get_credit_balance`) | `CreditBalanceResponse` |
| `GET` | `/api/v1/credits/ledger` | `rf_session` (`CurrentUserDep`) | `routes/credits.py:78` (`list_credit_ledger`) | `CreditLedgerPageResponse` |
| `POST` | `/api/v1/credits/topups/pix` | `rf_session` (`CurrentUserDep`) | `routes/credits.py:115` (`create_pix_topup`) | `CreditTopupResponse` |
| `GET` | `/api/v1/credits/topups/{topup_id}` | `rf_session` (`CurrentUserDep`) | `routes/credits.py:139` (`get_credit_topup`) | `CreditTopupResponse` |
| `POST` | `/api/v1/credits/topups/{topup_id}/sync` | `rf_session` (`CurrentUserDep`) | `routes/credits.py:167` (`sync_credit_topup`) | `CreditTopupResponse` |
| `POST` | `/api/v1/credits/topups/{topup_id}/mock-approve` | `rf_session` + dev-only guard | `routes/credits.py:188` (`mock_approve_credit_topup`) | `CreditTopupResponse` |
| `POST` | `/api/v1/jobs` *(alias `/jobs`)* | Public + Turnstile (or `X-RenderFarm-Addon-Key`) + optional `rf_session` | `routes/jobs.py:77` (`create_job`) | `CreateJobResponse` |
| `POST` | `/api/v1/jobs/{job_id}/confirm-upload` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:119` (`confirm_upload`) | `ConfirmUploadResponse` |
| `POST` | `/api/v1/jobs/{job_id}/inspect` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:139` (`inspect_job`) | `InspectJobResponse` |
| `POST` | `/api/v1/jobs/{job_id}/preview` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:160` (`start_preview`) | `StartPreviewResponse` |
| `POST` | `/api/v1/jobs/{job_id}/payments/pix` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:184` (`create_pix_payment`) | `PixPaymentResponse` |
| `POST` | `/api/v1/jobs/{job_id}/pay-with-credits` *(alias `/jobs/...`)* | `rf_session` (`CurrentUserDep`) + optional `X-Job-Token` | `routes/jobs.py:210` (`pay_job_with_credits`) | `PayWithCreditsResponse` |
| `POST` | `/api/v1/jobs/{job_id}/payments/sync` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:243` (`sync_pix_payment`) | `PaymentSyncResponse` |
| `POST` | `/api/v1/jobs/{job_id}/payments/mock-approve` *(alias `/jobs/...`)* | `X-Job-Token` / owner + dev-only guard | `routes/jobs.py:264` (`mock_approve_pix_payment`) | `PaymentSyncResponse` |
| `GET` | `/api/v1/jobs/{job_id}` *(alias `/jobs/...`)* | `X-Job-Token` / `?token=` or owner `rf_session` | `routes/jobs.py:286` (`get_job`) | `JobDetailResponse` |
| `POST` | `/api/v1/recovery/request-email` | Public + Turnstile + rate limit | `routes/recovery.py:34` (`request_recovery_email`) | `RecoveryRequestEmailResponse` |
| `POST` | `/api/v1/recovery/exchange` | Public (single-use code) | `routes/recovery.py:61` (`exchange_recovery_code`) | `RecoveryExchangeResponse` |
| `GET` | `/api/v1/admin/overview` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:126` (`admin_overview`) | `AdminOverviewResponse` |
| `GET` | `/api/v1/admin/jobs` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:174` (`admin_jobs`) | `AdminJobsPageResponse` |
| `POST` | `/api/v1/admin/jobs/{job_id}/reconcile` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:248` (`reconcile_admin_job`) | `ReconcileResponse` |
| `POST` | `/api/v1/admin/maintenance/reconcile` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:274` (`reconcile_admin_all`) | `ReconcileResponse` |
| `POST` | `/api/v1/admin/maintenance/cleanup` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:296` (`cleanup_admin`) | `CleanupResponse` |
| `POST` | `/api/v1/admin/users/{user_id}/adjust-credits` | `rf_session` in `ADMIN_EMAILS` | `routes/admin.py:309` (`adjust_admin_credits`) | `AdminCreditAdjustmentResponse` |
| `POST` | `/api/v1/webhooks/mercadopago` | Gateway signature verification | `routes/webhooks.py:72` (`mercadopago_webhook`) | `WebhookAckResponse` |
| `POST` | `/api/v1/webhooks/pix/{gateway}` *(alias `/webhooks/pix/{gateway}`)* | Gateway signature verification | `routes/webhooks.py:92` (`generic_pix_webhook`) | `WebhookAckResponse` |
| `POST` | `/api/v1/internal/jobs/{job_id}/frames/{frame_number}` | Bearer HMAC callback token | `routes/internal.py:56` (`report_frame_progress`) | `dict[str, object]` |
| `POST` | `/api/v1/internal/jobs/{job_id}/stage` | Bearer HMAC callback token | `routes/internal.py:78` (`report_job_stage`) | `dict[str, str]` |
| `POST` | `/api/v1/internal/jobs/{job_id}/complete` | Bearer HMAC callback token | `routes/internal.py:95` (`report_job_complete`) | `dict[str, object]` |
| `POST` | `/api/v1/internal/cleanup` *(alias `/internal/cleanup`)* | `X-Internal-Token` or Bearer | `routes/internal.py:117` (`trigger_expired_cleanup`) | `CleanupResponse` |
| `POST` | `/api/v1/internal/reconcile` *(alias `/internal/reconcile`)* | `X-Internal-Token` or Bearer | `routes/internal.py:140` (`trigger_reconciliation`) | `ReconcileResponse` |
| `GET` | `/api/v1/dev/emails` | `APP_ENV == "development"` only (404 otherwise) | `routes/dev.py:15` (`list_dev_emails`) | `dict[str, Any]` |
| `PUT` | `/storage/local/{object_key:path}` | `STORAGE_PROVIDER == "local"` + HMAC query sig | `routes/local_storage.py:47` (`upload_local_object`) | `Response` (200) |
| `GET` | `/storage/local/{object_key:path}` | `STORAGE_PROVIDER == "local"` + HMAC query sig | `routes/local_storage.py:97` (`download_local_object`) | `FileResponse` |

### B.6 Frontend API Client (`frontend/src/api/client.ts`) & Backend Payload Type Match Matrix

All 29 client functions in `frontend/src/api/client.ts` send `credentials: "include"` via `requestJson<T>()` (line 61) and pass job access tokens via `X-Job-Token` header (line 54).

| Frontend Client Function (`client.ts`) | Endpoint | Backend Schema (`backend/app/schemas/`) | Frontend Type (`types.ts`) | Match? |
| --- | --- | --- | --- | --- |
| `createJob` (`:91`) | `POST /api/v1/jobs` | `CreateJobRequest` / `CreateJobResponse` (`job.py:10,35`) | `CreateJobResponse` (`:25`) | **MATCH** |
| `confirmUpload` (`:159`) | `POST /api/v1/jobs/{id}/confirm-upload` | `ConfirmUploadResponse` (`job.py:45`) | `ConfirmUploadResponse` (`:35`) | **MATCH** (backend `compression: str`; runtime is `Literal["raw","gzip","zstd"]`) |
| `inspectJob` (`:169`) | `POST /api/v1/jobs/{id}/inspect` | `InspectJobResponse` (`job.py:52`) + `normalized_report` (`inspection_service.py:335-357`) | `InspectJobResponse` (`:81`) + `InspectionReportData` (`:57`) | **PARTIAL / UNENFORCED** (all 21 keys match, but backend schema is `dict[str, Any]` and does not coerce non-dict elements in `missing_files` / `unbaked_physics_warnings`) |
| `startPreview` (`:179`) | `POST /api/v1/jobs/{id}/preview` | `StartPreviewResponse` (`job.py:60`) | `StartPreviewResponse` (`:89`) | **MATCH** |
| `getJob` (`:189`) | `GET /api/v1/jobs/{id}` | `JobDetailResponse` (`job.py:76`) | `JobDetail` (`:126`) | **MATCH** (`inspection` has same untyped `dict[str, Any]` caveat; `payment_method` optional in TS, nullable in Py) |
| `createPixPayment` (`:196`) | `POST /api/v1/jobs/{id}/payments/pix` | `PixPaymentResponse` (`payment.py:7`) | `PixPayment` (`:105`) | **MATCH** |
| `syncPixPayment` (`:206`) | `POST /api/v1/jobs/{id}/payments/sync` | `PaymentSyncResponse` (`payment.py:20`) | `PaymentSyncResponse` (`:118`) | **MATCH** |
| `mockApprovePixPayment` (`:216`) | `POST /api/v1/jobs/{id}/payments/mock-approve` | `PaymentSyncResponse` (`payment.py:20`) | `PaymentSyncResponse` (`:118`) | **MATCH** |
| `payJobWithCredits` (`:336`) | `POST /api/v1/jobs/{id}/pay-with-credits` | `PayWithCreditsResponse` (`credits.py:52`) | `PayWithCreditsResponse` (`:267`) | **MATCH** |
| `requestRecoveryEmail` (`:226`) | `POST /api/v1/recovery/request-email` | `RecoveryRequestEmailPayload` / `Response` (`recovery.py:7,30`) | `RecoveryRequestEmailResponse` (`:151`) | **MATCH** |
| `exchangeRecoveryCode` (`:236`) | `POST /api/v1/recovery/exchange` | `RecoveryExchangePayload` / `Response` (`recovery.py:34,47`) | `RecoveryExchangeResponse` (`:164`) | **MATCH** |
| `requestAuthOtp` (`:243`) | `POST /api/v1/auth/request-otp` | `RequestOtpPayload` / `Response` (`auth.py:21,34`) | `RequestOtpResponse` (`:177`) | **MATCH** |
| `verifyAuthOtp` (`:253`) | `POST /api/v1/auth/verify-otp` | `VerifyOtpPayload` / `Response` (`auth.py:43,70`) | `VerifyOtpResponse` (`:186`) | **MATCH** |
| `logoutAuth` (`:268`) | `POST /api/v1/auth/logout` | `LogoutResponse` (`auth.py:76`) | `{ status: string }` (inline) | **MATCH** |
| `getAuthMe` (`:274`) | `GET /api/v1/auth/me` | `UserMeResponse` (`auth.py:62`) | `AuthUser` (`:169`) | **MATCH** |
| `getAccountJobs` (`:285`) | `GET /api/v1/account/jobs` | `AccountJobsPageResponse` (`auth.py:98`) | `AccountJobsPage` (`:210`) | **MATCH** |
| `getCreditBalance` (`:295`) | `GET /api/v1/credits/balance` | `CreditBalanceResponse` (`credits.py:7`) | `CreditBalanceResponse` (`:218`) | **MATCH** |
| `getCreditLedger` (`:301`) | `GET /api/v1/credits/ledger` | `CreditLedgerPageResponse` (`credits.py:25`) | `CreditLedgerPage` (`:244`) | **MATCH** |
| `createPixTopup` (`:311`) | `POST /api/v1/credits/topups/pix` | `CreatePixTopupRequest` / `CreditTopupResponse` (`credits.py:33,37`) | `CreditTopup` (`:252`) | **MATCH** |
| `getCreditTopup` (`:318`) | `GET /api/v1/credits/topups/{id}` | `CreditTopupResponse` (`credits.py:37`) | `CreditTopup` (`:252`) | **MATCH** |
| `syncCreditTopup` (`:324`) | `POST /api/v1/credits/topups/{id}/sync` | `CreditTopupResponse` (`credits.py:37`) | `CreditTopup` (`:252`) | **MATCH** |
| `mockApproveCreditTopup` (`:330`) | `POST /api/v1/credits/topups/{id}/mock-approve` | `CreditTopupResponse` (`credits.py:37`) | `CreditTopup` (`:252`) | **MATCH** |
| `getAdminOverview` (`:346`) | `GET /api/v1/admin/overview` | `AdminOverviewResponse` (`admin.py:7`) | `AdminOverview` (`:276`) | **MATCH** |
| `getAdminJobs` (`:350`) | `GET /api/v1/admin/jobs` | `AdminJobsPageResponse` (`admin.py:34`) | `AdminJobsPage` (`:303`) | **MATCH** |
| `reconcileAdminJob` (`:369`) | `POST /api/v1/admin/jobs/{id}/reconcile` | `ReconcileResponse` (`payment.py:40`) | `AdminReconcileResult` (`:319`) | **MATCH** |
| `runAdminReconcile` (`:376`) | `POST /api/v1/admin/maintenance/reconcile` | `ReconcileResponse` (`payment.py:40`) | `AdminReconcileResult` (`:319`) | **MATCH** |
| `runAdminCleanup` (`:382`) | `POST /api/v1/admin/maintenance/cleanup` | `CleanupResponse` (`payment.py:34`) | `AdminCleanupResult` (`:330`) | **MATCH** |
| `adjustAdminCredits` (`:388`) | `POST /api/v1/admin/users/{id}/adjust-credits` | `AdminCreditAdjustmentRequest` / `Response` (`admin.py:42,48`) | `AdminCreditAdjustment` (`:336`) | **MATCH** |

Secondary API client: `blender-addon/render_farm_addon/client.py` calls `POST /api/v1/jobs` (with optional `X-RenderFarm-Addon-Key`), `PUT <presigned upload url>`, `POST /api/v1/jobs/{id}/confirm-upload`, and `POST /api/v1/jobs/{id}/inspect` (with `X-Job-Token`).

---

## C. Not Inspected

### C.1 Files Partially Read (only header/slice opened — full implementation not audited yet)
- `backend/app/providers/render/http_provider.py` (only lines 90–100 read)
- `backend/app/services/auth_service.py` (only lines 1–80 read)
- `backend/app/services/blend_validator.py` (only lines 1–80 read)
- `backend/app/services/cleanup_service.py` (only lines 1–80 read)
- `backend/app/services/credit_service.py` (only lines 1–80 read)
- `backend/app/services/email_notification_service.py` (only lines 1–80 read)
- `backend/app/services/job_service.py` (only lines 1–80 read)
- `backend/app/services/payment_service.py` (only lines 1–80 read)
- `backend/app/services/pricing_service.py` (only lines 1–80 read)
- `backend/app/services/rate_limit_service.py` (only lines 1–80 read)
- `backend/app/services/reconcile_service.py` (only lines 1–80 read)
- `backend/app/services/recovery_service.py` (only lines 1–80 read)
- `backend/scripts/preflight_check.py` (only lines 1–80 read)
- `backend/tests/test_postgres_persistence.py` (only lines 1–100 read)
- `backend/tests/test_security_and_hardening.py` (only lines 957–987 grepped)
- `backend/worker/http_server.py` (only lines 1–80 read)
- `backend/worker/inspect.py` (only lines 1–80 read)
- `backend/worker/modal_app.py` (only lines 1–80 read)
- `blender-addon/render_farm_addon/client.py` (only lines 1–100 read)
- `frontend/src/context/AuthContext.tsx` (only lines 1–80 read)

### C.2 Files Never Opened
- Root / docs:
  - `.clineignore`
  - `.telegram_handoff.md`
  - `DESIGN-FIX.md`
  - `DESIGN-V3.md`
  - `DESIGN.md`
  - `PROJECT_SPEC.md`
  - `README.md`
  - `Revisão técnica — render-farm-v1.md`
  - `docs/DEPLOY-PRODUCTION.md`
  - `docs/PLAN-V2-RECOVERY-ACCOUNTS-CREDITS.md`
  - `docs/adr/0001-presigned-urls-and-worker-isolation.md`
  - `docs/adr/0002-preview-frame-reuse-and-pure-cycles-pricing.md`
  - `docs/adr/0003-idempotent-pix-webhooks-and-active-polling.md`
- Backend (`backend/`):
  - `backend/.dockerignore`
  - `backend/alembic/env.py`
  - `backend/alembic/script.py.mako`
  - `backend/alembic/versions/0001_initial_schema.py`
  - `backend/alembic/versions/0002_recovery_tokens.py`
  - `backend/alembic/versions/0003_accounts_and_sessions.py`
  - `backend/alembic/versions/0004_credits_ledger_and_topups.py`
  - `backend/app/__init__.py`
  - `backend/app/api/__init__.py`
  - `backend/app/api/routes/__init__.py`
  - `backend/app/core/__init__.py`
  - `backend/app/core/exceptions.py`
  - `backend/app/core/logging.py`
  - `backend/app/db/__init__.py`
  - `backend/app/db/repositories.py`
  - `backend/app/providers/__init__.py`
  - `backend/app/providers/email/__init__.py`
  - `backend/app/providers/email/base.py`
  - `backend/app/providers/email/dev_email.py`
  - `backend/app/providers/email/resend_email.py`
  - `backend/app/providers/email/smtp_email.py`
  - `backend/app/providers/inspect/__init__.py`
  - `backend/app/providers/inspect/base.py`
  - `backend/app/providers/inspect/http_provider.py`
  - `backend/app/providers/inspect/local.py`
  - `backend/app/providers/inspect/modal_provider.py`
  - `backend/app/providers/payment/__init__.py`
  - `backend/app/providers/payment/base.py`
  - `backend/app/providers/payment/mercadopago_pix.py`
  - `backend/app/providers/payment/mock_pix.py`
  - `backend/app/providers/render/__init__.py`
  - `backend/app/providers/render/base.py`
  - `backend/app/providers/render/local.py`
  - `backend/app/providers/render/modal_provider.py`
  - `backend/app/providers/render/registry.py`
  - `backend/app/providers/storage/__init__.py`
  - `backend/app/providers/storage/base.py`
  - `backend/app/providers/storage/local.py`
  - `backend/app/providers/storage/r2.py`
  - `backend/app/schemas/__init__.py`
  - `backend/app/services/__init__.py`
  - `backend/scripts/__init__.py`
  - `backend/scripts/smoke_persistent_batch.py`
  - `backend/tests/test_addon_api_key.py`
  - `backend/tests/test_batch_render_worker.py`
  - `backend/tests/test_blend_validator.py`
  - `backend/tests/test_cleanup_service.py`
  - `backend/tests/test_cycles_parser.py`
  - `backend/tests/test_frente_a_recovery_and_email.py`
  - `backend/tests/test_frente_b_accounts_and_history.py`
  - `backend/tests/test_frente_c_credits_and_ledger.py`
  - `backend/tests/test_inspect_parser.py`
  - `backend/tests/test_modal_provider.py`
  - `backend/tests/test_payment_idempotency.py`
  - `backend/tests/test_payment_polling.py`
  - `backend/tests/test_pricing_service.py`
  - `backend/tests/test_rate_limit.py`
  - `backend/tests/test_render_worker.py`
  - `backend/tests/test_state_machine.py`
  - `backend/tests/test_storage_local.py`
  - `backend/worker/__init__.py`
  - `backend/worker/cycles_parser.py`
  - `backend/worker/render_worker.py`
  - `backend/worker/watermark.py`
- Blender add-on (`blender-addon/`):
  - `blender-addon/README.md`
  - `blender-addon/render_farm_addon/blender_manifest.toml`
  - `blender-addon/render_farm_addon/bpy_adapter.py`
  - `blender-addon/render_farm_addon/operators.py`
  - `blender-addon/render_farm_addon/panel.py`
  - `blender-addon/render_farm_addon/preferences.py`
  - `blender-addon/render_farm_addon/preflight.py`
  - `blender-addon/render_farm_addon/properties.py`
  - `blender-addon/smoke_test_blender.py`
  - `blender-addon/tests/test_client.py`
  - `blender-addon/tests/test_preflight.py`
- Frontend (`frontend/`):
  - `frontend/.env.e2e.example`
  - `frontend/e2e/auth-credits.spec.ts`
  - `frontend/e2e/fixtures/make_fixture.py`
  - `frontend/e2e/global-setup.ts`
  - `frontend/e2e/guest.spec.ts`
  - `frontend/e2e/helpers/api.ts`
  - `frontend/e2e/helpers/auth.ts`
  - `frontend/e2e/helpers/devEmails.ts`
  - `frontend/e2e/mobile.spec.ts`
  - `frontend/e2e/recovery.spec.ts`
  - `frontend/index.html`
  - `frontend/package-lock.json`
  - `frontend/playwright.config.ts`
  - `frontend/postcss.config.js`
  - `frontend/public/favicon.svg`
  - `frontend/src/assets/logo-mark.svg`
  - `frontend/src/components/AuthModal.tsx`
  - `frontend/src/components/InspectionReport.tsx`
  - `frontend/src/components/JobStatus.tsx`
  - `frontend/src/components/PixCheckout.tsx`
  - `frontend/src/components/PreviewApproval.tsx`
  - `frontend/src/components/TurnstileWidget.tsx`
  - `frontend/src/components/UploadZone.tsx`
  - `frontend/src/components/ui/Button.tsx`
  - `frontend/src/components/ui/Input.tsx`
  - `frontend/src/components/ui/KeyValueList.tsx`
  - `frontend/src/components/ui/LogoMark.tsx`
  - `frontend/src/components/ui/Message.tsx`
  - `frontend/src/components/ui/PageShell.tsx`
  - `frontend/src/components/ui/Panel.tsx`
  - `frontend/src/components/ui/Progress.tsx`
  - `frontend/src/components/ui/Stepper.tsx`
  - `frontend/src/index.css`
  - `frontend/src/pages/AccountCreditsPage.tsx`
  - `frontend/src/pages/AccountJobsPage.tsx`
  - `frontend/src/pages/AdminPage.tsx`
  - `frontend/src/pages/DevPreviewPage.tsx`
  - `frontend/src/pages/HomePage.tsx`
  - `frontend/src/pages/JobPage.tsx`
  - `frontend/src/pages/RecoveryPage.tsx`
  - `frontend/src/pages/StyleguidePage.tsx`
  - `frontend/src/utils/format.ts`
  - `frontend/src/utils/recentJobs.ts`
  - `frontend/src/vite-env.d.ts`
  - `frontend/tailwind.config.js`
- Excluded generated/runtime directories not inspected: `.git/`, `backend/.venv/`, `backend/local_storage/`, `backend/render_farm_backend.egg-info/`, `frontend/node_modules/`, `frontend/playwright-report/`, `frontend/e2e/.cache/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`.
