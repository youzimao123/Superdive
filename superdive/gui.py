"""Superdive desktop GUI — a compact Open Skydive-inspired interface built with Tkinter."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

from . import __version__
from .actions import ActionError, WindowsExecutor, scale_point
from .capture import ScreenSampler, enable_dpi_awareness
from .config import load_dotenv, update_dotenv
from .desktop import HotkeyListener, SingleInstance, TrayIcon
from .loop import LoopResult, run_task
from .overlay import ObservationOverlay
from .planner import MockPlanner, OpenAICompatiblePlanner
from .realtime import DEFAULT_REALTIME_MODEL, DEFAULT_REALTIME_REGION, QwenRealtimePlanner
from .safety import KillSwitch
from .voice import (
    MAX_RECORD_SECONDS,
    MicrophoneRecorder,
    VoiceError,
    WindowsSpeaker,
    env_flag,
    transcribe_wav,
)

BG = "#F4F6FB"
CARD = "#FFFFFF"
TEXT = "#0F172A"
MUTED = "#64748B"
LINE = "#E2E8F0"
PRIMARY = "#2563EB"
PRIMARY_DARK = "#1D4ED8"
GREEN = "#16A34A"
AMBER = "#D97706"
PURPLE = "#7C3AED"
RED = "#DC2626"
DARK = "#0F172A"

PLACEHOLDER = "例如：打开记事本，输入 hello"
MAX_STEPS = 60
MAX_SECONDS = 900.0
SAMPLE_WIDTH = 1920
SAMPLE_JPEG_QUALITY = 78


def _make_hero(width: int = 430, height: int = 840) -> Image.Image:
    """A generated deep-ocean dive-style gradient artwork, no external assets needed."""

    gradient = Image.linear_gradient("L").resize((width, height))
    image = ImageOps.colorize(gradient, black="#07132F", white="#0E7490").convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Soft glow behind the rings.
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((120, 150, 430, 460), fill=(56, 189, 248, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    overlay = Image.alpha_composite(overlay, glow)
    draw = ImageDraw.Draw(overlay)
    cx, cy = 300, 310
    for i, radius in enumerate((360, 295, 230, 165, 105)):
        alpha = max(22, 90 - i * 13)
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(186, 230, 253, alpha), width=2)
    # A few stars / bubbles.
    for x, y, r, a in [(60, 110, 2, 120), (95, 235, 1, 90), (150, 80, 1, 80), (365, 120, 2, 110),
                        (390, 470, 2, 90), (70, 540, 1, 80), (180, 470, 1, 60), (245, 590, 2, 70)]:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(224, 242, 254, a))
    # Sweeping wave lines at the bottom.
    for k, base_y in enumerate((690, 726, 765, 804)):
        pts = []
        for x in range(0, width + 1, 8):
            yy = base_y + int(18 * __import__("math").sin((x / 70.0) + k * 1.3))
            pts.append((x, yy))
        draw.line(pts, fill=(186, 230, 253, 30 + k * 8), width=2)
    return Image.alpha_composite(image, overlay).convert("RGB")


def _make_icon(size: int = 64) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, size - 2, size - 2), radius=int(size * 0.24), fill=(37, 99, 235, 255))
    scale = size / 64.0
    points = [((x * scale), (y * scale)) for x, y in [(16, 25), (32, 41), (48, 25), (48, 34), (32, 50), (16, 34)]]
    draw.polygon(points, fill=(255, 255, 255, 255))
    return image


def _shorten(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _action_summary(action: Any) -> str:
    if not isinstance(action, dict):
        return "?"
    name = str(action.get("action", "?"))
    if name in ("click", "double_click", "move"):
        return "%s (%s, %s)" % (name, action.get("x"), action.get("y"))
    if name == "type":
        return "type %d chars" % len(str(action.get("text", "")))
    if name == "key":
        return "key " + "+".join(str(k) for k in action.get("keys", []))
    if name == "scroll":
        return "scroll %s" % action.get("amount")
    if name == "drag":
        return "drag (%s,%s)->(%s,%s)" % (action.get("from_x"), action.get("from_y"),
                                          action.get("to_x"), action.get("to_y"))
    if name == "wait":
        return "wait %ss" % action.get("seconds")
    if name == "done":
        return "done: %s" % _shorten(action.get("summary", ""), 60)
    return name


class SuperdiveApp:
    def __init__(self, root: tk.Tk, instance: SingleInstance | None = None) -> None:
        self.root = root
        self.instance = instance
        self.app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
        self.env_path = self.app_dir / ".env"
        load_dotenv(self.env_path)
        self.family = self._pick_font()

        self.planner_mode = tk.StringVar(value=self._default_planner())
        self.preview_only = tk.BooleanVar(value=False)
        self.voice_input_enabled = tk.BooleanVar(value=env_flag("SUPERDIVE_VOICE_INPUT"))
        self.voice_output_enabled = tk.BooleanVar(value=env_flag("SUPERDIVE_VOICE_OUTPUT"))
        self.run_button_text = tk.StringVar(value="开始预览（只看不动）")
        self.model_title = tk.StringVar(value="")
        self.model_sub = tk.StringVar(value="")
        self.footer_text = tk.StringVar(
            value="连按两次 Esc 急停  ·  最多 %d 步 / %.0f 分钟  ·  日志在 runs/  ·  先预览再执行"
            % (MAX_STEPS, MAX_SECONDS / 60)
        )
        self._q: queue.Queue = queue.Queue()
        self.session_active = False
        self._starting_session = False
        self.stop_event: threading.Event | None = None
        self.kill_switch: KillSwitch | None = None
        self.sampler: ScreenSampler | None = None
        self._pending_after: str | None = None
        self.topbar: TopBar | None = None
        self.overlay: ObservationOverlay | None = None
        self.hotkey: HotkeyListener | None = None
        self.tray: TrayIcon | None = None
        self.consent_path = self.app_dir / "consent.json"
        self.control_consent = self._load_control_consent()
        self._main_was_visible = True
        self._last_step_summary = ""
        self._last_task = ""
        self.current_log: Path | None = None
        self.last_result: LoopResult | None = None
        self._voice_recorder: MicrophoneRecorder | None = None
        self._voice_recording = False
        self._voice_busy = False
        self._voice_source = "main"
        self._voice_poll_after: str | None = None
        self._voice_state = "idle"
        self._voice_speaker = WindowsSpeaker()

        self._configure_root()
        self._build_ui()
        self._refresh_model_status()
        self._on_mode_toggle()
        self._set_voice_state("idle")
        self.topbar = TopBar(self)
        self.topbar.refresh_mode()
        self.topbar.refresh_voice_controls()
        self.overlay = ObservationOverlay(self.root, self.family)
        self.hotkey = HotkeyListener(lambda: self._q.put(("hotkey", None)))
        self.hotkey.start()
        self.tray = TrayIcon(
            _make_icon(64), "Superdive — Skydive 风格桌面助手",
            on_open=lambda: self._q.put(("tray", "open")),
            on_summon=lambda: self._q.put(("tray", "summon")),
            on_reset_consent=lambda: self._q.put(("tray", "reset_consent")),
            on_quit=lambda: self._q.put(("tray", "quit")),
            hotkey_label=self.hotkey.label,
        )
        self.tray.start()
        if self.instance is not None:
            self.instance.start_summon_watcher(lambda: self._q.put(("instance", None)))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(80, self._poll_events)

    # ------------------------------------------------------------------ setup
    def _pick_font(self) -> str:
        available = set(tkfont.families(self.root))
        for name in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", "Arial"):
            if name in available:
                return name
        return "TkDefaultFont"

    def _f(self, size: int, weight: str = "normal") -> tuple[str, int, str]:
        return (self.family, -abs(int(size)), weight)

    def _default_planner(self) -> str:
        saved = os.environ.get("SUPERDIVE_PLANNER", "").strip().lower()
        if saved in ("mock", "openai", "qwen_realtime"):
            return saved
        if (os.environ.get("SUPERDIVE_REALTIME_API_KEY", "").strip()
                and os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", "").strip()):
            return "qwen_realtime"
        if os.environ.get("SUPERDIVE_API_KEY", "").strip() and os.environ.get("SUPERDIVE_MODEL", "").strip():
            return "openai"
        return "mock"

    def _configure_root(self) -> None:
        width, height = 1180, 840
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 20)
        self.root.title("Superdive")
        self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        try:
            self._icon_photo = ImageTk.PhotoImage(_make_icon(64))
            self.root.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.root.grid_columnconfigure(0, weight=0)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)

        # Left hero artwork.
        hero = tk.Canvas(self.root, width=430, height=840, bd=0, highlightthickness=0, bg="#07132F")
        hero.grid(row=0, column=0, sticky="nsew")
        self._hero_photo = ImageTk.PhotoImage(_make_hero(430, 840))
        hero.create_image(0, 0, anchor="nw", image=self._hero_photo)
        hero.create_text(36, 42, text="●  SUPERDIVE  /  M1 SHELL", anchor="nw", fill="#BAE6FD", font=self._f(12, "bold"))
        hero.create_text(36, 558, text="看见屏幕，", anchor="nw", fill="#FFFFFF", font=self._f(38, "bold"))
        hero.create_text(36, 624, text="替你动手。", anchor="nw", fill="#FFFFFF", font=self._f(38, "bold"))
        hero.create_text(36, 752, text="Windows · 2 fps 看屏 · 授权一次，直接动手", anchor="nw",
                         fill="#E0F2FE", font=self._f(12))
        hero.create_text(36, 806, text="SUPERDIVE  /  DESKTOP AGENT", anchor="sw", fill="#7DD3FC",
                         font=self._f(10, "bold"))

        right = tk.Frame(self.root, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(38, 40), pady=(26, 16))

        tk.Label(right, text="今天想让它替你做什么？", bg=BG, fg=TEXT, font=self._f(26, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(right, text="告诉 Superdive 你的任务。一次性授权后会直接动手；想先看建议，可勾选「只预览，不操作」。",
                 bg=BG, fg=MUTED, font=self._f(13), anchor="w").pack(fill="x", pady=(4, 0))

        # Model status card.
        model_card = tk.Frame(right, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        model_card.pack(fill="x", pady=(16, 14))
        inner = tk.Frame(model_card, bg=CARD)
        inner.pack(fill="x", padx=18, pady=12)
        self.model_dot = tk.Canvas(inner, width=14, height=14, bg=CARD, highlightthickness=0)
        self.model_dot.pack(side="left", padx=(0, 10))
        labels = tk.Frame(inner, bg=CARD)
        labels.pack(side="left", fill="x", expand=True)
        tk.Label(labels, textvariable=self.model_title, bg=CARD, fg=TEXT, font=self._f(15, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(labels, textvariable=self.model_sub, bg=CARD, fg=MUTED, font=self._f(11),
                 anchor="w").pack(fill="x", pady=(2, 0))
        self.settings_button = tk.Button(inner, text="模型设置", command=self.open_settings, bg="#EEF2FF",
                                         fg=PRIMARY_DARK, activebackground="#E0E7FF", activeforeground=PRIMARY_DARK,
                                         relief="flat", bd=0, padx=14, pady=6, cursor="hand2",
                                         font=self._f(12, "bold"))
        self.settings_button.pack(side="right")

        # Task input card.
        task_head = tk.Frame(right, bg=BG)
        task_head.pack(fill="x")
        tk.Label(task_head, text="任务", bg=BG, fg=TEXT, font=self._f(15, "bold"), anchor="w").pack(side="left")
        self.voice_btn = tk.Button(
            task_head, text="语音输入", command=self.toggle_voice_input, bg=BG, fg=PRIMARY,
            activebackground=BG, activeforeground=PRIMARY_DARK, relief="flat", bd=0, highlightthickness=0,
            cursor="hand2", font=self._f(11, "bold"),
        )
        task_card = tk.Frame(right, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        task_card.pack(fill="x", pady=(6, 0))
        self.task_text = tk.Text(task_card, height=4, wrap="word", bg=CARD, fg=TEXT, relief="flat", bd=0,
                                 highlightthickness=0, font=self._f(15), insertbackground=PRIMARY, padx=14, pady=10,
                                 spacing1=4, spacing3=4)
        self.task_text.pack(fill="x", padx=2, pady=2)
        self._placeholder_on = True
        self._put_placeholder()
        self.task_text.bind("<FocusOut>", self._task_focus_out)
        self.task_text.bind("<Key>", self._task_key)

        # Preview / live toggle card.
        mode_card = tk.Frame(right, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        mode_card.pack(fill="x", pady=(12, 0))
        self.mode_check = tk.Checkbutton(mode_card, text="只预览，不操作", variable=self.preview_only,
                                         command=self._on_mode_toggle, bg=CARD, fg=TEXT, activebackground=CARD,
                                         activeforeground=TEXT, selectcolor=CARD, highlightthickness=0, bd=0,
                                         font=self._f(15, "bold"), anchor="w", cursor="hand2")
        self.mode_check.pack(anchor="w", padx=14, pady=(10, 0))
        self.mode_desc = tk.Label(mode_card, bg=CARD, fg=MUTED, font=self._f(11), justify="left", anchor="w",
                                  wraplength=620)
        self.mode_desc.pack(fill="x", padx=16, pady=(2, 10))
        voice_row = tk.Frame(mode_card, bg=CARD)
        voice_row.pack(fill="x", padx=14, pady=(0, 8))
        for text, variable in (
            ("语音输入", self.voice_input_enabled),
            ("语音播报结果", self.voice_output_enabled),
        ):
            tk.Checkbutton(
                voice_row, text=text, variable=variable, command=self._on_voice_toggle, bg=CARD, fg=TEXT,
                activebackground=CARD, activeforeground=TEXT, selectcolor=CARD, highlightthickness=0, bd=0,
                font=self._f(12, "bold"), anchor="w", cursor="hand2",
            ).pack(side="left", padx=(0, 14))
        tk.Label(voice_row, text="默认关闭；语音只在你点击时录，转成文字确认后再开始", bg=CARD, fg=MUTED,
                 font=self._f(10), anchor="w").pack(side="left")

        # Primary action button.
        self.run_button = tk.Button(right, textvariable=self.run_button_text, command=self.on_run, bg=PRIMARY,
                                    fg="#FFFFFF", activebackground=PRIMARY_DARK, activeforeground="#FFFFFF",
                                    disabledforeground="#DBEAFE", relief="flat", bd=0, highlightthickness=0,
                                    font=self._f(18, "bold"), cursor="hand2", pady=11)
        self.run_button.pack(fill="x", pady=(14, 14))
        self.run_button.bind("<Enter>", self._button_hover_on)
        self.run_button.bind("<Leave>", self._button_hover_off)

        # Log header.
        log_head = tk.Frame(right, bg=BG)
        log_head.pack(fill="x")
        tk.Label(log_head, text="运行记录", bg=BG, fg=TEXT, font=self._f(13, "bold")).pack(side="left")
        tk.Button(log_head, text="打开日志文件夹", command=self._open_logs, bg=BG, fg=PRIMARY, activebackground=BG,
                  activeforeground=PRIMARY_DARK, relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                  font=self._f(11)).pack(side="right")
        tk.Button(log_head, text="收起主窗口", command=self.hide_main_window, bg=BG, fg=PRIMARY, activebackground=BG,
                  activeforeground=PRIMARY_DARK, relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                  font=self._f(11)).pack(side="right", padx=(0, 12))
        log_card = tk.Frame(right, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        log_card.pack(fill="both", expand=True, pady=(6, 0))
        self.log_text = tk.Text(log_card, height=6, wrap="word", bg=CARD, fg="#475569", relief="flat", bd=0,
                                highlightthickness=0, font=self._f(12), padx=14, pady=10, spacing1=2, spacing3=2)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")
        self._append_output("就绪。输入任务后按回车或点「开始执行」。\n")

        tk.Label(right, textvariable=self.footer_text, bg=BG, fg="#94A3B8", font=self._f(10), anchor="w").pack(
            fill="x", pady=(8, 0))

    # ------------------------------------------------------------- task text
    def _put_placeholder(self) -> None:
        self.task_text.delete("1.0", "end")
        self.task_text.insert("1.0", PLACEHOLDER, ("placeholder",))
        self.task_text.tag_configure("placeholder", foreground="#94A3B8")
        self._placeholder_on = True

    def _task_key(self, event=None):
        if self._placeholder_on:
            modifier_keys = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Win_L", "Win_R"}
            if event is None or event.keysym not in modifier_keys:
                self.task_text.delete("1.0", "end")
                self._placeholder_on = False
        return None

    def _task_focus_out(self, _event=None) -> None:
        if not self.task_text.get("1.0", "end-1c").strip():
            self._put_placeholder()

    def _task_value(self) -> str:
        if self._placeholder_on:
            return ""
        return self.task_text.get("1.0", "end-1c").strip()

    # ------------------------------------------------------------------ voice
    def _set_voice_state(self, state: str) -> None:
        self._voice_state = state
        if self.voice_input_enabled.get():
            if not self.voice_btn.winfo_manager():
                self.voice_btn.pack(side="right")
            labels = {"idle": "语音输入", "recording": "停止说话 ●", "recognizing": "识别中…"}
            self.voice_btn.configure(
                text=labels.get(state, "语音输入"), fg=RED if state == "recording" else PRIMARY,
                state="disabled" if state == "recognizing" else "normal",
            )
        elif self.voice_btn.winfo_manager():
            self.voice_btn.pack_forget()
        if self.topbar is not None:
            self.topbar.refresh_voice_controls()

    def _on_voice_toggle(self) -> None:
        input_on = bool(self.voice_input_enabled.get())
        output_on = bool(self.voice_output_enabled.get())
        if not input_on and self._voice_recording:
            self._cancel_voice_recording()
            self._set_voice_state("idle")
        if not output_on:
            self._voice_speaker.stop()
        values = {
            "SUPERDIVE_VOICE_INPUT": "1" if input_on else "0",
            "SUPERDIVE_VOICE_OUTPUT": "1" if output_on else "0",
        }
        try:
            update_dotenv(self.env_path, values)
        except OSError as exc:
            self._append_output("语音设置保存失败：%s\n" % exc)
        os.environ.update(values)
        self._set_voice_state(self._voice_state if input_on else "idle")

    def _set_task_text(self, text: str) -> None:
        self.task_text.delete("1.0", "end")
        self._placeholder_on = False
        self.task_text.insert("1.0", text)
        if self.root.winfo_viewable():
            self.task_text.focus_set()
            self.task_text.mark_set("insert", "end")
            self.task_text.see("insert")

    def toggle_voice_input(self) -> None:
        if not self.voice_input_enabled.get():
            return
        if self._voice_recording:
            self.stop_voice_input()
            return
        if self._voice_busy:
            self._append_output("正在识别语音，请稍候…\n")
            return
        if self.session_active or self._starting_session:
            self._append_output("任务运行中不能录语音；任务结束后再试。\n")
            return
        api_key = (os.environ.get("SUPERDIVE_REALTIME_API_KEY", "").strip()
                   or os.environ.get("DASHSCOPE_API_KEY", "").strip())
        if not api_key:
            messagebox.showwarning(
                "语音输入尚未配置",
                "语音识别使用百炼 API Key。\n请先在「模型设置」→「千问实时音视频」填写并保存 API Key。",
                parent=self.root if self.root.winfo_viewable() else None,
            )
            return
        recorder = MicrophoneRecorder(samplerate=16000, max_seconds=MAX_RECORD_SECONDS)
        try:
            recorder.start()
        except VoiceError as exc:
            self._append_output("语音输入启动失败：%s\n" % exc)
            self._set_voice_state("idle")
            return
        self._voice_recorder = recorder
        self._voice_source = "main" if self.root.winfo_viewable() else "topbar"
        self._voice_recording = True
        self._set_voice_state("recording")
        self._append_output("开始录音…再点一次「停止说话」结束（最多 %.0f 秒）\n" % MAX_RECORD_SECONDS)
        self._voice_poll_after = self.root.after(100, self._poll_voice_recording)

    def _poll_voice_recording(self) -> None:
        self._voice_poll_after = None
        if not self._voice_recording or self._voice_recorder is None:
            return
        if self._voice_recorder.overflowed or self._voice_recorder.duration >= MAX_RECORD_SECONDS + 0.2:
            self._append_output("录音达到 %.0f 秒上限，自动结束。\n" % MAX_RECORD_SECONDS)
            self.stop_voice_input()
            return
        self._voice_poll_after = self.root.after(100, self._poll_voice_recording)

    def _cancel_voice_recording(self) -> None:
        self._voice_recording = False
        if self._voice_poll_after is not None:
            try:
                self.root.after_cancel(self._voice_poll_after)
            except tk.TclError:
                pass
            self._voice_poll_after = None
        recorder, self._voice_recorder = self._voice_recorder, None
        if recorder is not None:
            recorder.cancel()

    def stop_voice_input(self) -> None:
        if not self._voice_recording:
            return
        self._voice_recording = False
        if self._voice_poll_after is not None:
            try:
                self.root.after_cancel(self._voice_poll_after)
            except tk.TclError:
                pass
            self._voice_poll_after = None
        recorder, self._voice_recorder = self._voice_recorder, None
        try:
            wav = recorder.stop() if recorder is not None else b""
        except VoiceError as exc:
            self._append_output("录音失败：%s\n" % exc)
            self._set_voice_state("idle")
            return
        self._voice_busy = True
        self._set_voice_state("recognizing")
        self._append_output("正在识别语音…\n")
        threading.Thread(target=self._voice_worker, args=(wav,), daemon=True, name="superdive-voice").start()

    def _voice_worker(self, wav: bytes) -> None:
        try:
            text = transcribe_wav(
                wav,
                api_key=(os.environ.get("SUPERDIVE_REALTIME_API_KEY", "").strip()
                         or os.environ.get("DASHSCOPE_API_KEY", "").strip()),
                workspace=os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", "").strip(),
                region=os.environ.get("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION).strip() or DEFAULT_REALTIME_REGION,
                timeout=60.0,
            )
            self._q.put(("voice", ("ok", text)))
        except Exception as exc:
            self._q.put(("voice", ("error", str(exc))))

    def _finish_voice_result(self, status: str, payload: str) -> None:
        self._voice_busy = False
        self._set_voice_state("idle")
        if status != "ok":
            self._append_output("语音识别失败：%s\n" % payload)
            return
        text = str(payload).strip()
        if not text:
            self._append_output("没有识别到语音内容，请再试一次。\n")
            return
        if self._voice_source == "main":
            existing = self._task_value()
        else:
            existing = self.topbar._task_text() if self.topbar is not None else self._task_value()
        combined = (existing + " " + text).strip() if existing else text
        self._set_task_text(combined)
        if self.topbar is not None:
            self.topbar.entry_var.set(combined)
            self.topbar.entry.icursor("end")
            self.topbar._sync_placeholder()
            if self._voice_source == "topbar":
                self.topbar.show_idle(focus=True)
        self._append_output("语音识别：%s\n确认文字后按回车开始（还可先编辑）。\n" % text)

    def _speak_result(self, result: LoopResult) -> None:
        if not self.voice_output_enabled.get():
            return
        if result.status == "done":
            text = "完成：" + result.message
        elif result.status == "preview":
            text = "预览：" + (self._last_step_summary or "已给出下一步")
        elif result.status == "stopped":
            text = "已停止"
        else:
            text = "任务未完成：" + _shorten(result.message, 80)
        try:
            self._voice_speaker.speak(text[:300])
        except Exception:
            pass

    # ------------------------------------------------------------ model state
    def _refresh_model_status(self) -> None:
        self.model_dot.delete("all")
        if self.planner_mode.get() == "mock":
            self.model_dot.create_oval(2, 2, 12, 12, fill=PURPLE, outline="")
            self.model_title.set("离线演示模型（mock）")
            self.model_sub.set("不联网、不计费；点右侧「模型设置」可接真实的视觉模型")
        elif self.planner_mode.get() == "qwen_realtime":
            model = os.environ.get("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL).strip() or DEFAULT_REALTIME_MODEL
            key = os.environ.get("SUPERDIVE_REALTIME_API_KEY", "").strip()
            workspace = os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", "").strip()
            region = os.environ.get("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION).strip() or DEFAULT_REALTIME_REGION
            if model and key:
                self.model_dot.create_oval(2, 2, 12, 12, fill=GREEN, outline="")
                self.model_title.set("%s  ✓ 已配置" % model)
                self.model_sub.set("千问实时 WebSocket · 业务空间 %s · %s · 文字/屏幕帧/工具调用（无麦克风）" % (
                    workspace or "未填（共享网关）", region))
            else:
                self.model_dot.create_oval(2, 2, 12, 12, fill=AMBER, outline="")
                self.model_title.set("千问实时模型尚未配置")
                self.model_sub.set("点「模型设置」→ 千问实时音视频，填写百炼 API Key、业务空间 ID 和地域")
        else:
            model = os.environ.get("SUPERDIVE_MODEL", "").strip()
            key = os.environ.get("SUPERDIVE_API_KEY", "").strip()
            base = os.environ.get("SUPERDIVE_BASE_URL", "").strip()
            if model and key:
                self.model_dot.create_oval(2, 2, 12, 12, fill=GREEN, outline="")
                self.model_title.set("%s  ✓ 已配置" % model)
                self.model_sub.set("OpenAI 兼容视觉模型 · %s" % (base or "https://api.openai.com/v1"))
            else:
                self.model_dot.create_oval(2, 2, 12, 12, fill=AMBER, outline="")
                self.model_title.set("真实模型尚未配置")
                self.model_sub.set("点「模型设置」填写 Base URL、模型名和 API Key，或切回离线演示")
        if self.topbar is not None:
            self.topbar.refresh_mode()

    def _on_mode_toggle(self) -> None:
        preview = self.preview_only.get()
        if preview:
            self.run_button_text.set("开始预览（只看不动）")
            self.mode_desc.config(text="已勾选：只让模型给出下一步建议，不会移动鼠标或敲键盘。推荐第一次先用这个。")
            if not self.session_active:
                self.run_button.configure(bg=PRIMARY, activebackground=PRIMARY_DARK)
        else:
            self.run_button_text.set("开始执行")
            self.mode_desc.config(text="未勾选：一次性授权后，Superdive 会直接看屏并操作鼠标键盘。运行中连按两次 Esc 急停；可在「⋯」菜单重置授权。")
            if not self.session_active:
                self.run_button.configure(bg=RED, activebackground="#B91C1C")
        if self.topbar is not None:
            self.topbar.refresh_mode()

    def _button_hover_on(self, _event=None) -> None:
        if self.session_active:
            return
        self.run_button.configure(bg=PRIMARY_DARK if self.preview_only.get() else "#B91C1C")

    def _button_hover_off(self, _event=None) -> None:
        if self.session_active:
            return
        self.run_button.configure(bg=PRIMARY if self.preview_only.get() else RED)

    # -------------------------------------------------------- one-time consent
    def _load_control_consent(self) -> bool:
        try:
            data = json.loads(self.consent_path.read_text(encoding="utf-8"))
            return bool(data.get("control_consent"))
        except Exception:
            return False

    def _save_control_consent(self) -> None:
        try:
            self.consent_path.write_text(
                json.dumps({
                    "control_consent": True,
                    "accepted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "app_version": __version__,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _ensure_control_consent(self, parent: tk.Misc | None = None) -> bool:
        """Show the one-time Skydive-style control permission dialog if needed."""

        if self.control_consent:
            return True
        answer = {"ok": False}
        dlg = tk.Toplevel(self.root)
        dlg.withdraw()
        dlg.title("允许 Superdive 控制这台电脑？")
        dlg.configure(bg="#0B1220")
        dlg.resizable(False, False)
        dlg.transient(parent or self.root)
        dlg.attributes("-topmost", True)
        w, h = 620, 490
        screen_w, screen_h = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        dlg.geometry("%dx%d+%d+%d" % (w, h, max(0, (screen_w - w) // 2), max(0, (screen_h - h) // 2 - 30)))
        body = tk.Frame(dlg, bg="#0B1220")
        body.pack(fill="both", expand=True, padx=30, pady=(24, 20))
        header = tk.Frame(body, bg="#0B1220")
        header.pack(fill="x")
        icon = ImageTk.PhotoImage(_make_icon(44))
        dlg._icon = icon  # type: ignore[attr-defined]
        tk.Label(header, image=icon, bg="#0B1220").pack(side="left", padx=(0, 12))
        tk.Label(header, text="让 Superdive 看屏并动手？", bg="#0B1220", fg="#F8FAFC",
                 font=self._f(20, "bold")).pack(side="left")
        tk.Label(body, text="这是一次性授权，之后开始执行时不会再逐次询问。",
                 bg="#0B1220", fg="#94A3B8", font=self._f(12), anchor="w").pack(fill="x", pady=(8, 16))
        bullets = (
            ("看屏", "读取主屏幕截图（最多 1920 宽，2 fps，只把最新一帧留在内存）。"),
            ("动手", "移动并点击鼠标、打字、按快捷键、从开始菜单启动应用。"),
            ("外发", "任务文本和屏幕截图会发给你配置的模型服务商；运行日志写在本机 runs/。"),
            ("停止", "随时可点红色「停止」或连按两次 Esc；单次默认最多 60 步 / 15 分钟。"),
        )
        for title, desc in bullets:
            row = tk.Frame(body, bg="#0B1220")
            row.pack(fill="x", pady=5)
            tk.Label(row, text=title, bg="#0B1220", fg="#93C5FD", font=self._f(12, "bold"),
                     width=5, anchor="w").pack(side="left")
            tk.Label(row, text=desc, bg="#0B1220", fg="#CBD5E1", font=self._f(12), anchor="w",
                     justify="left", wraplength=470).pack(side="left", fill="x", expand=True)
        tk.Label(body, text="不要让它操作付款、密码、删除、私信等敏感内容。\n"
                            "可以随时从托盘或顶部小框的「⋯」菜单重置这次授权。",
                 bg="#0B1220", fg="#FCA5A5", font=self._f(11), anchor="w", justify="left",
                 wraplength=550).pack(fill="x", pady=(14, 0))
        buttons = tk.Frame(body, bg="#0B1220")
        buttons.pack(fill="x", side="bottom", pady=(16, 0))

        def accept(_event=None) -> None:
            answer["ok"] = True
            dlg.destroy()

        tk.Button(buttons, text="暂不授权", command=dlg.destroy, bg="#1E293B", fg="#E2E8F0",
                  activebackground="#334155", activeforeground="#FFFFFF", relief="flat", bd=0,
                  padx=18, pady=8, cursor="hand2", font=self._f(12)).pack(side="right")
        tk.Button(buttons, text="允许并动手", command=accept, bg=PRIMARY, fg="#FFFFFF",
                  activebackground=PRIMARY_DARK, activeforeground="#FFFFFF", relief="flat", bd=0,
                  padx=22, pady=8, cursor="hand2", font=self._f(12, "bold")).pack(side="right", padx=(0, 10))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
        dlg.deiconify()
        dlg.lift()
        dlg.grab_set()
        dlg.wait_window()
        if answer["ok"]:
            self.control_consent = True
            self._save_control_consent()
            return True
        return False

    def reset_control_consent(self) -> None:
        self.control_consent = False
        try:
            self.consent_path.unlink(missing_ok=True)
        except OSError:
            pass
        if self.session_active and self.stop_event is not None:
            self.stop_event.set()
        parent = self.topbar.win if self.topbar is not None else self.root
        messagebox.showinfo(
            "控制授权已重置",
            "已撤回控制授权。正在运行的任务会尽快停止；\n下次开始真实执行时会再次请求授权。",
            parent=parent,
        )

    # -------------------------------------------------------------- settings
    def open_settings(self) -> None:
        if self.session_active:
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("模型设置 — Superdive")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        w, h = 630, 590
        x = self.root.winfo_rootx() + (1180 - w) // 2
        y = self.root.winfo_rooty() + (840 - h) // 2
        dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
        dlg.grab_set()

        mode = tk.StringVar(value=self.planner_mode.get())
        base = tk.StringVar(value=os.environ.get("SUPERDIVE_BASE_URL", "https://api.openai.com/v1"))
        model = tk.StringVar(value=os.environ.get("SUPERDIVE_MODEL", ""))
        key_value = os.environ.get("SUPERDIVE_API_KEY", "")
        key = tk.StringVar(value=key_value)
        rt_model = tk.StringVar(value=os.environ.get("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL))
        rt_workspace = tk.StringVar(value=os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", ""))
        rt_region = tk.StringVar(value=os.environ.get("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION))
        rt_key = tk.StringVar(value=os.environ.get("SUPERDIVE_REALTIME_API_KEY", ""))

        body = tk.Frame(dlg, bg=BG)
        body.pack(fill="both", expand=True, padx=30, pady=24)
        tk.Label(body, text="模型设置", bg=BG, fg=TEXT, font=self._f(22, "bold"), anchor="w").pack(fill="x")
        tk.Label(body, text="离线演示不需要 Key；Chat 用 OpenAI 兼容视觉接口；实时用千问 Omni Realtime（文字 + 屏幕帧 + 工具调用，无麦克风）。",
                 bg=BG, fg=MUTED, font=self._f(12), anchor="w", justify="left", wraplength=565).pack(fill="x", pady=(4, 12))

        for text, value in (
            ("离线演示（mock）", "mock"),
            ("OpenAI 兼容视觉模型（Chat，带思考兼容）", "openai"),
            ("千问实时音视频（Qwen Realtime，WebSocket）", "qwen_realtime"),
        ):
            rb = tk.Radiobutton(body, text=text, variable=mode, value=value, bg=BG, fg=TEXT, activebackground=BG,
                                selectcolor=BG, highlightthickness=0, anchor="w", font=self._f(13, "bold"))
            rb.pack(fill="x", pady=2)

        def field(parent_misc: tk.Misc, label: str, var: tk.StringVar, secret: bool = False) -> None:
            tk.Label(parent_misc, text=label, bg=BG, fg=TEXT, font=self._f(12, "bold"), anchor="w").pack(
                fill="x", pady=(10, 3))
            entry = tk.Entry(parent_misc, textvariable=var, bg=CARD, fg=TEXT, relief="flat", highlightthickness=1,
                             highlightbackground=LINE, highlightcolor=PRIMARY, font=self._f(13), show="•" if secret else "")
            entry.pack(fill="x", ipady=7)

        openai_box = tk.Frame(body, bg=BG)
        field(openai_box, "Base URL（例如 https://api.openai.com/v1）", base)
        field(openai_box, "模型名（必须支持图片输入，不能填 Realtime 型号）", model)
        field(openai_box, "API Key", key, secret=True)

        realtime_box = tk.Frame(body, bg=BG)
        field(realtime_box, "实时模型名（默认 qwen3.8-omni-flash-realtime）", rt_model)
        field(realtime_box, "百炼业务空间 ID（可选，推荐；不填走共享网关）", rt_workspace)
        field(realtime_box, "地域（cn-beijing 或 ap-southeast-1）", rt_region)
        field(realtime_box, "百炼 API Key（sk-…）", rt_key, secret=True)

        notice = tk.Label(body, text="Key 只保存在本机此项目的 .env 里，不会写入 git 或日志。\n"
                                     "使用真实模型时，任务文本和屏幕截图会发送到你填写的服务商。实时模式全程复用同一个 WebSocket 会话。",
                          bg=BG, fg="#94A3B8", font=self._f(11), justify="left", anchor="w", wraplength=565)
        notice.pack(fill="x", pady=(12, 0))

        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(18, 0))

        def apply_mode() -> None:
            openai_box.pack_forget()
            realtime_box.pack_forget()
            if mode.get() == "openai":
                openai_box.pack(fill="x", before=notice)
            elif mode.get() == "qwen_realtime":
                realtime_box.pack(fill="x", before=notice)

        def save() -> None:
            selected = mode.get()
            updates: dict[str, str] = {}
            if selected == "openai":
                base_value = base.get().strip() or "https://api.openai.com/v1"
                model_value = model.get().strip()
                key_out = key.get().strip()
                if not base_value.startswith(("http://", "https://")):
                    messagebox.showwarning("Base URL 无效", "Base URL 需要以 http:// 或 https:// 开头。", parent=dlg)
                    return
                if not model_value or not key_out:
                    messagebox.showwarning("还缺信息", "真实模型需要模型名和 API Key。\n没有的话可以先选「离线演示（mock）」。", parent=dlg)
                    return
                host = (urlsplit(base_value).hostname or "").lower()
                if host.startswith("console.") or ".console." in host:
                    messagebox.showwarning(
                        "Base URL 不是 API 地址",
                        "这是网页控制台地址，不是模型 API。\n\n"
                        "火山方舟请填：https://ark.cn-beijing.volces.com/api/v3\n"
                        "DeepSeek 官方请填：https://api.deepseek.com\n\n"
                        "模型名要填该平台已开通、支持图片输入的 Chat 模型；Realtime 型号当前不走 Chat Completions。",
                        parent=dlg,
                    )
                    return
                if base_value.rstrip("/").endswith("/chat/completions"):
                    messagebox.showwarning(
                        "Base URL 只要填到基础地址",
                        "不要带 /chat/completions，程序会自动拼接。\n例如：https://ark.cn-beijing.volces.com/api/v3",
                        parent=dlg,
                    )
                    return
                if "realtime" in model_value.lower():
                    messagebox.showwarning(
                        "Realtime 型号当前不支持",
                        "Doubao-Seed-Realtime 等实时音视频模型走 WebSocket 实时协议，不是 Chat Completions；"
                        "当前 Superdive 不能直接调用。\n\n请换成支持图片输入的普通对话/视觉模型。",
                        parent=dlg,
                    )
                    return
                updates = {
                    "SUPERDIVE_PLANNER": "openai",
                    "SUPERDIVE_BASE_URL": base_value,
                    "SUPERDIVE_MODEL": model_value,
                    "SUPERDIVE_API_KEY": key_out,
                }
            elif selected == "qwen_realtime":
                rt_model_value = rt_model.get().strip() or DEFAULT_REALTIME_MODEL
                rt_workspace_value = rt_workspace.get().strip()
                rt_region_value = (rt_region.get().strip() or DEFAULT_REALTIME_REGION).lower()
                rt_key_value = rt_key.get().strip()
                if not rt_key_value:
                    messagebox.showwarning(
                        "还缺实时配置",
                        "Qwen 实时模型需要百炼 API Key。\n\n"
                        "在阿里云百炼控制台创建 API Key 后填到这里。业务空间 ID 推荐填写以获得更稳定的专属网关；不填会走共享网关。",
                        parent=dlg,
                    )
                    return
                if "realtime" not in rt_model_value.lower():
                    messagebox.showwarning(
                        "这不是实时模型",
                        "这个选项走 WebSocket 实时会话，请填写实时模型，例如 qwen3.8-omni-flash-realtime。",
                        parent=dlg,
                    )
                    return
                if rt_region_value not in ("cn-beijing", "ap-southeast-1"):
                    messagebox.showwarning(
                        "地域名不支持",
                        "当前支持华北2（北京）cn-beijing，或新加坡 ap-southeast-1。\n"
                        "Key 必须与所选地域对应。",
                        parent=dlg,
                    )
                    return
                updates = {
                    "SUPERDIVE_PLANNER": "qwen_realtime",
                    "SUPERDIVE_REALTIME_MODEL": rt_model_value,
                    "SUPERDIVE_REALTIME_WORKSPACE": rt_workspace_value,
                    "SUPERDIVE_REALTIME_REGION": rt_region_value,
                    "SUPERDIVE_REALTIME_API_KEY": rt_key_value,
                }
            else:
                updates = {"SUPERDIVE_PLANNER": "mock"}
            try:
                update_dotenv(self.env_path, updates)
            except OSError as exc:
                messagebox.showerror("保存失败", "无法写入 .env：%s" % exc, parent=dlg)
                return
            os.environ.update(updates)
            self.planner_mode.set(selected)
            self._refresh_model_status()
            dlg.destroy()

        tk.Button(buttons, text="取消", command=dlg.destroy, bg="#E2E8F0", fg=TEXT, relief="flat", bd=0,
                  padx=22, pady=8, cursor="hand2", font=self._f(13)).pack(side="right")
        tk.Button(buttons, text="保存", command=save, bg=PRIMARY, fg="#FFFFFF", activebackground=PRIMARY_DARK,
                  activeforeground="#FFFFFF", relief="flat", bd=0, padx=26, pady=8, cursor="hand2",
                  font=self._f(13, "bold")).pack(side="right", padx=(0, 10))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        for radio in body.winfo_children():
            if isinstance(radio, tk.Radiobutton):
                radio.configure(command=apply_mode)
        apply_mode()

    # ------------------------------------------------------------------ runs
    def _make_planner(self, parent: tk.Misc | None = None) -> Any | None:
        if self.planner_mode.get() == "mock":
            return MockPlanner()
        if self.planner_mode.get() == "qwen_realtime":
            api_key = os.environ.get("SUPERDIVE_REALTIME_API_KEY", "").strip()
            workspace = os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", "").strip()
            if not api_key:
                if messagebox.askyesno("还没有配置千问实时模型",
                                       "千问实时模式需要百炼 API Key。\n要打开「模型设置」填写吗？",
                                       parent=parent or self.root):
                    self.show_main_window()
                    self.open_settings()
                return None
            return QwenRealtimePlanner(
                api_key=api_key,
                workspace=workspace,
                model=os.environ.get("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL).strip() or DEFAULT_REALTIME_MODEL,
                region=os.environ.get("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION).strip() or DEFAULT_REALTIME_REGION,
            )
        api_key = os.environ.get("SUPERDIVE_API_KEY", "").strip()
        model = os.environ.get("SUPERDIVE_MODEL", "").strip()
        base = os.environ.get("SUPERDIVE_BASE_URL", "https://api.openai.com/v1").strip() or "https://api.openai.com/v1"
        if not api_key or not model:
            if messagebox.askyesno("还没有配置真实模型", "现在没有可用的模型名或 API Key。\n要打开「模型设置」填写吗？",
                                   parent=parent or self.root):
                self.show_main_window()
                self.open_settings()
            return None
        return OpenAICompatiblePlanner(base_url=base, model=model, api_key=api_key, timeout=60.0)

    def on_run(self) -> None:
        if self.session_active:
            return
        task = self._task_value()
        if not task:
            messagebox.showinfo("还没有任务", "先在任务框里写一句你想让它做的事，例如：打开记事本，输入 hello。",
                                parent=self.root)
            self.task_text.focus_set()
            return
        self.start_task(task, bool(self.preview_only.get()), parent=self.root)

    def start_task_from_bar(self, task: str, preview: bool) -> bool:
        parent = self.topbar.win if self.topbar is not None else self.root
        return self.start_task(task, preview, parent=parent)

    def start_task(self, task: str, preview: bool, *, parent: tk.Misc | None = None) -> bool:
        if self.session_active or self._starting_session:
            return False
        if self._voice_recording or self._voice_busy:
            self._append_output("请先结束语音输入并等待识别完成。\n")
            return False
        self._starting_session = True
        try:
            self._voice_speaker.stop()
            parent = parent or self.root
            planner = self._make_planner(parent)
            if planner is None:
                return False
            if not preview and not self._ensure_control_consent(parent):
                return False
            self._start_session(task, planner, preview)
            return True
        finally:
            self._starting_session = False

    def toggle_preview_from_bar(self) -> None:
        if self.session_active:
            return
        self.preview_only.set(not self.preview_only.get())
        self._on_mode_toggle()

    def show_main_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def hide_main_window(self) -> None:
        try:
            self.root.withdraw()
        except tk.TclError:
            pass

    def _start_session(self, task: str, planner: Any, preview: bool) -> None:
        self._main_was_visible = bool(self.root.winfo_viewable())
        self._last_step_summary = ""
        self._last_task = task
        self.session_active = True
        self.last_result = None
        self.run_button.configure(state="disabled", bg="#93C5FD" if preview else "#FCA5A5", cursor="arrow")
        self.settings_button.configure(state="disabled")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._append_output("任务：%s\n" % task)
        self._append_output("模型：%s  ·  模式：%s\n\n" % (planner.name, "只预览" if preview else "真实执行（会操作鼠标键盘）"))
        run_name = time.strftime("gui-%Y%m%d-%H%M%S") + "-%03d" % (int(time.time() * 1000) % 1000)
        self.current_log = self.app_dir / "runs" / run_name / "steps.jsonl"
        try:
            self.current_log.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.current_log = None
        self.sampler = ScreenSampler(fps=2.0, max_width=SAMPLE_WIDTH, jpeg_quality=SAMPLE_JPEG_QUALITY)
        self.kill_switch = None
        if preview:
            self.stop_event = threading.Event()
        else:
            self.kill_switch = KillSwitch()
            self.kill_switch.start()
            self.stop_event = self.kill_switch.stop_event
        if self.topbar is not None:
            self.topbar.begin_run(planner.name, preview)
        if self.overlay is not None:
            self.overlay.show_for_session()
            self.overlay.raise_overlay()
            if self.topbar is not None:
                self.topbar.win.lift()
        if self._main_was_visible:
            self.root.withdraw()
        # Let Tk repaint and any one-time consent dialog fully disappear before the first frame.
        self._pending_after = self.root.after(700, self._launch_worker, task, planner, preview)

    def _launch_worker(self, task: str, planner: Any, preview: bool) -> None:
        self._pending_after = None
        if not self.session_active or self.sampler is None or self.stop_event is None:
            return
        self.sampler.start()
        worker = threading.Thread(target=self._worker, args=(task, planner, preview), daemon=True, name="superdive-gui-worker")
        worker.start()

    def _worker(self, task: str, planner: Any, preview: bool) -> None:
        try:
            result = run_task(
                task, planner, self.sampler,
                executor=None if preview else WindowsExecutor(),
                dry_run=preview,
                max_steps=MAX_STEPS,
                max_seconds=MAX_SECONDS,
                stop_event=self.stop_event,
                on_step=lambda event: self._q.put(("step", event)),
            )
            self._q.put(("result", result))
        except Exception as exc:  # surface in the UI; never crash the worker thread silently
            self._q.put(("error", exc))
        finally:
            close = getattr(planner, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def stop_session(self) -> None:
        if self.session_active and self.stop_event is not None:
            self.stop_event.set()
            if self.topbar is not None:
                self.topbar.set_status("正在停止…（实时模式会立即取消当前请求）")

    # --------------------------------------------------------------- events
    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "step":
                    self._on_step(payload)
                elif kind == "result":
                    self._finish_session(payload)
                elif kind == "error":
                    self._finish_error(payload)
                elif kind == "voice":
                    status, detail = payload
                    self._finish_voice_result(status, detail)
                elif kind == "hotkey":
                    if self.topbar is not None:
                        self.topbar.summon()
                elif kind == "instance":
                    if self.topbar is not None:
                        self.topbar.summon()
                elif kind == "tray":
                    if payload == "open":
                        self.show_main_window()
                    elif payload == "summon":
                        if self.topbar is not None:
                            self.topbar.summon()
                    elif payload == "reset_consent":
                        self.reset_control_consent()
                    elif payload == "quit":
                        self.quit_app()
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._poll_events)
        except tk.TclError:
            pass

    def _on_step(self, event: dict[str, Any]) -> None:
        step = event.get("step", 0)
        action = event.get("action") or event.get("action_raw")
        error = event.get("error")
        frame = event.get("frame")
        try:
            model_secs = float(event.get("model_seconds") or 0.0)
            step_secs = float(event.get("step_seconds") or 0.0)
        except (TypeError, ValueError):
            model_secs, step_secs = 0.0, 0.0
        if error and event.get("action_raw") is None:
            line = "[%02d] 模型错误：%s" % (step, error)
            self._last_step_summary = "模型错误：" + str(error)
            if self.topbar is not None:
                self.topbar.set_status(_shorten("模型错误：" + str(error), 95))
        else:
            thought = str(action.get("thought", "")) if isinstance(action, dict) else ""
            line = "[%02d] %s  →  %s" % (step, _action_summary(action), event.get("result", ""))
            if thought:
                line += "   （%s）" % _shorten(thought, 70)
            self._last_step_summary = "第 %d 步 · %s · %s" % (
                step, _action_summary(action), thought or event.get("result", ""))
            if self.topbar is not None:
                self.topbar.set_status(_shorten(self._last_step_summary, 100))
        if step_secs > 0:
            line += "   [%.1fs]" % step_secs
            if self._last_step_summary:
                self._last_step_summary += " · %.1fs" % step_secs
        if self.overlay is not None and frame is not None and isinstance(action, dict):
            target = None
            name = action.get("action")
            if name in ("click", "double_click", "move"):
                target = (action.get("x"), action.get("y"))
            elif name == "drag":
                target = (action.get("to_x"), action.get("to_y"))
            elif name == "scroll" and "x" in action and "y" in action:
                target = (action.get("x"), action.get("y"))
            if isinstance(target, tuple) and all(isinstance(v, (int, float)) for v in target):
                try:
                    sx, sy = scale_point(float(target[0]), float(target[1]), frame)
                    self.overlay.show_agent_cursor(sx, sy)
                except (ActionError, TypeError, ValueError):
                    pass
        self._append_output(line + "\n")
        if self.current_log is not None:
            record = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"), "step": step,
                "frame_index": frame.index if frame is not None else None,
                "frame_size": [frame.width, frame.height] if frame is not None else None,
                "screen_size": [frame.screen_width, frame.screen_height] if frame is not None else None,
                "action": event.get("action"), "action_raw": event.get("action_raw"),
                "result": event.get("result", ""), "error": event.get("error"),
                "model_seconds": round(model_secs, 3), "step_seconds": round(step_secs, 3),
                "planner_timing": event.get("planner_timing"),
            }
            try:
                with self.current_log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _cleanup_session(self) -> None:
        if self._pending_after is not None:
            try:
                self.root.after_cancel(self._pending_after)
            except Exception:
                pass
            self._pending_after = None
        if self.sampler is not None:
            try:
                self.sampler.stop()
            except Exception:
                pass
            self.sampler = None
        if self.kill_switch is not None:
            try:
                self.kill_switch.stop()
            except Exception:
                pass
            self.kill_switch = None
        self.session_active = False
        self.stop_event = None
        if self.overlay is not None:
            self.overlay.hide_for_session()
        self.run_button.configure(state="normal", cursor="hand2")
        self.settings_button.configure(state="normal")
        self._on_mode_toggle()
        try:
            if self._main_was_visible:
                self.root.deiconify()
                self.root.lift()
        except tk.TclError:
            pass

    def _finish_session(self, result: LoopResult) -> None:
        self.last_result = result
        self._cleanup_session()
        bar_text = ""
        bar_ok = True
        if result.status == "done":
            self._append_output("\n完成（%d 步，%.1fs）：%s\n" % (result.steps, result.elapsed, result.message))
            bar_text = "完成：%s" % _shorten(result.message, 78)
        elif result.status == "preview":
            self._append_output("\n预览结束：没有执行任何鼠标或键盘动作。\n")
            if result.message and result.message not in ("这是模型建议的下一步；加 --live 才会真正执行。",):
                self._append_output(result.message + "\n")
            bar_text = "仅预览·未执行：%s" % (self._last_step_summary or "未执行任何操作")
        elif result.status == "stopped":
            self._append_output("\n已急停（%d 步）。\n" % result.steps)
            bar_text = "已急停（%d 步）" % result.steps
        elif result.status == "timeout":
            self._append_output("\n超时停止（%d 步）：%s\n" % (result.steps, result.message))
            bar_text = "超时：%s" % _shorten(result.message, 78)
            bar_ok = False
        elif result.status == "max_steps":
            self._append_output("\n达到最大步数（%d 步）。\n" % result.steps)
            bar_text = "达到最大步数（%d 步）" % result.steps
            bar_ok = False
        else:
            self._append_output("\n出错：%s\n" % result.message)
            if "模型调用失败" in result.message:
                self._append_output("请检查模型设置中的 Base URL、模型名和 API Key。\n")
            bar_text = "出错：%s" % _shorten(result.message, 78)
            bar_ok = False
        if self.current_log is not None:
            self._append_output("日志：%s\n" % self.current_log)
        if self.topbar is not None:
            self.topbar.show_result(bar_text or "任务结束", ok=bar_ok, preview=(result.status == "preview"))
        self._speak_result(result)

    def _finish_error(self, exc: Exception) -> None:
        self._cleanup_session()
        message = "运行失败：%s: %s" % (type(exc).__name__, exc)
        self._append_output("\n" + message + "\n")
        if self.topbar is not None:
            self.topbar.show_result(_shorten(message, 80), ok=False)
        if self.voice_output_enabled.get():
            try:
                self._voice_speaker.speak("出错了，请查看界面。")
            except Exception:
                pass

    def _append_output(self, text: str) -> None:
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", text)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except tk.TclError:
            pass

    # -------------------------------------------------------------- misc/exit
    def _open_logs(self) -> None:
        folder = self.app_dir / "runs"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception:
            pass

    def _on_close(self) -> None:
        self.hide_main_window()

    def quit_app(self) -> None:
        parent = self.topbar.win if self.topbar is not None else self.root
        if self.session_active:
            if not messagebox.askokcancel("正在运行", "任务还在运行。停止并退出吗？", parent=parent):
                return
            if self.stop_event is not None:
                self.stop_event.set()
        try:
            if self.sampler is not None:
                self.sampler.stop()
            if self.kill_switch is not None:
                self.kill_switch.stop()
        except Exception:
            pass
        try:
            if self._voice_recording:
                self._cancel_voice_recording()
            self._voice_speaker.stop()
        except Exception:
            pass
        try:
            if self.hotkey is not None:
                self.hotkey.stop()
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            if self.overlay is not None:
                self.overlay.destroy()
        except Exception:
            pass
        try:
            if self.topbar is not None:
                self.topbar.destroy()
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


class TopBar:
    """A persistent, always-on-top command bar shaped like the official Skydive floating pill."""

    WIDTH = 860
    HEIGHT = 58
    PLACEHOLDER = "输入指令，例如：打开 WPS 并新建文档…"

    def __init__(self, app: SuperdiveApp) -> None:
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self._transparent_key = "#FE00FE"
        self._rounded = True
        try:
            self.win.configure(bg=self._transparent_key)
            self.win.attributes("-transparentcolor", self._transparent_key)
        except tk.TclError:
            self._rounded = False
            self.win.configure(bg=DARK)
        screen_w = self.win.winfo_screenwidth()
        self.win.geometry("%dx%d+%d+%d" % (self.WIDTH, self.HEIGHT, max(0, (screen_w - self.WIDTH) // 2), 12))
        self._icon = ImageTk.PhotoImage(_make_icon(26))
        self._placeholder_visible = False
        self._pulse_on = False
        self._pulse_phase = 0
        self._menu: tk.Menu | None = None
        self.canvas = tk.Canvas(
            self.win, width=self.WIDTH, height=self.HEIGHT,
            bg=self._transparent_key if self._rounded else DARK, highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self._draw_pill_background()
        self.container = tk.Frame(self.canvas, bg=DARK)
        self.canvas.create_window(self.WIDTH // 2, self.HEIGHT // 2, window=self.container,
                                  width=self.WIDTH - 24, height=self.HEIGHT - 8)
        self._build_idle()
        self._build_running()
        self._build_result()
        self.win.deiconify()
        self.show_idle(focus=False)
        self.win.lift()

    def _draw_pill_background(self) -> None:
        c = self.canvas
        if not self._rounded:
            c.create_rectangle(0, 0, self.WIDTH, self.HEIGHT, fill=DARK, outline="")
            return
        inset, radius = 2, 27
        x1, y1, x2, y2 = inset, inset + 1, self.WIDTH - inset, self.HEIGHT - inset
        points = [x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
                  x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
                  x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1]
        # Low-key drop shadow plus a thin cool outline; the transparent key hides the corners.
        c.create_polygon([p + (0 if i % 2 == 0 else 2) for i, p in enumerate(points)],
                         smooth=True, splinesteps=28, fill="#020617", outline="")
        c.create_polygon(points, smooth=True, splinesteps=28, fill="#0B1220", outline="#2B3B57", width=1)

    def _flat_button(self, parent: tk.Misc, text: str, command: Any, *, fg: str = "#94A3B8",
                     bg: str = DARK, pad: int = 8, bold: bool = False) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg, activebackground="#1E293B",
            activeforeground="#F8FAFC", relief="flat", bd=0, highlightthickness=0, padx=pad, pady=4,
            cursor="hand2", font=self.app._f(11, "bold" if bold else "normal"),
        )

    def _build_idle(self) -> None:
        frame = tk.Frame(self.container, bg=DARK)
        self.idle_frame = frame
        tk.Label(frame, image=self._icon, bg=DARK).pack(side="left", padx=(4, 8))
        self.mode_btn = tk.Button(
            frame, text="mock · 预览 ▾", command=self.app.toggle_preview_from_bar, bg="#1E293B",
            fg="#CBD5E1", activebackground="#334155", activeforeground="#F8FAFC", relief="flat", bd=0,
            highlightthickness=0, padx=9, pady=4, cursor="hand2", font=self.app._f(11, "bold"),
        )
        self.mode_btn.pack(side="left")
        self._flat_button(frame, "⋯", self._open_menu, pad=6).pack(side="right", padx=(2, 2))
        self._flat_button(frame, "展开", self.app.show_main_window, pad=7).pack(side="right")
        self.go_btn = tk.Button(
            frame, text="开始", command=self._submit, bg=PRIMARY, fg="#FFFFFF", activebackground=PRIMARY_DARK,
            activeforeground="#FFFFFF", relief="flat", bd=0, highlightthickness=0, padx=13, pady=4,
            cursor="hand2", font=self.app._f(11, "bold"),
        )
        self.go_btn.pack(side="right", padx=(0, 4))
        # Created here but packed only while "语音输入" is enabled.
        self.mic_btn = tk.Button(
            frame, text="语音", command=self.app.toggle_voice_input, bg="#1E293B", fg="#CBD5E1",
            activebackground="#334155", activeforeground="#F8FAFC", relief="flat", bd=0,
            highlightthickness=0, padx=8, pady=4, cursor="hand2", font=self.app._f(11, "bold"),
        )
        self.entry_var = tk.StringVar()
        self.entry = tk.Entry(
            frame, textvariable=self.entry_var, bg="#1E293B", fg="#F8FAFC", insertbackground="#F8FAFC",
            relief="flat", bd=0, highlightthickness=0, font=self.app._f(13), width=16,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(8, 6), ipady=5)
        self.entry.bind("<Return>", self._submit)
        # The placeholder is a separate overlay label, never text inside the Entry.
        # Entry content is always the user's actual task (white), so focus quirks cannot
        # leave typed text grey or make _task_text() think the field is still empty.
        self.placeholder_label = tk.Label(
            frame, text=self.PLACEHOLDER, bg="#1E293B", fg="#64748B", anchor="w",
            font=self.app._f(13), cursor="xterm",
        )
        self.placeholder_label.bind("<Button-1>", self._focus_entry)
        self.entry_var.trace_add("write", self._sync_placeholder)
        self._sync_placeholder()

    def _build_running(self) -> None:
        frame = tk.Frame(self.container, bg=DARK)
        self.run_frame = frame
        self.run_dot = tk.Canvas(frame, width=12, height=12, bg=DARK, highlightthickness=0)
        self.run_dot.pack(side="left", padx=(8, 9))
        self._run_oval = self.run_dot.create_oval(2, 2, 10, 10, fill="#22C55E", outline="")
        self.run_title_var = tk.StringVar(value="")
        tk.Label(frame, textvariable=self.run_title_var, bg=DARK, fg="#F8FAFC",
                 font=self.app._f(12, "bold")).pack(side="left")
        self._flat_button(frame, "⋯", self._open_menu, pad=6).pack(side="right", padx=(2, 2))
        self._flat_button(frame, "展开", self.app.show_main_window, pad=7).pack(side="right")
        tk.Button(
            frame, text="停止  Esc×2", command=self.app.stop_session, bg="#EF4444", fg="#FFFFFF",
            activebackground="#DC2626", activeforeground="#FFFFFF", relief="flat", bd=0, highlightthickness=0,
            padx=12, pady=3, cursor="hand2", font=self.app._f(11, "bold"),
        ).pack(side="right", padx=(0, 4))
        self.run_status_var = tk.StringVar(value="正在观察屏幕…")
        tk.Label(frame, textvariable=self.run_status_var, bg=DARK, fg="#94A3B8", anchor="w",
                 font=self.app._f(12)).pack(side="left", fill="x", expand=True, padx=(14, 6))

    def _build_result(self) -> None:
        frame = tk.Frame(self.container, bg=DARK)
        self.result_frame = frame
        self.result_dot = tk.Canvas(frame, width=12, height=12, bg=DARK, highlightthickness=0)
        self.result_dot.pack(side="left", padx=(8, 9))
        self._result_oval = self.result_dot.create_oval(2, 2, 10, 10, fill="#22C55E", outline="")
        self.result_var = tk.StringVar(value="")
        tk.Label(frame, textvariable=self.result_var, bg=DARK, fg="#F8FAFC", anchor="w",
                 font=self.app._f(12)).pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._flat_button(frame, "⋯", self._open_menu, pad=6).pack(side="right", padx=(2, 2))
        self._flat_button(frame, "展开", self.app.show_main_window, pad=7).pack(side="right")
        self.continue_btn = tk.Button(
            frame, text="新任务", command=self._new_task, bg="#1E293B", fg="#E2E8F0", activebackground="#334155",
            activeforeground="#FFFFFF", relief="flat", bd=0, highlightthickness=0, padx=12, pady=4,
            cursor="hand2", font=self.app._f(11, "bold"),
        )
        self.continue_btn.pack(side="right", padx=(0, 4))

    def _open_menu(self) -> None:
        if self._menu is not None:
            try:
                self._menu.destroy()
            except tk.TclError:
                pass
        menu = tk.Menu(
            self.win, tearoff=0, bg="#111C2E", fg="#E2E8F0", activebackground=PRIMARY,
            activeforeground="#FFFFFF", bd=0, activeborderwidth=0, font=self.app._f(11),
        )
        menu.add_command(label="展开主窗口", command=self.app.show_main_window)
        menu.add_command(label="隐藏顶部小框", command=self.hide)
        if self.app.hotkey is not None and self.app.hotkey.label:
            menu.add_command(label="唤起小框   " + self.app.hotkey.label, command=self.summon)
        menu.add_separator()
        menu.add_command(label="重置控制授权…", command=self.app.reset_control_consent)
        menu.add_separator()
        menu.add_command(label="退出 Superdive", command=self.app.quit_app)
        self._menu = menu
        try:
            x = self.win.winfo_rootx() + self.WIDTH - 208
            y = self.win.winfo_rooty() + self.HEIGHT - 4
            menu.tk_popup(x, y)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def hide(self) -> None:
        try:
            self.win.withdraw()
        except tk.TclError:
            pass

    def summon(self) -> None:
        try:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.lift()
        except tk.TclError:
            return
        if not self.app.session_active:
            self.entry_var.set("")
            self.show_idle(focus=True)

    def _pulse_dot(self) -> None:
        if not self._pulse_on:
            return
        try:
            self.run_dot.itemconfigure(self._run_oval, fill="#22C55E" if self._pulse_phase % 2 == 0 else "#14532D")
            self._pulse_phase += 1
            self.win.after(620, self._pulse_dot)
        except tk.TclError:
            pass

    def _show_frame(self, frame: tk.Frame) -> None:
        for candidate in (self.idle_frame, self.run_frame, self.result_frame):
            if candidate is not frame:
                candidate.pack_forget()
        frame.pack(fill="both", expand=True)

    # ----------------------------------------------------------- placeholder
    def _task_text(self) -> str:
        return self.entry_var.get().strip()

    def _focus_entry(self, _event=None) -> str:
        try:
            self.entry.focus_set()
            self.entry.icursor("end")
        except tk.TclError:
            pass
        return "break"

    def _sync_placeholder(self, *_args: Any) -> None:
        if not hasattr(self, "placeholder_label"):
            return
        should_show = not self.entry_var.get().strip()
        try:
            if should_show and not self._placeholder_visible:
                self.placeholder_label.place(in_=self.entry, relx=0.0, rely=0.5, x=6, anchor="w")
                self._placeholder_visible = True
            elif not should_show and self._placeholder_visible:
                self.placeholder_label.place_forget()
                self._placeholder_visible = False
        except tk.TclError:
            pass

    def refresh_voice_controls(self) -> None:
        enabled = bool(self.app.voice_input_enabled.get())
        try:
            if enabled:
                if not self.mic_btn.winfo_manager():
                    self.mic_btn.pack(side="right", padx=(0, 4), before=self.go_btn)
            elif self.mic_btn.winfo_manager():
                self.mic_btn.pack_forget()
            self.set_voice_state(getattr(self.app, "_voice_state", "idle"))
        except tk.TclError:
            pass

    def set_voice_state(self, state: str) -> None:
        try:
            if state == "recording":
                self.mic_btn.configure(text="停止", bg=RED, fg="#FFFFFF", activebackground="#B91C1C",
                                       activeforeground="#FFFFFF", state="normal")
                self.placeholder_label.configure(text="正在听，请说话，再点一次结束…")
            elif state == "recognizing":
                self.mic_btn.configure(text="识别中", bg="#334155", fg="#94A3B8", state="disabled")
                self.placeholder_label.configure(text="正在识别语音…")
            else:
                self.mic_btn.configure(text="语音", bg="#1E293B", fg="#CBD5E1", activebackground="#334155",
                                       activeforeground="#F8FAFC", state="normal")
                self.placeholder_label.configure(text=self.PLACEHOLDER)
        except tk.TclError:
            pass
        self._sync_placeholder()

    def _submit(self, _event=None) -> str:
        if self.app.session_active:
            return "break"
        task = self._task_text()
        if not task:
            self.win.bell()
            self.entry.focus_set()
            return "break"
        self.app.start_task_from_bar(task, bool(self.app.preview_only.get()))
        return "break"

    # --------------------------------------------------------------- states
    def _model_label(self, planner_name: str | None = None) -> str:
        if planner_name is None:
            if self.app.planner_mode.get() == "mock":
                return "mock"
            if self.app.planner_mode.get() == "qwen_realtime":
                model = os.environ.get("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL).strip()
                return _shorten(model or "未配置", 22)
            model = os.environ.get("SUPERDIVE_MODEL", "").strip()
            return _shorten(model or "未配置", 22)
        if planner_name == "mock":
            return "mock"
        if ":" in planner_name:
            planner_name = planner_name.split(":", 1)[1]
        return _shorten(planner_name or "模型", 22)

    def refresh_mode(self) -> None:
        preview = bool(self.app.preview_only.get())
        self.mode_btn.configure(text="%s · %s ▾" % (self._model_label(), "预览" if preview else "执行"))
        if preview:
            self.go_btn.configure(text="预览", bg=PRIMARY, activebackground=PRIMARY_DARK)
        else:
            self.go_btn.configure(text="开始", bg=RED, activebackground="#B91C1C")

    def begin_run(self, planner_name: str, preview: bool) -> None:
        self.run_title_var.set("Superdive · %s · %s" % (self._model_label(planner_name),
                                                       "仅预览" if preview else "执行中"))
        self.run_status_var.set("正在观察屏幕…")
        self._show_frame(self.run_frame)
        self._pulse_on = True
        self._pulse_phase = 0
        self._pulse_dot()
        self.win.lift()

    def set_status(self, text: str) -> None:
        self.run_status_var.set(_shorten(text, 54))

    def show_result(self, text: str, ok: bool = True, preview: bool = False) -> None:
        self._pulse_on = False
        self.result_var.set(_shorten(text, 54))
        self.result_dot.itemconfigure(self._result_oval, fill="#22C55E" if ok else "#F87171")
        if preview:
            self.continue_btn.configure(text="执行任务", command=self._execute_from_preview, bg=PRIMARY,
                                        fg="#FFFFFF", activebackground=PRIMARY_DARK, activeforeground="#FFFFFF")
        else:
            self.continue_btn.configure(text="新任务", command=self._new_task, bg="#1E293B",
                                        fg="#E2E8F0", activebackground="#334155", activeforeground="#FFFFFF")
        self._show_frame(self.result_frame)
        self.win.lift()

    def show_idle(self, focus: bool = False) -> None:
        self._pulse_on = False
        self._show_frame(self.idle_frame)
        self.refresh_mode()
        if focus:
            try:
                self.entry.focus_force()
                self.entry.icursor("end")
            except tk.TclError:
                pass

    def _new_task(self) -> None:
        self.entry_var.set("")
        self.show_idle(focus=True)

    def _execute_from_preview(self) -> None:
        if self.app.session_active:
            return
        task = self.app._last_task
        if not task:
            return
        self.app.preview_only.set(False)
        self.app._on_mode_toggle()
        started = self.app.start_task_from_bar(task, False)
        if not started:
            self.app.preview_only.set(True)
            self.app._on_mode_toggle()

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except tk.TclError:
            pass


def main() -> int:
    enable_dpi_awareness()
    instance = SingleInstance()
    if not instance.acquire():
        # Another Superdive already owns the desktop. We already poked its summon event.
        return 0
    try:
        try:
            root = tk.Tk()
        except Exception as exc:
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, "Superdive 界面启动失败：\n%s" % exc, "Superdive", 0x10)
            except Exception:
                pass
            return 1
        SuperdiveApp(root, instance=instance)
        root.mainloop()
        return 0
    finally:
        instance.close()


if __name__ == "__main__":
    raise SystemExit(main())
