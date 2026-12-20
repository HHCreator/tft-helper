# MetaTFT 数据查询工具（mtft）

给开发者和 Claude 线程查云顶之弈（TFT）的 MetaTFT 数据用，和大乱斗的 [kit](ARAMKIT-KIT.md) 一个思路：把几 MB 的原始 JSON
（阵容 300 KB、名字说明 1.3 MB、一个阵容的详情 300 KB）整理成几十行的紧凑表格（或 JSON）。云顶之弈助手（`src/tft_helper`）本身不用它。

```
$ python tools/mtft.py comps --top 3
MetaTFT Set 19 19.2b（排位，白金以上，近 3 天，4,225,408 个阵容样本）
#  T  avg top4  win pick 节奏 名字 | 最终阵容
1  S 4.17 55.8 15.8  7.3 速8   古典乐 锤石 [431004] | 锤石4 烬4 弗拉基米尔5 梅尔4 史密奇7 加里奥3 奎桑提3 内瑟斯2 卢锡安2
2  S 4.17 57.9  9.4  3.2 6级D  主宰 艾希 [431000] | 艾希2★ 安妮2★ 璐璐2★ 塔里克1★ 扎克4 约里克4 辛德拉3 吉格斯1★
3  S 4.20 56.3 13.4  5.0 6级D  非主流 奇亚娜 [431010] | 奇亚娜2★ 伊芙琳3★ 古拉加斯2★ 艾克3★ 格雷福斯4 奎桑提3 凯南1
```

## 在哪里运行

只需要 Python 3.11+ 和 `httpx`，不用安装本项目。

**云端线程**：默认环境从 2026-12-20 起允许访问 `api-hc.metatft.com`、`data.metatft.com`、`cdn.metatft.com`。

```bash
pip install httpx
python3 tools/mtft.py comps
```

**Hao 的电脑**（Windows）：`py tools\mtft.py comps`，或装过 `pip install -e .` 后 `py -m tft_helper kit comps`。

**连不上时**（云端被代理拒绝，返回 403）：先用 `get_environment` 看默认环境的白名单里还有没有上面三个地址。
不行的话，在 Hao 电脑上的内置浏览器里打开 `https://www.metatft.com/comps`，用页面里的 JavaScript `fetch` 下面的接口
（网页自己就在调，跨域没问题），只把算好的小结果返回，不要把整份 JSON 读进对话。

下载会缓存：名字说明 12 小时，其余 30 分钟（`TFT_KIT_CACHE` 改位置，默认 Linux `~/.cache/tft-helper/kit`、
Windows `%LOCALAPPDATA%\tft-helper\kit-cache`）。加 `--fresh` 重新下载。

## 命令

名字可以写中文、英文 id 的一部分（`thresh`）或中文的一部分（`金铲`）；对上多个时会列出候选让你写清楚。

| 命令 | 内容 |
| --- | --- |
| `comps [--top 10] [--tier SA] [--all]` | 阵容榜：档位、平均名次、前四率、吃鸡率、选取率、升级节奏、最终阵容（数字=费用，★=常追三星）。`--all` 包括选取率 < 0.2% 的冷门阵容 |
| `comps -q 锤石 烬` | 含这些英雄 / 羁绊的阵容，命中多的在前 |
| `comp 锤石` / `comp 431004` / `comp #2` | 一个阵容：数据、升级节奏说明、阵容、羁绊（数字=这一档要几个人）、主 C 出装、常出装备、推荐海克斯 |
| `comp 锤石 --detail` | 再下载详情：每级在哪个阶段升、最后停在几级、前期过渡、各等级成型阵容、每人最常见的两套出装、三星率 |
| `unit 烬` | 英雄：费用、羁绊、定位、上场平均名次、常出装备、出现在哪些阵容 |
| `item 无尽之刃` / `item 暴风大剑` | 装备：合成、说明、平均名次、谁带、哪些阵容要；散件列出能合成什么 |
| `craft 暴风大剑 拳套 拳套` | 这些散件能合成什么、适合哪些阵容（小窗“装备”页同样的算法） |
| `augs [--tier S] [--rarity 金] [-q 金币]` | 海克斯强度榜（MetaTFT 人工整理） |
| `aug 闪若金鳞` | 海克斯：品质、档位、说明、推荐它的阵容 |
| `find 纹章 [--type item]` | 按名字找 id |
| `raw <接口> [--pick a.b.0] [--full]` | 原始接口；默认只列结构和每个键的大小，`--pick` 往下走 |

通用参数：`--json` 输出 JSON，`--top N`，`--lang en_us` 英文名字，`--fresh`。

## 数据接口

都是 www.metatft.com/comps 网页自己用的接口（2026-12-20 在网页的网络请求里确认），不是公开 API。请求带
`Origin: https://www.metatft.com`。`raw` 命令的接口名在括号里。

| 接口 | 内容 |
| --- | --- |
| `api-hc.metatft.com/tft-comps-api/comps_data?queue=1100`（`comps_data`） | `results.data`：`tft_set`（TFTSet19）、`cluster_id`（这一版聚类的编号，如 431）、`cluster_details`（阵容 id → `units_string` 最终阵容、`traits_string` 羁绊和档位 `DA_Jazz19_2`、`name` 名字（羁绊+英雄，网页上的“Classical Thresh”）、`stars` 常追三星、`builds` 主 C 出装、`top_itemNames`、`levelling`） |
| `.../comps_stats?queue=1100&patch=current&days=3&rank=…&permit_filter_adjustment=true`（`comps_stats`） | 每个阵容的名次分布 `places`：前 8 个是第 1~8 名的盘数，第 9 个是总数；`cluster: ""` 那行的 `places[0]` 是全部样本数。平均名次、前四率、吃鸡率、选取率都从这里算（网页上的 Pick Rate 0.58 = 选取率 7.3% × 8 人） |
| `.../comp_augment_tiers?cluster_id=431`（`comp_augment_tiers`） | 每个阵容推荐的海克斯（S/A），MetaTFT 人工整理，不是每个阵容都有 |
| `.../comp_details?comp=431004&cluster_id=431`（`comp_details`） | 单个阵容约 300 KB：`levels` 每级在哪个阶段升、`final_levels`、`early_options`（4~7 级过渡阵容）、`options`（各等级成型阵容）、`builds`、`unit_stats`（星级分布）、`positioning`（站位）、`counters`、`itemNames` 等 |
| `.../unit_items_processed`（`unit_items`） | `units`：每个英雄的平均名次、选取率、常出装备；`itemNames`：每件装备的平均名次和最常带它的英雄 |
| `api-hc.metatft.com/tft-stat-api/augments_tiers`（`augment_tiers`） | 海克斯强度榜 `content.content.tierList`（label + id 列表）。原始数据里还有整理者的账号信息，程序不保留 |
| `.../tft-stat-api/patch`（`patch`） | 当前版本 `19.2` + `b` |
| `data.metatft.com/lookups/TFTSet19_latest_zh_cn.json`（`lookup`） | 英雄（费用、羁绊、定位）、羁绊（各档人数 `effects[].minUnits`）、装备（`composition` 合成用的散件）、海克斯（品质 `rarity`、说明）的中文名字。说明里的数值是 `<TFTCurveTable row="…"/>`，按同一条目的 `curveValues` 换成数字（`tft_helper/data/text.py`）。也有 `en_us` |

id 都是 MetaTFT 的 apiName：英雄 `DA_Thresh19`，羁绊 `DA_Virtuosos19`，装备 `DA_InfinityEdge`，散件 `DA_Component_BFSword`，海克斯 `DA_Expedition`。
换赛季时 `tft_set`、`cluster_id` 和 id 的写法都会变，程序都是从 `comps_data` 读出来的，不写死。

网页上能切换的筛选（分段、天数、版本、匹配/排位）对应 `comps_stats` 的 `rank`、`days`、`patch` 和 `queue`（1100 排位，1090 匹配，1130 狂暴，1160 双人）；
`MetaTftClient(ranks=…, days=…, queue=…)` 可以改。
