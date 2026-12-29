"""对局中：截屏认出海克斯三选一界面上的卡、选装备面板上的几件装备，配上 MetaTFT 的档位。不依赖 Qt，方便测试。

只显示档位（S / A / B …），不显示胜率、平均名次：Riot 对第三方软件的规定
（https://support-developer.riotgames.com/hc/en-us/articles/22698732381587-Teamfight-Tactics）
不允许在局内给海克斯显示胜率、平均名次。装备也一样只给档位，加上哪些英雄适合带它（对谁都一样，不看玩家自己的局面）。

海克斯有快、慢两条路：
- 快的（titles.py）：每次轮询只截三张卡写名字的那一小条，先看像不像“黑底上一行亮字”（不到一毫秒），像才认，只认不找，
  三行几十毫秒。卡片一出现、刷新了一张、选完收起来，都是下一次轮询就跟上；
- 慢的（augments.py）：整条横带先找字再认字，一次要零点一到一秒，比较耗 CPU。名字不在平常位置上时靠它兜底：
  没看到卡片时最多每 IDLE_OCR_S 秒一次；快的看出有卡、却认不全时马上来一次。用它认出来的，之后只对比几张卡标题那一小块，
  变了才重新识别，最多 REFRESH_S 秒强制识别一次，认不出时上一次的结果再显示 HOLD_S 秒。
别的省 CPU 的规矩：
- 没找到游戏窗口、游戏不在前台（切出去了）时不截图。点我们自己的小窗不算切出去（见 screen.py）；
- 我们的小窗盖住了哪张卡的名字，截图里就是小窗，认不出来（截图会带上半透明的窗口，2026-12-29 在 Windows 上试过）。
  看得见的卡认出来了、别的被小窗盖着时，结果里写上 blocked，小窗自己让开（ui/controller.py）；
- 截到的画面全黑（游戏用全屏时常见）时不识别，提示改成窗口化；游戏窗口太小（低于 MIN_GAME_HEIGHT）时也不识别，提示放大。
选装备的面板在屏幕底部，另外盯着（items.py 的 ItemPanel），那一条画面变了才识别。
云顶之弈 2026 年 11 月起有自己的客户端（见 screen.py），找到的就是云顶之弈。以前在英雄联盟的游戏窗口里玩时，
大乱斗、匹配也是同一个窗口，所以那种窗口每隔 MODE_CHECK_S 秒问一下游戏自己的只读接口（Live Client Data API）
现在是什么模式，不是云顶之弈不识别；问不到时照常识别。
游戏窗口关掉 RELEASE_S 秒后，放掉文字识别引擎和截图用的内存，下一局再加载。
"""

from __future__ import annotations

import logging
import platform
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from tft_helper import __version__
from tft_helper.data.models import Augment
from tft_helper.vision.augments import (
    MIN_CARDS,
    AugmentIndex,
    DetectedCard,
    Slot,
    detect_cards,
    missing_slots,
    ocr_scale,
    title_band,
    unscale_lines,
)
from tft_helper.vision.items import NOTHING, ItemIndex, ItemPanel, ItemPick, item_band
from tft_helper.vision.ocr import OcrEngine, OcrLine, OcrUnavailable, create_engine, release_engine
from tft_helper.vision.screen import (
    CLIENT_TFT,
    Diagnosis,
    GameWindow,
    Rect,
    ScreenGrabber,
    find_game_window,
    is_blank,
    is_related,
    make_grabber,
    overlaps,
    thumbnail,
)
from tft_helper.vision.screen import diagnose as diagnose_windows
from tft_helper.vision.titles import SLOTS, find_spots, read_spots, slot_cell, title_rect, title_strip

logger = logging.getLogger(__name__)

# 两次看画面之间隔多久：有卡片在屏幕上时快一点（刷新了一张、选完了能马上跟上）。真正的文字识别没这么频繁，见下面几个
POLL_S = 0.25
POLL_SHOWING_S = 0.2
IDLE_OCR_S = 4.0
REFRESH_S = 3.0
HOLD_S = 0.6
# 卡片在刷新时，两次识别至少隔这么久
MIN_OCR_GAP_S = 0.3
# 快的那条：名字这么像就当场显示，不然要连着两次认得一样；看出有卡、连着这么多次认不全，就来一次慢的，两次慢的至少隔 HELP_GAP_S
SURE_SCORE = 0.9
TRIES = 3
HELP_GAP_S = 1.0
# 快的那条：连着这么多次看不到卡才算收起来了（偶尔一眼没看清时强度档不闪）
MISSES = 2
MODE_CHECK_S = 20.0
RELEASE_S = 30.0
# 游戏画面比这还矮（像素）时字太小，认不出来（新客户端录像 439 像素高的画面认得出，264 的认不出）
MIN_GAME_HEIGHT = 400
# 标题那一小块缩成多大来比较、平均每个像素差多少算变了（0~255）
THUMB = (48, 12)
TITLE_CHANGE = 8.0

LIVE_CLIENT_URL = "https://127.0.0.1:2999"
TFT_MODE = "TFT"

NOTE_NO_WINDOW = "没找到云顶之弈的游戏窗口（开着游戏才会识别）"
NOTE_BACKGROUND = "游戏不在前台，暂停识别"
NOTE_BLANK = "截到的游戏画面是全黑的（游戏用“全屏”时常见）：请在游戏设置里改成“窗口化”"
NOTE_TOO_SMALL = "游戏窗口太小（{height} 像素高），认不出海克斯和装备：把游戏窗口放大一些"
NOTE_NOT_TFT = "现在不是云顶之弈的对局，不识别"
NOTE_NO_DATA = "还没下载到海克斯数据"
NOTE_BLOCKED = "小窗盖住了海克斯的名字，先让开一下"
NOTE_LOOKING = "对局中：海克斯三选一、选装备出现时会自动认出来"


def live_game_mode() -> str | None:
    """问游戏自己的只读接口现在是什么模式（云顶之弈是 TFT）。问不到（接口没开、不在对局里）返回 None。"""
    import httpx

    try:
        with httpx.Client(base_url=LIVE_CLIENT_URL, verify=False, timeout=httpx.Timeout(1.5)) as http:
            response = http.get("/liveclientdata/gamestats")   # Riot 自签名证书，只连本机
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    mode = data.get("gameMode") if isinstance(data, dict) else None
    return mode if isinstance(mode, str) and mode else None


@dataclass(frozen=True)
class SeenCard:
    augment: Augment
    title: Rect     # 卡片标题在屏幕上的位置（物理像素）
    score: float    # 名称的相似度，1.0 是完全一致
    text: str       # 文字识别读到的原文


@dataclass(frozen=True)
class AugmentView:
    game: Rect | None = None
    cards: tuple[SeenCard, ...] = ()
    missing: tuple[Rect, ...] = ()   # 推算出有卡、但没认出来的标题位置（屏幕物理像素）
    note: str = ""
    pick: ItemPick = NOTHING         # 正在选的几件装备
    blocked: bool = False            # 正在三选一，有卡的名字被我们自己的小窗盖住了

    @property
    def visible(self) -> bool:
        return bool(self.cards) and self.game is not None

    @property
    def next_poll(self) -> float:
        """隔几秒再看下一眼。"""
        return POLL_SHOWING_S if self.cards or self.pick or self.blocked else POLL_S


def title_box(cx: float, line_y: float, line_h: float, half_width: float, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """标题周围的一块（横带里的像素），左右放宽一些：刷新后名字变长也在里面。"""
    width, height = size
    x0, x1 = max(0, round(cx - half_width)), min(width, round(cx + half_width))
    y0, y1 = max(0, round(line_y - line_h * 0.3)), min(height, round(line_y + line_h * 1.3))
    return x0, y0, x1, y1


@dataclass(frozen=True)
class _Quick:
    """快的那条上次认的结果。"""

    at: float
    prints: dict[int, np.ndarray]    # 每张卡写名字那一格的缩略图
    hidden: frozenset[int]           # 被我们的小窗盖着的卡
    named: tuple[str, ...]           # 认出来的几张
    settled: bool                    # 认准了，画面没变就不用再认
    view: AugmentView


def _same(old: dict[int, np.ndarray], new: dict[int, np.ndarray]) -> bool:
    return old.keys() == new.keys() and all(float(np.abs(old[k] - new[k]).mean()) <= TITLE_CHANGE for k in new)


class AugmentWatcher:
    def __init__(
        self,
        index: Callable[[], AugmentIndex | None],
        *,
        items: Callable[[], ItemIndex | None] = lambda: None,
        find_window: Callable[[], GameWindow | None] = find_game_window,
        make_grabber: Callable[[], ScreenGrabber] = make_grabber,
        make_engine: Callable[[], OcrEngine] = create_engine,
        game_mode: Callable[[], str | None] = live_game_mode,
        clock: Callable[[], float] = time.monotonic,
        cover: Callable[[], Rect | None] = lambda: None,
    ) -> None:
        """cover 说我们自己的小窗现在盖着屏幕上哪一块（物理像素），没开着是 None。"""
        self._index = index
        self._item_index = items
        self._cover = cover
        self._find_window = find_window
        self._make_grabber = make_grabber
        self._make_engine = make_engine
        self._game_mode = game_mode
        self._clock = clock
        self._grabber: ScreenGrabber | None = None
        self._engine: OcrEngine | None = None
        self._engine_error = ""
        self._mode: str | None = None
        self._mode_at = float("-inf")
        self._gone_at: float | None = None
        self._last: AugmentView | None = None   # 正在显示的卡片
        self._last_at = float("-inf")             # 上次确认卡片还在的时间
        self._last_ocr_at = float("-inf")
        self._idle: AugmentView | None = None   # 上次没认出卡片时的结果
        self._prints: list[tuple[tuple[int, int, int, int], np.ndarray]] = []
        self._quick: _Quick | None = None         # 快的那条上次认的；正在显示的是慢的认出来的时是 None
        self._tries = 0                           # 快的看出有卡，连着几次没认全
        self._misses = 0                          # 正在显示，快的连着几次看不到卡
        self._helped: dict[int, np.ndarray] = {}  # 上次请慢的帮忙时的画面：没变就不再请
        self.ocr_count = 0                        # 慢的一共识别了几次（测试和诊断用）
        self.quick_count = 0                      # 快的一共认了几次
        self.last_lines: tuple[OcrLine, ...] = ()  # 最近一次识别读到的文字（坐标相对横带），诊断用
        self.last_band: Rect | None = None         # 最近一次识别的横带在屏幕上的位置
        self.items = ItemPanel()                  # 选装备的面板

    # ---- 准备 -----------------------------------------------------------

    def _ensure_engine(self) -> OcrEngine | None:
        if self._engine is None and not self._engine_error:
            started = time.monotonic()
            try:
                self._engine = self._make_engine()
            except OcrUnavailable as exc:
                self._engine_error = str(exc)
                logger.warning("文字识别不可用：%s", exc)
            else:
                logger.info("文字识别已加载（%.1f 秒）", time.monotonic() - started)
        return self._engine

    @property
    def engine_error(self) -> str:
        return self._engine_error

    def _ensure_grabber(self) -> ScreenGrabber:
        if self._grabber is None:
            self._grabber = self._make_grabber()
        return self._grabber

    def _is_tft(self, window: GameWindow, now: float) -> bool:
        if window.client == CLIENT_TFT:   # 云顶之弈自己的客户端
            return True
        if now - self._mode_at >= MODE_CHECK_S:
            self._mode = self._game_mode()
            self._mode_at = now
        return self._mode is None or self._mode == TFT_MODE

    # ---- 每次轮询 -------------------------------------------------------

    def poll(self) -> AugmentView:
        now = self._clock()
        window = self._find_window()
        if window is None:
            if self._gone_at is None:
                self._gone_at = now
            elif now - self._gone_at >= RELEASE_S:
                self._release()
            self._forget_all()
            self._mode_at = float("-inf")   # 下一局重新问模式
            return AugmentView(note=NOTE_NO_WINDOW)
        self._gone_at = None
        game = window.rect
        if not window.foreground:
            self._forget_all()
            return AugmentView(game=game, note=NOTE_BACKGROUND)
        if not self._is_tft(window, now):
            self._forget_all()
            return AugmentView(game=game, note=NOTE_NOT_TFT)
        if game.height < MIN_GAME_HEIGHT:
            self._forget_all()
            return AugmentView(game=game, note=NOTE_TOO_SMALL.format(height=game.height))
        index = self._index()
        if index is None or not len(index):
            return AugmentView(game=game, note=NOTE_NO_DATA)
        engine = self._ensure_engine()
        if engine is None:
            return AugmentView(game=game, note=f"文字识别不可用：{self._engine_error}")

        before = self.items.pick
        pick = self._poll_items(game, now, engine)
        if pick and pick is not before:   # 刚认出来的马上显示，海克斯那条下次再看
            return AugmentView(game=game, note=NOTE_LOOKING, pick=pick) if self._last is None else replace(self._last, pick=pick)
        view = self._poll_augments(game, now, index, engine)
        return replace(view, pick=pick) if pick else view

    def _poll_items(self, game: Rect, now: float, engine: OcrEngine) -> ItemPick:
        index = self._item_index()
        if index is None or not len(index):
            return NOTHING
        try:
            return self.items.poll(game, now, index, lambda rect: self._ensure_grabber().grab(rect),
                                   lambda image: self._read(engine, image, game.height))
        except Exception:  # noqa: BLE001 — 截图失败（比如锁屏）：看海克斯那条时会再试、写出原因
            self._close_grabber()
            self.items.forget()
            return NOTHING

    def _poll_augments(self, game: Rect, now: float, index: AugmentIndex, engine: OcrEngine) -> AugmentView:
        if self._last is not None and self._last.game != game:   # 换了窗口大小、挪了窗口
            self._forget()
        if self._last is None or self._quick is not None:        # 正在显示的不是慢的认出来的
            try:
                view = self._poll_titles(game, now, index, engine)
            except Exception:  # noqa: BLE001 — 截图失败（比如锁屏）：下面慢的那条会再试、写出原因
                self._forget()
                view = None
            if view is not None:
                return view
        return self._poll_band(game, now, index, engine)

    def _poll_titles(self, game: Rect, now: float, index: AugmentIndex, engine: OcrEngine) -> AugmentView | None:
        """快的那条：看三张卡写名字的地方。返回 None 就是要看慢的那条。"""
        strip = title_strip(game.width, game.height)
        image = self._ensure_grabber().grab(Rect(game.left + strip.left, game.top + strip.top, strip.width, strip.height))
        cover = self._cover()
        hidden = frozenset(slot for slot in SLOTS if cover is not None and overlaps(cover, title_rect(slot, game)))
        spots = [s for s in find_spots(image, strip, game.width, game.height) if s.slot not in hidden]
        old = self._quick
        if len(spots) < (1 if hidden else MIN_CARDS):
            self._tries, self._misses = 0, self._misses + 1
            if old is not None and old.view.cards and self._misses < MISSES:
                return old.view
            self._forget()       # 选完了、收起来看棋盘了
            return None
        self._misses = 0
        prints = {s.slot: thumbnail(image, slot_cell(s.slot, strip, game), THUMB) for s in spots}
        if old is not None and old.settled and old.hidden == hidden and _same(old.prints, prints) and now - old.at < REFRESH_S:
            if len(old.view.cards) < len(SLOTS) and not hidden and self._ask_for_help(prints, now):
                return self._poll_band(game, now, index, engine)     # 有一张认不出：慢的可能认得出
            return old.view

        band = title_band(game.width, game.height)
        lines = [replace(line, x=line.x + strip.left - band.left, y=line.y + strip.top - band.top)
                 for line in read_spots(image, spots, engine.read_rows)]
        self.quick_count += 1
        self.last_lines = tuple(lines)
        self.last_band = Rect(game.left + band.left, game.top + band.top, band.width, band.height)
        cards = detect_cards(lines, index, game.height)
        named = tuple(c.match.augment.id for c in cards)
        whole = len(cards) == len(SLOTS) and all(c.match.score >= SURE_SCORE for c in cards)
        settled = whole or bool(cards and old is not None and old.named == named)
        blocked = bool(hidden) and (settled or any(m.score >= SURE_SCORE for m in map(index.match, (l.text for l in lines)) if m))
        showing = settled or blocked or (old is not None and bool(old.view.cards))   # 正在换卡时，认出来的接着显示
        if showing:
            slots = missing_slots(cards, band.width, game.height) if settled and not hidden else []
            view = replace(self._view(game, self.last_band, cards, slots), blocked=blocked, note=NOTE_BLOCKED if blocked else "")
            self._last, self._last_at, self._idle, self._tries = view, now, None, 0
        else:
            view = AugmentView(game=game, note=NOTE_LOOKING)
            self._tries += 1
        self._quick = _Quick(now, prints, hidden, named, settled, view)
        if self._tries >= TRIES and self._ask_for_help(prints, now):
            return None
        return view

    def _ask_for_help(self, prints: dict[int, np.ndarray], now: float) -> bool:
        """快的认不全时，要不要马上来一次慢的：同一个画面只请一次。"""
        if now - self._last_ocr_at < HELP_GAP_S or _same(self._helped, prints):
            return False
        self._helped = prints
        self._last_ocr_at = float("-inf")
        return True

    def _poll_band(self, game: Rect, now: float, index: AugmentIndex, engine: OcrEngine) -> AugmentView:
        """慢的那条：整条横带先找字再认字。"""
        showing = self._last is not None and self._quick is None
        if not showing and now - self._last_ocr_at < IDLE_OCR_S:
            return self._idle if (self._idle and self._idle.game == game) else AugmentView(game=game, note=NOTE_LOOKING)
        band = title_band(game.width, game.height)
        rect = Rect(game.left + band.left, game.top + band.top, band.width, band.height)
        try:
            image = self._ensure_grabber().grab(rect)
        except Exception as exc:  # noqa: BLE001 — 截图失败（比如锁屏）不能让轮询停下
            self._close_grabber()
            self._forget()
            return AugmentView(game=game, note=f"截图失败：{exc}")
        if is_blank(image):
            self._forget()
            self._last_ocr_at = now   # 和没认出卡一样，过 IDLE_OCR_S 秒再截
            self._idle = AugmentView(game=game, note=NOTE_BLANK)
            return self._idle
        if showing:
            changed = self._titles_changed(image)
            if not changed and now - self._last_ocr_at < REFRESH_S:
                self._last_at = now
                return self._last
            if now - self._last_ocr_at < MIN_OCR_GAP_S:
                return self._last

        lines = self._read(engine, image, game.height)
        self._last_ocr_at = now
        self.ocr_count += 1
        cards = detect_cards(lines, index, game.height)
        if self._quick is not None and self._last is not None and len(cards) <= len(self._last.cards):
            return self._last     # 是快的请来帮忙的，也没多认出来
        self.last_lines = tuple(lines)
        self.last_band = rect
        if cards:
            slots = missing_slots(cards, band.width, game.height)
            view = self._view(game, rect, cards, slots)
            self._remember(image, cards, slots, view, now)
            return view
        if self._last is not None and now - self._last_at < HOLD_S:
            return self._last
        self._forget()
        self._idle = AugmentView(game=game, note=NOTE_LOOKING)
        return self._idle

    def _read(self, engine: OcrEngine, image: Image.Image, game_height: int) -> list[OcrLine]:
        """认字，坐标是 image 里的像素。画面小时先放大；出错时当作什么都没读到。"""
        scale = ocr_scale(game_height)
        big = image if scale == 1.0 else image.resize((round(image.width * scale), round(image.height * scale)),
                                                      Image.BICUBIC)
        try:
            return unscale_lines(engine.recognize(big), scale)
        except Exception as exc:  # noqa: BLE001
            logger.warning("文字识别出错：%s", exc)
            return []

    def _view(self, game: Rect, band: Rect, cards: list[DetectedCard], slots: list[Slot]) -> AugmentView:
        seen = tuple(
            SeenCard(c.match.augment, Rect(band.left + round(c.line.x), band.top + round(c.line.y),
                                           round(c.line.w), round(c.line.h)), c.match.score, c.match.text)
            for c in cards
        )
        missing = ()
        if slots:
            y = min(c.line.y for c in cards)
            h = max(c.line.h for c in cards)
            missing = tuple(Rect(band.left + round(s.cx - s.spacing * 0.3), band.top + round(y),
                                 round(s.spacing * 0.6), round(h)) for s in slots)
        return AugmentView(game=game, cards=seen, missing=missing)

    def _remember(self, image: Image.Image, cards: list[DetectedCard], slots: list[Slot],
                  view: AugmentView, now: float) -> None:
        size = image.size
        prints = []
        for c in cards:
            box = title_box(c.line.cx, c.line.y, c.line.h, max(c.line.w * 0.6, size[1] * 0.2), size)
            prints.append((box, thumbnail(image, box, THUMB)))
        y = min(c.line.y for c in cards)
        h = max(c.line.h for c in cards)
        for s in slots:
            box = title_box(s.cx, y, h, s.spacing * 0.35, size)
            prints.append((box, thumbnail(image, box, THUMB)))
        self._prints = prints
        self._quick = None
        self._last = view
        self._last_at = now
        self._idle = None

    def _titles_changed(self, image: Image.Image) -> bool:
        for box, before in self._prints:
            if float(np.abs(thumbnail(image, box, THUMB) - before).mean()) > TITLE_CHANGE:
                return True
        return False

    def _forget(self) -> None:
        self._last = None
        self._quick = None
        self._prints = []

    def _forget_all(self) -> None:
        self._forget()
        self.items.forget()

    # ---- 收尾 -----------------------------------------------------------

    def _close_grabber(self) -> None:
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:  # noqa: BLE001
                pass
            self._grabber = None

    def _release(self) -> None:
        """离开对局：放掉文字识别引擎和截图用的内存。下一局再加载。"""
        if self._engine is not None:
            release_engine(self._engine)
            self._engine = None
            logger.info("离开对局，放掉文字识别引擎")
        self._close_grabber()

    def close(self) -> None:
        self._forget_all()
        self._release()


@dataclass(frozen=True)
class CaptureResult:
    png: Path
    found: bool    # 找到游戏窗口了吗（没找到时存的是整个屏幕）
    blank: bool    # 截到的是不是全黑

    @property
    def summary(self) -> str:
        if not self.found:
            return "没找到云顶之弈的游戏窗口，存的是整个屏幕。"
        if self.blank:
            return "截到的游戏画面是全黑的：游戏用“全屏”时常见，请在游戏设置里改成“窗口化”再试。"
        return "截到了游戏画面。"


def _client_name(client: str) -> str:
    return "云顶之弈客户端" if client == CLIENT_TFT else "英雄联盟的游戏窗口"


def save_capture(folder: Path, watcher: AugmentWatcher | None, *,
                 find_window: Callable[[], GameWindow | None] = find_game_window,
                 grabber_factory: Callable[[], ScreenGrabber] = make_grabber,
                 diagnose: Callable[[], Diagnosis] = diagnose_windows,
                 view: AugmentView | None = None) -> CaptureResult:
    """“保存识别截图”：把现在的游戏画面存成 PNG，旁边放一个 txt，写上游戏窗口、和游戏有关的窗口、
    最近一次识别读到的文字，方便排查认不出来的情况。没找到游戏窗口时存整个屏幕（前台窗口所在的显示器）。
    截图只存在本机这个文件夹里。拿不到屏幕大小时抛 RuntimeError。"""
    window = find_window()
    diag = diagnose()
    rect = window.rect if window is not None else diag.monitor
    if rect is None:
        raise RuntimeError("没找到云顶之弈的游戏窗口，也拿不到屏幕的大小")
    grabber = grabber_factory()
    try:
        image = grabber.grab(rect)
    finally:
        grabber.close()
    result_blank = is_blank(image)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    png = folder / f"tft-{stamp}.png"
    image.save(png)
    result = CaptureResult(png, window is not None, result_blank)

    lines = [
        f"云顶之弈助手 {__version__}，{platform.platform()}",
        f"保存时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"结果：{result.summary}",
    ]
    if window is not None:
        g = window.rect
        band = title_band(g.width, g.height)
        strip = item_band(g.width, g.height)
        lines += [
            f"游戏窗口（{_client_name(window.client)}）：进程 {window.exe or '（不知道）'}，窗口类 {window.class_name!r}，"
            f"标题 {window.title!r}",
            f"游戏画面：{g.width}×{g.height}，左上角 ({g.left}, {g.top})，前台：{window.foreground}",
            f"识别的横带（相对游戏画面）：左 {band.left} 上 {band.top} 宽 {band.width} 高 {band.height}",
            f"选装备的横带（相对游戏画面）：左 {strip.left} 上 {strip.top} 宽 {strip.width} 高 {strip.height}",
        ]
    else:
        lines.append(f"游戏窗口：没找到。截的是整个屏幕：{rect.width}×{rect.height}，左上角 ({rect.left}, {rect.top})")
    lines.append(f"截图全黑：{'是' if result_blank else '否'}")
    if view is not None:
        lines.append("这时认出的卡：" + ("、".join(f"{c.augment.name}（{c.augment.tier or '无'}档，相似度 {c.score}）"
                                            for c in view.cards) or "没有") + (f"；{view.note}" if view.note else ""))
        lines.append("这时认出的装备：" + ("、".join(f"{s.item.name}（相似度 {s.score}）" for s in view.pick.items) or "没有"))
    if watcher is not None:
        if watcher.engine_error:
            lines.append("文字识别不可用：" + watcher.engine_error)
        for what, count, read in (("海克斯", watcher.ocr_count, watcher.last_lines),
                                  ("选装备", watcher.items.ocr_count, watcher.items.lines)):
            lines.append(f"{what}一共识别了 {count} 次；最近一次读到的文字（坐标相对横带）：")
            lines += [f"  {line.text!r} x={line.x:.0f} y={line.y:.0f} w={line.w:.0f} h={line.h:.0f} 分数={line.score:.2f}"
                      for line in read]
    lines.append(f"和游戏有关的窗口（{len(diag.related)} 个）：")
    lines += [f"  {info.describe()}" for info in diag.related]
    if diag.foreground is not None:
        # 和游戏无关的前台窗口只写进程和窗口类，不写标题（可能是网页、聊天的标题）
        lines.append("前台窗口：" + diag.foreground.describe(with_title=is_related(diag.foreground)))
    else:
        lines.append("前台窗口：本程序自己，或者拿不到")
    if diag.error:
        lines.append(f"窗口信息拿不到：{diag.error}")
    png.with_suffix(".txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result
