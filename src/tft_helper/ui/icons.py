"""英雄头像和装备图标：从 MetaTFT 的图床（cdn.metatft.com）下载，放在内存里，也存一份到硬盘缓存。

地址和 MetaTFT 网页用的一样：.../champions/<英雄 id 小写>.png、.../items/<装备 id 小写>.png，
经图床缩成 64×64（每张约 4 KB）。后台线程下载；下好一批后发 changed 信号，界面上的图标重画。
没下好之前画一个带名字首字的方块。

缓存里的键：英雄就是英雄 id（DA_Thresh19），装备是 "items/" + 装备 id（items/DA_InfinityEdge，用 item_key()）。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import httpx
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QPixmap

from tft_helper import __version__

CDN = "https://cdn.metatft.com"
ICON_SIZE = 64


def item_key(item_id: str) -> str:
    return f"items/{item_id}"


def icon_urls(key: str, size: int = ICON_SIZE) -> list[str]:
    """先要图床缩好的小图，不行再要原图（128×128，约 23 KB）。key 是英雄 id 或 item_key(装备 id)。"""
    folder, _, name = key.rpartition("/")
    original = f"{CDN}/file/metatft/{folder or 'champions'}/{name.lower()}.png"
    return [f"{CDN}/cdn-cgi/image/width={size},height={size},format=png/{original}", original]


class IconError(RuntimeError):
    pass


class HttpFetcher:
    """每个下载线程一个 httpx.Client（连接复用，不跨线程共用）。"""

    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout
        self._local = threading.local()

    def __call__(self, url: str) -> bytes:
        client = getattr(self._local, "client", None)
        if client is None:
            client = httpx.Client(
                headers={"User-Agent": f"tft-helper-prototype/{__version__}"},
                timeout=self.timeout,
                follow_redirects=True,
            )
            self._local.client = client
        resp = client.get(url)
        if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
            raise IconError(f"HTTP {resp.status_code}")
        return resp.content


class IconCache(QObject):
    changed = Signal()
    _arrived = Signal(str, object)   # 英雄 id, 图片字节（从下载线程发出，排队交给界面线程）
    _missing = Signal(str)

    def __init__(
        self,
        fetch: Callable[[str], bytes] | None = None,
        cache_dir: Path | None = None,
        *,
        size: int = ICON_SIZE,
        workers: int = 4,
    ) -> None:
        """fetch=None 且 cache_dir=None 时不下载，只画占位（测试用）。"""
        super().__init__()
        self._fetch = fetch
        self._dir = cache_dir
        self._size = size
        self._workers = workers
        self._pixmaps: dict[str, QPixmap] = {}
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._pool: ThreadPoolExecutor | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)   # 一批图片陆续到达时合并成一次重画
        self._timer.timeout.connect(self.changed.emit)
        self._arrived.connect(self._on_arrived)
        self._missing.connect(self._on_missing)

    @classmethod
    def online(cls, cache_dir: Path | None) -> "IconCache":
        return cls(HttpFetcher(), cache_dir)

    # ---- 界面线程 ----
    def pixmap(self, unit_id: str) -> QPixmap | None:
        pm = self._pixmaps.get(unit_id)
        if pm is None:
            self.request(unit_id)
        return pm

    def request(self, unit_id: str) -> None:
        if not unit_id or unit_id in self._pixmaps or unit_id in self._pending or unit_id in self._failed:
            return
        if self._fetch is None and self._dir is None:
            return
        if self._pool is None:
            self._pool = ThreadPoolExecutor(self._workers, thread_name_prefix="tft-icon")
        self._pending.add(unit_id)
        self._pool.submit(self._load, unit_id)

    def prefetch(self, unit_ids: list[str] | set[str] | tuple[str, ...]) -> None:
        for unit_id in unit_ids:
            self.request(unit_id)

    def item_pixmap(self, item_id: str) -> QPixmap | None:
        return self.pixmap(item_key(item_id))

    def prefetch_items(self, item_ids: list[str] | set[str] | tuple[str, ...]) -> None:
        self.prefetch([item_key(i) for i in item_ids])

    def retry_failed(self) -> None:
        """之前没下载到的，下次用到时再试（每次刷新数据时调用）。"""
        self._failed.clear()

    def shutdown(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def _on_arrived(self, unit_id: str, data: bytes) -> None:
        self._pending.discard(unit_id)
        pm = QPixmap()
        if pm.loadFromData(data):
            self._pixmaps[unit_id] = pm
            self._timer.start()
        else:
            self._failed.add(unit_id)

    def _on_missing(self, unit_id: str) -> None:
        self._pending.discard(unit_id)
        self._failed.add(unit_id)

    # ---- 下载线程 ----
    def _load(self, unit_id: str) -> None:
        path = self._dir / f"{unit_id.lower()}.png" if self._dir is not None else None
        data: bytes | None = None
        if path is not None and path.exists():
            try:
                data = path.read_bytes()
            except OSError:
                data = None
        if not data and self._fetch is not None:
            for url in icon_urls(unit_id, self._size):
                try:
                    data = self._fetch(url)
                    break
                except Exception:  # noqa: BLE001 — 连不上、404、不是图片：换下一个地址，最后画占位
                    data = None
            if data and path is not None:
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(path)
                except OSError:
                    pass
        try:
            if data:
                self._arrived.emit(unit_id, data)
            else:
                self._missing.emit(unit_id)
        except RuntimeError:
            pass   # 程序正在退出，对象已经删了
