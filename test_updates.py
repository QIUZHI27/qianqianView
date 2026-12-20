import hashlib
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtWidgets import QApplication, QWidget

import localdata
import updates


class Releases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name) / "更新.zip"
        self.digest = hashlib.sha256(b'abc').hexdigest()
        name = "2.0-windows-x64-portable.zip"
        self.entry = dict(name=name, browser_download_url=updates._BASE+"v2.0/"+name,
                          size=3, state="uploaded", digest="sha256:"+self.digest)
        self.data = dict(draft=False, prerelease=False, tag_name="v2.0", assets=[self.entry])

    def test_channel_and_version(self):
        version, assets = updates.parse_release(json.dumps(self.data).encode())
        self.assertEqual(version, "2.0")
        self.assertTrue(updates.newer(version))
        self.assertFalse(updates.newer(localdata.VERSION+".0"))
        self.assertFalse(updates.newer("1.3"))
        self.assertEqual(assets["portable.zip"], (self.entry["browser_download_url"], 3, self.digest))

    def test_refuse_bad_records(self):
        for data in [None, {}, dict(self.data, draft=True), dict(self.data, prerelease=True),
                     dict(self.data, tag_name="../v2.0"), dict(self.data, assets=[]),
                     dict(self.data, assets=[self.entry]*2)]:
            with self.assertRaises(ValueError):
                updates.parse_release(json.dumps(data).encode())
        for item in [dict(self.entry, digest=""), dict(self.entry, size=True),
                     dict(self.entry, size=2**31), dict(self.entry, state="starter"),
                     dict(self.entry, browser_download_url="https://example.org/foo.exe")]:
            with self.assertRaises(ValueError):
                updates.parse_release(json.dumps(dict(self.data, assets=[item])).encode())
        for data in (b"", b"bad", b" "*(updates._MAX_JSON+1)):
            with self.assertRaises(ValueError):
                updates.parse_release(data)

    def test_only_release_redirects(self):
        self.assertTrue(updates.safe_redirect(QUrl("https://release-assets.githubusercontent.com/file?a=b")))
        for bad in ("http://github.com", "https://github.com.evil.test", "file:///C:/foo",
                    "https://user@github.com/file", "https://github.com:3000"):
            self.assertFalse(updates.safe_redirect(QUrl(bad)))

    def test_exact_size_and_digest(self):
        d = updates.Download(self.path, 3, self.digest)
        d.write(b"a")
        self.assertFalse(self.path.exists())
        d.write(b"bc")
        d.finish()
        self.assertEqual(self.path.read_bytes(), b"abc")
        with self.assertRaises(FileExistsError):
            updates.Download(self.path, 3, self.digest)

    def test_incomplete_altered_and_excess(self):
        for payload in (b"", b"abd", b"abcd"):
            d = updates.Download(self.path, 3, self.digest)
            with self.assertRaises(ValueError):
                d.write(payload)
                d.finish()
            d.cancel()
            self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_race_and_cancel(self):
        d = updates.Download(self.path, 3, self.digest)
        d.write(b"abc")
        self.path.write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            d.finish()
        d.cancel()
        self.assertEqual(self.path.read_bytes(), b"mine")
        self.assertFalse(Path(d.f.name).exists())

    def test_startup_requires_opt_in_and_limits_frequency(self):
        parent = QWidget()
        parent.settings = QSettings(str(self.path.with_suffix(".ini")), QSettings.IniFormat)
        parent.config = {"online_check":False}
        with patch.object(updates.ReleaseDialog, "request") as req:
            updates.check(parent, True)
            req.assert_not_called()
            parent.config["online_check"] = True
            updates.check(parent, True)
            req.assert_called_once_with(updates._API)
            self.assertGreater(parent.settings.value("updates/last", type=int), 0)
            parent.findChild(updates.ReleaseDialog).reject()
            parent.settings.sync()
            updates.check(parent, True)
            req.assert_called_once()
        parent.deleteLater()

    def test_import_cannot_enable_online_checks(self):
        doc = dict(format=localdata.PROFILE, favorites=[], recent=[], options=dict(online_check=True))
        with self.assertRaises(ValueError):
            localdata._parse(json.dumps(doc).encode(), {"online_check":False})
