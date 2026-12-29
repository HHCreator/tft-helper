"""合奏：每局从固定的四十组里抽一组（机会一样大），这一组的英雄多一个合奏羁绊。五个一组，里面有要先解锁的英雄时六个一组。
娑娜每局都有，不在表里。

MetaTFT 的数据里没有这张表。这份 2026-12-28（版本 19.2b）照 https://tftraits.com/traits/collab/ 抄的，
和 https://op.gg/tft/collab、https://tftips.app/en/tables/collab-patterns 一组一组对过，完全一样。改版以后去对一遍。
英文名，一行一组，便宜的在前。表过时了也不要紧：牌上看得见的照样标，只是推不出整组。
"""

GROUPS = {
    "DA_Collab19": """
Taric, Camille, Ezreal, Senna, Tibbers, Dr. Mundo
Gnar, Camille, Nasus, Shyvana, Yuumi
Kennen, Sett, Karthus, Bard, Evelynn, Twisted Fate
Lillia, Camille, Karthus, Braum, Aurora
Kayn, Taric, Renata Glasc, Bard, Shyvana
Gnar, Kennen, Gragas, Amumu, Aurora
Kayn, Varus, Illaoi, Karthus, Tibbers, Graves
Elise, Kayn, Karthus, Malzahar, Jhin
Sett, Yunara, Qiyana, Braum, Xayah
Gnar, Kennen, Ezreal, Renata Glasc, Evelynn, Locke
Kayn, Yunara, Nasus, Evelynn, Senna, Nunu & Willump
Gnar, Yunara, Gragas, Qiyana, Syndra, Vladimir
Varus, Zoe, Nasus, Bard, Draven
Elise, Gnar, Ezreal, Gragas, Qiyana, Jinx
Katarina, Lux, Renekton, Evelynn, K'Sante, Rell
Lillia, Illaoi, Renata Glasc, Briar, Mel
Katarina, Zoe, Gragas, Malzahar, Garen
Lillia, Sett, Renata Glasc, Draven, Jinx, Vi
Lillia, Ezreal, Renekton, Malzahar, Jinx, Zeri
Katarina, Yunara, Renekton, Draven, Ahri
Katarina, Taric, Karthus, Galio, Xayah
Sett, Zoe, Renata Glasc, Senna, Tibbers, Rell
Yunara, Zoe, Illaoi, K'Sante, Jhin
Varus, Lux, Renekton, Braum, Garen
Sett, Gragas, Karthus, Briar, Yuumi
Lillia, Lux, Qiyana, Bard, Yorick
Elise, Gragas, Renata Glasc, Draven, Graves
Gnar, Taric, Illaoi, Malzahar, Ahri
Katarina, Varus, Illaoi, Senna, Tibbers, Twisted Fate
Elise, Zoe, Nasus, Braum, Yone
Taric, Varus, Qiyana, Briar, Vayne, Miss Fortune
Lillia, Yunara, Ezreal, Galio, Garen
Gnar, Gragas, Renekton, K'Sante, Mel
Kennen, Karthus, Renekton, Draven, Yone
Sett, Varus, Nasus, Malzahar, Aurora
Kennen, Zoe, Lux, Evelynn, Galio, Dr. Mundo
Katarina, Lillia, Karthus, Syndra, Jinx, Nunu & Willump
Kayn, Renata Glasc, Renekton, Braum, Evelynn, Dr. Mundo
Zoe, Camille, Illaoi, Bard, Xayah
Elise, Karthus, Qiyana, K'Sante, Ahri
""",
}
