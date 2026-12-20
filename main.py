"""千千看图, an independent local image library and viewer."""

import ctypes
import os
import random
import sys
import tempfile
from pathlib import Path
from functools import partial
from PySide6.QtCore import (
    Qt,
    QTimer,
    QSettings,
    QSize,
    QPoint,
    QPropertyAnimation,
    QRect,
    QTranslator,
    QLibraryInfo,
    QUrl,
    QDir,
    QAbstractNativeEventFilter,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QPixmap,
    QDesktopServices,
    QIcon,
    QKeySequence,
)
from PySide6.QtWidgets import QFileSystemModel
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QGridLayout,
    QMenu,
    QFileDialog,
    QDialog,
    QWidget,
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QStackedWidget,
    QListWidget,
    QListWidgetItem,
    QListView,
    QAbstractItemView,
    QTreeView,
    QSplitter,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QInputDialog,
    QMessageBox,
    QGraphicsOpacityEffect,
    QSlider,
    QProgressDialog,
)
from PIL import Image, ImageOps
import images
import dialogs
import appearance
import localdata
from widgets import button, icon, style, Canvas, Home, Preferences

TITLE = localdata.PRODUCT
DEFAULTS = dict(
    wheel=0,
    double=0,
    end=3,
    order=0,
    effect=3,
    background=0,
    skin=0,
    capture_key=0,
    interval=3,
    auto=True,
    raw=False,
    classic=True,
    multiple=True,
    unique_save=True,
    thumbs=False,
    lock_zoom=False,
    overview=True,
    framebar=True,
    transparent_full=False,
    view_rotation=False,
    optimize=True,
    color=True,
    loading=True,
    pinned=False,
    pointer=False,
    loop=True,
    recent=True,
    online_check=False,
    music="",
)
DEFAULTS["global"] = False


def stored_list(settings, key):
    value = settings.value(key, [])
    return [value] if isinstance(value, str) else list(value or [])


def message(parent, exc):
    QMessageBox.warning(parent, TITLE, str(exc) or "操作未完成。")


class Hotkey(QAbstractNativeEventFilter):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.active = False

    def bind(self, enabled, key=0):
        if os.name != "nt":
            return
        if self.active and (not enabled or self.key != key):
            ctypes.windll.user32.UnregisterHotKey(None, 0x46FA)
            self.active = False
        if enabled and not self.active:
            self.key = key
            self.active = bool(
                ctypes.windll.user32.RegisterHotKey(None, 0x46FA, 0x4003, 65 + key)
            )

    def nativeEventFilter(self, event_type, event):
        if self.active and bytes(event_type) in (
            b"windows_generic_MSG",
            b"windows_dispatcher_MSG",
        ):
            from ctypes.wintypes import MSG

            m = MSG.from_address(int(event))
            if m.message == 0x312 and m.wParam == 0x46FA:
                if not QApplication.activeModalWidget():
                    QTimer.singleShot(0, self.window.capture)
                return True, 0
        return False, 0


class Viewer(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.setWindowTitle(TITLE)
        self.resize(1000, 750)
        self.setMinimumSize(820, 540)
        self.resize(
            self.size().boundedTo(
                self.screen().availableGeometry().size() - QSize(36, 72)
            )
        )
        self.setAcceptDrops(True)
        self.settings = settings if settings is not None else QSettings()
        self.config = {
            k: self.settings.value("options/" + k, v, type=type(v))
            for k, v in DEFAULTS.items()
        }
        for key, upper in {
            "order": 2,
            "effect": 6,
            "background": 3,
            "end": 3,
            "skin": 3,
            "wheel": 3,
            "capture_key": 25,
            "double": 1,
            "interval": 120,
        }.items():
            if not (int(key == "interval") <= self.config[key] <= upper):
                self.config[key] = DEFAULTS[key]
        self.recent = stored_list(self.settings, "recent")
        self.favorites = stored_list(self.settings, "favorites")
        self.tint = localdata.color(self.settings.value("customTint", ""))
        self.hotkey = Hotkey(self)
        QApplication.instance().installNativeEventFilter(self.hotkey)
        self.paths = []
        self.idx = -1
        self.photo = self.image = self.loaded_stamp = None
        self.dirty = False
        self.undo_list = []
        self.redo_list = []
        self.cache = {}
        self.slide = QTimer(self)
        self.slide.timeout.connect(self.slide_step)
        self.frames = QTimer(self)
        self.frames.setSingleShot(True)
        self.frames.timeout.connect(self.next_frame)
        self.thumbtime = QTimer(self)
        self.thumbtime.setSingleShot(True)
        self.thumbtime.timeout.connect(self.load_thumbs)
        self.stacked = QStackedWidget()
        self.home = Home(self)
        self.canvas = Canvas()
        self.canvas.turn.connect(self.turn)
        self.canvas.double.connect(
            lambda: self.manage() if self.config["double"] else self.full()
        )
        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.context_menu)
        self.build_manager()
        self.build_viewer()
        from failedview import FailedView
        self.failed_view = FailedView(self)
        for widget in (self.home, self.reader, self.manager, self.failed_view):
            self.stacked.addWidget(widget)
        center = QWidget()
        layout = self.central_grid = QGridLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stacked, 1, 0)
        layout.setRowStretch(1, 1)
        layout.addWidget(self.top(), 0, 0)
        self.setCentralWidget(center)
        self.info = QLabel()
        self.statusBar().addPermanentWidget(self.info)
        self.statusBar().showMessage("可拖入图片、文件夹、PDF 或 OFD")
        self.build_menus()
        self.update_recent()
        self.stacked.currentChanged.connect(lambda index: appearance.sync_header(self))
        self.apply_config()
        self.sync()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.config["pinned"])

    @property
    def path(self):
        return self.paths[self.idx] if 0 <= self.idx < len(self.paths) else ""

    def top(self):
        self.header = bar = QFrame()
        bar.setObjectName("bar")
        box = QHBoxLayout(bar)
        box.setContentsMargins(13, 5, 13, 5)
        box.setSpacing(4)
        logo = QLabel()
        logo.setPixmap(icon("app", n=29).pixmap(QSize(29, 29)))
        box.addWidget(logo)
        self.brand_name = name = QLabel(f" {TITLE} ")
        name.setStyleSheet("font-weight:bold;font-size:16px;color:#93e0cd")
        box.addWidget(name)
        box.addSpacing(11)
        box.addWidget(button("打开", self.pick, "open", "打开文件  Ctrl+O"))
        box.addWidget(button("管理", self.manage, "grid", "图片管理  G"))
        box.addWidget(
            button("批量工具", self.batch, "tools", "转换、压缩、命名、拼图、打印")
        )
        box.addStretch()
        self.capture_btn = button("截图", self.capture, "capture", "截取鼠标所在屏幕")
        box.addWidget(self.capture_btn)
        self.requires = []
        for caption, fn, sym, tip in [
            ("提取文字", lambda: self.smart(False), "scan", "文字识别"),
            ("编辑", self.edit, "edit", "编辑图片  E"),
            ("另存", self.save, "save", "另存为  Ctrl+S"),
        ]:
            b = button(caption, fn, sym, tip)
            box.addWidget(b)
            self.requires.append(b)
        self.header_tools = [box.itemAt(i).widget() for i in range(3, box.count())
                             if box.itemAt(i).widget() is not None]
        appearance.add_title_controls(self, box)
        return bar

    def gallery(self, strip=False):
        listing = QListWidget()
        listing.setObjectName("gallery")
        listing.setViewMode(QListView.IconMode)
        listing.setResizeMode(QListView.Adjust)
        listing.setMovement(QListView.Static)
        listing.setSelectionMode(
            QAbstractItemView.SingleSelection
            if strip
            else QAbstractItemView.ExtendedSelection
        )
        listing.setIconSize(QSize(78, 57) if strip else QSize(148, 105))
        listing.setGridSize(QSize(87, 68) if strip else QSize(170, 148))
        listing.setSpacing(3)
        listing.setWrapping(not strip)
        listing.setTextElideMode(Qt.ElideMiddle)
        listing.setUniformItemSizes(False)
        listing.setIconSize(QSize(76, 52) if strip else QSize(148, 105))
        listing.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        if strip:
            listing.setFixedHeight(85)
            listing.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            listing.itemClicked.connect(lambda it: self.display(listing.row(it)))
        else:
            listing.itemActivated.connect(lambda it: self.display(listing.row(it)))
        listing.verticalScrollBar().valueChanged.connect(
            lambda: self.thumbtime.start(5)
        )
        listing.horizontalScrollBar().valueChanged.connect(
            lambda: self.thumbtime.start(5)
        )
        return listing

    def build_viewer(self):
        self.reader = QWidget()
        box = QVBoxLayout(self.reader)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.canvas, 1)
        self.framebar = QFrame()
        line = QHBoxLayout(self.framebar)
        line.setContentsMargins(16, 3, 16, 3)
        self.frame_btn = button("暂停", self.play_frames)
        line.addWidget(self.frame_btn)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self.seek_frame)
        line.addWidget(self.slider, 1)
        self.frame_label = QLabel()
        line.addWidget(self.frame_label)
        line.addWidget(button("导出所有帧", self.export_frames))
        box.addWidget(self.framebar)
        self.strip = self.gallery(True)
        box.addWidget(self.strip)
        from playback import Playback

        self.playback = Playback(self, box)
        from framecontrols import FrameControls
        self.frame_controls = FrameControls(self)
        self.canvas.zoomed.connect(self.update_title)
        self.canvas.zoomed.connect(lambda _: appearance.position_header(self))
        self.oriented = QLabel("已根据照片方向自动转正", self.canvas.viewport())
        self.oriented.setStyleSheet("background:rgba(31,41,55,185);color:white;padding:7px 15px;border-radius:5px")
        self.oriented.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.oriented.hide()
        self.orientation_timer = QTimer(self, singleShot=True, interval=1650)
        self.orientation_timer.timeout.connect(self.oriented.hide)

    def build_manager(self):
        self.manager = QWidget()
        self.manager.setObjectName("manager")
        box = QVBoxLayout(self.manager)
        line = QHBoxLayout()
        self.collapse_tree = button("", self.switch_tree, "tree", "收起目录树")
        line.addWidget(self.collapse_tree)
        self.search = QLineEdit()
        self.search.setPlaceholderText("按文件名筛选")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        line.addWidget(self.search, 1)
        self.sorter = QComboBox()
        self.sorter.addItems(["文件名", "修改时间", "大小", "类型"])
        self.sorter.currentIndexChanged.connect(self.sort)
        line.addWidget(self.sorter)
        self.desc = QCheckBox("倒序")
        self.desc.toggled.connect(self.sort)
        line.addWidget(self.desc)
        import saver
        line.addWidget(button("", lambda: saver.configure(self), "saver", "用当前文件夹设置屏保"))
        line.addWidget(button("收藏夹", self.show_favorites, "star"))
        line.addWidget(button("全选", self.select_all))
        self.manager_batch = button("批量处理", self.batch, primary=True)
        line.addWidget(self.manager_batch)
        batch_menu = QMenu(self.manager_batch)
        self.batch_actions(batch_menu)
        batch_menu.addSeparator()
        batch_menu.addAction("全部批量工具…", self.batch)
        self.manager_batch.setMenu(batch_menu)
        line.addWidget(button("看图", self.back))
        box.addLayout(line)
        nav = QHBoxLayout()
        nav.addWidget(button("一键导出收藏", self.export_favorites))
        self.manager_prev = button("返回", self.previous_folder)
        self.manager_prev.setEnabled(False)
        self.manager_history = []
        self.manager_folder = None
        nav.addWidget(self.manager_prev)
        nav.addWidget(button("上一级", self.parent_folder))
        self.grid_scale = QSlider(Qt.Horizontal)
        self.grid_scale.setRange(92, 260)
        self.grid_scale.setValue(max(92, min(260, self.settings.value("manager/width", 148, type=int))))
        self.grid_scale.setFixedWidth(135)
        self.grid_scale.setAccessibleName("缩略图大小")
        self.grid_scale.setToolTip("缩略图大小")
        self.grid_scale.valueChanged.connect(self.scale_grid)
        nav.addWidget(button("−", lambda: self.grid_scale.setValue(self.grid_scale.value()-16)))
        nav.addWidget(self.grid_scale)
        nav.addWidget(button("＋", lambda: self.grid_scale.setValue(self.grid_scale.value()+16)))
        nav.addStretch()
        self.visited = button("最近目录", self.recent_directories)
        nav.addWidget(self.visited)
        self.manager_star = button("收藏", self.favorite, "star", "收藏或取消收藏所选图片")
        nav.addWidget(self.manager_star)
        box.addLayout(nav)
        self.tree_split = split = QSplitter()
        self.tree = QTreeView()
        self.fs = QFileSystemModel(self)
        self.fs.setFilter(QDir.Dirs | QDir.NoDotAndDotDot | QDir.Drives)
        self.fs.setRootPath("")
        self.tree.setModel(self.fs)
        for i in range(1, 4):
            self.tree.hideColumn(i)
        self.tree.setHeaderHidden(True)
        self.tree.clicked.connect(lambda i: self.folder(self.fs.filePath(i)))
        split.addWidget(self.tree)
        self.grid = self.gallery()
        self.grid.itemSelectionChanged.connect(self.count_selected)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.grid_menu)
        split.addWidget(self.grid)
        split.setSizes([220, 840])
        box.addWidget(split, 1)
        self.count = QLabel()
        self.count.setTextFormat(Qt.PlainText)
        box.addWidget(self.count)
        if not self.settings.value("manager/treeOpen", True, type=bool):
            self.switch_tree()

    def scale_grid(self, width):
        height = round(width * .71)
        self.grid.setIconSize(QSize(width, height))
        self.grid.setGridSize(QSize(width + 22, height + 43))
        for i in range(self.grid.count()):
            self.grid.item(i).setSizeHint(QSize(width + 17, height + 35))
        self.settings.setValue("manager/width", width)
        self.thumbtime.start(5)

    def recent_directories(self):
        menu = QMenu(self)
        dirs = dict.fromkeys(str(Path(p).parent) for p in self.recent)
        for folder in dirs:
            menu.addAction(folder.replace("&", "&&"), partial(self.folder, folder))
        if not dirs:
            menu.addAction("暂无最近目录").setEnabled(False)
        menu.exec(self.visited.mapToGlobal(QPoint(0, self.visited.height())))
        menu.deleteLater()

    def previous_folder(self):
        if self.manager_history and self.folder(self.manager_history[-1], remember=False):
            self.manager_history.pop()
        self.manager_prev.setEnabled(bool(self.manager_history))

    def parent_folder(self):
        if self.manager_folder:
            self.folder(self.manager_folder.parent)
        else:
            self.folder()

    def export_favorites(self):
        import shutil
        if not self.favorites:
            QMessageBox.information(self, "导出收藏", "收藏夹为空。")
            return
        dest = QFileDialog.getExistingDirectory(self, "选择收藏导出文件夹")
        if not dest:
            return
        failures = []
        for item in self.favorites:
            src = Path(item)
            target = images.unique(Path(dest) / src.name)
            try:
                with src.open("rb") as inp, open(target, "xb") as out:
                    shutil.copyfileobj(inp, out)
            except OSError as exc:
                failures.append(f"{src.name}  {exc}")
        count = len(self.favorites) - len(failures)
        summary = f"已导出 {count} 张，失败 {len(failures)} 张。"
        QMessageBox.information(self, "导出收藏", "\n".join([summary, *failures[:5]]))

    def switch_tree(self):
        opening = self.tree.isHidden()
        if not opening:
            self.tree_width = self.tree_split.sizes()[0]
        self.tree.setVisible(opening)
        if opening:
            width = max(125, getattr(self, "tree_width", 220))
            self.tree_split.setSizes([width, max(300, self.tree_split.width()-width)])
        self.collapse_tree.setToolTip("收起目录树" if opening else "展开目录树")
        self.collapse_tree.setAccessibleName(self.collapse_tree.toolTip())
        self.settings.setValue("manager/treeOpen", opening)

    def build_menus(self):
        self.image_actions = []

        def menu(title):
            return self.menuBar().addMenu(title)

        def add(m, caption, slot, key=None, need=False):
            a = m.addAction(caption)
            self.addAction(a)
            if key:
                a.setShortcut(key)
            a.triggered.connect(lambda checked=False: slot())
            if need:
                self.image_actions.append(a)
            return a

        fm = menu("文件")
        add(fm, "打开文件…", self.pick, "Ctrl+O")
        add(fm, "打开文件夹…", self.folder, "Ctrl+Shift+O")
        self.recent_menu = fm.addMenu("最近打开")
        add(fm, "复制到 QQ / 手机…", self.share)
        add(fm, "用 Windows 画图打开副本", self.paint_copy, None, True)
        add(fm, "从剪贴板打开", self.paste, "Ctrl+V")
        fm.addSeparator()
        add(fm, "另存为 / 格式转换…", self.save, "Ctrl+S", True)
        add(fm, "保存到原文件并备份…", self.save_original, None, True)
        add(fm, "高级打印…", lambda: self.batch("print"), "Ctrl+P")
        add(fm, "系统打印…", self.system_print, None, True)
        add(fm, "在资源管理器中定位", self.locate)
        add(fm, "重命名", self.rename, "F2")
        add(fm, "移至回收站", self.trash, "Delete")
        add(fm, "关闭当前列表", self.clear, "Ctrl+W")
        add(fm, "退出", self.close, "Alt+F4")
        vm = menu("查看")
        add(vm, "图片管理 / 返回查看", self.manage, "G")
        add(vm, "上一张", lambda: self.turn(-1), "Left", True)
        add(vm, "下一张", lambda: self.turn(1), "Right", True)
        self.first_action = add(vm, "第一张", lambda: self.display(0), None, True)
        self.last_action = add(vm, "最后一张", lambda: self.display(len(self.paths) - 1), None, True)
        add(vm, "适合窗口", lambda: self.canvas.set_mode("fit"), "0", True)
        add(vm, "原始大小", lambda: self.canvas.set_mode("actual"), "1", True)
        add(vm, "适合宽度", lambda: self.canvas.set_mode("width"), "2", True)
        add(vm, "放大", lambda: self.canvas.zoom(1.1 if self.config["classic"] else 1.2), "+", True)
        add(vm, "缩小", lambda: self.canvas.zoom(1 / (1.1 if self.config["classic"] else 1.2)), "-", True)
        add(vm, "全屏", self.full, "F11")
        add(vm, "始终置顶", self.pin, "Ctrl+T").setShortcuts([QKeySequence("Ctrl+T"), QKeySequence("T")])
        add(vm, "播放 / 停止幻灯片", self.slideshow, "F5", True)
        add(vm, "动图播放 / 暂停", self.play_frames, "Space", True)
        add(vm, "显示 / 隐藏缩略图", self.toggle_strip, "Tab")
        add(vm, "图片信息与 EXIF", self.details, "I", True)
        add(vm, "收藏 / 取消收藏", self.favorite, "F", True)
        add(vm, "打开收藏夹", self.show_favorites, "Ctrl+D")
        ed = menu("编辑")
        add(ed, "图片设计与模板…", self.design, "Ctrl+Shift+E")
        add(ed, "多帧编辑与动画另存…", self.edit_animation, None, True)
        ed.addSeparator()
        add(ed, "撤销", lambda: self.history(False), "Ctrl+Z", True)
        add(ed, "重做", lambda: self.history(True), "Ctrl+Y", True)
        add(ed, "复制图像", self.copy, "Ctrl+C", True)
        add(
            ed,
            "复制文件路径",
            lambda: QApplication.clipboard().setText(self.path),
            "Ctrl+Shift+C",
            True,
        )
        ed.addSeparator()
        add(ed, "向右旋转 90°", lambda: self.rotate(1), "R", True)
        add(ed, "向左旋转 90°", lambda: self.rotate(-1), "Shift+R", True)
        add(
            ed, "水平镜像", lambda: self.commit(ImageOps.mirror(self.image)), None, True
        )
        add(ed, "垂直翻转", lambda: self.commit(ImageOps.flip(self.image)), None, True)
        for title, tool, key in [
            ("调整与滤镜", "adjust", "E"),
            ("裁剪", "crop", "C"),
            ("修改尺寸", "resize", "Ctrl+R"),
            ("画笔与标注", "draw", None),
            ("文字与水印", "text", None),
            ("马赛克", "mosaic", None),
            ("边框", "border", None),
        ]:
            op = add(ed, title + "…", partial(self.edit, tool), key, True)
            if tool == "crop":
                op.setShortcuts([QKeySequence("C"), QKeySequence("Ctrl+Alt+P")])
            elif tool == "resize":
                op.setShortcuts([QKeySequence("Ctrl+E"), QKeySequence("Ctrl+R")])
        add(ed, "还原到原文件", self.reset, None, True)
        tm = menu("工具")
        self.snap_action = add(tm, "区域截图", self.capture, "Ctrl+Alt+A")
        add(tm, "识别图片文字…", lambda: self.smart(False), "Ctrl+Shift+T", True)
        add(tm, "智能抠图", lambda: self.smart(True), None, True)
        add(tm, "导出所有帧", self.export_frames, None, True)
        tm.addSeparator()
        for caption, mode in [
            ("批量转换 / 压缩 / 转正 / 水印", "convert"),
            ("批量添加水印", "watermark"),
            ("批量添加文字", "text"),
            ("批量照片转正", "orient"),
            ("批量重命名", "rename"),
            ("图片转 PDF", "pdf"),
            ("拼图", "collage"),
            ("制作 GIF", "gif"),
            ("批量排版打印", "print"),
        ]:
            add(tm, caption + "…", partial(self.batch, mode), {"convert":"Ctrl+M", "rename":"Ctrl+N"}.get(mode))
        sm = menu("设置")
        add(sm, "偏好与播放设置…", self.preferences, "Ctrl+,")
        add(sm, "自定义窗口配色…", self.custom_skin)
        add(sm, "恢复内置配色", lambda: self.custom_skin(True))
        add(sm, "导出本机偏好、收藏和最近记录…", lambda: localdata.transfer(self, True))
        add(sm, "导入资料…", lambda: localdata.transfer(self, False))
        add(
            sm,
            "Windows 默认应用…",
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:defaultapps")),
        )
        import integration

        add(sm, "文件关联与撤销登记…", lambda: integration.show(self))
        import thumbs_win
        import saver

        add(sm, "资源管理器缩略图与修复…", lambda: thumbs_win.show(self))
        add(sm, "文件夹屏保与预览…", lambda: saver.configure(self))
        add(sm, "Windows 屏幕保护程序…", self.screensaver)
        add(sm, "将当前图片设为桌面背景", self.wallpaper, None, True)
        hm = menu("帮助")
        add(hm, "使用说明", self.help, "F1")
        add(hm, "检查千千看图更新…", self.check_updates)
        add(hm, "检查本地升级包…", lambda: localdata.update(self))
        add(
            hm,
            "关于千千看图",
            lambda: QMessageBox.about(
                self,
                "关于",
                f"{TITLE}   {localdata.VERSION}\n本地图片、文档与批量工具\nQt 6 · Pillow · PDFium · DirectML",
            ),
        )
        self.menuBar().setNativeMenuBar(False)
        self.search.installEventFilter(self)
        self.grid.installEventFilter(self)

    def update_recent(self):
        self.recent_menu.clear()
        row = self.home.recent
        while row.count():
            w = row.takeAt(0).widget()
            if w:
                w.deleteLater()
        row.addStretch()
        for i, p in enumerate(self.recent):
            self.recent_menu.addAction(p, partial(self.open_paths, [p]))
            if i < 3:
                name = Path(p).name
                if len(name) > 20:
                    name = name[:10] + "…" + name[-8:]
                row.addWidget(button(name, partial(self.open_paths, [p]), tip=p))
        row.addStretch()
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("清空记录", self.forget)

    def forget(self):
        self.recent = []
        self.settings.remove("recent")
        self.update_recent()

    def record(self, path):
        if self.config["recent"] and path:
            self.recent = ([path] + [p for p in self.recent if p != path])[:15]
            self.settings.setValue("recent", self.recent)
            self.update_recent()

    def start_tool(self, tool):
        if tool == "design":
            self.design()
            return
        if tool not in ("ocr", "cutout", "edit"):
            return
        file, _ = QFileDialog.getOpenFileName(
            self, "选择图片", "", "图片 (" + " ".join("*." + s for s in sorted(images.FORMATS)) + ")"
        )
        if not file or images.suffix(file) not in images.FORMATS:
            return
        self.open_paths([file])
        if (self.image is None or not self.path or
                os.path.normcase(self.path) != os.path.normcase(os.path.abspath(file))):
            return
        if tool == "edit":
            self.edit()
        else:
            self.smart(tool == "cutout")

    def pick(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "打开图片或文档", "", images.FILTER
        )
        if files:
            self.open_paths(files)

    def folder(self, path=None, remember=True):
        if not path:
            path = QFileDialog.getExistingDirectory(self, "选择图片文件夹")
        if not path:
            return
        try:
            items = images.folder_files(
                path, self.sorter.currentIndex(), self.desc.isChecked()
            )
            previous = self.manager_folder
            if self.set_paths(items, manager=True):
                self.manager_folder = Path(path)
                if remember and previous and previous != self.manager_folder:
                    self.manager_history = (self.manager_history + [previous])[-40:]
                self.manager_prev.setEnabled(bool(self.manager_history))
                self.tree.setCurrentIndex(self.fs.index(str(path)))
                self.statusBar().showMessage(str(path))
                return True
        except Exception as e:
            message(self, e)

    def open_paths(self, paths):
        if not paths:
            return
        if len(paths) == 1 and Path(paths[0]).is_dir():
            self.folder(str(paths[0]))
            return
        pictures = []
        for p in paths:
            p = Path(os.path.abspath(p))
            try:
                if p.is_dir():
                    pictures.extend(images.folder_files(p))
                elif not p.is_file():
                    raise FileNotFoundError(f"找不到文件\n{p}")
                elif images.suffix(p) in images.DESIGN_TYPES:
                    self.design(str(p))
                elif images.suffix(p) in ("pdf", "ai", "ofd"):
                    self.pdf(str(p))
                else:
                    pictures.append(str(p))
            except Exception as e:
                message(self, e)
        if not pictures:
            return
        start = 0
        if len(paths) == 1 and images.suffix(pictures[0]) in images.FORMATS:
            try:
                files = images.folder_files(
                    Path(pictures[0]).parent,
                    self.sorter.currentIndex(),
                    self.desc.isChecked(),
                )
                start = [os.path.normcase(f) for f in files].index(
                    os.path.normcase(pictures[0])
                )
                pictures = files
            except (ValueError, OSError):
                pass
        self.set_paths(list(dict.fromkeys(pictures)), start)

    def shell_open(self, action, path):
        if images.suffix(path) == "pdf" and action == "print":
            try:
                host = self.pdf(path)
                reader = host.tabs.currentWidget()
                if not reader.can_print:
                    raise ValueError("该文档不允许打印。")
                reader.print_doc()
            except Exception as exc:
                message(self, exc)
            return
        self.open_paths([path])
        if self.image is None or not self.path or os.path.normcase(os.path.abspath(path)) != os.path.normcase(self.path):
            return
        if action == "edit":
            self.edit()
        elif action == "print":
            self.batch("print")

    def pdf(self, path):
        from pdfdesk import open_document

        return open_document(path, self)

    def design(self, project=None):
        from design import DesignDialog

        self.pause()
        try:
            dlg = DesignDialog(image=None if project else self.image, parent=self, project=project)
            try:
                if dlg.exec() == QDialog.Accepted:
                    if project:
                        if self.confirm():
                            self.temporary(dlg.result_image)
                    elif self.image is not None:
                        self.commit(dlg.result_image)
                        self.stacked.setCurrentWidget(self.reader)
                        self.sync()
                    else:
                        self.temporary(dlg.result_image)
            finally:
                dlg.deleteLater()
        except Exception as exc:
            message(self, exc)

    def edit_animation(self):
        from frames import edit_frames

        if not self.path or self.dirty:
            message(self, "请先保存修改，再打开要编辑的多帧文件。")
            return
        self.pause()
        try:
            edit_frames(self.path, self)
        except Exception as exc:
            message(self, exc)

    def paint_copy(self):
        from PySide6.QtCore import QProcess, QStandardPaths

        try:
            system = Path(os.environ["SystemRoot"]) / "System32" / "mspaint.exe"
            if not system.is_file():
                raise ValueError("Windows 画图未安装。请先安装画图，或另存图片。")
            root = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
            folder = Path(root or Path.home()) / TITLE
            folder.mkdir(exist_ok=True, parents=True)
            target = images.unique(folder / "画图副本.png")
            images.write_checked(target, images.encode(self.image, "png"))
            ok, _ = QProcess.startDetached(str(system), [target])
            if not ok:
                raise OSError(f"画图启动失败，副本已保存在 {target}")
            self.statusBar().showMessage(f"已将副本交给画图  {target}", 9000)
        except Exception as exc:
            message(self, exc)

    def share(self):
        from PySide6.QtCore import QMimeData

        paths = self.selected() if self.stacked.currentWidget() is self.manager else []
        if not paths and (not self.path or self.dirty):
            if self.image is None:
                return
            self.copy()
            desc = "当前画面已复制为图片"
        else:
            paths = paths or [self.path]
            if not all(Path(p).is_file() for p in paths):
                message(self, "列表中有已移走的文件。")
                return
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(p) for p in paths])
            QApplication.clipboard().setMimeData(data)
            desc = f"已复制 {len(paths)} 个文件"
        QMessageBox.information(self, "通过 QQ 发送到手机",
                                desc + "。请在 QQ 的“我的手机”或其他会话中粘贴并确认发送。")


    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.open_paths(
            [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        )
        e.acceptProposedAction()

    def confirm(self):
        if not self.dirty:
            return True
        self.stop_slides()
        reply = QMessageBox.question(
            self,
            "还有未保存的编辑",
            "先将改动另存为图片吗？",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        return reply == QMessageBox.Discard or (
            reply == QMessageBox.Save and self.save(False)
        )

    def release(self):
        self.frames.stop()
        if self.photo:
            self.photo.close()
        self.photo = None

    def unload(self):
        self.release()
        self.idx = -1
        self.image = self.loaded_stamp = None
        self.dirty = False
        self.undo_list.clear()
        self.redo_list.clear()
        self.canvas.item.setPixmap(QPixmap())
        self.orientation_timer.stop()
        self.oriented.hide()

    def clear(self):
        if not self.confirm():
            return
        self.stop_slides()
        if self.isFullScreen():
            self.full()
        self.unload()
        self.paths = []
        self.fill()
        self.stacked.setCurrentWidget(self.home)
        self.sync()

    def set_paths(self, items, start=0, manager=False):
        if not self.confirm():
            return False
        self.stop_slides()
        if self.isFullScreen():
            self.full()
        self.unload()
        self.paths = items
        self.manager_folder = Path(items[0]).parent if items else None
        self.fill()
        if manager or not items:
            self.show_manager()
        else:
            self.display(start)
        return True

    def fill(self):
        self.cache.clear()
        self.search.clear()
        self.grid.clear()
        self.strip.clear()
        for p in self.paths:
            for listing in (self.grid, self.strip):
                it = QListWidgetItem(Path(p).name if listing is self.grid else "")
                it.setSizeHint(
                    QSize(85, 65) if listing is self.strip else QSize(165, 140)
                )
                it.setToolTip(p)
                listing.addItem(it)
        self.scale_grid(self.grid_scale.value())
        self.count_selected()
        self.thumbtime.start(10)

    def load_thumbs(self):
        l = self.grid if self.stacked.currentWidget() is self.manager else self.strip
        if not l.isVisible() or not self.paths:
            return
        size = l.gridSize()
        start = l.indexAt(QPoint(8, 8)).row()
        cols = max(1, l.viewport().width() // size.width())
        if start < 0:
            start = (
                l.horizontalScrollBar().value() // size.width()
                if l is self.strip
                else l.verticalScrollBar().value() * cols
            )
        limit = cols * (l.viewport().height() // size.height() + 3)
        n = 0
        for i in range(max(0, start - cols), len(self.paths)):
            if l.item(i).isHidden():
                continue
            limit -= 1
            if limit < 0:
                break
            if i in self.cache:
                continue
            icon_pm = QIcon(QPixmap.fromImage(images.thumbnail(self.paths[i], (260, 185))))
            self.cache[i] = icon_pm
            for k in self.grid, self.strip:
                k.item(i).setIcon(icon_pm)
            if len(self.cache) > 360:
                old = next(iter(self.cache))
                del self.cache[old]
                for k in self.grid, self.strip:
                    k.item(old).setIcon(QIcon())
            n += 1
            if n >= 3:
                self.thumbtime.start(10)
                break

    def filter(self, text):
        needle = text.casefold()
        for i, p in enumerate(self.paths):
            hidden = needle not in Path(p).name.casefold()
            self.grid.setRowHidden(i, hidden)
            if hidden:
                self.grid.item(i).setSelected(False)
        self.count_selected()
        self.thumbtime.start(5)

    def sort(self):
        current = self.path

        def value(p):
            try:
                key = self.sorter.currentIndex()
                if key == 1:
                    return Path(p).stat().st_mtime
                if key == 2:
                    return Path(p).stat().st_size
                if key == 3:
                    return images.suffix(p)
                return images.natural(Path(p).name)
            except OSError:
                return -1

        self.paths.sort(key=value, reverse=self.desc.isChecked())
        if current:
            self.idx = self.paths.index(current)
        self.fill()
        self.sync()

    def selected(self):
        return [
            self.paths[i]
            for i in sorted(
                self.grid.row(it)
                for it in self.grid.selectedItems()
                if not it.isHidden() and self.grid.row(it) < len(self.paths)
            )
        ]

    def count_selected(self):
        chosen = self.selected()
        self.manager_star.setEnabled(bool(chosen))
        self.manager_star.setText("取消收藏" if chosen and all(p in self.favorites for p in chosen) else "收藏")
        if len(chosen) == 1:
            try:
                p = Path(chosen[0])
                self.count.setText(f"{p.name}   ·   {p.stat().st_size/1024:.2f} KB    ·    共 {len(self.paths)} 张")
                return
            except OSError:
                pass
        self.count.setText(
            f"共 {len(self.paths)} 张    ·    已选择 {len(self.grid.selectedItems())} 张    ·    双击查看，Ctrl 或 Shift 多选"
        )

    def select_all(self):
        self.grid.selectAll()

    def show_manager(self):
        self.stop_slides()
        self.frames.stop()
        self.stacked.setCurrentWidget(self.manager)
        if self.manager_folder:
            self.tree.setCurrentIndex(self.fs.index(str(self.manager_folder)))
        if self.idx >= 0:
            self.grid.setCurrentRow(self.idx)
            self.grid.scrollToItem(self.grid.item(self.idx))
        self.thumbtime.start(5)
        self.sync()

    def manage(self):
        if self.stacked.currentWidget() is self.manager:
            self.back()
        elif self.paths:
            self.show_manager()
        elif self.image is not None:
            self.folder()
        else:
            self.show_manager()

    def back(self):
        if (
            self.grid.currentRow() >= 0
            and self.grid.currentRow() != self.idx
            and not self.grid.currentItem().isHidden()
        ):
            self.display(self.grid.currentRow())
        elif self.image is not None:
            self.stacked.setCurrentWidget(self.reader)
            self.sync()
        elif self.paths:
            self.display(max(0, self.grid.currentRow()))
        else:
            self.stacked.setCurrentWidget(self.home)

    def display(self, index, force=False):
        if not 0 <= index < len(self.paths):
            return False
        if index == self.idx and not force and self.image is not None:
            self.stacked.setCurrentWidget(self.reader)
            self.sync()
            return True
        if not self.confirm():
            self.strip.setCurrentRow(self.idx)
            return False
        p = self.paths[index]
        try:
            new = appearance.load_photo(self, p)
        except Exception as e:
            self.stop_slides()
            if self.image is None:
                self.failed_view.show_error(index, e)
                return False
            self.statusBar().showMessage("无法读取 " + Path(p).name)
            message(self, f"无法读取 {Path(p).name}\n{e}")
            return False
        self.unload()
        self.photo = new
        self.loaded_stamp = new.source_stamp
        self.idx = index
        self.image = new.image
        self.stacked.setCurrentWidget(self.reader)
        self.canvas.show_image(images.qimage(self.image))
        if new.animated:
            self.frames.start(new.delay)
        elif (self.config["classic"] and new.auto_rotate and not self.playback.presenting
              and new.exif.get("Orientation") in {"2", "3", "4", "5", "6", "7", "8"}):
            self.oriented.adjustSize()
            self.oriented.move((self.canvas.viewport().width()-self.oriented.width())//2, 26)
            self.oriented.show()
            self.orientation_timer.start()
        self.sync()
        if not self.slide.isActive():
            self.record(p)
        self.statusBar().showMessage(Path(p).name)
        return True

    def update_title(self, percent=None):
        if self.image is None or self.stacked.currentWidget() is not self.reader:
            return
        label = Path(self.path).name if self.path else "未命名"
        extra = ""
        if self.config["classic"]:
            kb = f"，{max(1, (self.loaded_stamp[1] + 1023) // 1024)} KB" if self.loaded_stamp else ""
            pos = f"第 {self.idx + 1}/{len(self.paths)} 张  " if self.paths else ""
            if percent is None:
                percent = self.canvas.zoom_percent()
            extra = f"  ({self.image.width}×{self.image.height} 像素{kb})  ·  {pos}{percent}%"
        self.setWindowTitle(("* " if self.dirty else "") + label + extra + "   ·   " + TITLE)

    def sync(self):
        showing = self.image is not None and self.stacked.currentWidget() is self.reader
        for item in self.requires + self.image_actions:
            item.setEnabled(showing)
        self.info.setText("")
        appearance.position_header(self)
        self.statusBar().setVisible(not self.isFullScreen() and not (showing and self.config["classic"]))
        self.sync_background()
        if not showing:
            if self.stacked.currentWidget() is self.failed_view:
                self.failed_view.sync()
                return
            self.setWindowTitle(TITLE)
            return
        self.update_title()
        self.position.setText(
            f"{self.idx + 1} / {len(self.paths)}" if self.paths else "临时图片"
        )
        self.info.setText(
            ("已编辑    " if self.dirty else "")
            + f"{self.image.width} × {self.image.height}    "
            + (self.photo.kind if self.photo else "RGBA")
            + ("    " + self.photo.color_status if self.photo and self.photo.color_status else "")
        )
        if self.idx >= 0:
            self.strip.setCurrentRow(self.idx)
            self.strip.scrollToItem(
                self.strip.item(self.idx), QAbstractItemView.PositionAtCenter
            )
        self.thumbtime.start(15)
        self.star.setChecked(self.path in self.favorites)
        self.frame_controls.sync()
        self.playback.refresh()
        self.playback.place()

    def neighbor(self, delta):
        if not self.path:
            return []
        here = Path(self.path).parent
        try:
            dirs = sorted((p for p in here.parent.iterdir() if p.is_dir()),
                          key=lambda x: images.natural(x.name))
            start = dirs.index(here)
            for j in range(1, len(dirs)):
                directory = dirs[(start + delta * j) % len(dirs)]
                try:
                    items = images.folder_files(directory, self.sorter.currentIndex(),
                                                self.desc.isChecked())
                except OSError:
                    continue
                if items:
                    return items
        except (ValueError, OSError):
            pass
        return []

    def boundary_choice(self, delta, items):
        dlg = QMessageBox(self)
        dlg.setObjectName("folderBoundary")
        dlg.setWindowTitle("已到达文件夹边界")
        label = "下一个" if delta > 0 else "上一个"
        edge, target = ("最后一张", "第一张") if delta > 0 else ("第一张", "最后一张")
        dlg.setTextFormat(Qt.PlainText)
        name = Path(items[0]).parent.name if items else ""
        dlg.setText(f"已到达当前文件夹的{edge}。\n" + (
            f"是否进入{label}文件夹「{name}」？" if items else f"没有其他图片文件夹，是否回到{target}？"))
        switch = dlg.addButton(label + "文件夹 (Y)", QMessageBox.AcceptRole)
        repeat = dlg.addButton(f"回到{target} (N)" if items else f"回到{target} (Y)", QMessageBox.ActionRole)
        switch.setVisible(bool(items))
        switch.setEnabled(bool(items))
        switch.setShortcut(QKeySequence("Y"))
        repeat.setShortcut(QKeySequence("N" if items else "Y"))
        dlg.setDefaultButton(switch if items else repeat)
        dlg.addButton("停在此处", QMessageBox.RejectRole)
        remember = QCheckBox("记住我的选择")
        dlg.setCheckBox(remember)
        dlg.exec()
        try:
            choice = 1 if dlg.clickedButton() is switch else 0 if dlg.clickedButton() is repeat else 2
            if remember.isChecked() and choice in (0, 1):
                self.config["end"] = choice
                self.settings.setValue("options/end", choice)
            return choice
        finally:
            dlg.deleteLater()

    def turn(self, delta):
        if not self.paths:
            return
        i = self.idx + delta
        if not 0 <= i < len(self.paths):
            behavior = self.config["end"]
            items = self.neighbor(delta) if behavior in (1, 3) else []
            if behavior == 3:
                behavior = self.boundary_choice(delta, items)
            if behavior == 2:
                return
            if behavior == 1 and items:
                self.set_paths(items, 0 if delta > 0 else len(items) - 1)
                return
        self.display(i % len(self.paths))

    def seek_frame(self, index):
        if not self.photo or self.dirty or self.photo.frames <= 1:
            return
        try:
            self.image = self.photo.frame(index)
            self.canvas.show_image(images.qimage(self.image), False)
            self.frame_controls.position_changed()
            self.update_title()
        except Exception as e:
            self.frames.stop()
            self.frame_controls.playing_changed()
            message(self, e)
            return False
        return True

    def next_frame(self):
        if self.photo and self.seek_frame((self.photo.index + 1) % self.photo.frames):
            self.frames.start(self.photo.delay)

    def play_frames(self):
        if self.slide.isActive():
            self.stop_slides()
        elif self.photo and self.photo.frames > 1 and not self.dirty:
            if not self.photo.animated:
                self.frames.stop()
                self.seek_frame((self.photo.index + 1) % self.photo.frames)
            elif self.frames.isActive():
                self.frames.stop()
            else:
                self.frames.start(self.photo.delay)
            self.sync()
        elif self.paths:
            self.turn(1)

    def export_frames(self):
        if not self.photo or self.photo.frames < 2:
            self.statusBar().showMessage("当前文件只有一帧", 3000)
            return
        self.pause()
        dst = QFileDialog.getExistingDirectory(self, "选择帧输出位置")
        if not dst:
            return
        progress = QProgressDialog("导出帧…", "停止", 0, self.photo.frames, self)
        progress.setWindowModality(Qt.ApplicationModal)
        try:
            with Image.open(self.path) as source:
                for i in range(self.photo.frames):
                    progress.setValue(i)
                    if progress.wasCanceled():
                        break
                    source.seek(i)
                    path = images.unique(
                        Path(dst) / (Path(self.path).stem + f"_{i + 1:04}.png")
                    )
                    images.write_checked(
                        path, images.encode(source.convert("RGBA"), "png")
                    )
                else:
                    progress.setValue(self.photo.frames)
        except Exception as e:
            message(self, e)
        finally:
            progress.close()
            progress.deleteLater()

    def slideshow(self):
        if self.playback.presenting:
            self.stop_slides()
            return
        if not self.paths:
            self.statusBar().showMessage("请先打开一张图片", 4000)
            return
        if self.dirty:
            if not self.confirm():
                return
            self.dirty = False
            if not self.display(self.idx, True):
                self.dirty = True
                return
        self.queue = []
        self.played = 1
        self.slide.start(self.config["interval"] * 1000)
        self.playback.begin()
        if not self.isFullScreen():
            self.full()
        else:
            self.sync()

    def slide_step(self):
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return
        if len(self.paths) < 2:
            if not self.paths or not self.config["loop"]:
                self.stop_slides()
            return
        order = self.config["order"]
        if order == 2:
            if not self.queue:
                if self.played >= len(self.paths) and not self.config["loop"]:
                    self.stop_slides()
                    return
                self.queue = [i for i in range(len(self.paths)) if i != self.idx]
                random.shuffle(self.queue)
            new = self.queue.pop()
        else:
            new = self.idx + (1 if order == 0 else -1)
            if not self.config["loop"] and not 0 <= new < len(self.paths):
                self.stop_slides()
                return
            new %= len(self.paths)
        self.played += 1
        for old in self.canvas.findChildren(QWidget, "slideOverlay"):
            old.hide()
            old.deleteLater()
        effect = self.config["effect"]
        if effect == 3:
            effect = random.choice((0, 1, 2, 5, 6))
        if effect != 4:
            pm = self.canvas.grab()
        if not self.display(new):
            return
        if effect == 4:
            return
        if effect in (5, 6):
            from widgets import SlideTransition

            SlideTransition(self.canvas, pm, self.canvas.grab(), effect)
            return
        overlay = QLabel(self.canvas)
        overlay.setObjectName("slideOverlay")
        overlay.setPixmap(pm)
        overlay.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        overlay.setGeometry(self.canvas.rect())
        overlay.show()
        if effect == 0:
            opacity = QGraphicsOpacityEffect(overlay)
            overlay.setGraphicsEffect(opacity)
            anim = QPropertyAnimation(opacity, b"opacity", overlay)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
        else:
            anim = QPropertyAnimation(overlay, b"geometry", overlay)
            anim.setStartValue(overlay.rect())
            anim.setEndValue(
                QRect(-overlay.width(), 0, overlay.width(), overlay.height())
                if effect == 1
                else QRect(0, 0, overlay.width(), 0)
            )
        anim.setDuration(380)
        anim.finished.connect(overlay.deleteLater)
        anim.start()

    def stop_slides(self):
        self.slide.stop()
        if self.playback.presenting:
            self.playback.finish()
            self.sync()

    def pause(self):
        self.stop_slides()
        self.frames.stop()
        self.frame_controls.playing_changed()

    def full(self):
        entering = not self.isFullScreen()
        if entering:
            self.previously_max = self.isMaximized()
            self.showFullScreen()
        else:
            self.stop_slides()
            if getattr(self, "previously_max", False):
                self.showMaximized()
            else:
                self.showNormal()
        for w in [self.header, self.statusBar(), self.menuBar()]:
            w.setVisible(not entering)
        self.menuBar().setVisible(not entering and not self.config["classic"])
        self.playback.fullscreen(entering)
        self.sync()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "header"):
            appearance.position_header(self)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent

        if (
            event.type() == QEvent.ShortcutOverride
            and obj is self.search
            and event.text().isprintable()
            and event.text()
        ):
            event.accept()
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.isFullScreen():
                self.full()
            elif self.stacked.currentWidget() is self.manager:
                self.back()
            elif self.slide.isActive():
                self.stop_slides()
            return
        super().keyPressEvent(event)

    def pin(self):
        self.setWindowFlag(
            Qt.WindowStaysOnTopHint,
            not bool(self.windowFlags() & Qt.WindowStaysOnTopHint),
        )
        self.config["pinned"] = bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
        self.settings.setValue("options/pinned", self.config["pinned"])
        self.show()

    def commit(self, im):
        if im is None or im is self.image:
            return
        self.pause()
        self.undo_list.append((self.image, self.dirty))
        while len(self.undo_list) > 1 and (
            len(self.undo_list) > 16
            or sum(a.width * a.height * 4 for a, _ in self.undo_list) > 224 * 1024**2
        ):
            self.undo_list.pop(0)
        self.redo_list.clear()
        self.dirty = True
        self.image = im
        self.canvas.show_image(images.qimage(im))
        self.sync()

    def history(self, redo):
        src, dst = (
            (self.redo_list, self.undo_list)
            if redo
            else (self.undo_list, self.redo_list)
        )
        if not src:
            return
        self.pause()
        dst.append((self.image, self.dirty))
        self.image, self.dirty = src.pop()
        self.canvas.show_image(images.qimage(self.image))
        self.sync()

    def reset(self):
        if self.path:
            self.display(self.idx, True)

    def rotate(self, d):
        if self.config["view_rotation"]:
            self.canvas.turn_view(d)
            self.statusBar().showMessage("仅旋转视图，编辑与保存使用原始方向", 3500)
            return
        self.commit(
            self.image.transpose(
                Image.Transpose.ROTATE_270 if d == 1 else Image.Transpose.ROTATE_90
            )
        )

    def edit(self, tool=""):
        if self.image is None:
            return
        self.pause()
        try:
            from editor import EditorDialog

            dlg = EditorDialog(self.image, self, tool, optimize=self.config["optimize"])
            try:
                if dlg.exec() == QDialog.Accepted:
                    self.commit(dlg.result_image)
                    if getattr(dlg, "save_requested", False):
                        self.save_original(quality=dlg.output_quality())
            finally:
                dlg.deleteLater()
        except Exception as e:
            message(self, e)

    def save(self, open_output=True):
        if self.image is None:
            return False
        self.pause()
        dlg = dialogs.SaveAs(
            self, self.image, self.path, self.photo.frames if self.photo else 1
        )
        try:
            if dlg.exec() != QDialog.Accepted:
                return False
        finally:
            dlg.debounce.stop()
            dlg.deleteLater()
        self.record(dlg.result_path)
        self.dirty = False
        self.undo_list = [(a, True) for a, _ in self.undo_list]
        self.redo_list = [(a, True) for a, _ in self.redo_list]
        self.statusBar().showMessage("已另存为 " + dlg.result_path)
        if not open_output:
            # Keep the current path tied to its original pixels when leaving the document.
            if self.photo is not None:
                self.image = self.photo.image
                self.undo_list.clear()
                self.redo_list.clear()
                self.canvas.show_image(images.qimage(self.image))
            self.sync()
            return True
        if self.path and self.path != dlg.result_path:
            if dlg.result_path not in self.paths:
                self.paths.insert(self.idx + 1, dlg.result_path)
            self.fill()
            self.display(self.paths.index(dlg.result_path), True)
        else:
            self.set_paths([dlg.result_path])
        return True

    def save_original(self, *, quality=96):
        self.pause()
        if not self.path or not self.dirty:
            self.statusBar().showMessage("请先打开并编辑一张图片。", 4000)
            return
        p = Path(self.path)
        ext = images.suffix(p)
        if (
            not self.photo
            or self.photo.frames != 1
            or ext not in ("jpg", "jpeg", "png", "webp", "bmp")
            or p.is_symlink()
        ):
            message(self, "此类型只支持另存。为保护多帧和特殊格式，请按 Ctrl+S。")
            return
        try:
            stamp = self.loaded_stamp
            if stamp != images.stamp(p):
                raise ValueError("原件在打开后已变更，请使用另存为。")
            backup = Path(images.unique(p.with_name(p.name + ".original.bak")))
            if (
                QMessageBox.question(
                    self,
                    "确认写入原图",
                    f"即将重新编码 {p.name}，并移除原始 EXIF。\n将在同目录保留备份 {backup.name}。继续吗？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            data = images.encode(self.image, ext, quality)
            images.write_checked(backup, p.read_bytes())
            if images.stamp(p) != stamp:
                raise ValueError("文件已变更，写入取消。")
            self.release()
            images.write_checked(p, data, True)
            self.dirty = False
            self.fill()
            self.display(self.idx, True)
            self.statusBar().showMessage("原件已备份到 " + str(backup))
        except Exception as exc:
            message(self, exc)

    def details(self):
        try:
            dialogs.properties(self, self.path, self.image, self.photo)
        except Exception as e:
            message(self, e)

    def smart(self, cutout):
        self.pause()
        try:
            out = dialogs.ai(self, self.image, cutout)
            if out is not None:
                self.commit(out)
        except Exception as e:
            message(self, e)

    def copy(self):
        QApplication.clipboard().setImage(images.qimage(self.image))
        self.statusBar().showMessage("已复制图像", 3000)

    def paste(self):
        data = QApplication.clipboard().mimeData()
        if data and data.hasUrls():
            self.open_paths([u.toLocalFile() for u in data.urls() if u.isLocalFile()])
        elif data and data.hasImage():
            if self.confirm():
                self.temporary(images.pillow(QApplication.clipboard().image()))
        else:
            self.statusBar().showMessage("剪贴板中没有图片", 3000)

    def temporary(self, image):
        self.stop_slides()
        self.unload()
        self.paths = []
        self.fill()
        self.image = image
        self.dirty = True
        self.stacked.setCurrentWidget(self.reader)
        self.canvas.show_image(images.qimage(image))
        self.sync()
        self.statusBar().showMessage("未保存的图片，请按 Ctrl+S 另存")

    def capture(self):
        if not self.confirm():
            return
        self.pause()
        screen = QApplication.screenAt(QCursor.pos()) or self.screen()
        self.hide()

        def finish(target=screen):
            try:
                from capture import CaptureDialog
                while True:
                    dlg = CaptureDialog(target)
                    try:
                        dlg.screens = QApplication.screens()
                        if dlg.shot.isNull():
                            raise ValueError("无法取得屏幕图像")
                        result = dlg.exec()
                        if result == CaptureDialog.SWITCH:
                            target = dlg.next_screen
                            if target not in QApplication.screens():
                                raise ValueError("显示器已断开，请重新截图。")
                            continue
                        if result == QDialog.Accepted:
                            self.show()
                            self.temporary(dlg.image)
                            self.copy()
                        break
                    finally:
                        dlg.deleteLater()
            except Exception as e:
                message(self, e)
            finally:
                self.show()
                self.activateWindow()

        QTimer.singleShot(240, finish)

    def batch_actions(self, menu):
        for label, mode in [("批量图片转换…\tCtrl+M", "convert"), ("批量重命名…\tCtrl+N", "rename"),
                            ("批量添加水印…", "watermark"), ("批量添加文字…", "text"),
                            ("批量照片转正…", "orient")]:
            menu.addAction(label, partial(self.batch, mode))

    def system_print(self):
        if self.image is None:
            return
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from PySide6.QtGui import QPainter
        self.pause()
        printer = QPrinter(QPrinter.HighResolution)
        dlg = QPrintDialog(printer, self)
        try:
            if dlg.exec() != QDialog.Accepted:
                return
            painter = QPainter()
            if not painter.begin(printer):
                raise OSError("无法打开打印设备")
            try:
                area = printer.pageLayout().paintRectPixels(printer.resolution()).size()
                im = images.qimage(self.image)
                box = QRect(QPoint(), im.size().scaled(area, Qt.KeepAspectRatio))
                box.moveCenter(QRect(QPoint(), area).center())
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(box, im)
            finally:
                painter.end()
        except Exception as e:
            message(self, e)
        finally:
            dlg.deleteLater()

    def batch(self, mode="convert"):
        from batch import BatchDialog

        self.pause()
        manager = self.stacked.currentWidget() is self.manager
        temp = None
        items = self.selected() if manager else ([self.path] if self.path else [])
        if not manager and self.image is not None and (self.dirty or not self.path):
            if mode == "rename":
                if not self.save():
                    return
                items = [self.path]
            else:
                temp = tempfile.TemporaryDirectory(prefix=localdata.BATCH_PREFIX)
                p = Path(temp.name) / "当前编辑.png"
                images.write_checked(p, images.encode(self.image, "png"))
                items = [str(p)]
        old = self.path
        changed_originals = set()
        frame = self.photo.index if self.photo else 0
        if self.photo:
            self.release()
        try:
            dlg = BatchDialog(items, self, mode)
            try:
                dlg.exec()
            finally:
                dlg.deleteLater()
            changed_originals = getattr(dlg, "changed_originals", set())
            if dlg.renamed:
                self.remap(dlg.renamed)
                self.fill()
        except Exception as e:
            message(self, e)
        finally:
            if temp:
                temp.cleanup()
            if old and self.path and Path(self.path).is_file():
                if not self.dirty and Path(self.path) in changed_originals:
                    self.display(self.idx, True)
                    if manager:
                        self.show_manager()
                elif self.image is not None:
                    try:
                        self.photo = images.Photo(
                            self.path, self.config["auto"], self.config["raw"], self.config["color"]
                        )
                        if frame:
                            self.photo.frame(frame)
                    except Exception as e:
                        message(self, e)
            self.sync()

    def remap(self, mapping):
        lookup = {os.path.normcase(str(k)): str(v) for k, v in mapping.items()}
        for key in ["paths", "favorites", "recent"]:
            values = [lookup.get(os.path.normcase(v), v) for v in getattr(self, key)]
            setattr(self, key, values)
            if key != "paths":
                self.settings.setValue(key, values)
        self.update_recent()

    def rename(self):
        if self.stacked.currentWidget() is self.manager:
            self.batch("rename")
            return
        if not self.path:
            return
        from batch import check_name

        self.pause()
        p = Path(self.path)
        frame = self.photo.index if self.photo else 0
        name, ok = QInputDialog.getText(
            self, "重命名", "新文件名（保留扩展名）", text=p.name
        )
        if not ok or name == p.name:
            return
        try:
            check_name(name)
            dst = p.with_name(name)
            if dst.suffix.lower() != p.suffix.lower():
                raise ValueError("更改格式请使用另存为。")
            if dst.exists():
                raise ValueError("该文件名已存在。")
            self.release()
            p.rename(dst)
            self.remap({str(p): str(dst)})
            self.fill()
        except Exception as e:
            message(self, e)
        finally:
            if self.photo is None and self.image is not None:
                try:
                    self.photo = images.Photo(
                        self.path, self.config["auto"], self.config["raw"], self.config["color"]
                    )
                    if frame:
                        self.photo.frame(frame)
                except Exception as e:
                    message(self, e)
            self.sync()

    def trash(self):
        from send2trash import send2trash

        self.pause()
        manager = self.stacked.currentWidget() is self.manager
        items = self.selected() if manager else ([self.path] if self.path else [])
        if not items:
            return
        if self.path in items and not self.confirm():
            return
        preview = "\n".join(Path(x).name for x in items[:4])
        if (
            QMessageBox.question(
                self,
                "移至回收站",
                f"确定将 {len(items)} 个文件移至回收站？\n{preview}",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        i = self.idx
        current = self.path
        frame = self.photo.index if self.photo else 0
        if current in items:
            self.release()
        for p in items:
            try:
                send2trash(os.path.normpath(p))
                self.paths.remove(p)
                for k in ("favorites", "recent"):
                    arr = getattr(self, k)
                    if p in arr:
                        arr.remove(p)
                        self.settings.setValue(k, arr)
            except Exception as e:
                message(self, e)
                break
        self.update_recent()
        self.fill()
        if current in self.paths:
            self.idx = self.paths.index(current)
            if self.photo is None and self.image is not None:
                try:
                    self.photo = images.Photo(
                        current, self.config["auto"], self.config["raw"], self.config["color"]
                    )
                    if frame:
                        self.photo.frame(frame)
                except Exception as e:
                    message(self, e)
            self.sync()
        else:
            self.unload()
            if manager:
                self.show_manager()
            elif self.paths:
                self.display(min(i, len(self.paths) - 1))
            else:
                self.clear()

    def favorite(self):
        selected = (
            self.selected()
            if self.stacked.currentWidget() is self.manager
            else ([self.path] if self.path else [])
        )
        if not selected:
            return
        if all(x in self.favorites for x in selected):
            self.favorites = [x for x in self.favorites if x not in selected]
            self.statusBar().showMessage("已取消收藏", 3000)
        else:
            self.favorites = list(dict.fromkeys(self.favorites + selected))
            self.statusBar().showMessage("已加入收藏夹", 3000)
        self.settings.setValue("favorites", self.favorites)
        self.count_selected()
        self.sync()

    def show_favorites(self):
        valid = [p for p in self.favorites if Path(p).is_file()]
        if valid:
            self.set_paths(valid, manager=True)
        else:
            self.statusBar().showMessage(
                "暂无可打开的收藏。看图时按 F 收藏当前图片。", 5000
            )

    def locate(self):
        from PySide6.QtCore import QProcess

        selected = (
            self.selected()
            if self.stacked.currentWidget() is self.manager
            else [self.path]
        )
        if selected and selected[0]:
            QProcess.startDetached(
                "explorer.exe", ["/select,", os.path.normpath(selected[0])]
            )

    def open_external(self):
        if not self.path or not Path(self.path).is_file():
            return
        from PySide6.QtCore import QProcess
        system = Path(os.environ["SystemRoot"]) / "System32"
        if not QProcess.startDetached(str(system / "OpenWith.exe"), [os.path.normpath(self.path)]):
            message(self, "无法打开 Windows 应用选择窗口，请在资源管理器中使用打开方式。")

    def viewer_menu(self):
        menu = QMenu(self)
        for text, fn in [
            ("高级打印…\tCtrl+P", lambda: self.batch("print")),
            ("系统打印…", self.system_print),
            ("复制图片\tCtrl+C", self.copy),
            ("图片另存为…\tCtrl+S", self.save),
            ("移至回收站\tDel", self.trash),
            ("裁剪…\tCtrl+Alt+P", lambda: self.edit("crop")),
            ("格式转换…", self.save),
            ("修改图片尺寸…\tCtrl+E", lambda: self.edit("resize")),
            ("重命名\tF2", self.rename),
        ]:
            menu.addAction(text, fn)
        menu.addSeparator()
        menu.addAction("设为桌面背景", self.wallpaper)
        external = menu.addMenu("使用其他软件打开")
        external.addAction("Windows 画图打开副本", self.paint_copy)
        external.addAction("选择其他应用…", self.open_external).setEnabled(bool(self.path))
        menu.addAction("打开新图片…\tCtrl+O", self.pick)
        menu.addAction("打开图片所在位置", self.locate)
        menu.addSeparator()
        menu.addAction("图片信息\tI", self.details)
        extra = menu.addMenu("更多操作")
        for text, fn in [("上一张", lambda: self.turn(-1)), ("下一张", lambda: self.turn(1)),
                         ("适合窗口", lambda: self.canvas.set_mode("fit")),
                         ("原始大小", lambda: self.canvas.set_mode("actual")),
                         ("全屏 / 窗口", self.full), ("编辑", self.edit),
                         ("收藏 / 取消收藏", self.favorite)]:
            extra.addAction(text, fn)
        menu.addAction("设置…", self.preferences)
        return menu

    def context_menu(self, pos):
        menu = self.viewer_menu()
        menu.exec(self.canvas.mapToGlobal(pos))
        menu.deleteLater()

    def grid_menu(self, pos):
        menu = QMenu(self)
        menu.addAction("全选", self.select_all)
        menu.addAction("收藏 / 取消收藏", self.favorite)
        self.batch_actions(menu.addMenu("批量处理"))
        menu.addAction("打开文件所在位置", self.locate)
        menu.addAction("移至回收站", self.trash)
        menu.exec(self.grid.mapToGlobal(pos))
        menu.deleteLater()

    def custom_skin(self, reset=False):
        from PySide6.QtWidgets import QColorDialog

        if reset:
            self.tint = ""
        else:
            value = QColorDialog.getColor(QColor(self.tint or "#192739"), self, "选择窗口栏和相册背景")
            if not value.isValid():
                return
            self.tint = value.name()
        self.settings.setValue("customTint", self.tint)
        self.apply_config()

    def sync_background(self):
        if self.config["classic"] and not self.isFullScreen() and not self.playback.presenting:
            color = "#f8fdff"
        else:
            color = ["#000000" if self.config["classic"] else "#0e1116", "#000000",
                     "#d0d3d6", "#c8dcca"][self.config["background"]]
        if self.canvas.backgroundBrush().color() != QColor(color):
            self.canvas.setBackgroundBrush(QColor(color))

    def apply_config(self):
        prefix = "Ctrl+" if self.config["classic"] else ""
        self.first_action.setShortcut(prefix + "Home")
        self.last_action.setShortcut(prefix + "End")
        tint = self.tint or localdata.THEMES[self.config["skin"]]
        appearance.apply(self, tint)
        self.canvas.wheel = self.config["wheel"]
        self.canvas.pointer = self.config["pointer"]
        self.canvas.configure_view(self.config)
        self.playback.update_mask()
        self.sync_background()
        key = self.config["capture_key"]
        hot = "Ctrl+Alt+" + chr(65 + key)
        self.hotkey.bind(self.config["global"], key)
        self.snap_action.setShortcut(
            QKeySequence() if self.hotkey.active else QKeySequence(hot)
        )
        self.capture_btn.setToolTip("截取鼠标所在屏幕  " + hot + "，框选前按 Tab 换屏，Ctrl+A 全选")
        if self.config["global"] and not self.hotkey.active:
            self.statusBar().showMessage(
                "全局截图快捷键已被占用，仅在本窗口有效。", 6000
            )
        if not self.config["recent"]:
            self.forget()

    def check_updates(self, automatic=False):
        from updates import check
        check(self, automatic)

    def preferences(self):
        self.pause()
        dlg = Preferences(self, self.config, DEFAULTS)
        dlg.applied.connect(self.apply_preferences)
        try:
            if dlg.exec() != QDialog.Accepted:
                return
            new = dlg.values()
        finally:
            dlg.deleteLater()
        self.apply_preferences(new)

    def apply_preferences(self, new):
        reload = any(new[k] != self.config[k] for k in ("auto", "raw", "color"))
        if self.config["skin"] != new["skin"]:
            self.tint = ""
            self.settings.remove("customTint")
        if new["pinned"] != self.config["pinned"]:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, new["pinned"])
            self.show()
        self.config = new
        for k, v in new.items():
            self.settings.setValue("options/" + k, v)
        self.apply_config()
        if (
            reload
            and self.path
            and not self.dirty
            and self.stacked.currentWidget() is self.reader
        ):
            self.display(self.idx, True)
        self.sync()

    def toggle_strip(self):
        self.config["thumbs"] = not self.config["thumbs"]
        self.settings.setValue("options/thumbs", self.config["thumbs"])
        self.sync()

    def screensaver(self):
        from PySide6.QtCore import QProcess

        QProcess.startDetached("control.exe", ["desk.cpl,,1"])

    def wallpaper(self):
        if self.image is None:
            return
        if (
            QMessageBox.question(
                self,
                "桌面背景",
                "将当前画面保存为壁纸并更改 Windows 桌面背景？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            base = Path(os.environ["LOCALAPPDATA"]) / TITLE
            base.mkdir(exist_ok=True)
            dest = base / "wallpaper.bmp"
            images.write_checked(dest, images.encode(self.image, "bmp"), True)
            if not ctypes.windll.user32.SystemParametersInfoW(20, 0, str(dest), 3):
                raise ctypes.WinError()
        except Exception as e:
            message(self, e)

    def help(self):
        f = Path(__file__).with_name("使用说明.md")
        if f.is_file():
            from PySide6.QtWidgets import QTextBrowser

            view = QDialog(self)
            view.setWindowTitle("使用说明")
            view.resize(760, 610)
            text = QTextBrowser(view)
            text.setMarkdown(f.read_text(encoding="utf-8"))
            QVBoxLayout(view).addWidget(text)
            view.exec()
            view.deleteLater()
            return
        QMessageBox.information(
            self,
            TITLE,
            "Ctrl+O 打开文件，G 管理，左右键翻页，滚轮缩放。\nF11 全屏，F5 幻灯片，Esc 退出全屏。\nE 编辑，Ctrl+S 另存，Ctrl+Z 撤销，I 图片信息。",
        )

    def closeEvent(self, event):
        if not self.confirm():
            event.ignore()
            return
        from updates import ReleaseDialog
        for dialog in self.findChildren(ReleaseDialog):
            dialog.reject()
        self.stop_slides()
        self.release()
        self.hotkey.bind(False)
        QApplication.instance().removeNativeEventFilter(self.hotkey)
        self.settings.sync()
        event.accept()


def create_app():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setApplicationVersion(localdata.VERSION)
    app.setOrganizationName(TITLE)
    app.setApplicationDisplayName(TITLE)
    app.setWindowIcon(icon("app", n=128))
    style(app)
    app.translator = QTranslator(app)
    if app.translator.load(
        "qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    ):
        app.installTranslator(app.translator)
    return app


if __name__ == "__main__":
    app = create_app()
    if sys.argv[1:] == ["--self-test"]:
        from selftest import verify

        sys.exit(verify(app, Viewer))
    if Path(sys.executable).suffix.lower() == ".scr":
        import saver

        sys.exit(saver.run(app, sys.argv[1:]))
    import integration

    args = sys.argv[1:]
    link = None
    if args[:1] != ["--from-shell"]:
        from instance import connect_instance
        link = connect_instance(app, args, QSettings().value("options/multiple", True, type=bool))
        if link.forwarded:
            sys.exit(0)
    win = Viewer()
    win.canvas.enable_wheel_guide(win)
    if win.config["classic"] and args:
        win.showMaximized()
    else:
        win.show()
    if link is not None:
        link.attach(win)
        args = link.args
    QTimer.singleShot(500, lambda: integration.check_changes(win))
    if win.config["online_check"]:
        QTimer.singleShot(3200, win, lambda: win.check_updates(True))
    if len(args) == 3 and args[0] == "--from-shell":
        action, path = args[1:]
        QTimer.singleShot(0, lambda: win.shell_open(action, path))
    elif args:
        win.open_paths(args)
    sys.exit(app.exec())
