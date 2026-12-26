"""Model settings, first-run control permission and short confirmation dialogs."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QFrame, QLineEdit, QWidget,
)

from ..config import (
    DEFAULT_REALTIME_MODEL, RealtimeConfig, env_text, update_dotenv,
)
from .icons import icon, pixmap
from .style import BLUE, BODY, INK, MUTED, PALE, RED, WHITE, button, column, font, glyph, label, rounded, row

PROVIDERS = {
    "openai": ("兼容接口", "layers"),
    "qwen_realtime": ("千问实时", "wave"),
    "mock": ("离线演示", "cube"),
}


class RegionCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        QPainter(self).drawPixmap(self.width()-27, (self.height()-16)//2, pixmap("down", MUTED, 16))


class Dialog(QDialog):
    def __init__(self, parent, title, symbol, width=526):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(min(width + 32, QApplication.primaryScreen().availableSize().width()))
        self.compact = QApplication.primaryScreen().availableSize().height() < 635
        self.body = column(self, 9 if self.compact else 16,
                           (40, 23, 40, 26) if self.compact else (46, 38, 46, 42))
        header = row(gap=12)
        header.addWidget(glyph(symbol, BLUE, 25))
        header.addWidget(label(title, 22, INK, 700))
        header.addStretch()
        header.addWidget(button("", self.reject, name="close", tip="关闭", size=19, height=34))
        self.body.addLayout(header)

    def actions(self, confirm, cancel="取消", *, danger=False):
        buttons = row(gap=12, margins=(0, 6, 0, 0))
        buttons.addStretch()
        if cancel:
            buttons.addWidget(button(cancel, self.reject, "quiet", height=42, pad=20, fs=15))
        self.apply_button = button(confirm, self.accept, "danger" if danger else "primary",
                                   height=42, pad=22, fs=15, weight=600)
        buttons.addWidget(self.apply_button)
        self.body.addLayout(buttons)

    def fit(self):
        self.layout().activate()
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        base = self.parentWidget()
        center = base.geometry().center() if base and base.isVisible() and base.height() > 120 else screen.center()
        x = max(screen.left(), min(center.x() - self.width() // 2, screen.right() - self.width()))
        y = max(screen.top(), min(center.y() - self.height() // 2, screen.bottom() - self.height()))
        self.move(x, y)

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def paintEvent(self, event):
        p = QPainter(self)
        rounded(p, QRectF(self.rect().adjusted(16, 16, -16, -16)), 21, WHITE, "#E1EBF6")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 85:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


def notice(parent, title, text, confirm="", danger=False):
    dialog = Dialog(parent, title, "alert" if danger else "mark", 476)
    dialog.body.addWidget(label(text, 15, BODY, wrap=True))
    dialog.actions(confirm or "知道了", "取消" if confirm else "", danger=danger)
    result = dialog.exec()
    dialog.deleteLater()
    return result == QDialog.DialogCode.Accepted


class ConsentDialog(Dialog):
    def __init__(self, parent):
        super().__init__(parent, "允许 Superdive 操作电脑？", "shield", 560)
        self.body.addWidget(label("只需授权一次。你可以在悬浮条或托盘菜单里随时撤回。", 15, BODY, wrap=True))
        panel = QFrame()
        panel.setObjectName("permissions")
        panel.setStyleSheet("QFrame#permissions { background: #F2F7FE; border-radius: 14px; }")
        details = column(panel, 15, (18, 18, 18, 18))
        for name, title, detail in (
            ("camera", "屏幕", "运行时采集主屏，操作前核对目标。出错时可能保存诊断截图。"),
            ("pointer", "操作", "可以移动鼠标、点击、输入文字和打开应用。"),
            ("cloud", "数据", "使用在线模型时，任务和截图会发给你选的服务商。操作日志保存在本机。"),
            ("stop", "停止", "点「改要求」暂停，点「停止」或连按两次 Esc 结束本轮。"),
        ):
            line = row(gap=12)
            line.addWidget(glyph(name, BLUE, 19), 0, Qt.AlignmentFlag.AlignTop)
            line.addWidget(label(title, 15, INK, 600), 0, Qt.AlignmentFlag.AlignTop)
            line.addWidget(label(detail, 14, BODY, wrap=True), 1)
            details.addLayout(line)
        self.body.addWidget(panel)
        self.body.addWidget(label("请全程留意操作，避免处理密码、付款、删除或私信。", 14, "#A94E1C", wrap=True))
        self.actions("允许并执行", "暂不授权")


class SettingsDialog(Dialog):
    def __init__(self, parent, mode: str, env_path: Path):
        super().__init__(parent, "模型设置", "sliders", 570)
        self.path = env_path
        self.tabs = QButtonGroup(self)
        self.fields = {}
        self.panels = {}
        self.buttons = {}
        switches = QFrame()
        switches.setObjectName("providers")
        switches.setStyleSheet("QFrame#providers { background: #EFF4FA; border-radius: 13px; }")
        line = row(switches, 4, (4, 4, 4, 4))
        self.body.addWidget(switches)
        for i, (key, (name, symbol)) in enumerate(PROVIDERS.items()):
            btn = button(name, lambda _=False, m=key: self.select(m), name=symbol, height=38, size=17, fs=15)
            btn.setCheckable(True)
            btn.setStyleSheet(f"""
                QPushButton {{ border-radius: 10px; color: {BODY}; background: transparent;
                    border: 1px solid transparent; }}
                QPushButton:hover, QPushButton:focus {{ border-color: #A3C5FB; }}
                QPushButton:checked {{ background: {WHITE}; color: {BLUE}; border-color: #D9E6F7; font-weight: bold; }}
            """)
            line.addWidget(btn, 1)
            self.tabs.addButton(btn, i)
            self.buttons[key] = btn
            self.panels[key] = QWidget()
            self.body.addWidget(self.panels[key])

        chat = column(self.panels["openai"], 13)
        self.field(chat, "接口地址 · Base URL", "BASE_URL", env_text("SUPERDIVE_BASE_URL", "https://api.openai.com/v1"))
        self.field(chat, "视觉模型", "MODEL", env_text("SUPERDIVE_MODEL"), "支持图片输入的 Chat 模型名")
        self.field(chat, "API Key", "API_KEY", env_text("SUPERDIVE_API_KEY"), "输入接口密钥", True)

        realtime = RealtimeConfig.from_env()
        rt = column(self.panels["qwen_realtime"], 13)
        self.field(rt, "实时模型", "REALTIME_MODEL", realtime.model)
        pair = row(gap=12)
        rt.addLayout(pair)
        self.field(pair, "业务空间 ID（选填）", "REALTIME_WORKSPACE", realtime.workspace, "留空使用共享网关")
        region = column(gap=6)
        region.addWidget(label("地域", 14, BODY, 600))
        self.region = RegionCombo()
        self.region.setAccessibleName("地域")
        self.region.addItem("北京  ·  cn-beijing", "cn-beijing")
        self.region.addItem("新加坡  ·  ap-southeast-1", "ap-southeast-1")
        self.region.setCurrentIndex(max(0, self.region.findData(realtime.region)))
        self._input_style(self.region)
        region.addWidget(self.region)
        pair.addLayout(region, 1)
        self.field(rt, "百炼 API Key", "REALTIME_API_KEY", realtime.api_key, "输入百炼密钥", True)

        demo = column(self.panels["mock"], 8, (0, 8, 0, 4))
        demo.addWidget(label("在本机体验一次完整流程", 17, INK, 600))
        demo.addWidget(label("无需密钥。演示时会采集主屏，只模拟等待和完成，"
                             "不会上传截图，也不会操作鼠标键盘。", 15, BODY, wrap=True))
        self.disclosure = label("密钥保存在本机 .env。预览和执行时，任务和截图都会发给所选模型服务商。", 14, MUTED, wrap=True)
        self.body.addWidget(self.disclosure)
        self.error = label("", 14, RED, 500, wrap=True)
        self.body.addWidget(self.error)
        self.actions("保存设置")
        self.select(mode)

    def _input_style(self, field):
        field.setFont(font(15))
        field.setFixedHeight(35 if self.compact else 42)
        field.setStyleSheet(f"""
            QLineEdit, QComboBox {{ color: {INK}; background: #F7FAFE; border-radius: 10px;
                border: 1px solid #DAE4F0; padding: 0 11px; }}
            QLineEdit:focus, QComboBox:focus {{ border-color: {BLUE}; background: {WHITE}; }}
            QComboBox::drop-down {{ border: none; width: 28px; background: transparent; }}
            QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
            QComboBox QAbstractItemView {{ color: {BODY}; background: {WHITE}; selection-background-color: {PALE}; }}
        """)

    def field(self, layout, caption, key, value, placeholder="", secret=False):
        group = column(gap=6)
        group.addWidget(label(caption, 14, BODY, 600))
        field = QLineEdit(value)
        field.setAccessibleName(caption)
        field.setPlaceholderText(placeholder)
        self._input_style(field)
        if secret:
            field.setEchoMode(QLineEdit.EchoMode.Password)
            reveal = field.addAction(icon("eye"), QLineEdit.ActionPosition.TrailingPosition)
            reveal.setToolTip("显示或隐藏密钥")
            reveal.setCheckable(True)

            def toggle(checked):
                field.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
                reveal.setIcon(icon("hide" if checked else "eye"))

            reveal.toggled.connect(toggle)
        self.fields[key] = field
        group.addWidget(field)
        layout.addLayout(group, 1)

    def select(self, mode):
        self.mode = mode
        self.buttons[mode].setChecked(True)
        for key, panel in self.panels.items():
            panel.setVisible(key == mode)
            self.buttons[key].setIcon(icon(PROVIDERS[key][1], BLUE if key == mode else MUTED, 17))
        self.disclosure.setVisible(mode != "mock")
        self.error.hide()
        if self.isVisible():
            self.fit()

    def values(self):
        fields = {key: field.text().strip() for key, field in self.fields.items()}
        updates = {"PLANNER": self.mode}
        if self.mode == "openai":
            url = fields["BASE_URL"] or "https://api.openai.com/v1"
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme not in ("http", "https") or not host:
                raise ValueError("请输入完整的 http 或 https 接口地址。")
            if host.startswith("console.") or ".console." in host:
                raise ValueError("这里需要 API 地址。火山方舟可填 https://ark.cn-beijing.volces.com/api/v3")
            if parsed.path.rstrip("/").endswith("/chat/completions"):
                raise ValueError("请去掉结尾的 /chat/completions，程序会自动添加。")
            if "realtime" in fields["MODEL"].lower():
                raise ValueError("实时模型请切换到「千问实时」。兼容接口使用普通视觉对话模型。")
            if not fields["MODEL"] or not fields["API_KEY"]:
                raise ValueError("请填写视觉模型名和 API Key。")
            updates.update(BASE_URL=url, MODEL=fields["MODEL"], API_KEY=fields["API_KEY"])
        elif self.mode == "qwen_realtime":
            model = fields["REALTIME_MODEL"] or DEFAULT_REALTIME_MODEL
            if not fields["REALTIME_API_KEY"]:
                raise ValueError("请填写与所选地域匹配的百炼 API Key。")
            if "realtime" not in model.lower():
                raise ValueError("请使用实时模型，例如 " + DEFAULT_REALTIME_MODEL)
            updates.update(REALTIME_MODEL=model, REALTIME_REGION=self.region.currentData(),
                           REALTIME_WORKSPACE=fields["REALTIME_WORKSPACE"], REALTIME_API_KEY=fields["REALTIME_API_KEY"])
        return {"SUPERDIVE_" + key: value for key, value in updates.items()}

    def accept(self):
        try:
            updates = self.values()
            update_dotenv(self.path, updates)
        except (OSError, ValueError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.fit()
            return
        os.environ.update(updates)
        super().accept()
