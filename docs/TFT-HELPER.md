# 云顶之弈助手（原型）

帮新手上手云顶之弈（TFT）的置顶小窗，和海克斯大乱斗助手一样盖在游戏上面。数据来自 [MetaTFT](https://www.metatft.com/comps)
（排位、白金以上、最近 3 天，和网页默认的筛选一样）。代码在 `src/tft_helper`，和 `aram_helper` 互不依赖。

![小窗预览：阵容、阵容详情、装备、目标四页](images/tft-overlay-preview.png)

## 怎么打开

现在还没有打包成 exe，用 Python 直接跑（仓库在 `G:\Apps\Aramkit_Hex_Helper` 时）：

```powershell
py -m pip install PySide6 httpx       # 第一次；装过大乱斗助手的开发环境就已经有了
py tools\tft_helper.pyw               # 或者在资源管理器里双击 tools\tft_helper.pyw（不会弹黑色命令行窗口）
py -m tft_helper data                 # 只试一下能不能连上 MetaTFT
```

装过 `py -m pip install -e .` 的话，也可以用 `py -m tft_helper` 或 `tft-helper` 打开。

游戏设置里把显示模式改成 **无边框**，小窗才能盖在游戏上面。

## 四页

| 页 | 内容 |
| --- | --- |
| **阵容** | MetaTFT 的阵容榜，按平均名次排序，S/A/B/C/D 档（分界见下）。每行：名字、升级节奏（速8 / 6级D……）、平均名次、前四率、最终阵容（颜色=费用，★=常追三星）。搜索框填英雄或羁绊（空格分开，如 `锤石 烬`），命中多的排前面——前期不知道玩什么时，搜手里已有的牌。选取率不到 0.2% 的冷门阵容默认藏起来。 |
| **阵容详情** | 点一行打开：平均名次、前四、吃鸡、选取率；升级节奏的意思；最终阵容和羁绊（数字=这一档要几个人）；主 C / 主坦的三件装备和每件装备用哪两个散件合；推荐海克斯（MetaTFT 给阵容整理的 S/A 档）。再下载约 300 KB 的详情：每一级大概在哪个阶段升（如 8 级 4-2）、最后停在几级、前期 4~7 级怎么过渡、各等级成型阵容、三星率。右上角 **☆ 设为目标阵容**。 |
| **装备** | 点散件记下你手里有什么（左键 +1，右键 −1），列出能合成的成装（常用的在前，标出目标阵容要的 ✓）、谁用得好，以及最适合这些装备的阵容（主 C 推荐出装里有算 2 分，阵容常出算 1 分），点阵容名字看详情。 |
| **海克斯** | MetaTFT 的海克斯强度榜（S/A/B/C/D），按品质（银/金/彩）筛选；搜索框搜名字，选海克斯时搜一下那三张就知道档位和说明。有目标阵容时，它推荐的海克斯排最上面。鼠标停在一行上看完整说明。 |
| **目标** | 设了目标阵容后，这里一直显示局内要看的要点：要凑的英雄、装备怎么合、升级节奏、前期过渡、海克斯优先拿什么。 |

其他：拖空白处移动小窗，右下角拖动改大小；**–** 缩成一个“云顶助手 ▸”小按钮，点一下展开；**↻** 重新下载数据（每小时也会自动刷新一次）；**×** 退出。
小窗弹出来时不抢焦点，只有点搜索框打字时会拿走键盘焦点，打完点回游戏即可。右键点小窗不会弹菜单。

### 阵容分档

MetaTFT 网页没写分档规则。2026-12-20 对照网页（19.2b）上 53 个阵容的档位和平均名次，分界是：
S < 4.25 ≤ A < 4.5 ≤ B < 4.75 ≤ C < 5.0 ≤ D（`tft_helper/data/models.py` 的 `TIER_BOUNDS`）。

### 升级节奏

| MetaTFT | 小窗 | 意思 |
| --- | --- | --- |
| Fast 8 / Fast 9 | 速8 / 速9 | 运营：前期稳血存钱，4 阶段左右快速升到 8（9）级，再搜高费主力 |
| lvl 5 / 6 / 7 | 5级D / 6级D / 7级D | 赌狗：停在这一级慢慢 D 牌，把低费主力升到三星后再升级 |
| Standard | 标准 | 跟着节奏正常升级 |

## 数据

启动时下载约 2 MB（并行，一般 1~2 秒），只放在内存里，不往硬盘写文件；打开一个阵容的详情时再下载那个阵容的约 300 KB。
用到的接口、字段和 MetaTFT 网页对应关系见 [METATFT-KIT.md](METATFT-KIT.md#数据接口)。这些是 MetaTFT 网页自己用的接口，
不是公开 API，MetaTFT 改版时可能要跟着改；有可选数据没下载到时，底部状态栏会写“部分数据没下载到”，鼠标停上去看原因。

开发时查数据用命令行工具 `tools/mtft.py`（见 [METATFT-KIT.md](METATFT-KIT.md)），不用去读原始 JSON。

## 安全与合规

- 只读：不读游戏内存、不截图识别、不模拟鼠标键盘、不改游戏文件，只是一个独立的置顶窗口；需要的输入（散件、搜索）都是你自己点、自己打的。
- 不显示海克斯胜率（只显示 MetaTFT 人工整理的强度档），不显示对手的任何信息。
- Riot 的 [TFT 开发者政策](https://developer.riotgames.com/docs/tft)允许静态的赛前推荐，但写明对局中的应用“不能根据玩家当前的对局状态给建议”、
  “不能随玩家的操作实时调整推荐”。阵容榜、阵容详情、目标阵容、海克斯强度榜、合成表都是静态的版本数据；
  **“装备”页按你点的散件推荐阵容、“阵容”页按你搜的英雄排序**，自己练习用问题不大，但如果以后要公开发布，这两个功能要按政策重新评估（比如只在对局外可用）。

## 参考过的开源项目

| 项目 | 语言 / 许可证 | 参考什么 |
| --- | --- | --- |
| [Just2good/TFT-Overlay](https://github.com/Just2good/TFT-Overlay) | C# WPF / GPL-3.0 | 经典的置顶小窗形式：合成表、阵容表放在游戏旁边随时看（只学形式，没有用它的代码） |
| [DeeJay1221/TFT-helper](https://github.com/DeeJay1221/TFT-helper) | Electron + TS / 无许可证 | 只看思路，没有复制代码：用 MetaTFT 网页同样的接口（comps_data、comps_stats、lookups 中文名字）取阵容和装备数据 |
| [CuewarsTaner/TFT](https://github.com/CuewarsTaner/TFT) | 图片 / 无许可证 | 中文玩家常用的“装备合成图”“英雄羁绊费用图”是新手最需要的速查内容 |
| [Remus3/Amberstone](https://github.com/Remus3/Amberstone) | Python / Apache-2.0 | “赛前选一个阵容计划，局内一眼能看到” 的 Comp Book 思路（就是这里的“目标”页）；它整理的 Riot / Overwolf 合规清单 |
| [Standieyoung/tft-helper](https://github.com/Standieyoung/tft-helper) | PyQt6 + OpenCV / 无许可证 | 同样是 Python Qt 做的中文云顶助手（阵容推荐、合成表），只看功能划分 |
| [Uranium2/tft_augments_helper](https://github.com/Uranium2/tft_augments_helper) | Python / MIT | OCR 识别海克斯选项（这里没有做：Riot 不允许在局内显示海克斯胜率） |

## 下一步可以做的

- 打包成 exe，和大乱斗助手一样从 Releases 下载；
- 英雄、装备图标（MetaTFT 的 CDN 有，`cdn.metatft.com/file/metatft/...`）；
- 阵容详情里的站位图（comp_details 里有 `positioning`）、装备优先级、各分段/版本切换；
- 通过 LCU 识别是否在云顶对局里，进局自动缩小、出局自动展开；
- 英文界面（lookup 有 `en_us` 版，`DataStore(lang="en_us")`）。
