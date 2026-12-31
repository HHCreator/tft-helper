"""把认过的一局录像当成正在打的放一遍（开发者功能）：看小窗每个时候会说什么，旁边写着他后来真的走了哪条、第几名。

用的是认录像存下来的读数（.readings.jsonl），不读视频。读数到了那一秒才给，后来的一个都看不到，所以显示的和真的在打时一样；
考几十局、只要数字的用 python -m tft_helper.vod.asif。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from tft_helper.dev.coach import Coach, View
from tft_helper.dev.collab import Met
from tft_helper.dev.routes import Planner
from tft_helper.dev.watch import AWAY_S, LEAST_S, NOTE_NO_DATA, LiveView
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import STAGE_LAG, Game, build, final_comp
from tft_helper.vod.reader import Reading
from tft_helper.vod.store import load_readings
from tft_helper.vod.video import VideoError

SPEEDS = (4.0, 16.0, 1.0)      # 几倍速，按一下换下一个
STEP_S = 0.25                  # 隔多久走一步


@dataclass(frozen=True)
class _Tape:
    """文件里的一局。"""

    game: Game
    readings: tuple[Reading, ...]
    truth: str                 # 他最后走了哪条、第几名


class Replay:
    """和 LiveWatcher 一样隔一会儿 poll() 一次。press() 在界面线程里调用，下一次 poll 时照做。"""

    def __init__(self, path: Path, planner: Callable[[], Planner | None], clock: Callable[[], float] = time.monotonic,
                 met: Callable[[], Met | None] = lambda: None) -> None:
        self.path = path
        self.paused = False
        self.speed = SPEEDS[0]
        self._planner, self._clock, self._met = planner, clock, met
        self._pressed: list[str] = []
        self._tapes: list[_Tape] | None = None
        self._k = 0                       # 放到第几局
        self._coach: Coach | None = None
        self._fed = 0                     # 喂到第几条读数
        self._t = 0.0
        self._at = clock()
        self._view = View()
        self._error = ""

    def press(self, name: str) -> None:
        """pause 暂停或者接着放，faster 换倍速，skip 跳到下一回合，game 下一局。"""
        if name == "pause":
            self.paused = not self.paused
        elif name == "faster":
            self.speed = SPEEDS[(SPEEDS.index(self.speed) + 1) % len(SPEEDS)]
        else:
            self._pressed.append(name)

    def poll(self) -> LiveView:
        now = self._clock()
        passed, self._at = now - self._at, now
        planner = self._planner()
        if planner is None:
            return LiveView(note=NOTE_NO_DATA, next_poll=AWAY_S)
        if self._tapes is None and not self._error:
            self._load(planner)
            passed = 0.0
        if self._error or not self._tapes:
            return LiveView(note=self._error or "这个文件里没有完整的一局", next_poll=AWAY_S)
        if self._coach is None:
            self._coach = Coach(planner)
        elif self._coach.planner is not planner:
            self._coach.renew(planner)
        tape = self._tapes[self._k]
        if not self.paused:
            self._t += passed * self.speed
        while self._pressed:
            tape = self._do(self._pressed.pop(0), tape, planner)
        self._feed(tape)
        done = self._t > tape.game.t1
        note = f"录像 {self._k + 1}/{len(self._tapes)}，{'暂停' if self.paused else '放完了' if done else f'{self.speed:.0f} 倍速'}"
        return LiveView(self._view, note, after=(tape.truth,), planner=planner, next_poll=max(LEAST_S, STEP_S - (self._clock() - now)))

    def _load(self, planner: Planner) -> None:
        try:
            readings, meta = load_readings(self.path)
        except VideoError as exc:
            self._error = str(exc)
            return
        snap = planner.snap
        end = float(meta.get("end") or (readings[-1].t if readings else 0.0))
        self._tapes = []
        for game in build(readings, snap, TraitTable.from_snapshot(snap), end):
            ident, _, _, _ = final_comp(game, snap)
            comp = snap.comp(ident) if ident else None
            truth = f"他最后{'走的是 ' + comp.name if comp else '走了哪条看不出来'}" + (f"，第 {game.place} 名" if game.place else "")
            self._tapes.append(_Tape(game, tuple(r for r in readings if game.t0 - 1 <= r.t <= game.t1), truth))
        self._start(0)

    def _start(self, k: int) -> None:
        self._k, self._fed, self._coach, self._view = k, 0, None, View()
        self._t = self._tapes[k].game.t0 if self._tapes else 0.0

    def _do(self, name: str, tape: _Tape, planner: Planner) -> _Tape:
        if name == "skip":
            self._t = next((r.t0 + 2 * STAGE_LAG for r in tape.game.rounds if r.t0 > self._t), tape.game.t1 + 1)
        elif name == "game":
            self._start((self._k + 1) % len(self._tapes))
            self._coach = Coach(planner)
        return self._tapes[self._k]

    def _feed(self, tape: _Tape) -> None:
        """到这一秒为止的读数都给它，局面变了、有样东西看够了就重新算。"""
        before = self._fed
        while self._fed < len(tape.readings) and tape.readings[self._fed].t <= self._t:
            self._coach.feed(tape.readings[self._fed])
            self._fed += 1
        now, met = self._view.now, self._coach.met
        self._coach.met = self._met()
        if self._fed != before or self._coach.met != met or now is not None and self._t >= now.soon:
            self._view = self._coach.look(self._t)

    def close(self) -> None:
        pass
