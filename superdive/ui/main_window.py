"""The main task composer. The whole header belongs to the window's drag area."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QPlainTextEdit, QPushButton, QSizePolicy, QWidget,
)

from .activity import Activity
from .icons import icon
from .style import (
    BLUE, BODY, CENTER, HAND, INK, MUTED, PAPER, WHITE, Switch, button, column, font, glyph,
    label, rounded, row, rule, shadow, tint,
)

INSET = 16
PLACEHOLDER = "输入任务，例如打开记事本，写一份旅行计划…"


class Composer(QPlainTextEdit):
    submit = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("任务")
        self.setPlaceholderText(PLACEHOLDER)
        self.setFont(font(18))
        self.setTabChangesFocus(True)
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.document().setDocumentMargin(2)
        self.setStyleSheet("QPlainTextEdit {border: 0; background: transparent; selection-color: white;}")

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return)
                and event.modifiers() == Qt.KeyboardModifier.ControlModifier):
            if not event.isAutoRepeat():
                self.submit.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ModelButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("模型设置")
        self.setFixedHeight(38)
        self.setCursor(HAND)
        self.setFont(font(14, 600))
        self.setStyleSheet("""
            QPushButton { background: transparent; border: 1px solid transparent; border-radius: 9px; }
            QPushButton:hover { background: #F0F5FC; }
            QPushButton:focus { border-color: #7FAAFB; }
            QPushButton:pressed { background: #E6EFFF; }
        """)
        layout = row(self, 8, (8, 0, 8, 0))
        layout.addWidget(glyph("layers", BLUE, 19))
        self.caption = label("", 14, BODY, 600)
        layout.addWidget(self.caption)
        layout.addWidget(glyph("down", MUTED, 15))

    def set_model(self, name: str, max_width: int):
        self.caption.setText(self.caption.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, max_width))
        self.setFixedWidth(self.caption.sizeHint().width() + 69)
        self.setToolTip(f"模型设置 · {name}")


class MainWindow(QWidget):
    requested = Signal()
    settings_requested = Signal()
    mode_changed = Signal(bool)
    voice_requested = Signal()
    bar_requested = Signal()
    stop_requested = Signal()

    def __init__(self, *, voice_input=False, voice_output=False, voice_continuous=False, available=None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Superdive")
        self.art = QPixmap(str(Path(__file__).with_name("dive.png")))
        work = available if available is not None else QApplication.primaryScreen().availableGeometry()
        # The top bar lives above the main window, including on a short laptop screen.
        w = min(864, max(566, work.width() - 56))
        h = min(716, max(390, work.height() - 93))
        self.compact = h < 644 or w < 760
        if self.compact:
            w = min(w, max(682, round(h * 1.43)))
        self.setFixedSize(w + 2 * INSET, h + 2 * INSET)
        y = max(80, (work.height() - h) // 2)
        self.move(work.x() + (work.width() - self.width()) // 2,
                  work.y() + min(y, work.height() - h - 8) - INSET)
        self.inset_x = 26 if self.compact else 44
        self.hero = min(round(w * .264), max(104, int(h * .307)), h - 285)
        self.art_offset = max(0, int(47 - self.hero * .19))
        self.art_height = (self.hero - self.art_offset) / .776
        self.preview = False
        self.running = False
        self.resuming = False
        self.voice_state = "idle"
        self._build(voice_input, voice_output, voice_continuous, h)
        self.set_preview(False)
        self.set_voice_state("idle")
        self.focus_task = QShortcut("Ctrl+L", self, self.editor.setFocus)
        self.cancel_edit = QShortcut("Esc", self, self.stop_requested.emit)
        self.cancel_edit.setEnabled(False)

    def _build(self, voice_input, voice_output, voice_continuous, h):
        compact = self.compact
        tight = h < 460
        margin = self.inset_x
        layout = column(self, margins=(INSET, INSET, INSET, INSET))
        header = QWidget()
        header.setFixedHeight(self.hero)
        top = column(header, margins=(margin, 7 if compact else 12, 12, 0))
        line = row(gap=8)
        line.addWidget(glyph("mark", size=29 if compact else 33))
        word = label("Superdive", 21 if compact else 23, INK, 700)
        word.setFont(font(21 if compact else 23, 700, "Segoe UI"))
        line.addWidget(word)
        line.addStretch()
        line.setSpacing(6)
        self.settings_button = button("", self.settings_requested.emit, "glass", "sliders", tip="模型设置", size=19)
        line.addWidget(self.settings_button)
        line.addSpacing(5)
        line.addWidget(rule(True, "#BCD4E4"))
        line.addSpacing(4)
        line.addWidget(button("", self.showMinimized, "glass", "minus", tip="最小化"))
        line.addWidget(button("", self.close, "glass", "close", tip="收起主窗口"))
        top.addLayout(line)
        top.addStretch(4)
        title = label("今天想完成什么？", 23 if tight else 28 if compact else 36, INK, 700)
        top.addWidget(title)
        top.addStretch(7)
        layout.addWidget(header)

        self.card = QFrame()
        self.card.setObjectName("composer")
        self.card.setStyleSheet("QFrame#composer {background: white; border-radius: 21px; border: 1px solid #E2ECF6;}")
        self.card.setFixedHeight(max(110 if tight else 118, min(166, int(h * .24))))
        shadow(self.card, blur=30, dy=7, opacity=34)
        area = column(self.card, 5, (16, 8 if tight else 13 if compact else 18, 16, 8 if tight else 12 if compact else 15))
        edit_line = row(margins=(5, 0, 5, 0))
        self.editor = Composer()
        self.editor.submit.connect(self._request)
        edit_line.addWidget(self.editor)
        area.addLayout(edit_line, 1)
        toolbar = row(gap=7)
        self.model_button = ModelButton()
        self.model_button.clicked.connect(self.settings_requested.emit)
        toolbar.addWidget(self.model_button)
        toolbar.addWidget(rule(True))
        self.segment = QFrame()
        self.segment.setFixedHeight(38)
        self.segment.setObjectName("modes")
        self.segment.setStyleSheet("QFrame#modes {background: #F0F4F9; border-radius: 12px;}")
        modes = row(self.segment, 1, (3, 3, 3, 3))
        self.mode_buttons = []
        for preview, name, title, tip in (
            (False, "bolt", "执行", "授权后可以移动鼠标和输入文字"),
            (True, "eye", "预览", "只看下一步建议，不操作桌面"),
        ):
            b = button(title, lambda _=False, p=preview: self.mode_changed.emit(p), name=name,
                       tip=tip, height=32, width=67 if compact else 75, size=16, pad=2)
            b.setCheckable(True)
            self.mode_buttons.append(b)
            modes.addWidget(b)
        toolbar.addWidget(self.segment)
        toolbar.addStretch(1)
        self.mic = button("", self.voice_requested.emit, "quiet", "mic", height=42, radius=14, tip="语音输入")
        toolbar.addWidget(self.mic)
        self.run_button = button("开始执行", self._request, "primary", "up", tip="开始执行  Ctrl+Enter",
                                 width=115 if compact else 133, height=44 if compact else 48,
                                 size=20, fs=16, weight=600, radius=14, right=True)
        toolbar.addWidget(self.run_button)
        area.addLayout(toolbar)
        inner = column(margins=(margin, 0, margin, 0))
        inner.addWidget(self.card)
        layout.addLayout(inner)

        self.activity = Activity(compact)
        if h < 520:
            self.activity.examples[-1].hide()
        self.activity.selected.connect(self.fill_example)
        body = column(margins=(margin - 5, 5 if tight else 14 if compact else 24, margin - 5,
                               4 if tight else 10 if compact else 18))
        body.addWidget(self.activity)
        layout.addLayout(body, 1)
        layout.addWidget(rule())
        footer = QWidget()
        footer.setFixedHeight(44 if tight else 52 if compact else 66)
        options = row(footer, 14 if compact else 22, (margin - 3, 0, margin - 6, 0))
        self.voice_input = Switch("语音输入", "mic", voice_input)
        self.voice_continuous = Switch("连续对话", "wave", voice_continuous)
        self.voice_output = Switch("结果播报", "sound", voice_output)
        self.voice_input.setToolTip("启用麦克风按钮，点击后才会录音")
        self.voice_continuous.setToolTip("点一次麦克风后持续聆听；每说完一句自动执行，再继续听下一句")
        self.voice_continuous.setEnabled(bool(voice_input))
        self.voice_output.setToolTip("用 Windows 语音读出任务结果")
        options.addWidget(self.voice_input)
        options.addWidget(self.voice_continuous)
        options.addWidget(self.voice_output)
        options.addStretch()
        self.summon = button("唤起悬浮条", self.bar_requested.emit, "link", "bar", height=32, size=17, pad=5)
        options.addWidget(self.summon)
        self.key_row = row(gap=4)
        options.addLayout(self.key_row)
        layout.addWidget(footer)
        self.editor.setFocus()

    def show_keys(self, hotkey):
        if hotkey and self.width() > 695:
            for part in hotkey.split("+"):
                key = label(part, 12, BODY, 600)
                key.setAlignment(CENTER)
                key.setFixedHeight(23)
                key.setStyleSheet(f"color: {BODY}; border: 1px solid #D3DFEC; background: {WHITE};"
                                  "border-radius: 5px; padding: 0 6px;")
                self.key_row.addWidget(key)

    def set_model(self, title: str):
        self.model_button.set_model(title, min(270, max(58, self.width() - (545 if self.compact else 625))))

    def _request(self):
        if self.running:
            self.stop_requested.emit()
        elif self.voice_state == "idle":
            self.requested.emit()

    def fill_example(self, text):
        if self.running or self.voice_state != "idle":
            return
        self.editor.setPlainText(text)
        self.editor.moveCursor(self.editor.textCursor().MoveOperation.End)
        self.editor.setFocus()

    def set_preview(self, preview):
        self.preview = preview
        for i, b in enumerate(self.mode_buttons):
            active = bool(i) == preview
            b.setChecked(active)
            fg = BLUE if active else MUTED
            bg = WHITE if active else "transparent"
            b.setIcon(icon(("bolt", "eye")[i], fg, 16))
            b.setStyleSheet(f"""
                QPushButton {{ color: {fg}; background: {bg}; font-weight: {'bold' if active else 'normal'};
                    border: 1px solid {'#DDE7F5' if active else 'transparent'}; border-radius: 9px; }}
                QPushButton:hover, QPushButton:focus {{ color: {BLUE}; border-color: #94BFFF; }}
            """)
        if self.running:
            self.run_button.setText("停止")
            self.run_button.setToolTip("停止任务  Esc × 2")
            tint(self.run_button, "danger", "stop", radius=14, size=18)
        else:
            self.run_button.setText("开始预览" if preview else "继续执行" if self.resuming else "开始执行")
            self.run_button.setToolTip(self.run_button.text() + "  Ctrl+Enter")
            tint(self.run_button, "primary", "up", radius=14, size=20)
        self.run_button.setAccessibleName(self.run_button.text())

    def set_running(self, running):
        self.running = running
        self.editor.setReadOnly(running)
        self.segment.setEnabled(not running)
        self.model_button.setEnabled(not running)
        self.settings_button.setEnabled(not running)
        self.mic.setEnabled(not running)
        self.summon.setText("改要求" if running and not self.preview else "唤起悬浮条")
        self.summon.setAccessibleName(self.summon.text())
        for item in self.activity.examples:
            item.setEnabled(not running)
        self.set_preview(self.preview)

    def set_resuming(self, enabled):
        self.resuming = enabled
        self.cancel_edit.setEnabled(enabled)
        self.editor.setPlaceholderText("输入新要求，或直接按 Ctrl+Enter 接着做" if enabled else PLACEHOLDER)
        self.set_preview(self.preview)

    def set_voice_state(self, state):
        self.voice_state = state
        self.mic.setVisible(self.voice_input.isChecked())
        active = state in ("recording", "listening")
        self.mic.setToolTip({"recording": "停止录音", "listening": "结束连续对话"}.get(state, "语音输入"))
        self.mic.setAccessibleName(self.mic.toolTip())
        self.mic.setEnabled(state != "recognizing" and not self.running)
        tint(self.mic, "danger" if active else "quiet", "stop" if active else "mic", radius=13, pad=0)
        self.run_button.setEnabled(state == "idle")
        if state == "idle":
            self.set_preview(self.preview)
        else:
            self.run_button.setText({"recording": "正在录音…", "recognizing": "识别中…",
                                     "listening": "正在聆听…"}.get(state, "识别中…"))

    def paintEvent(self, event):
        p = QPainter(self)
        box = QRectF(self.rect().adjusted(INSET, INSET, -INSET, -INSET))
        clip = rounded(p, box, 22, PAPER)
        p.setClipPath(clip)
        p.fillRect(box, QColor("#DFF3FD"))
        art = QRectF(box.left(), box.top() + self.art_offset, box.width(), self.art_height)
        p.fillRect(QRectF(box.left(), art.bottom()-1, box.width(), box.height()-self.hero), QColor(PAPER))
        if not self.art.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            # On short screens extend just the empty stretch of horizon. The sun
            # and whale on the right always retain the original proportions.
            image_w, image_h = self.art.width(), self.art.height()
            right_w = art.height() * image_w / image_h * .75
            split = art.right() - right_w
            p.drawPixmap(QRectF(art.left(), box.top(), art.width(), self.art_offset + 1),
                         self.art, QRectF(0, 0, image_w, self.art_offset * 2))
            p.drawPixmap(QRectF(art.left(), art.top(), split - art.left() + 1, art.height()),
                         self.art, QRectF(0, 0, image_w * .25, image_h))
            p.drawPixmap(QRectF(split, art.top(), right_w, art.height()),
                         self.art, QRectF(image_w * .25, 0, image_w * .75, image_h))
        gradient = QLinearGradient(art.topLeft(), art.bottomLeft())
        gradient.setColorAt(.719, QColor(247, 250, 254, 0))
        gradient.setColorAt(.91, QColor(247, 250, 254, 225))
        gradient.setColorAt(1, QColor(PAPER))
        p.fillRect(art, gradient)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < self.hero + INSET:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)

    def closeEvent(self, event):
        event.ignore()
        self.hide()
