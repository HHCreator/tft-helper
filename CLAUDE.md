# 给 Claude 线程的说明

云顶之弈助手（TFT Helper）：PySide6 置顶小窗，代码在 `src/tft_helper`，说明在 [docs/TFT-HELPER.md](docs/TFT-HELPER.md)。
以前在 HHCreator/aram-hextech-helper 仓库里（历史一起搬过来了，旧提交信息里的 `#数字` 已改成 `HHCreator/aram-hextech-helper#数字`）。
代码注释、文档、界面都用中文。

## 查 MetaTFT（云顶之弈）数据：用 tools/mtft.py

数据来自 MetaTFT 网页自己的接口。查数据用工具，不要直接读原始 JSON（阵容 300 KB、名字说明 1.3 MB），也不要去浏览器里翻网页：

```bash
pip install httpx                                   # 新容器里第一次
python3 tools/mtft.py comps --top 15                # 阵容榜（档位、平均名次、前四、升级节奏、最终阵容）
python3 tools/mtft.py comps -q 锤石 烬               # 含这些英雄 / 羁绊的阵容
python3 tools/mtft.py comp 锤石 --detail             # 一个阵容：出装、海克斯、升级节奏、每级搜牌、前期过渡、各等级阵容、站位、阵容代码、装备优先级、优先给谁带装备
python3 tools/mtft.py comps --rank 大师以上          # 换段位（默认 铂金+，和网页一样；只影响阵容统计和装备评级）
python3 tools/mtft.py unit 烬 / item 无尽之刃 / items --kind 神器 / aug 闪若金鳞 / augs --tier S / craft 暴风大剑 拳套
python3 tools/mtft.py check / check 锤石             # 和 tactics.tools、TFT Academy 互相核对阵容强弱；看一个阵容差在哪
python3 tools/mtft.py pair 巴德 / pair 巴德 迅击鼓手3            # 棋子搭配：和谁、和哪档羁绊、带什么（神器、光明、纹章）最好
python3 tools/mtft.py smeech / smeech 锤石                      # 史密奇路线：哪些阵容上他好，临时换谁凑够 9 个羁绊
python3 tools/mtft.py route 无尽 --on 内瑟斯 莎弥拉 --round 3-5      # 选路：手里的英雄、装备、海克斯最指着哪三条路；--old 原来的算法，--cards 路线卡，见 docs/ROUTES.md
python3 tools/mtft.py find 纹章 / raw comps_data --pick results.data.tft_set   # 其他任何数据
```

完整说明（接口、字段、连不上时怎么办）：[docs/METATFT-KIT.md](docs/METATFT-KIT.md)。云端默认环境已允许访问
api-hc.metatft.com、data.metatft.com、cdn.metatft.com（www.metatft.com 不行），和核对用的 tactics.tools、api.tft.tools、tftacademy.com。
TFTable（tftable.cc）的条款不许未经许可用自动工具取数据，不要写抓它的工具；DataTFT（datatft.com）的接口要网站自己的签名，不要仿造。
加别的网站前先看条款和 robots.txt。

## 录像识别：tools/vod.py

一局录像 → 每回合的等级、金币、商店、羁绊、装备、海克斯和棋盘，出一页“变阵时间线”，用来学高手怎么变阵。
代码在 `src/tft_helper/vod`，说明在 [docs/VOD-KIT.md](docs/VOD-KIT.md)。开发者功能的“实时”页也用它认画面。
认录像不花 token，看结果才花：给整个文件夹成批认，先看命令行最后的汇总（每局一行），再看 `汇总.txt`（每局六到十五行），
只看一局用 `--game 汇总里的名字`，要看某几个回合怎么操作的再加 `--round 3-2 4-2`（每回合十来行）。不要整份读 JSON 或 `.readings.jsonl`。
别人公开的直播回放可以直接认，不用先等同意（用户 2026-12-24 定的）；录像、截图、读数都只留在用户自己的电脑上，不上传、不公开，
主播画面和别人的名字不能进仓库（测试画面用 `tests/vod_fake.py` 画）。
从录像里得到的统计和总结也不公开（用户 2026-12-28 定的）：认过哪些、几局、选路猜中几成、高手怎么打，都只写进方案文档（只有用户看得到），
不写进仓库、注释、提交说明和 PR。照录像定的分量、以后训练的模型可以放进来。

## 海克斯分类

装备 / 经济 / 战力 / 特殊和“延迟经济”“优质装备”这些细标注在 `src/tft_helper/data/augtags.py`：主类来自 MetaTFT 的标签，细标注按说明推算，
推算错的写在 `FIXES`。换赛季或者有人说标得不对时，用 `python3 tools/mtft.py augs --kind` 列出来看，改 `FIXES`，不要一张张写进别处。

## 测试和运行

```bash
pip install -e ".[dev]"
QT_QPA_PLATFORM=offscreen python3 -m pytest -q      # 全部测试；界面测试不需要显示器
PYTHONPATH=src python3 -m tft_helper --self-test    # 打包后 CI 跑的自检（界面、卸载脚本、文字识别）
```

`tests/tft_fake.py` 用 `tests/fixtures/metatft/` 里的小份数据假装 MetaTFT，测试不联网。
Windows 才能跑的部分（截图、卸载脚本、打包）在 GitHub Actions 的 Windows 机器上跑：`.github/workflows/build.yml`。

## 在线更新

小窗打开时查一次新版本，用户点“更新”就下载、换文件、重新打开：`update.py`（下载、核对、试运行）、`ui/updater.py`（提示和进度）、
`assets/update.ps1`（换文件，出错挪回去）。已经装出去的版本靠这几样认新版本，改了就更新不了，不要动：标签 `v<版本>`、
`TftHelper-<标签>-win64.zip` 和旁边的 `.sha256`、zip 里外面那层 `TftHelper` 文件夹、`TftHelper.exe` 和 `_internal\tft_helper`、`--self-test` 退出码 0。
用户能改的东西不要放进程序文件夹（更新时整个换掉），`_internal\dev.txt` 是例外，由 `update.py` 的 `keep_switch` 照抄。
没点“更新”不许下载。真的点一次的测试是 `tests/test_tft_exe_update.py`，只在 GitHub Actions 的 Windows 机器上打包以后跑。

## 游戏窗口（2026 年 11 月起变了）

云顶之弈 2026 年 8 月起换成虚幻引擎，11 月 4 日（18.6）起有自己的 PC 客户端：游戏程序是 `TFTClient-Win64-Shipping.exe`，
显示模式只有“全屏”和“窗口化”，不再是英雄联盟的 `League of Legends (TM) Client` 窗口（英雄联盟游戏程序的 Live Client Data API
也不一定还有）。`vision/screen.py` 按进程名找窗口；海克斯标题、装备栏的位置还是按旧客户端推算的，要用新客户端的截图
（⋯ → 保存识别截图，存在 `%LOCALAPPDATA%\tft-helper\captures`，旁边的 .txt 有窗口信息）校准。

## 合规（改功能前先看）

Riot 的 TFT 政策不允许对局中的应用根据玩家当前的对局状态给建议、提供实时动态信息，也不允许局内显示海克斯胜率、平均名次。所以：

- 局内认海克斯（`vision/`、`ui/badges.py`、`ui/live.py`）只显示 MetaTFT 的强度档和分类（对谁都一样，见 `data/augtags.py`）；
- 认装备推荐阵容、选路、购买框标记（已有的棋子、合奏棋子）、实时建议在 `src/tft_helper/dev/`，默认关着，怎么算打开写在 `ui/app.py` 的 `load_dev`
  （用户 2026-12-29 定的）。打出来的包里要是关着的，exe 自检、卸载测试和发布流程都会检查。不要改成默认打开，也不要把它挪到别的包里。
- 录像识别 `src/tft_helper/vod/` 只有开发者功能的“实时”页（`dev/watch.py`）能拿它认正在打的对局，别的地方（平时的小窗、局内的标签）不要接。
- 局内认选装备（`vision/items.py`）只显示装备评级和适配英雄的档位（对谁都一样），不看玩家场上有谁、手里有什么。

## 截图会截到我们自己的窗口

GDI 截屏幕不带 CAPTUREBLT 也会截到盖在游戏上的小窗、标签（2026-12-29 在 Windows 上试出来的，以前的注释写反了）。
所以标签不能画在要认的字上；小窗盖住海克斯名字时自己让开（`ui/controller.py` 的 `_make_room`）。
不要改成 PrintWindow（会给游戏发消息、卡它几十毫秒）或者 SetWindowDisplayAffinity（对截图隐身，像外挂），原因写在 `vision/screen.py` 开头。
真的窗口、真的鼠标的测试是 `tests/test_tft_covered.py`，只在 GitHub Actions 的 Windows 机器上单独跑。

## 改了局内识别以后

用录好的对局跑一遍真正的识别流程（只离线用，不打包）：`PYTHONPATH=src python3 -m tft_helper.vod.live 录像.mp4 --summary`，
去掉 `--summary` 会列出认出的每一次，加 `--shop` 改成跑购买框标记（`dev/shop.py`），加 `--advice` 改成跑“实时”页（`dev/watch.py`）。
选装备的假面板用 `tests/pick_fake.py` 画，购买框用 `tests/shop_fake.py`，整个游戏窗口用 `tests/live_fake.py`。

实时建议怎么换首选、什么时候提醒什么、升级搜牌、合什么装备、手里的牌怎么摆（`dev/coach.py`、`tips.py`、`economy.py`、`forge.py`、`lineup.py`）改了以后，
用 `python3 -m tft_helper.vod.asif 放读数的文件夹` 考一遍：把认过的录像当成正在打的，只给它当时已经有的读数。改了史密奇、合奏那几句（`guests.py`、`smeech.py`）的加 `--guests`。
一回合里改口几次也要看：改来改去的建议没法照着做。考出来的数和别的录像统计一样，只写进计划书。
