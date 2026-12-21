# 02 — Structural Audit Findings

> **Status em 2026-12-21:** os achados P0 deste documento e de `03-failure-traces.md` foram corrigidos. Os testes de
> regressão estão em `backend/tests/test_money_safety.py` e `backend/tests/test_worker_cancel.py`. O texto abaixo
> descreve o código como era na data da auditoria.

## Project Context (Confirmed from `audit/01-tooling-inventory.md` & Inspected Code)

- **What the app does:** Self-serve Blender Cycles mini render farm. Users upload `.blend` files (web UI or Blender 4.2+/5.x add-on) to presigned storage, run headless Blender inspection and watermarked preview renders to compute a fixed BRL quote, pay via Pix (Mercado Pago) or pre-paid credits wallet, and download the rendered frames `.zip`.
- **Stack:** FastAPI + SQLAlchemy 2 (async) + Alembic + PostgreSQL 16 (`backend/app/`); React 19 + TypeScript 5.7 + Vite 6 + Tailwind CSS 3 (`frontend/`); isolated Python 3.11+ Blender Cycles worker (`backend/worker/`); stdlib Python Blender extension (`blender-addon/`).
- **The 3 critical flows:**
  1. Upload → magic-byte confirmation → headless Blender inspection → watermarked preview → BRL quote (`POST /jobs` → `confirm-upload` → `inspect` → `preview` → worker callbacks).
  2. Payment & fulfillment: Pix charge/webhook/15s active polling OR atomic credits hold/topup → full render dispatch → budget-cap partial ZIP / automatic refund (`PaymentService`, `CreditService`, `ReconcileService`).
  3. Passwordless OTP auth (`rf_session` HttpOnly cookie + CSRF origin check), single-use email recovery links, and admin operational controls (`/api/v1/admin/*`).
- **Production scope:** Public internet, real BRL payments (Mercado Pago Pix + credit wallet liability), untrusted user-uploaded `.blend` files, and admin credit/maintenance controls.

---

## P0 Findings

### P0-1 `[CONFIRMED]` `[Swallowed errors & fake resilience]` Infinite retry loop on stuck `PAID` jobs blocks automatic customer refunds
- **Location:** `backend/app/services/job_service.py:520-536` (`JobService.dispatch_full_render`), `backend/app/services/reconcile_service.py:125-146` (`ReconcileService.reconcile`), `backend/app/core/config.py:101` (`Settings.stuck_paid_seconds`)
- **Trace:**
  - When `JobService.dispatch_full_render()` fails to submit a `PAID` job to the render provider, it reverts `QUEUED -> PAID` and writes `updated_at=datetime.now(UTC)` (`job_service.py:532`).
  - `ReconcileService.reconcile()` Step 2 (`reconcile_service.py:126-146`) computes `age = current - _as_utc(job.updated_at)` and retries `dispatch_full_render(job)` unconditionally (`line 130`). Only if `dispatch_full_render` raises **and** `age >= stuck_paid_delta` (default `120s`) does it transition the job to `FAILED` so Step 5/5b can refund the customer.
  - Because every failed retry resets `job.updated_at = now`, whenever the reconciliation cron/job runs more frequently than `stuck_paid_seconds` (e.g. every 60s), `age` is always `< 120s`. During any sustained Modal/HTTP worker outage, paid jobs loop in `PAID` indefinitely, never reach `FAILED`, and **customers never receive automatic Pix or credit refunds**.

### P0-2 `[CONFIRMED]` `[Missing transactions / fake resilience]` Double-charge with silent money loss when a Pix payment confirms on a job already paid via credits or a rotated Pix charge
- **Location:** `backend/app/services/payment_service.py:221-286` (`PaymentService._confirm_payment_and_dispatch`), `backend/app/db/repositories.py:168-190` (`JobRepository.list_refundable_unfulfilled_jobs`), `frontend/src/components/PixCheckout.tsx:169-184` (`PixCheckout`)
- **Trace:**
  - The UI explicitly invites authenticated users on the Pix checkout screen to switch to credits (`PixCheckout.tsx:169-184`: *"Pagar com créditos ... O Pix acima expira automaticamente se não for pago"*), while leaving the `PENDING` Pix charge active at Mercado Pago.
  - If the user pays with credits (`CreditService.hold_job_credits` transitions `AWAITING_PAYMENT -> PAID`, `payment_method="credits"`) and also pays that Pix QR code (or pays an expired-and-rotated Pix #1 after paying Pix #2), `_confirm_payment_and_dispatch()` sets `payment.status = APPROVED` and **commits at line 253** before checking `won_transition`.
  - Because the job is already in `PAID`/`QUEUED`/`RENDERING`/`PACKAGING`/`DONE`, `won_transition` is `False`. Lines `262-265` only auto-refund when `job.status in {EXPIRED, FAILED} and not job.r2_output_key`. All other states hit `else:` (`lines 278-286`), log `"skipping duplicate dispatch"`, and **retain the extra payment without refund**.
  - `ReconcileService` never catches it either: `JobRepository.list_refundable_unfulfilled_jobs()` (`repositories.py:168-190`) filters `status IN (FAILED, EXPIRED)` AND `payment_method != 'credits'` AND `r2_output_key IS NULL`.

### P0-3 `[CONFIRMED]` `[Missing transactions / race condition]` Non-atomic `CleanupService.cleanup_expired_jobs` can purge storage of a concurrently-paid job and leaves DB/storage inconsistent on partial failure
- **Location:** `backend/app/services/cleanup_service.py:50-96` (`CleanupService.cleanup_expired_jobs`), `backend/app/providers/storage/r2.py:158-173` (`R2StorageProvider.delete_objects`)
- **Trace:**
  1. `cleanup_expired_jobs()` fetches expired `AWAITING_PAYMENT` jobs (`expires_at < now`), deletes their storage objects (`delete_objects` + `delete_prefix` at lines `68, 71`) **before** updating the DB, and transitions the job via non-atomic Python `transition_job(job, JobStatus.EXPIRED)` (`lines 75, 77-82`) instead of `claim_transition(..., from_status=...)`. If a late Pix webhook or credit hold transitions `AWAITING_PAYMENT -> PAID` concurrently, cleanup deletes `input.blend` from R2 and overwrites `status = EXPIRED` on `session.commit()`.
  2. All expired jobs are deleted in a single loop with one `await self.session.commit()` at line `91`. If job *N* raises a storage or DB error, DB transitions for jobs `1..N-1` roll back while their R2 files are already permanently deleted.
  3. `R2StorageProvider.delete_objects()` (`r2.py:171-172`) silently ignores `response.get("Errors", [])` without logging or raising, so failed R2 deletions still transition the job to `EXPIRED` and leave orphaned paid storage objects forever.

### P0-4 `[CONFIRMED]` `[Missing rollbacks / non-atomic transitions]` `ReconcileService.reconcile` omits `session.rollback()` on errors and uses non-atomic state transitions
- **Location:** `backend/app/services/reconcile_service.py:116-123, 133-146, 163-181, 193-202, 225-230, 250-254, 261-267` (`ReconcileService.reconcile`)
- **Trace:**
  1. None of the five `except Exception:` blocks in `reconcile()` (`lines 121, 133, 225, 250, 266`) call `await self.session.rollback()`. Any SQLAlchemy/DB error on a single job leaves the shared `AsyncSession` in a failed transaction state (`PendingRollbackError`), cascading failures across all remaining jobs, Pix refunds (Step 5), credit refunds (Step 5b), and credit topup syncs (Step 6).
  2. Step 3 (`lines 163-179`) calls `await self.render_provider.get_status()` / `cancel()` and then mutates `transition_job(job, JobStatus.FAILED)` + `await self.session.commit()` without `claim_transition`. If the worker completes the job (`DONE`) while `get_status()` is in flight, `reconcile()` overwrites `DONE` with `FAILED`. Moreover, any unhandled error in Steps 3 or 4 aborts the entire `reconcile()` call before Steps 5/5b/6 (refunds and topups) run.

---

## P1 Findings

### P1-1 `[CONFIRMED]` `[Swallowed errors & fake resilience]` Vendor-neutral HTTP worker `POST /jobs/{id}/cancel` is fake — never stops the thread or Blender process
- **Location:** `backend/worker/http_server.py:49-57` (`WorkerJobRegistry.cancel`), `backend/worker/http_server.py:135-155, 169-175` (`create_worker_handler._Handler.do_POST`)
- **Trace:** `WorkerJobRegistry.cancel()` sets `entry["cancelled"] = True` and `entry["state"] = "CANCELLED"` in an in-memory dict, and the route returns `200 {"cancelled": true}` (which `HttpRenderProvider.cancel()` at `backend/app/providers/render/http_provider.py:148-154` treats as `True`). Nothing ever reads `entry["cancelled"]` and no subprocess reference is held. The Blender render keeps burning GPU time, and when `_run()` (`http_server.py:135-151`) finishes, it overwrites `entry["state"]` back to `"COMPLETED"`/`"FAILED"` and posts callbacks to the API.

### P1-2 `[CONFIRMED]` `[Swallowed errors & fake resilience]` Bare `except Exception: pass` on credit topup auto-poll and context-free catches on payment polling
- **Location:** `backend/app/api/routes/credits.py:157-164` (`get_credit_topup`), `backend/app/api/routes/jobs.py:305-321` (`get_job`), `backend/app/services/reconcile_service.py:121-122, 266-267` (`ReconcileService.reconcile`)
- **Trace:**
  - `get_credit_topup()` wraps `await service.sync_topup_internal(topup)` in `except Exception: pass` with zero logging and no `session.rollback()`, then immediately executes `await service.get_balance(current_user.id)` on the same session.
  - `get_job()` catches `Exception` on `sync_job_payment()` without `exc_info=True` and without `session.rollback()`, masking gateway/DB failures and risking a poisoned session on subsequent DB reads.
  - `ReconcileService.reconcile()` Steps 1 and 6 log `logger.warning(...)` without `exc_info=True` or the exception string, hiding why payment/topup syncs fail in production logs.

### P1-3 `[CONFIRMED]` `[Swallowed errors & fake resilience]` `AuthService.request_otp` swallows email provider failures and returns HTTP 200 "code sent"
- **Location:** `backend/app/services/auth_service.py:130-140` (`AuthService.request_otp`)
- **Trace:** Unlike recovery (which intentionally hides whether an email owns active jobs), passwordless OTP login issues codes to **any** email address (existing or brand new). Catching `Exception` around `email_provider.send_email()` and returning 200 with `"Enviamos um código de 6 dígitos..."` burns the user's `3 / 15 min` OTP rate-limit quota and advances the frontend (`AuthModal.tsx:50-54`) to the 6-digit code entry screen when Resend/SMTP failed to deliver anything.

### P1-4 `[CONFIRMED]` `[Swallowed errors & fake resilience]` `ModalRenderProvider.get_status` classifies arbitrary SDK exceptions as `FAILED`, bypassing GPU cancellation
- **Location:** `backend/app/providers/render/modal_provider.py:170-191` (`ModalRenderProvider.get_status`), `backend/app/services/reconcile_service.py:163-170` (`ReconcileService.reconcile`)
- **Trace:** `_poll()` classifies exceptions from `call.get(timeout=0)` by substring matching `type(exc).__name__` for `"Timeout"` / `"Cancel"` and returns `state="FAILED"` for **every other exception** (including transient Modal API/network/auth errors). Because `ReconcileService` only calls `render_provider.cancel()` when `status.state in {"QUEUED", "RUNNING"}`, a transient Modal RPC error causes reconciliation to skip cancellation and leave a runaway GPU function billing.

### P1-5 `[CONFIRMED]` `[Swallowed errors & fake resilience]` Swallowed partial-ZIP failure on `PAUSED_BUDGET_CAP` withholds full credit refund while delivering no ZIP
- **Location:** `backend/worker/render_worker.py:1158-1202, 1230-1268, 1300-1343` (`execute_worker_payload`), `backend/app/services/credit_service.py:580-603` (`CreditService.refund_job_credits`)
- **Trace:** If `_package_and_upload_zip()` raises on budget cap (e.g. R2 upload error or >4.8 GB ZIP cap), `execute_worker_payload()` catches `Exception`, leaves `partial_zip_key = None`, and still sends `outcome="PAUSED_BUDGET_CAP"` with `error_message` claiming *"Os frames já concluídos foram preservados."* Then `CreditService.refund_job_credits()` (`credit_service.py:580-591`) computes a proportional refund solely from `FrameStatus.RENDERED` count without checking `job.r2_output_key`, charging the customer for rendered frames they cannot download.

### P1-6 `[CONFIRMED]` `[Swallowed errors / leaky boundaries]` `EmailNotificationService` commits/rolls back caller DB sessions, blindly retries all errors with fixed `sleep(0.15)`, and sends "Pix" copy for credit-paid jobs
- **Location:** `backend/app/services/email_notification_service.py:114-127` (`_create_job_recovery_link`), `142-162` (`_send_with_retry`), `173, 183` (`notify_job_paid`), `201-204, 243-246, 303-306, 357-362` (`notify_job_*`), `321-325` (`notify_job_failed_after_payment`)
- **Trace:**
  - `_create_job_recovery_link()` calls `await self.session.commit()` and each `notify_job_*` calls `await self.session.rollback()` on any exception, mutating the transaction lifecycle of callers (`JobService`, `PaymentService`, `CreditService`, `ReconcileService`) sharing `self.session`.
  - `_send_with_retry()` retries ANY `Exception` (including permanent 401/403/400 Resend errors) after a hardcoded `await asyncio.sleep(0.15)`.
  - `notify_job_paid()` and `notify_job_failed_after_payment()` hardcode *"pagamento Pix"* even when invoked for credit-paid jobs (`credit_service.py:540`, `job_service.py:906`, `reconcile_service.py:246`).

### P1-7 `[CONFIRMED]` `[Swallowed errors]` Blender add-on worker thread does not catch `http.client.HTTPException`, wedging the modal operator forever
- **Location:** `blender-addon/render_farm_addon/operators.py:98-116` (`RENDERFARM_OT_submit._worker`), `184-218` (`RENDERFARM_OT_submit.modal`)
- **Trace:** `_worker()` only catches `(SubmitCancelled, ApiError, OSError, ValueError, KeyError)`. Standard library `http.client.HTTPException` subclasses such as `BadStatusLine`, `IncompleteRead`, and `InvalidURL` inherit directly from `Exception`, not `OSError`. If one is raised during `client.submit()`, the daemon thread dies silently without enqueueing `("error", ...)`. `modal()` never checks `self._thread.is_alive()`, so the 0.2s timer loops indefinitely with `state.is_running == True`, blocking any further submissions until the user presses ESC or restarts Blender.

### P1-8 `[CONFIRMED]` `[Swallowed errors]` Frontend silently logs out users on transient `/auth/me` errors and hides topup polling errors forever
- **Location:** `frontend/src/context/AuthContext.tsx:40-51` (`AuthProvider.refreshUser`), `frontend/src/pages/AccountCreditsPage.tsx:110-131` (`AccountCreditsPage`)
- **Trace:**
  - `getAuthMe()` (`frontend/src/api/client.ts:274-283`) explicitly maps only `401` to `null` and rethrows `5xx`/network errors, but `AuthProvider.refreshUser()` catches all errors and calls `setUser(null)`, silently logging out authenticated users during brief backend restarts or network blips.
  - `AccountCreditsPage` polls `getCreditTopup()` every 3s with `.catch(() => {})` (`lines 126-128`), swallowing `401`, `404`, and `500` responses indefinitely behind an eternal *"Aguardando confirmação do pagamento"* spinner.

### P1-9 `[CONFIRMED]` `[Leaky boundaries]` Raw SQL and duplicated domain rules in route handlers + full-table pending-topup scan in `CreditService`
- **Location:**
  - `backend/app/api/routes/admin.py:73-89` (`_is_stuck`), `126-171` (`admin_overview`), `174-245` (`admin_jobs`)
  - `backend/app/api/routes/account.py:24-36` (`_is_output_available`), `40-135` (`list_account_jobs`)
  - `backend/app/api/routes/credits.py:78-112` (`list_credit_ledger`)
  - `backend/app/services/credit_service.py:245-254` (`CreditService.create_pix_topup`) + `backend/app/db/repositories.py:640-647` (`CreditTopupRepository.list_pending_topups`)
  - `backend/scripts/preflight_check.py:130` (`check_storage`)
- **Trace:**
  - `admin.py` executes raw SQLAlchemy queries (`select`, `outerjoin`, `func.sum`) inside route handlers and re-implements stuck-job deadline thresholds (`_is_stuck`) duplicated from `ReconcileService.reconcile()` (`reconcile_service.py:126-195`).
  - `account.py` directly instantiates `JobRepository` and `CreditLedgerRepository`, embedding file-availability, paid-amount fallback, and refund-classification rules in the HTTP route.
  - `CreditService.create_pix_topup()` calls `list_pending_topups()` which runs `SELECT * FROM credit_topups WHERE status = 'PENDING'` across **all users** with no `user_id` predicate or `LIMIT`, then filters `candidate.user_id == user.id` in Python.
  - `preflight_check.py:130` accesses private attribute `storage._client.list_objects_v2` (`# type: ignore[attr-defined]`).

### P1-10 `[CONFIRMED]` `[Leaky boundaries / contract drift]` Admin status filter drops 7 of 15 `JobStatus` states; untyped `inspection` dict; inconsistent email validators; duplicated UI business rules
- **Location:**
  - `frontend/src/pages/AdminPage.tsx:21-31` (`JOB_STATUSES`) vs `backend/app/db/models.py:32-47` (`JobStatus`)
  - `backend/app/schemas/job.py:56,82` (`InspectJobResponse.inspection`, `JobDetailResponse.inspection`) vs `frontend/src/api/types.ts:57-79` (`InspectionReportData`)
  - `backend/app/schemas/job.py:19-25` (`CreateJobRequest.validate_email_format`) vs `backend/app/schemas/auth.py:7-18` (`_normalize_and_validate_email`) vs `backend/app/schemas/recovery.py:14-27` (`RecoveryRequestEmailPayload.validate_email_format`)
  - `frontend/src/components/UploadZone.tsx:27,161-168` (`UploadZone`), `frontend/src/pages/JobPage.tsx:280-285` (`JobPage`), `frontend/src/components/PreviewApproval.tsx:40-41,221-224` (`PreviewApproval`), `frontend/src/components/PixCheckout.tsx:59-64` (`PixCheckout`), `frontend/src/components/ui/PageShell.tsx:479,492` (`PageShell`)
- **Trace:**
  - `AdminPage.tsx` only lists 8 statuses in `JOB_STATUSES`, omitting `PAUSED_BUDGET_CAP`, `AWAITING_PAYMENT`, `REJECTED`, `INSPECTING`, `INSPECTED`, `UPLOADED`, `CREATED`. Admins cannot filter budget-capped or awaiting-payment jobs.
  - Backend schemas expose `inspection: dict[str, Any]` without validating element types (`missing_files`, `unbaked_physics_warnings`), while frontend components dereference typed `MissingFileItem` and `PhysicsFinding` objects (`InspectionReport.tsx:117-122`).
  - `CreateJobRequest.validate_email_format` is weaker than `auth.py`/`recovery.py`: it permits whitespace and empty local parts (e.g. `"@a.b"`, `"a b@c.d"`), which fail later if passed to `/auth/request-otp` or `/recovery/request-email`.
  - Frontend UI components duplicate business rules: auto-preview cleanliness check (`UploadZone.tsx:161-168`), credit-balance eligibility (`JobPage.tsx:281-285`, `PreviewApproval.tsx:221-224`, `PixCheckout.tsx:59-64`), remaining-frame subtraction (`PreviewApproval.tsx:40-41`), 1 GB upload cap (`UploadZone.tsx:27`), and hardcoded `"R$ 4,90"` minimum price copy (`PageShell.tsx:479,492`).

### P1-11 `[CONFIRMED]` `[Weak tests]` Zero test coverage for entire Admin API & credit adjustments, zero frontend unit tests, and mocked-away cancellation/reconciliation failure paths
- **Location:**
  - Zero tests for `backend/app/api/routes/admin.py:1-345`, `backend/app/api/deps.py:162-170` (`get_current_admin`), `backend/app/services/credit_service.py:631-672` (`adjust_credits_admin`), `frontend/src/pages/AdminPage.tsx:1-446` — grep for `admin` across `backend/tests/*.py` and `frontend/e2e/*.ts` returns **0 matches**.
  - `backend/tests/test_security_and_hardening.py:965-1021` (`test_section8_neutral_http_worker_registry_and_remote_inspection`): monkeypatches `worker.http_server.execute_modal_render` to a no-op lambda returning `{"outcome": "COMPLETED"}`, sleeps `0.05s`, and asserts `assert await rp.cancel(pid) is True` — asserting only the mock/in-memory dict flag while missing P1-1 completely.
  - `backend/tests/test_security_and_hardening.py:293-380` (`test_c1_reconciler_retries_paid_cancels_stuck_and_auto_refunds`): only exercises `_FlakyRenderProvider(fail_submit=False)`, never `fail_submit=True`, which missed P0-1 (`updated_at` reset infinite-retry loop).
  - `backend/tests/test_modal_provider.py:185`: `R2StorageProvider` is only constructed; zero methods (`delete_objects`, `delete_prefix`, `read_bytes_prefix`, `get_object_size`) are tested. `ModalRenderProvider.get_status()` and `cancel()` have zero tests.
  - `blender-addon/tests/conftest.py:1-76` mocks `bpy` solely so package import succeeds, but `operators.py` and `bpy_adapter.py` have zero tests (which missed P1-7).
  - `frontend/` has **no unit test runner** (only 4 Playwright E2E specs not run in CI, testing happy paths except single-use recovery replay).

#### Critical-Flow Real Failure-Path Test Matrix

| Critical Flow | Real Failure Paths Exercised by Tests | Untested / Mocked-Away Failure Paths |
| --- | --- | --- |
| **1. Upload → Confirm → Inspect → Preview → Quote** | Fake `.blend` magic bytes & cleanup (`test_storage_local.py:199`); oversized/undersized local PUT (`test_security_and_hardening.py:675`); missing Blender binary & inspect timeout (`test_inspect_parser.py:188,199`); non-Cycles, missing textures, external physics cache, frame/res/sample caps (`test_inspect_parser.py`, `test_security_and_hardening.py:175`); provider timeout cap rejection (`test_security_and_hardening.py:662`); strict GPU VRAM OOM & budget-cap partial ZIP (`test_render_worker.py:356`, `test_batch_render_worker.py:341`, `test_security_and_hardening.py:453,712`); preview/create rate limits (`test_rate_limit.py`, `test_security_and_hardening.py:582`). | `JobService.inspect_job` error transition (`INSPECTING -> FAILED`) via `HttpInspectionProvider`/`ModalInspectionProvider` (only happy-path `get_inspect_runner` mock in `test_storage_local.py:100`); `JobService.start_preview` provider failure (`PREVIEWING -> FAILED`); partial-ZIP upload failure on `PAUSED_BUDGET_CAP`; R2 storage errors (`R2StorageProvider` untested); Blender add-on `operators.py` network/HTTP exceptions. |
| **2. Pix Payment / Credits Wallet → Full Render → Refund** | Invalid/stale/body-mismatched MP webhook signatures (`test_payment_idempotency.py:191`, `test_security_and_hardening.py:873`); duplicate webhook & webhook-vs-sync race (`test_payment_idempotency.py:229,260`); fast webhook 503 retry (`test_security_and_hardening.py:383`); concurrent double-spend on credits balance (`test_frente_c_credits_and_ledger.py:399`); negative balance DB `CHECK` & partial unique refund index (`test_frente_b_accounts_and_history.py:757`, `test_frente_c_credits_and_ledger.py:701`); credit refund on stuck job & `PAUSED_BUDGET_CAP` (`test_frente_c_credits_and_ledger.py:513,620`). | **Sustained dispatch failure past `stuck_paid_seconds` (P0-1)**; **late Pix payment after credit payment or Pix rotation (P0-2)**; **Mercado Pago API 5xx/timeout on charge, status, or refund**; **ReconcileService mid-loop DB error / missing rollback (P0-4)**; `pay-with-credits` initial render dispatch failure; `GET /credits/topups/{id}` auto-poll failure; `HttpRenderProvider` real cancellation (P1-1); `ModalRenderProvider.get_status`/`cancel` failures (P1-4). |
| **3. OTP Auth, Recovery Links & Admin Controls** | Expired OTP, 5-attempt burn, single-use replay, rate limits (`test_frente_b_accounts_and_history.py:273,327`); session rotation & revoked cookie rejection (`:225`); anti-IDOR claim rejection (`:386`); CSRF missing/evil/`null` Origin (`:487`); recovery anti-enumeration, rate limits, expired token, concurrent single-use race (`test_frente_a_recovery_and_email.py:553,629,715`). | **`AuthService.request_otp` email provider outage (P1-3)**; **100% of `/api/v1/admin/*` routes, `get_current_admin` RBAC (404/403/200), `CreditService.adjust_credits_admin` conflict/insufficient balance/idempotency — ZERO tests exist**; frontend `AuthContext` 5xx logout bug (P1-8). |

---

## P2 Findings

### P2-1 `[CONFIRMED]` `[Dead code]` Unreferenced functions, classes, and properties (verified with repo-wide grep)
Evidence from `Select-String` across all `.py`, `.ts`, `.tsx` files (excluding `.git`, `node_modules`, `.venv`, caches, `audit`):

1. `backend/app/providers/email/base.py:7-14` (`EmailMessage`) — **0 callers** (only defined in `base.py:7` and re-exported in `backend/app/providers/email/__init__.py:1,7`).
2. `backend/app/db/repositories.py:304-312` (`FrameRepository.list_pending_frames`) — **0 references** outside definition.
3. `backend/app/providers/storage/base.py:51-58`, `local.py:127-137`, `r2.py:136-149` (`StorageProvider.upload_from_path`) — **0 callers** anywhere in backend, scripts, or tests.
4. `backend/app/providers/payment/mock_pix.py:87-90` (`MockPixGateway.mark_status`) — **0 references** outside definition.
5. `backend/app/providers/storage/local.py:23-24` (`LocalStorageProvider.root_dir`) — **0 references** outside definition/docstring.
6. `backend/app/services/recovery_service.py:72-74` (`RecoveryRateLimiter.reset`) — **0 callers** (`Select-String '\.reset\('` matched only `state.reset()` in add-on and Turnstile widget resets in frontend).
7. `frontend/src/api/client.ts:464-476` (`loadLastJobSession`) & write-only `LAST_JOB_KEY` (`"rf_last_job"` written at `client.ts:448`, deleted at `recentJobs.ts:153`) — **0 callers** reading `loadLastJobSession` or `"rf_last_job"`.
8. `frontend/src/components/ui/Stepper.tsx:12-18` (`getFlowStep`) — **0 references** outside definition.
9. **Zero-production-caller (test-only / speculative) code:**
   - `backend/app/services/credit_service.py:674-711` (`CreditService.record_chargeback_reversal`) — only hit outside definition is `backend/tests/test_frente_c_credits_and_ledger.py:723`.
   - `backend/app/db/repositories.py:65-69` (`JobRepository.get_for_update`) — only hit outside definition is `backend/tests/test_postgres_persistence.py:71`.
   - `backend/app/core/config.py:162` (`Settings.enable_card_payments`) + `CreditLedgerEntryType.TOPUP_CARD` (`backend/app/db/models.py:70`, `backend/app/services/credit_service.py:333-337`) — serialized in `GET /api/v1/credits/balance` (`routes/credits.py:72`) and typed in `frontend/src/api/types.ts:220`, but **0 frontend components** read `enable_card_payments` and **0 code paths** create a `"card"` topup.

### P2-2 `[CONFIRMED]` `[Duplicate logic]` Repeated code blocks across worker, backend services/routes, and frontend
- **Budget-cap packaging & callback triplicated:** `backend/worker/render_worker.py:1158-1211`, `1230-1277`, and `1300-1352` (`execute_worker_payload`) copy-paste the same ~45-line partial-ZIP + `complete` callback + return dict sequence three times.
- **`_as_utc()` duplicated 7 times:** Defined in `backend/app/api/routes/admin.py:69`, `backend/app/services/payment_service.py:59`, `backend/app/services/credit_service.py:63`, `backend/app/services/reconcile_service.py:40`, plus inline copies in `backend/app/api/routes/account.py:31`, `backend/app/services/recovery_service.py:226`, and `backend/app/services/email_notification_service.py:42`.
- **Service wiring & DTO mapping duplicated across routes/services:** `CreditService` and `ReconcileService` are manually instantiated across `routes/jobs.py:221`, `routes/credits.py:31`, `routes/admin.py:105,323`, `routes/internal.py:158`, `services/job_service.py:872,892`, `services/payment_service.py:449`, and `services/reconcile_service.py:76` instead of FastAPI dependencies in `deps.py`. `ReconcileResponse(...)` construction is duplicated verbatim in `routes/admin.py:92-102` (`_reconcile_response`) and `routes/internal.py:168-177` (`trigger_reconciliation`).
- **Frontend BRL parsing duplicated:** `frontend/src/pages/AccountCreditsPage.tsx:35-45` (`parseBrlInputToCentavos`) and `frontend/src/pages/AdminPage.tsx:33-44` (`parseBrlToCentavos`).
- **Frontend email validation & OTP verification duplicated:** Inline email check repeated in `UploadZone.tsx:104`, `AuthModal.tsx:39`, `RecoveryPage.tsx:130`, and `PageShell.tsx:153`. OTP request/verify/claim flow is duplicated between `AuthModal.tsx:97-125` and `JobStatus.tsx:83-117` (with drift: `JobStatus.tsx:96-98` claims the current `accessToken` from `sessionStorage`, whereas `AuthModal.tsx:106-109` only claims `localStorage` `listRecentJobs()`).

### P2-3 `[CONFIRMED]` `[Over-engineering]` Unnecessary registry indirection, test-only DI shim, and redundant lazy-init wrappers
- **Single-use global plugin registry with circular imports:** `backend/app/providers/render/registry.py:1-77` (`_REGISTRY`, `register_render_provider`, `get_render_provider_builder`, `list_registered_render_providers`) builds a mutable global registry exclusively for `RenderProvider` (3 static implementations: `local`, `modal`, `http`), while the other 4 provider types in `backend/app/providers/factory.py` use plain `if mode == ...` blocks. This forces lazy circular imports back into `factory.py` (`registry.py:41,61`) and has zero runtime callers of `register_render_provider` outside its own module and `test_security_and_hardening.py:1057`.
- **Legacy test-only DI seam in production dependency graph:** `backend/app/api/deps.py:50-88` (`get_inspect_runner`, `InspectRunnerDep`, `get_job_service`) and `backend/app/services/job_service.py:116-133` (`JobService.__init__`) maintain a dual `inspect_runner` vs `inspection_provider` branch solely to support one test override (`backend/tests/test_storage_local.py:123`).
- **Redundant rate-limiter lazy-init helpers:** `backend/app/api/routes/auth.py:24-32` (`_get_otp_rate_limiter`) and `backend/app/api/routes/recovery.py:21-31` (`_get_rate_limiter`) repeat lazy initialization of `request.app.state.*_rate_limiter` that `create_app()` (`backend/app/main.py:66-73`) already unconditionally sets.
- **Cross-provider helper coupling:** `backend/app/providers/render/http_provider.py:23` imports `sanitize_modal_payload` from sibling `modal_provider.py` rather than sharing a neutral serializer on `WorkerRenderPayload`.

### P2-4 `[CONFIRMED]` `[Swallowed errors / resource hygiene]` Minor worker & frontend lifecycle leaks
- `backend/worker/render_worker.py:889-890` (`_handle_completed_frame`): `dest_in_pkg.write_bytes(output_file.read_bytes())` buffers an entire rendered frame (potentially >100 MB for multilayer EXR) in RAM instead of `shutil.copy2`.
- `backend/worker/render_worker.py:1461-1489, 1514-1515` (`execute_worker_payload`, `main`): `main()` always exits with code `0` even when an unhandled exception fails both the render and the error callback, causing `LocalRenderProvider.get_status()` (`backend/app/providers/render/local.py:118-119`) to report `COMPLETED`.
- `backend/worker/http_server.py:32` (`WorkerJobRegistry._jobs`), `backend/app/providers/render/local.py:59` (`LocalRenderProvider._processes`), and `frontend/src/pages/RecoveryPage.tsx:30` (`inFlightExchanges`): unbounded in-memory maps that never evict completed/failed entries.
- `backend/scripts/run_reconcile.py:39-69` (`run_reconcile`): omits `email_provider` wiring (forcing lazy provider construction per notification) and omits `synced_topups` / `refunded_credit_jobs` from the summary log line.

---

## Not Inspected

Files not opened during this audit (behavior not inferred from filenames):
- **Root & Docs:** `.clineignore`, `.env`, `.env.example`, `.gitignore`, `.telegram_handoff.md`, `DESIGN-FIX.md`, `DESIGN-V3.md`, `DESIGN.md`, `PROJECT_SPEC.md`, `README.md`, `Revisão técnica — render-farm-v1.md`, `docker-compose.yml`, `iniciar_local.bat`, `scripts/dev_up.ps1`, `.github/workflows/ci.yml`, `docs/DEPLOY-PRODUCTION.md`, `docs/PLAN-V2-RECOVERY-ACCOUNTS-CREDITS.md`, `docs/adr/0001-presigned-urls-and-worker-isolation.md`, `docs/adr/0002-preview-frame-reuse-and-pure-cycles-pricing.md`, `docs/adr/0003-idempotent-pix-webhooks-and-active-polling.md`.
- **Backend:** `backend/.dockerignore`, `backend/Dockerfile`, `backend/pyproject.toml`, `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/script.py.mako`, `backend/alembic/versions/0001_initial_schema.py` through `0004_credits_ledger_and_topups.py`, `backend/worker/Dockerfile`, `backend/app/core/logging.py`, `backend/app/core/security_headers.py`, `backend/app/db/base.py`, `backend/scripts/smoke_persistent_batch.py`, all `__init__.py` files.
- **Blender Add-on:** `blender-addon/README.md`, `blender-addon/pyproject.toml`, `blender-addon/build_zip.py`, `blender-addon/smoke_test_blender.py`, `blender-addon/render_farm_addon/__init__.py`, `blender_manifest.toml`, `panel.py`, `preferences.py`, `properties.py`.
- **Frontend:** `frontend/package.json`, `frontend/package-lock.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/playwright.config.ts`, `frontend/postcss.config.js`, `frontend/tailwind.config.js`, `frontend/index.html`, `frontend/src/index.css`, `frontend/src/main.tsx`, `frontend/src/vite-env.d.ts`, `frontend/src/pages/DevPreviewPage.tsx`, `frontend/src/pages/StyleguidePage.tsx`, `frontend/src/components/ui/Button.tsx`, `Input.tsx`, `KeyValueList.tsx`, `LogoMark.tsx`, `Message.tsx`, `Panel.tsx`, `Progress.tsx`, `frontend/e2e/tsconfig.json`, `frontend/e2e/global-setup.ts`, `frontend/e2e/fixtures/make_fixture.py`, `frontend/e2e/helpers/api.ts`, `auth.ts`, `devEmails.ts`.
