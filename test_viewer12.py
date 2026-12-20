from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings, QEvent, QSize, Qt
from PySide6.QtWidgets import QDialogButtonBox, QTabWidget, QTableWidget, QLabel, QMessageBox
import appearance
import dialogs
import images
import main
from widgets import Preferences


class Viewer12(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = QSettings(str(self.root/"viewer.ini"), QSettings.IniFormat)
        self.win = main.Viewer(self.settings)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.show()
        self.app.processEvents()
        self.file = self.root / "1-照片.jpg"
        img = Image.new("RGB",(50,30),"green")
        exif = Image.Exif()
        exif[274] = 6
        exif[271] = "CameraTest"
        img.save(self.file,exif=exif)

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete)
        self.tmp.cleanup()

    def test_chinese_identity_and_icon(self):
        from PySide6.QtGui import QImage, QPixmap
        from widgets import icon

        for name in (self.app.applicationName(), self.app.organizationName(),
                     self.app.applicationDisplayName(), self.win.windowTitle(),
                     self.win.brand_name.text().strip(),
                     self.win.home.findChild(QLabel, "headline").text()):
            self.assertEqual(name, "千千看图")
        self.assertEqual(self.app.applicationVersion(), "1.4")
        self.win.open_paths([str(self.file)])
        self.assertTrue(self.win.windowTitle().endswith("千千看图"))
        self.assertEqual(self.win.windowTitle().count("千千看图"), 1)
        master = QPixmap(str(Path(__file__).with_name("千千看图.png")))
        self.assertFalse(master.isNull())
        for n in (16, 32, 80, 128):
            expected = master.scaled(n, n, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            for actual in (icon("app", n=n), self.app.windowIcon(), self.win.windowIcon()):
                actual_image = actual.pixmap(QSize(n, n), 1.0).toImage()
                self.assertEqual(actual_image.convertToFormat(QImage.Format_RGBA8888),
                                 expected.toImage().convertToFormat(QImage.Format_RGBA8888))
        self.assertIn("*.千千看图设计", images.FILTER)
        self.assertNotIn("lumadesign", images.FILTER)

    def test_light_controls_keep_visible_marks(self):
        from editor import EditorDialog
        from PySide6.QtGui import QPalette

        self.win.open_paths([str(self.file)])
        ed = EditorDialog(Image.new("RGB", (64, 48)), self.win, tool="resize")
        ed.setAttribute(Qt.WA_DontShowOnScreen)
        ed.show()
        try:
            self.app.processEvents()
            check = ed.lock
            self.assertTrue(check.isChecked())
            self.assertGreater(check.palette().color(QPalette.Base).lightness(), 220)
            self.assertLess(check.palette().color(QPalette.Text).lightness(), 120)
            before = check.grab().toImage()
            check.setChecked(False)
            after = check.grab().toImage()
            self.assertGreater(max(abs(before.pixelColor(x, y).lightness() -
                                       after.pixelColor(x, y).lightness())
                                   for x in range(min(20, before.width()))
                                   for y in range(before.height())), 100)
        finally:
            ed.close()
            ed.deleteLater()
        menu = self.win.viewer_menu()
        menu.ensurePolished()
        self.assertGreater(menu.palette().color(QPalette.Window).lightness(), 220)
        menu.deleteLater()

    def test_home_tools_use_selected_photo_and_cancel(self):
        w = self.win
        actions = w.home.actions_by_tool
        with patch.object(w, "design") as design:
            actions["design"].click()
            design.assert_called_once_with()
        for key in ("ocr", "cutout", "edit"):
            with patch.object(main.QFileDialog, "getOpenFileName", return_value=(str(self.file), "")), \
                    patch.object(w, "smart") as smart, patch.object(w, "edit") as edit:
                actions[key].click()
                self.assertEqual(w.path, str(self.file))
                if key == "edit":
                    edit.assert_called_once_with()
                else:
                    smart.assert_called_once_with(key == "cutout")
        with patch.object(main.QFileDialog, "getOpenFileName", return_value=("", "")), \
                patch.object(w, "smart") as smart:
            actions["ocr"].click()
            smart.assert_not_called()

    def test_portrait_uses_free_corner_and_wide_image_docks_controls(self):
        w = self.win
        for file, size, corner in (("tall.png", (480, 2600), True),
                                   ("wide.png", (2600, 900), False)):
            p = self.root / file
            Image.new("RGB", size, "green").save(p)
            w.open_paths([str(p)])
            self.app.processEvents()
            self.assertEqual(w._inset_header, corner)
            self.assertEqual(w.stacked.y() == 0, corner)
            self.assertGreaterEqual(w.header.x(), 0)
            if corner:
                self.assertGreater(w.header.x(), w.width() * .7)
                self.assertEqual(w.canvas.viewport().height(), w.stacked.height())
                self.assertEqual(w.canvas.zoom_percent(), round(100 * (w.canvas.viewport().height() - 10)
                                 * w.canvas.viewport().devicePixelRatioF() / 2600))
            w.full()
            self.assertTrue(w.header.isHidden())
            w.full()
            self.assertTrue(w.header.isVisible())
        w.manage()
        self.app.processEvents()
        self.assertGreater(w.stacked.y(), 0)

    def test_classic_resize_presets_quality_and_estimate(self):
        from editor import EditorDialog
        import images
        w = self.win
        w.open_paths([str(self.file)])
        dialog = EditorDialog(w.image, w, "resize")
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.direct_resize and dialog.width_px.isVisible())
        self.assertFalse(dialog.common_sizes.isEnabled())
        self.assertEqual(dialog.output_quality(), 92)
        dialog.preset_mode.click()
        self.assertFalse(dialog.width_px.isEnabled())
        self.assertTrue(dialog.common_sizes.isEnabled())
        self.assertEqual((dialog.width_px.value(), dialog.height_px.value()), (60, 100))
        dialog.pixel_mode.click()
        dialog.percent.setValue(50)
        dialog.small_file.click()
        with patch("images.encode", wraps=images.encode) as encode:
            dialog.estimate_size()
            self.assertEqual(encode.call_args.args[1:], ("jpg", 75))
        self.assertIn("预计", dialog.after_info.text())
        self.assertEqual(dialog.view.world, (15, 25))
        def save(d):
            self.assertEqual(d.quality.value(), 75)
            return 0
        with patch.object(dialogs.SaveAs, "exec", save):
            dialog.save_copy()
        dialog.accept()
        self.assertEqual(dialog.result_image.size, (15, 25))
        self.assertEqual(w.image.size, (30, 50))

    def test_top_row_theme_and_fullscreen(self):
        w = self.win
        self.assertTrue(w.home.open_button.isVisible())
        self.assertEqual(w.home.open_button.text(),"打开图片")
        self.assertTrue(w.menuBar().isHidden())
        self.assertEqual([i.accessibleName() for i in [w.main_menu_button,w.skin_button,w.full_button]],
                         ["主菜单","换肤","全屏  F11"])
        w.full()
        w.full()
        self.assertFalse(w.menuBar().isVisible())
        appearance.change(w,False,2)
        self.assertTrue(w.menuBar().isVisible())
        self.assertFalse(w.home.light)
        self.assertEqual(self.settings.value("options/skin"),2)
        appearance.change(w,True,0)
        self.assertTrue(w.home.light)
        w.open_paths([str(self.file)])
        self.assertTrue(w.capture_btn.isHidden())
        self.assertTrue(all(b.isVisible() for b in (w.main_menu_button,w.skin_button,w.full_button)))
        self.assertTrue(w.snap_action.isEnabled())
        self.assertTrue(all(b.isEnabled() for b in w.requires))
        appearance.change(w,False,2)
        self.assertTrue(w.capture_btn.isVisible())

    def test_manager_folder_scale_and_export(self):
        w = self.win
        sub = self.root / "子目录"
        sub.mkdir()
        (sub / self.file.name).write_bytes(self.file.read_bytes())
        w.folder(str(self.root))
        w.folder(str(sub))
        self.assertEqual(w.manager_folder, sub)
        w.parent_folder()
        self.assertEqual(w.manager_folder, self.root)
        w.previous_folder()
        self.assertEqual(w.manager_folder, sub)
        w.grid_scale.setValue(211)
        self.assertEqual(w.grid.iconSize().width(), 211)
        self.assertEqual(self.settings.value("manager/width", type=int), 211)
        w.select_all()
        w.manager_star.click()
        self.assertEqual(w.favorites, [str(sub/self.file.name)])
        output = self.root / "导出"
        output.mkdir()
        (output/self.file.name).write_bytes(b"preserved")
        with patch.object(main.QFileDialog,"getExistingDirectory",return_value=str(output)), \
             patch.object(QMessageBox,"information") as report:
            w.export_favorites()
            self.assertIn("已导出 1 张",report.call_args.args[2])
        self.assertEqual((output/self.file.name).read_bytes(), b"preserved")
        self.assertEqual((output/"1-照片_1.jpg").read_bytes(), self.file.read_bytes())

    def test_manager_five_batch_modes(self):
        w = self.win
        w.open_paths([self.file])
        self.assertTrue(w.oriented.isVisible())
        w.show_manager()
        with patch.object(w,"batch") as calls:
            menu = main.QMenu(w)
            w.batch_actions(menu)
            for action in menu.actions():
                action.trigger()
            self.assertEqual([item.args[0] for item in calls.call_args_list],
                             ["convert","rename","watermark","text","orient"])
        self.assertGreaterEqual(len(w.manager_batch.menu().actions()), 5)

    def test_classic_context_and_print_cancellation(self):
        w = self.win
        w.open_paths([self.file])
        menu = w.viewer_menu()
        actions = menu.actions()
        self.assertEqual([a.text().split("\t")[0] for a in actions[:3]],
                         ["高级打印…","系统打印…","复制图片"])
        with patch.object(w, "edit") as edit:
            actions[5].trigger()
            edit.assert_called_once_with("crop")
            actions[7].trigger()
            edit.assert_called_with("resize")
        with patch("PySide6.QtPrintSupport.QPrintDialog") as dialog, \
             patch("PySide6.QtGui.QPainter") as painter:
            dialog.return_value.exec.return_value = 0
            w.system_print()
            dialog.return_value.exec.assert_called_once()
            painter.assert_not_called()

    def test_tree_visibility(self):
        w=self.win
        w.folder(str(self.root))
        self.assertFalse(w.tree.isHidden())
        w.collapse_tree.click()
        self.assertTrue(w.tree.isHidden())
        self.assertEqual(w.collapse_tree.toolTip(),"展开目录树")
        self.assertFalse(self.settings.value("manager/treeOpen",type=bool))
        w.collapse_tree.click()
        self.assertTrue(w.tree.isVisible())

    def test_slide_order_controls_keep_existing_values_and_independent_loop(self):
        w = self.win
        dlg = Preferences(w, dict(w.config, classic=True, order=1, loop=False), main.DEFAULTS)
        order = dlg.controls["order"]
        self.assertTrue(order.sequential.isChecked() and order.reverse.isChecked())
        self.assertFalse(order.loop.isChecked())
        self.assertEqual(dlg.values()["order"], 1)
        order.shuffle.click()
        self.assertFalse(order.reverse.isEnabled())
        order.loop.click()
        self.assertTrue(dlg.values()["loop"])
        self.assertEqual(dlg.values()["order"], 2)
        order.sequential.click()
        self.assertEqual(dlg.values()["order"], 1)
        order.reverse.click()
        self.assertEqual(dlg.values()["order"], 0)
        order.loop.click()
        order.shuffle.click()
        dlg.restore(main.DEFAULTS, 1)
        self.assertEqual(dlg.values()["order"], 2)
        self.assertFalse(dlg.values()["loop"])
        dlg.restore(main.DEFAULTS, 3)
        self.assertTrue(order.sequential.isChecked() and order.reverse.isEnabled())
        self.assertFalse(order.reverse.isChecked())
        self.assertTrue(dlg.values()["loop"])
        self.assertEqual(dlg.values()["order"], 0)
        dlg.deleteLater()

    def test_edited_options_page_reset_apply_then_cancel(self):
        w=self.win
        dlg=Preferences(w,w.config,main.DEFAULTS)
        dlg.applied.connect(w.apply_preferences)
        self.assertEqual(dlg.tabs.count(),5)
        self.assertEqual(dlg.tabs.tabText(4), "升级")
        self.assertFalse(dlg.controls["online_check"].isChecked())
        dlg.controls["effect"].setCurrentIndex(6)
        self.assertFalse(dlg.sample.pixmap().isNull())
        dlg.controls["unique_save"].setChecked(True)
        dlg.controls["multiple"].setChecked(False)
        dlg.navigation.setCurrentRow(3)
        self.assertEqual(dlg.tabs.currentIndex(),3)
        dlg.restore_tab.click()
        self.assertEqual(dlg.controls["effect"].currentIndex(),main.DEFAULTS["effect"])
        self.assertTrue(dlg.values()["unique_save"])
        dlg.actions.button(QDialogButtonBox.Apply).click()
        self.assertTrue(w.config["unique_save"])
        self.assertFalse(self.settings.value("options/multiple",type=bool))
        dlg.restore(main.DEFAULTS)
        dlg.reject()
        self.assertTrue(w.config["unique_save"])
        dlg.deleteLater()

    def test_classic_navigation_does_not_reassign_bare_home_end(self):
        w = self.win
        self.assertEqual([a.shortcut().toString() for a in (w.first_action,w.last_action)],
                         ["Ctrl+Home","Ctrl+End"])
        w.apply_preferences(dict(w.config, classic=False))
        self.assertEqual([a.shortcut().toString() for a in (w.first_action,w.last_action)],
                         ["Home","End"])

    def test_close_cancels_update_and_removes_partial_file(self):
        import updates
        with patch.object(updates.ReleaseDialog, "request") as req:
            self.win.check_updates()
            dlg = self.win.findChild(updates.ReleaseDialog)
            self.assertTrue(dlg.isVisible())
            dlg.download = updates.Download(self.root / "sample.zip", 10, "0"*64)
            path = Path(dlg.download.f.name)
            self.assertTrue(path.exists())
            preferences = Preferences(self.win, self.win.config, main.DEFAULTS)
            updates.check(preferences)
            req.assert_called_once()
            self.win.close()
            self.assertFalse(path.exists())
            self.assertFalse(dlg.isVisible())

    def test_file_details_and_exif(self):
        w=self.win
        w.open_paths([str(self.file)])
        dlg=dialogs.info_dialog(w,w.path,w.image,w.photo)
        tabs=dlg.findChild(QTabWidget)
        self.assertEqual([tabs.tabText(i) for i in (0,1)],["常规","EXIF"])
        self.assertEqual(tabs.widget(0).item(0,1).text(),self.file.name)
        self.assertEqual(tabs.widget(0).item(2,1).text(),"30 × 50 像素")
        self.assertIsInstance(tabs.widget(1),QTableWidget)
        self.assertTrue(tabs.widget(1).findItems("CameraTest",Qt.MatchExactly))
        no=dialogs.info_dialog(w,"",w.image,None)
        self.assertIsInstance(no.findChild(QTabWidget).widget(1),QLabel)
        dlg.deleteLater()
        no.deleteLater()

    def test_crop_preview_return_export_and_finish(self):
        from editor import EditorDialog
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QPushButton, QDialog
        w=self.win
        w.open_paths([str(self.file)])
        orig=self.file.read_bytes()
        ed=EditorDialog(w.image,w,"crop")
        ed.set_crop((3, 4, 19, 25))
        destination = self.root / "result.png"
        def action(name):
            def run():
                dlg=QApplication.activeModalWidget()
                for btn in dlg.findChildren(QPushButton):
                    if btn.text()==name:
                        btn.click()
                        return
                dlg.reject()
            QTimer.singleShot(50,run)
        action("返回")
        ed.preview_crop()
        self.assertEqual(ed.crop_box,(3,4,19,25))
        self.assertEqual(ed.current.size,(30,50))
        def output():
            dlg=QApplication.activeModalWidget()
            dlg.ext.setCurrentText("png")
            dlg.output.setText(str(destination))
            dlg.save()
        QTimer.singleShot(50,output)
        ed.save_crop()
        with Image.open(destination) as saved:
            self.assertEqual(saved.size,(16,21))
        self.assertEqual(self.file.read_bytes(),orig)
        action("完成")
        ed.preview_crop()
        self.assertEqual(ed.result(),QDialog.Accepted)
        self.assertEqual(ed.result_image.size,(16,21))
        ed.deleteLater()

    def test_folder_boundary_asks_remembers_and_skips_empty(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        for folder in ("a","b","c"):
            (self.root/folder).mkdir()
        one=self.root/"a/one.png"
        two=self.root/"c/two.png"
        for p in (one,two):
            Image.new("RGB",(4,3),"blue").save(p)
        w=self.win
        w.open_paths([str(one)])
        w.config["end"]=3
        def answer():
            box=QApplication.activeModalWidget()
            box.checkBox().setChecked(True)
            next(b for b in box.buttons() if "下一个" in b.text()).click()
        QTimer.singleShot(50,answer)
        w.turn(1)
        self.assertEqual(Path(w.path),two)
        self.assertEqual(self.settings.value("options/end",type=int),1)
        w.turn(-1)
        self.assertEqual(Path(w.path),one)

    def test_auto_rename_without_overwriting(self):
        w=self.win
        w.open_paths([str(self.file)])
        w.config["unique_save"]=True
        before=self.file.read_bytes()
        dlg=dialogs.SaveAs(w,w.image,w.path)
        dlg.output.setText(w.path)
        with patch.object(QMessageBox,"question") as q:
            dlg.save()
            q.assert_not_called()
        self.assertEqual(self.file.read_bytes(),before)
        self.assertEqual(Path(dlg.result_path).name,"1-照片_1.jpg")
        self.assertTrue(Path(dlg.result_path).is_file())
        dlg.deleteLater()

    def test_delayed_loading_and_error(self):
        w = self.win
        real = images.Photo
        def slow(*args):
            time.sleep(.28)
            return real(*args)
        with patch.object(images,"Photo",slow):
            w.open_paths([str(self.file)])
        label = w.stacked.findChild(QLabel,"imageLoading")
        self.assertTrue(label.isHidden())
        self.assertEqual(w.image.size,(30,50))
        with patch.object(images, "Photo", side_effect=OSError("failure")):
            with self.assertRaisesRegex(OSError,"failure"):
                appearance.load_photo(w,w.path)

    def test_orient_refresh_and_keep_manager(self):
        w=self.win
        w.open_paths([str(self.file)])
        w.show_manager()
        old=w.loaded_stamp
        with patch("batch.BatchDialog") as ctor:
            dlg=ctor.return_value
            dlg.renamed={}
            dlg.changed_originals={self.file}
            dlg.exec.side_effect=lambda: Image.new("RGB",(41,24),"blue").save(self.file)
            w.batch("orient")
        self.assertEqual(w.image.size,(41,24))
        self.assertNotEqual(w.loaded_stamp,old)
        self.assertEqual(w.stacked.currentWidget(),w.manager)

