"""检查有没有新版本。只在用户点“检查更新…”时联网，不自动下载安装：有新版本时打开下载页，
用户自己下载 zip、解压到新的文件夹（设置和图标缓存放在别处，新版本接着用）。

新版本发布在 GitHub Releases（https://github.com/HHCreator/tft-helper/releases），标签是 v0.4.0 这样。
先问 GitHub API 的 releases/latest（有发布说明）；API 用不了（被限流、被拦）时，
看 github.com/…/releases/latest 跳转到哪个版本的页面。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote

import httpx

from tft_helper import __version__

REPO = "HHCreator/tft-helper"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE_LATEST = f"https://github.com/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
DOWNLOAD_BASE = f"https://github.com/{REPO}/releases/download"
# “打开下载页”打开这里（总是最新版本的发布页）
DOWNLOAD_PAGE = PAGE_LATEST
USER_AGENT = f"TftHelper/{__version__} (+update check)"

CONNECT_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 20.0
MAX_NOTES = 4000

_VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)$")


class UpdateError(RuntimeError):
    """没查到；消息直接给用户看。"""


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


def asset_name(tag: str) -> str:
    return f"TftHelper-{tag}-win64.zip"


def page_url(tag: str) -> str:
    return f"{RELEASES_PAGE}/tag/{tag}"


@dataclass(frozen=True)
class Release:
    version: str         # "0.4.0"
    tag: str             # "v0.4.0"
    page_url: str        # GitHub 上这个版本的发布页
    notes: str = ""      # 发布说明（Markdown 原文）
    published: str = ""  # "2026-12-21"
    zip_url: str = ""    # Windows 压缩包

    def newer_than(self, current: str = __version__) -> bool:
        return is_newer(self.version, current)


def _version_of(tag: str) -> str:
    version = tag[1:] if tag.startswith("v") else tag
    if parse_version(version) is None:
        raise UpdateError(f"看不懂最新版本的版本号：{tag!r}")
    return version


def parse_release(data: dict) -> Release:
    """GitHub API 的 releases/latest -> Release。"""
    if not isinstance(data, dict):
        raise UpdateError("GitHub 返回的内容看不懂")
    tag = str(data.get("tag_name") or "")
    version = _version_of(tag)
    zip_url = ""
    for asset in data.get("assets") or []:
        url = asset.get("browser_download_url") if isinstance(asset, dict) else None
        if isinstance(url, str) and url.startswith(DOWNLOAD_BASE + "/") and url.endswith("-win64.zip"):
            zip_url = url
            if asset.get("name") == asset_name(tag):
                break
    html_url = data.get("html_url")
    return Release(
        version=version,
        tag=tag,
        page_url=html_url if isinstance(html_url, str) and html_url.startswith("https://github.com/") else page_url(tag),
        notes=str(data.get("body") or "")[:MAX_NOTES],
        published=str(data.get("published_at") or "")[:10],
        zip_url=zip_url,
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
    """不用 API：github.com/…/releases/latest 会跳转到最新版本的页面，从跳转地址里读出版本号。"""
    response = http.get(PAGE_LATEST, follow_redirects=False)
    location = response.headers.get("location", "")
    match = re.search(r"/releases/tag/([^/?#]+)$", location)
    if response.status_code not in (301, 302, 303, 307, 308) or not match:
        raise UpdateError(f"没找到最新版本（HTTP {response.status_code}）")
    tag = unquote(match.group(1))
    return Release(version=_version_of(tag), tag=tag, page_url=page_url(tag),
                   zip_url=f"{DOWNLOAD_BASE}/{tag}/{asset_name(tag)}")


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
    """读系统的代理设置（和浏览器一样）。"""
    return httpx.Client(
        timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
        headers={"user-agent": USER_AGENT},
        follow_redirects=True,
    )


def check() -> Release | None:
    with http_client() as http:
        return fetch_latest(http)


def notes_text(notes: str, limit: int = 1200) -> str:
    """发布说明（Markdown）变成对话框里能看的纯文本：去掉标题井号、加粗、链接地址、HTML 注释，太长就截断。"""
    text = re.sub(r"<!--.*?-->", "", notes or "", flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = re.sub(r"^#+\s*", "", line.rstrip())
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        if line or (lines and lines[-1]):
            lines.append(line)
    text = "\n".join(lines).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"
