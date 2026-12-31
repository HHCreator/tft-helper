"""在线更新。

1. 检查：问 GitHub 这个仓库最新发布的版本（https://github.com/HHCreator/tft-helper/releases，标签是 v0.4.0 这样）。
   先用 API 的 releases/latest（有发布说明和校验值）；API 用不了（被限流、被拦）时，看 github.com/…/releases/latest
   跳转到哪个版本的页面。打包的程序每次打开时查一次（⋯ 菜单里可以关），另外就是用户点“检查更新…”的时候。
2. 下载：用户点了“更新”才开始。zip 下载到程序文件夹里的 _update，边下载边算 SHA256，和 GitHub 发布时自己算的 digest、
   发布流程附带的 <zip>.sha256 对比：两个都有时必须一样，一个都没有、或者对不上，就不安装。
3. 解压到 _update\\new（压缩包里的路径先检查一遍，不能跑到外面去），让新版本的 exe 先跑一遍自检（--self-test），
   确认它在这台电脑上能打开；再把用户改过的开关（_internal\\dev.txt 第一行）照抄到新版本里。
4. 交给 assets/update.ps1：程序退出后，脚本把旧文件挪到 _update\\old、新文件挪进来（同一个磁盘里改名，很快），
   出错就全部挪回去；成功后打开新版本，最后删掉 _update。脚本先复制到临时文件夹再运行（和卸载一样），
   因为程序还开着时，程序文件夹里的文件挪不动。

全程不需要管理员权限，只动程序文件夹里本程序自己的文件，用户放在里面的别的文件不动。做法和大乱斗助手的一样
（HHCreator/aram-hextech-helper 的 aram_helper/update.py）。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import unquote

import httpx

from tft_helper import __version__
from tft_helper.uninstall import EXE_NAME, _allow_foreground, powershell_exe

REPO = "HHCreator/tft-helper"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE_LATEST = f"https://github.com/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
DOWNLOAD_BASE = f"https://github.com/{REPO}/releases/download"
# “打开下载页”打开这里（总是最新版本的发布页）
DOWNLOAD_PAGE = PAGE_LATEST
USER_AGENT = f"TftHelper/{__version__} (+update check)"

# 程序文件夹里放更新文件的地方：下载的 zip、解压出来的新版本（new）、换下来的旧版本（old）。更新完就删掉
UPDATE_DIR = "_update"
NEW_DIR = "new"
SCRIPT_NAME = "update.ps1"
# 更新脚本打开新版本时，用这个环境变量告诉它更新前是哪个版本
ENV_UPDATED_FROM = "TFT_HELPER_UPDATED_FROM"
# 发布的 zip 里所有文件都在这一层文件夹下面（见 build.yml 的 release）
ZIP_ROOT = "TftHelper"
SWITCH = Path("_internal", "dev.txt")

CONNECT_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 20.0
SELF_TEST_TIMEOUT_S = 180.0
CHUNK = 256 * 1024
MAX_NOTES = 20000
# 需要的空间：zip（解压完就删）+ 解压后（约 zip 的 2.4 倍），再留点余量
SPACE_FACTOR = 4
UNKNOWN_ZIP_SIZE = 150 * 2**20
# 没开长路径支持的 Windows 上，完整路径最多 259 个字符
MAX_PATH = 259

_VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

Report = Callable[[str, int, "int | None"], None]      # (阶段, 完成数, 总数)，阶段是 check / download / extract / selftest


class UpdateError(RuntimeError):
    """没查到，或者更新没法继续；消息直接给用户看。"""


class Cancelled(UpdateError):
    def __init__(self) -> None:
        super().__init__("已取消")


# ---- 版本号 ------------------------------------------------------------------


def parse_version(text: str) -> tuple[int, ...] | None:
    """"v0.4.10" -> (0, 4, 10)。末尾的 0 不算（0.4 和 0.4.0 一样）。看不懂时返回 None。"""
    match = _VERSION.match((text or "").strip())
    if not match:
        return None
    parts = [int(p) for p in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(latest: str, current: str = __version__) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


# ---- 最新版本 ----------------------------------------------------------------


def asset_name(tag: str) -> str:
    return f"TftHelper-{tag}-win64.zip"


def page_url(tag: str) -> str:
    return f"{RELEASES_PAGE}/tag/{tag}"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int | None = None
    sha256: str | None = None       # GitHub 发布时自己算的 digest
    sha256_url: str | None = None   # 发布流程附带的 <zip>.sha256


@dataclass(frozen=True)
class Release:
    version: str                    # "0.4.0"
    tag: str                        # "v0.4.0"
    page_url: str                   # GitHub 上这个版本的发布页
    notes: str = ""                 # 发布说明（Markdown 原文）
    published: str = ""             # "2026-12-21"
    asset: Asset | None = None      # Windows 压缩包；刚按下发布、还在打包时没有

    def newer_than(self, current: str = __version__) -> bool:
        return is_newer(self.version, current)


def _version_of(tag: str) -> str:
    version = tag[1:] if tag.startswith("v") else tag
    if parse_version(version) is None:
        raise UpdateError(f"看不懂最新版本的版本号：{tag!r}")
    return version


def parse_release(data: dict) -> Release:
    """GitHub API 的 releases/latest -> Release。只认这个仓库的发布里的下载地址。"""
    if not isinstance(data, dict):
        raise UpdateError("GitHub 返回的内容看不懂")
    tag = str(data.get("tag_name") or "")
    version = _version_of(tag)
    files = {a.get("name"): a for a in data.get("assets") or []
             if isinstance(a, dict) and str(a.get("browser_download_url")).startswith(DOWNLOAD_BASE + "/")}
    name = asset_name(tag)
    asset = None
    if name in files:
        digest = str(files[name].get("digest") or "").lower().removeprefix("sha256:")
        size = files[name].get("size")
        sums = files.get(f"{name}.sha256")
        asset = Asset(name, files[name]["browser_download_url"], size if isinstance(size, int) and size > 0 else None,
                      digest if _SHA256.match(digest) else None, sums["browser_download_url"] if sums else None)
    html_url = data.get("html_url")
    return Release(
        version=version,
        tag=tag,
        page_url=html_url if isinstance(html_url, str) and html_url.startswith("https://github.com/") else page_url(tag),
        notes=str(data.get("body") or "")[:MAX_NOTES],
        published=str(data.get("published_at") or "")[:10],
        asset=asset,
    )


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        if response.status_code in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
            return "GitHub 限制了查询次数（同一网络一小时 60 次），过一会儿再试"
        return f"HTTP {response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "连接超时"
    if isinstance(exc, httpx.HTTPError):
        return f"连不上（{type(exc).__name__}）"
    return str(exc)


def _from_api(http: httpx.Client) -> Release | None:
    response = http.get(API_LATEST, headers={"accept": "application/vnd.github+json",
                                             "x-github-api-version": "2022-11-28"})
    if response.status_code == 404:
        return None   # 还没发布过
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError as exc:
        raise UpdateError("GitHub 返回的不是 JSON（可能被网络拦截了）") from exc
    return parse_release(data)


def _from_page(http: httpx.Client) -> Release:
    """不用 API：github.com/…/releases/latest 会跳转到最新版本的页面，从跳转地址里读出版本号。没有发布说明，
    校验值要看发布附带的 .sha256 文件。"""
    response = http.get(PAGE_LATEST, follow_redirects=False)
    location = response.headers.get("location", "")
    match = re.search(r"/releases/tag/([^/?#]+)$", location)
    if response.status_code not in (301, 302, 303, 307, 308) or not match:
        raise UpdateError(f"没找到最新版本（HTTP {response.status_code}）")
    tag = unquote(match.group(1))
    version, name = _version_of(tag), asset_name(tag)
    url = f"{DOWNLOAD_BASE}/{tag}/{name}"
    return Release(version=version, tag=tag, page_url=page_url(tag), asset=Asset(name, url, sha256_url=url + ".sha256"))


def fetch_latest(http: httpx.Client) -> Release | None:
    """最新发布的版本；还没发布过返回 None。两种方式都查不到时抛 UpdateError（消息给用户看）。"""
    errors = []
    try:
        return _from_api(http)
    except (httpx.HTTPError, UpdateError) as exc:
        errors.append(f"api.github.com：{_reason(exc)}")
    try:
        return _from_page(http)
    except (httpx.HTTPError, UpdateError) as exc:
        errors.append(f"github.com：{_reason(exc)}")
    raise UpdateError("没查到最新版本（" + "；".join(errors) + "）")


def http_client() -> httpx.Client:
    """读系统的代理设置（和浏览器一样），跟随 GitHub 下载地址的跳转。"""
    return httpx.Client(
        timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
        headers={"user-agent": USER_AGENT},
        follow_redirects=True,
    )


def check() -> Release | None:
    with http_client() as http:
        return fetch_latest(http)


def notes_text(notes: str) -> str:
    """发布说明（Markdown 原文）里给更新窗口看的部分：去掉 HTML 注释、链接的地址，和最后“下载和打开”那几节（点一下就更新，用不着）。"""
    text = re.sub(r"<!--.*?-->", "", (notes or "").replace("\r\n", "\n"), flags=re.S)
    text = re.split(r"^#+\s*下载.*$|^---\s*$", text, maxsplit=1, flags=re.M)[0]
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # ## 标题在小窗口里太大，降两级（和正文一样大、加粗）
    return re.sub(r"^(#{1,4})(?=\s)", lambda m: "#" * (len(m.group(1)) + 2), text, flags=re.M).strip()


# ---- 下载和校验 --------------------------------------------------------------


def expected_sha256(http: httpx.Client, asset: Asset) -> str:
    """新版本 zip 应该有的 SHA256。GitHub 的 digest 和 .sha256 文件都有时必须一样；一个都没有就不安装。"""
    found = {asset.sha256} if asset.sha256 else set()
    if asset.sha256_url:
        try:
            response = http.get(asset.sha256_url)
            if response.status_code != 404:
                response.raise_for_status()
                match = re.search(r"\b[0-9a-fA-F]{64}\b", response.text[:4096])
                if not match:
                    raise UpdateError("发布附带的校验文件格式不对，为了安全不安装")
                found.add(match.group(0).lower())
        except httpx.HTTPError as exc:
            if not found:
                raise UpdateError(f"下载校验文件失败：{_reason(exc)}") from exc
    if not found:
        raise UpdateError("这个版本没有附带校验值，为了安全不自动安装，请到下载页手动下载")
    if len(found) > 1:
        raise UpdateError("GitHub 给的校验值和发布附带的校验文件对不上，为了安全不安装")
    return found.pop()


def download(http: httpx.Client, asset: Asset, folder: Path, sha256: str, *,
             progress: Callable[[int, int | None], None] = lambda done, total: None,
             cancelled: Callable[[], bool] = lambda: False) -> Path:
    """下载到 folder，边下载边算 SHA256；大小或校验值不对就删掉并报错。"""
    target = folder / asset.name
    digest = hashlib.sha256()
    done = 0
    try:
        with http.stream("GET", asset.url) as response:
            response.raise_for_status()
            total = asset.size or int(response.headers.get("content-length") or 0) or None
            with open(target, "wb") as out:
                for chunk in response.iter_bytes(CHUNK):
                    if cancelled():
                        raise Cancelled()
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    progress(done, total)
        if asset.size is not None and done != asset.size:
            raise UpdateError(f"下载的文件大小不对（{done:,} 字节，应该是 {asset.size:,}），可能没下载完，再试一次")
        if digest.hexdigest() != sha256:
            raise UpdateError("下载的文件和 GitHub 给的校验值对不上（可能下载出错，或者被改过），已经删掉，没有安装")
    except httpx.HTTPError as exc:
        target.unlink(missing_ok=True)
        raise UpdateError(f"下载失败：{_reason(exc)}") from exc
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def _member_parts(name: str) -> tuple[str, ...] | None:
    """zip 里的路径拆成几段；绝对路径、盘符、.. 这类可能写到外面去的返回 None。"""
    if not name or name.startswith("/") or "\\" in name or ":" in name:
        return None
    parts = name.rstrip("/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return tuple(parts)


def extract(zip_path: Path, target: Path, *,
            progress: Callable[[int, int | None], None] = lambda done, total: None,
            cancelled: Callable[[], bool] = lambda: False) -> Path:
    """把 zip 里 TftHelper/ 下面的东西解压到 target（去掉这一层），返回 target。"""
    try:
        archive = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"压缩包打不开：{exc}") from exc
    with archive:
        members = []
        for info in archive.infolist():
            parts = _member_parts(info.filename)
            if parts is None:
                raise UpdateError(f"压缩包里有不安全的路径，不安装：{info.filename!r}")
            if parts == (ZIP_ROOT,):
                continue
            if len(parts) < 2 or parts[0] != ZIP_ROOT:
                raise UpdateError(f"压缩包的结构不对（{info.filename}），不像是这个程序的发布包")
            members.append((info, parts[1:]))
        names = {"/".join(parts) for _, parts in members}
        if EXE_NAME not in names or not any(n.startswith("_internal/tft_helper/") for n in names):
            raise UpdateError(f"压缩包里没有 {EXE_NAME} 和 _internal，不像是这个程序的发布包")
        longest = max(len(str(target)) + 1 + len("\\".join(parts)) for _, parts in members)
        if sys.platform == "win32" and longest > MAX_PATH:
            raise UpdateError("程序文件夹的路径太长了，解压时会超过 Windows 的路径长度限制："
                              f"{target.parent.parent}\n把整个文件夹挪到短一点的位置（比如 D:\\Apps\\TftHelper）再更新")
        target.mkdir(parents=True)
        for index, (info, parts) in enumerate(members, 1):
            if cancelled():
                raise Cancelled()
            dest = target.joinpath(*parts)
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, CHUNK)
            progress(index, len(members))
    return target


# ---- 新版本能不能用 ----------------------------------------------------------


@contextmanager
def outside_env() -> Iterator[dict[str, str]]:
    """启动别的程序时用的环境：去掉 PyInstaller 留给自己子进程的东西，不然新版本会以为自己是旧版本开的子进程、
    脚本会到 _internal 里找 DLL（那个文件夹就挪不动了）。启动完再把本程序找 DLL 的位置改回来。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != ENV_UPDATED_FROM}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        yield env
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.SetDllDirectoryW(None)
    try:
        yield env
    finally:
        kernel32.SetDllDirectoryW(sys._MEIPASS)


def _report_tail(path: Path, lines: int = 6) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def self_test(exe: Path, report: Path, *, timeout: float = SELF_TEST_TIMEOUT_S,
              cancelled: Callable[[], bool] = lambda: False, popen=subprocess.Popen, sleep=time.sleep) -> None:
    """让新版本的 exe 跑一遍 --self-test（界面、文字识别模型能不能加载），不通过就不安装。"""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        with outside_env() as env:
            env["TFT_HELPER_SELFTEST_REPORT"] = str(report)
            proc = popen([str(exe), "--self-test"], cwd=str(exe.parent), env=env, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise UpdateError(f"新版本打不开（{exc}），可能被杀毒软件拦了，没有安装") from exc
    deadline = time.monotonic() + timeout
    while (code := proc.poll()) is None:
        if cancelled() or time.monotonic() > deadline:
            proc.kill()
            proc.wait()
            if cancelled():
                raise Cancelled()
            raise UpdateError(f"新版本自检 {timeout / 60:.0f} 分钟还没结束，没有安装")
        sleep(0.2)
    if code != 0:
        detail = _report_tail(report)
        raise UpdateError(f"新版本在这台电脑上自检没通过（退出码 {code}），没有安装。" + (f"\n{detail}" if detail else ""))


def keep_switch(app_dir: Path, staged: Path) -> None:
    """现在这一版的 _internal\\dev.txt 写着打开，就把新版本那份的第一行也改成打开。新版本没有这个文件就算了。"""
    from tft_helper.ui.app import SWITCH_LINE, switched_on

    path = staged / SWITCH
    if not switched_on((app_dir / SWITCH).parent) or not path.is_file():
        return
    text = path.read_bytes().decode("utf-8-sig")
    path.write_bytes(re.sub(rf"^{SWITCH_LINE}=0", f"{SWITCH_LINE}=1", text, count=1).encode("utf-8-sig"))


# ---- 准备好新版本 ------------------------------------------------------------


def clean(app_dir: Path) -> bool:
    """删掉 _update（上次没弄完留下的，或者这次出错了）。删干净返回 True。"""
    folder = app_dir / UPDATE_DIR
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def _not_writable(app_dir: Path, exc: OSError) -> UpdateError:
    return UpdateError(f"程序文件夹不能写入（{exc.strerror or exc}）：{app_dir}\n"
                       "可能放在了需要管理员权限的位置（比如 Program Files）。把整个文件夹挪到别处（比如 D:\\Apps）再更新，"
                       "或者到下载页手动下载新版本。")


def prepare(release: Release, app_dir: Path, *, http: httpx.Client, progress: Report = lambda stage, done, total: None,
            cancelled: Callable[[], bool] = lambda: False, self_test=self_test) -> Path:
    """下载、校验、解压、自检，返回新版本所在的 app_dir\\_update\\new。出错或取消时删掉 _update 再抛出 UpdateError。"""
    asset = release.asset
    if asset is None:
        raise UpdateError("这个版本的 Windows 压缩包还没放上去（刚发布时要等几分钟），过一会儿再试")
    clean(app_dir)
    folder = app_dir / UPDATE_DIR
    try:
        try:
            folder.mkdir()
        except OSError as exc:
            raise _not_writable(app_dir, exc) from exc
        needed, free = (asset.size or UNKNOWN_ZIP_SIZE) * SPACE_FACTOR, shutil.disk_usage(folder).free
        if free < needed:
            raise UpdateError(f"磁盘空间不够：更新要大约 {needed / 2**20:.0f} MB，"
                              f"{app_dir.anchor or app_dir} 现在只剩 {free / 2**20:.0f} MB")
        progress("check", 0, None)
        sha = expected_sha256(http, asset)
        zip_path = download(http, asset, folder, sha, cancelled=cancelled,
                            progress=lambda done, total: progress("download", done, total))
        staged = extract(zip_path, folder / NEW_DIR, cancelled=cancelled,
                         progress=lambda done, total: progress("extract", done, total))
        zip_path.unlink(missing_ok=True)
        progress("selftest", 0, None)
        self_test(staged / EXE_NAME, folder / "selftest.txt", cancelled=cancelled)
        keep_switch(app_dir, staged)          # 自检要求它是关着的，所以放在自检后面
        return staged
    except OSError as exc:
        clean(app_dir)
        if isinstance(exc, PermissionError):
            raise _not_writable(app_dir, exc) from exc
        raise UpdateError(f"更新文件没能写入：{exc}") from exc
    except BaseException:
        clean(app_dir)
        raise


# ---- 换成新版本 --------------------------------------------------------------


def script_bytes() -> bytes:
    return resources.files("tft_helper").joinpath("assets", SCRIPT_NAME).read_bytes()


def command(script: Path, app_dir: Path, pid: int, from_version: str, to_version: str,
            powershell: str = "powershell.exe") -> list[str]:
    return [
        powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
        "-File", str(script),
        "-AppDir", str(app_dir),
        "-WaitPid", str(pid),
        "-FromVersion", from_version,
        "-ToVersion", to_version,
        "-CleanupScript",
    ]


def launch(app_dir: Path, to_version: str, pid: int | None = None, *, from_version: str = __version__,
           popen=subprocess.Popen) -> object:
    """把更新脚本放到临时文件夹并启动它。调用方随后应该马上退出程序（脚本等程序退出才开始换文件）。"""
    pid = os.getpid() if pid is None else pid
    temp = Path(tempfile.gettempdir())
    script = temp / f"tft-helper-update-{pid}.ps1"
    script.write_bytes(script_bytes())
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    with outside_env() as env:
        proc = popen(
            command(script, app_dir, pid, from_version, to_version, powershell_exe()),
            cwd=str(temp),   # 不能停在程序文件夹里
            env=env,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    _allow_foreground(getattr(proc, "pid", 0))
    return proc


def take_updated_from() -> str | None:
    """新版本由更新脚本打开时，环境变量里有更新前的版本号。取出来后删掉，免得传给程序再打开的别的进程。"""
    value = os.environ.pop(ENV_UPDATED_FROM, None)
    return value if value and parse_version(value) else None
