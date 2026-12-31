"""把正在打的这一局记下来（开发者功能）：认出来的读数，和每个定阵点、打完野怪时小窗说了什么。只存在自己的电脑上。

一局两个文件，名字是几点开始看的：

- “对局 2026-12-29 20-15.readings.jsonl”：读数，和认录像存下来的一样，python tools/vod.py 这个文件夹 就能看变阵时间线，
  python -m tft_helper.vod.asif 这个文件夹 能照着再考一遍；
- “对局 2026-12-29 20-15.json”：那几个回合开始打以前，认出来的手里有什么、列了哪三条路、各样东西加了几分、提醒了什么；
  每回合说升不升级、搜不搜牌、场上换谁，三选一时每张怎么说、选了哪张；打完以后再写上最后走了哪条、第几名。
  最后两样是查毛病用的：哪一眼看慢了、慢在哪一步（slow），看得怎么样（切出去了、找不到窗口）什么时候变的（notes）。

一认出是第几回合就先存一次，以后每分钟、打完了、游戏关掉时再存。
"""

from __future__ import annotations

import json
import logging
import math
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from tft_helper.data.models import Comp
from tft_helper.dev import wording
from tft_helper.dev.coach import View
from tft_helper.dev.follow import points, same_line
from tft_helper.dev.routes import Planner
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import STAGE_LAG, build, final_comp, stage_key
from tft_helper.vod.now import Now
from tft_helper.vod.reader import VERSION, Reading
from tft_helper.vod.store import READINGS, save_readings

logger = logging.getLogger(__name__)

SPOTS = ("2-2", "2-5", "3-2", "3-5", "4-2")          # 定阵点；几-1 是打完野怪，也记
SETTLED_S = 2 * STAGE_LAG                            # 回合开始这么久以后才记：等级、商店都换过来了
AFTER_PICK_S = 2.0                                   # 海克斯选完这么久，棋盘边上才看得到
SAVE_S = 60.0                                        # 隔这么久存一次
MOST = 500                                           # 看慢了的、看得怎么样变了的，最多各记这么多次


@dataclass(frozen=True)
class Said:
    """一个回合说了什么。"""

    stage: str
    comps: tuple[Comp, ...]              # 列的几条路，首选在最前
    seen: dict[str, Any]                 # 认出来的局面和各样东西加的分，存文件用

    def rank(self, comp: Comp) -> str:
        """他最后走的那条，那时候列在哪。"""
        k = next((k for k, c in enumerate(self.comps) if same_line(c, comp)), None)
        return "没列" if k is None else "首选" if k == 0 else "列了"


@dataclass(frozen=True)
class Slow:
    """看慢了的一眼。自己没怎么算、整个程序却很忙：被程序里别的事拖住了；两样都不忙：在等截图，或者被别的程序占着。"""

    t: float                             # 几点开始看的
    late: float                          # 比说好的晚了几秒才看
    before: float                        # 上一眼看完到这时，整个程序用了几秒 CPU
    took: float                          # 这一眼看了几秒
    own: float                           # 其中自己算了几秒
    ours: float                          # 整个程序算了几秒
    steps: dict[str, float]              # 每一步花了几秒


class Journal:
    def __init__(self, folder: Path | None = None, today: Callable[[], datetime] = datetime.now) -> None:
        """folder 不给就只记在内存里，不存。"""
        self.folder = folder
        self._today = today
        self.meta: dict[str, Any] = {}
        self.readings: list[Reading] = []
        self.slow: deque[Slow] = deque(maxlen=MOST)
        self.notes: deque[tuple[float, str]] = deque(maxlen=MOST)        # 从几点起，看得怎么样
        self._anew()

    def _anew(self) -> None:
        self.name = ""
        self.said: list[Said] = []
        self.rounds: dict[str, dict[str, Any]] = {}              # 每回合说了怎么打，三选一时说了什么
        self.lines: tuple[str, ...] = ()         # 打完以后的几句
        self.end: dict[str, Any] = {}            # 最后走了哪条、第几名
        self._began: float | None = None         # 这一局从第几秒开始的
        self._over = False
        self._saved = 0.0

    def about(self, **meta: Any) -> None:
        """画面多大、哪种语言、哪个版本：和认录像存的一样。"""
        self.meta.update(meta)

    def feed(self, reading: Reading) -> None:
        self.readings.append(reading)

    def look(self, t: float, view: View, planner: Planner) -> tuple[str, ...]:
        """小窗刚算过一次。返回打完以后的那几句，还没打完是空的。"""
        now = view.now
        if now is None:
            return self.lines
        began = now.rounds[0].t0
        if self._began is not None and began != self._began:
            self._next(began - 1)
        if not self.name:
            self.name, self._saved = f"对局 {self._today():%Y-%m-%d %H-%M}", -math.inf
        self._began = began
        if self._over and not now.over:              # 看错了，其实还没打完
            self._over, self.lines, self.end = False, (), {}
        if now.over:
            fresh, self._over = not self._over, True
            self._finish(t, planner)
            if fresh or t - self._saved >= SAVE_S / 4:       # 名次先出来，结算页上的英雄、装备过几秒才看清
                self.save(t)
        else:
            if view.pick is not None and self._settled(t, now):
                self.said.append(Said(now.stage, tuple(r.comp for r in view.routes), written(view, planner)))
            self._each(t, view, planner)
            if t - self._saved >= SAVE_S:
                self.save(t)
        return self.lines

    def _settled(self, t: float, now: Now) -> bool:
        """这回合要记、还没记过，该看的也都看到了。"""
        a, b = stage_key(now.stage)
        if now.stage in {s.stage for s in self.said} or not (now.stage in SPOTS or (b == 1 and a >= 2)):
            return False
        picked = [p.t1 + AFTER_PICK_S for p in now.picks if p.stage == now.stage]
        return not now.last.get("choice") and t >= max([now.since + SETTLED_S, *picked])

    def _each(self, t: float, view: View, planner: Planner) -> None:
        """每回合开始打以前说了怎么打，记一次；三选一的每换一张都重记，选完了补上选的哪张。"""
        now, row = view.now, self.rounds.setdefault(view.now.stage, {})
        if view.choice is not None:
            row.setdefault("choice", {})[view.choice.kind] = {"cards": {planner.name(c.id): [c.score, c.text] for c in view.choice.cards}, "best": planner.name(view.choice.best)}
        elif "plans" not in row and view.pick is not None and t >= now.since + SETTLED_S:
            row |= {"level": now.level, "gold": now.gold, "health": now.health, "plans": [f"{tip.kind}：{tip.text}" for tip in (*wording.plans(planner, view), *view.guests)]}
        for pick in now.picks:
            said = self.rounds.get(pick.stage, {}).get("choice", {}).get("海克斯" if pick.kind == "augment" else "装备")
            if said and pick.picked:
                said["picked"] = planner.name(pick.picked)

    def _finish(self, t: float, planner: Planner) -> None:
        """打完了：最后走的是哪条，那几个回合列没列中。"""
        snap = planner.snap
        games = build(self.readings, snap, TraitTable.from_snapshot(snap, quick=True), t + SETTLED_S)
        if not games:
            return
        ident, hits, on, _ = final_comp(games[-1], snap)
        comp, place = snap.comp(ident) if ident else None, games[-1].place
        self.end = {"place": place, "comp": ident, "hits": hits, "on": list(on)}
        first = (f"第 {place} 名" if place else "打完了") + (f"，最后走的是 {comp.name}（场上 {len(on)} 个对上 {hits} 个）" if comp else "，看不出最后走了哪条")
        ranks = "　".join(f"{s.stage} {s.rank(comp)}" for s in self.said) if comp else ""
        self.lines = (first, *([f"这几个回合它列在哪：{ranks}"] if ranks else []))

    def _next(self, start: float) -> None:
        """又开了一局：前面的存好，从这一局的读数接着记。"""
        mine = [r for r in self.readings if r.t >= start]
        self.readings = [r for r in self.readings if r.t < start]
        self.save()
        self.readings = mine
        self.slow.clear()
        self.notes.clear()
        self._anew()

    # ---- 存 ----

    def save(self, t: float | None = None) -> None:
        if self.folder is None or not self.name or not self.readings:
            return
        self._saved = self._saved if t is None else t
        start = self.readings[0].t
        rows = [replace(r, t=round(r.t - start, 2)) for r in self.readings]
        meta = {"video": self.name, "start": 0.0, "end": rows[-1].t, "asked": [0.0, None], "place": [1.0, 0.0, 0.0], "version": VERSION, **self.meta}
        said = {"end": self.end, "said": [s.seen for s in self.said], "rounds": {stage: row for stage, row in self.rounds.items() if row},
                "slow": [{**{k: round(v, 2) for k, v in asdict(x).items() if k != "steps"}, "t": round(x.t - start, 2), "steps": x.steps} for x in self.slow],
                "notes": [[round(at - start, 2), note] for at, note in self.notes]}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            save_readings(self.folder / f"{self.name}{READINGS}", rows, meta)
            (self.folder / f"{self.name}.json").write_text(json.dumps(said, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:                   # 盘满了、文件正被占着：不耽误看，下次再存
            logger.warning("这一局没存下来：%s", exc)


def written(view: View, planner: Planner) -> dict[str, Any]:
    """这时候认出来的局面、列了哪几条路、说了什么，写成能存成 JSON 的样子。"""
    now, hand = view.now, view.now.hand
    return {
        "stage": now.stage, "level": now.level, "gold": now.gold, "health": now.health, "streak": now.streak, "board": list(now.board),
        "copies": dict(hand.copies or {}), "built": dict(hand.built), "parts": dict(hand.parts), "augments": sorted(hand.augments),
        "routes": [{"comp": r.comp.id, "name": r.comp.name, "score": round(r.score, 2),
                    "points": {k: round(v, 2) for k, v in points(planner, hand, r.comp).items() if v}} for r in view.routes],
        "why": view.why, "tips": [t.text for t in view.tips], "crowd": wording.crowd(planner, view),
        "rivals": [{"stage": g.foe.stage, "on": g.on, "comps": {c.name: p for c, p in g.comps}} for g in view.rivals.guesses],
    }
