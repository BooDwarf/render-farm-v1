"""Operators: pack resources, local pre-flight, threaded submit, open job page.

bpy is not thread-safe, so the submit operator is modal: a worker thread runs
RenderFarmClient.submit and pushes (phase, percent, message) tuples onto a
Queue; a 0.2s timer on the main thread drains the queue, writes scene state and
redraws. ESC sets a threading.Event that aborts the upload between chunks.
"""

from __future__ import annotations

import os
import queue
import shutil
import threading
import webbrowser

import bpy  # type: ignore[import-not-found]
from bpy.types import Operator  # type: ignore[import-not-found]

from . import bpy_adapter
from .client import ApiError, ClientConfig, RenderFarmClient, SubmitCancelled, SubmitResult
from .preferences import get_preferences
from .preflight import check_scene, check_upload_size, sanitize_blend_filename, validate_email

_TIMER_STEP = 0.2


class RENDERFARM_OT_pack_resources(Operator):
    bl_idname = "renderfarm.pack_resources"
    bl_label = "Pack Resources"
    bl_description = (
        "Pack all external files into the .blend "
        "(File > External Data > Pack Resources)"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        del context
        try:
            bpy.ops.file.pack_all()
        except RuntimeError as exc:
            self.report({"ERROR"}, f"Could not pack resources: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "External resources packed.")
        return {"FINISHED"}


class RENDERFARM_OT_preflight(Operator):
    bl_idname = "renderfarm.preflight"
    bl_label = "Run Pre-flight Check"
    bl_description = "Check the scene locally against the render service's rules"
    bl_options = {"REGISTER"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        snapshot = bpy_adapter.build_snapshot(context.scene)
        result = check_scene(snapshot)
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        if not result.ok:
            for error in result.errors:
                self.report({"ERROR"}, error)
            self.report({"ERROR"}, f"Pre-flight found {len(result.errors)} issue(s).")
            return {"CANCELLED"}
        self.report({"INFO"}, "Pre-flight passed. Ready to submit.")
        return {"FINISHED"}


class RENDERFARM_OT_open_job(Operator):
    bl_idname = "renderfarm.open_job"
    bl_label = "Open Job Page"
    bl_description = "Open the submitted job in your web browser"
    bl_options = {"REGISTER"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        url = context.scene.render_farm_state.job_url
        if not url:
            self.report({"ERROR"}, "No job to open yet.")
            return {"CANCELLED"}
        webbrowser.open(url)
        return {"FINISHED"}


class RENDERFARM_OT_submit(Operator):
    bl_idname = "renderfarm.submit"
    bl_label = "Submit to RenderFarm"
    bl_description = "Pre-flight, save a temp copy, upload and inspect on the server"
    bl_options = {"REGISTER"}

    # Per-run state is set in execute(); no __init__ override (4.4+ signature rules)
    _timer = None
    _queue: queue.Queue | None = None
    _cancel: threading.Event | None = None
    _thread: threading.Thread | None = None
    _temp_dir: str | None = None
    _result: SubmitResult | None = None
    _error: str | None = None

    def _worker(self, client: RenderFarmClient, file_path: str, filename: str) -> None:
        out = self._queue
        assert out is not None

        def on_progress(phase: str, percent: float, message: str) -> None:
            out.put(("progress", phase, percent, message))

        try:
            result = client.submit(
                file_path, filename, on_progress=on_progress, cancel_event=self._cancel
            )
            out.put(("done", result))
        except SubmitCancelled:
            out.put(("cancelled",))
        except ApiError as exc:
            out.put(("error", exc.detail))
        except (OSError, ValueError, KeyError) as exc:
            out.put(("error", str(exc) or exc.__class__.__name__))

    def execute(self, context: bpy.types.Context) -> set[str]:
        scene = context.scene
        state = scene.render_farm_state
        if state.is_running:
            self.report({"ERROR"}, "A submission is already running.")
            return {"CANCELLED"}

        prefs = get_preferences(context)
        try:
            email = validate_email(prefs.customer_email)
            filename = sanitize_blend_filename(bpy_adapter.current_blend_name())
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if not prefs.api_url.strip() or not prefs.frontend_url.strip():
            self.report({"ERROR"}, "Set the API URL and Site URL in the add-on preferences.")
            return {"CANCELLED"}

        scene_result = check_scene(bpy_adapter.build_snapshot(scene))
        if not scene_result.ok:
            for error in scene_result.errors:
                self.report({"ERROR"}, error)
            return {"CANCELLED"}

        self._queue = queue.Queue()
        self._cancel = threading.Event()
        self._result = None
        self._error = None

        state.reset()
        state.phase = "SAVING"
        state.message = "Saving a temporary copy..."
        try:
            self._temp_dir, file_path = bpy_adapter.save_temp_copy(filename)
        except RuntimeError as exc:
            state.phase = "ERROR"
            state.last_error = str(exc)
            self.report({"ERROR"}, f"Could not save a temporary copy: {exc}")
            return {"CANCELLED"}

        size_result = check_upload_size(os.stat(file_path).st_size)
        if not size_result.ok:
            self._cleanup_temp()
            state.phase = "ERROR"
            state.last_error = size_result.errors[0]
            self.report({"ERROR"}, size_result.errors[0])
            return {"CANCELLED"}

        client = RenderFarmClient(
            ClientConfig(
                api_url=prefs.api_url.strip(),
                frontend_url=prefs.frontend_url.strip(),
                customer_email=email,
                addon_api_key=prefs.addon_api_key.strip(),
                verify_tls=prefs.verify_tls,
            )
        )
        self._thread = threading.Thread(
            target=self._worker, args=(client, file_path, filename), daemon=True
        )
        self._thread.start()

        wm = context.window_manager
        self._timer = wm.event_timer_add(_TIMER_STEP, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        state = context.scene.render_farm_state
        assert self._queue is not None and self._cancel is not None
        if event.type == "ESC" and not self._cancel.is_set():
            self._cancel.set()
            state.message = "Cancelling..."

        if event.type != "TIMER":
            return {"PASS_THROUGH"}

        drained = False
        while True:
            try:
                msg = self._queue.get_nowait()
            except queue.Empty:
                break
            drained = True
            kind = msg[0]
            if kind == "progress":
                _, phase, percent, text = msg
                state.phase = phase
                state.percent = percent
                state.message = text
            elif kind == "done":
                self._result = msg[1]
                return self._finish(context)
            elif kind == "cancelled":
                return self._finish(context, cancelled=True)
            elif kind == "error":
                self._error = msg[1]
                return self._finish(context, errored=True)

        if drained:
            _redraw(context)
        return {"PASS_THROUGH"}

    def _finish(
        self, context: bpy.types.Context, *, cancelled: bool = False, errored: bool = False
    ) -> set[str]:
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        self._cleanup_temp()

        state = context.scene.render_farm_state
        try:
            if cancelled:
                state.phase = "CANCELLED"
                state.message = "Submission cancelled."
                self.report({"WARNING"}, "Submission cancelled.")
                return {"CANCELLED"}
            if errored:
                state.phase = "ERROR"
                state.last_error = self._error or "Unknown error."
                state.message = state.last_error
                self.report({"ERROR"}, state.last_error)
                return {"CANCELLED"}

            result = self._result
            assert result is not None
            state.job_id = result.job_id
            state.job_url = result.job_url
            state.phase = "DONE"
            state.percent = 100.0
            if result.accepted:
                state.message = "Accepted. Open the job page to continue."
                self.report({"INFO"}, "Scene accepted. Opening job page...")
                webbrowser.open(result.job_url)
            else:
                reasons = result.rejection_reasons or [result.error_message or "Scene rejected."]
                state.message = reasons[0]
                state.last_error = " | ".join(reasons)
                for reason in reasons:
                    self.report({"WARNING"}, reason)
                self.report({"WARNING"}, "Open the job page to see the full report.")
            return {"FINISHED"}
        finally:
            _redraw(context)

    def _cleanup_temp(self) -> None:
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None


def _redraw(context: bpy.types.Context) -> None:
    screen = getattr(context, "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.tag_redraw()


_CLASSES = (
    RENDERFARM_OT_pack_resources,
    RENDERFARM_OT_preflight,
    RENDERFARM_OT_open_job,
    RENDERFARM_OT_submit,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
