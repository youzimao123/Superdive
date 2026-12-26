"""Task examples and a selectable, localised activity feed for the current session."""

from html import escape
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QStackedWidget, QTextBrowser, QWidget, QSizePolicy,
)

from .icons import pixmap
from .style import INK, BODY, BLUE, MUTED, GREEN, LEFT, RED, HAND, button, column, font, row

_EXAMPLES = (
    (
        ("note", "打开记事本，写一份明天的待办清单", "#1765DC", "#E4F0FF"),
        ("world", "用浏览器搜索周末适合去的徒步路线", "#007E75", "#DFF5F1"),
        ("folder", "打开下载文件夹，按修改时间从新到旧排列", "#BE681C", "#FFF0DB"),
    ),
    (
        ("calendar", "打开日历，查看下个月的第一个周末", "#AE4B4C", "#FFE8E8"),
        ("search", "搜索蓝鲸潜水时能到达多深的海底", "#1464C8", "#E2EEFF"),
        ("note", "打开 WPS，新建一份简单的会议纪要模板", "#007E75", "#DFF5F1"),
    ),
)


def describe(action: Any) -> str:
    if not isinstance(action, dict):
        return "未识别的动作"
    kind = action.get("action")
    if kind in ("click", "double_click", "move"):
        verb = {"click": "单击", "double_click": "双击", "move": "移动鼠标至"}[kind]
        return f"{verb} ({action.get('x')}, {action.get('y')})"
    if kind == "type":
        return "输入 %d 个字符" % len(str(action.get("text", "")))
    if kind == "key":
        keys = action.get("keys") or []
        return "按下 " + (" + ".join(str(k).upper() for k in keys) if isinstance(keys, list) else str(keys))
    if kind == "launch":
        return "打开 " + str(action.get("app", ""))
    if kind == "scroll":
        amount = action.get("amount", 0)
        if isinstance(amount, (float, int)):
            return f"向{'上' if amount > 0 else '下'}滚动 {abs(amount)} 格"
    if kind == "drag":
        return "拖动至 (%s, %s)" % (action.get("to_x"), action.get("to_y"))
    if kind == "wait":
        return "等待 %s 秒" % action.get("seconds", "")
    if kind == "draw":
        parts = []
        if action.get("clear"):
            parts.append("清空白板")
        if action.get("note"):
            title = str(action.get("title") or "").strip()
            parts.append("讲解" + ("“%s”" % title if title else ""))
        if action.get("svg"):
            parts.append("在屏幕上画图标注")
        return "，".join(parts) or "纸板操作"
    if kind == "done":
        return str(action.get("summary") or "结束任务")
    return "检查动作"


class Suggestion(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCursor(HAND)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(font(16))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(36)
        self.load(_EXAMPLES[0][0])

    def load(self, item):
        self.name, text, self.fg, self.bg = item
        self.setText(text)
        self.setToolTip("填入任务框，编辑后再开始")
        self.setAccessibleName("填入任务框  " + text)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        hot = self.underMouse() or self.hasFocus()
        p.setPen(Qt.PenStyle.NoPen)
        if hot:
            p.setBrush(QColor("#DDEBFF" if self.isDown() else "#ECF3FD"))
            p.drawRoundedRect(self.rect(), 11, 11)
        y = self.height() // 2
        x = 12 if hot else 8
        p.setBrush(QColor(self.bg))
        p.drawRoundedRect(x, y - 16, 32, 32, 10, 10)
        p.drawPixmap(x + 7, y - 9, pixmap(self.name, self.fg, 18))
        p.setPen(QColor(BLUE if hot else BODY))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width() - 108)
        p.drawText(self.rect().adjusted(x + 46, 0, -42, 0), LEFT, text)
        p.drawPixmap(self.width() - 32, y - 9, pixmap("insert", BLUE if hot else "#8195AE", 18))


class Activity(QWidget):
    selected = Signal(str)
    open_logs = Signal()

    def __init__(self, compact=False):
        super().__init__()
        self.index = 0
        layout = column(self, 6 if compact else 12)
        head = row(gap=20, margins=(8, 0, 0, 0))
        layout.addLayout(head)
        self.tabs = QButtonGroup(self)
        for i, text in enumerate(("任务示例", "运行记录")):
            tab = button(text, lambda: None, height=36 if compact else 40, pad=0, fs=17)
            tab.setCheckable(True)
            tab.setFixedWidth(76)
            tab.setStyleSheet(f"""
                QPushButton {{ border: 0; color: {MUTED}; background: transparent;
                    padding-bottom: 3px; border-bottom: 3px solid transparent; }}
                QPushButton:hover, QPushButton:focus {{ color: {BLUE}; }}
                QPushButton:checked {{ color: {INK}; font-weight: bold; border-bottom-color: {BLUE}; }}
            """)
            self.tabs.addButton(tab, i)
            head.addWidget(tab)
        head.addStretch()
        self.swap = button("换一组", lambda: self.next_set(), "link", "refresh", size=16, height=32)
        self.logs = button("打开日志文件夹", self.open_logs.emit, "link", "folder", size=17, height=32)
        head.addWidget(self.swap)
        head.addWidget(self.logs)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        examples = QWidget()
        items = column(examples)
        self.examples = []
        for i in range(len(_EXAMPLES[0])):
            example = Suggestion()
            example.clicked.connect(lambda _checked=False, b=example: self.selected.emit(b.text()))
            items.addWidget(example, 1)
            self.examples.append(example)
        self.next_set(0)
        self.stack.addWidget(examples)
        self.feed = QTextBrowser()
        self.feed.setAccessibleName("运行记录")
        self.feed.setOpenLinks(False)
        self.feed.setStyleSheet("QTextBrowser { background: transparent; border: none; padding: 0 5px; }")
        self.feed.setFont(font(15))
        self.feed.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.feed.setHtml(f'<p style="color:{MUTED}">开始任务后，这里会显示每一步操作。</p>')
        self.empty = True
        self.stack.addWidget(self.feed)
        self.tabs.idClicked.connect(self.show_tab)
        self.show_tab(0)

    def next_set(self, advance=1):
        self.index = (self.index + advance) % len(_EXAMPLES)
        for widget, data in zip(self.examples, _EXAMPLES[self.index]):
            widget.load(data)

    def show_tab(self, index):
        self.tabs.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)
        self.swap.setVisible(index == 0)
        self.logs.setVisible(index == 1)

    def begin(self, task: str, model: str, preview: bool):
        self.feed.clear()
        self.empty = False
        self.show_tab(1)
        self.add("预览" if preview else "执行", task, BLUE, model)

    def add(self, tag: str, message: str, color=BODY, note=""):
        if self.empty:
            self.feed.clear()
            self.empty = False
        scroll = self.feed.verticalScrollBar()
        at_bottom = scroll.value() >= scroll.maximum() - 8
        detail = f' &nbsp; <span style="color:{MUTED};font-size:13px">{escape(note)}</span>' if note else ""
        self.feed.append(
            f'<p style="margin:6px 0 8px 0;line-height:135%;color:{INK}">'
            f'<b style="color:{color}">{escape(tag)}</b>&nbsp;&nbsp;&nbsp;'
            f'{escape(message).replace(chr(10), "<br>")}{detail}</p>'
        )
        if at_bottom:
            scroll.setValue(scroll.maximum())

    def update_step(self, event: dict, preview: bool) -> str:
        action = event.get("action") or event.get("action_raw")
        error = event.get("error")
        details = event.get("error_details") if isinstance(event.get("error_details"), dict) else {}
        description = describe(action)
        if event.get("interrupted"):
            description = str(event["result"]).removeprefix("INTERRUPTED: ")
            self.add("中断", description, BLUE)
            return description
        if event.get("reobserve"):
            description = "画面或输入焦点刚变化，已跳过这一步，正在自动重新观察…"
            self.add("重看", description, BLUE)
            return description
        if error:
            description = str(error) if action is None else f"{description} · {error}"
            hint = str(details.get("hint") or "").strip()
            if hint and hint not in description:
                description += "  ·  " + hint
        elif isinstance(action, dict):
            info = str(action.get("thought") or "").strip()
            if info.startswith("本地 mock"):
                info = ""
            if action.get("action") == "done" and not preview:
                return description  # The completion event includes this summary.
            if info and info != description:
                description += "  ·  " + info
            if action.get("action") == "launch" and "focused window" not in str(event["result"]) and not preview:
                description += "  ·  未确认窗口已置前"
        elapsed = event.get("step_seconds")
        tag = "重试" if event.get("retry") else f"{event['step']:02d}"
        self.add(tag, description, RED if error else GREEN,
                f"{elapsed:.1f} 秒" if elapsed is not None else "")
        return description
