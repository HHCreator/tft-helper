"""检查更新（问 GitHub 最新版本）和卸载（把 uninstall.ps1 放到临时文件夹再启动）。不联网。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import pytest

from tft_helper import __version__, uninstall, update

ROOT = Path(__file__).resolve().parents[1]

RELEASE = {
    "tag_name": "v0.9.1",
    "html_url": "https://github.com/HHCreator/tft-helper/releases/tag/v0.9.1",
    "published_at": "2027-01-05T10:00:00Z",
    "body": "## 云顶之弈助手 0.9.1\n\n- **新功能**：看 [说明](https://example.com)\n<!-- 注释 -->\n",
    "assets": [
        {"name": "TftHelper-v0.9.1-win64.zip.sha256",
         "browser_download_url": "https://github.com/HHCreator/tft-helper/releases/download/v0.9.1/TftHelper-v0.9.1-win64.zip.sha256"},
        {"name": "TftHelper-v0.9.1-win64.zip",
         "browser_download_url": "https://github.com/HHCreator/tft-helper/releases/download/v0.9.1/TftHelper-v0.9.1-win64.zip"},
        {"name": "evil-win64.zip", "browser_download_url": "https://evil.example.com/evil-win64.zip"},
    ],
}


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_versions():
    assert update.parse_version("v0.4.10") == (0, 4, 10)
    assert update.parse_version("0.4.0") == update.parse_version("0.4") == (0, 4)
    assert update.parse_version("tft-v0.4") is None and update.parse_version("") is None
    assert update.is_newer("0.4.1", "0.4.0") and not update.is_newer("0.4.0", "0.4")
    assert not update.is_newer("abc", "0.4.0")
    assert update.parse_version(__version__) is not None


def test_parse_release_from_the_api():
    release = update.parse_release(RELEASE)
    assert (release.version, release.tag, release.published) == ("0.9.1", "v0.9.1", "2027-01-05")
    assert release.zip_url.endswith("/v0.9.1/TftHelper-v0.9.1-win64.zip")
    assert release.newer_than("0.4.0") and not release.newer_than("0.9.1")
    text = update.notes_text(release.notes)
    assert text == "云顶之弈助手 0.9.1\n\n- 新功能：看 说明"
    with pytest.raises(update.UpdateError):
        update.parse_release({"tag_name": "nightly"})


def test_fetch_latest_uses_the_api():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=RELEASE)

    with client(handler) as http:
        release = update.fetch_latest(http)
    assert release.version == "0.9.1"
    assert seen == ["https://api.github.com/repos/HHCreator/tft-helper/releases/latest"]


def test_no_release_yet():
    with client(lambda request: httpx.Response(404, json={"message": "Not Found"})) as http:
        assert update.fetch_latest(http) is None


def test_falls_back_to_the_releases_page_when_rate_limited():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        assert str(request.url) == "https://github.com/HHCreator/tft-helper/releases/latest"
        return httpx.Response(302, headers={"location": "https://github.com/HHCreator/tft-helper/releases/tag/v0.5.0"})

    with client(handler) as http:
        release = update.fetch_latest(http)
    assert (release.version, release.tag) == ("0.5.0", "v0.5.0")
    assert release.zip_url == "https://github.com/HHCreator/tft-helper/releases/download/v0.5.0/TftHelper-v0.5.0-win64.zip"


def test_both_ways_failing_explains_why():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        raise httpx.ConnectError("blocked", request=request)

    with client(handler) as http, pytest.raises(update.UpdateError) as info:
        update.fetch_latest(http)
    assert "限制了查询次数" in str(info.value) and "github.com：连不上" in str(info.value)


# ---- 卸载 --------------------------------------------------------------------


def test_uninstall_script_is_packaged_as_utf8_with_bom():
    data = uninstall.script_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    # 不是本程序的文件夹（比如大乱斗助手的）不动
    assert "AramHexHelper.exe" in text and "exit 2" in text
    for name in ("-AppDir", "-WaitPid", "-Yes", "-Silent", "-CleanupScript", "-DataDir"):
        assert f"${name[1:]}" in text


def test_uninstall_launch_copies_the_script_and_starts_powershell(tmp_path, monkeypatch):
    monkeypatch.setattr(uninstall.tempfile, "gettempdir", lambda: str(tmp_path))
    calls = []

    class Proc:
        pid = 0

    def popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return Proc()

    folder = tmp_path / "云顶 之弈 (测试)"
    uninstall.launch(folder, pid=4321, popen=popen)
    script = tmp_path / "tft-helper-uninstall-4321.ps1"
    assert script.read_bytes() == uninstall.script_bytes()
    cmd, kwargs = calls[0]
    assert cmd[cmd.index("-File") + 1] == str(script)
    assert cmd[cmd.index("-AppDir") + 1] == str(folder)
    assert cmd[cmd.index("-WaitPid") + 1] == "4321"
    assert "-Yes" in cmd and "-CleanupScript" in cmd
    assert kwargs["cwd"] == str(tmp_path) and kwargs["stdin"] == subprocess.DEVNULL


def test_only_the_packaged_app_has_a_folder_to_uninstall(monkeypatch):
    monkeypatch.delattr(uninstall.sys, "frozen", raising=False)
    assert uninstall.app_folder() is None
    monkeypatch.setattr(uninstall.sys, "frozen", True, raising=False)
    monkeypatch.setattr(uninstall.sys, "executable", str(ROOT / "dist" / "TftHelper" / "TftHelper.exe"))
    assert uninstall.app_folder() == (ROOT / "dist" / "TftHelper").resolve()
