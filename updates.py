"""Opt-in GitHub release checks. Downloads never run and never replace a local file."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from PySide6.QtCore import QUrl, Qt
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                               QProgressBar, QFileDialog)

from localdata import PRODUCT, VERSION

_REPO = "QIUZHI27/qianqianView"
_API = "https://api.github.com/repos/" + _REPO + "/releases/latest"
_BASE = "https://github.com/" + _REPO + "/releases/download/"
_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
          "github-releases.githubusercontent.com"}
_MAX_JSON = 1024 * 1024
_DAY = 86400


def parse_release(data):
    if not 0 < len(data) <= _MAX_JSON:
        raise ValueError("发布信息大小异常")
    doc = json.loads(data)
    if not isinstance(doc, dict) or doc.get("draft") is not False or doc.get("prerelease") is not False:
        raise ValueError("没有正式发布信息")
    tag = doc.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]{1,4}(?:\.[0-9]{1,4}){1,2}", tag):
        raise ValueError("版本号格式异常")
    assets = doc.get("assets")
    if not isinstance(assets, list):
        raise ValueError("缺少发布附件")
    result = {}
    for obj in assets:
        if not isinstance(obj, dict):
            raise ValueError("附件记录异常")
        for kind in ("setup.exe", "portable.zip"):
            name = f"{tag[1:]}-windows-x64-{kind}"
            if obj.get("name") != name:
                continue
            size = obj.get("size")
            digest = obj.get("digest")
            if (kind in result or obj.get("state") != "uploaded" or type(size) is not int
                    or not 0 < size <= 1024**3 or not isinstance(digest, str)
                    or not re.fullmatch("sha256:[0-9a-f]{64}", digest)
                    or obj.get("browser_download_url") != _BASE + tag + "/" + name):
                raise ValueError("发布文件、地址或校验值不一致")
            result[kind] = (obj["browser_download_url"], size, digest[7:])
    if not result:
        raise ValueError("此版本没有可核验的 Windows x64 文件")
    return tag[1:], result


def newer(version):
    def parts(s):
        return (tuple(map(int, s.split("."))) + (0,))[:3]
    return parts(version) > parts(VERSION)


def safe_redirect(url):
    return (url.isValid() and url.scheme() == "https" and url.host() in _HOSTS
            and url.port(443) == 443 and not url.userInfo() and not url.fragment())


class Download:
    def __init__(self, path, size, digest):
        self.path = Path(path)
        if self.path.exists() or self.path.is_symlink():
            raise FileExistsError("文件已存在，请选择新名称。")
        self.expected = digest
        self.size = size
        self.count = 0
        self.hasher = hashlib.sha256()
        self.f = tempfile.NamedTemporaryFile(dir=self.path.parent, suffix=".part", delete=False)

    def write(self, data):
        if self.count + len(data) > self.size:
            raise ValueError("下载超过公布的文件大小")
        self.f.write(data)
        self.hasher.update(data)
        self.count += len(data)

    def finish(self):
        self.f.close()
        if self.count != self.size or self.hasher.hexdigest() != self.expected:
            raise ValueError("文件不完整或 SHA-256 不匹配")
        if self.path.exists() or self.path.is_symlink():
            raise FileExistsError("目标已存在，未覆盖文件")
        # Windows rename fails if another process created the destination meanwhile.
        os.rename(self.f.name, self.path)

    def cancel(self):
        self.f.close()
        Path(self.f.name).unlink(missing_ok=True)


class ReleaseDialog(QDialog):
    def __init__(self, parent, automatic=False):
        super().__init__(parent)
        self.setWindowTitle("千千看图更新")
        self.setMinimumWidth(465)
        self.automatic = automatic
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.net = QNetworkAccessManager(self)
        self.reply = self.download = None
        self.data = bytearray()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(15)
        layout.addWidget(QLabel(f"千千看图  ·  当前版本 {VERSION}"))
        self.info = QLabel("正在从 GitHub 获取最新正式版…")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.PlainText)
        layout.addWidget(self.info)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        self.buttons = {}
        row = QHBoxLayout()
        for key, name in (("setup.exe", "下载安装版"), ("portable.zip", "下载便携版")):
            btn = QPushButton(name)
            btn.clicked.connect(lambda _, k=key: self.select_file(k))
            btn.hide()
            self.buttons[key] = btn
            row.addWidget(btn)
        row.addStretch()
        self.stop = QPushButton("取消")
        self.stop.clicked.connect(self.reject)
        row.addWidget(self.stop)
        layout.addLayout(row)
        self.finished.connect(self.cleanup)
        parent.destroyed.connect(self.cleanup)

    def cleanup(self, *_):
        previous, self.reply = self.reply, None
        if previous is not None and previous.isRunning():
            previous.abort()
        tmp, self.download = self.download, None
        if tmp is not None:
            try:
                tmp.cancel()
            except OSError:
                self.cleanup_warning = "部分临时数据未能删除，请检查目标目录里的 .part 文件。"

    def status(self, text, retry=False):
        self.progress.hide()
        self.info.setText(text)
        self.stop.setText("关闭")
        for key, btn in self.buttons.items():
            btn.setVisible(retry and key in self.assets)
        if self.automatic and not retry:
            self.reject()

    def failed(self, message):
        self.cleanup()
        self.status("未完成更新检查或下载。\n" + str(message)[:180]
                    + getattr(self, "cleanup_warning", ""), hasattr(self, "assets"))

    def request(self, url, hops=0):
        req = QNetworkRequest(QUrl(url))
        req.setTransferTimeout(30000)
        req.setRawHeader(b"User-Agent", b"Windows-Image-Viewer")
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        self.reply = reply = self.net.get(req)
        reply.setReadBufferSize(512 * 1024)
        reply.readyRead.connect(lambda: self.consume(reply))
        reply.finished.connect(lambda: self.complete(reply, hops))

    def consume(self, reply):
        if reply is not self.reply:
            return
        block = bytes(reply.readAll())
        if reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200:
            return
        try:
            if self.download:
                self.download.write(block)
                self.progress.setValue(self.download.count)
            elif len(self.data) + len(block) <= _MAX_JSON:
                self.data.extend(block)
            else:
                self.failed("发布信息过大")
        except (ValueError, OSError) as exc:
            self.failed(exc)

    def complete(self, reply, hops):
        reply.deleteLater()
        if self.reply is not reply:
            return
        self.consume(reply)
        if self.reply is not reply:
            return
        self.reply = None
        try:
            redirect = reply.attribute(QNetworkRequest.RedirectionTargetAttribute)
            if redirect is not None:
                target = reply.url().resolved(redirect)
                if self.download is None or hops >= 4 or not safe_redirect(target):
                    raise ValueError("更新地址未通过检查")
                self.request(target, hops + 1)
                return
            if (reply.error() != QNetworkReply.NoError
                    or reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200):
                raise ValueError("网络连接中断或 GitHub 暂不可用，请稍后再试。")
            if self.download:
                self.download.finish()
                path = self.download.path
                self.download = None
                self.status(f"文件大小和 SHA-256 校验通过。\n已保存至 {path}\n请自行打开，安装前先退出旧版。")
                return
            self.version, self.assets = parse_release(self.data)
            if not newer(self.version):
                self.status("当前已是最新版本。")
                return
            self.automatic = False
            self.status(f"发现千千看图 {self.version}。请选择下载方式。\n下载后会核对文件大小和 SHA-256，不会自动安装。", True)
            self.show()
        except (ValueError, OSError, RecursionError) as exc:
            self.failed(exc)

    def select_file(self, kind):
        url, size, digest = self.assets[kind]
        title = "安装包.exe" if kind == "setup.exe" else "便携版.zip"
        path, _ = QFileDialog.getSaveFileName(self, "保存新版本", f"{PRODUCT}-{self.version}-{title}",
                                               f"同类型文件 (*.{title.split('.')[-1]})")
        if not path:
            return
        try:
            if Path(path).suffix.lower() != Path(title).suffix:
                raise ValueError("请保留正确的扩展名")
            self.download = Download(path, size, digest)
            self.progress.setRange(0, size)
            self.progress.setValue(0)
            self.progress.show()
            self.info.setText(f"正在下载 {title}  ·  {size / 1048576:.2f} MB")
            self.stop.setText("取消")
            for btn in self.buttons.values():
                btn.hide()
            self.request(url)
        except (OSError, ValueError) as exc:
            self.failed(exc)


def check(parent, automatic=False):
    if automatic:
        if not parent.config.get("online_check"):
            return
        now = int(time.time())
        last = parent.settings.value("updates/last", 0, type=int)
        if 0 <= now - last < _DAY:
            return
        parent.settings.setValue("updates/last", now)
        parent.settings.sync()
    root = parent
    while root.parentWidget() is not None:
        root = root.parentWidget()
    dlg = root.findChild(ReleaseDialog)
    if dlg is not None:
        if not automatic:
            dlg.automatic = False
            if dlg.parentWidget() is root and parent is not root:
                dlg.setParent(parent, dlg.windowFlags())
            dlg.show()
            dlg.raise_()
        return
    dlg = ReleaseDialog(parent, automatic)
    if not automatic:
        dlg.show()
    dlg.request(_API)
