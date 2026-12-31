"""一局一页的变阵时间线（单个 HTML 文件，图标都放在里面，断网也能看）。

上面是一句话总结和四张小图（等级、金币、血量、搜牌次数），下面一回合一行：钱怎么花的、买了谁、装备怎么用的、
棋盘上换了谁、这时最像哪个阵容；三选一插在发生的那一回合前面。
"""

from __future__ import annotations

import base64
import math
from collections import Counter
from html import escape
from io import BytesIO
from typing import Callable, Iterable, Mapping, Sequence

from PIL import Image, ImageChops

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import AugmentPick, Game, ItemEvent, Round, carousel
from tft_helper.vod.unlock import errand_text

IconSource = Callable[[str, str], bytes | None]      # (种类, id) → PNG

# 海克斯图标的原图把形状放在红色通道里，游戏里按品质上色
RARITY_COLORS = {"Silver": (196, 204, 214), "Gold": (240, 190, 84), "Prismatic": (214, 150, 255)}
TOP_DAMAGE = 3               # 每回合写出伤害最高的几个
COST_COLORS = {1: "#8a8f98", 2: "#1f9d57", 3: "#2f7fd6", 4: "#b43fc4", 5: "#d99a1c"}


def clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def tinted(png: bytes, color: tuple[int, int, int]) -> bytes:
    """海克斯图标：红色通道是形状，涂成品质的颜色。读不了的图原样返回。"""
    try:
        with Image.open(BytesIO(png)) as image:
            red, _, _, alpha = image.convert("RGBA").split()
    except OSError:
        return png
    out = Image.new("RGBA", red.size, (*color, 255))
    out.putalpha(ImageChops.multiply(red, alpha))
    data = BytesIO()
    out.save(data, "PNG")
    return data.getvalue()


class _Page:
    def __init__(self, game: Game, snap: Snapshot, icon: IconSource | None, why: Mapping[str, str]) -> None:
        self.game = game
        self.snap = snap
        self.why = why
        self._icon = icon
        self._classes: dict[tuple[str, str], str | None] = {}
        self.css: list[str] = []

    # ---- 小零件 ----

    def icon(self, kind: str, ident: str, note: str = "", extra: str = "") -> str:
        """一个图标；没有图时写名字。同一张图只放一次（写成 CSS 类）。"""
        name = self.snap.name(ident)
        label = escape(f"{name}{note}", quote=True)
        key = (kind, ident)
        if key not in self._classes:
            data = self._icon(kind, ident) if self._icon else None
            if data and kind == "augments":
                rarity = self.snap.augments[ident].rarity if ident in self.snap.augments else ""
                data = tinted(data, RARITY_COLORS.get(rarity, RARITY_COLORS["Silver"]))
            self._classes[key] = None
            if data:
                name_ = f"i{len(self.css)}"
                self.css.append(f".{name_}{{background-image:url(data:image/png;base64,{base64.b64encode(data).decode()})}}")
                self._classes[key] = name_
        cls = self._classes[key]
        if cls is None:
            return f'<span class="chip {extra}" title="{label}">{escape(name)}</span>'
        return f'<span class="icon {kind} {cls} {extra}" role="img" aria-label="{label}" title="{label}"></span>'

    def unit(self, ident: str, *, note: str = "", extra: str = "", stars: int = 0, about: str = "") -> str:
        """about：星级是估的时候写“约 ”。"""
        color = COST_COLORS.get(self.snap.unit_cost(ident), COST_COLORS[5])
        star = f'<span class="stars" aria-hidden="true">{"★" * stars}</span>' if stars > 1 else ""
        if stars > 1:
            note = f"{note}，{about}{stars} 星"
        return (f'<span class="unit {extra}" style="--cost:{color}">{self.icon("champions", ident, note)}{star}'
                f'<span class="name">{escape(self.snap.short_name(ident))}</span></span>')

    # ---- 总结 ----

    def summary(self) -> str:
        game = self.game
        facts: list[str] = []
        if game.place:
            facts.append(f"最后第 {game.place} 名")
        elif game.last_rank:
            facts.append(f"录像里最后排第 {game.last_rank}")
        ups, level = [], 0
        for r in game.rounds:
            if r.level and r.level > level:
                if level:
                    ups.append(f"{r.stage} 升 {r.level} 级")
                level = r.level
        if ups:
            facts.append("，".join(ups))
        rolls = sum(r.rolls for r in game.rounds)
        if rolls:
            most = max(game.rounds, key=lambda r: r.rolls)
            facts.append(f"一共搜 {rolls} 次牌，最多的一回合是 {most.stage}（{most.rolls} 次）")
        turns = [f"{r.stage}（换上 {len(r.entered)} 个）" for r in game.rounds if r.turn]
        if turns:
            facts.append("大变阵：" + "、".join(turns))
        return "".join(f"<li>{escape(f)}</li>" for f in facts)

    def comps(self) -> str:
        """每一段最像哪个阵容。"""
        parts: list[tuple[str, str, str]] = []
        for r in self.game.rounds:
            if r.comp and (not parts or parts[-1][0] != r.comp):
                parts.append((r.comp, r.stage, r.stage))
            elif r.comp:
                parts[-1] = (r.comp, parts[-1][1], r.stage)
        out = []
        for comp_id, a, b in parts:
            comp = self.snap.comp(comp_id)
            if comp:
                when = a if a == b else f"{a} 到 {b}"
                out.append(f'<li><span class="when">{when}</span> {escape(comp.name)}（{escape(comp.tier)} 档）</li>')
        return "".join(out)

    def final(self) -> str:
        """结算页上的最后棋盘：几星、带着什么。"""
        units = "".join(
            f'<div class="worn">{self.unit(u, stars=stars)}<p>{"".join(self.icon("items", i) for i in worn)}</p></div>'
            for u, stars, worn in self.game.final_board)
        return f'<div class="board">{units}</div>' if units else ""

    # ---- 三选一 ----

    def pick(self, pick: AugmentPick) -> str:
        kind = "augments" if pick.kind == "augment" else "items"
        slots = []
        for slot in pick.offered:
            cards = []
            for k, ident in enumerate(slot):
                chosen = ident == pick.picked and k == len(slot) - 1
                state = "picked" if chosen else "gone" if k < len(slot) - 1 else ""
                tier = self.snap.tier(ident)
                tail = f'<span class="tier">{escape(tier)}</span>' if tier else ""
                mark = '<span class="tag">选了</span>' if chosen else '<span class="tag quiet">换掉</span>' if state == "gone" else ""
                cards.append(f'<span class="card {state}">{self.icon(kind, ident)}'
                             f'<span class="name">{escape(self.snap.name(ident))}</span>{tail}{mark}</span>')
            slots.append(f'<div class="slot">{"".join(cards)}</div>')
        title = "海克斯三选一" if pick.kind == "augment" else "选装备"
        seconds = f"想了 {round(pick.t1 - pick.t0)} 秒"
        unknown = "" if pick.picked else "，没看清选了哪张"
        return (f'<section class="pick"><h3>{pick.stage} {title}</h3><p class="when">{clock(pick.t0)}，{seconds}{unknown}</p>'
                f'<div class="slots">{"".join(slots)}</div></section>')

    # ---- 一回合 ----

    def items(self, events: Sequence[ItemEvent]) -> str:
        words = {"gain": "得到", "turn": "变成", "use": "用掉", "craft": "合成"}
        out = []
        for kind in ("gain", "turn", "craft", "use"):
            icons = "".join(self.icon("items", e.item, f"（{words[kind]}）") for e in events if e.kind == kind)
            if icons:
                out.append(f'<span class="group"><span class="label">{words[kind]}</span>{icons}</span>')
        return "".join(out)

    def row(self, r: Round) -> str:
        money = "" if r.gold_start is None else (
            f"{r.gold_start} 金币" if r.gold_end in (None, r.gold_start) else f"{r.gold_start} 金币，剩 {r.gold_end}")
        facts = [f"{r.level} 级" if r.level else "", money, f"搜 {r.rolls} 次" if r.rolls else "",
                 (f"{r.health} 血" + (f"，第 {r.rank}" if r.rank else "")) if r.health is not None else ""]
        board = f'<p class="missing">{"选秀，不打" if carousel(r.stage) else "这回合没看清羁绊栏"}</p>'
        if r.board:
            units = []
            for u in r.board.units:
                chance = r.board.chance.get(u, 1.0)
                doubt = chance < 0.85
                units.append(self.unit(u, stars=r.stars.get(u, 1), about="" if u in r.fought else "约 ",
                                       note=f"（{round(chance * 100)}% 把握）" if doubt else "",
                                       extra=" ".join(filter(None, ("new" if u in r.entered else "", "doubt" if doubt else "")))))
            board = f'<div class="board">{"".join(units)}</div>'
            if r.unseen:
                board += f'<p class="missing">场上有 {r.size} 个，还有 {r.unseen} 个没推出来（也可能是同一个英雄上了两个）</p>'
            if not r.board.agrees:
                board += '<p class="missing">伤害统计里看到的英雄和羁绊栏对不上，有一边可能认错了</p>'
            if r.left:
                gone = "".join(self.unit(u) for u in r.left)
                board += f'<div class="board left"><span class="label">换下</span>{gone}</div>'
            board += "".join(f'<p class="missing">{escape(errand_text(e, self.snap))}</p>'
                             for e in self.game.errands if any(r.stage == stage for _, stage in e.passing))
        bought = Counter(e.unit for e in r.bought)
        extra = []
        if bought:
            names = "、".join(self.snap.short_name(u) + (f"×{n}" if n > 1 else "") for u, n in bought.items())
            extra.append(f'<span class="group"><span class="label">买了</span>{escape(names)}</span>')
        if r.items:
            extra.append(self.items(r.items))
        if r.fought:
            extra.append('<span class="group"><span class="label">伤害最高</span>' + escape(_names(list(r.fought)[:TOP_DAMAGE], self.snap)) + "</span>")
        if r.board and r.board.emblems:
            extra.append('<span class="group"><span class="label">戴着纹章</span>'
                         + escape("、".join(self.snap.name(t) for t in r.board.emblems)) + "</span>")
        comp = self.snap.comp(r.comp) if r.comp else None
        like = f'<p class="like">像 {escape(comp.name)}，对上 {r.comp_hits} 个</p>' if comp and r.board else ""
        why = self.why.get(r.stage, "")
        tag = f'<p class="turn-tag">大变阵{escape(f"：{why}") if why else ""}</p>' if r.turn else ""
        quiet = not (r.entered or r.left or r.items or r.turn)
        return (f'<article class="round{" turn" if r.turn else ""}" data-quiet="{int(quiet)}" id="r{r.stage}">'
                f'<header><h3>{r.stage}</h3><p class="when">{clock(r.t0)}</p>'
                f'<p>{"<br>".join(escape(f) for f in facts if f)}</p></header>'
                f'<div class="body">{tag}{board}'
                f'<div class="extra">{"".join(extra)}</div>{like}</div></article>')

    def rows(self) -> str:
        out = []
        waiting = list(self.game.picks)
        for r in self.game.rounds:
            while waiting and waiting[0].t0 < r.t1:
                out.append(self.pick(waiting.pop(0)))
            out.append(self.row(r))
        return "".join(out)


# ---- 四张小图 ----------------------------------------------------------------

CHART_W, CHART_H, PAD_L, PAD_R, PAD_T, PAD_B = 460, 132, 34, 14, 10, 22


def _ticks(top: float) -> list[int]:
    """0 到比最大值稍大的整数，三四条线。"""
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100) if top <= s * 3), 100)
    return [step * i for i in range(max(1, math.ceil(top / step)) + 1)]


def chart(title: str, rounds: Sequence[Round], values: Sequence[float | None], *, form: str = "line") -> str:
    """一张小图：横轴是回合。form：line 折线，step 台阶（等级），bar 柱子。"""
    known = [v for v in values if v is not None]
    if not known:
        return ""
    ticks = _ticks(max(known))
    top = ticks[-1]
    inner = CHART_W - PAD_L - PAD_R
    slot = inner / max(1, len(rounds))

    def x(i: float) -> float:
        return round(PAD_L + (i + 0.5) * slot, 1)

    def y(v: float) -> float:
        return round(PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - v / top), 1)

    grid = "".join(f'<line x1="{PAD_L}" x2="{CHART_W - PAD_R}" y1="{y(t)}" y2="{y(t)}" class="{"axis" if t == 0 else "grid"}"/>'
                   f'<text x="{PAD_L - 6}" y="{y(t) + 4}" class="tick" text-anchor="end">{t}</text>' for t in ticks)
    stages, labels = set(), []
    for i, r in enumerate(rounds):
        if r.key[0] not in stages:
            stages.add(r.key[0])
            labels.append(f'<text x="{x(i)}" y="{CHART_H - 6}" class="tick" text-anchor="middle">{r.stage}</text>')
    marks = ""
    if form == "bar":
        width = round(min(24.0, max(2.0, slot - 2)), 1)
        for i, v in enumerate(values):
            if v:
                left, high = x(i) - width / 2, y(v)
                radius = min(4.0, width / 2, (y(0) - high))
                marks += (f'<path class="bar" d="M{left:.1f},{y(0)}V{high + radius:.1f}Q{left:.1f},{high} {left + radius:.1f},{high}'
                          f'H{left + width - radius:.1f}Q{left + width:.1f},{high} {left + width:.1f},{high + radius:.1f}V{y(0)}Z"/>')
    else:
        path, last = "", None
        for i, v in enumerate(values):
            if v is None:
                last = None
                continue
            if last is None:
                path += f"M{x(i)},{y(v)}"
            else:
                path += f"H{x(i)}V{y(v)}" if form == "step" else f"L{x(i)},{y(v)}"
            last = v
        marks = f'<path class="line" d="{path}"/>'
        end = max(i for i, v in enumerate(values) if v is not None)
        marks += f'<circle class="dot" cx="{x(end)}" cy="{y(values[end])}" r="4"/>'
    dots = " ".join("" if v is None else f"{x(i)},{y(v)}" for i, v in enumerate(values))
    return (f'<figure data-title="{escape(title, quote=True)}" data-values="{"|".join("" if v is None else str(v) for v in values)}">'
            f'<figcaption>{escape(title)}</figcaption>'
            f'<svg viewBox="0 0 {CHART_W} {CHART_H}" role="img" aria-label="{escape(title, quote=True)}，数字见下面每回合">{grid}'
            f'<line class="cross" y1="{PAD_T}" y2="{CHART_H - PAD_B}" x1="-9" x2="-9"/>{marks}{"".join(labels)}</svg></figure>'
            if dots or known else "")


# ---- 整页 --------------------------------------------------------------------

STYLE = """
:root{color-scheme:light;--page:#f6f6f4;--card:#fff;--ink:#191919;--soft:#5f5f5f;--line:#e4e3df;--accent:#257de0;--wash:#eaf2fd}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#121212;--card:#191919;--ink:#efefef;--soft:#a3a3a3;--line:#303030;--accent:#338ced;--wash:#16283b}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.55 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 16px 60px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px}h3{font-size:16px;margin:0}
p{margin:0}.sub,.when{color:var(--soft);font-size:13px}
ul.facts{margin:14px 0 0;padding-left:1.2em}ul.facts li{margin:2px 0}
details{margin-top:20px}summary{cursor:pointer;font-size:15px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:12px;position:relative;outline-offset:4px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px 6px}
figcaption{font-size:13px;color:var(--soft)}
svg{display:block;width:100%;height:auto}
.grid{stroke:var(--line)}.axis{stroke:var(--soft);stroke-opacity:.5}.tick{fill:var(--soft);font-size:11px}
.line{fill:none;stroke:var(--accent);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.dot{fill:var(--accent);stroke:var(--card);stroke-width:2}.bar{fill:var(--accent)}.cross{stroke:var(--soft)}
#tip{position:fixed;z-index:5;pointer-events:none;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:6px;
padding:6px 10px;font-size:13px;box-shadow:0 4px 14px rgb(0 0 0/.18);display:none}
#tip b{font-weight:600}#tip span{color:var(--soft)}
.controls{margin:0 0 10px}.controls label{cursor:pointer}
.round,.pick{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:0 0 8px}
.round{display:grid;grid-template-columns:148px 1fr;gap:14px}
.round header p:last-child{font-size:13px;margin-top:4px}
.turn{border-color:var(--accent)}.turn-tag{display:inline-block;background:var(--wash);border-radius:4px;padding:0 8px;font-size:12px;margin-bottom:6px}
.board{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-start}
.unit{position:relative;width:54px;text-align:center;font-size:12px;line-height:1.3}
.icon{display:inline-block;background-size:cover;background-position:center;border-radius:5px;width:26px;height:26px;vertical-align:middle}
.icon.champions{width:46px;height:46px;border:2px solid var(--cost);border-radius:7px}
.icon.augments{width:34px;height:34px;background-color:#23262d}
.unit .name{display:block;overflow-wrap:anywhere;margin-top:5px}
.stars{position:absolute;left:0;right:0;top:32px;color:#ffd257;font-size:11px;line-height:1;text-shadow:0 0 3px #000,0 0 2px #000}
.new .icon.champions{box-shadow:0 0 0 2px var(--card),0 0 0 4px var(--accent)}
.new .name::after{content:"（新）";color:var(--soft)}
.doubt .icon.champions{border-style:dashed;opacity:.75}.doubt .name::before{content:"？"}
.left{margin-top:8px;opacity:.65}.left .icon.champions{width:30px;height:30px}.left .unit{width:46px}.left .label{align-self:center}
.worn{width:64px;text-align:center;line-height:1}.worn .unit{display:block;width:64px}.worn .icon.items{width:19px;height:19px;margin:3px 1px 0}
.label{color:var(--soft);font-size:13px;margin-right:6px}
.extra{margin-top:8px;font-size:14px}.extra .group{margin-right:16px;display:inline-block}.extra .icon{margin-right:4px}
.like{margin-top:6px;font-size:13px;color:var(--soft)}.missing{color:var(--soft)}
.chip{display:inline-block;border:1px solid var(--line);border-radius:4px;padding:0 6px;font-size:12px;margin-right:4px}
.unit .chip{display:none}
.slots{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:10px;margin-top:8px}
.card{display:flex;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--line);border-radius:6px;margin-bottom:6px;font-size:14px}
.card.picked{border-color:var(--accent);background:var(--wash)}.card.gone{opacity:.55}
.tier,.tag{font-size:12px;color:var(--soft)}.tag{margin-left:auto}
body.changes .round[data-quiet="1"]{display:none}
@media (max-width:560px){.round{grid-template-columns:1fr}}
"""

SCRIPT = """
const charts=document.querySelector('.charts'),tip=document.getElementById('tip');
document.getElementById('changes').addEventListener('change',e=>document.body.classList.toggle('changes',e.target.checked));
if(charts){const figs=[...charts.querySelectorAll('figure')],n=ROUNDS.length;let at=-1;
const show=(i,px,py)=>{at=i;if(i<0||i>=n){tip.style.display='none';figs.forEach(f=>{const c=f.querySelector('.cross');c.setAttribute('x1',-9);c.setAttribute('x2',-9)});return}
const x=PAD_L+(i+.5)*(W-PAD_L-PAD_R)/n;tip.textContent='';const head=document.createElement('div');head.textContent=ROUNDS[i];tip.append(head);
figs.forEach(f=>{const c=f.querySelector('.cross');c.setAttribute('x1',x);c.setAttribute('x2',x);const v=f.dataset.values.split('|')[i];
const row=document.createElement('div'),b=document.createElement('b'),s=document.createElement('span');b.textContent=v===''?'没看清':v;s.textContent=' '+f.dataset.title;row.append(b,s);tip.append(row)});
tip.style.display='block';const r=tip.getBoundingClientRect();tip.style.left=Math.min(px+14,innerWidth-r.width-8)+'px';tip.style.top=Math.min(py+14,innerHeight-r.height-8)+'px'};
figs.forEach(f=>{const svg=f.querySelector('svg');svg.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect();
const x=(e.clientX-r.left)/r.width*W;show(Math.max(0,Math.min(n-1,Math.floor((x-PAD_L)/((W-PAD_L-PAD_R)/n)))),e.clientX,e.clientY)});svg.addEventListener('pointerleave',()=>show(-1))});
charts.addEventListener('keydown',e=>{const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(!d)return;e.preventDefault();const r=charts.getBoundingClientRect();show(Math.max(0,Math.min(n-1,at+d)),r.left+20,Math.max(8,r.top))});
charts.addEventListener('blur',()=>show(-1))}
"""


def render(game: Game, snap: Snapshot, *, title: str, icon: IconSource | None = None, note: str = "",
           points: Sequence[str] = (), doubts: Sequence[str] = (), why: Mapping[str, str] | None = None) -> str:
    """points：每个定阵点一句话；doubts：没看清、对不上的地方；why：大变阵的回合 → 换之前刚发生了什么（都来自 digest.py）。"""
    page = _Page(game, snap, icon, why or {})
    items = lambda lines: "".join(f"<li>{escape(x)}</li>" for x in lines)  # noqa: E731
    rounds = game.rounds
    charts = "".join((
        chart("等级", rounds, [r.level for r in rounds], form="step"),
        chart("回合开始时的金币", rounds, [r.gold_start for r in rounds]),
        chart("血量", rounds, [r.health for r in rounds]),
        chart("这回合搜了几次牌", rounds, [r.rolls for r in rounds], form="bar"),
    ))
    rows, facts, comps, final = page.rows(), page.summary(), page.comps(), page.final()
    augments = "".join(page.icon("augments", a) + f" {escape(snap.name(a))}　" for a in game.augments)
    fights, seen = sum(not carousel(r.stage) for r in rounds), sum(r.board is not None for r in rounds)
    script = (SCRIPT.replace("ROUNDS", str([r.stage for r in rounds]), 1).replace("ROUNDS", str([r.stage for r in rounds]))
              .replace("PAD_L", str(PAD_L)).replace("PAD_R", str(PAD_R)).replace("W-", f"{CHART_W}-").replace("*W;", f"*{CHART_W};"))
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}{''.join(page.css)}</style></head><body><main>"
        f"<h1>{escape(title)}</h1>"
        f'<p class="sub">{clock(game.t0)} 到 {clock(game.t1)}，{rounds[0].stage} 到 {rounds[-1].stage}，'
        f"要打的 {fights} 回合里 {seen} 回合推出了棋盘。{escape(note)}</p>"
        f'<ul class="facts">{facts}</ul>'
        + (f"<h2>海克斯</h2><p>{augments}</p>" if augments else "")
        + (f"<h2>最后的棋盘</h2>{final}" if final else "")
        + (f'<h2>前后像哪些阵容</h2><ul class="facts">{comps}</ul>' if comps else "")
        + (f'<h2>定阵点：回合开始时手里有什么，选路会怎么选</h2><ul class="facts">{items(points)}</ul>' if points else "")
        + (f'<details><summary>没看清、对不上的地方</summary><ul class="facts">{items(doubts)}</ul></details>'
           if doubts else "")
        + (f'<h2>走势</h2><div class="charts" tabindex="0" aria-label="四张走势图，左右方向键看每回合">{charts}</div>' if charts else "")
        + '<h2>每回合</h2><p class="controls"><label><input type="checkbox" id="changes"> 只看有变化的回合（换人或动装备）</label></p>'
        f'{rows}<p class="sub">打完时在伤害统计里看到头像的英雄是直接认的，没看到的按羁绊栏的数字、人数和买过的牌推；虚线框带问号的把握不到 85%。'
        "星级也是看到的才准，没看到的回合按以前看到的和买过几张估计。阵容名字和档位来自 MetaTFT。</p>"
        f'</main><div id="tip" role="status"></div><script>{script}</script></body></html>'
    )


def _names(ids: Iterable[str], snap: Snapshot) -> str:
    return "、".join(snap.short_name(i) for i in ids)


def text(game: Game, snap: Snapshot) -> str:
    """命令行里看的简短版：一回合一行，只写有变化的。"""
    lines = []
    for r in game.rounds:
        bits = [f"{r.level or '?'}级", f"{'?' if r.gold_start is None else r.gold_start}金"]
        if r.rolls:
            bits.append(f"搜{r.rolls}")
        if r.health is not None:
            bits.append(f"{r.health}血")
        if r.entered:
            bits.append("上 " + _names(r.entered, snap))
        if r.left:
            bits.append("下 " + _names(r.left, snap))
        if r.items:
            words = {"gain": "+", "turn": "变成", "use": "-", "craft": "合"}
            bits.append("装备 " + " ".join(words[e.kind] + snap.name(e.item) for e in r.items))
        if r.board is None:
            bits.append("选秀" if carousel(r.stage) else "没看清棋盘")
        elif not r.board.sure:
            bits.append("不确定 " + _names(r.board.doubtful(), snap))
        if r.unseen:
            bits.append(f"还有 {r.unseen} 个没推出来")
        if r.board and not r.board.agrees:
            bits.append("伤害统计和羁绊栏对不上")
        lines.append(f"{clock(r.t0):>7}  {r.stage}  " + "  ".join(bits) + ("  ← 大变阵" if r.turn else ""))
        for p in game.picks:
            if p.stage == r.stage:
                lines.append(f"{clock(p.t0):>7}       {'海克斯' if p.kind == 'augment' else '选装备'}：" + " / ".join(snap.name(i) for i in p.last)
                             + (f"，选了 {snap.name(p.picked)}" if p.picked else "，没看清选了哪张"))
    if game.place:
        lines.append(f"{clock(game.t1):>7}  最后第 {game.place} 名")
    return "\n".join(lines)
