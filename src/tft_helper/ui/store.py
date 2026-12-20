"""在后台线程下载 MetaTFT 数据，用信号把结果交回界面线程。数据只放在内存里，不写硬盘。

换段位时只重新下载名次统计（comps_stats），其余数据不变。
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from tft_helper.data import ranks as rank_filter
from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.models import CompDetail
from tft_helper.data.snapshot import Snapshot, build_snapshot, load_raw, parse_comp_detail, restat

# MetaTFT 的阵容数据大约每小时更新一次
REFRESH_MS = 60 * 60 * 1000
RETRY_MS = 30 * 1000


class DataStore(QObject):
    loading = Signal()
    loaded = Signal(object)            # Snapshot
    failed = Signal(str)
    detail_loaded = Signal(str, object)   # 阵容 id, CompDetail
    detail_failed = Signal(str, str)
    # 后台线程只发这两个内部信号，结果回到界面线程后再记下来、发上面的公开信号：
    # 这样 detail() 拿得到的详情，界面一定已经收到 detail_loaded
    _detail_done = Signal(str, object)
    _detail_error = Signal(str, str)

    def __init__(
        self,
        client_factory: Callable[[], MetaTftClient] = MetaTftClient,
        lang: str = "zh_cn",
        ranks: str = rank_filter.DEFAULT_RANKS,
    ) -> None:
        super().__init__()
        self._factory = client_factory
        self.lang = lang
        self.ranks = rank_filter.normalize(ranks)   # 名次统计用的段位
        self.snapshot: Snapshot | None = None
        # 上次整份下载的阵容原始数据：换段位时只重新下载名次统计，用它重算
        self._comps_raw: tuple[dict[str, Any], dict[str, Any] | None] | None = None
        self._details: dict[str, CompDetail] = {}
        self._pending: set[str] = set()
        self._busy = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._detail_done.connect(self._on_detail_done)
        self._detail_error.connect(self._on_detail_error)

    # ---- 整份数据 ----
    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.loading.emit()
        threading.Thread(target=self._load, name="metatft-load", daemon=True).start()

    def _client(self) -> MetaTftClient:
        client = self._factory()
        client.ranks = self.ranks
        return client

    def _load(self) -> None:
        try:
            with self._client() as client:
                raw = load_raw(client, self.lang)
                snap = build_snapshot(raw, self.lang)
            self._comps_raw = (raw["comps_data"], raw.get("comp_augment_tiers"))
        except MetaTftError as exc:
            self._finish(None, str(exc))
        except Exception as exc:  # noqa: BLE001 — 接口改版等意外也不能让后台线程悄悄死掉
            self._finish(None, f"数据整理出错（MetaTFT 可能改版了）：{type(exc).__name__}: {exc}")
        else:
            self._finish(snap, "")

    def _finish(self, snap: Snapshot | None, error: str) -> None:
        # 在后台线程里发信号，Qt 会排队交给界面线程处理
        self._busy = False
        if snap is not None:
            self.loaded.emit(snap)
        else:
            self.failed.emit(error)

    def accept(self, snap: Snapshot) -> None:
        """界面线程收到 loaded 后调用：换上新数据，安排下次刷新。"""
        if self.snapshot is None or snap.cluster_id != self.snapshot.cluster_id:
            self._details.clear()
        self.snapshot = snap
        self._timer.start(REFRESH_MS)
        if snap.ranks != self.ranks:   # 下载途中换了段位
            QTimer.singleShot(0, self._restat)

    # ---- 段位 ----
    def set_ranks(self, ranks: str) -> None:
        """换名次统计的段位：只重新下载阵容名次（约 10 KB），完了照样发 loaded。"""
        ranks = rank_filter.normalize(ranks)
        if ranks == self.ranks:
            return
        self.ranks = ranks
        if self._busy:
            return   # 正在下载；下完 accept() 发现段位不对会再统计一次
        self._restat()

    def _restat(self) -> None:
        if self._busy or self.snapshot is None or self.snapshot.ranks == self.ranks:
            return
        if self._comps_raw is None:
            self.refresh()
            return
        self._busy = True
        self.loading.emit()
        args = (self.snapshot, self._comps_raw, self.ranks)
        threading.Thread(target=self._load_stats, args=args, name="metatft-ranks", daemon=True).start()

    def _load_stats(self, snap: Snapshot, comps_raw: tuple[dict[str, Any], dict[str, Any] | None], ranks: str) -> None:
        try:
            with self._factory() as client:
                client.ranks = ranks
                stats = client.comps_stats()
            new = restat(snap, comps_raw[0], stats, comps_raw[1], ranks)
        except MetaTftError as exc:
            self._finish(None, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._finish(None, f"数据整理出错（MetaTFT 可能改版了）：{type(exc).__name__}: {exc}")
        else:
            self._finish(new, "")

    def retry_later(self) -> None:
        self._timer.start(RETRY_MS)

    # ---- 单个阵容的详情 ----
    def detail(self, comp_id: str) -> CompDetail | None:
        return self._details.get(comp_id)

    def request_detail(self, comp_id: str) -> None:
        if comp_id in self._details:
            self.detail_loaded.emit(comp_id, self._details[comp_id])
            return
        if comp_id in self._pending or self.snapshot is None:
            return
        self._pending.add(comp_id)
        cluster = self.snapshot.cluster_id
        threading.Thread(target=self._load_detail, args=(comp_id, cluster), name="metatft-detail", daemon=True).start()

    def _load_detail(self, comp_id: str, cluster: int) -> None:
        # 后台线程：只下载、整理，不碰 _details / _pending
        try:
            with self._factory() as client:
                detail = parse_comp_detail(client.comp_details(comp_id, cluster), comp_id)
        except MetaTftError as exc:
            self._detail_error.emit(comp_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._detail_error.emit(comp_id, f"{type(exc).__name__}: {exc}")
        else:
            self._detail_done.emit(comp_id, detail)

    def _on_detail_done(self, comp_id: str, detail: CompDetail) -> None:
        self._details[comp_id] = detail
        self._pending.discard(comp_id)
        self.detail_loaded.emit(comp_id, detail)

    def _on_detail_error(self, comp_id: str, error: str) -> None:
        self._pending.discard(comp_id)
        self.detail_failed.emit(comp_id, error)
