"""命令行查询工具 tools/mtft.py：输出紧凑、能按名字找、缓存。"""

from __future__ import annotations

import json

import httpx
import pytest

from tft_helper.kit import cli
from tft_helper.kit.cache import CachingClient
from tft_fake import fake  # noqa: F401  （fixture）


@pytest.fixture
def run(fake, tmp_path, monkeypatch, capsys):
    def factory(*args, fresh=False, **kwargs):
        return CachingClient(transport=httpx.MockTransport(fake.handler), fresh=fresh, directory=tmp_path, **kwargs)

    monkeypatch.setattr(cli, "CachingClient", factory)

    def _run(*argv: str) -> tuple[int, str, str]:
        code = cli.main(list(argv))
        out, err = capsys.readouterr()
        return code, out, err

    return _run


def test_comps_table(run):
    code, out, _ = run("comps")
    assert code == 0
    assert "MetaTFT Set 19 19.2b" in out
    assert "古典乐 锤石 [431004]" in out
    assert "心之钢 凯隐" not in out          # 冷门阵容默认不列
    assert "另有 1 个" in out
    line = next(row for row in out.splitlines() if "[431000]" in row)
    assert "艾希2★" in line and "6级D" in line


def test_comps_query_and_all(run):
    _, out, _ = run("comps", "-q", "凯隐", "--all")
    assert "心之钢 凯隐" in out and "古典乐 锤石" not in out


def test_comp_detail(run):
    code, out, _ = run("comp", "锤石", "--detail")
    assert code == 0
    assert "【古典乐 锤石】[431004] S" in out
    assert "烬: 无尽之刃 + 最后的轻语 + 舞者纹章" in out
    assert "升级节奏：5级 2-5  6级 3-2" in out
    assert "推荐海克斯：远征(S)" in out
    assert "8级 19.3（最多）" in out and "9级 13.4" in out
    assert "阵容代码：02432" in out and "TFTSet19" in out
    assert "要解锁：锤石 —— 敌人因【古典乐】" in out
    assert "锤石4🔒" in out
    assert "第1排（最前）：内瑟斯@3、锤石@4" in out
    assert "第4排（最后）：卢锡安@1、梅尔@5、史密奇@6、烬@7" in out
    assert "win 45%" in out                       # 前期过渡的回合胜率
    assert "装备优先级" in out and "1. 石像鬼石板甲（锁子甲+负极斗篷） 108%" in out and "锤石 89%" in out
    assert "锤石：带满 3 件 95%" in out and "常带：石像鬼石板甲 96%" in out
    assert "整套：冕卫 + 石像鬼石板甲 + 振奋盔甲  出场 28.5%" in out


def test_rank_option(run, fake):
    code, out, _ = run("comps", "--rank", "大师+")
    assert code == 0 and "大师以上" in out
    stats = [r for r in fake.requests if r.url.path.endswith("comps_stats")]
    assert stats[-1].url.params["rank"] == "CHALLENGER,GRANDMASTER,MASTER"

def test_bad_rank_is_a_usage_error(run, capsys):
    with pytest.raises(SystemExit) as exc:
        run("comps", "--rank", "钻石二")
    assert exc.value.code == 2
    assert "不认识的段位“钻石二”" in capsys.readouterr().err


def test_comp_json(run):
    _, out, _ = run("comp", "431000", "--json")
    data = json.loads(out)
    assert data["comp"]["name"] == "主宰 艾希" and data["detail"] is None


def test_unit_item_aug(run):
    _, out, _ = run("unit", "锤石")
    assert "【锤石】4 费" in out and "古典乐 锤石" in out
    assert "要先解锁才会出现在商店：敌人因【古典乐】" in out
    _, out, _ = run("item", "无尽之刃")
    assert "合成：暴风大剑 + 拳套" in out
    _, out, _ = run("item", "暴风大剑")
    assert "能合成：" in out and "无尽之刃(+拳套)" in out
    _, out, _ = run("aug", "闪若金鳞")
    assert "强度榜 S" in out and "花式射手 德莱文(S)" in out
    assert "分类：装备/经济：优质装备 持续经济" in out


def test_augs_by_kind(run, capsys):
    _, out, _ = run("augs", "--kind")
    assert "【经济：大量经济 要连败 持续经济 给刷新】1 个：存心失利(金S)" in out and "没有分类" not in out
    _, out, _ = run("augs", "--kind", "装备", "纹章", "--json")
    assert json.loads(out) == {"装备：大量装备 纹章": ["羁绊树(彩S)"]}
    _, out, _ = run("augs", "--kind", "经济", "--rarity", "银", "-q", "刷新")
    assert "D个痛快！(银A)" in out and "存心失利" not in out
    with pytest.raises(SystemExit):
        run("augs", "--kind", "没有这种")
    assert "没有这种" in capsys.readouterr().err


def test_items_table(run, fake):
    _, out, _ = run("items", "--kind", "神器")
    lines = out.splitlines()
    first = next(line for line in lines if line.startswith("S "))
    assert "神器 巨型九头蛇" in first and "3.84" in first
    assert lines[-1].startswith("D ") and "卢登的激荡" in lines[-1] and "成装" not in lines[-1]
    _, out, _ = run("items", "--tier", "S", "-q", "正义", "--json")
    rows = json.loads(out)
    assert [(r["name"], r["kind"], r["tier"]) for r in rows] == [("光明版正义之手", "radiant", "S")]
    run("items", "--rank", "王者")
    asked = [r for r in fake.requests if r.url.path.endswith("items_matches")]
    assert asked[-1].url.params["rank"] == "CHALLENGER"


def test_item_shows_rating_and_fitting_champions(run, fake):
    _, out, _ = run("item", "巨型九头蛇")
    assert "【巨型九头蛇】神器 · 评级 S" in out
    assert "卡莎 S（-1.50，33%）、艾希 S（" in out
    # 没下载到适配英雄时，别的照样显示
    code, out, err = run("item", "无尽之刃")
    assert code == 0 and "评级 A" in out and "适配英雄（" not in out and "没下载到" in err


def test_craft(run):
    _, out, _ = run("craft", "暴风大剑", "拳套", "拳套")
    assert "无尽之刃（暴风大剑+拳套）" in out and "窃贼手套" in out
    assert "推荐 S" in out and "现在合：无尽之刃" in out and "（主 C）" in out
    # 已经合好的装备、指定阵容
    _, out, _ = run("craft", "暴风大剑,拳套", "--built", "莫雷洛秘典", "狂徒铠甲", "--comp", "431004")
    assert "已经合好：莫雷洛秘典×1、狂徒铠甲×1" in out
    assert "指定阵容 S 古典乐 锤石" in out and "已经有：莫雷洛秘典 → 弗拉基米尔" in out
    assert "用不上：狂徒铠甲（过渡装·肉装" in out
    # 只合得出通用装备
    _, out, _ = run("craft", "锁子甲", "负极斗篷")
    assert "还看不出该玩什么" in out and "石像鬼石板甲（肉装）" in out
    code, _, err = run("craft", "暴风大剑", "--built", "拳套")
    assert code == 1 and "是散件" in err


def test_ambiguous_name_lists_candidates(run):
    code, _, err = run("item", "纹章")
    assert code == 1 and "对上多个" in err


def test_raw_shows_structure_then_pick(run):
    _, out, _ = run("raw", "comps_data")
    assert "results" in out
    _, out, _ = run("raw", "comps_data", "--pick", "results.data.tft_set")
    assert out.strip() == '"TFTSet19"'


def test_cache_avoids_second_download(run, fake):
    run("comps")
    first = len(fake.requests)
    run("comps")
    assert len(fake.requests) == first
    run("comps", "--fresh")
    assert len(fake.requests) > first
