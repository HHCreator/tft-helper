"""在线更新（查最新版本、下载校验、解压、试运行、照抄开关、启动更新脚本）和卸载（把 uninstall.ps1 放到临时文件夹再启动）。不联网。

更新脚本本身（换文件、出错时恢复）在 Windows 上由 GitHub Actions 实际跑：packaging/test_update.ps1、tests/test_tft_exe_update.py。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import httpx
import pytest

from github_fake import FakeGitHub, make_zip
from tft_helper import __version__, uninstall, update
from tft_helper.update import Asset, UpdateError

ROOT = Path(__file__).resolve().parents[1]
UPDATE_PS1 = ROOT / "src" / "tft_helper" / "assets" / "update.ps1"
SCRIPTS = sorted([*ROOT.glob("src/tft_helper/assets/*.ps1"), *ROOT.glob("packaging/*.ps1")])


def test_versions():
    assert update.parse_version("v0.4.10") == (0, 4, 10)
    assert update.parse_version("0.4.0") == update.parse_version("0.4") == (0, 4)
    assert update.parse_version("tft-v0.4") is None and update.parse_version("") is None
    assert update.is_newer("0.4.1", "0.4.0") and not update.is_newer("0.4.0", "0.4")
    assert not update.is_newer("abc", "0.4.0")
    assert update.parse_version(__version__) is not None


# ---- 最新版本 ----------------------------------------------------------------


def test_latest_release_from_the_api():
    github = FakeGitHub("v0.9.1")
    with github.client() as http:
        release = update.fetch_latest(http)
    assert (release.version, release.tag, release.published) == ("0.9.1", "v0.9.1", "2027-01-05")
    assert release.asset == Asset("TftHelper-v0.9.1-win64.zip", github.zip_url, len(github.payload), github.sha, github.zip_url + ".sha256")
    assert release.newer_than("0.4.0") and not release.newer_than("0.9.1")
    assert github.requests == [update.API_LATEST]


def test_only_our_own_downloads_count():
    data = FakeGitHub("v0.9.1").release()
    data["assets"].insert(0, {"name": "evil-win64.zip", "browser_download_url": "https://evil.example.com/evil-win64.zip"})
    assert update.parse_release(data).asset.url.startswith(update.DOWNLOAD_BASE + "/v0.9.1/")
    data["assets"][1]["browser_download_url"] = "https://evil.example.com/TftHelper-v0.9.1-win64.zip"
    assert update.parse_release(data).asset is None
    assert update.parse_release(data | {"assets": []}).asset is None      # 刚按下发布，还在打包
    with pytest.raises(UpdateError):
        update.parse_release({"tag_name": "nightly"})


def test_notes_leave_out_how_to_download():
    release = update.parse_release(FakeGitHub().release())
    assert update.notes_text(release.notes) == "#### 这一版新增\n\n- **新功能**：看 说明"
    real = (ROOT / "docs" / "releases" / "v0.7.0.md").read_text("utf-8")
    text = update.notes_text(real)
    assert "解锁史密奇" in text and "要知道的" in text and "SmartScreen" not in text and "旧文件夹" not in text


def test_no_release_yet():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(404))) as http:
        assert update.fetch_latest(http) is None


def test_falls_back_to_the_releases_page_when_rate_limited():
    github = FakeGitHub("v0.5.0")
    github.api_status = 403
    with github.client() as http:
        release = update.fetch_latest(http)
    assert (release.version, release.tag) == ("0.5.0", "v0.5.0")
    assert release.asset == Asset("TftHelper-v0.5.0-win64.zip", github.zip_url, sha256_url=github.zip_url + ".sha256")
    assert github.requests == [update.API_LATEST, update.PAGE_LATEST]


def test_both_ways_failing_explains_why():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        raise httpx.ConnectError("blocked", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http, pytest.raises(UpdateError) as info:
        update.fetch_latest(http)
    assert "限制了查询次数" in str(info.value) and "github.com：连不上" in str(info.value)


# ---- 校验、下载、解压 --------------------------------------------------------


def expected(github: FakeGitHub) -> str:
    with github.client() as http:
        return update.expected_sha256(http, update.parse_release(github.release()).asset)


def test_checksum_must_be_there_and_agree():
    github = FakeGitHub()
    assert expected(github) == github.sha
    github.sums = None
    assert expected(github) == github.sha                     # 只有 GitHub 自己算的
    github.digest = None
    with pytest.raises(UpdateError, match="没有附带校验值"):
        expected(github)
    github.sums = github.sha.upper()
    assert expected(github) == github.sha                     # 只有 .sha256 文件
    github.sums = "<html>blocked</html>"
    with pytest.raises(UpdateError, match="格式不对"):
        expected(github)
    github.digest, github.sums = "sha256:" + github.sha, "0" * 64
    with pytest.raises(UpdateError, match="对不上"):
        expected(github)


@pytest.mark.parametrize("size, sha, cancelled, error", [
    (0, "0" * 64, False, "校验值对不上"), (1, None, False, "大小不对"), (0, None, True, "已取消")])
def test_a_bad_download_leaves_nothing(tmp_path, size, sha, cancelled, error):
    github = FakeGitHub()
    asset = Asset(github.name, github.zip_url, len(github.payload) + size)
    with github.client() as http, pytest.raises(UpdateError, match=error):
        update.download(http, asset, tmp_path, sha or github.sha, cancelled=lambda: cancelled)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("data, error", [
    (make_zip({"TftHelper.exe": b"x", "_internal/tft_helper/x": b"x", "../evil.txt": b"x"}), "不安全"),
    (make_zip({"TftHelper.exe": b"x", "_internal/tft_helper/x": b"x", "C:/evil.txt": b"x"}), "不安全"),
    (make_zip(root="Other/"), "结构不对"),
    (make_zip({"readme.txt": b"x"}), "不像是这个程序"),
    (b"not a zip", "打不开"),
], ids=["上一层", "盘符", "别的文件夹", "别的东西", "不是压缩包"])
def test_strange_archives_are_refused(tmp_path, data, error):
    (tmp_path / "a.zip").write_bytes(data)
    with pytest.raises(UpdateError, match=error):
        update.extract(tmp_path / "a.zip", tmp_path / "new")
    assert [p.name for p in tmp_path.rglob("*")] == ["a.zip"]


def test_paths_too_long_for_windows_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(update.sys, "platform", "win32")
    (tmp_path / "a.zip").write_bytes(make_zip())
    with pytest.raises(UpdateError, match="路径太长"):
        update.extract(tmp_path / "a.zip", tmp_path / ("x" * 250))


# ---- 准备好新版本 ------------------------------------------------------------


@pytest.fixture
def app(tmp_path):
    """装好的旧版本，里面还有上次没弄完留下的 _update。"""
    folder = tmp_path / "云顶 助手"
    (folder / "_internal").mkdir(parents=True)
    (folder / "_update" / "old").mkdir(parents=True)
    return folder


def prepare(github: FakeGitHub, app: Path, *, self_test=lambda *a, **k: None, **more) -> Path:
    with github.client() as http:
        return update.prepare(update.parse_release(github.release()), app, http=http, self_test=self_test, **more)


def test_prepare_downloads_checks_and_tries_the_new_version(app):
    stages, tried = [], []
    staged = prepare(FakeGitHub(), app, self_test=lambda exe, report, **k: tried.append(exe),
                     progress=lambda stage, done, total: stages.append(stage))
    assert staged == app / "_update" / "new" and tried == [staged / "TftHelper.exe"]
    assert (staged / "使用说明.txt").read_text("utf-8") == "新版本"
    assert [p.name for p in (app / "_update").iterdir()] == ["new"]          # 上次留下的、zip 都删了
    assert list(dict.fromkeys(stages)) == ["check", "download", "extract", "selftest"]


def test_nothing_is_left_when_preparing_fails(app, monkeypatch):
    def failing(exe, report, **kwargs):
        raise UpdateError("自检没通过")

    with pytest.raises(UpdateError, match="自检没通过"):
        prepare(FakeGitHub(), app, self_test=failing)
    assert not (app / "_update").exists()
    with pytest.raises(update.Cancelled):
        prepare(FakeGitHub(), app, cancelled=lambda: True)
    assert not (app / "_update").exists()
    github = FakeGitHub()
    github.digest = github.sums = None
    with pytest.raises(UpdateError, match="没有附带校验值"):
        prepare(github, app)
    assert github.zip_url not in github.requests and not (app / "_update").exists()
    monkeypatch.setattr(update.shutil, "disk_usage", lambda path: type("U", (), {"free": 10})())
    with pytest.raises(UpdateError, match="空间不够"):
        prepare(FakeGitHub(), app)
    assert not (app / "_update").exists()


def test_a_folder_that_cannot_be_written(tmp_path):
    github = FakeGitHub()
    app = tmp_path / "app"
    app.write_text("不是文件夹", encoding="utf-8")   # 在它下面建 _update 会失败，就像 Program Files 里没有权限
    with pytest.raises(UpdateError, match="管理员"):
        prepare(github, app)
    assert github.requests == []


@pytest.mark.parametrize("now, then", [
    ("\ufeff开发者功能=1\r\n说明", "开发者功能=1"), ("开发者功能 ＝ １", "开发者功能=1"), ("开发者功能=0\r\n说明", "开发者功能=0"), (None, "开发者功能=0")])
def test_the_switch_stays_the_way_the_user_set_it(app, now, then):
    """试运行（自检）的时候新版本的还是关着的，之后才照抄；只改第一行，别的字还是新版本的。"""
    if now is not None:
        (app / "_internal" / "dev.txt").write_bytes(now.encode())
    seen = []
    staged = prepare(FakeGitHub(), app, self_test=lambda exe, report, **k: seen.append((exe.parent / "_internal" / "dev.txt").read_text("utf-8-sig")))
    assert seen[0].startswith("开发者功能=0")
    data = (staged / "_internal" / "dev.txt").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf") and data.decode("utf-8-sig") == f"{then}\r\n\r\n把上面的 0 改成 1\r\n"


def test_a_new_version_without_the_switch_file(app):
    (app / "_internal" / "dev.txt").write_text("开发者功能=1", "utf-8")
    staged = prepare(FakeGitHub(payload=make_zip({"TftHelper.exe": b"x", "_internal/tft_helper/x": b"x"})), app)
    assert not (staged / "_internal" / "dev.txt").exists()


# ---- 试运行 ------------------------------------------------------------------


class FakeProc:
    pid = 0

    def __init__(self, *codes) -> None:
        self.codes = list(codes)
        self.killed = False

    def poll(self):
        return self.codes.pop(0) if self.codes else None

    def kill(self):
        self.killed = True

    def wait(self):
        return -9


def try_out(tmp_path, proc, **more):
    calls = []

    def popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return proc

    update.self_test(tmp_path / "TftHelper.exe", tmp_path / "report.txt", popen=popen, sleep=lambda s: None, **more)
    return calls[0]


def test_the_new_version_runs_its_own_self_test(tmp_path, monkeypatch):
    monkeypatch.setenv(update.ENV_UPDATED_FROM, "0.3.3")
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", r"C:\old\TftHelper.exe")
    cmd, kwargs = try_out(tmp_path, FakeProc(None, 0))
    assert cmd == [str(tmp_path / "TftHelper.exe"), "--self-test"] and kwargs["cwd"] == str(tmp_path)
    env = kwargs["env"]
    assert env["TFT_HELPER_SELFTEST_REPORT"] == str(tmp_path / "report.txt") and env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert update.ENV_UPDATED_FROM not in env and "_PYI_ARCHIVE_FILE" not in env      # 不能以为自己是旧版本开的


def test_a_new_version_that_does_not_work_here(tmp_path):
    (tmp_path / "report.txt").write_text("自检失败：\nImportError: DLL load failed", encoding="utf-8")
    with pytest.raises(UpdateError, match="退出码 1(?s:.*)DLL load failed"):
        try_out(tmp_path, FakeProc(1))
    stuck = FakeProc()
    with pytest.raises(UpdateError, match="还没结束"):
        try_out(tmp_path, stuck, timeout=0)
    assert stuck.killed
    stuck = FakeProc()
    with pytest.raises(update.Cancelled):
        try_out(tmp_path, stuck, cancelled=lambda: True)
    assert stuck.killed


# ---- 更新脚本 ----------------------------------------------------------------


def test_launch_copies_the_script_and_starts_powershell(tmp_path, monkeypatch):
    monkeypatch.setattr(update.tempfile, "gettempdir", lambda: str(tmp_path))
    calls = []

    def popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return FakeProc()

    update.launch(tmp_path / "云顶 助手", "0.8.0", 42, from_version="0.7.1", popen=popen)
    (cmd, kwargs), = calls
    script = tmp_path / "tft-helper-update-42.ps1"
    assert script.read_bytes() == UPDATE_PS1.read_bytes()
    assert kwargs["cwd"] == str(tmp_path)                       # 停在程序文件夹里的话，那个文件夹挪不动
    given = {name: cmd[cmd.index(name) + 1] for name in ("-File", "-AppDir", "-WaitPid", "-FromVersion", "-ToVersion")}
    assert given == {"-File": str(script), "-AppDir": str(tmp_path / "云顶 助手"), "-WaitPid": "42", "-FromVersion": "0.7.1", "-ToVersion": "0.8.0"}
    assert "-Silent" not in cmd and "-NoLaunch" not in cmd      # 出错要告诉用户，更新完要自己打开
    params = re.search(r"param\((.*?)\n\)", UPDATE_PS1.read_text("utf-8-sig"), re.S).group(1)
    assert {arg for arg in cmd[cmd.index("-File") + 2:] if arg.startswith("-")} <= {f"-{name}" for name in re.findall(r"\$(\w+)", params)}


def test_the_new_version_learns_where_it_came_from(monkeypatch):
    assert f"$env:{update.ENV_UPDATED_FROM} = $FromVersion" in UPDATE_PS1.read_text("utf-8-sig")
    monkeypatch.setenv(update.ENV_UPDATED_FROM, "0.7.1")
    assert update.take_updated_from() == "0.7.1" and update.take_updated_from() is None
    monkeypatch.setenv(update.ENV_UPDATED_FROM, "")
    assert update.take_updated_from() is None


def test_the_script_stays_inside_the_app_folder():
    text = UPDATE_PS1.read_text("utf-8-sig")
    assert UPDATE_PS1.read_bytes().startswith(b"\xef\xbb\xbf")
    for word in ("hklm", "hkcu", "runas", "-verb", "registry", "appdata"):
        assert word not in text.lower(), word
    assert f"Join-Path $AppDir '{update.UPDATE_DIR}'" in text and f"Join-Path $UpdateDir '{update.NEW_DIR}'" in text
    assert "AramHexHelper.exe" in text                          # 和大乱斗助手放在一起的不动
    assert "Join-Path $AppDir '_update'" in uninstall.script_bytes().decode("utf-8-sig")     # 没弄完的，卸载时一起删


def test_the_release_has_what_the_updater_looks_for():
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text("utf-8")
    assert 'zip="TftHelper-${GITHUB_REF_NAME}-win64.zip"' in workflow and '"$zip" "$zip.sha256"' in workflow
    assert f'Path("{update.ZIP_ROOT}") / path.relative_to(src)' in workflow


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_powershell_pitfalls(script):
    """PowerShell 里三个会让脚本读错、在 Linux 上又看不出来的写法（都在大乱斗助手里踩过）。"""
    text = re.sub(r"<#.*?#>", "", script.read_text("utf-8-sig"), flags=re.S)
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    # 中文双引号等于英文双引号，写在双引号字符串里会提前截断（单引号字符串先去掉）
    assert [line for line in lines if re.search(r'"[^"]*[“”„]', re.sub(r"'[^']*'", "", line).split(" #")[0])] == []
    # 变量名可以有中文："$name的" 会被当成变量 $name的
    assert [line for line in lines if re.search(r"\$[A-Za-z_]\w*(?<=[\u3400-\u9fff])", line)] == []
    # "$name: x" 会被当成 env: 那样的驱动器名
    assert [line for line in lines if re.search(r"\$(?!(?:env|script|global|local):)[A-Za-z_][A-Za-z0-9_]*:(?!:)", line)] == []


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
