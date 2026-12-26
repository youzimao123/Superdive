"""Superdive desktop entry point and coordination of the Qt views with the agent."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal, QSignalBlocker, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QSystemTrayIcon

from . import __version__
from .actions import ActionError, WindowsExecutor, scale_point
from .capture import Frame, ScreenSampler
from .config import RealtimeConfig, env_text, load_dotenv, update_dotenv
from .desktop import HotkeyListener, SingleInstance
from .loop import LoopResult, run_task
from .overlay import ObservationOverlay
from .planner import MockPlanner, OpenAICompatiblePlanner
from .realtime import QwenRealtimePlanner
from .safety import KillSwitch
from .thread import TaskThread
from .ui.activity import describe
from .ui.bar import TopBar
from .ui.dialogs import ConsentDialog, SettingsDialog, notice
from .ui.icons import icon
from .ui.main_window import MainWindow
from .ui.style import BLUE, GREEN, RED, setup_style
from .voice import (
    MAX_RECORD_SECONDS, ContinuousListener, MicrophoneRecorder, VoiceError, WindowsSpeaker, env_flag, transcribe_wav,
)

MAX_STEPS = 60
MAX_SECONDS = 900.0
SAMPLE_WIDTH = 1920
SAMPLE_JPEG_QUALITY = 78
CONTINUOUS_RESULT_HOLD_MS = 1400


def default_planner() -> str:
    saved = env_text("SUPERDIVE_PLANNER").lower()
    if saved in ("mock", "openai", "qwen_realtime"):
        return saved
    realtime = RealtimeConfig.from_env()
    if realtime.configured and realtime.workspace:
        return "qwen_realtime"
    if env_text("SUPERDIVE_API_KEY") and env_text("SUPERDIVE_MODEL"):
        return "openai"
    return "mock"


class SuperdiveApp(QObject):
    # Worker threads only communicate through queued signals. Widgets stay on the GUI thread.
    step_ready = Signal(int, dict)
    finished = Signal(int, object)
    review_requested = Signal(int, str, object)
    voice_ready = Signal(str, str, int)
    summoned = Signal()

    def __init__(self, instance: SingleInstance | None = None, *, app_dir: Path | None = None,
                 desktop=True):
        super().__init__()
        self.app_dir = app_dir or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                                   else Path(__file__).resolve().parents[1])
        self.env_path = self.app_dir / ".env"
        self.consent_path = self.app_dir / "consent.json"
        load_dotenv(self.env_path)
        self.planner_mode = default_planner()
        self.control_consent = self._load_consent()
        self.session_active = False
        self._starting = False
        self._closing = False
        self.stop_event: threading.Event | None = None
        self.kill_switch: KillSwitch | None = None
        self.sampler: ScreenSampler | None = None
        self.current_log: Path | None = None
        self.last_result: LoopResult | None = None
        self._last_task = ""
        self._last_step = ""
        self._last_frame: Frame | None = None
        self._last_action: dict[str, Any] = {}
        self._preview = False
        self._planner = None
        self._was_visible = True
        self._recorder: MicrophoneRecorder | None = None
        self._voice_listener: ContinuousListener | None = None
        self._speaker = WindowsSpeaker()
        self._voice_source = "main"
        self._continuous_active = False
        self._voice_turn_user = ""
        self._voice_conversation: list[dict[str, str]] = []
        self._voice_generation = 0
        self._task_thread: TaskThread | None = None
        self._session_thread: TaskThread | None = None
        self._session_continuation = False
        self._session_seed_history: list[dict[str, Any]] = []
        self._current_board_used = False
        self._session_display_task = ""
        self._generation = 0
        self._editing_requested = False
        self._resume_pending = False
        self._approval: threading.Event | None = None
        self._started_at = 0.0

        voice_input = env_flag("SUPERDIVE_VOICE_INPUT")
        self.window = MainWindow(voice_input=voice_input, voice_output=env_flag("SUPERDIVE_VOICE_OUTPUT"),
                                 voice_continuous=env_flag("SUPERDIVE_VOICE_CONTINUOUS") and voice_input)
        self.topbar = TopBar()
        self.overlay = ObservationOverlay()
        self.hotkey = HotkeyListener(self.summoned.emit)
        self.tray = QSystemTrayIcon(QApplication.windowIcon(), self)
        self._launch_timer = QTimer(self, singleShot=True, interval=700)
        self._launch_timer.timeout.connect(self._start_worker)
        self._record_timer = QTimer(self, interval=100)
        self._record_timer.timeout.connect(self._poll_mic)
        self._resume_timer = QTimer(self, singleShot=True, interval=CONTINUOUS_RESULT_HOLD_MS)
        self._resume_timer.timeout.connect(self._resume_continuous)
        self._bind_views()
        self._refresh_model()
        self._voice_state("idle")
        if desktop:
            self.hotkey.start()
            self.window.show_keys(self.hotkey.label)
            self._create_tray()
        if instance is not None:
            instance.start_summon_watcher(self.summoned.emit)

    def _bind_views(self):
        w, bar = self.window, self.topbar
        w.requested.connect(self.start_task)
        w.stop_requested.connect(self.stop_session)
        w.settings_requested.connect(self.open_settings)
        w.activity.open_logs.connect(self._open_logs)
        w.bar_requested.connect(self._summon)
        w.mode_changed.connect(self._mode)
        w.voice_input.toggled.connect(self._save_voice)
        w.voice_continuous.toggled.connect(self._save_voice)
        w.voice_output.toggled.connect(self._save_voice)
        w.voice_requested.connect(lambda: self.toggle_voice("main"))
        w.editor.textChanged.connect(self._sync_bar)
        bar.entry.textEdited.connect(self._sync_main)
        bar.submit.connect(self.start_task)
        bar.voice.connect(lambda: self.toggle_voice("bar"))
        bar.open_main.connect(self.show_main)
        bar.open_settings.connect(self.open_settings)
        bar.toggle_preview.connect(lambda: self._mode(not w.preview))
        bar.stop.connect(self.stop_session)
        bar.revise.connect(self.pause_session)
        bar.approve.connect(self._approve)
        bar.resume.connect(self.start_task)
        bar.reset_consent.connect(self.reset_consent)
        bar.execute_preview.connect(self._from_preview)
        bar.new_task.connect(self._new_task)
        bar.continue_task.connect(self._continue_task)
        bar.quit.connect(self.quit_app)
        self.step_ready.connect(self._worker_step, Qt.ConnectionType.QueuedConnection)
        self.finished.connect(self._worker_finished, Qt.ConnectionType.QueuedConnection)
        self.review_requested.connect(self._review, Qt.ConnectionType.QueuedConnection)
        self.voice_ready.connect(self._transcribed, Qt.ConnectionType.QueuedConnection)
        self.summoned.connect(self._summon, Qt.ConnectionType.QueuedConnection)

    def _create_tray(self):
        self.tray_menu = QMenu()
        self.tray_menu.addAction(icon("monitor"), "打开 Superdive", self.show_main)
        key = "   " + self.hotkey.label if self.hotkey.label else ""
        self.tray_menu.addAction(icon("bar"), "唤起悬浮条" + key, self._summon)
        self.tray_menu.addAction(icon("sliders"), "模型设置", self.open_settings)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(icon("shield"), "重置控制授权", self.reset_consent)
        self.tray_menu.addAction(icon("power"), "退出 Superdive", self.quit_app)
        self.tray.setToolTip("Superdive")
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activate)
        if self.tray.isSystemTrayAvailable():
            self.tray.show()

    def _tray_activate(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_main()

    def _summon(self):
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
        elif self.session_active and not self._preview:
            self.pause_session()
        else:
            self.topbar.summon()

    def show(self):
        self.window.show()
        self.topbar.show()

    def show_main(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def _open_logs(self):
        try:
            path = self.app_dir / "runs"
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except OSError as exc:
            self._inform("无法打开日志文件夹", str(exc), error=True)

    def _inform(self, title, message, *, error=False):
        self.window.activity.show_tab(1)
        self.window.activity.add(title, message, RED if error else BLUE)
        if not self.window.isVisible() or self.window.isMinimized():
            notice(self.topbar, title, message, danger=error)

    def _sync_bar(self):
        # Keep the original multiline text for submission until the one-line view is edited.
        self.topbar.entry.setText(self.window.editor.toPlainText().replace("\n", " "))
        if self.topbar.pages.currentWidget() == self.topbar.result:
            self.topbar.pages.setCurrentWidget(self.topbar.idle)

    def _sync_main(self, text):
        with QSignalBlocker(self.window.editor):
            self.window.editor.setPlainText(text)
            self.window.editor.moveCursor(QTextCursor.MoveOperation.End)

    def _mode(self, preview: bool):
        if not self.session_active:
            if self._resume_pending and preview:
                self._set_resume_pending(False)
            self.window.set_preview(preview)
            self.topbar.set_mode(preview)

    def _set_resume_pending(self, pending, detail=""):
        self._resume_pending = pending
        self.topbar.set_resuming(pending, detail)
        self.window.set_resuming(pending)

    def _new_task(self):
        if not self.session_active:
            self._cancel_dictation()
            self._set_resume_pending(False)
            if self._continuous_active:
                self._end_continuous()
            self.overlay.clear_board()
            self._task_thread = None
            self._session_thread = None
            self.window.editor.clear()
            self.topbar.entry.setPlaceholderText("想让电脑做什么？")
            self.window.activity.show_tab(0)
            self.topbar.edit()

    def _continue_task(self):
        """Open the input again without clearing the active task context."""
        if self.session_active or self._task_thread is None or not self._task_thread.rounds:
            return
        if self._continuous_active:
            self._end_continuous(show_idle=False)
        self.window.editor.clear()
        self.topbar.entry.clear()
        if not self._resume_pending:
            self.topbar.entry.setPlaceholderText("接着上一步，你想改什么？")
        self.window.activity.show_tab(0)
        self.topbar.edit()

    def _from_preview(self):
        if self.session_active or not self._last_task:
            return
        self._mode(False)
        if not self.start_task():
            self._mode(True)

    def _refresh_model(self):
        if self.planner_mode == "mock":
            name = "离线演示"
        elif self.planner_mode == "qwen_realtime":
            rt = RealtimeConfig.from_env()
            name = rt.model if rt.configured else "配置千问实时"
        else:
            name = env_text("SUPERDIVE_MODEL") if env_text("SUPERDIVE_API_KEY") else ""
        self.model_name = name or "配置视觉模型"
        self.window.set_model(self.model_name)
        self.topbar.set_model(self.planner_mode, self.model_name, self.window.preview)

    def open_settings(self, *, provider=None):
        if self.session_active or self.window.voice_state != "idle" or self._continuous_active:
            return
        parent = self.window if self.window.isVisible() else self.topbar
        dialog = SettingsDialog(parent, provider or self.planner_mode, self.env_path)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.planner_mode = dialog.mode
            self._refresh_model()
        dialog.deleteLater()

    def _make_planner(self):
        if self.planner_mode == "mock":
            return MockPlanner()
        if self.planner_mode == "qwen_realtime":
            rt = RealtimeConfig.from_env()
            if rt.configured:
                return QwenRealtimePlanner(api_key=rt.api_key, workspace=rt.workspace,
                                           model=rt.model, region=rt.region)
        elif env_text("SUPERDIVE_API_KEY") and env_text("SUPERDIVE_MODEL"):
            return OpenAICompatiblePlanner(base_url=env_text("SUPERDIVE_BASE_URL", "https://api.openai.com/v1"),
                                           model=env_text("SUPERDIVE_MODEL"), api_key=env_text("SUPERDIVE_API_KEY"))
        self.open_settings()
        return None

    def _load_consent(self):
        try:
            data = json.loads(self.consent_path.read_text(encoding="utf-8"))
            return isinstance(data, dict) and data.get("control_consent") is True
        except (OSError, ValueError):
            return False

    def _ensure_consent(self):
        if self.control_consent:
            return True
        dialog = ConsentDialog(self.window if self.window.isVisible() else self.topbar)
        allowed = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if allowed:
            self.control_consent = True
            consent = {"control_consent": True, "accepted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                       "app_version": __version__}
            try:
                self.consent_path.write_text(json.dumps(consent, indent=2), encoding="utf-8")
            except OSError:
                notice(self.topbar, "授权仅本次有效", "无法保存授权文件，关闭程序后需要重新授权。")
        return allowed

    def reset_consent(self):
        self.control_consent = False
        if self.session_active:
            self.stop_session()
        try:
            self.consent_path.unlink(missing_ok=True)
        except OSError as exc:
            notice(self.topbar, "无法移除授权文件", f"本次授权已撤回。重启前请检查文件权限。\n{exc}", danger=True)
            return
        notice(self.topbar, "已撤回控制授权", "下次开始执行任务时，Superdive 会重新请求授权。")

    # -------------------------------------------------------------- one task
    def start_task(self, task: str | None = None, *, display_task: str | None = None):
        if self.session_active or self._starting or self.window.voice_state != "idle":
            return False
        if self._continuous_active and not self._voice_turn_user:
            self._end_continuous(show_idle=False)
        if task is None:
            task = self.window.editor.toPlainText().strip()
        task = task.strip()
        if not task and self._resume_pending and self._task_thread and not self.window.preview:
            task = "按最近一次要求继续。先检查当前画面和已完成部分，只做剩下的步骤，不重复输入或提交。"
            display_task = "从中断处继续"
        if not task:
            if self.window.isActiveWindow():
                self.window.editor.setFocus()
                self.window.editor.setPlaceholderText("请先输入任务，或选择下方的一个示例")
            else:
                self.topbar.entry.setFocus()
                self.topbar.entry.setPlaceholderText("请先输入任务")
            return False
        if display_task is None:
            display_task = task
        self._starting = True
        try:
            self._speaker.stop()
            planner = self._make_planner()
            if planner is None:
                return False
            preview = self.window.preview
            if not preview and not self._ensure_consent():
                close = getattr(planner, "close", None)
                if close:
                    close()
                return False
            thread = self._task_thread
            if thread is None:
                thread = TaskThread(goal=display_task)
            elif not thread.rounds:
                thread.goal = display_task
            continuing = thread.continuing
            if continuing:
                prompt_task, seed_history = thread.prepare(
                    task, include_steps=self.planner_mode == "openai",
                )
            else:
                prompt_task, seed_history = task, []
            self._begin(prompt_task, planner, preview, display_task=display_task,
                        thread=thread, continuing=continuing, seed_history=seed_history)
            return True
        except Exception as exc:
            self._cleanup_session()
            self._inform("启动失败", str(exc), error=True)
            return False
        finally:
            self._starting = False

    def _begin(self, task: str, planner: Any, preview: bool, *, display_task: str | None = None,
               thread: TaskThread | None = None, continuing: bool = False,
               seed_history: list[dict[str, Any]] | None = None):
        self._generation += 1
        self._started_at = time.monotonic()
        self._editing_requested = False
        self._approval = None
        self._set_resume_pending(False)
        self._last_task = task
        self._session_display_task = display_task or task
        self._session_thread = thread or TaskThread(goal=display_task or task)
        self._session_continuation = continuing
        self._session_seed_history = list(seed_history or [])
        self._current_board_used = False
        self._preview = preview
        self._last_step = ""
        self._last_frame = None
        self._last_action = {}
        self.last_result = None
        self._planner = planner
        self._was_visible = self.window.isVisible() and not self.window.isMinimized()
        self.session_active = True
        self.window.set_running(True)
        self.window.activity.begin(display_task or task, self.model_name, preview)
        stamp = time.strftime("gui-%Y%m%d-%H%M%S") + "-%03d" % (int(time.time()*1000) % 1000)
        self.current_log = self.app_dir / "runs" / stamp / "steps.jsonl"
        try:
            self.current_log.parent.mkdir(parents=True, exist_ok=True)
            (self.current_log.parent / "run.json").write_text(json.dumps({
                "task": display_task or task, "model": self.model_name, "preview": preview,
                "voice_conversation": self._continuous_active,
                "thread_id": self._session_thread.thread_id,
                "turn": len(self._session_thread.rounds) + 1,
                "continued": continuing,
                "generation": self._generation,
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "app_version": __version__,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            self.current_log = None
            self.window.activity.add("提示", "本次无法保存运行日志。", RED)
        self.sampler = ScreenSampler(fps=2, max_width=SAMPLE_WIDTH, jpeg_quality=SAMPLE_JPEG_QUALITY)
        if preview:
            self.stop_event = threading.Event()
        else:
            self.kill_switch = KillSwitch()
            self.kill_switch.start()
            self.stop_event = self.kill_switch.stop_event
        if self._was_visible:
            self.window.hide()
        self.overlay.show_for_session()
        self.topbar.begin(preview)
        self._launch_timer.start()

    def _start_worker(self):
        if self.stop_event.is_set():
            self._finish(LoopResult("stopped", 0, "已停止"))
            return
        self.sampler.start()
        planner, self._planner = self._planner, None
        args = (self._generation, self._last_task, planner, self.sampler, self._preview, self.stop_event,
                list(self._session_seed_history))
        threading.Thread(target=self._worker, args=args, name="superdive-gui-worker", daemon=True).start()

    def _worker(self, generation, task, planner, sampler, preview, stop, initial_history=None):
        def confirm(reason):
            approved = threading.Event()
            self.review_requested.emit(generation, reason, approved)
            deadline = time.monotonic() + 60
            while not approved.wait(0.025):
                if stop.is_set() or time.monotonic() >= deadline:
                    return False
            return not stop.is_set()

        try:
            result = run_task(task, planner, sampler, executor=None if preview else WindowsExecutor(),
                              dry_run=preview, max_steps=MAX_STEPS, max_seconds=MAX_SECONDS,
                              stop_event=stop, on_step=lambda event: self.step_ready.emit(generation, event),
                              confirm_action=confirm,
                              initial_history=initial_history)
            if preview and stop.is_set():
                result = LoopResult("stopped", result.steps, "已取消预览")
        except Exception as exc:
            result = LoopResult("error", 0, f"{type(exc).__name__} · {exc}")
        # No more executor calls are possible. Socket shutdown may take longer than input cleanup.
        try:
            self.finished.emit(generation, result)
        finally:
            close = getattr(planner, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass

    def _worker_step(self, generation, event):
        if generation != self._generation:
            return
        if self.stop_event and self.stop_event.is_set() and not event.get("interrupted"):
            return
        self._on_step(event)

    def _worker_finished(self, generation, result):
        if generation != self._generation or not self.session_active or self._closing:
            return
        if self.stop_event and self.stop_event.is_set() and result.status != "stopped":
            result = LoopResult("stopped", result.steps, "已停止", result.history, result.elapsed)
        self._finish(result)

    def _review(self, generation, reason, approval):
        if (generation != self._generation or not self.session_active or not self.stop_event
                or self.stop_event.is_set() or self._closing):
            return
        self._approval = approval
        self.topbar.request_review(reason)
        self.window.activity.add("等你确认", reason, BLUE, "仅限本次操作，60 秒内有效")

    def _approve(self):
        if self._approval is None or self.stop_event is None or self.stop_event.is_set():
            return
        approval, self._approval = self._approval, None
        self.topbar.end_review()
        self.topbar.phase.setText("执行中")
        self.topbar.status.setText("正在重新核对目标…")
        self.topbar.status.setToolTip("")
        # Let the full-width confirmation strip disappear before checking the target.
        QTimer.singleShot(100, approval.set)

    def pause_session(self):
        if self.session_active and not self._preview and self.stop_event and not self.stop_event.is_set():
            self._interrupt(edit=True)

    def _interrupt(self, *, edit):
        self._editing_requested = edit
        self.stop_event.set()
        self._approval = None
        self.topbar.end_review()
        self.topbar.revise_button.setEnabled(False)
        self.topbar.status.setText("正在暂停…" if edit else "正在停止…")
        if self._launch_timer.isActive():
            self._finish(LoopResult("stopped", 0, "已停止", self._session_seed_history))

    def _cancel_dictation(self):
        self._voice_generation += 1
        if self._recorder is not None:
            self._recorder.cancel()
            self._recorder = None
        self._record_timer.stop()
        self._voice_state("idle")

    def stop_session(self):
        if self.session_active and self.stop_event is not None:
            self._interrupt(edit=False)
        elif self._resume_pending:
            self._cancel_dictation()
            self.window.editor.clear()
            self.topbar.entry.clear()
            self.topbar.show_result("已停止", "已保留进度，等待你主动继续", can_continue=True, resumable=True)

    def _save_failure_frame(self, frame, action, label):
        """Save the last screenshot with a red marker at the attempted click."""

        if frame is None or self.current_log is None:
            return None
        try:
            from PIL import Image, ImageDraw

            image = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
            draw = ImageDraw.Draw(image)
            scale_x = image.width / float(frame.width or image.width)
            scale_y = image.height / float(frame.height or image.height)
            action = action if isinstance(action, dict) else {}
            details = str(label)
            target = None
            if action.get("action") == "drag" and "to_x" in action and "to_y" in action:
                target = ("to_x", "to_y")
            elif "x" in action and "y" in action:
                target = ("x", "y")
            if target is not None:
                try:
                    px = int(round(float(action[target[0]]) * scale_x))
                    py = int(round(float(action[target[1]]) * scale_y))
                except (TypeError, ValueError):
                    target = None
                else:
                    size = max(12, int(round(image.width * 0.010)))
                    width = max(2, size // 4)
                    draw.ellipse((px - size, py - size, px + size, py + size),
                                 outline=(255, 72, 72), width=width)
                    draw.line((px - int(size * 1.6), py, px + int(size * 1.6), py),
                              fill=(255, 72, 72), width=width)
                    draw.line((px, py - int(size * 1.6), px, py + int(size * 1.6)),
                              fill=(255, 72, 72), width=width)
                    details += "  %s (%s, %s)" % (action.get("action", ""), action[target[0]], action[target[1]])
            banner = max(28, int(round(image.height * 0.028)))
            draw.rectangle((0, 0, image.width, banner), fill=(20, 30, 50))
            draw.text((12, max(6, (banner - 14) // 2)), details[:160], fill=(255, 255, 255))
            path = self.current_log.parent / ("failure-%s.png" % label)
            image.save(path, format="PNG")
            return path
        except Exception:
            return None

    def _on_step(self, event):
        if self._closing or not self.session_active:
            return
        frame = event["frame"]
        self._last_frame = frame
        self._last_step = self.window.activity.update_step(event, self._preview)
        action = event.get("action") or {}
        if not event.get("reobserve"):
            self._last_action = action or event.get("action_raw") or {}
        thought = str(action.get("thought") or "").strip()
        if thought.startswith("本地 mock"):
            thought = ""
        if event.get("reobserve") or event.get("error") or not thought:
            status = self._last_step
        else:
            # Put the intent first: the status label is narrow and users need
            # to know why it is acting before it sees the coordinates.
            status = "想：%s · %s" % (thought[:120], describe(action))
        self.topbar.status.setText(f"第 {event['step']} 步  ·  {status}")
        self.topbar.status.setToolTip(self._last_step)
        if not event.get("error") and not event.get("reobserve") and action.get("action") == "draw" and not self._preview:
            try:
                self.overlay.apply_draw(action, frame)
                self._current_board_used = True
            except Exception as exc:
                notice(self.topbar, "标注失败", str(exc), danger=True)
        if not event.get("error") and not event.get("interrupted") and not event.get("reobserve"):
            target = ("to_x", "to_y") if action.get("action") == "drag" else ("x", "y")
            if all(k in action for k in target):
                try:
                    self.overlay.show_agent_cursor(*scale_point(action[target[0]], action[target[1]], frame))
                except ActionError:
                    pass
        if self.current_log is not None:
            data = {k: v for k, v in event.items() if k != "frame"}
            data.update(time=time.strftime("%Y-%m-%d %H:%M:%S"), frame_index=frame.index,
                        frame_size=[frame.width, frame.height], screen_size=[frame.screen_width, frame.screen_height])
            if event.get("error"):
                shot = self._save_failure_frame(frame, self._last_action,
                                                "step-%02d" % int(event.get("step") or 0))
                if shot is not None:
                    data["failure_screenshot"] = shot.name
            try:
                with self.current_log.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(data, ensure_ascii=False) + "\n")
            except OSError:
                self.current_log = None
                self.window.activity.add("提示", "无法写入日志。", RED)

    def _cleanup_session(self):
        self._launch_timer.stop()
        self._approval = None
        if self._planner is not None:
            close = getattr(self._planner, "close", None)
            if close:
                close()
            self._planner = None
        if self.sampler is not None:
            self.sampler.stop()
            self.sampler = None
        if self.kill_switch is not None:
            self.kill_switch.stop()
            self.kill_switch = None
        self.stop_event = None
        if self._closing:
            self.overlay.hide_for_session()
        else:
            self.overlay.finish_session()
        self.session_active = False
        self.window.set_running(False)

    def _finish(self, result: LoopResult):
        if self._closing:
            return
        edit = self._editing_requested and not self._preview and result.status == "stopped"
        self._editing_requested = False
        if edit:
            result = LoopResult("paused", result.steps, result.message, result.history, result.elapsed)
        was_continuous = self._continuous_active
        self.last_result = result
        stop_at = getattr(self.stop_event, "requested_at", None)
        self._cleanup_session()
        if self.current_log is not None:
            now = time.monotonic()
            report = {
                "status": result.status, "steps": result.steps,
                "elapsed_ms": round((now - self._started_at) * 1000),
                "stop_ack_ms": round((now - stop_at) * 1000) if isinstance(stop_at, (float, int)) else None,
            }
            try:
                self.current_log.with_name("result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            except OSError:
                self.window.activity.add("提示", "未能保存本轮状态和耗时。", RED)
        preview = result.status == "preview"
        interrupted = not self._preview and result.status in ("paused", "stopped")
        error = result.status not in ("done", "preview", "stopped", "paused", "needs_confirmation",
                                      "unverified", "blocked")
        title = {
            "done": "演示结束" if self.planner_mode == "mock" else "已完成",
            "preview": "仅预览 · 未执行", "stopped": "已停止", "timeout": "已超时",
            "paused": "已暂停", "needs_confirmation": "等你确认",
            "unverified": "结果待核实", "blocked": "遇到阻碍",
            "max_steps": "达到步数上限", "loop": "重复操作已停止",
            "stalled": "连续失败，已停止",
        }.get(result.status, "运行出错")
        message = self._last_step if preview else result.message
        if interrupted:
            if message in ("已急停", "已停止"):
                message = f"已保留进度 · 本轮 {result.steps} 步"
            if edit:
                message = message.removesuffix("，已停止")
        elif result.status == "stopped":
            message = "已取消预览"
        if self.planner_mode == "mock" and result.status == "done":
            message = "离线流程已跑通，没有操作鼠标或键盘。"
        if not self._preview and not preview:
            thread = self._session_thread or self._task_thread
            if thread is not None:
                assistant_note = str(message or result.message or "")
                if result.status == "done" and self._current_board_used and self.overlay.has_board():
                    assistant_note = self.overlay.board_note.strip() or assistant_note
                if interrupted:
                    assistant_note = title + "，" + message + "。本轮尚未完成，请检查画面后再继续。"
                thread.add_round(
                    self._session_display_task, assistant_note,
                    status=result.status, step_count=result.steps,
                )
                if result.history:
                    thread.set_steps(result.history)
                self._task_thread = thread
        self._current_board_used = False
        self._session_thread = None
        if was_continuous and result.status not in ("done", "preview"):
            self._end_continuous(show_idle=False)
            was_continuous = False
        if was_continuous and self._voice_turn_user:
            summary = " ".join(str(message or result.message).split())
            self._voice_conversation.append({
                "user": self._voice_turn_user[:600],
                "assistant": summary[:600],
            })
            self._voice_conversation = self._voice_conversation[-6:]
        self._voice_turn_user = ""
        if error:
            shot = self._save_failure_frame(self._last_frame, self._last_action, "final-%s" % result.status)
            if shot is not None:
                self.window.activity.add(
                    "诊断", "已保存出问题时的截图（红圈为点击位置）：%s" % shot.name, BLUE,
                )
        info = f"{result.steps} 步  ·  {result.elapsed:.1f} 秒"
        self.window.activity.add(title, "只展示下一步建议。" if preview else message,
                                 RED if error else BLUE if preview else GREEN, info)
        self.window.activity.show_tab(1)
        resumable = bool(interrupted and self._task_thread and self._task_thread.rounds)
        if resumable:
            self.window.editor.clear()
            self.topbar.entry.clear()
            self._set_resume_pending(True, message)
        self.topbar.show_result(
            title, message, preview=preview, error=error,
            can_continue=bool(not self._preview and self._task_thread and self._task_thread.rounds),
            resumable=resumable,
        )
        if edit and resumable:
            if message.startswith("已输入"):
                self.topbar.entry.setPlaceholderText(message + "，修改要求或回车继续")
            self.topbar.edit()
        elif self._was_visible and self._preview:
            self.show_main()
        if self.window.voice_output.isChecked() and not interrupted:
            self._speaker.speak(f"{title}。{message}"[:300])
        if was_continuous and self._continuous_active:
            self._resume_timer.start(CONTINUOUS_RESULT_HOLD_MS)

    # -------------------------------------------------------------- dictation
    def _voice_state(self, state):
        self.window.set_voice_state(state)
        self.topbar.set_voice(self.window.voice_input.isChecked(), state)

    def _save_voice(self):
        input_on = self.window.voice_input.isChecked()
        if not input_on and self.window.voice_continuous.isChecked():
            with QSignalBlocker(self.window.voice_continuous):
                self.window.voice_continuous.setChecked(False)
        self.window.voice_continuous.setEnabled(input_on)
        continuous_on = self.window.voice_continuous.isChecked()
        output_on = self.window.voice_output.isChecked()
        if not input_on and self._recorder:
            self._recorder.cancel()
            self._recorder = None
            self._record_timer.stop()
            self._voice_state("idle")
        if (not input_on or not continuous_on) and self._continuous_active:
            self._end_continuous()
        if not output_on:
            self._speaker.stop()
        updates = {
            "SUPERDIVE_VOICE_INPUT": str(int(input_on)),
            "SUPERDIVE_VOICE_CONTINUOUS": str(int(continuous_on)),
            "SUPERDIVE_VOICE_OUTPUT": str(int(output_on)),
        }
        try:
            update_dotenv(self.env_path, updates)
        except OSError as exc:
            self._inform("语音设置保存失败", str(exc), error=True)
        os.environ.update(updates)
        self._voice_state(self.window.voice_state)

    def toggle_voice(self, source):
        if self._continuous_active:
            if self._voice_listener is not None:
                self._end_continuous()
                return
            if self.session_active or self._starting or self.window.voice_state != "idle":
                return
            self._resume_timer.stop()
            self._start_continuous_listen()
            return
        if self._recorder:
            self._stop_mic()
            return
        if self.session_active or self._starting or self.window.voice_state != "idle":
            return
        if not self.window.voice_input.isChecked():
            return
        if not (RealtimeConfig.from_env().api_key or env_text("DASHSCOPE_API_KEY")):
            if notice(self.window if self.window.isVisible() else self.topbar, "语音输入需要百炼密钥",
                      "在「千问实时」里填写百炼 API Key，录音会发送给百炼转成文字。", "前往设置"):
                self.open_settings(provider="qwen_realtime")
            return
        self._speaker.stop()
        if self.window.voice_continuous.isChecked() and not self._resume_pending:
            self._start_continuous_conversation(source)
            return
        recorder = MicrophoneRecorder()
        try:
            recorder.start()
        except VoiceError as exc:
            self._inform("无法录音", str(exc), error=True)
            return
        self._recorder = recorder
        self._voice_source = source
        self.topbar.pages.setCurrentWidget(self.topbar.idle)
        self._voice_state("recording")
        self._record_timer.start()

    def _start_continuous_conversation(self, source):
        self._resume_timer.stop()
        self._continuous_active = True
        self._voice_conversation.clear()
        self._voice_turn_user = ""
        self._voice_source = source
        draft = self.window.editor.toPlainText().strip()
        if draft:
            self._voice_turn_user = draft
            if not self.start_task(draft, display_task=draft):
                self._end_continuous()
            return
        self._start_continuous_listen()

    def _start_continuous_listen(self):
        if not self._continuous_active or self._voice_listener is not None:
            return
        if self.session_active or self._starting or self.window.voice_state != "idle":
            return
        if not (self.window.voice_input.isChecked() and self.window.voice_continuous.isChecked()):
            self._end_continuous()
            return
        listener = ContinuousListener()
        try:
            listener.start()
        except VoiceError as exc:
            self._end_continuous(show_idle=False)
            self._inform("无法开始连续对话", str(exc), error=True)
            return
        self._voice_listener = listener
        if not self.topbar.isVisible():
            self.topbar.show()
        self.topbar.pages.setCurrentWidget(self.topbar.idle)
        self._voice_state("listening")
        self._record_timer.start()

    def _close_voice_listener(self):
        listener, self._voice_listener = self._voice_listener, None
        if listener is not None:
            listener.cancel()
        if self._recorder is None:
            self._record_timer.stop()

    def _poll_mic(self):
        if self._recorder:
            if self._recorder.overflowed or self._recorder.duration >= MAX_RECORD_SECONDS:
                self._stop_mic()
            return
        listener = self._voice_listener
        if listener is None:
            self._record_timer.stop()
            return
        clips = listener.poll()
        if not clips:
            return
        self._close_voice_listener()
        if not self._continuous_active:
            self._voice_state("idle")
            return
        self._voice_generation += 1
        generation = self._voice_generation
        self._voice_state("recognizing")
        threading.Thread(target=self._transcribe, args=(clips[0], generation), daemon=True, name="superdive-asr").start()

    def _stop_mic(self):
        self._record_timer.stop()
        recorder, self._recorder = self._recorder, None
        try:
            wav = recorder.stop()
        except VoiceError as exc:
            self._voice_state("idle")
            self._inform("无法录音", str(exc), error=True)
            return
        self._voice_generation += 1
        generation = self._voice_generation
        self._voice_state("recognizing")
        threading.Thread(target=self._transcribe, args=(wav, generation), daemon=True, name="superdive-asr").start()

    def _transcribe(self, wav, generation):
        cfg = RealtimeConfig.from_env()
        try:
            text = transcribe_wav(wav, api_key=cfg.api_key or env_text("DASHSCOPE_API_KEY"),
                                  workspace=cfg.workspace, region=cfg.region)
        except Exception as exc:
            self.voice_ready.emit("", str(exc), generation)
        else:
            self.voice_ready.emit(text, "", generation)

    def _transcribed(self, text, error, generation):
        if self._closing:
            return
        if generation != self._voice_generation:
            return
        was_continuous = self._continuous_active
        self._voice_state("idle")
        if error:
            if was_continuous:
                self._end_continuous(show_idle=False)
            self._inform("语音识别失败", error, error=True)
            return
        if was_continuous:
            self._run_continuous_instruction(text)
            return
        editor = self.window.editor
        editor.moveCursor(QTextCursor.MoveOperation.End)
        editor.insertPlainText((" " if editor.toPlainText() else "") + text)
        if self._voice_source == "bar":
            self.topbar.summon()
        else:
            editor.setFocus()

    def _run_continuous_instruction(self, text):
        text = (text or "").strip()
        if not text:
            self._resume_timer.start(200)
            return
        self._voice_turn_user = text
        self.window.editor.setPlainText(text)
        self.window.editor.moveCursor(QTextCursor.MoveOperation.End)
        if not self.start_task(text, display_task=text):
            self._end_continuous()

    def _resume_continuous(self):
        if not self._continuous_active or self.session_active or self._starting:
            return
        if self._voice_listener is not None or self.window.voice_state != "idle":
            return
        if self.window.voice_output.isChecked():
            if self._speaker.speaking:
                self._resume_timer.start(200)
                return
            if self._speaker.quiet_seconds < 0.35:
                self._resume_timer.start(150)
                return
        self._start_continuous_listen()

    def _end_continuous(self, *, show_idle: bool = True):
        was_recognizing = self.window.voice_state == "recognizing"
        self._continuous_active = False
        self._resume_timer.stop()
        self._close_voice_listener()
        self._voice_conversation.clear()
        self._voice_turn_user = ""
        if was_recognizing:
            self._voice_generation += 1
        if self.window.voice_state in ("listening", "recognizing"):
            self._voice_state("idle")
        if show_idle and not self.session_active:
            self.topbar.pages.setCurrentWidget(self.topbar.idle)

    def quit_app(self):
        if self.session_active and not notice(self.topbar, "任务还在运行", "停止当前任务并退出 Superdive？",
                                              "停止并退出", danger=True):
            return
        self.shutdown()
        QApplication.quit()

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._continuous_active = False
        self._resume_timer.stop()
        self._close_voice_listener()
        if self.stop_event is not None:
            self.stop_event.set()
        self._cleanup_session()
        self._record_timer.stop()
        if self._recorder:
            self._recorder.cancel()
        self._speaker.stop()
        self.hotkey.stop()
        self.tray.hide()
        self.topbar.hide()
        self.window.hide()


def main() -> int:
    instance = SingleInstance()
    if not instance.acquire():
        return 0
    try:
        app = QApplication(sys.argv)
        app.setApplicationName("Superdive")
        app.setApplicationVersion(__version__)
        app.setQuitOnLastWindowClosed(False)
        setup_style(app)
        client = SuperdiveApp(instance)
        app.aboutToQuit.connect(client.shutdown)
        client.show()
        return app.exec()
    finally:
        instance.close()


if __name__ == "__main__":
    raise SystemExit(main())
