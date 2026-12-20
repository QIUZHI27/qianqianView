"""Check invoice dialogs offscreen with local samples and no printer access."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget

import batch
import invoice
from test_pdfdesk import fixture


class InvoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.owner = QWidget()
        self.a, self.b, self.c = [Path(work.name) / f"发票{i}.pdf" for i in (10, 2, 4)]
        for path in (self.a, self.b, self.c):
            fixture(path, 2)
        self.originals = {p: p.read_bytes() for p in (self.a, self.b, self.c)}
        self.printer = self.enterContext(patch.object(batch, "QPrinter", side_effect=AssertionError("未授权打印")))
        self.screen = invoice.InvoiceList(self.owner, self.a)

    def tearDown(self):
        self.owner.close()
        self.owner.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.printer.assert_not_called()
        self.assertEqual(self.originals, {p: p.read_bytes() for p in self.originals})

    def add(self, *paths):
        with patch.object(invoice.QFileDialog, "getOpenFileNames", return_value=(list(map(str, paths)), "")):
            self.screen.add.click()

    def test_checked_sort_move_remove_and_select_none(self):
        w = self.screen
        self.assertEqual(w.selected(), [self.a])
        self.assertTrue(w.all.isChecked())
        self.add(self.a, self.b, self.c)
        self.assertEqual(w.selected(), [self.a, self.b, self.c])
        w.table.item(1, 0).setCheckState(Qt.Unchecked)
        self.assertEqual(w.all.checkState(), Qt.PartiallyChecked)
        w.sort.click()
        self.assertEqual(w.rows(), [(self.b, False), (self.c, True), (self.a, True)])
        w.sort.click()
        self.assertEqual(w.selected(), [self.a, self.c])
        buttons = w.table.cellWidget(0, 1).findChildren(QPushButton)
        self.assertFalse(buttons[1].isEnabled())
        buttons[2].click()
        self.assertEqual(w.selected(), [self.c, self.a])
        w.table.cellWidget(1, 1).findChildren(QPushButton)[0].click()
        self.assertEqual(w.selected(), [self.c])
        w.all.click()
        self.assertEqual(w.selected(), [self.c, self.b])
        w.all.click()
        self.assertFalse(w.selected())
        self.assertFalse(w.next_button.isEnabled())
        w.accept()
        self.assertEqual(w.result(), QDialog.Rejected)
        w.all.click()
        w.remove.click()
        self.assertEqual(w.rows(), [])
        self.assertFalse(w.all.isEnabled())
        self.add(self.a)
        self.assertEqual(w.selected(), [self.a])

    def test_missing_or_canceled_input(self):
        self.add()
        self.add(self.a.with_suffix(".missing"), self.a.parent)
        self.assertEqual(self.screen.selected(), [self.a])
        missing = invoice.InvoiceList(self.owner, self.a.with_name("已移动.pdf"))
        missing.next_button.click()
        self.assertEqual(missing.result(), QDialog.Rejected)
        self.assertIn("文件已移走", missing.info.text())

    def test_six_layouts_custom_and_nonprinting_defaults(self):
        p = invoice.InvoicePrint(self.owner, [self.b, self.a])
        self.assertEqual(p.mode, "print")
        self.assertTrue(p.action.isHidden())
        self.assertEqual(p.print_color.currentText(), "灰度")
        self.assertEqual((p.print_cols.value(), p.print_rows.value()), (1, 2))
        self.assertFalse(p.print_lines.isChecked())
        self.assertTrue(p.submit.isEnabled())
        self.assertEqual(p.submit.text(), "打印预览")
        self.assertEqual(p._paths, [self.b, self.a])
        expected = [(0, 1, 2, 4), (0, 1, 1, 4), (0, 1, 1, 7),
                    (1, 1, 1, 4), (1, 2, 1, 4), (1, 2, 2, 4)]
        for index, entry in enumerate(expected):
            p.templates.activated.emit(index)
            self.assertEqual((p.print_direction.currentIndex(), p.print_cols.value(),
                              p.print_rows.value(), p.print_align.currentIndex()), entry)
            self.assertEqual(p.templates.currentIndex(), index)
            self.assertFalse(p._print_layout().lines)
        p.print_cols.setValue(3)
        self.assertEqual(p.templates.currentText(), "自定义")
        p.print_lines.setChecked(True)
        p.templates.activated.emit(0)
        self.assertTrue(p._print_layout().lines)
        p.back.click()
        self.assertEqual(p.result(), invoice.InvoicePrint.BACK)

    def test_template_icons_use_layout_and_clear_on_custom(self):
        p = invoice.InvoicePrint(self.owner, [self.a, self.b])
        self.assertEqual(p.layouts.checkedId(), 0)
        self.assertEqual(p.proof_page.maximum(), 2)
        for i, (title, *_) in enumerate(p.TEMPLATES):
            button = p.layouts.button(i)
            self.assertEqual(button.accessibleName(), title)
            self.assertFalse(button.icon().isNull())
            button.click()
            self.assertEqual((p.layouts.checkedId(), p.templates.currentIndex()), (i, i))
        self.assertEqual(p.proof_page.maximum(), 1)
        p.print_rows.setValue(3)
        self.assertEqual(p.layouts.checkedId(), -1)
        self.assertEqual(p.templates.currentText(), "自定义")
        p.close()

    def test_document_placement_marks_custom_and_template_resets_only_positions(self):
        p = invoice.InvoicePrint(self.owner, [self.a, self.b])
        p._set_print_rules([self.a], "2", copies=3)
        p.print_target.setCurrentIndex(p.print_target.findData(str(self.a)))
        p.shift_y.setValue(13)
        self.assertEqual(p.layouts.checkedId(), -1)
        self.assertEqual(p.templates.currentText(), "自定义")
        self.assertEqual(p.print_rules[self.a].placement.shift_y, 13)
        p.layouts.button(2).click()
        self.assertEqual(p.layouts.checkedId(), 2)
        self.assertEqual(p.print_rules[self.a], batch.PrintRule("2",3))
        self.assertEqual(p._print_layout().alignment, 7)
        self.assertEqual(p._print_layout().shift_y, 0)
        p.close()

    def test_modal_return_preserves_selection_and_print_settings(self):
        calls = []
        def listing(dialog):
            calls.append(dialog.rows())
            if len(calls) == 1:
                dialog._populate([(self.a, True), (self.b, False), (self.c, True)])
            QTimer.singleShot(0, dialog.next_button.click)
            return QDialog.exec(dialog)

        def printing(dialog):
            calls.append((dialog._paths.copy(), dialog.print_rows.value()))
            if len(calls) == 2:
                dialog.table.selectRow(1)
                dialog._move_row(-1)
                dialog.print_rows.setValue(3)
                QTimer.singleShot(0, dialog.back.click)
            else:
                QTimer.singleShot(0, dialog.reject)
            return QDialog.exec(dialog)

        with patch.object(invoice.InvoiceList, "exec", listing), patch.object(invoice.InvoicePrint, "exec", printing):
            invoice.show(self.owner, str(self.a))
        self.assertEqual(calls, [[(self.a, True)], ([self.a, self.c], 2),
                                 [(self.c, True), (self.b, False), (self.a, True)], ([self.c, self.a], 3)])

    def test_cancel_list_never_constructs_print_dialog(self):
        with patch.object(invoice.InvoiceList, "exec", return_value=QDialog.Rejected), \
                patch.object(invoice, "InvoicePrint") as printing:
            invoice.show(self.owner, str(self.a))
            printing.assert_not_called()


if __name__ == "__main__":
    unittest.main()
