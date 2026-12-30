# MetaTFT 数据查询工具（mtft）

给开发者和 Claude 线程查云顶之弈（TFT）的 MetaTFT 数据用，和海克斯大乱斗助手的 [kit](https://github.com/HHCreator/aram-hextech-helper/blob/main/docs/ARAMKIT-KIT.md) 一个思路：把几 MB 的原始 JSON
（阵容 300 KB、名字说明 1.3 MB、一个阵容的详情 300 KB）整理成几十行的紧凑表格（或 JSON）。云顶之弈助手（`src/tft_helper`）本身不用它。

```
$ python tools/mtft.py comps --top 3
MetaTFT Set 19 19.2b（排位，铂金以上，近 3 天，4,346,960 个阵容样本）
#  T  avg top4  win pick 节奏 名字 | 最终阵容
1  S 4.17 55.8 15.8  7.3 速8   古典乐 锤石 [431004] | 锤石4🔒 烬4 弗拉基米尔5🔒 梅尔4 史密奇7🔒 加里奥3 奎桑提3 内瑟斯2 卢锡安2
2  S 4.17 58.0  9.4  3.2 6级D  主宰 艾希 [431000] | 艾希2★🔒 安妮2★ 璐璐2★🔒 塔里克1★ 扎克4🔒 约里克4 辛德拉3 吉格斯1★
3  S 4.20 56.3 13.4  5.0 6级D  非主流 奇亚娜 [431010] | 奇亚娜2★ 伊芙琳3★🔒 古拉加斯2★ 艾克3★ 格雷福斯4 奎桑提3 凯南1
```

## 在哪里运行

只需要 Python 3.11+ 和 `httpx`，不用安装本项目。

**云端线程**：默认环境从 2026-12-20 起允许访问 `api-hc.metatft.com`、`data.metatft.com`、`cdn.metatft.com`，
从 2026-12-22 起也允许 `check` 要用的 `tactics.tools`、`api.tft.tools`、`tftacademy.com`（`pair` 要用的 `d3.tft.tools` 2026-12-30 试过也连得上）。

```bash
pip install httpx
python3 tools/mtft.py comps
```

**Hao 的电脑**（Windows）：`py tools\mtft.py comps`，或装过 `pip install -e .` 后 `py -m tft_helper kit comps`。

**连不上时**（云端被代理拒绝，返回 403）：先用 `get_environment` 看默认环境的白名单里还有没有上面这些地址。
不行的话，在 Hao 电脑上的内置浏览器里打开 `https://www.metatft.com/comps`，用页面里的 JavaScript `fetch` 下面的接口
（网页自己就在调，跨域没问题），只把算好的小结果返回，不要把整份 JSON 读进对话。

下载会缓存：名字说明 12 小时，别的网站 6 小时，其余 30 分钟（`TFT_KIT_CACHE` 改位置，默认 Linux `~/.cache/tft-helper/kit`、
Windows `%LOCALAPPDATA%\tft-helper\kit-cache`）。加 `--fresh` 重新下载。

## 命令

名字可以写中文、英文 id 的一部分（`thresh`）或中文的一部分（`金铲`）；对上多个时会列出候选让你写清楚。

| 命令 | 内容 |
| --- | --- |
| `comps [--top 10] [--tier SA] [--all]` | 阵容榜：档位、平均名次、前四率、吃鸡率、选取率、升级节奏、最终阵容（数字=费用，★=常追三星，🔒=要先解锁）。`--all` 包括选取率 < 0.2% 的冷门阵容 |
| `comps -q 锤石 烬` | 含这些英雄 / 羁绊的阵容，命中多的在前 |
| `comp 锤石` / `comp 431004` / `comp #2` | 一个阵容：数据、升级节奏说明、阵容、羁绊（数字=这一档要几个人）、**阵容代码**、要解锁的英雄和条件、主 C 出装、常出装备、推荐海克斯 |
| `comp 锤石 --detail` | 再下载详情：每级在哪个阶段升、**每级平均搜牌次数**、最后停在几级、前期过渡（带回合胜率）、各等级成型阵容（每级前三套，带阵容代码）、**站位**（每排谁站第几格）、**装备优先级**（出场率 = 平均每局几件、谁在带）、**优先给谁带装备**（带满 3 件的比例、常带的装备、整套出装的出场率和平均名次）、三星率 |
| `unit 烬` | 英雄：费用、羁绊、定位、要不要解锁（条件）、上场平均名次、常出装备、出现在哪些阵容 |
| `item 无尽之刃` / `item 暴风大剑` | 装备：**评级**、**适配英雄**（档位、带上它平均名次变多少、这件装备有多少在他身上）、合成、说明、谁带、哪些阵容要；散件列出能合成什么 |
| `items [--kind 神器] [--tier S] [-q 光明]` | 装备榜：成装、神器、光明装备、纹章的评级、平均名次、出场率、谁常带。档位和网页一样（算法见 `tft_helper/data/ratings.py`） |
| `craft 暴风大剑 拳套 拳套 [--built 莫雷洛秘典 狂徒铠甲] [--comp 锤石]` | 这些散件（和已经合好的装备）能合成什么、推荐哪些阵容，每个阵容现在合什么、哪些散件留着、剩下的合什么过渡装；`--comp` 再看指定阵容（小窗“装备”页同样的算法，见 [TFT-HELPER.md](TFT-HELPER.md#装备页怎么推荐阵容)） |
| `augs [--tier S] [--rarity 金] [-q 金币]` | 海克斯强度榜（MetaTFT 人工整理） |
| `augs --kind [经济 延迟经济]` | 按分类列海克斯：装备 / 经济 / 战力 / 特殊和细标注（怎么来的见 [TFT-HELPER.md](TFT-HELPER.md#海克斯分类)），没上榜的也算；`aug` 也会写分类 |
| `aug 闪若金鳞` | 海克斯：品质、档位、说明、推荐它的阵容 |
| `check [--all] [--top 20]` / `check 锤石` | 和 tactics.tools、TFT Academy 互相核对：总表，或者一个阵容的详细对照，见下面“和别的网站核对” |
| `pair 巴德` / `pair 巴德 迅击鼓手3 [--sort gain]` | 棋子搭配：一个英雄和谁一起上、开什么羁绊、带什么装备（神器、光明装备、纹章分开列）名次最好；写 2 到 3 个就是都满足时还有谁。见下面“棋子搭配” |
| `smeech` / `smeech 锤石 [--have 佛耶戈] [--emblem 主宰]` | 史密奇路线：哪些阵容上他好、9 级时最少临时换谁能凑够羁绊解锁他。见下面“史密奇路线” |
| `route 无尽 --on 内瑟斯 莎弥拉 --have 德莱文=3 --aug 化痛苦为激情 --round 3-5` | 选路（开发者功能）：手里的英雄、装备、海克斯最指着哪三条路，这个等级先上谁过渡。`--rival 德莱文=1` 几家在抢，`--old` 原来的算法，`--cards` 路线卡，`--odds` 概率表，`--check` 和实测对一遍，见 [ROUTES.md](ROUTES.md) |
| `find 纹章 [--type item]` | 按名字找 id |
| `raw <接口> [--pick a.b.0] [--full]` | 原始接口；默认只列结构和每个键的大小，`--pick` 往下走 |

通用参数：`--json` 输出 JSON，`--top N`，`--lang en_us` 英文名字，`--fresh`，
`--rank` 段位（默认 `铂金+`，和网页默认一样；也可以写 `钻石+`、`大师以上`、`全部`、`王者,宗师`、`MASTER,GRANDMASTER`）。
段位只影响阵容统计（平均名次、前四、选取率、档位）和装备评级、适配英雄，见下面“段位”。

## 和别的网站核对

`check` 把 MetaTFT 的阵容和另外两个网站的对起来，看哪些阵容大家都说好，哪些只有一家说好：

- **[tactics.tools](https://tactics.tools/team-compositions)**：另一家自动统计，和 MetaTFT 一个类型，也有平均名次、选取率，能选段位；
- **[TFT Academy](https://tftacademy.com/tierlist/comps)**：高手（Dishsoap、Frodan 等）人工排的档，每个阵容有一篇攻略。

```
$ python tools/mtft.py check
#  综合  MetaTFT      tactics      差     攻略 名字 | 看法
1  S4.18 S4.22  5.2%  S4.13  4.6%  -0.08  S   非主流 奇亚娜 [431010]（Renegade Reroll） | 都看好
6  A4.31 S4.18  7.3%  A4.45  5.9%  +0.27! B   古典乐 锤石 [431004]（Jazz Jhin） | 数据好，攻略只排 B；两家数据差 0.27，MetaTFT 给得好
```

- **综合**：两家平均名次的平均，按它排序。字母是按同一把尺子（MetaTFT 的分档界线）换算的档；tactics.tools 没有这个阵容时只用 MetaTFT 的。
- **差**：tactics.tools 减 MetaTFT。差 0.2 以上、而且不是样本少造成的（超过两倍误差）才标 `!`。
- **攻略**：TFT Academy 的档。X = 要有特定的海克斯或装备才玩；`*` = 没排进网页榜单、只能直接打开的变体。这个榜的 S、A 档给得比较少。
- 表后面列出别的网站有、MetaTFT 没有单独列的，和只有 MetaTFT 有、没法核对的。
- `--rank 大师+` 时两家都换成大师以上。tactics.tools 只有铂金以上、翡翠以上、钻石以上、大师以上，别的写法用最接近的，会写明。

**为什么两家数据会差**：分阵容的办法不一样。MetaTFT 把每一局都归到最像的阵容里（选取率加起来约 100%），tactics.tools 有
大约 28% 的局不归类，所以同一个阵容，没成型就出局的、换掉几个人冲 10 级的算不算进来，平均名次就不同。
`check 锤石` 会列出停在每一级时两家的平均名次：2026-12-22 古典乐 锤石 总的差 0.27，停在 8、9、10 级时却都只差 0.03 左右，
说明同样发展到这一步时强度没有争议，差在 MetaTFT 这一组里升到 10 级的局更多（13% 对 8%）。

### 怎么认出是同一个阵容

三家名字不一样（古典乐 锤石 = Jazz Jhin），英雄 id 是同一套（个别大小写不同），所以按共同英雄对（`tft_helper/kit/check.py`）：

- 相似度 = 共同英雄 ÷ 两边全部英雄，带装备的主力算 2~3 份。0.7 以上算同一个。2026-12-22 用 19.2b 的真实数据逐个看过：
  0.7 以上的都对，0.6~0.67 的有对有错。
- MetaTFT 和 tactics.tools 一对一，像的先配；一样像时选取率接近的先配（心之钢 厄斐琉斯 选取率 6%、心之钢 瑟提 0.2%，英雄几乎一样，
  tactics.tools 5% 的那一组归前者）。选取率不到 0.2% 的组不用。tactics.tools 的大组里有子组时用子组。
- 攻略可以几篇对一个阵容。主角英雄正好在 MetaTFT 的名字里的优先。

### 能用哪些网站

条款和 robots.txt 2026-12-22 看过，tactics.tools、MetaTFT 的 Explorer 和 DataTFT 是 2026-12-30 看的；再加网站前先看这两样。

| 网站 | 有什么 | 能不能用 |
| --- | --- | --- |
| tactics.tools | 阵容统计，Explorer（棋子、羁绊、装备的搭配） | 条款没有提自动抓取，robots.txt 不限制。Explorer 免费的是最多 3 个条件；按等级、人数筛的高级版要赞助才有，不去试那些接口 |
| TFT Academy | 高手排的档、攻略 | 条款没有提自动抓取；robots.txt 不让碰 `/dashboard/`、`/_app/`、`/tools/tierlist_maker/`，用的 `/api/tierlist/comps` 不在里面。攻略原文有版权，只留档位、阵容、装备和链接 |
| TFTable（tftable.cc） | 阵容、攻略 | **不能用**：条款第 4 条不许未经许可用自动工具取数据，要先写信征得同意 |
| DataTFT（datatft.com） | 神器、纹章评级，史密奇阵容推荐 | **不用**：接口要带网站自己算的签名才给数据，不去仿造。神器、纹章配谁用 `pair`，史密奇用 `smeech` |
| Little Buddy Bot | 商店概率、掉落表、升级和伤害表 | 没有阵容强弱，核对用不上 |

请求里不带 MetaTFT 的来源，也不带用户和项目的信息；一份数据缓存 6 小时。tactics.tools 的原始数据里有上榜玩家的名字，不存。

### 接口

都是两个网站的网页自己在用的，不是公开 API（2026-12-22 在网页里确认）。

| 接口 | 内容 |
| --- | --- |
| `tactics.tools/units/all`（铂金以上；`/plat` 翡翠、没有后缀是钻石、`/top` 大师） | 网页的 `__NEXT_DATA__`：`aperture.patch._0` 当前版本的编号（19.2b 是 16251），`statsData` 每个英雄、每档羁绊（`id__第几档`）一共多少局、平均名次；网页标题里有 `Patch 19.2b` |
| `d3.tft.tools/explorer-data/<版本编号>/<段位>/<条件>/<条件>` | Explorer，最多 3 个条件：`u-DA_Bard19-0`（有巴德，最后是几星，0 不管），`t-DA_Swiftstriker19-2`（迅击鼓手正好第二档），`i-<装备>-<英雄>-<星级>`。`base` 一共多少局（`place` 是名次之和），`units`、`traits`、`items`（`[谁带, 装备, 局数和名次]`，只有条件里的英雄）。`units` 里自己那一行是场上有两个自己 |
| `api.tft.tools/team-compositions/<段位>/<版本编号>` | 段位：3 铂金以上、2 翡翠以上、1 钻石以上（网页默认）、0 大师以上（4 是宗师以上，但给的就是大师以上的数据）。`groups[].full` 或 `groups[].children[]` 是一个阵容：`count`、`place` 平均名次、`top4`、`win`、`comps[0].units` 最常见的棋盘、`carryUnits` 每人平均带几件装备、`units` 每个英雄每个星级的局数、`levels` `[等级, 局数, 名次之和]`、`unitItems` 谁带什么。选取率 = `count` ÷ 最外层的 `count` |
| `tftacademy.com/api/tierlist/comps?set=19` | `guides[]`：`tier`、`title`、`metaTitle`、`compSlug`（网页地址的最后一段）、`style`、`finalComp`（英雄、装备、站位）、`mainChampion`、`updated`。`isPublic` 是 false 的跳过，`displayIndex` ≥ 1000 的没排进网页榜单 |

tactics.tools 的取数在 `data/tactics.py`，小窗的阵容页也用（对照平均名次、主 C 的搭配）。`kit/check.py`、`kit/sites.py`（TFT Academy）
不打包进 `TftHelper.exe`（`packaging/TftHelper.spec` 的 `excludes`，exe 自检会确认）。

## 棋子搭配

`pair` 看两个棋子合不合、一个棋子配哪档羁绊、带哪件装备，两份数据并排：

- **全部**：[tactics.tools 的 Explorer](https://tactics.tools/explorer)，所有打完时的棋盘，局数最多；
- **5 到 7 级**：MetaTFT 的 Explorer 里最后停在 5 到 7 级的，更像过渡时的棋盘。这些人多半打得不好，平均名次本来就在 6 名多，只能和自己比。

```
$ python tools/mtft.py pair 巴德 --top 3
【巴德】 全部（tactics.tools）平均 4.62，3,300,105 局； 最后停在 5 到 7 级（MetaTFT）平均 6.25，86,446 局
【一起上谁】3/48 个
   合    差    %        局 | 5 到 7 级：合 差 % 局 | 名字
-0.44 -0.50   4%   140,376  | -0.32 -0.08  15%    12,872  | 萨勒芬妮2🔒
-0.32 +0.16   4%   134,867  | -0.51 -0.15  16%    13,818  | 雷克顿2
```

- **差**：一起在场时的平均名次减他自己平时的，负数更好。高费、高档羁绊多半只有发育好的人才凑得出来，和谁一起看都好，
  所以另外给 **合**：再减去对方本身比所有人好多少，剩下的才是两个人合不合。默认按“合”排（`--sort gain` 按“差”，`share` 按常不常见）。
- **装备** 只有“差”，和这个英雄平时比。纹章的数字很大是因为有纹章就能多开一档羁绊；次数少的（几百局）误差有 0.1 名左右。
- 不到 100 局的不算；默认只列占 2% 以上的（`--min-share`）。独特羁绊只有一个英雄有，等于看那个英雄，不列。
- 两个网站的羁绊档位编号一样，2026-12-30 逐档比过，平均名次基本都只差 0.1 以内。

**给程序用**：`tft_helper/data/pairs.py`。`fetch_pairs(snap)` 取一整份（两个网站三百多个小请求，约 20 秒，放后台线程）存在本机的下载缓存里，
`load_pairs(snap)` 读，不联网：`.mate(英雄, 英雄)`、`.trait(英雄, 羁绊, 第几档, star=1)`、`.item(英雄, 装备)`，`early=True` 用 5 到 7 级那份
（羁绊还分一星和两星以上）。换了版本、没取过就是空的，查什么都是 None。`pairs_due` 说该不该重新取（缺一家、存了两天）。
命令行 `pair --fetch` 也是取这一份。数据是两个网站的，只存在用户自己的电脑上，不放进仓库和安装包。

## 史密奇路线

史密奇（7 费）要“激活 9 个及以上的非单人羁绊”、9 级起才解锁。`smeech` 列出哪些阵容上他好，和最省的换法（`tft_helper/wide.py`）：

- 从最终阵容去掉史密奇开始，场上 9 个位置，一种种试换下谁、换上谁，能开到 9 个羁绊的里挑 **换得最少** 的；一样多时先用手里有的
  （`--have`），再挑原来的羁绊少掉档的、花钱少的。带装备的主力不换下去，要先解锁的英雄不叫你去买，纹章（`--emblem`）算一个人。
- 换上去的一星就行，解锁以后换回来：19.2b 最后有史密奇的阵容，除了他大多只开着 7 个羁绊，可见不用一直开着 9 个。
  要凑齐多久没有实测过，稳妥的是打完那一回合再换。
- R&B 在数据里标成独特羁绊，这里不算进 9 个（2026-12-30，没在游戏里试过算不算）。
- **好多少**：主 C 场上有史密奇时比平时好几名（tactics.tools），括号里再减去史密奇本身好多少：能到 9 级还凑得出 7 费的局本来就好。

## 数据接口

都是 www.metatft.com/comps 网页自己用的接口（2026-12-20 在网页的网络请求里确认），不是公开 API。请求带
`Origin: https://www.metatft.com`。`raw` 命令的接口名在括号里。

| 接口 | 内容 |
| --- | --- |
| `api-hc.metatft.com/tft-comps-api/comps_data?queue=1100`（`comps_data`） | `results.data`：`tft_set`（TFTSet19）、`cluster_id`（这一版聚类的编号，如 431）、`cluster_details`（阵容 id → `units_string` 最终阵容、`traits_string` 羁绊和档位 `DA_Jazz19_2`、`name` 名字（羁绊+英雄，网页上的“Classical Thresh”）、`stars` 常追三星、`builds` 主 C 出装、`top_itemNames`、`levelling`） |
| `.../comps_stats?queue=1100&patch=current&days=3&rank=…&permit_filter_adjustment=true`（`comps_stats`） | 每个阵容的名次分布 `places`：前 8 个是第 1~8 名的盘数，第 9 个是总数；`cluster: ""` 那行的 `places[0]` 是全部样本数。平均名次、前四率、吃鸡率、选取率都从这里算（网页上的 Pick Rate 0.58 = 选取率 7.3% × 8 人） |
| `.../comp_augment_tiers?cluster_id=431`（`comp_augment_tiers`） | 每个阵容推荐的海克斯（S/A），MetaTFT 人工整理，不是每个阵容都有 |
| `.../comp_details?comp=431004&cluster_id=431`（`comp_details`） | 单个阵容约 300 KB：`levels` 每级在哪个阶段升、`final_levels`、`early_options`（4~7 级过渡阵容，`win` 回合胜率）、`options`（各等级成型阵容，网页每级显示 `score` 前三套）、`builds`（整套出装）、`unit_stats`（上场率、星级分布、带几件装备）、`itemNames`（装备出场率和谁在带）、`rerolls`、`positioning`（这几个见下）、`counters` 等 |
| `.../unit_items_processed`（`unit_items`） | `units`：每个英雄的平均名次、选取率、常出装备；`itemNames`：每件装备的平均名次和最常带它的英雄 |
| `api-hc.metatft.com/tft-stat-api/augments_tiers`（`augment_tiers`） | 海克斯强度榜 `content.content.tierList`（label + id 列表）。原始数据里还有整理者的账号信息，程序不保留 |
| `.../tft-stat-api/items_matches?queue=1100&patch=current&days=3&rank=…`（`items_matches`） | 每件装备的名次分布 `results[].places`（第 1~8 名各几盘）和总盘数 `games[0].count`，约 14 KB。网页装备榜的档位不在里面，是网页自己算的（`tft_helper/data/ratings.py` 用同样的算法） |
| `.../tft-stat-api/item_detail?itemName=DA_InfinityEdge&…`（`item_detail`，加 `--item 无尽之刃`） | 一件装备在每个英雄身上的名次分布 `units`，和这些英雄不管带什么的名次分布 `units_overall`：适配英雄（网页的“最佳携带者”）从这里算，约 16 KB |
| `api-hc.metatft.com/tft-explorer-api/{total,traits,units_unique,unit_tier}?level=5,6,7&unit_unique=DA_Bard19-1&trait=DA_Swiftstriker19_2&formatnoarray=true&compact=true&…`（`pair` 用，`raw` 没有） | [Explorer](https://www.metatft.com/explorer)（免费）：满足这些条件的棋盘里，每个英雄、羁绊各多少局。每行一个 `placement_count`（第 1~8 名各几局）。同一种条件写几遍是都要满足；`level` 是最后几级，用逗号隔开；`unit_tier_numitems_unique=DA_Bard19-1_1_.*` 是一星巴德，带几件装备不管 |
| `.../tft-stat-api/patch`（`patch`） | 当前版本 `19.2` + `b` |
| `data.metatft.com/lookups/TFTSet19_latest_zh_cn.json`（`lookup`） | 英雄（费用、羁绊、定位、`stats.range` 射程、`code` 阵容代码里的编号、`unlock` 解锁条件）、羁绊（各档人数 `effects[].minUnits`）、装备（`composition` 合成用的散件）、海克斯（品质 `rarity`、说明）的中文名字。说明里的数值是 `<TFTCurveTable row="…"/>`，按同一条目的 `curveValues` 换成数字（`tft_helper/data/text.py`）。也有 `en_us` |
| `cdn.metatft.com/cdn-cgi/image/width=64,height=64,format=png/https://cdn.metatft.com/file/metatft/champions/da_thresh19.png` | 英雄头像（apiName 小写；64×64 约 4 KB，去掉前面的 `cdn-cgi/image/...` 是 128×128 原图约 23 KB）。网页用的是 `width=48` |
| `cdn.metatft.com/cdn-cgi/image/width=64,height=64,format=png/https://cdn.metatft.com/file/metatft/items/da_infinityedge.png` | 装备图标，同样是 apiName 小写（散件 `da_component_bfsword`），64×64 约 4.5 KB。2026-12-20 lookup 里 159 件装备都试过，都有 |

id 都是 MetaTFT 的 apiName：英雄 `DA_Thresh19`，羁绊 `DA_Virtuosos19`，装备 `DA_InfinityEdge`，散件 `DA_Component_BFSword`，海克斯 `DA_Expedition`。
换赛季时 `tft_set`、`cluster_id` 和 id 的写法都会变，程序都是从 `comps_data` 读出来的，不写死。

网页上能切换的筛选（分段、天数、版本、匹配/排位）对应 `comps_stats` 的 `rank`、`days`、`patch` 和 `queue`（1100 排位，1090 匹配，1130 狂暴，1160 双人）；
`MetaTftClient(ranks=…, days=…, queue=…)` 可以改。

### 段位

网页的段位筛选是一排勾选框（Unknown、Iron … Challenger），默认勾铂金以上，请求里是按字母排的
`rank=CHALLENGER,DIAMOND,EMERALD,GRANDMASTER,MASTER,PLATINUM`。2026-12-20 试过：阵容的接口里 **只有 `comps_stats` 认 `rank`**，
`comps_data`、`comp_details`、`comp_augment_tiers`、`unit_items_processed`、`augments_tiers` 带不带 `rank` 返回的都一样，
网页展开阵容时也只请求 `comp_details?comp=…&cluster_id=…`。装备的 `items_matches`、`item_detail` 也认 `rank`（2026-12-24 试过）。
所以换段位只用重新下载 `comps_stats` 和 `items_matches`（几 KB）。
选的段位样本太少时服务器会自动放宽（`permit_filter_adjustment=true`），返回里的 `filter_adjustment.override_applied`、`new_rank_filter` 说明实际用了哪些段位。

### 每级搜牌、站位

- `rerolls`：`{等级: {rerolls, matches, count}}`，**平均搜牌次数 = rerolls / matches**（网页 Levelling 里每级下面的数字，只显示 ≥ 1 的，最多的加粗）。
- `positioning.units[英雄].positions`：`[{cell: "cell_N", count}]`。格子编号 1~28，4 排 × 7 格：1~7 是最后一排、22~28 是第一排（靠近对手），
  同一排从左到右是 `(N-1) % 7`。网页把第一排画在最上面，从上往下第 2、4 排往右错半格。
  网页的摆法（对照两个阵容完全一致）：每个英雄放在它最常站、还空着的格子，最常站格子占比越高的英雄越先挑（`advisor.place_units`）。

### 装备优先级、优先给谁带、整套出装

都在 `comp_details` 里（`tft_helper/data/snapshot.py` 的 `parse_comp_detail`）：

- `itemNames[]`：`itemNames` 装备 id、`count` 出现次数（一局做两件算 2）、`avg` 带着它的平均名次、
  **`pcnt` = count / 阵容盘数 = 平均每局几件**（常做两件的会超过 1，网页的装备出场率）。`units` 是最常带它的英雄：
  `unit_pick` = 这个英雄上场时带它的比例（“常带”），`item_pick` = 这件装备有多少在这个英雄身上，`place_change` 比这个英雄平均好多少名。
- `unit_stats[]`：每个英雄 `count` 上场盘数、`avg`、`pcnt` 上场率、`tiers` 星级分布、`num_items` = `[{num_items: 0~3, count, avg, pcnt}]`
  带几件装备的分布（`pcnt` 是占这个英雄上场盘数的比例）。**优先给谁带 = 上场率 × 带满 3 件的比例**（`advisor.item_carriers`，例：古典乐锤石里锤石 0.95、烬 0.92、弗拉基米尔 0.62）。
- `builds[]`：一个英雄的一套整套出装：`unit`、`buildName`（装备 id 列表）、`num_items`、`count`、`avg`、`place_change`（比整个阵容的平均名次 `overall.avg` 好多少，负数=更好；`comps_data` 推荐出装里的也一样）、`score`。
  **出场率 = count / 这个英雄带满 3 件的盘数**（`unit_stats` 的 `count × num_items==3 的 pcnt`；少数行自带 `unit_numitems_count`）。
  没有名次分布，所以**算不出胜率**，小窗写的是平均名次。
- `comps_data` 里每个阵容的 `top_itemNames`（7 件，带 `pcnt`）是阵容详情没下载完时装备优先级的替补。

### 阵容代码

网页每个阵容和每一级的阵容都有 Copy Team Code，复制的是 `"02" + 10 个英雄的 code（3 位十六进制，不足补 "000"）+ tft_set`，
例如古典乐锤石 `0243240843a41942a40041141544a000TFTSet19`。游戏里打开阵容规划器粘贴就能导入（14.22 版本更新说明里加的功能）。
`advisor.team_code()` 按同样的格式拼。
