"""Packaged runtime smoke test. Only runs with the explicit --self-test flag."""

from pathlib import Path
import tempfile
import json
import traceback
from collections import Counter


def verify(app, viewer):
    from PySide6.QtCore import Qt, QSettings, QEvent
    import images
    from PIL import Image, ImageDraw, ImageFont

    report = {"passed": False, "checks": []}

    def check(ok, key):
        if not ok:
            raise RuntimeError(key)
        report["checks"].append(key)

    try:
        with tempfile.TemporaryDirectory(prefix="千千看图-自检-") as td:
            base = Path(td)
            QSettings.setDefaultFormat(QSettings.IniFormat)
            QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(base))
            win = viewer(QSettings(str(base / "test.ini"), QSettings.IniFormat))
            win.setAttribute(Qt.WA_DontShowOnScreen, True)
            win.show()
            app.processEvents()
            check(not win.grab().isNull(), "Qt Windows window")
            import dialogs
            import instance
            from widgets import Preferences
            from PySide6.QtWidgets import QLabel, QTabWidget
            from PySide6.QtGui import QImage, QPixmap
            from PySide6.QtCore import QSize

            report["product"] = app.applicationDisplayName()
            report["version"] = app.applicationVersion()
            check(all(name == "千千看图" for name in (
                app.applicationName(), app.applicationDisplayName(), app.organizationName(),
                win.windowTitle(), win.brand_name.text().strip(),
                win.home.findChild(QLabel, "headline").text())), "中文产品名与首页")
            art = QPixmap(str(Path(__file__).with_name("千千看图.png")))
            check(not art.isNull() and art.hasAlphaChannel(), "透明应用图标")
            def same_icon(window, n=32):
                icon = window.windowIcon().pixmap(QSize(n, n), 1.0)
                reference = art.scaled(n, n, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                return (not icon.isNull() and icon.toImage().convertToFormat(QImage.Format_RGBA8888)
                        == reference.toImage().convertToFormat(QImage.Format_RGBA8888))
            check(all(same_icon(win, size) for size in (16, 32, 80, 128)), "查看器图标")


            connection = instance.connect_instance(app, [], True)
            check(not connection.forwarded and connection.args == [], "Windows instance module")
            check(win.home.light and win.main_menu_button.isVisible(), "light landing window")
            settings = Preferences(win, win.config)
            settings.tabs.setCurrentIndex(3)
            check(settings.tabs.count() == 4 and not settings.sample.pixmap().isNull(), "four settings pages and preview")
            check(same_icon(settings), "设置图标")
            settings.deleteLater()
            src = base / "示例 2026.png"
            im = Image.new("RGB", (680, 160), "white")
            draw = ImageDraw.Draw(im)
            draw.text(
                (42, 36),
                "千千看图 2026",
                fill="black",
                font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 56),
            )
            im.save(src)
            win.open_paths([str(src)])
            app.processEvents()
            check(win.image.size == im.size and win.idx == 0, "image")
            props = dialogs.info_dialog(win, str(src), win.image, win.photo)
            check(props.findChild(QTabWidget).count() == 2, "image info and EXIF tabs")
            check(same_icon(props) and win.windowTitle().endswith("千千看图"), "图片信息图标与标题")
            props.deleteLater()
            check(win.playback.seconds.maximum() == 120 and win.toolbar.isVisible(), "viewer and slide controls")
            win.rotate(1)
            check(win.image.size == (160, 680), "rotate")
            win.history(False)
            check(not win.dirty and win.image.size == im.size, "undo")
            from editor import EditorDialog
            from batch import BatchDialog

            editor = EditorDialog(win.image, win, "crop")
            batch = BatchDialog([str(src)], win, "convert")
            check(
                not editor.grab().isNull() and not batch.grab().isNull(),
                "editor & batch",
            )
            check(same_icon(editor) and same_icon(batch), "编辑与批量工具图标")
            check(batch.rename_tabs.count() == 3, "rename modes")
            check(not batch.orient_write.isChecked(), "rotate copy by default")
            editor.set_mode("crop")
            editor.set_crop((10, 20, 60, 90))
            check(editor._render(editor.current).size == (50, 70)
                  and editor.crop_preview_btn.isEnabled(), "crop preview controls")
            import rawpy, send2trash

            check(
                rawpy.libraw_version and callable(send2trash.send2trash),
                "rawpy & trash import",
            )
            for ext in ("webp", "heic", "avif", "jpg", "png", "jp2"):
                p = base / ("copy." + ext)
                images.write_checked(p, images.encode(win.image, ext))
                with Image.open(p) as saved:
                    check(saved.size == im.size, ext)
            import pypdfium2, pypdf, pdfdesk, ofd

            doc = base / "文档.pdf"
            im.save(doc, "PDF")
            with pypdfium2.PdfDocument(str(doc)) as pdf:
                check(not pdfdesk.render_page(pdf, 0, 1, 0).isNull(), "PDF rendering")
                pdfdesk.export_docx(pdf, [0], base / "result.docx")
                check((base / "result.docx").stat().st_size > 500, "Word export")
            check(
                callable(ofd.convert) and len(pypdf.PdfReader(str(doc)).pages) == 1,
                "OFD import & PDF read",
            )
            import numpy as np
            import imagecodecs as ic
            import formats, thumbs_win, frames, saver, design
            from PIL import ImageCms

            for key in ("jpegxr", "jpegxl", "rgbe", "exr", "jpegls"):
                ext = next(k for k, v in formats.CODECS.items() if v == key)
                a = np.zeros((16, 16, 3), "f4" if key in ("exr", "rgbe") else "u1")
                a[:, :, 0] = 1 if a.dtype.kind == "f" else 255
                f = base / ("encoded." + ext)
                f.write_bytes(getattr(ic, key + "_encode")(a))
                with images.open_image(f) as decoded:
                    check(decoded.getpixel((2, 2))[0] >= 240 and decoded.size == (16, 16), key)

            icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            copy = im.copy()
            copy.info["icc_profile"] = icc
            check(formats.managed(copy)[1] == "ICC → sRGB", "ICC")
            check(thumbs_win.preview(src, 64)[0:2] == (64, 15), "native x64 thumbnail")
            board = design.DesignDialog(im, win)
            check(not board.grab().isNull() and board.document is not None, "design")
            check(same_icon(board), "设计窗口图标")
            board.deleteLater()
            check(
                saver.playlist(str(base)) and saver.parse(["/p:127"]) == ("p", 127), "screen saver"
            )
            movie = base / "two.gif"
            Image.new("RGB", (12, 12), "red").save(
                movie,
                save_all=True,
                append_images=[Image.new("RGB", (12, 12), "blue")],
                duration=[40, 80],
                loop=0,
            )
            project = frames.Animation(movie)
            project.duplicate(0)
            for ext in ("gif", "apng", "webp"):
                dest = base / ("three." + ext)
                project.save(dest)
                revised = frames.Animation(dest)
                check([f.delay for f in revised.frames] == [40, 40, 80], "3 frames " + ext)
            tabs = pdfdesk.PdfTabs(win)
            tabs.setAttribute(Qt.WA_DontShowOnScreen, True)
            start = tabs.new_tab()
            check(start is tabs.new_tab() and tabs.tabs.count() == 1, "new PDF tab")
            tabs.open_path(str(doc))
            ai = base / "内嵌 PDF.ai"
            ai.write_bytes(doc.read_bytes())
            tabs.open_path(str(ai))
            check(tabs.tabs.count() == 2, "PDF and compatible AI tabs")
            check(same_icon(tabs) and same_icon(tabs.tabs.widget(0)), "文档窗口图标")
            while tabs.tabs.count():
                reader = tabs.tabs.widget(0)
                tabs.tabs.removeTab(0)
                reader.host = None
                reader.close()
            tabs.close()
            win.close()
            win.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            import vision

            vision.PROFILE = base
            text = vision.recognize(im)
            report["ocr"] = text
            check("看图" in text and "2026" in text, "OCR")
            mask = vision.remove_background(im).getchannel("A").getextrema()
            check(mask[1] - mask[0] > 120, "cutout")
            report["providers"] = {}
            for name in ("ch_PP-OCRv4_det_infer", "ch_PP-OCRv4_rec_infer", "u2netp"):
                profile = vision.model(name).end_profiling()
                events = json.loads(Path(profile).read_text("utf-8"))
                counts = Counter(e["args"].get("provider") for e in events if e["cat"] == "Node")
                report["providers"][name] = dict(counts)
                check(counts["DmlExecutionProvider"] > 0, "GPU " + name)
        report["passed"] = True
    except Exception:
        report["failure"] = traceback.format_exc()
    try:
        with open(images.unique("千千看图-自检.json"), "x", encoding="utf8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    except OSError:
        return 2
    return 0 if report["passed"] else 1
