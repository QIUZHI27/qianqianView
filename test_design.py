import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from design import DesignDialog
from design_model import Layer, Project, export, load_project, output_size, render, save_project, templates
from images import qimage


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(QMessageBox, "warning", side_effect=lambda _, title, msg: self.fail(f"{title} {msg}")))
        self.folder = Path(temp.name)
        self.path = self.folder / "海报 二稿.千千看图设计"
        self.media = {"photo": qimage(Image.new("RGBA", (60, 30), (255, 0, 0, 127)))}
        self.doc = Project("新年好", 160, 120, "#ffffff", [
            Layer("image", 0, 0, 160, 120, asset="photo"),
            Layer("rect", 50, 10, 70, 80, color="#006655"),
            Layer("oval", 50, 10, 70, 80, visible=False),
            Layer("text", 10, 95, 140, 22, text="愿你平安", size=14, align=1),
        ])

    def dialog(self, **kwargs):
        ed = DesignDialog(**kwargs)
        self.addCleanup(ed.deleteLater)
        return ed

    def test_templates_are_editable_and_distinct(self):
        stock = templates()
        self.assertGreaterEqual(len(stock), 9)
        self.assertEqual(stock[-1].layers, [])
        thumbs = [render(d, {}, thumbnail=144) for d in stock]
        for j, thumb in enumerate(thumbs):
            self.assertEqual(max(thumb.width(), thumb.height()), 144)
            self.assertNotIn(thumb, thumbs[:j])
        stock[0].clone().layers[0].text = "覆写"
        self.assertEqual(stock[0], templates()[0])

    def test_render_and_high_resolution_export(self):
        result = render(self.doc, self.media, 4)
        self.assertEqual(result.pixelColor(220, 180).name(), "#006655")
        self.assertEqual(result.pixelColor(20, 40).name(), "#ff8080")
        self.assertEqual((result.width(), result.height()), (640, 480))
        for ext in ("png", "jpg", "webp"):
            path = self.folder / ("高分辨率." + ext)
            export(path, self.doc, self.media, 3)
            with Image.open(path) as file:
                self.assertEqual(file.size, (480, 360))
            data = path.read_bytes()
            with self.assertRaises(FileExistsError):
                export(path, self.doc, self.media)
            self.assertEqual(path.read_bytes(), data)
        with self.assertRaises(ValueError):
            export(self.folder / "bad.pdf", self.doc, self.media)
        self.doc.width = 7500
        with self.assertRaises(ValueError):
            output_size(self.doc, 4)
        self.doc.height = 9000
        with self.assertRaises(ValueError):
            output_size(self.doc)

    def test_round_trip_and_failed_save_keeps_original(self):
        self.doc.layers.append(Layer("image", 0, 90, 12, 18, asset="photo", angle=-25))
        save_project(self.path, self.doc, self.media)
        with ZipFile(self.path) as arc:
            self.assertEqual(set(arc.namelist()), {"document.json", "media/photo.png"})
            self.assertEqual(json.loads(arc.read("document.json"))["format"], "千千看图设计")
        doc, media = load_project(self.path)
        self.assertEqual(doc, self.doc)
        self.assertEqual(render(doc, media), render(self.doc, self.media))
        with self.assertRaises(FileExistsError):
            save_project(self.path, doc, media)
        with patch("design_model._png", side_effect=OSError("disk full")), self.assertRaises(OSError):
            save_project(self.path, doc, media, overwrite=True)
        self.assertEqual(load_project(self.path)[0], self.doc)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_legacy_project_opens_and_save_as_migrates_only_the_copy(self):
        legacy = self.path.with_suffix(".lumadesign")
        save_project(legacy, self.doc, self.media)
        with ZipFile(legacy) as archive:
            self.assertEqual(json.loads(archive.read("document.json"))["format"], "lumadesign")
        previous = legacy.read_bytes()
        ed = self.dialog(project=legacy)
        self.assertEqual(ed.document, self.doc)
        self.assertNotIn("lumadesign", ed.windowTitle())
        with patch.object(QFileDialog, "getSaveFileName",
                          return_value=(str(self.path.with_suffix("")), "")) as picker:
            self.assertTrue(ed.save_as())
            self.assertEqual(picker.call_args.args[2], str(self.path))
            self.assertNotIn("lumadesign", picker.call_args.args[3])
        self.assertEqual(ed.filepath, self.path)
        self.assertEqual(legacy.read_bytes(), previous)
        self.assertEqual(load_project(self.path)[0], self.doc)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read("document.json"))["format"], "千千看图设计")

    def test_reject_missing_media_and_invalid_data(self):
        with self.assertRaises(ValueError):
            save_project(self.path, self.doc, {})
        save_project(self.path, self.doc, self.media)
        with ZipFile(self.path) as arc:
            payload = json.loads(arc.read("document.json"))
        for key, value in (("asset", "../photo"), ("kind", "script"), ("zoom", 500), ("angle", True)):
            obj = json.loads(json.dumps(payload))
            obj["document"]["layers"][0][key] = value
            with ZipFile(self.path, "w") as z:
                z.writestr("document.json", json.dumps(obj))
                z.writestr("media/photo.png", b"")
            with self.assertRaises(ValueError):
                load_project(self.path)
        with ZipFile(self.path, "w") as z:
            z.writestr("document.json", json.dumps(payload))
            z.writestr("../unexpected.txt", "bad")
        with self.assertRaises(ValueError):
            load_project(self.path)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_editor_seed_text_history_and_lock(self):
        ed = self.dialog(image=Image.new("RGB", (15, 30), "red"))
        self.assertTrue(ed.document.assets())
        ed.set_template(2)
        self.assertEqual(ed.document.assets(), {ed.seed})
        ed.add("text")
        ed.text.setPlainText("文字")
        ed.text.setPlainText("文字排版")
        self.assertEqual(ed.active().text, "文字排版")
        ed.undo()
        self.assertEqual(ed.active().text, "输入文字")
        ed.redo()
        self.assertEqual(ed.active().text, "文字排版")
        ed.duplicate()
        ed.shift(-1)
        ed.change("locked", True)
        state = ed.document.clone()
        ed.delete()
        ed.nudge(1, 0)
        self.assertEqual(ed.document, state)
        ed.change("visible", False)
        self.assertFalse(ed.active().visible)
        ed.change("locked", False)
        ed.delete()
        self.assertEqual(len(ed.document.layers), len(state.layers)-1)

    def test_import_save_and_reopen_without_source(self):
        ed = self.dialog()
        source = self.folder / "透明 素材.png"
        Image.new("RGBA", (20, 40), "teal").save(source)
        ed.select(2)
        ed.insert_files([str(source)], True)
        self.assertEqual(ed.active().kind, "image")
        self.assertIn(ed.active().asset, ed.assets)
        ed.insert_files([str(source)], False)
        self.assertEqual(len(ed.document.assets()), 2)
        ed.filepath = self.path
        self.assertTrue(ed.save())
        source.unlink()
        ed2 = self.dialog(project=self.path)
        self.assertEqual(ed2.document, ed.document)
        self.assertEqual(render(ed2.document, ed2.assets, thumbnail=120),
                         render(ed.document, ed.assets, thumbnail=120))
        ed2.dw.setValue(240)
        ed2.dh.setValue(300)
        ed2.resize_document()
        ed2.multiplier.setCurrentIndex(3)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            ed2.accept()
        self.assertIsNone(ed2.result_image)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            ed2.accept()
        self.assertEqual(ed2.result_image.size, (960, 1200))
        self.assertEqual(ed2.result_image.mode, "RGBA")

    def test_drag_and_resize(self):
        ed = self.dialog()
        ed.set_template(len(ed.stock)-1)
        ed.add("rect")
        ed.nudge(2, 0)
        board = ed.board
        board.resize(520, 520)
        start = board.area().center().toPoint()
        state = ed.document.clone()
        QTest.mouseClick(board, Qt.LeftButton, pos=start)
        self.assertEqual(ed.document, state)
        QTest.mousePress(board, Qt.LeftButton, pos=start)
        QTest.mouseRelease(board, Qt.LeftButton, pos=start+QPoint(30, 55))
        self.assertGreater(ed.active().y, state.layers[0].y)
        ed.undo()
        self.assertEqual(ed.document, state)
        pos = (board.area().topLeft() + ed.active().bounds().bottomRight()*board.area().width()/1200).toPoint()
        QTest.mousePress(board, Qt.LeftButton, pos=pos)
        QTest.mouseRelease(board, Qt.LeftButton, pos=pos+QPoint(17, 22))
        self.assertGreater(ed.active().w, state.layers[0].w)
        self.assertGreater(ed.active().h, state.layers[0].h)


if __name__ == "__main__":
    unittest.main()
