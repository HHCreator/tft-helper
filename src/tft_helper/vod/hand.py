"""手里有什么，写成选路要的样子（dev/routes.py 的 Hand）。

看完整局再回头算的（digest.py）和只看到现在的（now.py）都用这一份：两边算法一样，拿录像考出来的才是对局里真会看到的。
"""

from __future__ import annotations

from collections import Counter
from typing import Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import Hand
from tft_helper.vod.game import Game, position, stage_key
from tft_helper.vod.nudge import Nudge, nudges
from tft_helper.vod.stock import Stock
from tft_helper.vod.unlock import first_seen


def in_hand(game: Game, held: Sequence[Stock], snap: Snapshot, pointed: Sequence[Nudge] | None = None) -> list[Hand]:
    """每回合开始时手里有什么。held 是 stocks()，pointed 是 nudges()（算过了就给，省得再算一遍）。"""
    pointed = nudges(game, held, snap) if pointed is None else pointed
    since = first_seen(game)
    out: list[Hand] = []
    on: tuple[str, ...] = ()                    # 这回合开始时场上还是上回合那些人
    for k, (r, stock) in enumerate(zip(game.rounds, held)):
        now = position(r.stage)
        # 解锁了就会出现在商店里：到这回合还一次都没见过的，当还没解锁
        sealed = frozenset(u for u, unit in snap.units.items() if unit.unlockable and since.get(u, k + 1) > k)
        by_now = [n for n in pointed if position(n.stage) <= now]
        out.append(Hand(
            Counter(stock.built), Counter(stock.parts), stock.copies, {}, stage_key(r.stage), sealed, frozenset(on),
            frozenset(p.picked for p in game.picks if p.kind == "augment" and p.picked and position(p.stage) <= now),
            frozenset(t for n in by_now for t in n.toward),
            frozenset(t for n in by_now if stage_key(n.stage)[0] <= 2 for t in n.toward),
        ))
        on = (r.board.units if r.board else ()) or on
    return out
