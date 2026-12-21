# RenderFarm Submit for Blender

A standalone Blender Extension for Blender 4.2+ and 5.x. It checks the active scene, saves a temporary compressed copy of the current in-memory `.blend`, uploads it to render-farm-v1, confirms the upload, requests server-side inspection, and opens the job page.

The extension does not start a preview or a paid render. You review the inspection report and continue from the website.

## Requirements

- Blender 4.2 or newer
- A render-farm-v1 backend and frontend
- An artist e-mail address
- An add-on API key when Cloudflare Turnstile is enabled on the backend

## Build

From the repository root:

```powershell
python blender-addon/build_zip.py
```

For validation through Blender's official Extension builder:

```powershell
python blender-addon/build_zip.py --blender "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
```

The installable file is written to:

```text
blender-addon/dist/render_farm_addon-1.0.0.zip
```

## Install

1. Open Blender.
2. Select **Edit > Preferences > Get Extensions**.
3. Open the menu in the upper-right corner and select **Install from Disk...**.
4. Select `render_farm_addon-1.0.0.zip`.
5. Enable **RenderFarm Submit** if Blender did not enable it automatically.
6. Grant the requested **Network** and **Files** permissions.

This is a manifest-based Blender Extension. Do not use the legacy **Install Add-on** workflow.

## Configure

Open **Edit > Preferences > Add-ons > RenderFarm Submit** and set:

| Setting | Development default | Purpose |
|---|---:|---|
| API URL | `http://localhost:8000` | render-farm-v1 backend base URL |
| Site URL | `http://localhost:5173` | Website used for the job report link |
| E-mail | Empty | Customer e-mail attached to the job |
| API Key | Empty | Optional `X-RenderFarm-Addon-Key` value |
| Verify HTTPS certificates | Enabled | Keep enabled outside local self-signed testing |

The API key is stored in Blender preferences (`userpref.blend`). It is never embedded in the Extension ZIP.

### Backend API key

Generate a key:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Add it to the backend environment. Several keys may be separated by commas:

```dotenv
ADDON_API_KEYS=first-long-key,second-long-key
```

Restart the backend, then paste one key into the Blender Extension preferences. A valid key skips Turnstile only for `POST /api/v1/jobs`; normal per-IP job creation limits remain active.

## Use

1. Open the **3D Viewport**.
2. Press **N** to show the sidebar.
3. Select the **RenderFarm** tab.
4. Click **Run Pre-flight Check**.
5. If external assets are reported, click **Pack Resources**, save your project, and run the check again.
6. Click **Submit to RenderFarm**.
7. Press **Esc** while submitting to request cancellation.
8. After inspection, use **Open Job Page** to review the report and continue.

Accepted inspections open the job page automatically. Rejected inspections remain available through **Open Job Page** so the full server report can be reviewed.

## Local pre-flight checks

The Extension mirrors the backend defaults and rejects locally when:

- The render engine is not Cycles.
- The scene has no active camera.
- The frame range is invalid or exceeds 1,000 frames.
- Effective output resolution exceeds 8,192 × 8,192.
- Cycles samples exceed 4,096.
- Images, libraries, fonts, sounds, volumes, or movie clips are not packed.
- The saved temporary `.blend` is empty or larger than 1 GB.

Video output formats produce a warning because the backend converts them to a PNG image sequence. The backend always repeats all validation after upload and remains authoritative.

## Submission contract

The Extension performs exactly these operations:

1. `POST /api/v1/jobs`, optionally with `X-RenderFarm-Addon-Key`.
2. Presigned `PUT` with the exact saved bytes and explicit `Content-Length`.
3. `POST /api/v1/jobs/{job_id}/confirm-upload` with `X-Job-Token`.
4. `POST /api/v1/jobs/{job_id}/inspect` with `X-Job-Token`.
5. Open `/jobs/{job_id}#token=...` in the browser.

The temporary `.blend` is saved once, measured once, and never changed before upload because the presigned request is bound to its exact byte count. Temporary files are removed after success, failure, or cancellation.

## Development checks

Run the plain-Python tests and lint checks:

```powershell
cd blender-addon
..\backend\.venv\Scripts\python.exe -m ruff check .
..\backend\.venv\Scripts\python.exe -m pytest tests -v
```

Run the real Blender installation smoke test after building:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" `
  --background --factory-startup `
  --python blender-addon\smoke_test_blender.py -- `
  blender-addon\dist\render_farm_addon-1.0.0.zip
```

`client.py` and `preflight.py` intentionally never import `bpy`, so their tests run under ordinary CPython. All Blender data access stays in `bpy_adapter.py`, and network work stays on a worker thread while the modal operator updates Blender UI state on the main thread.
