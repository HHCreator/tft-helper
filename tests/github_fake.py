"""假的 GitHub：最新发布、下载 zip、.sha256。单元测试里当 httpx 的假连接用；test_tft_exe_update.py 里开成本机的代理，
让打包好的 exe 连它（HTTPS_PROXY 指过来，证书用 SSL_CERT_FILE 让 exe 认）。不联网。"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import socketserver
import ssl
import threading
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from tft_helper import update


def make_zip(files: dict[str, bytes] | None = None, *, root: str = "TftHelper/") -> bytes:
    """和发布流程打出来的一样：所有文件都在 TftHelper/ 下面。"""
    files = files or {
        "TftHelper.exe": b"MZ new exe",
        "_internal/tft_helper/assets/update.ps1": b"script",
        "_internal/dev.txt": "\ufeff开发者功能=0\r\n\r\n把上面的 0 改成 1\r\n".encode(),
        "使用说明.txt": "新版本".encode(),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{root}_internal/", b"")
        for name, data in files.items():
            z.writestr(root + name, data)
    return buf.getvalue()


class FakeGitHub:
    def __init__(self, tag: str = "v99.0.0", payload: bytes | None = None) -> None:
        self.tag = tag
        self.name = update.asset_name(tag)
        self.payload = make_zip() if payload is None else payload
        self.sha = hashlib.sha256(self.payload).hexdigest()
        self.digest: str | None = "sha256:" + self.sha       # API 里 GitHub 自己算的；None 表示没有
        self.sums: str | None = f"{self.sha}  {self.name}\n"      # .sha256 文件；None 表示没有
        self.api_status = 200
        self.requests: list[str] = []

    @property
    def zip_url(self) -> str:
        return f"{update.DOWNLOAD_BASE}/{self.tag}/{self.name}"

    def release(self) -> dict:
        """GitHub API releases/latest 的返回，只留用到的字段。"""
        asset = {"name": self.name, "size": len(self.payload), "browser_download_url": self.zip_url}
        if self.digest:
            asset["digest"] = self.digest
        assets = [asset]
        if self.sums is not None:
            assets.append({"name": self.name + ".sha256", "size": 100, "browser_download_url": self.zip_url + ".sha256"})
        return {"tag_name": self.tag, "html_url": update.page_url(self.tag), "published_at": "2027-01-05T10:00:00Z",
                "body": "## 这一版新增\n\n- **新功能**：看 [说明](https://example.com)\n<!-- 注释 -->\n\n## 下载和打开\n\n1. 解压\n",
                "assets": assets}

    def respond(self, url: str) -> tuple[int, dict[str, str], bytes]:
        self.requests.append(url)
        if url == update.API_LATEST:
            if self.api_status == 200:
                return 200, {"content-type": "application/json"}, json.dumps(self.release()).encode()
            return self.api_status, {"x-ratelimit-remaining": "0"}, b"nope"
        if url == update.PAGE_LATEST:
            return 302, {"location": update.page_url(self.tag)}, b""
        if url == self.zip_url:
            return 200, {}, self.payload
        if url == self.zip_url + ".sha256" and self.sums is not None:
            return 200, {}, self.sums.encode()
        return 404, {}, b"Not Found"

    def client(self) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            status, headers, body = self.respond(str(request.url))
            return httpx.Response(status, headers=headers, content=body)

        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


class Proxy(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """本机的 HTTPS 代理：api.github.com 和 github.com 由 FakeGitHub 回答，别的网站一律连不上。"""

    daemon_threads = True

    def __init__(self, github: FakeGitHub, folder: Path) -> None:
        import trustme

        super().__init__(("127.0.0.1", 0), _Handler)
        self.github = github
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        authority = trustme.CA()
        authority.issue_cert("api.github.com", "github.com").configure_cert(self.tls)
        self.certificate = folder / "fake-ca.pem"
        authority.cert_pem.write_to_path(self.certificate)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def env(self) -> dict[str, str]:
        url = f"http://127.0.0.1:{self.server_address[1]}"
        return {"HTTPS_PROXY": url, "HTTP_PROXY": url, "NO_PROXY": "", "SSL_CERT_FILE": str(self.certificate)}


class _Handler(http.server.BaseHTTPRequestHandler):
    host = ""

    def do_CONNECT(self) -> None:
        self.host = self.path.partition(":")[0]
        if self.host not in ("api.github.com", "github.com"):
            self.send_error(502)
            return
        self.send_response(200)
        self.end_headers()
        self.connection = self.server.tls.wrap_socket(self.connection, server_side=True)
        self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", 0)
        self.close_connection = False

    def do_GET(self) -> None:
        status, headers, body = self.server.github.respond(f"https://{self.host}{urlsplit(self.path).path}")
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def log_message(self, format: str, *args) -> None:
        pass
