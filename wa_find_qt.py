#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
蛙找 WaFind —— PySide6 桌面界面（v0.6.0，exe 成品版 + 自定义设置）
不用记文件名，描述就能找：「上个月海岸的图片」「讲额度的文档」
全本地运行，不联网，不需要 API Key。核心引擎见 wafind_core.py。

设计（frontend-design + ui-ux-pro-max）：
方向「像素蛙的档案柜」——扁平、无渐变，胆量只花在像素蛙与强调色上。
v0.5.0 设置页：主题/强调色/字号/卡片密度与显示开关等外观与基础设置。
v0.6.0 新增「软件内容/功能」设置：搜索内容（同义词/拼音/模糊/字段权重/
新文件加权/意图识别/精确短语）、索引内容（正文提取分组/图片元数据/
摘要长度与行数/隐藏文件/符号链接）、结果与行为（双击动作/打开前确认/
搜索历史/最近打开/重复提示），全部真实接线、实时保存生效。
"""
import html
import os
import re
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wafind_core import (  # noqa: E402
    DEFAULT_CONFIG, BackgroundIndexer, Index, Searcher,
    clear_search_history, detect_everything, everything_search,
    extract_options_from_config, load_config, load_state,
    record_recent_open, record_search, save_config)

VERSION = "0.6.0"
GITHUB_URL = "https://github.com/1258930959-a11y/wa-find"  # 占位，待发布

# ---------------------------------------------------------------- 设计 token
# 主题调色板：dark=深塘青暗色（默认），light=浅色档案柜
THEMES = {
    "dark": {
        "sidebar": "#0B3D39", "sidebar_card": "#0E4A44",
        "sidebar_text": "#FFFFFF", "sidebar_sub": "#9CC4B4",
        "sidebar_hint": "#6E9A8B", "sidebar_line": "#1B5A52",
        "bg": "#0F201B", "card": "#183129", "input": "#132A23",
        "ink": "#EAF4EE", "sub": "#A9C2B4", "faint": "#7E9A8C",
        "line": "#27483E", "scroll": "#2C5245",
        "seg_bg": "#132A23", "check_border": "#3E7A6E",
    },
    "light": {
        "sidebar": "#E7EFE0", "sidebar_card": "#FFFFFF",
        "sidebar_text": "#123B35", "sidebar_sub": "#4E6B5E",
        "sidebar_hint": "#7A9284", "sidebar_line": "#CBD8C4",
        "bg": "#F2F5EC", "card": "#FFFFFF", "input": "#FFFFFF",
        "ink": "#16211C", "sub": "#46584D", "faint": "#8A9A8E",
        "line": "#DCE5D2", "scroll": "#C4D2B8",
        "seg_bg": "#E7EFE0", "check_border": "#9DB8A6",
    },
}
# 强调色：main 主色 / hover / on 主色上的文字 / text_light,text_dark 相关度文字
# sel_light,sel_dark 选中卡片底色 tint
ACCENTS = {
    "yellow": {"label": "蛙黄", "main": "#FFC93C", "hover": "#F5B81E",
               "on": "#0B3D39", "text_light": "#96690A",
               "text_dark": "#FFC93C", "sel_light": "#FFF3D6",
               "sel_dark": "#33301C"},
    "moss": {"label": "苔藓绿", "main": "#6A994E", "hover": "#588157",
             "on": "#FFFFFF", "text_light": "#3E6B34",
             "text_dark": "#A7C957", "sel_light": "#E6F0DC",
             "sel_dark": "#24351F"},
    "amber": {"label": "琥珀", "main": "#D97706", "hover": "#B45309",
              "on": "#FFFFFF", "text_light": "#B45309",
              "text_dark": "#F2B25C", "sel_light": "#FDF0DC",
              "sel_dark": "#382A16"},
    "sky": {"label": "天空蓝", "main": "#0EA5E9", "hover": "#0284C7",
            "on": "#FFFFFF", "text_light": "#0369A1",
            "text_dark": "#7DD3FC", "sel_light": "#E0F2FE",
            "sel_dark": "#17303F"},
}
FONT_SCALES = {"small": 0.9, "medium": 1.0, "large": 1.16}
CAT_STYLE = {  # category -> (字, 底色, 字色)
    "image": ("图", "#E3F0DC", "#3E6B34"),
    "doc": ("文", "#E1EBF5", "#2C5F8A"),
    "sheet": ("表", "#DDF0E4", "#1F7A4D"),
    "code": ("码", "#EDE7F6", "#5E4B8B"),
    "audio": ("音", "#FBE8E8", "#A03A3A"),
    "video": ("影", "#FDF0DC", "#9A6212"),
    "other": ("档", "#E8ECE6", "#55665A"),
}
EXAMPLES = ["上个月海岸的图片", "讲额度的文档", "音乐小组件的说明", "昨天的表格"]
CATEGORY_OPTIONS = [("all", "全部类型"), ("image", "只看图片"),
                    ("doc", "只看文档"), ("sheet", "只看表格"),
                    ("code", "只看代码"), ("audio", "只看音乐"),
                    ("video", "只看视频")]


def resource_path(*parts):
    """源码运行与 PyInstaller onefile 都能找到随包资源。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def open_file(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def open_folder_of(path):
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", path])
    else:
        open_file(os.path.dirname(path))


def highlight(snippet, terms, color):
    """摘要关键词高亮（HTML 转义后包 <b>）。"""
    text = html.escape(snippet or "")
    for t in sorted({t for t in terms if len(t) >= 2}, key=len, reverse=True):
        text = re.sub(re.escape(html.escape(t)),
                      lambda m: f'<b style="color:{color}">{m.group(0)}</b>',
                      text, flags=re.IGNORECASE)
    return text


def build_window():
    from PySide6.QtCore import Qt, QTimer, Signal, QObject
    from PySide6.QtGui import (QColor, QGuiApplication, QKeySequence,
                               QPainter, QPixmap, QShortcut)
    from PySide6.QtCore import QStringListModel
    from PySide6.QtWidgets import (
        QApplication, QButtonGroup, QCheckBox, QComboBox, QCompleter,
        QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
        QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton,
        QScrollArea, QSlider, QStackedWidget, QVBoxLayout, QWidget)

    class Bridge(QObject):
        status = Signal(dict)

    class FrogAvatar(QLabel):
        """圆形裁切的像素蛙头像，描边跟随强调色。"""
        def __init__(self, size=76):
            super().__init__()
            self.setFixedSize(size, size)
            pix = QPixmap()
            for cand in (("assets", "frog.png"), ("assets", "frog.jpg"),
                         ("frog.png",), ("frog.jpg",)):
                pix = QPixmap(resource_path(*cand))
                if not pix.isNull():
                    break
            self._pix = pix
            self.ring = "#FFC93C"

        def paintEvent(self, _event):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            r = self.rect()
            from PySide6.QtGui import QPainterPath
            path = QPainterPath()
            path.addEllipse(r)
            p.setClipPath(path)
            if not self._pix.isNull():
                scaled = self._pix.scaled(
                    r.size(), Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation)
                x = (r.width() - scaled.width()) // 2
                y = (r.height() - scaled.height()) // 2
                p.drawPixmap(x, y, scaled)
            else:
                p.fillRect(r, QColor(self.ring))
            p.setClipping(False)
            p.setPen(QColor(self.ring))
            p.drawEllipse(r.adjusted(1, 1, -2, -2))

    class ResultCard(QFrame):
        """结果卡片：密度/显示开关/字号/强调色全部由设置驱动。"""
        def __init__(self, result, terms, cfg, pal, accent, theme_name):
            super().__init__()
            self.result = result
            self.setObjectName("card")
            self.setProperty("selected", False)
            compact = cfg["card_density"] == "compact"
            scale = FONT_SCALES[cfg["font_size"]]
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14 if compact else 16,
                                   8 if compact else 13,
                                   14 if compact else 16,
                                   8 if compact else 13)
            lay.setSpacing(12 if compact else 14)

            glyph, bg, fg = CAT_STYLE.get(result.get("category", "other"),
                                          CAT_STYLE["other"])
            icon_size = 36 if compact else 46
            icon = QLabel(glyph)
            icon.setFixedSize(icon_size, icon_size)
            icon.setAlignment(Qt.AlignCenter)
            icon.setStyleSheet(
                f"background:{bg};color:{fg};border-radius:"
                f"{10 if compact else 13}px;font-size:"
                f"{15 if compact else 19}px;font-weight:700;")
            lay.addWidget(icon, 0, Qt.AlignTop)

            mid = QVBoxLayout()
            mid.setSpacing(2 if compact else 3)
            name_row = QHBoxLayout()
            name_row.setSpacing(8)
            name = QLabel(result["name"])
            name.setObjectName("cardName")
            name.setWordWrap(True)
            name_row.addWidget(name)
            if result.get("duplicate"):
                badge = QLabel("疑似重复")
                badge.setObjectName("dupBadge")
                name_row.addWidget(badge, 0, Qt.AlignVCenter)
            name_row.addStretch(1)
            mid.addLayout(name_row)
            if cfg["show_snippet"] and result.get("snippet"):
                snip = QLabel(highlight(
                    result["snippet"], terms,
                    accent["text_dark" if theme_name == "dark"
                           else "text_light"]))
                snip.setObjectName("cardSnippet")
                snip.setWordWrap(True)
                # 摘要显示行数设置：按行高封顶，超出的行截断
                line_h = 12.5 * scale * 1.45
                snip.setMaximumHeight(
                    int(line_h * int(cfg.get("snippet_lines", 2))))
                mid.addWidget(snip)
            meta_bits = []
            if cfg["show_full_path"]:
                meta_bits.append(result["path"])
            else:
                meta_bits.append(os.path.basename(
                    os.path.dirname(result["path"])) or result["path"])
            if cfg["show_mtime"]:
                meta_bits.append(datetime.fromtimestamp(
                    result["mtime"]).strftime("%Y-%m-%d"))
            meta = QLabel("   ·   ".join(meta_bits))
            meta.setObjectName("cardMeta")
            meta.setWordWrap(True)
            mid.addWidget(meta)
            lay.addLayout(mid, 1)

            if cfg["show_relevance"]:
                right = QVBoxLayout()
                right.setSpacing(5)
                pct = QLabel(f"{result.get('relevance', 0)}%")
                pct.setObjectName("relPct")
                pct.setAlignment(Qt.AlignRight)
                right.addWidget(pct)
                bar = QProgressBar()
                bar.setObjectName("relBar")
                bar.setRange(0, 100)
                bar.setValue(int(result.get("relevance", 0)))
                bar.setTextVisible(False)
                bar.setFixedSize(72, 6)
                right.addWidget(bar)
                right.addStretch(1)
                lay.addLayout(right)
            for lbl in self.findChildren(QLabel):
                if lbl is not icon:
                    lbl.setAttribute(Qt.WA_TranslucentBackground, True)

    class MainWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle(f"蛙找 WaFind v{VERSION}")
            self.resize(1180, 760)
            self.setMinimumSize(920, 600)

            self.idx = Index()
            self.cfg = load_config()
            self.first_run = not self.cfg["folders"]
            if self.first_run:
                self.cfg["folders"] = [resource_path("demo")]
            self.everything_info = detect_everything()
            self.searcher = None
            self.results = []
            self.phase = "preindex" if self.cfg["auto_preindex"] else "idle"
            self.bridge = Bridge()
            self.bridge.status.connect(self.on_status)
            self._refreshers = []      # 设置控件同步函数（恢复默认时用）
            self._focus_shortcut = None

            self._build_ui()
            self._refresh_folder_lists()
            self.apply_appearance()
            self._apply_focus_shortcut()
            self._start_indexer()
            self.search_edit.setFocus()

        # ------------------------------------------------------ 主题解析
        def theme_name(self):
            if self.cfg["theme"] == "system":
                try:
                    scheme = QGuiApplication.styleHints().colorScheme()
                    return "dark" if scheme == Qt.ColorScheme.Dark else "light"
                except Exception:
                    return "dark"
            return self.cfg["theme"]

        def palette(self):
            return THEMES[self.theme_name()]

        def accent(self):
            return ACCENTS[self.cfg["accent"]]

        def fs(self, base):
            """按字号设置缩放字号。"""
            return round(base * FONT_SCALES[self.cfg["font_size"]], 1)

        # ---------------------------------------------------------- 界面
        def _build_ui(self):
            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)
            root.addWidget(self._build_sidebar())
            self.stack = QStackedWidget()
            self.stack.addWidget(self._build_search_page())
            self.stack.addWidget(self._build_settings_page())
            root.addWidget(self.stack, 1)
            self._debounce = QTimer(self)
            self._debounce.setSingleShot(True)
            self._debounce.setInterval(self.cfg["debounce_ms"])
            self._debounce.timeout.connect(self.do_search)

        def _build_sidebar(self):
            side = QFrame()
            side.setObjectName("sidebar")
            side.setFixedWidth(292)
            lay = QVBoxLayout(side)
            lay.setContentsMargins(26, 30, 26, 24)
            lay.setSpacing(0)

            self.avatar = FrogAvatar(80)
            lay.addWidget(self.avatar)
            lay.addSpacing(16)
            title = QLabel("蛙找 WaFind")
            title.setObjectName("sideTitle")
            lay.addWidget(title)
            lay.addSpacing(6)
            slogan = QLabel("描述一句，找到文件。\n不用记文件名，蛙小满提前读好盘。")
            slogan.setObjectName("sideSub")
            slogan.setWordWrap(True)
            lay.addWidget(slogan)
            lay.addSpacing(26)

            card = QFrame()
            card.setObjectName("statusCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(18, 16, 18, 16)
            cl.setSpacing(7)
            self.status_title = QLabel("预读盘中…")
            self.status_title.setObjectName("statusTitle")
            cl.addWidget(self.status_title)
            self.status_detail = QLabel("正在提前建索引，搜索不用等")
            self.status_detail.setObjectName("statusDetail")
            self.status_detail.setWordWrap(True)
            cl.addWidget(self.status_detail)
            self.progress = QProgressBar()
            self.progress.setObjectName("progress")
            self.progress.setRange(0, 0)
            self.progress.setTextVisible(False)
            self.progress.setFixedHeight(6)
            cl.addWidget(self.progress)
            lay.addWidget(card)
            lay.addSpacing(24)

            head = QHBoxLayout()
            lbl = QLabel("索引文件夹")
            lbl.setObjectName("sideHead")
            head.addWidget(lbl)
            head.addStretch(1)
            add_btn = QPushButton("＋ 添加")
            add_btn.setObjectName("addBtn")
            add_btn.setCursor(Qt.PointingHandCursor)
            add_btn.clicked.connect(self.add_folder)
            head.addWidget(add_btn)
            lay.addLayout(head)
            lay.addSpacing(10)
            self.folder_box = QVBoxLayout()
            self.folder_box.setSpacing(8)
            lay.addLayout(self.folder_box)
            lay.addStretch(1)

            self.watch_check = QCheckBox("后台监听文件变化")
            self.watch_check.setObjectName("sideCheck")
            self.watch_check.setChecked(bool(self.cfg["watch_enabled"]))
            self.watch_check.toggled.connect(
                lambda on: self.set_setting("watch_enabled", on))
            lay.addWidget(self.watch_check)
            lay.addSpacing(10)

            self.every_check = QCheckBox("Everything 补充文件名结果")
            self.every_check.setObjectName("sideCheck")
            self.every_check.setChecked(
                bool(self.cfg["everything_enabled"])
                and self.everything_info["found"])
            self.every_check.setEnabled(self.everything_info["found"])
            self.every_check.setToolTip(self.everything_info["hint"])
            self.every_check.toggled.connect(
                lambda on: self.set_setting("everything_enabled", on))
            lay.addWidget(self.every_check)
            if not self.everything_info["found"]:
                hint = QLabel("未检测到 Everything（可选，不装也能用）")
                hint.setObjectName("sideHint")
                lay.addWidget(hint)
            lay.addSpacing(18)

            self.settings_btn = QPushButton("⚙  设置")
            self.settings_btn.setObjectName("settingsBtn")
            self.settings_btn.setCursor(Qt.PointingHandCursor)
            self.settings_btn.clicked.connect(self.toggle_settings)
            lay.addWidget(self.settings_btn)
            lay.addSpacing(14)
            foot = QLabel(f"v{VERSION} · 全本地运行 · 不联网")
            foot.setObjectName("sideHint")
            lay.addWidget(foot)
            return side

        def _build_search_page(self):
            main = QFrame()
            main.setObjectName("mainArea")
            lay = QVBoxLayout(main)
            lay.setContentsMargins(38, 34, 38, 26)
            lay.setSpacing(0)

            heading = QLabel("想找什么？描述一句就行")
            heading.setObjectName("heading")
            lay.addWidget(heading)
            lay.addSpacing(18)

            search_row = QHBoxLayout()
            search_row.setSpacing(12)
            self.search_edit = QLineEdit()
            self.search_edit.setObjectName("searchEdit")
            self.search_edit.setPlaceholderText(
                "比如：上个月海岸的图片 / 讲额度的文档")
            self.search_edit.setFixedHeight(58)
            self.search_edit.textChanged.connect(self._on_text_changed)
            self.search_edit.returnPressed.connect(self._commit_search)
            # 搜索历史下拉（可点选，设置里可关/清/调条数）
            self._history_model = QStringListModel([])
            self._completer = QCompleter(self._history_model, self)
            self._completer.setCaseSensitivity(Qt.CaseInsensitive)
            self._completer.setCompletionMode(
                QCompleter.PopupCompletion)
            self._completer.activated.connect(
                lambda text: (self.search_edit.setText(text),
                              self._commit_search()))
            self.search_edit.setCompleter(self._completer)
            self._refresh_history()
            search_row.addWidget(self.search_edit, 1)
            btn = QPushButton("找文件")
            btn.setObjectName("searchBtn")
            btn.setFixedSize(112, 58)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(self._commit_search)
            search_row.addWidget(btn)
            lay.addLayout(search_row)
            lay.addSpacing(14)

            chips = QHBoxLayout()
            chips.setSpacing(9)
            for ex in EXAMPLES:
                chip = QPushButton(ex)
                chip.setObjectName("chip")
                chip.setCursor(Qt.PointingHandCursor)
                chip.clicked.connect(
                    lambda _=False, t=ex: self._use_example(t))
                chips.addWidget(chip)
            chips.addStretch(1)
            lay.addLayout(chips)
            lay.addSpacing(20)

            self.result_info = QLabel("")
            self.result_info.setObjectName("resultInfo")
            lay.addWidget(self.result_info)
            lay.addSpacing(8)

            self.list = QListWidget()
            self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
            self.list.itemDoubleClicked.connect(
                lambda item: self._open_item(item))
            self.list.setContextMenuPolicy(Qt.CustomContextMenu)
            self.list.customContextMenuRequested.connect(self._context_menu)
            self.list.currentRowChanged.connect(self._on_row_changed)
            lay.addWidget(self.list, 1)

            self.empty = QLabel()
            self.empty.setObjectName("emptyLabel")
            self.empty.setAlignment(Qt.AlignCenter)
            self.empty.setWordWrap(True)
            lay.addWidget(self.empty, 1)
            # 最近打开（空状态显示，可点；设置里可关）
            self.recent_box = QVBoxLayout()
            self.recent_box.setSpacing(8)
            lay.addLayout(self.recent_box)
            self._show_empty("蛙小满正在提前读盘。\n"
                             "描述一句想找的文件，或点上面的示例试试。")
            QShortcut(QKeySequence("Escape"), self,
                      activated=self._on_escape)
            return main

        def toggle_settings(self):
            if self.stack.currentIndex() == 0:
                self.stack.setCurrentIndex(1)
                self.settings_btn.setText("←  返回搜索")
            else:
                self.stack.setCurrentIndex(0)
                self.settings_btn.setText("⚙  设置")
                self.search_edit.setFocus()

        def _on_escape(self):
            if self.stack.currentIndex() == 1:
                self.toggle_settings()
            else:
                self._clear_search()

        # ------------------------------------------------------ 设置页控件工厂
        def _section(self, parent_lay, title):
            frame = QFrame()
            frame.setObjectName("sectionCard")
            lay = QVBoxLayout(frame)
            lay.setContentsMargins(22, 18, 22, 18)
            lay.setSpacing(14)
            lbl = QLabel(title)
            lbl.setObjectName("sectionTitle")
            lay.addWidget(lbl)
            parent_lay.addWidget(frame)
            return lay

        def _row(self, section_lay, label, hint, widget):
            row = QHBoxLayout()
            row.setSpacing(16)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            name = QLabel(label)
            name.setObjectName("settingLabel")
            texts.addWidget(name)
            if hint:
                h = QLabel(hint)
                h.setObjectName("settingHint")
                h.setWordWrap(True)
                texts.addWidget(h)
            row.addLayout(texts, 1)
            row.addWidget(widget, 0, Qt.AlignVCenter)
            section_lay.addLayout(row)
            return row

        def _segmented(self, key, options):
            """分段选择器：options=[(value,label)]，改动即存即生效。"""
            box = QFrame()
            box.setObjectName("segBox")
            lay = QHBoxLayout(box)
            lay.setContentsMargins(3, 3, 3, 3)
            lay.setSpacing(3)
            group = QButtonGroup(box)
            group.setExclusive(True)
            buttons = {}
            for value, label in options:
                btn = QPushButton(label)
                btn.setObjectName("segBtn")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(
                    lambda _=False, v=value: self.set_setting(key, v))
                group.addButton(btn)
                buttons[value] = btn
                lay.addWidget(btn)

            def refresh():
                for value, btn in buttons.items():
                    btn.setChecked(self.cfg[key] == value)
            self._refreshers.append(refresh)
            refresh()
            return box

        def _switch(self, key, label):
            check = QCheckBox(label)
            check.setObjectName("optCheck")
            check.setCursor(Qt.PointingHandCursor)
            check.setChecked(bool(self.cfg[key]))
            check.toggled.connect(lambda on: self.set_setting(key, on))
            self._refreshers.append(
                lambda c=check, k=key: c.setChecked(bool(self.cfg[k])))
            return check

        def _slider(self, key, lo, hi, step, fmt):
            box = QWidget()
            lay = QHBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(12)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(lo, hi)
            slider.setSingleStep(step)
            slider.setPageStep(step * 5)
            slider.setFixedWidth(200)
            slider.setValue(int(self.cfg[key]))
            value_lbl = QLabel(fmt(int(self.cfg[key])))
            value_lbl.setObjectName("sliderValue")
            value_lbl.setFixedWidth(64)
            slider.valueChanged.connect(
                lambda v: value_lbl.setText(fmt(v)))
            slider.sliderReleased.connect(
                lambda: self.set_setting(key, slider.value()))
            lay.addWidget(slider)
            lay.addWidget(value_lbl)

            def refresh():
                slider.setValue(int(self.cfg[key]))
                value_lbl.setText(fmt(int(self.cfg[key])))
            self._refreshers.append(refresh)
            return box

        def _combo(self, key, options):
            combo = QComboBox()
            combo.setObjectName("optCombo")
            combo.setCursor(Qt.PointingHandCursor)
            for value, label in options:
                combo.addItem(label, value)
            combo.setCurrentIndex(
                max(0, [v for v, _ in options].index(self.cfg[key])
                    if self.cfg[key] in [v for v, _ in options] else 0))
            combo.currentIndexChanged.connect(
                lambda _i: self.set_setting(key, combo.currentData()))

            def refresh():
                values = [v for v, _ in options]
                if self.cfg[key] in values:
                    combo.setCurrentIndex(values.index(self.cfg[key]))
            self._refreshers.append(refresh)
            return combo

        def _accent_swatches(self):
            box = QWidget()
            lay = QHBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(10)
            buttons = {}
            for key, acc in ACCENTS.items():
                btn = QPushButton("✓" if self.cfg["accent"] == key else "")
                btn.setFixedSize(40, 40)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(acc["label"])
                btn.clicked.connect(
                    lambda _=False, k=key: self.set_setting("accent", k))
                buttons[key] = btn
                lay.addWidget(btn)

            def refresh():
                for key, btn in buttons.items():
                    acc = ACCENTS[key]
                    selected = self.cfg["accent"] == key
                    btn.setText("✓" if selected else "")
                    btn.setStyleSheet(
                        f"QPushButton{{background:{acc['main']};"
                        f"color:{acc['on']};border-radius:20px;"
                        f"font-size:16px;font-weight:800;border:"
                        f"{'3px solid ' + self.palette()['ink'] if selected else '3px solid transparent'};}}"
                        f"QPushButton:hover{{background:{acc['hover']};}}")
            self._refreshers.append(refresh)
            self._accent_refresh = refresh
            refresh()
            return box

        # ---------------------------------------------------------- 设置页
        def _build_settings_page(self):
            page = QFrame()
            page.setObjectName("mainArea")
            outer = QVBoxLayout(page)
            outer.setContentsMargins(38, 34, 38, 26)
            outer.setSpacing(0)
            heading = QLabel("设置")
            heading.setObjectName("heading")
            outer.addWidget(heading)
            outer.addSpacing(6)
            sub = QLabel("改动实时生效并自动保存，下次启动恢复。")
            sub.setObjectName("resultInfo")
            outer.addWidget(sub)
            outer.addSpacing(18)

            scroll = QScrollArea()
            scroll.setObjectName("settingsScroll")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            content = QWidget()
            content.setObjectName("settingsContent")
            lay = QVBoxLayout(content)
            lay.setContentsMargins(0, 0, 14, 0)
            lay.setSpacing(18)

            # ---- 外观
            sec = self._section(lay, "外观")
            self._row(sec, "主题", "深塘青暗色 / 浅色档案柜 / 跟随系统",
                      self._segmented("theme", [("dark", "深塘青暗色"),
                                                ("light", "浅色档案柜"),
                                                ("system", "跟随系统")]))
            self._row(sec, "强调色", "按钮、选中态与相关度条的颜色",
                      self._accent_swatches())
            self._row(sec, "字体大小", "",
                      self._segmented("font_size", [("small", "小"),
                                                    ("medium", "中"),
                                                    ("large", "大")]))
            self._row(sec, "结果卡片密度", "紧凑模式一屏看更多结果",
                      self._segmented("card_density",
                                      [("comfortable", "舒适"),
                                       ("compact", "紧凑")]))
            toggles = QHBoxLayout()
            toggles.setSpacing(22)
            for key, label in [("show_snippet", "显示摘要"),
                               ("show_full_path", "完整路径"),
                               ("show_relevance", "相关度条"),
                               ("show_mtime", "修改时间")]:
                toggles.addWidget(self._switch(key, label))
            toggles.addStretch(1)
            self._row(sec, "卡片显示内容", "", self._wrap(toggles))

            # ---- 搜索
            sec = self._section(lay, "搜索")
            self._row(sec, "每页结果数", "",
                      self._segmented("result_limit", [(10, "10"),
                                                       (20, "20"),
                                                       (50, "50")]))
            self._row(sec, "输入防抖延迟", "停打多久后自动搜索，0 = 立即",
                      self._slider("debounce_ms", 0, 1000, 20,
                                   lambda v: f"{v} ms"))
            self._row(sec, "相关度最低阈值", "低于此相关度的结果不显示",
                      self._slider("min_relevance", 0, 90, 5,
                                   lambda v: f"{v}%"))
            self._row(sec, "默认文件类型过滤", "每次搜索只看这一类",
                      self._combo("default_category", CATEGORY_OPTIONS))
            self.every_check2 = self._switch(
                "everything_enabled", "Everything 补充文件名结果")
            self.every_check2.setEnabled(self.everything_info["found"])
            self._row(sec, "Everything 补充",
                      self.everything_info["hint"], self.every_check2)

            # ---- 搜索内容（v0.6.0）
            sec = self._section(lay, "搜索内容")
            self._row(sec, "同义词扩展",
                      "搜「照片」也能找到写着「图片」的文件，"
                      "「文档≈文件」「海边≈海岸」等",
                      self._switch("synonyms_enabled", "同义词扩展"))
            self._row(sec, "拼音搜索",
                      "用拼音首字母或全拼找中文文件名，如 oz / ouzhou",
                      self._switch("pinyin_enabled", "拼音搜索"))
            self._row(sec, "模糊匹配",
                      "打错一个字也能找到，如把「海岸」打成「海安」",
                      self._switch("fuzzy_enabled", "模糊匹配"))
            self._row(sec, "文件名权重", "越高越优先文件名命中的结果",
                      self._slider("name_weight", 1, 10, 1,
                                   lambda v: f"{v}"))
            self._row(sec, "正文权重", "越高越优先正文内容命中的结果",
                      self._slider("body_weight", 1, 5, 1,
                                   lambda v: f"{v}"))
            self._row(sec, "新文件加权",
                      "最近修改的文件排名更靠前（30 天衰减）",
                      self._switch("recent_boost_enabled", "新文件优先"))
            self._row(sec, "时间意图识别",
                      "识别「上个月 / 昨天 / 最近」并按时间加权",
                      self._switch("time_intent_enabled", "识别时间词"))
            self._row(sec, "类型意图识别",
                      "识别「图片 / 文档 / 表格」等类型词并加权",
                      self._switch("type_intent_enabled", "识别类型词"))
            self._row(sec, "精确短语优先",
                      "用引号括住的短语或整句完整命中时置顶",
                      self._switch("exact_phrase_enabled", "短语置顶"))

            # ---- 索引内容（v0.6.0）
            sec = self._section(lay, "索引内容")
            extract_toggles = QHBoxLayout()
            extract_toggles.setSpacing(18)
            for key, label in [("extract_docs", "文档 docx/xlsx"),
                               ("extract_pdf", "PDF"),
                               ("extract_code", "代码"),
                               ("extract_text", "文本/日志")]:
                extract_toggles.addWidget(self._switch(key, label))
            extract_toggles.addStretch(1)
            self._row(sec, "正文提取", "关掉的分组只索引文件名，"
                      "不读正文（改动后自动重扫生效）",
                      self._wrap(extract_toggles))
            self._row(sec, "图片元数据索引",
                      "索引图片尺寸/横竖图/高清标记，可搜「横图」「高清大图」",
                      self._switch("image_meta", "图片元数据"))
            self._row(sec, "摘要长度", "结果卡片内容摘要的截取长度",
                      self._segmented("snippet_length",
                                      [("short", "短"), ("medium", "中"),
                                       ("long", "长")]))
            self._row(sec, "摘要显示行数", "",
                      self._segmented("snippet_lines",
                                      [(1, "1 行"), (2, "2 行"),
                                       (3, "3 行"), (4, "4 行")]))
            self._row(sec, "索引隐藏文件",
                      "把以 . 开头的隐藏文件/文件夹也纳入索引",
                      self._switch("index_hidden", "索引隐藏文件"))
            self._row(sec, "跟随符号链接",
                      "索引符号链接指向的文件/文件夹（注意循环链接）",
                      self._switch("follow_symlinks", "跟随符号链接"))

            # ---- 结果与行为（v0.6.0）
            sec = self._section(lay, "结果与行为")
            self._row(sec, "双击 / 回车动作", "双击结果或按回车时做什么",
                      self._combo("double_click_action",
                                  [("open_file", "打开文件"),
                                   ("open_folder", "打开所在文件夹"),
                                   ("copy_path", "复制路径")]))
            self._row(sec, "打开文件前确认",
                      "打开前先弹窗确认，防误点",
                      self._switch("confirm_before_open", "打开前确认"))
            self._row(sec, "搜索历史",
                      "回车搜索后记录，搜索框下拉可点选重搜",
                      self._switch("search_history_enabled", "记录历史"))
            self._row(sec, "历史条数上限", "",
                      self._segmented("search_history_limit",
                                      [(10, "10"), (20, "20"),
                                       (50, "50")]))
            clear_history_btn = QPushButton("清除搜索历史")
            clear_history_btn.setObjectName("dangerBtn")
            clear_history_btn.setCursor(Qt.PointingHandCursor)
            clear_history_btn.clicked.connect(self.clear_history)
            history_row = QHBoxLayout()
            history_row.addWidget(clear_history_btn)
            history_row.addStretch(1)
            sec.addLayout(history_row)
            self._row(sec, "最近打开记录",
                      "主界面空状态显示最近打开的文件，可点开",
                      self._switch("recent_open_enabled", "显示最近打开"))
            self._row(sec, "重复文件提示",
                      "结果中同名同大小的文件标「疑似重复」",
                      self._switch("duplicate_hint_enabled", "重复提示"))

            # ---- 索引与读盘
            sec = self._section(lay, "索引与读盘")
            folder_head = QHBoxLayout()
            fl = QLabel("索引文件夹")
            fl.setObjectName("settingLabel")
            folder_head.addWidget(fl)
            folder_head.addStretch(1)
            add2 = QPushButton("＋ 添加文件夹")
            add2.setObjectName("ghostBtn")
            add2.setCursor(Qt.PointingHandCursor)
            add2.clicked.connect(self.add_folder)
            folder_head.addWidget(add2)
            sec.addLayout(folder_head)
            self.folder_box2 = QVBoxLayout()
            self.folder_box2.setSpacing(8)
            sec.addLayout(self.folder_box2)
            self.watch_check2 = self._switch("watch_enabled",
                                             "后台监听文件变化")
            self._row(sec, "后台监听", "文件增删改后自动增量更新索引",
                      self.watch_check2)
            self._row(sec, "轮询间隔", "没装 watchdog 时的 stat 比对间隔",
                      self._segmented("poll_interval", [(10, "10 秒"),
                                                        (30, "30 秒"),
                                                        (60, "1 分钟"),
                                                        (300, "5 分钟")]))
            self._row(sec, "启动时自动预索引",
                      "关闭后启动不读盘，点「立即预索引」手动开始",
                      self._switch("auto_preindex", "自动预索引"))
            self._row(sec, "单文件最大索引体积",
                      "超过的文件只索引文件名，不读正文",
                      self._combo("max_file_mb",
                                  [(5, "5 MB"), (10, "10 MB"),
                                   (25, "25 MB"), (50, "50 MB"),
                                   (100, "100 MB"), (250, "250 MB"),
                                   (500, "500 MB")]))
            self.ignore_dirs_edit = QLineEdit(self.cfg["ignore_dirs"])
            self.ignore_dirs_edit.setObjectName("optEdit")
            self.ignore_dirs_edit.setFixedWidth(340)
            self._row(sec, "忽略文件夹名", "逗号分隔，索引时跳过这些目录",
                      self.ignore_dirs_edit)
            self.ignore_exts_edit = QLineEdit(self.cfg["ignore_exts"])
            self.ignore_exts_edit.setObjectName("optEdit")
            self.ignore_exts_edit.setFixedWidth(340)
            self._row(sec, "忽略扩展名", "逗号分隔，如 .tmp,.log",
                      self.ignore_exts_edit)
            self.ignore_dirs_edit.setCursorPosition(0)
            self.ignore_exts_edit.setCursorPosition(0)
            self._refreshers.append(lambda: (
                self.ignore_dirs_edit.setText(self.cfg["ignore_dirs"]),
                self.ignore_dirs_edit.setCursorPosition(0),
                self.ignore_exts_edit.setText(self.cfg["ignore_exts"]),
                self.ignore_exts_edit.setCursorPosition(0)))
            btn_row = QHBoxLayout()
            btn_row.setSpacing(12)
            apply_ignore = QPushButton("应用忽略规则并重扫")
            apply_ignore.setObjectName("ghostBtn")
            apply_ignore.setCursor(Qt.PointingHandCursor)
            apply_ignore.clicked.connect(self.apply_ignore_rules)
            btn_row.addWidget(apply_ignore)
            preindex_btn = QPushButton("立即预索引")
            preindex_btn.setObjectName("ghostBtn")
            preindex_btn.setCursor(Qt.PointingHandCursor)
            preindex_btn.clicked.connect(
                lambda: self.indexer.request_preindex())
            btn_row.addWidget(preindex_btn)
            clear_btn = QPushButton("清除索引缓存")
            clear_btn.setObjectName("dangerBtn")
            clear_btn.setCursor(Qt.PointingHandCursor)
            clear_btn.clicked.connect(self.clear_cache)
            btn_row.addWidget(clear_btn)
            btn_row.addStretch(1)
            sec.addLayout(btn_row)

            # ---- 快捷键
            sec = self._section(lay, "快捷键")
            self._row(sec, "聚焦搜索框", "在窗口内按下即跳到搜索框",
                      self._combo("focus_shortcut",
                                  [("Ctrl+K", "Ctrl + K"),
                                   ("Ctrl+F", "Ctrl + F"),
                                   ("Alt+Space", "Alt + 空格")]))
            help_lbl = QLabel(
                "Esc：清空搜索 / 返回搜索页　·　↓：从搜索框跳到结果列表\n"
                "回车 / 双击：打开文件　·　右键：打开所在文件夹、复制路径")
            help_lbl.setObjectName("settingHint")
            help_lbl.setWordWrap(True)
            sec.addWidget(help_lbl)

            # ---- 关于
            sec = self._section(lay, "关于")
            about = QLabel(
                f"蛙找 WaFind v{VERSION} · 蛙小满出品<br>"
                f'开源地址（占位，待发布）：<a href="{GITHUB_URL}">'
                f"{GITHUB_URL}</a><br>"
                "隐私：全本地运行，不联网、不上报、不需要账号；"
                "索引与配置只存在你电脑的 ~/.wafind/ 里，"
                "只读取你主动添加的文件夹。")
            about.setTextFormat(Qt.RichText)
            self.about_lbl = about
            about.setObjectName("settingHint")
            about.setWordWrap(True)
            about.setOpenExternalLinks(True)
            sec.addWidget(about)
            restore = QPushButton("恢复默认设置")
            restore.setObjectName("dangerBtn")
            restore.setCursor(Qt.PointingHandCursor)
            restore.clicked.connect(self.restore_defaults)
            restore_row = QHBoxLayout()
            restore_row.addWidget(restore)
            restore_row.addStretch(1)
            sec.addLayout(restore_row)

            lay.addStretch(1)
            scroll.setWidget(content)
            outer.addWidget(scroll, 1)
            return page

        @staticmethod
        def _wrap(layout):
            widget = QWidget()
            widget.setLayout(layout)
            return widget

        # ------------------------------------------------------ 外观应用
        def apply_appearance(self):
            """按主题/强调色/字号重刷全窗 QSS，实时生效不用重启。"""
            p, a = self.palette(), self.accent()
            theme = self.theme_name()
            rel_text = a["text_dark" if theme == "dark" else "text_light"]
            sel = a["sel_dark" if theme == "dark" else "sel_light"]
            fs = self.fs
            self.avatar.ring = a["main"]
            self.avatar.update()
            self.setStyleSheet(f"""
                QWidget {{ font-family:"Microsoft YaHei UI","PingFang SC",
                           "Noto Sans CJK SC",sans-serif; color:{p['ink']}; }}
                QLabel {{ background:transparent; }}
                #sidebar {{ background:{p['sidebar']}; }}
                #sideTitle {{ color:{p['sidebar_text']};
                              font-size:{fs(27)}px; font-weight:800; }}
                #sideSub {{ color:{p['sidebar_sub']}; font-size:{fs(13)}px; }}
                #statusCard {{ background:{p['sidebar_card']};
                               border-radius:16px; }}
                #statusTitle {{ color:{p['sidebar_text']};
                                font-size:{fs(14.5)}px; font-weight:700; }}
                #statusDetail {{ color:{p['sidebar_sub']};
                                 font-size:{fs(12)}px; }}
                #progress {{ background:{p['sidebar_line']}; border:none;
                             border-radius:3px; }}
                #progress::chunk {{ background:{a['main']};
                                    border-radius:3px; }}
                #sideHead {{ color:{p['sidebar_text']};
                             font-size:{fs(13.5)}px; font-weight:700; }}
                #addBtn {{ background:{a['main']}; color:{a['on']};
                           border:none; border-radius:9px;
                           padding:5px 13px; font-size:{fs(12.5)}px;
                           font-weight:700; }}
                #addBtn:hover {{ background:{a['hover']}; }}
                #folderRow {{ background:{p['sidebar_card']};
                              border-radius:11px; }}
                #folderRowSettings {{ background:{p['seg_bg']};
                                      border-radius:11px; }}
                #folderName {{ color:{p['sidebar_text']};
                               font-size:{fs(13)}px; font-weight:600; }}
                #folderNameSettings {{ color:{p['ink']};
                                       font-size:{fs(13)}px;
                                       font-weight:600; }}
                #removeBtn {{ background:transparent;
                              color:{p['sidebar_sub']}; border:none;
                              font-size:13px; border-radius:7px; }}
                #removeBtn:hover {{ background:{p['sidebar_line']};
                                    color:{p['sidebar_text']}; }}
                #sideCheck {{ color:{p['sidebar_text']};
                              font-size:{fs(13)}px; spacing:8px; }}
                #sideCheck::indicator {{ width:18px; height:18px;
                    border-radius:5px; border:1.5px solid {p['check_border']};
                    background:transparent; }}
                #sideCheck::indicator:checked {{ background:{a['main']};
                    border-color:{a['main']}; }}
                #sideCheck:disabled {{ color:{p['sidebar_hint']}; }}
                #sideHint {{ color:{p['sidebar_hint']};
                             font-size:{fs(11.5)}px; }}
                #settingsBtn {{ background:{p['sidebar_card']};
                    color:{p['sidebar_text']}; border:none;
                    border-radius:12px; padding:11px;
                    font-size:{fs(14)}px; font-weight:700; }}
                #settingsBtn:hover {{ background:{p['sidebar_line']}; }}
                #mainArea {{ background:{p['bg']}; }}
                #heading {{ color:{p['ink']}; font-size:{fs(24)}px;
                            font-weight:800; }}
                #searchEdit {{ background:{p['input']};
                    border:2px solid {p['line']}; border-radius:17px;
                    padding:0 20px; font-size:{fs(16)}px; color:{p['ink']}; }}
                #searchEdit:focus {{ border-color:{a['main']}; }}
                #searchBtn {{ background:{a['main']}; color:{a['on']};
                    border:none; border-radius:17px;
                    font-size:{fs(16)}px; font-weight:800; }}
                #searchBtn:hover {{ background:{a['hover']}; }}
                #chip {{ background:{p['card']}; color:{p['sub']};
                    border:1.5px solid {p['line']}; border-radius:15px;
                    padding:6px 15px; font-size:{fs(12.5)}px; }}
                #chip:hover {{ border-color:{a['main']}; color:{p['ink']}; }}
                #resultInfo {{ color:{p['sub']}; font-size:{fs(12.5)}px; }}
                #emptyLabel {{ color:{p['sub']}; font-size:{fs(14.5)}px; }}
                QFrame#card {{ background:{p['card']};
                    border:1px solid {p['line']}; border-radius:16px; }}
                QFrame#card[selected="true"] {{ background:{sel};
                    border:1.5px solid {a['main']}; }}
                #cardName {{ color:{p['ink']}; font-size:{fs(15)}px;
                             font-weight:600; }}
                #dupBadge {{ background:#FBE8E8; color:#A03A3A;
                    border-radius:8px; padding:2px 9px;
                    font-size:{fs(11)}px; font-weight:700; }}
                #recentBtn {{ background:{p['card']}; color:{p['ink']};
                    border:1.5px solid {p['line']}; border-radius:12px;
                    padding:9px 16px; font-size:{fs(13)}px;
                    text-align:left; }}
                #recentBtn:hover {{ border-color:{a['main']}; }}
                #cardSnippet {{ color:{p['sub']}; font-size:{fs(12.5)}px; }}
                #cardMeta {{ color:{p['faint']}; font-size:{fs(11.5)}px; }}
                #relPct {{ color:{rel_text}; font-size:{fs(14)}px;
                           font-weight:700; }}
                #relBar {{ background:{p['line']}; border:none;
                           border-radius:3px; }}
                #relBar::chunk {{ background:{a['main']};
                                  border-radius:3px; }}
                QListWidget {{ background:transparent; border:none;
                               outline:none; }}
                QListWidget::item {{ border:none; background:transparent;
                                     padding:5px 2px; }}
                QListWidget::item:selected {{ background:transparent; }}
                QScrollBar:vertical {{ background:transparent; width:10px; }}
                QScrollBar::handle:vertical {{ background:{p['scroll']};
                    border-radius:5px; min-height:40px; }}
                QScrollBar::add-line:vertical,
                QScrollBar::sub-line:vertical {{ height:0; }}
                #settingsScroll, #settingsContent {{ background:transparent;
                                                     border:none; }}
                #sectionCard {{ background:{p['card']};
                    border:1px solid {p['line']}; border-radius:18px; }}
                #sectionTitle {{ color:{p['ink']}; font-size:{fs(16)}px;
                                 font-weight:800; }}
                #settingLabel {{ color:{p['ink']}; font-size:{fs(13.5)}px;
                                 font-weight:600; }}
                #settingHint {{ color:{p['sub']}; font-size:{fs(12)}px; }}
                #segBox {{ background:{p['seg_bg']}; border-radius:12px; }}
                #segBtn {{ background:transparent; color:{p['sub']};
                    border:none; border-radius:9px; padding:7px 14px;
                    font-size:{fs(12.5)}px; font-weight:600; }}
                #segBtn:hover {{ color:{p['ink']}; }}
                #segBtn:checked {{ background:{a['main']}; color:{a['on']}; }}
                #optCheck {{ color:{p['ink']}; font-size:{fs(13)}px;
                             spacing:8px; }}
                #optCheck::indicator {{ width:18px; height:18px;
                    border-radius:5px; border:1.5px solid {p['check_border']};
                    background:transparent; }}
                #optCheck::indicator:checked {{ background:{a['main']};
                    border-color:{a['main']}; }}
                #optCheck:disabled {{ color:{p['faint']}; }}
                #optCombo {{ background:{p['input']}; color:{p['ink']};
                    border:1.5px solid {p['line']}; border-radius:10px;
                    padding:7px 12px; font-size:{fs(13)}px; min-width:130px; }}
                #optCombo::drop-down {{ border:none; width:24px; }}
                QComboBox QAbstractItemView {{ background:{p['card']};
                    color:{p['ink']}; border:1px solid {p['line']};
                    selection-background-color:{sel}; outline:none; }}
                #optEdit {{ background:{p['input']}; color:{p['ink']};
                    border:1.5px solid {p['line']}; border-radius:10px;
                    padding:8px 12px; font-size:{fs(12.5)}px; }}
                #optEdit:focus {{ border-color:{a['main']}; }}
                QSlider::groove:horizontal {{ height:6px; border-radius:3px;
                    background:{p['line']}; }}
                QSlider::handle:horizontal {{ width:18px; height:18px;
                    margin:-6px 0; border-radius:9px;
                    background:{a['main']}; }}
                QSlider::sub-page:horizontal {{ background:{a['main']};
                    border-radius:3px; }}
                #sliderValue {{ color:{p['ink']}; font-size:{fs(13)}px;
                                font-weight:700; }}
                #ghostBtn {{ background:transparent; color:{p['ink']};
                    border:1.5px solid {p['line']}; border-radius:11px;
                    padding:8px 16px; font-size:{fs(13)}px;
                    font-weight:600; }}
                #ghostBtn:hover {{ border-color:{a['main']}; }}
                #dangerBtn {{ background:transparent; color:#D64545;
                    border:1.5px solid #D64545; border-radius:11px;
                    padding:8px 16px; font-size:{fs(13)}px;
                    font-weight:600; }}
                #dangerBtn:hover {{ background:#D64545; color:#FFFFFF; }}
                QMenu {{ background:{p['card']}; border:1px solid {p['line']};
                    border-radius:11px; padding:6px; font-size:{fs(13)}px; }}
                QMenu::item {{ padding:8px 22px; border-radius:7px;
                               color:{p['ink']}; }}
                QMenu::item:selected {{ background:{sel}; }}
            """)
            if hasattr(self, "_accent_refresh"):
                self._accent_refresh()
            if hasattr(self, "about_lbl"):
                self.about_lbl.setText(
                    f"蛙找 WaFind v{VERSION} · 蛙小满出品<br>"
                    f'开源地址（占位，待发布）：<a href="{GITHUB_URL}" '
                    f'style="color:{rel_text};">{GITHUB_URL}</a><br>'
                    "隐私：全本地运行，不联网、不上报、不需要账号；"
                    "索引与配置只存在你电脑的 ~/.wafind/ 里，"
                    "只读取你主动添加的文件夹。")
            if self.results and self.search_edit.text().strip():
                self.do_search()

        def _save_cfg(self):
            # 首次运行的自带 demo 不落盘（exe 里是临时目录路径，存了会失效）
            cfg = dict(self.cfg)
            if self.first_run or getattr(sys, "_MEIPASS", None):
                cfg["folders"] = [f for f in cfg["folders"]
                                  if f != resource_path("demo")]
            save_config(cfg)

        # ------------------------------------------------------ 设置生效
        def set_setting(self, key, value):
            """改一项设置：保存 + 实时生效 + 同步重复控件。"""
            if self.cfg.get(key) == value:
                return
            self.cfg[key] = value
            self._save_cfg()
            if key in ("theme", "accent", "font_size", "card_density",
                       "show_snippet", "show_full_path", "show_relevance",
                       "show_mtime"):
                self.apply_appearance()
            elif key == "debounce_ms":
                self._debounce.setInterval(int(value))
            elif key in ("result_limit", "min_relevance",
                         "default_category", "everything_enabled",
                         "synonyms_enabled", "pinyin_enabled",
                         "fuzzy_enabled", "name_weight", "body_weight",
                         "recent_boost_enabled", "time_intent_enabled",
                         "type_intent_enabled", "exact_phrase_enabled",
                         "snippet_length", "snippet_lines",
                         "duplicate_hint_enabled"):
                # 搜索内容设置：重建 Searcher 并按新规则重搜
                self.searcher = None
                if self.search_edit.text().strip():
                    self.do_search()
            elif key in ("extract_docs", "extract_pdf", "extract_code",
                         "extract_text", "image_meta", "index_hidden",
                         "follow_symlinks"):
                # 索引内容设置：按新选项重扫（指纹变化强制重读）
                self.indexer.set_options(
                    extract_options=extract_options_from_config(self.cfg),
                    reindex=True)
                self.status_title.setText("按新索引设置重扫中…")
            elif key in ("search_history_enabled",
                         "search_history_limit"):
                self._refresh_history()
            elif key == "recent_open_enabled":
                self._refresh_recent()
            elif key == "watch_enabled":
                for check in (self.watch_check, self.watch_check2):
                    check.blockSignals(True)
                    check.setChecked(bool(value))
                    check.blockSignals(False)
                if value:
                    self.indexer.resume()
                else:
                    self.indexer.pause()
            elif key == "poll_interval":
                self.indexer.set_options(poll_interval=int(value))
            elif key == "max_file_mb":
                self.indexer.set_options(max_file_mb=int(value))
            elif key == "focus_shortcut":
                self._apply_focus_shortcut()
            if key == "everything_enabled":
                for check in (self.every_check, self.every_check2):
                    check.blockSignals(True)
                    check.setChecked(bool(value)
                                     and self.everything_info["found"])
                    check.blockSignals(False)

        def _apply_focus_shortcut(self):
            if self._focus_shortcut is not None:
                self._focus_shortcut.setEnabled(False)
                self._focus_shortcut.deleteLater()
            self._focus_shortcut = QShortcut(
                QKeySequence(self.cfg["focus_shortcut"]), self,
                activated=lambda: (self.stack.setCurrentIndex(0),
                                   self.settings_btn.setText("⚙  设置"),
                                   self.search_edit.setFocus(),
                                   self.search_edit.selectAll()))

        def apply_ignore_rules(self):
            self.cfg["ignore_dirs"] = self.ignore_dirs_edit.text().strip()
            self.cfg["ignore_exts"] = self.ignore_exts_edit.text().strip()
            self._save_cfg()
            self.indexer.set_options(
                ignore_dirs=self.cfg["ignore_dirs"],
                ignore_exts=self.cfg["ignore_exts"], reindex=True)
            self.status_title.setText("按新忽略规则重扫中…")

        def clear_cache(self):
            answer = QMessageBox.question(
                self, "清除索引缓存",
                "确定清除全部索引缓存吗？\n"
                "清除后会立即按当前设置重新预索引，不会删除你的任何文件。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            removed = self.idx.clear()
            self.searcher = None
            self.results = []
            self.list.clear()
            self._show_empty(f"已清除 {removed} 条索引缓存，正在重新预读盘…")
            self.indexer.request_preindex()

        def restore_defaults(self):
            answer = QMessageBox.question(
                self, "恢复默认设置",
                "确定恢复全部默认设置吗？\n"
                "索引文件夹会保留，其余设置回到出厂状态。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            folders = self.cfg["folders"]
            self.cfg = dict(DEFAULT_CONFIG)
            self.cfg["folders"] = folders
            self._save_cfg()
            for refresh in self._refreshers:
                refresh()
            for check, key in [(self.watch_check, "watch_enabled"),
                               (self.every_check, "everything_enabled")]:
                check.blockSignals(True)
                check.setChecked(bool(self.cfg[key])
                                 and (key != "everything_enabled"
                                      or self.everything_info["found"]))
                check.blockSignals(False)
            self._debounce.setInterval(self.cfg["debounce_ms"])
            self._apply_focus_shortcut()
            self.searcher = None
            self._refresh_history()
            self._refresh_recent()
            self.indexer.set_options(
                poll_interval=self.cfg["poll_interval"],
                ignore_dirs=self.cfg["ignore_dirs"],
                ignore_exts=self.cfg["ignore_exts"],
                max_file_mb=self.cfg["max_file_mb"], reindex=True,
                extract_options=extract_options_from_config(self.cfg))
            if self.cfg["watch_enabled"]:
                self.indexer.resume()
            else:
                self.indexer.pause()
            self.apply_appearance()

        # ---------------------------------------------------------- 索引
        def _start_indexer(self):
            self.indexer = BackgroundIndexer(
                self.idx, self.cfg["folders"],
                poll_interval=self.cfg["poll_interval"],
                on_status=lambda st: self.bridge.status.emit(st),
                auto_preindex=self.cfg["auto_preindex"],
                ignore_dirs=self.cfg["ignore_dirs"],
                ignore_exts=self.cfg["ignore_exts"],
                max_file_mb=self.cfg["max_file_mb"],
                extract_options=extract_options_from_config(self.cfg))
            if not self.cfg["watch_enabled"]:
                self.indexer.pause()
            self.indexer.start()
            if not self.cfg["auto_preindex"]:
                self.status_title.setText("等待手动预索引")
                self.status_detail.setText(
                    f"已索引 {self.idx.count()} 个文件 · "
                    "自动预索引已关闭（设置里可立即预索引）")
                self.progress.setRange(0, 1)
                self.progress.setValue(0)

        def on_status(self, st):
            self.phase = st.get("phase", self.phase)
            indexed = st.get("indexed", 0)
            last = st.get("last_update")
            last_txt = (datetime.fromtimestamp(last).strftime("%H:%M:%S")
                        if last else "—")
            if self.phase == "preindex":
                self.status_title.setText("预读盘中…")
                self.status_detail.setText(
                    f"{st.get('message') or '正在提前建索引'}"
                    f"\n已可搜 {indexed} 个文件")
                self.progress.setRange(0, 0)
            elif self.phase == "idle":
                self.status_title.setText("等待手动预索引")
                self.status_detail.setText(
                    f"已索引 {indexed} 个文件 · 自动预索引已关闭")
                self.progress.setRange(0, 1)
                self.progress.setValue(0)
            elif self.phase == "paused":
                self.status_title.setText("监听已暂停")
                self.status_detail.setText(
                    f"已索引 {indexed} 个文件 · 上次更新 {last_txt}")
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            else:
                mode = ("事件监听" if st.get("watch_mode") == "watchdog"
                        else "轮询监听")
                self.status_title.setText("已就绪，监听中")
                self.status_detail.setText(
                    f"已索引 {indexed} 个文件 · {mode}"
                    f"\n上次更新 {last_txt}")
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            self.searcher = None
            if self.search_edit.text().strip() \
                    and self.stack.currentIndex() == 0:
                self._debounce.start()

        def _folder_row(self, folder, in_settings):
            row = QFrame()
            row.setObjectName("folderRowSettings" if in_settings
                              else "folderRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(13, 9, 8, 9)
            rl.setSpacing(6)
            name = QLabel(os.path.basename(folder.rstrip("\\/")) or folder)
            name.setObjectName("folderNameSettings" if in_settings
                               else "folderName")
            name.setToolTip(folder)
            rl.addWidget(name, 1)
            if in_settings:
                path_lbl = QLabel(folder)
                path_lbl.setObjectName("settingHint")
                rl.addWidget(path_lbl)
            rm = QPushButton("✕")
            rm.setObjectName("removeBtn")
            rm.setFixedSize(26, 26)
            rm.setCursor(Qt.PointingHandCursor)
            rm.setToolTip("移除（不删文件）")
            rm.clicked.connect(
                lambda _=False, f=folder: self.remove_folder(f))
            rl.addWidget(rm)
            return row

        def _refresh_folder_lists(self):
            for box, in_settings in [(self.folder_box, False),
                                     (self.folder_box2, True)]:
                while box.count():
                    item = box.takeAt(0)
                    if item.widget():
                        item.widget().deleteLater()
                for folder in self.cfg["folders"]:
                    box.addWidget(self._folder_row(folder, in_settings))
            if self.first_run:
                tip = QLabel("这是自带演示文件夹。点「添加」把你的"
                             "文档、图片文件夹加进来。")
                tip.setObjectName("sideHint")
                tip.setWordWrap(True)
                self.folder_box.addWidget(tip)

        def _save_and_reindex(self):
            self.first_run = False
            self._save_cfg()
            self._refresh_folder_lists()
            self.indexer.set_folders(self.cfg["folders"])

        def add_folder(self):
            folder = QFileDialog.getExistingDirectory(self, "选择要索引的文件夹")
            if folder and folder not in self.cfg["folders"]:
                self.cfg["folders"].append(folder)
                self._save_and_reindex()

        def remove_folder(self, folder):
            self.cfg["folders"] = [f for f in self.cfg["folders"]
                                    if f != folder]
            self._save_and_reindex()

        # ---------------------------------------------------------- 搜索
        def _use_example(self, text):
            self.search_edit.setText(text)
            self._commit_search()

        def _clear_search(self):
            self.search_edit.clear()
            self.search_edit.setFocus()

        def _commit_search(self):
            """回车/按钮/示例/历史点选触发的明确搜索：记历史后搜索。"""
            query = self.search_edit.text().strip()
            if query and self.cfg["search_history_enabled"]:
                record_search(query,
                              limit=self.cfg["search_history_limit"])
                self._refresh_history()
            self.do_search()

        def _refresh_history(self):
            if self.cfg["search_history_enabled"]:
                history = load_state()["search_history"][
                    :self.cfg["search_history_limit"]]
            else:
                history = []
            self._history_model.setStringList(history)

        def clear_history(self):
            clear_search_history()
            self._refresh_history()

        def _refresh_recent(self):
            while self.recent_box.count():
                item = self.recent_box.takeAt(0)
                if item.widget():
                    item.widget().hide()  # 立即隐藏，deleteLater 是延迟的
                    item.widget().deleteLater()
            if not self.cfg["recent_open_enabled"] \
                    or self.search_edit.text().strip():
                return
            recent = [p for p in load_state()["recent_open"]
                      if os.path.exists(p)][:5]
            if not recent:
                return
            head = QLabel("最近打开")
            head.setObjectName("resultInfo")
            self.recent_box.addWidget(head)
            for path in recent:
                btn = QPushButton(
                    f"{os.path.basename(path)}"
                    f"　·　{os.path.dirname(path)}")
                btn.setObjectName("recentBtn")
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(
                    lambda _=False, p=path: self._activate_path(p))
                self.recent_box.addWidget(btn)

        def _on_text_changed(self, text):
            if len(text.strip()) >= 2:
                if self.cfg["debounce_ms"] == 0:
                    self.do_search()
                else:
                    self._debounce.start()
            elif not text.strip():
                self.results = []
                self.list.clear()
                self.result_info.setText("")
                self._show_empty("描述一句想找的文件，或点上面的示例试试。")

        def _show_empty(self, text):
            self.empty.setText(text)
            self.empty.show()
            self.list.hide()
            self._refresh_recent()

        def do_search(self):
            query = self.search_edit.text().strip()
            if not query:
                return
            if self.searcher is None:
                self.searcher = Searcher(self.idx.all_files(),
                                         options=self.cfg)
            results, q = self.searcher.search(
                query, limit=self.cfg["result_limit"],
                min_relevance=self.cfg["min_relevance"],
                category_filter=self.cfg["default_category"])
            if self.cfg["everything_enabled"] \
                    and self.everything_info["found"]:
                seen = {r["path"] for r in results}
                for r in everything_search(query,
                                           self.everything_info["path"]):
                    if r["path"] in seen:
                        continue
                    if self.cfg["default_category"] != "all" \
                            and r["category"] != self.cfg["default_category"]:
                        continue
                    if r["relevance"] < self.cfg["min_relevance"]:
                        continue
                    results.append(r)
                results = results[:self.cfg["result_limit"]]
            self.results = results
            self.list.clear()
            terms = q["terms"]
            pal, acc, theme = self.palette(), self.accent(), self.theme_name()
            for r in results:
                item = QListWidgetItem()
                card = ResultCard(r, terms, self.cfg, pal, acc, theme)
                item.setSizeHint(card.sizeHint())
                item.setData(Qt.UserRole, r)
                self.list.addItem(item)
                self.list.setItemWidget(item, card)
            intent = []
            if q["category"]:
                intent.append("类型已识别")
            if q["time"]:
                intent.append(q["time"][2])
            if self.cfg["default_category"] != "all":
                label = dict(CATEGORY_OPTIONS)[self.cfg["default_category"]]
                intent.append(label)
            suffix = f" · {' · '.join(intent)}" if intent else ""
            if results:
                action_label = {"open_file": "双击打开",
                                "open_folder": "双击打开所在文件夹",
                                "copy_path": "双击复制路径"}[
                                    self.cfg["double_click_action"]]
                self.result_info.setText(
                    f"找到 {len(results)} 个结果{suffix} · "
                    f"{action_label}，右键更多")
                self.empty.hide()
                self._refresh_recent()  # 有查询时隐藏最近打开
                self.list.show()
                self.list.setCurrentRow(0)
            else:
                self.result_info.setText("")
                self._show_empty(
                    "没找到。换个说法试试，比如加上类型或时间：\n"
                    "「上个月的图片」「昨天的表格」。\n"
                    "也可以在左侧添加更多文件夹，或到设置里调低相关度阈值。")

        def _on_row_changed(self, row):
            for i in range(self.list.count()):
                card = self.list.itemWidget(self.list.item(i))
                if card:
                    card.setProperty("selected", i == row)
                    card.style().unpolish(card)
                    card.style().polish(card)

        def _activate_path(self, path, action=None):
            """按双击动作设置处理一个文件（打开/打开文件夹/复制路径），
            打开前确认与最近打开记录都在这里接线。"""
            if not path or not os.path.exists(path):
                return
            action = action or self.cfg["double_click_action"]
            if action == "copy_path":
                QApplication.clipboard().setText(path)
                self.result_info.setText(f"已复制路径：{path}")
                return
            if self.cfg["confirm_before_open"]:
                verb = ("打开文件" if action == "open_file"
                        else "打开所在文件夹")
                answer = QMessageBox.question(
                    self, verb, f"确定{verb}吗？\n{path}",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
            if action == "open_folder":
                open_folder_of(path)
            else:
                open_file(path)
            if self.cfg["recent_open_enabled"]:
                record_recent_open(path)

        def _open_item(self, item):
            r = item.data(Qt.UserRole)
            if r:
                self._activate_path(r["path"])

        def _context_menu(self, pos):
            item = self.list.itemAt(pos)
            if not item:
                return
            r = item.data(Qt.UserRole)
            menu = QMenu(self)
            menu.addAction("打开文件",
                           lambda: self._activate_path(r["path"],
                                                       "open_file"))
            menu.addAction("打开所在文件夹",
                           lambda: self._activate_path(r["path"],
                                                       "open_folder"))
            menu.addAction("复制路径",
                           lambda: self._activate_path(r["path"],
                                                       "copy_path"))
            menu.exec(self.list.mapToGlobal(pos))

        def keyPressEvent(self, event):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) \
                    and self.list.hasFocus() and self.list.currentItem():
                self._open_item(self.list.currentItem())
                return
            if event.key() == Qt.Key_Down and self.search_edit.hasFocus() \
                    and self.list.count():
                self.list.setFocus()
                self.list.setCurrentRow(0)
                return
            super().keyPressEvent(event)

        def closeEvent(self, event):
            try:
                self.indexer.stop()
            except Exception:
                pass
            super().closeEvent(event)

    return MainWindow


def main(argv=None):
    from PySide6.QtWidgets import QApplication
    app = QApplication(argv or sys.argv)
    app.setApplicationName("蛙找 WaFind")
    window = build_window()()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
