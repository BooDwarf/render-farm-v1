# 03 — Critical-Flow Failure Traces

## Project Context (Confirmed from `audit/01-tooling-inventory.md`, `audit/02-structural-findings.md` & Inspected Code)

- **What the app does:** Self-serve Blender Cycles mini render farm. Users upload `.blend` files to presigned storage, run headless Blender inspection and watermarked preview renders to compute a fixed BRL quote, pay via Pix (Mercado Pago) or pre-paid credits wallet, and download rendered frames as `.zip`.
- **Stack:** FastAPI + SQLAlchemy 2 (async) + Alembic + PostgreSQL 16 (`backend/app/`); isolated Python 3.11+ Blender Cycles worker (`backend/worker/`); React 19 + TypeScript 5.7 SPA (`frontend/`); Blender 4.2+/5.x extension (`blender-addon/`).
- **The 3 critical flows:**
  1. **Flow 1:** Upload → magic-byte confirmation → headless Blender inspection → watermarked preview → BRL quote (`POST /api/v1/jobs` → `PUT <storage>` → `confirm-upload` → `inspect` → `preview` → worker callbacks `/internal/jobs/{id}/frames/{n}`, `/stage`, `/complete`).
  2. **Flow 2:** Payment & fulfillment: Pix charge/webhook/15s active polling OR atomic credits hold/topup → full render dispatch → budget-cap partial ZIP / automatic refund (`payments/pix`, `webhooks/mercadopago`, `payments/sync`, `credits/topups/pix`, `pay-with-credits`, `dispatch_full_render`, `report_job_complete`, `ReconcileService`, `CleanupService`).
  3. **Flow 3:** Passwordless OTP auth (`rf_session` HttpOnly cookie + CSRF origin check), single-use email recovery links, and admin operational controls (`/api/v1/auth/*`, `/api/v1/recovery/*`, `/api/v1/admin/*`).
- **Production scope:** Public internet, real BRL payments (Mercado Pago Pix + pre-paid user credit liability), untrusted user-uploaded `.blend` files, and admin credit/maintenance controls.

---

## Executive Verdict Matrix

| Critical Flow | 1. Malformed Input | 2. Duplicate Action (<100ms) | 3. Mid-Flight DB / FS / External API Failure |
| --- | --- | --- | --- |
| **Flow 1: Upload → Inspect → Preview → Quote** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** |
| **Flow 2: Payment / Credits → Render → Refund** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** |
| **Flow 3: OTP Auth, Recovery & Admin** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** | **SILENTLY CORRUPTS STATE** |

---

## Flow 1: Upload → Confirm → Inspect → Preview → Quote

### Scenario 1.1 — Malformed Input (Missing Fields, Wrong Types, Boundary Values, Tampered IDs)

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **Job creation schema & boundary inputs:**
   - `backend/app/api/routes/jobs.py:create_job:78-101` → `backend/app/schemas/job.py:CreateJobRequest:10-25`: missing required fields, wrong types, or `file_size_bytes <= 0` fail FastAPI/Pydantic validation with HTTP 422.
   - `backend/app/services/job_service.py:JobService.create_job:156-160` → `backend/app/services/blend_validator.py:sanitize_and_validate_filename:22-44` & `validate_file_size:47-59`: rejects path traversal (`../`), `.zip`, non-`.blend` extensions, and `file_size_bytes > 1_073_741_824` with `FileValidationError` → HTTP 422 (`backend/app/main.py:handle_file_validation:101-103`).
   - **Defect `[P1][CONFIRMED]` (`backend/app/schemas/job.py:CreateJobRequest.validate_email_format:19-25`):** Only checks `if "@" not in email or "." not in email.split("@")[-1]:`. Malformed emails such as `"@a.bc"`, `"a b@c.d"`, or `"user@domain."` pass validation and are persisted to `render_jobs.customer_email` (`backend/app/services/job_service.py:JobService.create_job:177,186-187`). Downstream, `backend/app/schemas/auth.py:_normalize_and_validate_email:7-18`, `backend/app/schemas/recovery.py:RecoveryRequestEmailPayload.validate_email_format:14-27`, Mercado Pago `payer.email` (`backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.create_pix_charge:116`), and Resend (`backend/app/providers/email/resend_email.py:ResendEmailProvider.send_email:70-73`) all reject those addresses, leaving the job unrecoverable and unpayable via Pix.
2. **Tampered `job_id`, `X-Job-Token`, and presigned upload:**
   - Non-UUID `job_id` rejected by FastAPI path parsing with HTTP 422.
   - Unknown `job_id` → `backend/app/services/job_service.py:JobService.get_authorized_job:206-208` raises `JobNotFoundError` → HTTP 404.
   - Wrong/missing `X-Job-Token` for another user's job → `backend/app/services/job_service.py:JobService.get_authorized_job:209-220` (`backend/app/core/security.py:verify_token_hash:19-22`) raises `UnauthorizedJobAccessError` → HTTP 403.
   - Tampered local PUT signature, `cl`, or path traversal → `backend/app/api/routes/local_storage.py:_ensure_local_mode_and_signature:26-44` & `upload_local_object:77-92` rejects with HTTP 403/400/413 and unlinks `.uploading` temp file.
   - Fake `.blend` bytes or gzip/zstd decompression bomb → `backend/app/services/job_service.py:JobService.confirm_upload:251-258` caps prefix read to 65,536 bytes and `backend/app/services/blend_validator.py:validate_blend_magic_bytes:66-114` caps decompression probe to 64 bytes (`MAX_DECOMPRESSED_PROBE_BYTES=64`), deletes the object, transitions `CREATED -> FAILED`, commits, and returns HTTP 422.
3. **Malformed inspection report JSON (remote HTTP/Modal worker boundary):**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/job_service.py:JobService.inspect_job:303-358`, `backend/app/services/inspection_service.py:evaluate_inspection_report:208-226`):** `inspect_job()` atomically commits `UPLOADED -> INSPECTING` at `job_service.py:317`. The `try/except` block (`lines 320-336`) only wraps `inspection_provider.inspect_blend()`. `evaluate_inspection_report(raw_report, ...)` runs at `line 338` **outside** `try/except`. If a remote inspection response contains `null` or non-integer values for `frame_start`, `frame_end`, `frame_step`, `total_frames`, `resolution_x`, `resolution_y`, `resolution_percentage`, or `samples`, `int(...)` raises an unhandled `TypeError`/`ValueError` (HTTP 500). The job stays committed in `INSPECTING`. Because `INSPECTING` is in `ACTIVE_PROTECTED_JOB_STATUSES` (`backend/app/db/repositories.py:31-40`) and is **absent** from both `ReconcileService.reconcile()` (`backend/app/services/reconcile_service.py:104-203`) and `STUCK_CANDIDATE_STATUSES` (`backend/app/api/routes/admin.py:54-60`), the job is permanently wedged in `INSPECTING` and its `.blend` file leaks in storage forever.
4. **Worker callback boundary values & missing state checks:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/schemas/worker.py:BoundedDurationSec:5`, `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:776-799`, `backend/app/services/pricing_service.py:calculate_price_quote:59-65`):** `BoundedDurationSec` allows `0.0` (`Field(ge=0.0, le=86400.0)`). If a worker reports `pure_render_sec_list=[0.0]`, `sample_times` is truthy (`job_service.py:776`), bypassing `if not sample_times:` (`line 781`), and `calculate_price_quote()` (`pricing_service.py:64-65`) raises unhandled `ValueError` → HTTP 500 (no handler in `backend/app/main.py:75-114`), leaving the job stuck in `PREVIEWING` until reconciler timeout (480s).
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/job_service.py:JobService.handle_worker_frame_callback:709-739`):** Validates `job_id` scope on keys (`lines 726-727`) and seeded `frame_number` (`lines 720-724`), but **never checks `job.status`**. A valid 2-hour callback token (`backend/app/core/config.py:Settings.worker_callback_ttl_seconds:39`) can overwrite `JobFrame.status`, `r2_clean_key`, `r2_watermarked_key`, and `pure_render_sec` after the job is already `AWAITING_PAYMENT`, `DONE`, `FAILED`, or `EXPIRED`.
   - **Defect `[P0][CONFIRMED]` (`backend/app/schemas/worker.py:WorkerCompleteCallbackRequest:28`, `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:832-839`):** For `mode="full"`, `outcome="COMPLETED"`, `output_zip_key` is optional (`str | None = None`). If `output_zip_key` is `None` or blank (`validate_job_scoped_storage_key` returns `None`, `job_service.py:96-97`), lines `837-839` set `job.r2_output_key = None` and transition the job to `DONE`. The paid job is marked completed with no downloadable artifact and excluded from automatic refund queries (`backend/app/db/repositories.py:JobRepository.list_refundable_unfulfilled_jobs:174-177`).

---

### Scenario 1.2 — Same User Triggering the Action Twice Within 100ms

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **`POST /api/v1/jobs` (2× within 100ms):**
   - `backend/app/api/routes/jobs.py:create_job:77-101` → `backend/app/services/job_service.py:JobService.create_job:147-196`: No idempotency key exists on `CreateJobRequest`.
   - If Cloudflare Turnstile is disabled or request uses `X-RenderFarm-Addon-Key` (`jobs.py:87-88`), both calls pass `PreviewRateLimitService.check_create_job_allowed()` (`backend/app/services/rate_limit_service.py:60-83`) via an unlocked `SELECT COUNT(*)` (`backend/app/db/repositories.py:JobRepository.count_recent_created_jobs:125-138`), bypassing `job_create_rate_limit_max` at the boundary (`N-1`) and creating two separate `RenderJob` rows.
2. **`PUT /storage/local/{key}` (2× within 100ms, dev/local storage):**
   - **Defect `[P1][CONFIRMED]` (`backend/app/api/routes/local_storage.py:upload_local_object:65-92`):** Both concurrent uploads write to the exact same hardcoded temporary path `dest_path.with_suffix(dest_path.suffix + ".uploading")` (`line 65`). Concurrent `open("wb")` calls interleave/truncate writes; the first calls `tmp_path.replace(dest_path)` (`line 88`) and the second either crashes with `FileNotFoundError` or replaces `dest_path` with truncated bytes / unlinks the in-progress file in `except` (`line 91`). (In production `R2StorageProvider`, S3 PUT is object-atomic last-writer-wins.)
3. **`POST /api/v1/jobs/{job_id}/confirm-upload` (2× within 100ms):**
   - `backend/app/services/job_service.py:JobService.confirm_upload:260-278`: Uses atomic `JobRepository.claim_transition(from_status=CREATED, to_status=UPLOADED)` (`backend/app/db/repositories.py:71-92`). Winner gets `rowcount == 1` and returns 200; loser gets `rowcount == 0`, rolls back, and returns HTTP 409. **Sub-step fails cleanly.**
4. **`POST /api/v1/jobs/{job_id}/inspect` (2× within 100ms):**
   - `backend/app/services/job_service.py:JobService.inspect_job:303-317`: Uses atomic `claim_transition(from_status=UPLOADED, to_status=INSPECTING)`. Winner returns 200; loser rolls back and returns HTTP 409. **Sub-step fails cleanly.**
5. **`POST /api/v1/jobs/{job_id}/preview` (2× within 100ms):**
   - **Same `job_id`:** `backend/app/services/job_service.py:JobService.start_preview:419-432` uses atomic `claim_transition(from_status=INSPECTED, to_status=PREVIEWING)`. Winner seeds `JobFrame` rows and dispatches once; loser rolls back and returns HTTP 409. **Same-job sub-step fails cleanly.**
   - **Defect `[P1][CONFIRMED]` (Two distinct jobs by same user within 100ms — `backend/app/services/job_service.py:JobService.start_preview:387-424`, `backend/app/services/rate_limit_service.py:PreviewRateLimitService.check_allowed:85-123`):** `check_allowed()` runs unlocked `SELECT COUNT(*)` queries (`repositories.py:94-123`) before `preview_requested_at` is written (`job_service.py:412,446`). Two concurrent preview requests when at `max_previews - 1` (4/5) or `daily_global_preview_limit - 1` (99/100) both pass and both dispatch paid GPU previews, breaching both per-user and global daily spend caps.
6. **Worker `/complete` and `/frames/{n}` callbacks (2× within 100ms):**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/job_service.py:JobService.handle_worker_complete_callback:760-862`):** Uses non-atomic ORM `transition_job()` + `session.commit()` with no `WHERE status = :expected` guard. Two concurrent `complete` callbacks both load the pre-transition status, both commit HTTP 200, and for `mode="full"` **both** execute post-commit notifications (`lines 865-922`), creating duplicate `RecoveryToken` rows and sending duplicate emails. If `complete(COMPLETED)` races with a timeout/reconciler `FAILED`, the later ORM commit silently overwrites `AWAITING_PAYMENT` or `DONE` with `FAILED` (or vice versa).
   - **Defect `[P1][CONFIRMED]` (`backend/app/db/repositories.py:FrameRepository.upsert_frame:322-358`):** Performs unlocked `SELECT`-then-`INSERT`/`UPDATE` without monotonicity guard (`RENDERED` can be regressed to `PENDING`/`FAILED` by an out-of-order retry callback; on unseeded frames, concurrent inserts raise unhandled `IntegrityError` → HTTP 500).

---

### Scenario 1.3 — Database, Filesystem, or External API Failing Halfway Through

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **R2/storage failure in `create_job` after DB commit:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/job_service.py:JobService.create_job:186-195`):** Commits the new `RenderJob` (`line 187`) **before** calling `storage.generate_presigned_upload_url()` (`line 190`). If presigning fails (R2 credential/config/client error), the `CREATED` row persists permanently in PostgreSQL, consumes one slot of the client's 24h `job_create_rate_limit_max` quota (`rate_limit_service.py:74`), and its `raw_access_token` is lost forever.
2. **DB error or process crash during `inspect_job`:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/job_service.py:JobService.inspect_job:303-359`, `backend/app/db/repositories.py:31-40`, `backend/app/services/reconcile_service.py:104-203`):**
     - `line 317` commits `UPLOADED -> INSPECTING`.
     - If the API process crashes during `inspection_provider.inspect_blend()` (`lines 321-325`), OR the DB fails on the error-recovery commit (`lines 328, 334`), OR the DB fails on the final commit (`line 358`), the job stays in `INSPECTING`.
     - Because `INSPECTING` is in `ACTIVE_PROTECTED_JOB_STATUSES` (`repositories.py:33`) and is not scanned by `ReconcileService.reconcile()` (`reconcile_service.py:104-203`) or `admin.py:STUCK_CANDIDATE_STATUSES` (`admin.py:54-60`), the job is permanently stuck in `INSPECTING` and its uploaded `.blend` (up to 1 GB) is never purged from R2.
3. **R2/storage failure during `start_preview` payload construction:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/job_service.py:JobService.start_preview:446-466`):**
     - `line 446` commits `INSPECTED -> PREVIEWING`, sets `preview_requested_at = now` (burning preview quota), and inserts all `JobFrame` rows.
     - `line 449` calls `await self._build_preview_payload(...)` (which invokes `storage.generate_presigned_download_url` and `generate_presigned_upload_url` at `lines 561-585`) **outside** the `try/except` block (`lines 455-465`).
     - Any R2/storage exception returns HTTP 500 while leaving the job stuck in `PREVIEWING` with `provider_job_id = None` and quota consumed until reconciler Step 4 expires it after `480s`.
4. **DB commit failure AFTER `render_provider.submit_render()` succeeds in `start_preview`:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/job_service.py:JobService.start_preview:455-469`):**
     - `line 456` spawns the remote Modal/HTTP GPU preview job.
     - `lines 467-468` (`job.provider_job_id = provider_job_id; await self.session.commit()`) run **outside** `try/except`.
     - If the DB commit fails, HTTP 500 is returned while the remote GPU worker is running and billing. Because `job.provider_job_id` remains `None`, `ReconcileService` Step 4 (`reconcile_service.py:193`) cannot call `render_provider.cancel()` if the worker hangs.
5. **Local worker failure when API callback endpoint is unreachable:**
   - **Defect `[P2][CONFIRMED]` (`backend/worker/render_worker.py:execute_worker_payload:1461-1489`, `main:1514-1515`, `backend/app/providers/render/local.py:LocalRenderProvider.get_status:118-119`):** If `_post_callback(..., "complete", ...)` fails during an outage, `main()` still exits with status code `0`, causing `LocalRenderProvider.get_status()` to report `COMPLETED`.

---

## Flow 2: Payment & Fulfillment (Pix / Credits → Full Render → Partial ZIP / Refund)

### Scenario 2.1 — Malformed Input (Missing Fields, Wrong Types, Boundary Values, Tampered IDs)

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **Credits topup & job credit payment inputs:**
   - `POST /api/v1/credits/topups/pix` (`backend/app/api/routes/credits.py:create_pix_topup:115-136`, `backend/app/schemas/credits.py:CreatePixTopupRequest:33-34`): missing/wrong types or `amount_centavos` outside `1000..200_000` fail with HTTP 422. (`CreatePixTopupRequest` hardcodes `1000..200_000` instead of reading `Settings.credit_topup_min_centavos`/`max_centavos`, `backend/app/core/config.py:160-161`.)
   - Tampered `topup_id` on `GET /credits/topups/{id}` or `POST .../sync` → `backend/app/services/credit_service.py:CreditService.get_user_topup:400-404` checks `topup.user_id != user.id` → HTTP 404.
   - Tampered `job_id` or missing auth on `POST /jobs/{id}/pay-with-credits`: `CurrentUserDep` (`deps.py:153-156`) enforces 401; `enforce_csrf_for_cookie_auth` (`core/csrf.py:38-59`) enforces 403; `CreditService.hold_job_credits()` (`credit_service.py:438-462`) enforces ownership (403), `AWAITING_PAYMENT` status (409), positive quote (400), and sufficient balance (409).
2. **Webhook signature, malformed JSON, and staging mock route:**
   - `backend/app/services/payment_service.py:PaymentService.process_webhook:359-374` → `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.verify_webhook_signature:249-334`: rejects missing/invalid `x-signature`, stale `ts` (>300s), mismatched query vs body `data.id`, and invalid JSON with `UnauthorizedJobAccessError` → HTTP 403.
   - **Defect `[P1][CONFIRMED]` (`backend/app/api/routes/webhooks.py:_resolve_gateway_for_webhook:29-32`):** Only blocks `POST /api/v1/webhooks/pix/mock` when `settings.app_env == "production"`, leaving the mock webhook route enabled in `staging` contrary to `Settings.validate_runtime_security()` (`backend/app/core/config.py:293-297`).
3. **Mercado Pago webhook missing top-level `id` burns event deduplication key on `PENDING` notification:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.parse_webhook_event:353-358`, `backend/app/services/payment_service.py:PaymentService.process_webhook:386-392,415-422,484-486`):**
     - When a signed Mercado Pago webhook arrives without a top-level JSON `"id"` (e.g. query-param notification or non-object body), `parse_webhook_event` synthesizes `provider_event_id = f"mp:{ext_id}:{action}"` (`mercadopago_pix.py:357`).
     - If the first `payment.updated` webhook arrives while the Pix payment is still `PENDING`, `process_webhook()` inserts and commits `WebhookEvent(provider_event_id="mp:{ext_id}:payment.updated")` (`lines 416-422, 486`).
     - When the subsequent `payment.updated` webhook arrives after the payment is `APPROVED`, `webhook_events.exists("mp:{ext_id}:payment.updated")` (`line 386`) returns `True` and **silently drops the approval webhook** as `duplicate_ignored` (deferring fulfillment until active polling or `ReconcileService` Step 1 runs).
4. **No gateway amount / reference cross-check on payment approval:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.get_payment_status:182-198`, `backend/app/services/payment_service.py:PaymentService._confirm_payment_and_dispatch:221-253`, `backend/app/services/credit_service.py:CreditService.sync_topup_internal:378-384`):** `get_payment_status()` discards `transaction_amount`, `currency_id`, and `external_reference` from Mercado Pago's response; neither `PaymentService` nor `CreditService` verifies that the settled amount matches `payment.amount_cents` / `topup.amount_centavos` before dispatching GPU renders or crediting wallet balance.
5. **Poisoned email from Flow 1 breaks Pix checkout:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/schemas/job.py:CreateJobRequest.validate_email_format:19-25` → `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.create_pix_charge:116,136-144`):** Because `CreateJobRequest` accepts whitespace/empty-local-part emails, passing `job.customer_email` to Mercado Pago `payer.email` fails with HTTP 400 (`DomainError`), permanently blocking Pix checkout on that job.

---

### Scenario 2.2 — Same User Triggering the Action Twice Within 100ms

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **Cross-method race: `POST /pay-with-credits` + Pix payment confirmation (or rotated Pix #1 + Pix #2) — Double-Charge Money Loss:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/credit_service.py:CreditService.hold_job_credits:480-513`, `backend/app/services/payment_service.py:PaymentService._confirm_payment_and_dispatch:221-286`, `backend/app/db/repositories.py:JobRepository.list_refundable_unfulfilled_jobs:168-190`):**
     - User has an active `PENDING` Pix charge at Mercado Pago and triggers `POST /api/v1/jobs/{id}/pay-with-credits` while paying that Pix QR (or pays an expired-and-rotated Pix #1 after paying Pix #2).
     - `hold_job_credits()` wins the atomic `UPDATE render_jobs ... WHERE status = 'AWAITING_PAYMENT'` (`credit_service.py:480-493`), sets `status = PAID`, `payment_method = 'credits'`, debits the user's wallet, and commits (`line 513`).
     - Within 100ms (or later), the Pix webhook or `/payments/sync` enters `_confirm_payment_and_dispatch()` (`payment_service.py:221-286`):
       - Mutates `payment.status = PaymentStatus.APPROVED.value` (`line 232`).
       - Atomic `UPDATE render_jobs ... WHERE status = 'AWAITING_PAYMENT'` (`lines 238-250`) returns `rowcount = 0` (`won_transition = False`).
       - **Commits `payment.status = APPROVED` at `line 253`.**
       - At `lines 262-265`, auto-refund ONLY executes if `job.status in {EXPIRED, FAILED} and not job.r2_output_key`. Because `job.status` is `PAID`/`QUEUED`/`RENDERING`/`PACKAGING`/`DONE`, execution takes `else:` (`lines 278-286`), logs `"skipping duplicate dispatch"`, and **keeps the money without refunding**.
       - `ReconcileService` Step 5 never catches it: `JobRepository.list_refundable_unfulfilled_jobs()` (`repositories.py:168-190`) requires `status IN (FAILED, EXPIRED)` AND `payment_method != 'credits'` AND `r2_output_key IS NULL`.
       - **Result:** Customer is permanently double-charged (both credits debited AND Pix captured, or two Pix payments captured) with zero refund and zero failure signal.
2. **`POST /api/v1/credits/topups/pix` (2× within 100ms):**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/credit_service.py:CreditService.create_pix_topup:245-284`):**
     - Both requests call unlocked `self.topups.list_pending_topups()` (`line 245`) and find no existing pending topup.
     - Each request generates its **own** `topup_id = uuid.uuid4()` and `idempotency_key = f"topup-pix-{topup_id}"` (`lines 258-259`).
     - Both call `gateway.create_pix_charge()` (`line 261`) with **different idempotency keys**, creating **two distinct live Pix charges at Mercado Pago** and committing two `PENDING` `CreditTopup` rows (`lines 283-284`). No DB constraint prevents duplicate active pending topups per user.
3. **`POST /api/v1/jobs/{job_id}/payments/pix` (2× within 100ms):**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/payment_service.py:PaymentService.create_pix_payment:130-182`, `backend/app/db/models.py:Payment:271`):**
     - Both requests read `get_latest_for_job(job.id)` (`line 130`) → `None` (no lock).
     - Both compute `attempt = 1` (`line 161`) and the same `idempotency_key = f"pix-{job.id}-{quoted_price_cents}-a1"` (`line 168`).
     - Under Mercado Pago, both receive the same `external_payment_id`; Request A commits (`line 182`) and Request B crashes on `uq_payments_external_payment_id` with an **uncaught `IntegrityError` → HTTP 500** (`line 181`).
     - Under `MockPixGateway` (`backend/app/providers/payment/mock_pix.py:MockPixGateway.create_pix_charge:106-107`), `idempotency_key` is ignored, creating two distinct `Payment` rows for the same job.
4. **`POST /api/v1/jobs/{job_id}/pay-with-credits` (2× within 100ms):**
   - `backend/app/services/credit_service.py:CreditService.hold_job_credits:470-523`: Locks `users` via `SELECT ... FOR UPDATE` (`line 470`), atomically claims `AWAITING_PAYMENT -> PAID` (`lines 480-493`), enforces `credit_balance_centavos + delta >= 0` (`line 185`), and enforces unique `idempotency_key` + partial unique index `uq_credit_ledger_job_hold` (`models.py:360-366`). Loser rolls back and returns HTTP 409. **Sub-step fails cleanly.**
5. **Duplicate webhook / webhook vs `/payments/sync` / topup webhook vs `/topups/{id}/sync` (2× within 100ms):**
   - Duplicate webhook: `uq_webhook_events_provider_event_id` caught at `payment_service.py:423-433` → rolls back, returns `duplicate_ignored`.
   - Webhook vs job `/payments/sync`: atomic `UPDATE render_jobs ... WHERE status = 'AWAITING_PAYMENT'` (`payment_service.py:238-250`) guarantees single full-render dispatch.
   - Topup webhook vs `/topups/{id}/sync`: atomic `UPDATE credit_topups ... WHERE status != 'PAID'` (`credit_service.py:310-320`) + `users FOR UPDATE` + unique `topup-credit:{id}` guarantees single balance credit. **Sub-steps fail cleanly.**
6. **Concurrent `ReconcileService.reconcile()` (2× within 100ms):**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/reconcile_service.py:ReconcileService.reconcile:125-230`):** No advisory/row lock serializes reconciliation runs. Two concurrent runs both call non-atomic `transition_job(job, FAILED)` in Steps 2/3/4 (can overwrite a concurrent worker `DONE` transition with `FAILED`) and both invoke `payment_service.refund_payment_record()` (`line 211`), sending duplicate refund emails (`line 221`) even when Mercado Pago deduplicates via `X-Idempotency-Key`.

---

### Scenario 2.3 — Database, Filesystem, or External API Failing Halfway Through

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **Render provider outage during `dispatch_full_render()` after payment confirmed — Infinite Retry Loop Blocking Refunds:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/job_service.py:JobService.dispatch_full_render:512-541`, `backend/app/services/reconcile_service.py:ReconcileService.reconcile:125-146`, `backend/app/core/config.py:Settings.stuck_paid_seconds:101`):**
     - Payment commits `AWAITING_PAYMENT -> PAID` (`payment_service.py:253` or `credit_service.py:513`).
     - `dispatch_full_render()` claims `PAID -> QUEUED` (`job_service.py:491-508`), fails on `_build_full_render_payload()` (R2 error) or `render_provider.submit_render()` (Modal/HTTP outage), reverts `QUEUED -> PAID`, and **resets `updated_at = datetime.now(UTC)`** (`job_service.py:532`).
     - `ReconcileService.reconcile()` Step 2 computes `age = current - _as_utc(job.updated_at)` (`reconcile_service.py:128`) and retries `dispatch_full_render(job)` (`line 130`), which fails and resets `updated_at = now` again.
     - Whenever reconciliation runs more often than `stuck_paid_seconds` (120s), `age < 120s` forever: the job never transitions to `FAILED`, and **customers never receive automatic Pix or credit refunds**.
2. **DB commit failure AFTER `render_provider.submit_render()` succeeds in `dispatch_full_render()`:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/job_service.py:JobService.dispatch_full_render:519,543-545`, `backend/app/services/payment_service.py:PaymentService._confirm_payment_and_dispatch:293-305`, `backend/app/services/credit_service.py:CreditService.hold_job_credits:530-540`):**
     - `line 508` already committed `status = QUEUED` (`provider_job_id = None`).
     - `line 519` spawns the remote GPU render (now actively running and billing).
     - `lines 543-545` (`job.provider_job_id = provider_job_id; await self.session.commit()`) are **outside** `try/except`.
     - If that commit fails, the DB error propagates to `payment_service.py:296` / `credit_service.py:533`, which catches `Exception` **without calling `await self.session.rollback()`**, and immediately invokes `await self.notifications.notify_job_paid(job)` on the poisoned session (which crashes on `PendingRollbackError`, rolls back at `email_notification_service.py:202`, and silently skips the confirmation email). Meanwhile, `job` stays in `QUEUED` with `provider_job_id = None`, so `ReconcileService` Step 3 (`reconcile_service.py:163`) cannot cancel the running GPU job if it stalls.
3. **R2/storage failure during `PAUSED_BUDGET_CAP` partial-ZIP upload:**
   - **Defect `[P0][CONFIRMED]` (`backend/worker/render_worker.py:execute_worker_payload:1158-1202,1230-1268,1300-1343`, `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:840-885`, `backend/app/services/credit_service.py:CreditService.refund_job_credits:580-603`, `backend/app/db/repositories.py:JobRepository.list_refundable_unfulfilled_jobs:168-190`):**
     - If `_package_and_upload_zip()` fails (R2 upload error or >4.8 GB ZIP limit), `render_worker.py` catches and swallows the exception, leaves `partial_zip_key = None`, and reports `outcome="PAUSED_BUDGET_CAP", output_zip_key=None` with copy asserting frames were preserved.
     - **Credit-paid jobs:** `CreditService.refund_job_credits()` (`credit_service.py:580-591`) computes a proportional refund solely from `FrameStatus.RENDERED` count **without verifying `job.r2_output_key is not None`**. The user is permanently charged for rendered frames they cannot download.
     - **Direct-Pix jobs:** Neither `handle_worker_complete_callback()` (`job_service.py:868-885`) nor `list_refundable_unfulfilled_jobs()` (`repositories.py:174-176`, which only selects `FAILED`/`EXPIRED`) refunds `PAUSED_BUDGET_CAP` with `r2_output_key IS NULL` (whether from partial-ZIP failure or 0 frames rendered before cap). The user receives no ZIP and no refund until at least 24 hours later after `CleanupService` transitions `PAUSED_BUDGET_CAP -> EXPIRED` (and never if cleanup does not run).
4. **DB or provider failure halfway through `ReconcileService.reconcile()`:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/reconcile_service.py:ReconcileService.reconcile:116-268`):**
     - None of the five `except Exception:` blocks (`lines 121, 133, 225, 250, 266`) call `await self.session.rollback()`. Any SQLAlchemy failure on one job leaves the shared `AsyncSession` in `PendingRollbackError`, cascading failures across all remaining jobs, Pix refunds (Step 5), credit refunds (Step 5b), and topup syncs (Step 6).
     - Steps 3 and 4 (`lines 149-203`) have **no `try/except`** around `render_provider.get_status()`/`cancel()` or `session.commit()`; a single error aborts `reconcile()` before Steps 5/5b/6 execute.
     - Step 3 (`lines 171-179`) uses non-atomic `transition_job(job, FAILED)` + `commit()`, overwriting a concurrent worker `DONE` completion.
     - `ModalRenderProvider.get_status()` (`backend/app/providers/render/modal_provider.py:173-190`) maps any non-Timeout/non-Cancel SDK/network exception to `state="FAILED"`, causing Step 3 (`reconcile_service.py:165-169`) to skip `render_provider.cancel()` and leave runaway GPUs billing.
5. **R2/DB failure halfway through `CleanupService.cleanup_expired_jobs()`:**
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/cleanup_service.py:CleanupService.cleanup_expired_jobs:50-96`, `backend/app/providers/storage/r2.py:R2StorageProvider.delete_objects:158-173`):**
     - Deletes R2 objects/prefixes (`lines 68, 71`) **before** updating DB status via non-atomic `transition_job()` (`lines 74-82`), and commits all jobs in one batch at `line 91`.
     - If job *N* raises a storage or DB error, DB transitions for jobs `1..N-1` roll back while their R2 files are already permanently deleted.
     - If a concurrent payment transitions `AWAITING_PAYMENT -> PAID` while cleanup is deleting objects, cleanup deletes `input.blend` and overwrites `PAID` with `EXPIRED` on commit.
     - `R2StorageProvider.delete_objects()` (`r2.py:171-172`) silently ignores `response.get("Errors", [])`, marking jobs `EXPIRED` while leaving orphaned objects in R2.
6. **DB failure after Mercado Pago `refund_payment()` succeeds:**
   - **Finding `[P1][SUSPECTED — live Mercado Pago replay semantics]` (`backend/app/services/payment_service.py:PaymentService.refund_payment_record:205-211`, `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.refund_payment:230-239`):**
     - If `gateway.refund_payment()` succeeds at Mercado Pago and `session.commit()` (`line 211`) fails, local `Payment.status` remains `APPROVED` while customer money is already refunded.
     - On retry, `refund_payment_record()` re-sends the same `idempotency_key=f"refund-{payment.id}"`. **CANNOT DETERMINE** whether Mercado Pago returns 2xx (idempotent replay, self-healing) or 400 (after idempotency TTL expiry) without testing against Mercado Pago's live/sandbox API. **CONFIRMED** in code: `mercadopago_pix.py:230-239` treats any `>= 400` response as `DomainError` without querying `get_payment_status()` to detect an already-refunded payment, which would leave local DB permanently `APPROVED` and overstate `admin_overview` revenue (`backend/app/api/routes/admin.py:139-150`).
7. **Mercado Pago 5xx during webhook status verification returns HTTP 400 instead of 503:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.get_payment_status:173-180`, `backend/app/services/payment_service.py:PaymentService.process_webhook:436`, `backend/app/main.py:handle_domain_error:111-113`):** `get_payment_status()` converts Mercado Pago 5xx/429 responses into `DomainError`, which FastAPI returns as **HTTP 400** (client error, signaling non-retryable failure to webhook senders) instead of HTTP 503. (`WebhookEvent` is only flushed at `line 416`, so rollback keeps the event unburned if retried.)
8. **DB error inside `get_job()` or `get_credit_topup()` auto-poll poisons the request session:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/api/routes/jobs.py:get_job:305-321`, `backend/app/api/routes/credits.py:get_credit_topup:157-164`):** Both wrap auto-poll sync in `except Exception:` without calling `await session.rollback()`, then execute follow-up queries on the same `AsyncSession`, turning recoverable sync errors into HTTP 500 `PendingRollbackError`.
9. **DB failure after `gateway.create_pix_charge()` succeeds:**
   - `payment_service.py:163-182`: If DB commit fails, the live Pix charge at MP has no local `Payment` row (client gets 500 and never sees the QR; retry reuses `idempotency_key=f"pix-{job.id}-{amount}-a1"`, self-healing).
   - `credit_service.py:261-284`: Retry generates a new `uuid4()` `idempotency_key`, stranding the first unpaid MP charge (not paid since QR was never returned to user).

---

## Flow 3: Passwordless OTP Auth, Single-Use Recovery Links, and Admin Controls

### Scenario 3.1 — Malformed Input (Missing Fields, Wrong Types, Boundary Values, Tampered IDs)

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **OTP auth & CSRF inputs:**
   - `backend/app/schemas/auth.py:_normalize_and_validate_email:7-18`, `RequestOtpPayload:21-31`, `VerifyOtpPayload:43-59`: rejects missing fields, invalid emails (whitespace, missing local/domain part, missing `.`), non-6-digit codes, invalid `claim_jobs` UUIDs, or `> 20` claims with HTTP 422.
   - `backend/app/services/auth_service.py:AuthService.verify_otp:213-234`: tampered `claim_jobs` (nonexistent IDs, other users' jobs, wrong `access_token`) are strictly rejected and counted in `rejected_claim_count` (anti-IDOR).
   - `backend/app/api/deps.py:get_optional_current_user:133-147` → `backend/app/services/auth_service.py:AuthService.get_user_from_session_token:244-254`: tampered/expired/revoked `rf_session` returns `None` → HTTP 401 (`CurrentUserDep`) or HTTP 404 (`CurrentAdminDep`).
   - `backend/app/core/csrf.py:enforce_csrf_for_cookie_auth:38-59`: mutating requests carrying `rf_session` without a matching `Origin`/`Referer` in `CORS_ORIGINS ∪ {FRONTEND_BASE_URL}` (or with `Origin: null`) fail with HTTP 403.
2. **Recovery link inputs & scope-widening defect:**
   - `backend/app/schemas/recovery.py:RecoveryRequestEmailPayload:7-27`, `RecoveryExchangePayload:34-35`: invalid email or code `<16`/`>256` chars fails with HTTP 422. Invalid/expired/used code fails at `backend/app/services/recovery_service.py:RecoveryService.exchange_recovery_code:179-187` with HTTP 400.
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/recovery_service.py:RecoveryService.exchange_recovery_code:189-215`):**
     - `EmailNotificationService._create_job_recovery_link()` (`backend/app/services/email_notification_service.py:114-127`) issues a **job-scoped** `RecoveryToken` (`job_id=job.id`).
     - In `exchange_recovery_code()`, if `consumed.job_id` refers to a job that is now expired (`not _is_job_active(job, now)`, `line 192`), `target_jobs` stays empty — causing `lines 195-200` (`if not target_jobs:`) to **silently widen scope** to up to 10 unrelated active jobs for `consumed.email` and **overwrite `job.access_token_hash`** (`line 205`) on every one of them, invalidating active guest access tokens in other open tabs/devices.
3. **Admin RBAC & credit adjustment boundary inputs:**
   - `backend/app/api/deps.py:get_current_admin:162-169`: unauthenticated → HTTP 404; non-admin authenticated → HTTP 403.
   - `backend/app/api/routes/admin.py:admin_jobs:187-192`: invalid `status` → HTTP 422.
   - **Defect `[P0][CONFIRMED]` (`backend/app/services/credit_service.py:CreditService.adjust_credits_admin:643,664-670` vs `credit_service.py:_apply_ledger_entry_in_tx:176-178`, `credit_topup_confirm:306`, `hold_job_credits:508`, `refund_job_credits:612`):**
     - `AdminCreditAdjustmentRequest.idempotency_key` (`backend/app/schemas/admin.py:44`) accepts arbitrary strings (`min_length=8, max_length=255`) and stores them **unprefixed** in `credit_ledger_entries.idempotency_key`, sharing the exact unique keyspace with system-generated keys (`topup-credit:{topup_id}`, `job-hold:{job_id}`, `job-refund:{job_id}`).
     - If an admin submits an adjustment with `idempotency_key = "job-refund:<job_id>"` (or `"topup-credit:<topup_id>"`) before that system event fires, `_apply_ledger_entry_in_tx()` (`line 176`) later finds that existing key, returns `(existing, False)` without updating the user's balance, and **silently suppresses the customer's automated refund or paid topup credit**.
   - **Defect `[P1][CONFIRMED]` (`backend/app/schemas/admin.py:AdminCreditAdjustmentRequest:42-45`, `backend/app/services/credit_service.py:CreditService._apply_ledger_entry_in_tx:198-207`):**
     - `amount_centavos: int` has **no min/max bounds** (`0` is caught as HTTP 400 at `credit_service.py:645`, and excessive debits fail with HTTP 409 at `line 194`).
     - A positive value exceeding signed 64-bit `BIGINT` (`> 9_223_372_036_854_775_807`, or overflowing `credit_balance_centavos + delta`) passes validation and crashes PostgreSQL with an unhandled `DBAPIError` → HTTP 500; any in-range typo (e.g. `100_000_000_000` centavos) is committed with zero safety cap.

---

### Scenario 3.2 — Same User Triggering the Action Twice Within 100ms

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **`POST /api/v1/auth/request-otp` (2× within 100ms):**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/auth_service.py:AuthService.request_otp:78-102`, `backend/app/db/repositories.py:AuthOtpRepository.invalidate_active_for_email:502-511`, `get_latest_active_for_email:518-535`):**
     - `RecoveryRateLimiter.check_and_record()` (`backend/app/services/recovery_service.py:58-70`) serializes in-memory via `threading.Lock`, burning 2 of the user's 3 allowed requests in 15 minutes (and is per-process in-memory, not shared across replicas/restarts).
     - Both requests execute `invalidate_active_for_email()` (`auth_service.py:91`) and `otps.create(otp_row)` (`line 100`) **without any row/advisory lock**.
     - Under concurrent transactions before commit, both `invalidate_active_for_email()` updates see 0 uncommitted rows from the other transaction, and both commit (`line 101`), leaving **two simultaneously active unconsumed `AuthOtpCode` rows** (`used_at IS NULL`) and sending two different 6-digit emails.
     - `verify_otp()` (`auth_service.py:156`) only loads `get_latest_active_for_email()` (`ORDER BY created_at DESC LIMIT 1`), so the code from the first email fails verification and burns attempt counters on the second OTP.
2. **`POST /api/v1/auth/verify-otp` (2× within 100ms):**
   - `backend/app/services/auth_service.py:AuthService.verify_otp:176-179` → `backend/app/db/repositories.py:AuthOtpRepository.consume_atomic:560-572`: Atomic `UPDATE auth_otp_codes SET used_at = :now WHERE id = :id AND used_at IS NULL AND expires_at > :now AND attempts < max_attempts`. PostgreSQL row lock ensures strictly one winner (`rowcount == 1`); loser rolls back and receives HTTP 400.
   - Wrong-code race at `attempts == 4`: `AuthOtpRepository.record_failed_attempt()` (`repositories.py:537-558`) atomically increments and burns `used_at` in SQL.
   - Concurrent first-time user creation across two different valid OTPs: `UserRepository.get_or_create_by_email()` (`repositories.py:470-495`) handles `IntegrityError` via `begin_nested()` savepoint. **Sub-step fails cleanly.**
3. **`POST /api/v1/recovery/exchange` (2× within 100ms):**
   - `backend/app/services/recovery_service.py:RecoveryService.exchange_recovery_code:179-187` → `backend/app/db/repositories.py:RecoveryTokenRepository.consume_atomic:417-441`: Atomic `UPDATE recovery_tokens SET used_at = :now WHERE token_hash = :h AND used_at IS NULL AND expires_at > :now`. Winner rotates tokens and commits (200); loser fails with HTTP 400. **Sub-step fails cleanly.**
4. **`POST /api/v1/admin/users/{user_id}/adjust-credits` (2× within 100ms):**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/credit_service.py:CreditService.adjust_credits_admin:652-672`, `_apply_ledger_entry_in_tx:172-223`):**
     - The idempotency conflict check (`lines 652-662`) runs **before** acquiring `users.get_for_update(user_id)` (`line 172`).
     - **Same `user_id`, same `idempotency_key`, different `amount_centavos` within 100ms:** Both pass `line 652` (`existing is None`), Request A locks `users`, inserts ledger entry, and commits; Request B then enters `_apply_ledger_entry_in_tx()`, sees `existing` at `line 176`, and returns `(existing, False)` with **HTTP 200 instead of HTTP 409 `AdminAdjustmentConflictError`**, silently masking a conflicting adjustment.
     - **Different `user_id`s, same `idempotency_key` within 100ms:** Both lock distinct `users` rows, both pass `line 176`, and the loser hits `uq_credit_ledger_entries_idempotency_key` at `line 222`, raising an **uncaught `IntegrityError` → HTTP 500** instead of HTTP 409 (DB rolls back cleanly).
5. **`POST /api/v1/admin/maintenance/reconcile` or `/cleanup` (2× within 100ms):**
   - Invokes `ReconcileService.reconcile()` / `CleanupService.cleanup_expired_jobs()` directly (`backend/app/api/routes/admin.py:248-306`), triggering the same non-atomic transition, duplicate refund email, and storage race defects traced in Flow 2 Scenario 2.2/2.3.

---

### Scenario 3.3 — Database, Filesystem, or External API Failing Halfway Through

**Verdict: `SILENTLY CORRUPTS STATE`**

#### Line-by-Line Trace
1. **Email provider (Resend / SMTP) outage in `AuthService.request_otp()`:**
   - **Defect `[P1][CONFIRMED]` (`backend/app/services/auth_service.py:AuthService.request_otp:78-140`, `backend/app/providers/email/resend_email.py:70-73`, `backend/app/providers/email/smtp_email.py:55-63`):**
     - `line 85` records the attempt against the 3-per-15-min rate limit.
     - `lines 91-101` invalidate the user's prior valid OTP, insert the new `AuthOtpCode`, and **commit**.
     - `lines 130-138` call `self.email_provider.send_email(...)` inside `except Exception: logger.exception(...)`, **swallowing the transport failure** and returning HTTP 200 `"Enviamos um código de 6 dígitos para o seu e-mail."` (`line 140`).
     - User's previous OTP is destroyed, rate-limit quota is consumed, an undelivered OTP is committed, and the client is told delivery succeeded.
2. **Email provider outage in `RecoveryService.request_recovery_email()`:**
   - `backend/app/services/recovery_service.py:RecoveryService.request_recovery_email:129-170`: Commits `RecoveryToken` (`line 130`), catches `send_email()` failure (`line 168`), and returns generic HTTP 200 (intentional anti-enumeration response, though `recovery_tokens` rows are never pruned by `CleanupService`).
3. **Cloudflare Turnstile API failure during OTP / recovery requests:**
   - `backend/app/services/rate_limit_service.py:verify_turnstile_token:36-47`: Timeout/network/JSON errors raise `DomainError` → HTTP 400 before rate-limit recording or DB mutations. **Sub-step fails cleanly (fail-closed).**
4. **DB failure halfway through `AuthService.verify_otp()` or `RecoveryService.exchange_recovery_code()` or `CreditService.adjust_credits_admin()`:**
   - `auth_service.py:176-236`: Single transaction with one `commit()` at `line 236`. Mid-transaction DB failure rolls back OTP consumption, old-session revocation, user creation, new session, and job claims atomically; no `Set-Cookie` header is sent. **Sub-step fails cleanly.**
   - `recovery_service.py:179-217`: Single transaction with one `commit()` at `line 217`. Mid-transaction DB failure rolls back token consumption and access-token rotations atomically. **Sub-step fails cleanly.** *(Note: if the client network drops **after** `line 217` commits, the single-use code is spent and all active job `access_token_hash` values were already rotated to tokens the client never received, requiring a new recovery email.)*
   - `credit_service.py:664-671`: Single transaction with one `commit()` at `line 671`. Mid-transaction DB failure rolls back user balance and ledger append atomically. **Sub-step fails cleanly.**
5. **DB / R2 / render provider failure halfway through Admin maintenance endpoints:**
   - `POST /api/v1/admin/jobs/{job_id}/reconcile` & `POST /api/v1/admin/maintenance/reconcile` (`backend/app/api/routes/admin.py:248-294`) → triggers `ReconcileService` P0-4 missing-rollback session poisoning and Steps 3/4 aborting refunds (`backend/app/services/reconcile_service.py:116-268`).
   - `POST /api/v1/admin/maintenance/cleanup` (`backend/app/api/routes/admin.py:296-306`) → triggers `CleanupService` P0-3 pre-commit R2 deletion rollback mismatch and silent R2 partial deletion errors (`backend/app/services/cleanup_service.py:50-96`, `backend/app/providers/storage/r2.py:171-172`).

---

## Summary of New / Trace-Confirmed Findings Beyond `02-structural-findings.md`

### P0
1. **`[P0][CONFIRMED]` `inspect_job()` can permanently wedge jobs in `INSPECTING` and leak up to 1 GB/job in R2 forever** — `backend/app/services/job_service.py:JobService.inspect_job:317,328,334,338,358`, `backend/app/db/repositories.py:31-40` (`ACTIVE_PROTECTED_JOB_STATUSES`), `backend/app/services/reconcile_service.py:ReconcileService.reconcile:104-203`, `backend/app/api/routes/admin.py:54-60`.
2. **`[P0][CONFIRMED]` `handle_worker_complete_callback()` accepts `outcome="COMPLETED"` with `output_zip_key=None`, marking paid jobs `DONE` with no deliverable and blocking refunds** — `backend/app/schemas/worker.py:WorkerCompleteCallbackRequest:28`, `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:832-839`.
3. **`[P0][CONFIRMED]` Direct-Pix jobs hitting `PAUSED_BUDGET_CAP` with `r2_output_key=None` (0 frames or failed partial ZIP) receive no immediate or reconciler refund** — `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:840-885`, `backend/app/db/repositories.py:JobRepository.list_refundable_unfulfilled_jobs:168-190`.
4. **`[P0][CONFIRMED]` Concurrent `create_pix_topup()` within 100ms creates multiple live Pix charges at Mercado Pago with distinct `uuid4()` idempotency keys** — `backend/app/services/credit_service.py:CreditService.create_pix_topup:245-284`.
5. **`[P0][CONFIRMED]` DB commit failure after `render_provider.submit_render()` in `dispatch_full_render()` leaks an uncancellable GPU job (`provider_job_id=None`) and poisons the caller's DB session** — `backend/app/services/job_service.py:JobService.dispatch_full_render:508,519,543-545`, `backend/app/services/payment_service.py:PaymentService._confirm_payment_and_dispatch:293-305`, `backend/app/services/credit_service.py:CreditService.hold_job_credits:530-540`.
6. **`[P0][CONFIRMED]` Unprefixed `ADMIN_ADJUSTMENT` `idempotency_key` shares keyspace with `job-refund:`/`topup-credit:`/`job-hold:`, allowing silent suppression of future customer refunds or paid topups** — `backend/app/schemas/admin.py:AdminCreditAdjustmentRequest:44`, `backend/app/services/credit_service.py:CreditService.adjust_credits_admin:643,668`, `_apply_ledger_entry_in_tx:176-178`.

*(Previously confirmed P0s re-verified in traces: P0-1 infinite `PAID` retry loop `job_service.py:532` / `reconcile_service.py:128-146`; P0-2 double-charge Pix + credits `payment_service.py:253-286`; P0-3 non-atomic cleanup `cleanup_service.py:50-96` / `r2.py:171-172`; P0-4 missing reconciler rollbacks & non-atomic transitions `reconcile_service.py:116-267`.)*

### P1
1. **`[P1][CONFIRMED]` `pure_render_sec_list=[0.0]` triggers unhandled `ValueError` (HTTP 500) in `handle_worker_complete_callback()`, stranding job in `PREVIEWING`** — `backend/app/schemas/worker.py:BoundedDurationSec:5`, `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:776-799`, `backend/app/services/pricing_service.py:calculate_price_quote:59-65`.
2. **`[P1][CONFIRMED]` `handle_worker_frame_callback()` never checks `job.status` and `FrameRepository.upsert_frame()` allows non-monotonic status overwrites / concurrent insert `IntegrityError`** — `backend/app/services/job_service.py:JobService.handle_worker_frame_callback:709-739`, `backend/app/db/repositories.py:FrameRepository.upsert_frame:322-358`.
3. **`[P1][CONFIRMED]` `handle_worker_complete_callback()` uses non-atomic `transition_job()`, permitting status overwrites and duplicate post-commit emails under 100ms races** — `backend/app/services/job_service.py:JobService.handle_worker_complete_callback:760-922`.
4. **`[P1][CONFIRMED]` `start_preview()` calls `_build_preview_payload()` and commits `provider_job_id` outside `try/except`, stranding `PREVIEWING` jobs on R2 error and leaking uncancellable preview GPUs on DB error** — `backend/app/services/job_service.py:JobService.start_preview:446-469`.
5. **`[P1][CONFIRMED]` `create_job()` commits the DB row before presigning the upload URL, stranding inaccessible `CREATED` jobs that burn IP quota on R2 error** — `backend/app/services/job_service.py:JobService.create_job:186-195`.
6. **`[P1][CONFIRMED]` Rate-limit TOCTOU on `check_create_job_allowed()` and `check_allowed()` allows concurrent 100ms requests to exceed per-user and global daily preview spend caps** — `backend/app/services/rate_limit_service.py:PreviewRateLimitService:60-123`.
7. **`[P1][CONFIRMED]` Local storage `upload_local_object()` uses a fixed `.uploading` temp path, corrupting concurrent PUTs to the same key** — `backend/app/api/routes/local_storage.py:upload_local_object:65-92`.
8. **`[P1][CONFIRMED]` Mercado Pago webhooks without top-level `id` synthesize `mp:{ext_id}:{action}`, causing an early `PENDING` webhook to drop the subsequent `APPROVED` webhook as `duplicate_ignored`** — `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.parse_webhook_event:353-358`, `backend/app/services/payment_service.py:PaymentService.process_webhook:386-392,416-422`.
9. **`[P1][CONFIRMED]` Mercado Pago `get_payment_status()` discards `transaction_amount`/`currency_id`/`external_reference`, and maps MP 5xx/429 errors to `DomainError` (HTTP 400) during webhook handling** — `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.get_payment_status:173-198`, `backend/app/main.py:handle_domain_error:111-113`.
10. **`[P1][CONFIRMED]` Concurrent `create_pix_payment()` within 100ms crashes Request B with uncaught `IntegrityError` (HTTP 500) on `uq_payments_external_payment_id`** — `backend/app/services/payment_service.py:PaymentService.create_pix_payment:130-182`.
11. **`[P1][SUSPECTED]` `refund_payment_record()` DB commit failure after Mercado Pago refund may loop permanently on HTTP 400 if MP rejects post-TTL replay — needs live Mercado Pago sandbox verification** — `backend/app/services/payment_service.py:PaymentService.refund_payment_record:205-211`, `backend/app/providers/payment/mercadopago_pix.py:MercadoPagoPixGateway.refund_payment:230-239`.
12. **`[P1][CONFIRMED]` Expired job-scoped recovery link silently widens scope and rotates `access_token_hash` across up to 10 unrelated active jobs** — `backend/app/services/recovery_service.py:RecoveryService.exchange_recovery_code:189-215`.
13. **`[P1][CONFIRMED]` Concurrent `request_otp()` within 100ms commits two active OTPs simultaneously, breaking the first emailed code while burning 2/3 of rate-limit quota** — `backend/app/services/auth_service.py:AuthService.request_otp:78-102`, `backend/app/db/repositories.py:AuthOtpRepository:502-535`.
14. **`[P1][CONFIRMED]` `adjust_credits_admin()` has unbounded `amount_centavos` (BIGINT overflow → HTTP 500; no sanity cap) and performs idempotency conflict check outside the row lock (returns 200 on conflicting same-user race; uncaught 500 `IntegrityError` on cross-user race)** — `backend/app/schemas/admin.py:AdminCreditAdjustmentRequest:42-45`, `backend/app/services/credit_service.py:CreditService.adjust_credits_admin:652-672`.

### P2
1. **`[P2][CONFIRMED]` `recovery_tokens` rows are never purged by `CleanupService`** — `backend/app/services/cleanup_service.py:CleanupService.cleanup_expired_jobs:50-96` (only queries `render_jobs`; orphaned expired/used `recovery_tokens` accumulate indefinitely).

---

## Not Inspected

Files not opened during this trace pass (behavior not inferred from filenames):
- **Partially inspected in this pass:** `backend/worker/render_worker.py` (only lines 1050–1519 opened; lines 1–1049 not opened).
- **Root & Docs:** `.clineignore`, `.env`, `.env.example`, `.gitignore`, `.telegram_handoff.md`, `DESIGN-FIX.md`, `DESIGN-V3.md`, `DESIGN.md`, `PROJECT_SPEC.md`, `README.md`, `Revisão técnica — render-farm-v1.md`, `docker-compose.yml`, `iniciar_local.bat`, `scripts/dev_up.ps1`, `.github/workflows/ci.yml`, `docs/*`.
- **Backend:** `backend/.dockerignore`, `backend/Dockerfile`, `backend/pyproject.toml`, `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/script.py.mako`, `backend/app/api/routes/account.py`, `backend/app/api/routes/dev.py`, `backend/app/api/routes/health.py`, `backend/app/core/logging.py`, `backend/app/core/security_headers.py`, `backend/app/db/base.py`, `backend/app/providers/email/base.py`, `backend/app/providers/email/dev_email.py`, `backend/app/providers/inspect/base.py`, `backend/app/providers/payment/base.py`, `backend/app/providers/render/base.py`, `backend/app/providers/render/registry.py`, `backend/app/providers/storage/base.py`, `backend/scripts/*`, `backend/tests/*`, `backend/worker/Dockerfile`, `backend/worker/cycles_parser.py`, `backend/worker/modal_app.py`, `backend/worker/watermark.py`, all `__init__.py` files.
- **Blender Add-on:** All files under `blender-addon/`.
- **Frontend:** All files under `frontend/`.
