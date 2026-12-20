"""Light viewer surface and the compact title controls. No original skin files."""
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMenu, QPushButton
from widgets import PATHS, button, icon

PATHS.update({
    "mainmenu": "M4 6h16M4 12h16M4 18h16",
    "skin": "M8 4a4 4 0 0 0 8 0l6 3-3 5-2-1v9H7v-9l-2 1-3-5Z",
    "tree": "M3 4h18v16H3ZM9 4v16M5 8h2m-2 4h2",
    "saver": "M2 4h20v13H2ZM8 21h8m-4-4v4M6 13l3-3 2 2 4-5 3 4",
})
LIGHT = """
QMenu {background:#fbfcfd;color:#243440;border:1px solid #d9e1e9;padding:4px 0;}
QMenu::item {padding:3px 24px;}
QMenu::item:selected {background:#e1effd;color:#103f72;}
QMenu::item:disabled {color:#8793a0;}
QMenu::separator {height:1px;background:#e0e7ee;margin:3px 6px;}
QMessageBox#folderBoundary {background:#f8fbfe;color:#25384a;}
QMessageBox#folderBoundary QLabel, QMessageBox#folderBoundary QCheckBox {
    background:#f8fbfe;color:#25384a;}
QMessageBox#folderBoundary QPushButton {background:white;color:#214467;border:1px solid #c3d5e6;}
QMessageBox#folderBoundary QPushButton:default {background:#1478dc;color:white;}
QMessageBox#folderBoundary QPushButton:hover {background:#dceeff;color:#163d67;}
QFrame#bar, QStatusBar {background:#f8fdff;border:0;color:#465769}
QFrame#bar {border-bottom:1px solid #dde7ef}
QFrame#bar QPushButton, QFrame#bar QLabel {color:#33495c;background:transparent}
QFrame#bar QPushButton:hover {background:#e2effb}
QFrame#bar QPushButton:pressed, QFrame#bar QPushButton:checked {background:#cce6fe;color:#1264bd}
QFrame#bar QPushButton:disabled {color:#8da0b3}
QStatusBar QLabel {color:#41566c}
QWidget#manager {background:#f8fdff}
QWidget#manager QLineEdit, QWidget#manager QComboBox, QWidget#manager QPushButton,
QWidget#manager QTreeView, QWidget#manager QLabel, QWidget#manager QCheckBox {
 background:#fff;color:#324a60;border-color:#dae5ef}
QWidget#manager QPushButton:hover {background:#dfeeff}
QWidget#manager QPushButton:disabled {background:#f6f8fb;color:#8899aa}
QWidget#manager QSlider::groove:horizontal {height:3px;background:#d0dce8}
QWidget#manager QSlider::sub-page:horizontal {background:#589be0}
QWidget#manager QSlider::handle:horizontal {width:13px;margin:-6px 0;border-radius:7px;
    border:1px solid #8bbde9;background:#fff}
QWidget#manager QScrollBar:vertical {background:#f1f6fb;width:12px}
QWidget#manager QScrollBar::handle:vertical {background:#c3d6e8;min-height:30px;border-radius:5px}
QWidget#manager QScrollBar::add-line:vertical,QWidget#manager QScrollBar::sub-line:vertical {height:0}
QWidget#manager QPushButton#primary {background:#1478dc;color:white}
QWidget#manager QTreeView::item {padding:4px}
QWidget#manager QTreeView::item:selected {background:#dceeff;color:#1461a9}
QListWidget#gallery {background:#f1f6fb;color:#2b4258;border:0}
QListWidget#gallery::item:selected {background:#dfefff;border:1px solid #4c96ec;color:#144677}
QListWidget#gallery::item:hover {background:#e8f2fc}
QWidget#manager QComboBox QAbstractItemView {background:#fff;color:#324a60}
"""
HOME = """
QLabel#headline {color:#2c445c;font-size:22px;font-weight:600}
QLabel#muted {color:#617892}
QPushButton {background:#e9f2fb;color:#2c567c;border:1px solid #d6e6f5;padding:7px 14px}
QPushButton:hover {background:#d9ecff}
QPushButton#primary {color:white;background:#1478dc;border:0;padding:12px 32px;font-size:17px}
QPushButton#primary:hover {background:#0568c7}
"""


def add_title_controls(w, box):
    def menu():
        m = QMenu(w)
        pin = m.addAction("窗口始终置顶显示\tT", w.pin)
        pin.setCheckable(True)
        pin.setChecked(w.config["pinned"])
        m.addAction("打开图片…\tCtrl+O", w.pick)
        m.addAction("打开文件夹…", w.folder)
        m.addAction("打开图片管理器", w.manage)
        import integration
        m.addAction("文件关联与默认应用…", lambda: integration.show(w))
        m.addSeparator()
        w.batch_actions(m)
        m.addSeparator()
        tools = m.addMenu("全部功能")
        for item in w.menuBar().actions():
            if item.menu() is not None:
                tools.addMenu(item.menu())
        m.addSeparator()
        m.addAction("设置…", w.preferences)
        m.addAction("退出", w.close)
        at = w.main_menu_button
        m.exec(at.mapToGlobal(QPoint(at.width() - m.sizeHint().width(), at.height())))
        m.deleteLater()

    def themes():
        m = QMenu(w)
        for name, compact, skin in [
            ("经典浅色", True, 0), ("经典深色", False, 0), ("深蓝", False, 1),
            ("森林", False, 2), ("极简黑", False, 3),
        ]:
            action = m.addAction(name)
            action.setCheckable(True)
            action.setChecked(not w.tint and (compact, skin) == (w.config["classic"], w.config["skin"]))
            action.triggered.connect(lambda checked=False, c=compact, s=skin: change(w, c, s))
        m.addSeparator()
        m.addAction("自定义颜色…", w.custom_skin)
        at = w.skin_button
        m.exec(at.mapToGlobal(QPoint(at.width() - m.sizeHint().width(), at.height())))
        m.deleteLater()

    w.main_menu_button = button("", menu, "mainmenu", "主菜单")
    w.skin_button = button("", themes, "skin", "换肤")
    w.full_button = button("", w.full, "full", "全屏  F11")
    for ctrl in [w.main_menu_button, w.skin_button, w.full_button]:
        box.addWidget(ctrl)


def change(w, classic, skin):
    w.tint = ""
    w.settings.remove("customTint")
    for key, val in (("classic", classic), ("skin", skin)):
        w.config[key] = val
        w.settings.setValue("options/" + key, val)
    w.apply_config()


def load_photo(w, path):
    """Show a centered waiting label only if decoding takes longer than a short turn."""
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QLabel
    from PySide6.QtCore import Qt
    from images import Photo

    args = path, w.config["auto"], w.config["raw"], w.config["color"]
    if not w.config["loading"] or w.slide.isActive():
        return Photo(*args)

    class LoadThread(QThread):
        error = None
        photo = None

        def run(self):
            try:
                self.photo = Photo(*args)
            except Exception as exc:
                self.error = exc

    job = LoadThread()
    job.start()
    if not job.wait(220):
        label = QLabel("正在加载图像…", w.stacked)
        label.setAlignment(Qt.AlignCenter)
        label.setObjectName("imageLoading")
        label.setStyleSheet("color:white;background:#293e52;border-radius:7px;padding:13px 24px")
        label.adjustSize()
        label.move(w.stacked.rect().center() - label.rect().center())
        try:
            label.show()
            label.raise_()
            label.repaint()
        finally:
            job.wait()
            label.hide()
            label.deleteLater()
    if job.error is not None:
        raise job.error
    return job.photo


def position_header(w):
    """Share the top corner with tall images when the unused margin is wide enough."""
    from PySide6.QtCore import Qt
    photo = w.image
    inset = False
    if w.config["classic"] and w.stacked.currentWidget() is w.reader and photo is not None:
        available = w.centralWidget().size()
        bounds = w.canvas.sceneRect()
        if w.canvas.mode == "fit" and not bounds.isEmpty():
            span = min(bounds.width() / w.canvas.devicePixelRatioF(),
                       available.height() * bounds.width() / bounds.height())
        else:
            span = bounds.width() * w.canvas.transform().m11()
        inset = (available.width() - span) / 2 >= 130
    if getattr(w, "_inset_header", False) == inset:
        return
    w._inset_header = inset
    layout = w.central_grid
    layout.removeWidget(w.header)
    if inset:
        layout.addWidget(w.header, 1, 0, Qt.AlignRight | Qt.AlignTop)
        w.header.raise_()
    else:
        layout.addWidget(w.header, 0, 0)


def sync_header(w):
    if not hasattr(w, "header"):
        return
    classic = w.config["classic"]
    compact = classic and w.stacked.currentWidget() in (w.reader, w.failed_view)
    for b in w.header_tools:
        b.setVisible(not classic or (w.stacked.currentWidget() is w.manager and b not in w.requires))
    w.brand_name.setVisible(not compact)
    w.header.layout().itemAt(0).widget().setVisible(not compact)
    w.header.layout().setContentsMargins(8, 0 if compact else 5, 8, 0 if compact else 5)
    for b in (w.main_menu_button, w.skin_button, w.full_button):
        b.setFixedSize(31 if compact else 36, 27 if compact else 34)
    position_header(w)
    w.menuBar().setVisible(not w.config["classic"] and not w.isFullScreen())


def apply(w, tint):
    from playback import recolor

    classic = w.config["classic"]
    light = (QColor(tint).lightness() >= 160) if tint else classic
    surface = LIGHT if light else ""
    if tint:
        surface += "QFrame#bar,QMenuBar,QStatusBar,QListWidget#gallery {background:" + tint + ";}"
    w.setStyleSheet(surface)
    w.brand_name.setStyleSheet(
        "font-weight:600;font-size:15px;color:" + ("#28507b" if light else "#93e0cd"))
    w.home.light = light
    w.home.setStyleSheet(HOME if light else "")
    w.home.update()
    w.home.open_button.setText("打开图片" if classic else "打开文件")
    for root in (w.header, w.manager, w.home):
        for b in root.findChildren(QPushButton):
            glyph = b.property("glyph")
            if glyph:
                fg = ("#ffffff" if light else "#10332e") if b.objectName() == "primary" else (
                    "#324a60" if light else "#c3d2dc")
                b.setIcon(icon(glyph, fg))
    recolor(w, "#324a60" if light else "#c3d2dc")
    sync_header(w)

