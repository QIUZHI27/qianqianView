"""Tests exercise a simulated HKCU, never the Windows registry or shell."""

import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import integration as app


class FakeRegistry:
    HKEY_CURRENT_USER = object()
    REG_SZ = 1
    KEY_SET_VALUE = 2

    def __init__(self):
        self.data = {}
        self.keys = set()
        self.fail = None

    def OpenKey(self, root, key):
        assert root is self.HKEY_CURRENT_USER
        if key not in self.keys:
            raise FileNotFoundError
        return nullcontext(key)

    def CreateKeyEx(self, root, key, reserved, access):
        self.keys.add(key)
        return self.OpenKey(root, key)

    def QueryValueEx(self, key, name):
        if (key, name) not in self.data:
            raise FileNotFoundError
        return self.data[key, name]

    def SetValueEx(self, key, name, unused, kind, value):
        if (key, name) == self.fail:
            raise PermissionError("test denial")
        self.data[key, name] = (value, kind)

    def DeleteValue(self, key, name):
        if (key, name) == self.fail:
            raise PermissionError("test denial")
        del self.data[key, name]

    def QueryInfoKey(self, key):
        return (
            sum(p.startswith(key + "\\") for p in self.keys),
            sum(p == key for p, n in self.data),
            0,
        )

    def DeleteKey(self, root, key):
        assert self.QueryInfoKey(key)[:2] == (0, 0)
        self.keys.remove(key)


class TestAssociations(unittest.TestCase):
    def setUp(self):
        self.reg = FakeRegistry()
        self.exe = Path(__file__).absolute().parent / "含 空格" / "千千看图.exe"
        self.enterContext(patch.dict(sys.modules, {"winreg": self.reg}))
        self.shell = self.enterContext(patch("ctypes.windll"))

    def test_selection_quoting_and_replacement(self):
        app.apply(
            self.exe, selected=["png", "pdf", "ofd"], verbs=["open", "edit", "print"]
        )
        d = self.reg.data
        formats = {name for key, name in d if key.endswith("\\FileAssociations")}
        self.assertEqual(formats, {".png", ".pdf", ".ofd"})
        self.assertFalse(any("userchoice" in key.lower() for key, name in d))
        command = (
            r"Software\Classes\SystemFileAssociations\.png\shell\千千看图.edit\command",
            "",
        )
        self.assertEqual(d[command][0], f'"{self.exe}" --from-shell edit "%1"')
        self.assertFalse(any(r".pdf\shell\千千看图.edit" in key for key, name in d))
        self.assertFalse(any(r".ofd\shell\千千看图.print" in key for key, name in d))
        self.assertEqual(d[app.CAPS, "ApplicationIcon"], (f'"{self.exe}",0', 1))
        for kind in ("图片", "文档"):
            key = "Software\\Classes\\千千看图." + kind
            self.assertEqual(d[key, ""], ("千千看图" + kind, 1))
            self.assertEqual(d[key + r"\DefaultIcon", ""], (f'"{self.exe}",0', 1))
        for verb, suffix in (("open", "打开"), ("edit", "编辑"), ("print", "打印")):
            slot = rf"Software\Classes\SystemFileAssociations\.png\shell\千千看图.{verb}"
            self.assertEqual(d[slot, ""], ("用千千看图" + suffix, 1))
            self.assertEqual(d[slot, "Icon"], (f'"{self.exe}",0', 1))
        app.apply(self.exe, selected=["jpg"])
        self.assertFalse(any("SystemFileAssociations" in key for key, name in d))
        self.assertNotIn(command[0], self.reg.keys)
        self.assertEqual(
            {name for key, name in d if key.endswith("\\FileAssociations")}, {".jpg"}
        )
        app.apply(self.exe, remove=True)
        self.assertFalse(d)

    def test_no_unrelated_mutation(self):
        app.apply(self.exe, selected=["jpg"], verbs=["print"])
        slot = r"Software\Classes\SystemFileAssociations\.jpg\shell\千千看图.print"
        self.reg.data[slot, "note"] = ("other", 1)
        before = self.reg.data.copy()
        with self.assertRaises(ValueError):
            app.apply(self.exe.parent / "else" / self.exe.name, remove=True)
        self.assertEqual(self.reg.data, before)
        self.reg.data[slot + "\\command", ""] = ("third-party", 1)
        with self.assertRaises(ValueError):
            app.apply(self.exe, remove=True)
        self.assertEqual(self.reg.data[slot + "\\command", ""][0], "third-party")
        self.reg.data = before
        app.apply(self.exe, remove=True)
        self.assertEqual(self.reg.data, {(slot, "note"): ("other", 1)})
        self.assertIn(slot, self.reg.keys)

    def test_new_identity_leaves_previous_product_alone(self):
        old = {
            (r"Software\LumaView\OpenWith", "InstalledSelection"): ("previous", 1),
            (app.REGISTERED, "LumaView.Desktop"): ("previous", 1),
            (r"Software\Classes\SystemFileAssociations\.jpg\shell\LumaView.edit", ""):
                ("previous", 1),
        }
        self.reg.data.update(old)
        self.reg.keys.update(key for key, _ in old)
        with self.assertRaises(ValueError):
            app.apply(self.exe.with_name("LumaView.exe"), remove=True)
        app.apply(self.exe, selected=["jpg"], verbs=["edit"])
        self.assertEqual(self.reg.data[(app.CAPS, "ApplicationName")][0], "千千看图")
        self.assertIn((app.REGISTERED, "千千看图"), self.reg.data)
        self.assertIn(("用千千看图编辑", 1), self.reg.data.values())
        app.apply(self.exe, remove=True)
        self.assertEqual(self.reg.data, old)

    def test_legacy_and_rollback(self):
        for key, name, value in app.associations(self.exe):
            if (key, name) != app.CONFIG:
                self.reg.keys.add(key)
                self.reg.data[key, name] = (value, 1)
        before = self.reg.data.copy()
        self.reg.fail = (
            r"Software\Classes\SystemFileAssociations\.png\shell\千千看图.open\command",
            "",
        )
        with self.assertRaises(PermissionError):
            app.apply(self.exe, selected=["png"], verbs=["open"])
        self.assertEqual(self.reg.data, before)
        self.shell.shell32.SHChangeNotify.assert_not_called()
        self.reg.fail = None
        app.apply(self.exe, selected=["jpg"])
        self.assertIn(app.CONFIG, self.reg.data)
        app.apply(self.exe, remove=True)
        self.assertFalse(self.reg.data)

    def test_no_invalid_role_or_unknown_extension(self):
        for formats, verbs in (([], []), (["exe"], []), (["jpg"], ["other"])):
            with self.assertRaises(ValueError):
                app.apply(self.exe, selected=formats, verbs=verbs)
        self.assertFalse(self.reg.data)
        self.shell.shell32.SHChangeNotify.assert_not_called()

    def test_display_only_uses_local_identity_for_our_handlers(self):
        for ident in ("千千看图.图片", "千千看图.文档", r"Applications\千千看图.EXE"):
            self.assertEqual(app._default_label([ident, "过期显示名"]), "千千看图")
        for ident in ("外部程序", "千千看图.其他", r"Applications\备用千千看图.exe"):
            self.assertEqual(app._default_label([ident, "千千看图"]), "其他应用")
        self.assertEqual(app._default_label(["", "未设置"]), "未设置")
        self.assertEqual(app._default_label(None), "读取失败")

    def test_monitor_only_when_enabled(self):
        data = {}
        settings = SimpleNamespace(
            value=data.get, setValue=data.__setitem__, remove=data.pop
        )
        window = SimpleNamespace(settings=settings)
        with (
            patch.object(app, "current_app") as current,
            patch.object(
                app.QMessageBox, "question", return_value=app.QMessageBox.No
            ) as ask,
        ):
            self.assertEqual(app.check_changes(window), [])
            current.assert_not_called()
            current.return_value = ["A", "原应用"]
            app.set_monitor(settings, ["png"])
            self.assertEqual(app.check_changes(window), [])
            current.return_value = None
            self.assertEqual(app.check_changes(window), [])
            current.return_value = ["B", "新应用"]
            self.assertEqual(app.check_changes(window), [".png    其他应用（已变更）"])
            self.assertEqual(app.check_changes(window), [])
            ask.assert_called_once()
            current.return_value = ["千千看图.图片", "过期的显示名"]
            self.assertEqual(app.check_changes(window), [".png    其他应用 → 千千看图"])
            self.assertNotIn("过期的显示名", ask.call_args.args[2])
            current.return_value = ["", "未设置"]
            self.assertEqual(app.check_changes(window), [".png    千千看图 → 未设置"])
            app.set_monitor(settings, [])
            self.assertFalse(data or self.reg.data)


if __name__ == "__main__":
    unittest.main()
