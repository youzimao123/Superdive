"""The floating command bar has separate editing, progress and result states."""

import time
from math import sin

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QShortcut
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu, QStackedWidget, QWidget

from .icons import icon, pixmap
from .style import DARK, WHITE, Elided, button, font, glyph, label, rounded, row, rule, tint


class Pulse(QWidget):
    """A compact status indicator, animated only while a task is active."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(24, 26)
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.update)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#71DEA8"))
        phase = time.monotonic() * 6
        for i in range(4):
            height = 7 + 12 * (sin(phase + i * 1.03) + 1) / 2
            p.drawRoundedRect(QRectF(2 + i * 5.8, (26 - height) / 2, 3.2, height), 1.6, 1.6)


class TopBar(QWidget):
    submit = Signal()
    toggle_preview = Signal()
    voice = Signal()
    stop = Signal()
    revise = Signal()
    approve = Signal()
    resume = Signal()
    open_main = Signal()
    open_settings = Signal()
    reset_consent = Signal()
    quit = Signal()
    execute_preview = Signal()
    new_task = Signal()
    continue_task = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Superdive · 悬浮条")
        self.setFixedSize(min(790, QApplication.primaryScreen().availableSize().width()), 92)
        self.recenter()
        self.preview_result = False
        self.resuming = False
        self._can_resume_now = False
        self._provider = ""
        self.timer = QTimer(self, interval=500)
        self.timer.timeout.connect(self._tick)
        frame = row(self, 5, (36, 16, 30, 16))
        self.mark = glyph("fluke", size=28)
        self.mark.setToolTip("按住拖动悬浮条")
        self.mark.setCursor(Qt.CursorShape.SizeAllCursor)
        frame.addWidget(self.mark)
        frame.addSpacing(7)
        self.pages = QStackedWidget()
        self.pages.setStyleSheet("QStackedWidget { background: transparent; border: 0; }")
        frame.addWidget(self.pages, 1)
        self._make_input()
        self._make_progress()
        self.review_detail = Elided("", 15, "#FFDA9A", 600)
        self.review_detail.setParent(self)
        self.review_detail.setGeometry(44, 22, self.width() - 88, 28)
        self.review_detail.hide()
        self._make_result()
        self.cancel_edit = QShortcut("Esc", self, self.stop.emit)
        self.cancel_edit.setEnabled(False)
        frame.addSpacing(4)
        frame.addWidget(rule(True, "#3A4E69"))
        self.expand_button = button("", self.open_main.emit, "ink", "expand", tip="打开主窗口", size=18, radius=17)
        frame.addWidget(self.expand_button)
        self.more = button("", self._more, "ink", "more", tip="更多操作", size=20, radius=17)
        frame.addWidget(self.more)
        self.set_mode(False)
        self.set_voice(False, "idle")

    def recenter(self):
        rect = QApplication.primaryScreen().availableGeometry()
        self.move(rect.center().x() - self.width() // 2, rect.top() - 4)

    def _make_input(self):
        self.idle = QWidget()
        layout = row(self.idle, 8)
        self.mode = button("执行", self.toggle_preview.emit, "night", "bolt", width=78, height=34, size=16,
                           tip="切换执行或预览", radius=16, pad=3)
        layout.addWidget(self.mode)
        self.pause_label = label("已暂停", 15, "#FFC977", 600)
        self.pause_label.hide()
        layout.addWidget(self.pause_label)
        layout.addSpacing(3)
        self.entry = QLineEdit()
        self.entry.setAccessibleName("悬浮条任务")
        self.entry.setFont(font(16))
        self.entry.setStyleSheet("background:transparent; border:0; color:white; selection-background-color:#397AF2;")
        pal = self.entry.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#A6BCD7"))
        self.entry.setPalette(pal)
        self.entry.setPlaceholderText("想让电脑做什么？")
        self.entry.returnPressed.connect(self.submit.emit)
        layout.addWidget(self.entry, 1)
        self.voice_status = label("", 14, "#D7E6FB")
        layout.addWidget(self.voice_status)
        self.mic = button("", self.voice.emit, "ink", "mic", tip="语音输入", radius=18, size=20)
        layout.addWidget(self.mic)
        self.go = button("", self.submit.emit, "azure", "up", tip="开始执行", radius=19, height=38, size=21)
        layout.addWidget(self.go)
        self.resume_go = button("继续执行", self.submit.emit, "azure", "send", height=36,
                                size=16, radius=17, tip="回车继续，留空则沿用上一步要求")
        self.edit_stop = button("停止", self.stop.emit, "night", "stop", height=36,
                                size=15, radius=17, tip="停止并保留进度  Esc")
        self.resume_go.hide()
        self.edit_stop.hide()
        layout.addWidget(self.resume_go)
        layout.addWidget(self.edit_stop)
        self.pages.addWidget(self.idle)

    def _make_progress(self):
        self.progress = QWidget()
        layout = row(self.progress, 12)
        self.pulse = Pulse()
        layout.addWidget(self.pulse)
        self.phase = label("", 15, WHITE, 600)
        layout.addWidget(self.phase)
        self.elapsed = label("", 14, "#A2BAD7", 500)
        layout.addWidget(self.elapsed)
        layout.addWidget(rule(True, "#3A4E69"))
        self.status = Elided("", 15, "#DBEAFE")
        layout.addWidget(self.status, 1)
        self.approve_button = button("确认本步", self.approve.emit, "azure", "check",
                                     size=16, radius=17, tip="仅允许这一次操作")
        self.approve_button.hide()
        layout.addWidget(self.approve_button)
        self.revise_button = button("改要求", self.revise.emit, "night", "keyboard", size=17,
                                    radius=17, tip="暂停操作，修改要求后继续")
        layout.addWidget(self.revise_button)
        self.stop_button = button("停止   Esc × 2", self.stop.emit, "danger", "stop",
                                  height=36, size=16, radius=17, pad=13)
        layout.addWidget(self.stop_button)
        self.pages.addWidget(self.progress)

    def _make_result(self):
        self.result = QWidget()
        layout = row(self.result, 10)
        self.result_icon = glyph("check", "#7FF2C8", 21)
        self.result_title = label("", 15, WHITE, 600)
        layout.addWidget(self.result_icon)
        layout.addWidget(self.result_title)
        self.summary = Elided("", 15, "#D7E6FB")
        layout.addWidget(self.summary, 1)
        self.change_button = button("改要求", self.continue_task.emit, "night", "keyboard",
                                    size=16, radius=17, tip="保留进度，修改原要求")
        layout.addWidget(self.change_button)
        self.resume_button = button(
            "继续任务", self._resume, "azure", "send", width=104, height=36,
            size=16, radius=17, tip="沿用当前任务的上下文，接着提要求；不开启新任务",
        )
        layout.addWidget(self.resume_button)
        self.continue_button = button("", self._continue, "night", "plus", width=112, height=36,
                                      size=16, radius=17)
        layout.addWidget(self.continue_button)
        self.edit_button = button("", self.edit, "ink", "close", tip="返回编辑", height=32, radius=16)
        layout.addWidget(self.edit_button)
        self.pages.addWidget(self.result)

    def _more(self):
        menu = QMenu(self)
        menu.addAction(icon("monitor"), "打开主窗口", self.open_main.emit)
        settings = menu.addAction(icon("sliders"), "模型设置", self.open_settings.emit)
        settings.setEnabled(self.pages.currentWidget() != self.progress)
        hide = menu.addAction(icon("hide"), "隐藏悬浮条", self.hide)
        hide.setEnabled(self.pages.currentWidget() != self.progress)
        menu.addAction(icon("bar"), "悬浮条回到顶部", self.recenter)
        menu.addSeparator()
        new_task = menu.addAction(icon("plus"), "新任务（清空连续上下文）", self.new_task.emit)
        new_task.setEnabled(self.pages.currentWidget() != self.progress)
        menu.addAction(icon("shield"), "重置控制授权", self.reset_consent.emit)
        menu.addAction(icon("power"), "退出 Superdive", self.quit.emit)
        menu.exec(self.more.mapToGlobal(QPoint(self.more.width() - menu.sizeHint().width(), self.more.height()+10)))
        menu.deleteLater()

    def set_model(self, provider, model, preview):
        self._provider = {"mock": "演示", "openai": "Chat", "qwen_realtime": "千问"}[provider]
        self.mode.setToolTip(model + " · 点击切换执行或预览")
        self.set_mode(preview)

    def set_mode(self, preview: bool):
        prefix = self._provider + " · " if self._provider else ""
        self.mode.setText(prefix + ("预览" if preview else "执行"))
        self.mode.setFixedWidth(48 + self.mode.fontMetrics().horizontalAdvance(self.mode.text()))
        self.mode.setAccessibleName(self.mode.text() + "，点击切换模式")
        self.mode.setIcon(icon("eye" if preview else "bolt", "#8CCBFF" if preview else "#CEE4FF", 16))
        self.go.setToolTip("开始预览" if preview else "开始执行")
        self.go.setAccessibleName(self.go.toolTip())
        self.go.setIcon(icon("eye" if preview else "up", WHITE, 21))

    def set_voice(self, enabled, state):
        self.voice_status.setText({"recording": "正在录音…", "recognizing": "识别中…",
                                   "listening": "正在聆听…"}.get(state, ""))
        self.voice_status.setVisible(state != "idle")
        self.mic.setVisible(enabled)
        self.mic.setEnabled(state != "recognizing")
        self.go.setVisible(state == "idle" and not self.resuming)
        self.resume_go.setVisible(state == "idle" and self.resuming)
        active = state in ("recording", "listening")
        self.mic.setToolTip({"recording": "停止录音", "listening": "结束连续对话"}.get(state, "语音输入"))
        self.mic.setAccessibleName(self.mic.toolTip())
        tint(self.mic, "danger" if active else "ink", "stop" if active else "mic",
             size=19, radius=18, pad=0)

    def set_resuming(self, enabled, detail=""):
        self.resuming = enabled
        self.cancel_edit.setEnabled(enabled)
        self.mode.setVisible(not enabled)
        self.pause_label.setVisible(enabled)
        self.edit_stop.setVisible(enabled)
        self.resume_go.setVisible(enabled)
        self.go.setVisible(not enabled)
        self.pause_label.setToolTip(detail)
        self.entry.setPlaceholderText("修改要求，或直接按回车继续…" if enabled else "想让电脑做什么？")
        self.entry.setAccessibleName("修改要求，回车继续执行" if enabled else "悬浮条任务")

    def request_review(self, reason):
        self.phase.setText("等你确认")
        self.status.setText("60 秒有效")
        self.setFixedHeight(124)
        self.layout().setContentsMargins(36, 48, 30, 16)
        self.review_detail.setText(reason)
        self.review_detail.setAccessibleName(reason)
        self.review_detail.show()
        self.approve_button.show()
        self.approve_button.setEnabled(True)

    def end_review(self):
        self.approve_button.hide()
        self.review_detail.hide()
        self.review_detail.setText("")
        self.layout().setContentsMargins(36, 16, 30, 16)
        self.setFixedHeight(92)

    def _tick(self):
        seconds = int(time.monotonic() - self.started)
        self.elapsed.setText(f"{seconds//60:02d}:{seconds%60:02d}")

    def begin(self, preview):
        self.started = time.monotonic()
        self._tick()
        self.timer.start()
        self.pulse.timer.start()
        self.pages.setCurrentWidget(self.progress)
        self.phase.setText("预览中" if preview else "执行中")
        self.status.setText("正在观察屏幕…")
        self.status.setToolTip("")
        self.revise_button.setVisible(not preview)
        self.revise_button.setEnabled(True)
        self.approve_button.hide()
        self.stop_button.setText("取消预览" if preview else "停止   Esc × 2")
        self.stop_button.setEnabled(True)
        # Relinquish text input focus before the first screenshot and any keyboard action.
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        self.show()
        self.raise_()

    def show_result(self, title, text, *, preview=False, error=False, can_continue=False, resumable=False):
        self.end_review()
        self.timer.stop()
        self.pulse.timer.stop()
        self.preview_result = preview
        self.result_title.setText(title)
        self.summary.setText(text)
        self.summary.setToolTip(text)
        name, color = (("alert", "#FF9B9B") if error else ("eye", "#87C7FF") if preview else ("check", "#70EABB"))
        if resumable or title in ("等你确认", "结果待核实", "遇到阻碍"):
            name, color = "alert", "#FFC977"
        self.result_icon.setPixmap(pixmap(name, color, 21))
        self.edit_button.setVisible(preview)
        self.resume_button.setVisible(bool(can_continue and not preview))
        self.change_button.setVisible(resumable)
        self._can_resume_now = resumable
        self.resume_button.setText("接着做" if resumable else "继续任务")
        self.resume_button.setAccessibleName(self.resume_button.text() + "，保留上下文")
        self.resume_button.setToolTip("重新观察当前屏幕，从上次中断处继续" if resumable else "保留上下文，接着提要求")
        self.continue_button.setText("执行任务" if preview else "新任务")
        self.continue_button.setAccessibleName(self.continue_button.text())
        tint(self.continue_button, "azure" if preview else "night", "bolt" if preview else "plus",
             size=16, radius=17, pad=5)
        self.pages.setCurrentWidget(self.result)
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
        self.show()
        self.raise_()

    def _resume(self):
        if self._can_resume_now:
            self.resume.emit()
        else:
            self.continue_task.emit()

    def _continue(self):
        if self.preview_result:
            self.execute_preview.emit()
        else:
            self.new_task.emit()

    def edit(self):
        if self.pages.currentWidget() != self.progress:
            self.pages.setCurrentWidget(self.idle)
            self.summon()

    def summon(self):
        self.show()
        self.raise_()
        if self.pages.currentWidget() != self.progress:
            self.pages.setCurrentWidget(self.idle)
            self.activateWindow()
            self.entry.setFocus()

    def paintEvent(self, event):
        p = QPainter(self)
        rect = QRectF(self.rect().adjusted(16, 16, -16, -16))
        rounded(p, rect, 30, DARK, "#385374")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)

    def closeEvent(self, event):
        event.ignore()
        if self.pages.currentWidget() != self.progress:
            self.hide()
