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

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

from . import __version__
from .actions import WindowsExecutor
from .capture import ScreenSampler, enable_dpi_awareness
from .config import load_dotenv, update_dotenv
from .loop import LoopResult, run_task
from .planner import MockPlanner, OpenAICompatiblePlanner
from .safety import KillSwitch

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
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
        self.env_path = self.app_dir / ".env"
        load_dotenv(self.env_path)
        self.family = self._pick_font()

        self.planner_mode = tk.StringVar(value=self._default_planner())
        self.preview_only = tk.BooleanVar(value=True)
        self.run_button_text = tk.StringVar(value="开始预览（只看不动）")
        self.model_title = tk.StringVar(value="")
        self.model_sub = tk.StringVar(value="")
        self.footer_text = tk.StringVar(value="连按两次 Esc 急停  ·  日志保存在 runs/  ·  先预览，确认后再执行")
        self._q: queue.Queue = queue.Queue()
        self.session_active = False
        self.stop_event: threading.Event | None = None
        self.kill_switch: KillSwitch | None = None
        self.sampler: ScreenSampler | None = None
        self.bar: tk.Toplevel | None = None
        self.bar_status: tk.StringVar | None = None
        self.current_log: Path | None = None
        self.last_result: LoopResult | None = None

        self._configure_root()
        self._build_ui()
        self._refresh_model_status()
        self._on_mode_toggle()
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
        hero.create_text(36, 42, text="●  SUPERDIVE  /  MVP 0.1", anchor="nw", fill="#BAE6FD", font=self._f(12, "bold"))
        hero.create_text(36, 558, text="看见屏幕，", anchor="nw", fill="#FFFFFF", font=self._f(38, "bold"))
        hero.create_text(36, 624, text="替你动手。", anchor="nw", fill="#FFFFFF", font=self._f(38, "bold"))
        hero.create_text(36, 752, text="Windows · 2 fps 看屏 · 先预览，再执行", anchor="nw",
                         fill="#E0F2FE", font=self._f(12))
        hero.create_text(36, 806, text="SUPERDIVE  /  DESKTOP AGENT", anchor="sw", fill="#7DD3FC",
                         font=self._f(10, "bold"))

        right = tk.Frame(self.root, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(38, 40), pady=(26, 16))

        tk.Label(right, text="今天想让它替你做什么？", bg=BG, fg=TEXT, font=self._f(26, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(right, text="告诉 Superdive 你的任务。默认只预览下一步；确认模型靠谱后，再放开让它操作。",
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
        tk.Label(right, text="任务", bg=BG, fg=TEXT, font=self._f(15, "bold"), anchor="w").pack(fill="x")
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
        log_card = tk.Frame(right, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        log_card.pack(fill="both", expand=True, pady=(6, 0))
        self.log_text = tk.Text(log_card, height=6, wrap="word", bg=CARD, fg="#475569", relief="flat", bd=0,
                                highlightthickness=0, font=self._f(12), padx=14, pady=10, spacing1=2, spacing3=2)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")
        self._append_output("就绪。输入任务后点上面的按钮。\n")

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

    # ------------------------------------------------------------ model state
    def _refresh_model_status(self) -> None:
        self.model_dot.delete("all")
        if self.planner_mode.get() == "mock":
            self.model_dot.create_oval(2, 2, 12, 12, fill=PURPLE, outline="")
            self.model_title.set("离线演示模型（mock）")
            self.model_sub.set("不联网、不计费；点右侧「模型设置」可接真实的视觉模型")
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

    def _on_mode_toggle(self) -> None:
        preview = self.preview_only.get()
        if preview:
            self.run_button_text.set("开始预览（只看不动）")
            self.mode_desc.config(text="已勾选：只让模型给出下一步建议，不会移动鼠标或敲键盘。推荐第一次先用这个。")
            if not self.session_active:
                self.run_button.configure(bg=PRIMARY, activebackground=PRIMARY_DARK)
        else:
            self.run_button_text.set("允许操作并开始")
            self.mode_desc.config(text="未勾选：开始后 Superdive 会真的移动鼠标、敲键盘。开始前会再确认；连按两次 Esc 可急停。")
            if not self.session_active:
                self.run_button.configure(bg=RED, activebackground="#B91C1C")

    def _button_hover_on(self, _event=None) -> None:
        if self.session_active:
            return
        self.run_button.configure(bg=PRIMARY_DARK if self.preview_only.get() else "#B91C1C")

    def _button_hover_off(self, _event=None) -> None:
        if self.session_active:
            return
        self.run_button.configure(bg=PRIMARY if self.preview_only.get() else RED)

    # -------------------------------------------------------------- settings
    def open_settings(self) -> None:
        if self.session_active:
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("模型设置 — Superdive")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        w, h = 610, 500
        x = self.root.winfo_rootx() + (1180 - w) // 2
        y = self.root.winfo_rooty() + (840 - h) // 2
        dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
        dlg.grab_set()

        mode = tk.StringVar(value=self.planner_mode.get())
        base = tk.StringVar(value=os.environ.get("SUPERDIVE_BASE_URL", "https://api.openai.com/v1"))
        model = tk.StringVar(value=os.environ.get("SUPERDIVE_MODEL", ""))
        key_value = os.environ.get("SUPERDIVE_API_KEY", "")
        key = tk.StringVar(value=key_value)

        body = tk.Frame(dlg, bg=BG)
        body.pack(fill="both", expand=True, padx=30, pady=24)
        tk.Label(body, text="模型设置", bg=BG, fg=TEXT, font=self._f(22, "bold"), anchor="w").pack(fill="x")
        tk.Label(body, text="离线演示不需要 Key；真实模型需要一个支持图片输入的 OpenAI 兼容接口。",
                 bg=BG, fg=MUTED, font=self._f(12), anchor="w").pack(fill="x", pady=(4, 14))

        for text, value in (("离线演示（mock）", "mock"), ("OpenAI 兼容视觉模型", "openai")):
            rb = tk.Radiobutton(body, text=text, variable=mode, value=value, bg=BG, fg=TEXT, activebackground=BG,
                                selectcolor=BG, highlightthickness=0, anchor="w", font=self._f(13, "bold"))
            rb.pack(fill="x", pady=2)

        def field(label: str, var: tk.StringVar, secret: bool = False) -> None:
            tk.Label(body, text=label, bg=BG, fg=TEXT, font=self._f(12, "bold"), anchor="w").pack(
                fill="x", pady=(10, 3))
            entry = tk.Entry(body, textvariable=var, bg=CARD, fg=TEXT, relief="flat", highlightthickness=1,
                             highlightbackground=LINE, highlightcolor=PRIMARY, font=self._f(13), show="•" if secret else "")
            entry.pack(fill="x", ipady=7)

        field("Base URL（例如 https://api.openai.com/v1）", base)
        field("模型名（必须支持图片输入）", model)
        field("API Key", key, secret=True)
        tk.Label(body, text="Key 只保存在本机此项目的 .env 里，不会写入 git 或日志。\n"
                            "但使用真实模型时，任务文本和屏幕截图会发送到你填写的服务商。",
                 bg=BG, fg="#94A3B8", font=self._f(11), justify="left", anchor="w").pack(fill="x", pady=(14, 0))

        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(18, 0))

        def save() -> None:
            selected = mode.get()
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
                try:
                    update_dotenv(self.env_path, {
                        "SUPERDIVE_BASE_URL": base_value,
                        "SUPERDIVE_MODEL": model_value,
                        "SUPERDIVE_API_KEY": key_out,
                    })
                except OSError as exc:
                    messagebox.showerror("保存失败", "无法写入 .env：%s" % exc, parent=dlg)
                    return
                os.environ["SUPERDIVE_BASE_URL"] = base_value
                os.environ["SUPERDIVE_MODEL"] = model_value
                os.environ["SUPERDIVE_API_KEY"] = key_out
            self.planner_mode.set(selected)
            self._refresh_model_status()
            dlg.destroy()

        tk.Button(buttons, text="取消", command=dlg.destroy, bg="#E2E8F0", fg=TEXT, relief="flat", bd=0,
                  padx=22, pady=8, cursor="hand2", font=self._f(13)).pack(side="right")
        tk.Button(buttons, text="保存", command=save, bg=PRIMARY, fg="#FFFFFF", activebackground=PRIMARY_DARK,
                  activeforeground="#FFFFFF", relief="flat", bd=0, padx=26, pady=8, cursor="hand2",
                  font=self._f(13, "bold")).pack(side="right", padx=(0, 10))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    # ------------------------------------------------------------------ runs
    def _make_planner(self) -> Any | None:
        if self.planner_mode.get() == "mock":
            return MockPlanner()
        api_key = os.environ.get("SUPERDIVE_API_KEY", "").strip()
        model = os.environ.get("SUPERDIVE_MODEL", "").strip()
        base = os.environ.get("SUPERDIVE_BASE_URL", "https://api.openai.com/v1").strip() or "https://api.openai.com/v1"
        if not api_key or not model:
            if messagebox.askyesno("还没有配置真实模型", "现在没有可用的模型名或 API Key。\n要打开「模型设置」填写吗？",
                                   parent=self.root):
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
        planner = self._make_planner()
        if planner is None:
            return
        preview = bool(self.preview_only.get())
        if not preview:
            ok = messagebox.askyesno(
                "确认真实操作",
                "接下来 Superdive 会真的移动鼠标并敲键盘，可能点错任何东西。\n\n"
                "• 运行期间请留在电脑前看着它。\n"
                "• 连按两次 Esc 可以急停。\n"
                "• 不要用它操作付款、密码、删除、私信等敏感内容。\n\n"
                "确定要放开操作吗？",
                icon="warning", parent=self.root,
            )
            if not ok:
                return
        self._start_session(task, planner, preview)

    def _start_session(self, task: str, planner: Any, preview: bool) -> None:
        self.session_active = True
        self.last_result = None
        self.run_button.configure(state="disabled", bg="#93C5FD" if preview else "#FCA5A5", cursor="arrow")
        self.settings_button.configure(state="disabled")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._append_output("任务：%s\n" % task)
        self._append_output("模型：%s  ·  模式：%s\n\n" % (planner.name, "只预览" if preview else "真实执行（会操作鼠标键盘）"))
        self.current_log = self.app_dir / "runs" / time.strftime("gui-%Y%m%d-%H%M%S") / "steps.jsonl"
        try:
            self.current_log.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.current_log = None
        self.sampler = ScreenSampler(fps=2.0, max_width=1280, jpeg_quality=70)
        self.sampler.start()
        self.kill_switch = None
        if preview:
            self.stop_event = threading.Event()
        else:
            self.kill_switch = KillSwitch()
            self.kill_switch.start()
            self.stop_event = self.kill_switch.stop_event
        self._show_bar(planner, preview)
        self.root.withdraw()
        worker = threading.Thread(target=self._worker, args=(task, planner, preview), daemon=True, name="superdive-gui-worker")
        worker.start()

    def _worker(self, task: str, planner: Any, preview: bool) -> None:
        try:
            result = run_task(
                task, planner, self.sampler,
                executor=None if preview else WindowsExecutor(),
                dry_run=preview,
                max_steps=12,
                max_seconds=120.0,
                stop_event=self.stop_event,
                on_step=lambda event: self._q.put(("step", event)),
            )
            self._q.put(("result", result))
        except Exception as exc:  # surface in the UI; never crash the worker thread silently
            self._q.put(("error", exc))

    def _show_bar(self, planner: Any, preview: bool) -> None:
        bar = tk.Toplevel(self.root)
        bar.overrideredirect(True)
        bar.attributes("-topmost", True)
        bar.configure(bg=DARK)
        width, height = 860, 86
        screen_w = bar.winfo_screenwidth()
        bar.geometry("%dx%d+%d+%d" % (width, height, max(0, (screen_w - width) // 2), 18))
        self.bar = bar
        self.bar_status = tk.StringVar(value="正在观察屏幕…")
        top = tk.Frame(bar, bg=DARK)
        top.pack(fill="x", padx=20, pady=(12, 0))
        dot = tk.Canvas(top, width=12, height=12, bg=DARK, highlightthickness=0)
        dot.pack(side="left", padx=(0, 9))
        dot.create_oval(2, 2, 10, 10, fill="#22C55E", outline="")
        mode_text = "仅预览" if preview else "执行中"
        tk.Label(top, text="Superdive · 主屏幕 · %s · %s" % (planner.name, mode_text), bg=DARK, fg="#F8FAFC",
                 font=self._f(13, "bold")).pack(side="left")
        stop_btn = tk.Button(top, text="停止  Esc×2", command=self.stop_session, bg="#EF4444", fg="#FFFFFF",
                             activebackground="#DC2626", activeforeground="#FFFFFF", relief="flat", bd=0,
                             padx=12, pady=2, cursor="hand2", font=self._f(11, "bold"))
        stop_btn.pack(side="right")
        tk.Label(bar, textvariable=self.bar_status, bg=DARK, fg="#94A3B8", font=self._f(12), anchor="w").pack(
            fill="x", padx=20, pady=(6, 0))

    def stop_session(self) -> None:
        if self.session_active and self.stop_event is not None:
            self.stop_event.set()
            if self.bar_status is not None:
                self.bar_status.set("正在停止…（等当前模型调用返回）")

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
        if error and event.get("action_raw") is None:
            line = "[%02d] 模型错误：%s" % (step, error)
            if self.bar_status is not None:
                self.bar_status.set(_shorten("模型错误：" + str(error), 95))
        else:
            thought = str(action.get("thought", "")) if isinstance(action, dict) else ""
            line = "[%02d] %s  →  %s" % (step, _action_summary(action), event.get("result", ""))
            if thought:
                line += "   （%s）" % _shorten(thought, 70)
            if self.bar_status is not None:
                self.bar_status.set(_shorten("第 %d 步 · %s · %s" % (step, _action_summary(action),
                                                                    thought or event.get("result", "")), 100))
        self._append_output(line + "\n")
        if self.current_log is not None:
            record = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"), "step": step,
                "frame_index": frame.index if frame is not None else None,
                "frame_size": [frame.width, frame.height] if frame is not None else None,
                "screen_size": [frame.screen_width, frame.screen_height] if frame is not None else None,
                "action": event.get("action"), "action_raw": event.get("action_raw"),
                "result": event.get("result", ""), "error": event.get("error"),
            }
            try:
                with self.current_log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _cleanup_session(self) -> None:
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
        if self.bar is not None:
            try:
                self.bar.destroy()
            except Exception:
                pass
            self.bar = None
            self.bar_status = None
        self.session_active = False
        self.stop_event = None
        self.run_button.configure(state="normal", cursor="hand2")
        self.settings_button.configure(state="normal")
        self._on_mode_toggle()
        try:
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass

    def _finish_session(self, result: LoopResult) -> None:
        self.last_result = result
        self._cleanup_session()
        if result.status == "done":
            self._append_output("\n完成（%d 步，%.1fs）：%s\n" % (result.steps, result.elapsed, result.message))
        elif result.status == "preview":
            self._append_output("\n预览结束：没有执行任何鼠标或键盘动作。\n")
            if result.message and result.message not in ("这是模型建议的下一步；加 --live 才会真正执行。",):
                self._append_output(result.message + "\n")
        elif result.status == "stopped":
            self._append_output("\n已急停（%d 步）。\n" % result.steps)
        elif result.status == "timeout":
            self._append_output("\n超时停止（%d 步）：%s\n" % (result.steps, result.message))
        elif result.status == "max_steps":
            self._append_output("\n达到最大步数（%d 步）。\n" % result.steps)
        else:
            self._append_output("\n出错：%s\n" % result.message)
            if "模型调用失败" in result.message:
                self._append_output("请检查模型设置中的 Base URL、模型名和 API Key。\n")
        if self.current_log is not None:
            self._append_output("日志：%s\n" % self.current_log)

    def _finish_error(self, exc: Exception) -> None:
        self._cleanup_session()
        self._append_output("\n运行失败：%s: %s\n" % (type(exc).__name__, exc))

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
        if self.session_active:
            if not messagebox.askokcancel("正在运行", "任务还在运行。停止并退出吗？", parent=self.root):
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
        self.root.destroy()


def main() -> int:
    enable_dpi_awareness()
    try:
        root = tk.Tk()
    except Exception as exc:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "Superdive 界面启动失败：\n%s" % exc, "Superdive", 0x10)
        except Exception:
            pass
        return 1
    app = SuperdiveApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
