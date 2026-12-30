"""阵容页的参考：tactics.tools 的平均名次（和 MetaTFT 对照）、主 C 和谁合得来、史密奇怎么解锁。

都是平时看的统计，对谁都一样，不看正在打的对局。对照的一份约 1 MB，MetaTFT 的数据好了才在后台下，6 小时下一次；
搭配是打开哪个阵容才取哪个主 C 的（一个小请求）。取不到就不显示，不影响别的。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Signal

from tft_helper import wide
from tft_helper.data.models import Comp
from tft_helper.data.pairs import Partners, partners
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import TTL, SiteError, StatComp, StatSite, TacticsClient, load_site, pair_stats, rank_group

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Notes:
    """一个阵容的参考。"""

    partners: Partners | None = None           # 主 C 的搭配；没取到是 None
    swaps: tuple[wide.Swap, ...] = ()          # 怎么临时换人解锁史密奇；阵容里没有他就是空的


class Reference(QObject):
    site_loaded = Signal()             # 和 tactics.tools 的对照好了
    notes_loaded = Signal(str)         # 阵容 id：它的参考好了
    # 后台线程只发这两个，回到界面线程再记下来
    _site_done = Signal(object, object, object)       # 用的 Snapshot, TacticsClient, StatSite（没取到是 None）
    _notes_done = Signal(object, str, object)         # 用的 Snapshot, 阵容 id, Notes

    def __init__(self, factory: Callable[[], TacticsClient] | None = None) -> None:
        """factory 是 None 就不联网：没有对照和搭配，只算史密奇。"""
        super().__init__()
        self._factory = factory
        self.snap: Snapshot | None = None
        self.site: StatSite | None = None
        self._stats: dict[str, StatComp] = {}
        self._client: TacticsClient | None = None      # 留着它：总表已经在里面了，取搭配时不用再下
        self._made: tuple[str, int, float] = ("", -1, 0.0)      # 这一份对照的版本、段位编号、什么时候取的
        self._busy = False
        self._notes: dict[str, Notes] = {}
        self._pending: set[str] = set()
        self._site_done.connect(self._on_site)
        self._notes_done.connect(self._on_notes)

    # ---- 对照 ----
    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        self._notes.clear()
        self._pending.clear()
        patch, group, made = self._made
        if self.site is not None and patch == snap.patch and group == self._group(snap):
            self._stats = pair_stats(snap.comps, self.site.comps)
            if time.time() - made < TTL:
                return
        else:
            self.site, self._client, self._stats = None, None, {}
        if self._factory is not None and not self._busy:
            self._busy = True
            threading.Thread(target=self._load_site, args=(snap,), name="tactics-load", daemon=True).start()

    @staticmethod
    def _group(snap: Snapshot) -> int:
        return rank_group(snap.ranks_used or snap.ranks)[0]

    def _load_site(self, snap: Snapshot) -> None:
        client, site = None, None
        try:
            client = self._factory()
            site = load_site(client, snap)
        except SiteError as exc:
            logger.info("没和 tactics.tools 对照：%s", exc)
        except Exception:  # noqa: BLE001 — 只是参考，出什么意外都不能影响小窗
            logger.exception("整理 tactics.tools 的数据出错")
        self._site_done.emit(snap, client, site)

    def _on_site(self, snap: Snapshot, client: TacticsClient | None, site: StatSite | None) -> None:
        self._busy = False
        now = self.snap
        if now is None or (snap.patch, self._group(snap)) != (now.patch, self._group(now)):     # 下载途中换了段位或者版本
            if now is not None:
                self.set_snapshot(now)
            return
        if site is None or site.patch != now.patch:      # 没取到，或者那边还是上个版本的
            return
        self.site, self._client, self._made = site, client, (now.patch, self._group(now), time.time())
        self._stats = pair_stats(now.comps, site.comps)
        for comp_id in [c for c, n in self._notes.items() if n.partners is None]:      # 早打开的阵容还没有搭配，再取一次
            del self._notes[comp_id]
        self._pending.clear()
        self.site_loaded.emit()

    def stat(self, comp_id: str) -> StatComp | None:
        """tactics.tools 的同一个阵容；没有差不多的、没下载好都是 None。"""
        return self._stats.get(comp_id)

    # ---- 一个阵容的参考 ----
    def notes(self, comp_id: str) -> Notes | None:
        return self._notes.get(comp_id)

    def request(self, comp: Comp) -> None:
        """算（取）这个阵容的参考，好了发 notes_loaded。已经有的、正在算的跳过。"""
        if self.snap is None or comp.id in self._notes or comp.id in self._pending:
            return
        self._pending.add(comp.id)
        args = (self.snap, comp, self._client)
        threading.Thread(target=self._load_notes, args=args, name="comp-notes", daemon=True).start()

    def _load_notes(self, snap: Snapshot, comp: Comp, client: TacticsClient | None) -> None:
        found, swaps = None, ()
        try:
            if wide.SMEECH in comp.units:
                swaps = tuple(wide.for_comp(snap, comp, top=2))
            carry = next((u for u in comp.carries if u != wide.SMEECH), "")
            if client is not None and carry:
                found = partners(client, snap, carry)
        except SiteError as exc:
            logger.info("没取到搭配：%s", exc)
        except Exception:  # noqa: BLE001
            logger.exception("整理搭配出错")
        self._notes_done.emit(snap, comp.id, Notes(found, swaps))

    def _on_notes(self, snap: Snapshot, comp_id: str, notes: Notes) -> None:
        if snap is not self.snap:        # 换了一份数据，这份不要了；要看的话界面会再要一次
            return
        self._pending.discard(comp_id)
        if notes.partners is None and comp_id in self._notes:        # 对照下好以前要的那次，比后来带搭配的那次还晚到
            return
        self._notes[comp_id] = notes
        self.notes_loaded.emit(comp_id)
