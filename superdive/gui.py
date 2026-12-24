"""Superdive desktop entry point and coordination of the Qt views with the agent."""

from __future__ import annotations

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
from .capture import ScreenSampler
from .config import RealtimeConfig, env_text, load_dotenv, update_dotenv
from .desktop import HotkeyListener, SingleInstance
from .loop import LoopResult, run_task
from .overlay import ObservationOverlay
from .planner import MockPlanner, OpenAICompatiblePlanner
from .realtime import QwenRealtimePlanner
from .safety import KillSwitch
from .ui.bar import TopBar
from .ui.dialogs import ConsentDialog, SettingsDialog, notice
from .ui.icons import icon
from .ui.main_window import MainWindow
from .ui.style import BLUE, GREEN, RED, setup_style
from .voice import MAX_RECORD_SECONDS, MicrophoneRecorder, VoiceError, WindowsSpeaker, env_flag, transcribe_wav

MAX_STEPS = 60
MAX_SECONDS = 900.0
SAMPLE_WIDTH = 1920
SAMPLE_JPEG_QUALITY = 78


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
    step_ready = Signal(dict)
    finished = Signal(object)
    voice_ready = Signal(str, str)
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
        self._preview = False
        self._planner = None
        self._was_visible = True
        self._recorder: MicrophoneRecorder | None = None
        self._speaker = WindowsSpeaker()
        self._voice_source = "main"

        self.window = MainWindow(voice_input=env_flag("SUPERDIVE_VOICE_INPUT"),
                                 voice_output=env_flag("SUPERDIVE_VOICE_OUTPUT"))
        self.topbar = TopBar()
        self.overlay = ObservationOverlay()
        self.hotkey = HotkeyListener(self.summoned.emit)
        self.tray = QSystemTrayIcon(QApplication.windowIcon(), self)
        self._launch_timer = QTimer(self, singleShot=True, interval=700)
        self._launch_timer.timeout.connect(self._start_worker)
        self._record_timer = QTimer(self, interval=100)
        self._record_timer.timeout.connect(self._poll_mic)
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
        w.bar_requested.connect(bar.summon)
        w.mode_changed.connect(self._mode)
        w.voice_input.toggled.connect(self._save_voice)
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
        bar.reset_consent.connect(self.reset_consent)
        bar.execute_preview.connect(self._from_preview)
        bar.new_task.connect(self._new_task)
        bar.quit.connect(self.quit_app)
        self.step_ready.connect(self._on_step, Qt.ConnectionType.QueuedConnection)
        self.finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)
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
            self.window.set_preview(preview)
            self.topbar.set_mode(preview)

    def _new_task(self):
        if not self.session_active:
            self.window.editor.clear()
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
        if self.session_active or self.window.voice_state != "idle":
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
    def start_task(self):
        if self.session_active or self._starting or self.window.voice_state != "idle":
            return False
        task = self.window.editor.toPlainText().strip()
        if not task:
            if self.window.isActiveWindow():
                self.window.editor.setFocus()
                self.window.editor.setPlaceholderText("请先输入任务，或选择下方的一个示例")
            else:
                self.topbar.entry.setFocus()
                self.topbar.entry.setPlaceholderText("请先输入任务")
            return False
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
            self._begin(task, planner, preview)
            return True
        except Exception as exc:
            self._cleanup_session()
            self._inform("启动失败", str(exc), error=True)
            return False
        finally:
            self._starting = False

    def _begin(self, task: str, planner: Any, preview: bool):
        self._last_task = task
        self._preview = preview
        self._last_step = ""
        self.last_result = None
        self._planner = planner
        self._was_visible = self.window.isVisible() and not self.window.isMinimized()
        self.session_active = True
        self.window.set_running(True)
        self.window.activity.begin(task, self.model_name, preview)
        stamp = time.strftime("gui-%Y%m%d-%H%M%S") + "-%03d" % (int(time.time()*1000) % 1000)
        self.current_log = self.app_dir / "runs" / stamp / "steps.jsonl"
        try:
            self.current_log.parent.mkdir(parents=True, exist_ok=True)
            (self.current_log.parent / "run.json").write_text(json.dumps({
                "task": task, "model": self.model_name, "preview": preview,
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
        args = (self._last_task, planner, self.sampler, self._preview, self.stop_event)
        threading.Thread(target=self._worker, args=args, name="superdive-gui-worker", daemon=True).start()

    def _worker(self, task, planner, sampler, preview, stop):
        try:
            result = run_task(task, planner, sampler, executor=None if preview else WindowsExecutor(),
                              dry_run=preview, max_steps=MAX_STEPS, max_seconds=MAX_SECONDS,
                              stop_event=stop, on_step=self.step_ready.emit)
            if preview and stop.is_set():
                result = LoopResult("stopped", result.steps, "已取消预览")
        except Exception as exc:
            result = LoopResult("error", 0, f"{type(exc).__name__} · {exc}")
        finally:
            close = getattr(planner, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass
        self.finished.emit(result)

    def stop_session(self):
        if self.session_active and self.stop_event is not None:
            self.stop_event.set()
            self.topbar.status.setText("正在停止…")
            if self._launch_timer.isActive():
                self._finish(LoopResult("stopped", 0, "已停止"))

    def _on_step(self, event):
        if self._closing or not self.session_active:
            return
        frame = event["frame"]
        self._last_step = self.window.activity.update_step(event, self._preview)
        self.topbar.status.setText(f"第 {event['step']} 步  ·  {self._last_step}")
        action = event.get("action") or {}
        if not event.get("error"):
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
            try:
                with self.current_log.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(data, ensure_ascii=False) + "\n")
            except OSError:
                self.current_log = None
                self.window.activity.add("提示", "无法写入日志。", RED)

    def _cleanup_session(self):
        self._launch_timer.stop()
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
        self.overlay.hide_for_session()
        self.session_active = False
        self.window.set_running(False)

    def _finish(self, result: LoopResult):
        if self._closing:
            return
        self.last_result = result
        self._cleanup_session()
        preview = result.status == "preview"
        error = result.status not in ("done", "preview", "stopped")
        title = {
            "done": "演示结束" if self.planner_mode == "mock" else "已完成",
            "preview": "仅预览 · 未执行", "stopped": "已停止", "timeout": "已超时",
            "max_steps": "达到步数上限", "loop": "重复操作已停止",
            "stalled": "连续失败，已停止",
        }.get(result.status, "运行出错")
        message = self._last_step if preview else result.message
        if result.status == "stopped":
            message = f"已执行 {result.steps} 步" if not self._preview else "已取消预览"
        if self.planner_mode == "mock" and result.status == "done":
            message = "离线流程已跑通，没有操作鼠标或键盘。"
        info = f"{result.steps} 步  ·  {result.elapsed:.1f} 秒"
        self.window.activity.add(title, "只展示下一步建议。" if preview else message,
                                 RED if error else BLUE if preview else GREEN, info)
        self.window.activity.show_tab(1)
        self.topbar.show_result(title, message, preview=preview, error=error)
        if self._was_visible:
            self.show_main()
        if self.window.voice_output.isChecked():
            self._speaker.speak(f"{title}。{message}"[:300])

    # -------------------------------------------------------------- dictation
    def _voice_state(self, state):
        self.window.set_voice_state(state)
        self.topbar.set_voice(self.window.voice_input.isChecked(), state)

    def _save_voice(self):
        input_on = self.window.voice_input.isChecked()
        output_on = self.window.voice_output.isChecked()
        if not input_on and self._recorder:
            self._recorder.cancel()
            self._recorder = None
            self._record_timer.stop()
            self._voice_state("idle")
        if not output_on:
            self._speaker.stop()
        updates = {"SUPERDIVE_VOICE_INPUT": str(int(input_on)), "SUPERDIVE_VOICE_OUTPUT": str(int(output_on))}
        try:
            update_dotenv(self.env_path, updates)
        except OSError as exc:
            self._inform("语音设置保存失败", str(exc), error=True)
        os.environ.update(updates)
        self._voice_state(self.window.voice_state)

    def toggle_voice(self, source):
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

    def _poll_mic(self):
        if self._recorder and (self._recorder.overflowed or self._recorder.duration >= MAX_RECORD_SECONDS):
            self._stop_mic()

    def _stop_mic(self):
        self._record_timer.stop()
        recorder, self._recorder = self._recorder, None
        try:
            wav = recorder.stop()
        except VoiceError as exc:
            self._voice_state("idle")
            self._inform("无法录音", str(exc), error=True)
            return
        self._voice_state("recognizing")
        threading.Thread(target=self._transcribe, args=(wav,), daemon=True, name="superdive-asr").start()

    def _transcribe(self, wav):
        cfg = RealtimeConfig.from_env()
        try:
            text = transcribe_wav(wav, api_key=cfg.api_key or env_text("DASHSCOPE_API_KEY"),
                                  workspace=cfg.workspace, region=cfg.region)
        except Exception as exc:
            self.voice_ready.emit("", str(exc))
        else:
            self.voice_ready.emit(text, "")

    def _transcribed(self, text, error):
        if self._closing:
            return
        self._voice_state("idle")
        if error:
            self._inform("语音识别失败", error, error=True)
            return
        editor = self.window.editor
        editor.moveCursor(QTextCursor.MoveOperation.End)
        editor.insertPlainText((" " if editor.toPlainText() else "") + text)
        if self._voice_source == "bar":
            self.topbar.summon()
        else:
            editor.setFocus()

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
