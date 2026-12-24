# 送電線のつながりの点検（OSM 2026-12-21 取得・正典 bf814533f428）

`scripts/audit_route_connectivity.py` が書いた。**候補の一覧で、誤りの判定ではない。**観測（OSM の線を路線にまとめたもの、docs/OSM_ROUTES.md）と正典（docs/data/built）を分けて数える。直すのは航空写真・OSM・公表値の根拠があるものだけで、直しは介入台帳（docs/MODEL_INTERVENTIONS.md）で行う。地図では map.html の「つながりの点検」で印を出せる。

数えないもの: 変電所・発電所の敷地の中、引留め鉄構・終端・架空と地中の切替で終わる線の端。電圧の違う線が鉄塔の点を共有する所（ほとんどが併架で OSM の誤りではない）。

## 種類ごと・地域ごとの数（かっこ内は 154 kV 以上）

| 種類 | 北海道 | 東北 | 東京 | 中部 | 北陸 | 関西 | 中国 | 四国 | 九州 | 沖縄 | 計 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 線の端の 60 m 以内に別の線(つなぎ忘れの候補) | 35（7） | 62（11） | 789（39） | 578（9） | 691（13） | 276（36） | 218（3） | 6（1） | 112（8） | 72 | **2,839**（127） |
| 線の端の 300 m 以内に変電所(引込みの描き残し) | 6（1） | 34（3） | 63（3） | 45（4） | 19 | 43 | 45（1） | 6 | 32（5） | 1 | **294**（17） |
| 線の端が何もない所で終わる | 51（1） | 216（10） | 425（17） | 443（17） | 396（4） | 279（6） | 353（2） | 83（3） | 202（7） | 9 | **2,457**（67） |
| 線の端が取得範囲の外 | 0 | 0 | 0 | 3 | 0 | 0 | 0 | 0 | 16 | 0 | **19**（0） |
| 同じ名前・電圧の路線が 2 km 以内の隙間で途切れる(両側とも線の端がどこにも続かない) | 0 | 0 | 8（1） | 1 | 0 | 0 | 0 | 0 | 1 | 0 | **10**（1） |
| 正典: 変電所でない点の座標に電圧の違う枝が集まる（変圧器は張らない） | 4 | 2（2） | 12（9） | 18（18） | 1（1） | 19（12） | 2（1） | 2（2） | 2（1） | 0 | **62**（46） |
| 正典: 変電所でない接続点で枝が 1 本(行き止まり) | 112（9） | 429（58） | 723（92） | 778（82） | 148（25） | 274（43） | 268（14） | 117（2） | 273（20） | 8 | **3,130**（345） |

## 観測の候補（154 kV 以上）は正典でどうなっているか

154 kV 以上の観測の候補 211 か所のうち、正典の枝の形が 60 m 以内を通るのは 130 か所（正典では線がその先へ続いている＝OSM の描き方の問題で、正典は直さなくてよい候補）。残り 81 か所は正典でも線がその場所を通っていない。

## 154 kV 以上の観測の候補

| 種類 | 地域 | 路線 | kV | 位置 | 手がかり | 正典の枝まで |
|---|---|---|---:|---|---|---:|
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685241](https://www.openstreetmap.org/way/1084685241)） | 500 | [35.55484, 135.97350](https://www.openstreetmap.org/#map=18/35.55484/135.97350) | 9 m 先に 名前なしの線 | 149 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685242](https://www.openstreetmap.org/way/1084685242)） | 500 | [35.55492, 135.97353](https://www.openstreetmap.org/#map=18/35.55492/135.97353) | 9 m 先に 名前なしの線 | 158 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685240](https://www.openstreetmap.org/way/1084685240)） | 500 | [35.55499, 135.97356](https://www.openstreetmap.org/#map=18/35.55499/135.97356) | 9 m 先に 名前なしの線 | 166 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685238](https://www.openstreetmap.org/way/1084685238)） | 500 | [35.55515, 135.97363](https://www.openstreetmap.org/#map=18/35.55515/135.97363) | 8 m 先に 名前なしの線 | 184 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685239](https://www.openstreetmap.org/way/1084685239)） | 500 | [35.55522, 135.97367](https://www.openstreetmap.org/#map=18/35.55522/135.97367) | 8 m 先に 名前なしの線 | 193 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685253](https://www.openstreetmap.org/way/1084685253)） | 275 | [35.55732, 135.97428](https://www.openstreetmap.org/#map=18/35.55732/135.97428) | 20 m 先に 名前なしの線 | 102 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1084685254](https://www.openstreetmap.org/way/1084685254)） | 275 | [35.55742, 135.97390](https://www.openstreetmap.org/#map=18/35.55742/135.97390) | 15 m 先に 名前なしの線 | 117 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1028287106](https://www.openstreetmap.org/way/1028287106)） | 154 | [36.46696, 136.96776](https://www.openstreetmap.org/#map=18/36.46696/136.96776) | 34 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 中部 | 名前なし（[way 1028287107](https://www.openstreetmap.org/way/1028287107)） | 154 | [36.46704, 136.96739](https://www.openstreetmap.org/#map=18/36.46704/136.96739) | 34 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 中国 | 名前なし（[way 1427454340](https://www.openstreetmap.org/way/1427454340)） | 500 | [35.53928, 132.99132](https://www.openstreetmap.org/#map=18/35.53928/132.99132) | 33 m 先に 島根原子力幹線 | 0 m |
| 線の端の 60 m 以内に別の線 | 中国 | 島根原子力幹線（[way 1427454341](https://www.openstreetmap.org/way/1427454341)） | 500 | [35.53938, 132.99167](https://www.openstreetmap.org/#map=18/35.53938/132.99167) | 33 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 中国 | 名前なし（[way 912685770](https://www.openstreetmap.org/way/912685770)） | 220 | [34.43411, 132.96627](https://www.openstreetmap.org/#map=18/34.43411/132.96627) | 8 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 640518254](https://www.openstreetmap.org/way/640518254)） | 275 | [42.61280, 141.80516](https://www.openstreetmap.org/#map=18/42.61280/141.80516) | 14 m 先に 名前なしの線 | 70 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 西音更線;岩松線（[way 256549580](https://www.openstreetmap.org/way/256549580)） | 187 | [43.00583, 143.10905](https://www.openstreetmap.org/#map=18/43.00583/143.10905) | 0 m 先に 岩松線 | 0 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 640882699](https://www.openstreetmap.org/way/640882699)） | 187 | [43.02277, 141.41987](https://www.openstreetmap.org/#map=18/43.02277/141.41987) | 8 m 先に 南札幌幹線 | 121 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 255122144](https://www.openstreetmap.org/way/255122144)） | 187 | [43.02286, 141.41976](https://www.openstreetmap.org/#map=18/43.02286/141.41976) | 8 m 先に 南札幌幹線 | 94 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 1467938571](https://www.openstreetmap.org/way/1467938571)） | 187 | [43.42142, 141.84351](https://www.openstreetmap.org/#map=18/43.42142/141.84351) | 31 m 先に 名前なしの線 | 215 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 1467938570](https://www.openstreetmap.org/way/1467938570)） | 187 | [43.42157, 141.84319](https://www.openstreetmap.org/#map=18/43.42157/141.84319) | 18 m 先に 名前なしの線 | 231 m |
| 線の端の 60 m 以内に別の線 | 北海道 | 名前なし（[way 1467938569](https://www.openstreetmap.org/way/1467938569)） | 187 | [43.42168, 141.84302](https://www.openstreetmap.org/#map=18/43.42168/141.84302) | 18 m 先に 名前なしの線 | 173 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881246](https://www.openstreetmap.org/way/1238881246)） | 500 | [36.99601, 136.83641](https://www.openstreetmap.org/#map=18/36.99601/136.83641) | 15 m 先に 名前なしの線 | 157 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881247](https://www.openstreetmap.org/way/1238881247)） | 500 | [36.99607, 136.83625](https://www.openstreetmap.org/#map=18/36.99607/136.83625) | 15 m 先に 名前なしの線 | 172 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881253](https://www.openstreetmap.org/way/1238881253)） | 275 | [36.99584, 136.84035](https://www.openstreetmap.org/#map=18/36.99584/136.84035) | 7 m 先に 名前なしの線 | 171 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881254](https://www.openstreetmap.org/way/1238881254)） | 275 | [36.99600, 136.84043](https://www.openstreetmap.org/#map=18/36.99600/136.84043) | 8 m 先に 名前なしの線 | 164 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881244](https://www.openstreetmap.org/way/1238881244)） | 275 | [36.99643, 136.83646](https://www.openstreetmap.org/#map=18/36.99643/136.83646) | 41 m 先に 名前なしの線 | 164 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881255](https://www.openstreetmap.org/way/1238881255)） | 275 | [36.99722, 136.83691](https://www.openstreetmap.org/#map=18/36.99722/136.83691) | 9 m 先に 名前なしの線 | 108 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881256](https://www.openstreetmap.org/way/1238881256)） | 275 | [36.99738, 136.83700](https://www.openstreetmap.org/#map=18/36.99738/136.83700) | 9 m 先に 名前なしの線 | 96 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 第２福井火力線（[way 316250970](https://www.openstreetmap.org/way/316250970)） | 154 | [36.34701, 136.46313](https://www.openstreetmap.org/#map=18/36.34701/136.46313) | 0 m 先に 第２福井火力線/粟津線 | 0 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 第２福井火力線/粟津線（[way 1222018235](https://www.openstreetmap.org/way/1222018235)） | 154 | [36.34701, 136.46313](https://www.openstreetmap.org/#map=18/36.34701/136.46313) | 0 m 先に 第２福井火力線 | 0 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881231](https://www.openstreetmap.org/way/1238881231)） | 154 | [36.99496, 136.83987](https://www.openstreetmap.org/#map=18/36.99496/136.83987) | 6 m 先に 名前なしの線 | 65 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881232](https://www.openstreetmap.org/way/1238881232)） | 154 | [36.99507, 136.83993](https://www.openstreetmap.org/#map=18/36.99507/136.83993) | 5 m 先に 名前なしの線 | 78 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881231](https://www.openstreetmap.org/way/1238881231)） | 154 | [36.99533, 136.83880](https://www.openstreetmap.org/#map=18/36.99533/136.83880) | 13 m 先に 名前なしの線 | 81 m |
| 線の端の 60 m 以内に別の線 | 北陸 | 名前なし（[way 1238881232](https://www.openstreetmap.org/way/1238881232)） | 154 | [36.99543, 136.83886](https://www.openstreetmap.org/#map=18/36.99543/136.83886) | 13 m 先に 名前なしの線 | 77 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 839633885](https://www.openstreetmap.org/way/839633885)） | 500 | [35.34970, 135.26856](https://www.openstreetmap.org/#map=18/35.34970/135.26856) | 17 m 先に 名前なしの線 | 128 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 839633885](https://www.openstreetmap.org/way/839633885)） | 500 | [35.34987, 135.26619](https://www.openstreetmap.org/#map=18/35.34987/135.26619) | 18 m 先に 名前なしの線 | 136 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 839633886](https://www.openstreetmap.org/way/839633886)） | 500 | [35.35015, 135.26862](https://www.openstreetmap.org/#map=18/35.35015/135.26862) | 18 m 先に 名前なしの線 | 178 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685237](https://www.openstreetmap.org/way/1084685237)） | 500 | [35.55529, 135.97370](https://www.openstreetmap.org/#map=18/35.55529/135.97370) | 9 m 先に 名前なしの線 | 185 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685234](https://www.openstreetmap.org/way/1084685234)） | 500 | [35.55547, 135.97378](https://www.openstreetmap.org/#map=18/35.55547/135.97378) | 8 m 先に 名前なしの線 | 175 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685236](https://www.openstreetmap.org/way/1084685236)） | 500 | [35.55553, 135.97381](https://www.openstreetmap.org/#map=18/35.55553/135.97381) | 8 m 先に 名前なしの線 | 172 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685241](https://www.openstreetmap.org/way/1084685241)） | 500 | [35.55558, 135.97114](https://www.openstreetmap.org/#map=18/35.55558/135.97114) | 9 m 先に 名前なしの線 | 167 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685235](https://www.openstreetmap.org/way/1084685235)） | 500 | [35.55560, 135.97384](https://www.openstreetmap.org/#map=18/35.55560/135.97384) | 8 m 先に 名前なしの線 | 168 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685242](https://www.openstreetmap.org/way/1084685242)） | 500 | [35.55566, 135.97118](https://www.openstreetmap.org/#map=18/35.55566/135.97118) | 8 m 先に 名前なしの線 | 159 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084685240](https://www.openstreetmap.org/way/1084685240)） | 500 | [35.55572, 135.97121](https://www.openstreetmap.org/#map=18/35.55572/135.97121) | 8 m 先に 名前なしの線 | 152 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271495](https://www.openstreetmap.org/way/1084271495)） | 500 | [35.55588, 135.97019](https://www.openstreetmap.org/#map=18/35.55588/135.97019) | 8 m 先に 名前なしの線 | 130 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271494](https://www.openstreetmap.org/way/1084271494)） | 500 | [35.55595, 135.97022](https://www.openstreetmap.org/#map=18/35.55595/135.97022) | 8 m 先に 名前なしの線 | 128 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544719](https://www.openstreetmap.org/way/1083544719)） | 500 | [35.55595, 135.96967](https://www.openstreetmap.org/#map=18/35.55595/135.96967) | 8 m 先に 名前なしの線 | 92 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544720](https://www.openstreetmap.org/way/1083544720)） | 500 | [35.55598, 135.96959](https://www.openstreetmap.org/#map=18/35.55598/135.96959) | 8 m 先に 名前なしの線 | 86 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544721](https://www.openstreetmap.org/way/1083544721)） | 500 | [35.55600, 135.96951](https://www.openstreetmap.org/#map=18/35.55600/135.96951) | 8 m 先に 名前なしの線 | 79 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271493](https://www.openstreetmap.org/way/1084271493)） | 500 | [35.55602, 135.97025](https://www.openstreetmap.org/#map=18/35.55602/135.97025) | 8 m 先に 名前なしの線 | 126 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271495](https://www.openstreetmap.org/way/1084271495)） | 500 | [35.55611, 135.96945](https://www.openstreetmap.org/#map=18/35.55611/135.96945) | 8 m 先に 名前なしの線 | 66 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544713](https://www.openstreetmap.org/way/1083544713)） | 500 | [35.55614, 135.97018](https://www.openstreetmap.org/#map=18/35.55614/135.97018) | 8 m 先に 名前なしの線 | 114 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 829610478](https://www.openstreetmap.org/way/829610478)） | 500 | [35.55616, 135.97010](https://www.openstreetmap.org/#map=18/35.55616/135.97010) | 8 m 先に 名前なしの線 | 106 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271494](https://www.openstreetmap.org/way/1084271494)） | 500 | [35.55618, 135.96948](https://www.openstreetmap.org/#map=18/35.55618/135.96948) | 8 m 先に 名前なしの線 | 62 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271492](https://www.openstreetmap.org/way/1084271492)） | 500 | [35.55618, 135.97033](https://www.openstreetmap.org/#map=18/35.55618/135.97033) | 8 m 先に 名前なしの線 | 124 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544712](https://www.openstreetmap.org/way/1083544712)） | 500 | [35.55619, 135.97002](https://www.openstreetmap.org/#map=18/35.55619/135.97002) | 8 m 先に 名前なしの線 | 98 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271493](https://www.openstreetmap.org/way/1084271493)） | 500 | [35.55624, 135.96951](https://www.openstreetmap.org/#map=18/35.55624/135.96951) | 8 m 先に 名前なしの線 | 58 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271491](https://www.openstreetmap.org/way/1084271491)） | 500 | [35.55625, 135.97036](https://www.openstreetmap.org/#map=18/35.55625/135.97036) | 8 m 先に 名前なしの線 | 124 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271490](https://www.openstreetmap.org/way/1084271490)） | 500 | [35.55632, 135.97039](https://www.openstreetmap.org/#map=18/35.55632/135.97039) | 8 m 先に 名前なしの線 | 124 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271489](https://www.openstreetmap.org/way/1084271489)） | 500 | [35.55672, 135.96973](https://www.openstreetmap.org/#map=18/35.55672/135.96973) | 8 m 先に 名前なしの線 | 61 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271488](https://www.openstreetmap.org/way/1084271488)） | 500 | [35.55679, 135.96976](https://www.openstreetmap.org/#map=18/35.55679/135.96976) | 8 m 先に 名前なしの線 | 65 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1084271487](https://www.openstreetmap.org/way/1084271487)） | 500 | [35.55685, 135.96980](https://www.openstreetmap.org/#map=18/35.55685/135.96980) | 8 m 先に 名前なしの線 | 71 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544719](https://www.openstreetmap.org/way/1083544719)） | 500 | [35.55686, 135.97009](https://www.openstreetmap.org/#map=18/35.55686/135.97009) | 8 m 先に 名前なしの線 | 96 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544720](https://www.openstreetmap.org/way/1083544720)） | 500 | [35.55689, 135.97001](https://www.openstreetmap.org/#map=18/35.55689/135.97001) | 8 m 先に 名前なしの線 | 90 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1083544721](https://www.openstreetmap.org/way/1083544721)） | 500 | [35.55691, 135.96993](https://www.openstreetmap.org/#map=18/35.55691/135.96993) | 8 m 先に 名前なしの線 | 84 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 839633884](https://www.openstreetmap.org/way/839633884)） | 275 | [35.35223, 135.26689](https://www.openstreetmap.org/#map=18/35.35223/135.26689) | 11 m 先に 名前なしの線 | 147 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 829610443](https://www.openstreetmap.org/way/829610443)） | 275 | [35.70364, 135.96415](https://www.openstreetmap.org/#map=18/35.70364/135.96415) | 31 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 829610444](https://www.openstreetmap.org/way/829610444)） | 275 | [35.70377, 135.96385](https://www.openstreetmap.org/#map=18/35.70377/135.96385) | 31 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1201727821](https://www.openstreetmap.org/way/1201727821)） | 154 | [34.73943, 135.58949](https://www.openstreetmap.org/#map=18/34.73943/135.58949) | 33 m 先に 本町北線;古川橋豊里町線 | 1 m |
| 線の端の 60 m 以内に別の線 | 関西 | 名前なし（[way 1201727820](https://www.openstreetmap.org/way/1201727820)） | 154 | [34.73968, 135.58914](https://www.openstreetmap.org/#map=18/34.73968/135.58914) | 42 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 九州 | 新鹿児島線（[way 700628504](https://www.openstreetmap.org/way/700628504)） | 220 | [31.85623, 130.19986](https://www.openstreetmap.org/#map=18/31.85623/130.19986) | 35 m 先に 川内火力線 | 1 m |
| 線の端の 60 m 以内に別の線 | 九州 | 新鹿児島線（[way 405699053](https://www.openstreetmap.org/way/405699053)） | 220 | [31.85636, 130.19993](https://www.openstreetmap.org/#map=18/31.85636/130.19993) | 19 m 先に 川内火力線 | 0 m |
| 線の端の 60 m 以内に別の線 | 九州 | 川内火力線（[way 700628501](https://www.openstreetmap.org/way/700628501)） | 220 | [31.85652, 130.20000](https://www.openstreetmap.org/#map=18/31.85652/130.20000) | 19 m 先に 新鹿児島線 | 1 m |
| 線の端の 60 m 以内に別の線 | 九州 | 川内火力線（[way 700628502](https://www.openstreetmap.org/way/700628502)） | 220 | [31.85667, 130.20004](https://www.openstreetmap.org/#map=18/31.85667/130.20004) | 36 m 先に 新鹿児島線 | 0 m |
| 線の端の 60 m 以内に別の線 | 九州 | 松島火力南線（[way 238176475](https://www.openstreetmap.org/way/238176475)） | 220 | [32.94164, 129.59627](https://www.openstreetmap.org/#map=18/32.94164/129.59627) | 42 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 九州 | 名前なし（[way 743584646](https://www.openstreetmap.org/way/743584646)） | 220 | [32.94175, 129.59670](https://www.openstreetmap.org/#map=18/32.94175/129.59670) | 42 m 先に 松島火力南線 | 0 m |
| 線の端の 60 m 以内に別の線 | 九州 | 名前なし（[way 219971749](https://www.openstreetmap.org/way/219971749)） | 220 | [33.49093, 130.62149](https://www.openstreetmap.org/#map=18/33.49093/130.62149) | 46 m 先に 筑豊線 | 45 m |
| 線の端の 60 m 以内に別の線 | 九州 | 筑豊線（[way 219568500](https://www.openstreetmap.org/way/219568500)） | 220 | [33.49128, 130.62125](https://www.openstreetmap.org/#map=18/33.49128/130.62125) | 46 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 四国 | 名前なし（[way 1191968009](https://www.openstreetmap.org/way/1191968009)） | 187 | [34.34429, 133.84349](https://www.openstreetmap.org/#map=18/34.34429/133.84349) | 38 m 先に 名前なしの線 | 118 m |
| 線の端の 60 m 以内に別の線 | 東北 | 阿武隈線（[way 1580336530](https://www.openstreetmap.org/way/1580336530)） | 275 | [36.91684, 140.81407](https://www.openstreetmap.org/#map=18/36.91684/140.81407) | 52 m 先に 勿来幹線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東北 | 勿来幹線（[way 1556490127](https://www.openstreetmap.org/way/1556490127)） | 275 | [36.91718, 140.81367](https://www.openstreetmap.org/#map=18/36.91718/140.81367) | 52 m 先に 阿武隈線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 233174202](https://www.openstreetmap.org/way/233174202)） | 275 | [37.15488, 139.24861](https://www.openstreetmap.org/#map=18/37.15488/139.24861) | 13 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 233174204](https://www.openstreetmap.org/way/233174204)） | 275 | [37.15491, 139.24846](https://www.openstreetmap.org/#map=18/37.15491/139.24846) | 13 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 233174203](https://www.openstreetmap.org/way/233174203)） | 275 | [37.15494, 139.24827](https://www.openstreetmap.org/#map=18/37.15494/139.24827) | 17 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 1088664726](https://www.openstreetmap.org/way/1088664726)） | 154 | [37.01262, 137.79676](https://www.openstreetmap.org/#map=18/37.01262/137.79676) | 41 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 197014850](https://www.openstreetmap.org/way/197014850)） | 154 | [37.48121, 138.86145](https://www.openstreetmap.org/#map=18/37.48121/138.86145) | 3 m 先に 蓮潟B線(7C1) | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 1596145540](https://www.openstreetmap.org/way/1596145540)） | 154 | [37.54391, 139.87598](https://www.openstreetmap.org/#map=18/37.54391/139.87598) | 15 m 先に 名前なしの線 | 14 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 1596145541](https://www.openstreetmap.org/way/1596145541)） | 154 | [37.54392, 139.87614](https://www.openstreetmap.org/#map=18/37.54392/139.87614) | 15 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 829088646](https://www.openstreetmap.org/way/829088646)） | 154 | [38.27264, 140.99209](https://www.openstreetmap.org/#map=18/38.27264/140.99209) | 20 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東北 | 名前なし（[way 829088647](https://www.openstreetmap.org/way/829088647)） | 154 | [38.27442, 140.99226](https://www.openstreetmap.org/#map=18/38.27442/140.99226) | 23 m 先に 名前なしの線 | 198 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340294679](https://www.openstreetmap.org/way/340294679)） | 500 | [35.93018, 139.90987](https://www.openstreetmap.org/#map=18/35.93018/139.90987) | 17 m 先に 名前なしの線 | 199 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340290783](https://www.openstreetmap.org/way/340290783)） | 500 | [36.10470, 139.83424](https://www.openstreetmap.org/#map=18/36.10470/139.83424) | 18 m 先に 名前なしの線 | 148 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340290779](https://www.openstreetmap.org/way/340290779)） | 500 | [36.10480, 139.83458](https://www.openstreetmap.org/#map=18/36.10480/139.83458) | 17 m 先に 名前なしの線 | 116 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340290783](https://www.openstreetmap.org/way/340290783)） | 500 | [36.10934, 139.83220](https://www.openstreetmap.org/#map=18/36.10934/139.83220) | 36 m 先に 名前なしの線 | 174 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340290779](https://www.openstreetmap.org/way/340290779)） | 500 | [36.10943, 139.83259](https://www.openstreetmap.org/#map=18/36.10943/139.83259) | 36 m 先に 名前なしの線 | 141 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1134672259](https://www.openstreetmap.org/way/1134672259)） | 275 | [35.48262, 140.01902](https://www.openstreetmap.org/#map=18/35.48262/140.01902) | 17 m 先に 名前なしの線 | 142 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1134672258](https://www.openstreetmap.org/way/1134672258)） | 275 | [35.48274, 140.01913](https://www.openstreetmap.org/#map=18/35.48274/140.01913) | 17 m 先に 名前なしの線 | 136 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1081097242](https://www.openstreetmap.org/way/1081097242)） | 275 | [35.88682, 140.72996](https://www.openstreetmap.org/#map=18/35.88682/140.72996) | 24 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1081097241](https://www.openstreetmap.org/way/1081097241)） | 275 | [35.88693, 140.73020](https://www.openstreetmap.org/#map=18/35.88693/140.73020) | 24 m 先に 名前なしの線 | 25 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340301063](https://www.openstreetmap.org/way/340301063)） | 275 | [35.93245, 139.91045](https://www.openstreetmap.org/#map=18/35.93245/139.91045) | 47 m 先に 名前なしの線 | 135 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340301076](https://www.openstreetmap.org/way/340301076)） | 275 | [35.93271, 139.90986](https://www.openstreetmap.org/#map=18/35.93271/139.90986) | 47 m 先に 名前なしの線 | 135 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340301062](https://www.openstreetmap.org/way/340301062)） | 275 | [35.93297, 139.90928](https://www.openstreetmap.org/#map=18/35.93297/139.90928) | 46 m 先に 名前なしの線 | 107 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340300426](https://www.openstreetmap.org/way/340300426)） | 275 | [35.93338, 139.90944](https://www.openstreetmap.org/#map=18/35.93338/139.90944) | 8 m 先に 名前なしの線 | 150 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340300421](https://www.openstreetmap.org/way/340300421)） | 275 | [35.93355, 139.90954](https://www.openstreetmap.org/#map=18/35.93355/139.90954) | 10 m 先に 名前なしの線 | 151 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1082612597](https://www.openstreetmap.org/way/1082612597)） | 275 | [35.94004, 140.66198](https://www.openstreetmap.org/#map=18/35.94004/140.66198) | 25 m 先に 住友金属線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340700779](https://www.openstreetmap.org/way/340700779)） | 275 | [36.10485, 139.83375](https://www.openstreetmap.org/#map=18/36.10485/139.83375) | 38 m 先に 名前なしの線 | 180 m |
| 線の端の 60 m 以内に別の線 | 東京 | 新川線（[way 81838531](https://www.openstreetmap.org/way/81838531)） | 154 | [35.52960, 139.68592](https://www.openstreetmap.org/#map=18/35.52960/139.68592) | 45 m 先に 島崎線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東京 | 横浜火力東線7・8L（[way 134772644](https://www.openstreetmap.org/way/134772644)） | 154 | [35.53511, 139.65040](https://www.openstreetmap.org/#map=18/35.53511/139.65040) | 20 m 先に 横浜火力東線5・6L | 54 m |
| 線の端の 60 m 以内に別の線 | 東京 | 横浜火力東線5・6L（[way 134772645](https://www.openstreetmap.org/way/134772645)） | 154 | [35.53527, 139.65049](https://www.openstreetmap.org/#map=18/35.53527/139.65049) | 20 m 先に 横浜火力東線7・8L | 49 m |
| 線の端の 60 m 以内に別の線 | 東京 | 城山線（[way 1025959662](https://www.openstreetmap.org/way/1025959662)） | 154 | [35.58934, 139.28406](https://www.openstreetmap.org/#map=18/35.58934/139.28406) | 0 m 先に 城山線・GLP相模原線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 桜ヶ丘線（[way 37812945](https://www.openstreetmap.org/way/37812945)） | 154 | [35.60631, 139.51011](https://www.openstreetmap.org/#map=18/35.60631/139.51011) | 41 m 先に 生田線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 和田堀線（[way 37814102](https://www.openstreetmap.org/way/37814102)） | 154 | [35.67422, 139.58960](https://www.openstreetmap.org/#map=18/35.67422/139.58960) | 12 m 先に 北烏山線 | 62 m |
| 線の端の 60 m 以内に別の線 | 東京 | 北多摩線（[way 37814060](https://www.openstreetmap.org/way/37814060)） | 154 | [35.67468, 139.58839](https://www.openstreetmap.org/#map=18/35.67468/139.58839) | 20 m 先に 高井戸線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 下総線（[way 1137194991](https://www.openstreetmap.org/way/1137194991)） | 154 | [35.72370, 139.98332](https://www.openstreetmap.org/#map=18/35.72370/139.98332) | 18 m 先に 北船橋線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 北船橋線（[way 1137194992](https://www.openstreetmap.org/way/1137194992)） | 154 | [35.72377, 139.98350](https://www.openstreetmap.org/#map=18/35.72377/139.98350) | 18 m 先に 下総線 | 18 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1139095719](https://www.openstreetmap.org/way/1139095719)） | 154 | [35.76431, 139.87389](https://www.openstreetmap.org/#map=18/35.76431/139.87389) | 11 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1139095718](https://www.openstreetmap.org/way/1139095718)） | 154 | [35.76439, 139.87383](https://www.openstreetmap.org/#map=18/35.76439/139.87383) | 10 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1138582148](https://www.openstreetmap.org/way/1138582148)） | 154 | [35.86841, 139.90421](https://www.openstreetmap.org/#map=18/35.86841/139.90421) | 21 m 先に 北千葉浄水線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1138582147](https://www.openstreetmap.org/way/1138582147)） | 154 | [35.86854, 139.90382](https://www.openstreetmap.org/#map=18/35.86854/139.90382) | 22 m 先に 北千葉浄水線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340300422](https://www.openstreetmap.org/way/340300422)） | 154 | [35.93221, 139.90894](https://www.openstreetmap.org/#map=18/35.93221/139.90894) | 15 m 先に 名前なしの線 | 45 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 340300424](https://www.openstreetmap.org/way/340300424)） | 154 | [35.93233, 139.90901](https://www.openstreetmap.org/#map=18/35.93233/139.90901) | 15 m 先に 名前なしの線 | 50 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1140763570](https://www.openstreetmap.org/way/1140763570)） | 154 | [35.95337, 139.96395](https://www.openstreetmap.org/#map=18/35.95337/139.96395) | 12 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1140763569](https://www.openstreetmap.org/way/1140763569)） | 154 | [35.95344, 139.96404](https://www.openstreetmap.org/#map=18/35.95344/139.96404) | 12 m 先に 名前なしの線 | 11 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1065779751](https://www.openstreetmap.org/way/1065779751)） | 154 | [36.46183, 139.90989](https://www.openstreetmap.org/#map=18/36.46183/139.90989) | 12 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1065779750](https://www.openstreetmap.org/way/1065779750)） | 154 | [36.46184, 139.90976](https://www.openstreetmap.org/#map=18/36.46184/139.90976) | 12 m 先に 名前なしの線 | 12 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1140701482](https://www.openstreetmap.org/way/1140701482)） | 154 | [36.54243, 139.99406](https://www.openstreetmap.org/#map=18/36.54243/139.99406) | 11 m 先に 名前なしの線 | 1 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1140701481](https://www.openstreetmap.org/way/1140701481)） | 154 | [36.54252, 139.99403](https://www.openstreetmap.org/#map=18/36.54252/139.99403) | 11 m 先に 名前なしの線 | 11 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1072562259](https://www.openstreetmap.org/way/1072562259)） | 154 | [36.78533, 139.94699](https://www.openstreetmap.org/#map=18/36.78533/139.94699) | 10 m 先に 名前なしの線 | 0 m |
| 線の端の 60 m 以内に別の線 | 東京 | 名前なし（[way 1072562258](https://www.openstreetmap.org/way/1072562258)） | 154 | [36.78543, 139.94700](https://www.openstreetmap.org/#map=18/36.78543/139.94700) | 10 m 先に 名前なしの線 | 11 m |
| 線の端の 300 m 以内に変電所 | 中部 | 名前なし（[way 177615692](https://www.openstreetmap.org/way/177615692)） | 275 | [35.08196, 136.61782](https://www.openstreetmap.org/#map=18/35.08196/136.61782) | 121 m 先に 西名古屋変電所 | 1 m |
| 線の端の 300 m 以内に変電所 | 中部 | 名前なし（[way 212039849](https://www.openstreetmap.org/way/212039849)） | 275 | [35.50466, 136.87157](https://www.openstreetmap.org/#map=18/35.50466/136.87157) | 99 m 先に 関開閉所 | 0 m |
| 線の端の 300 m 以内に変電所 | 中部 | 碧南岡崎線（[way 102286794](https://www.openstreetmap.org/way/102286794)） | 154 | [34.84271, 136.96496](https://www.openstreetmap.org/#map=18/34.84271/136.96496) | 95 m 先に 川口町五丁目変電所 | 30 m |
| 線の端の 300 m 以内に変電所 | 中部 | 名前なし（[way 209269427](https://www.openstreetmap.org/way/209269427)） | 154 | [35.52037, 137.52353](https://www.openstreetmap.org/#map=18/35.52037/137.52353) | 194 m 先に 落合川 | 101 m |
| 線の端の 300 m 以内に変電所 | 中国 | 名前なし（[way 318438197](https://www.openstreetmap.org/way/318438197)） | 220 | [33.96781, 131.16703](https://www.openstreetmap.org/#map=18/33.96781/131.16703) | 48 m 先に 新小野田変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 北海道 | 名前なし（[way 640518256](https://www.openstreetmap.org/way/640518256)） | 275 | [42.61332, 141.80561](https://www.openstreetmap.org/#map=18/42.61332/141.80561) | 198 m 先に 苫小牧市変電所_3 | 12 m |
| 線の端の 300 m 以内に変電所 | 九州 | 苓北火力線・苓北一の勢線（[way 213736246](https://www.openstreetmap.org/way/213736246)） | 500 | [32.48474, 130.04433](https://www.openstreetmap.org/#map=18/32.48474/130.04433) | 57 m 先に 苓北変電所 | 114 m |
| 線の端の 300 m 以内に変電所 | 九州 | 名前なし（[way 704876994](https://www.openstreetmap.org/way/704876994)） | 500 | [33.13411, 131.72736](https://www.openstreetmap.org/#map=18/33.13411/131.72736) | 79 m 先に 東九州変電所 | 134 m |
| 線の端の 300 m 以内に変電所 | 九州 | 東九州幹線（[way 180914523](https://www.openstreetmap.org/way/180914523)） | 500 | [33.13531, 131.72754](https://www.openstreetmap.org/#map=18/33.13531/131.72754) | 96 m 先に 東九州変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 九州 | 新鹿児島線（[way 237473951](https://www.openstreetmap.org/way/237473951)） | 220 | [31.53681, 130.46348](https://www.openstreetmap.org/#map=18/31.53681/130.46348) | 61 m 先に 新鹿児島変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 九州 | 名前なし（[way 239770590](https://www.openstreetmap.org/way/239770590)） | 220 | [32.74501, 129.91324](https://www.openstreetmap.org/#map=18/32.74501/129.91324) | 91 m 先に 長崎変電所 | 1 m |
| 線の端の 300 m 以内に変電所 | 東北 | 名前なし（[way 216481004](https://www.openstreetmap.org/way/216481004)） | 220 | [37.42448, 138.59910](https://www.openstreetmap.org/#map=18/37.42448/138.59910) | 177 m 先に 名前なしの変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 東北 | 名前なし（[way 318302343](https://www.openstreetmap.org/way/318302343)） | 154 | [37.15388, 138.27674](https://www.openstreetmap.org/#map=18/37.15388/138.27674) | 97 m 先に 上越変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 東北 | 名前なし（[way 319135065](https://www.openstreetmap.org/way/319135065)） | 154 | [37.16017, 138.74665](https://www.openstreetmap.org/#map=18/37.16017/138.74665) | 53 m 先に 名前なしの変電所 | 0 m |
| 線の端の 300 m 以内に変電所 | 東京 | 千葉火力線1・2L（[way 156332175](https://www.openstreetmap.org/way/156332175)） | 275 | [35.56433, 140.11276](https://www.openstreetmap.org/#map=18/35.56433/140.11276) | 44 m 先に 新浜町変電所 | 107 m |
| 線の端の 300 m 以内に変電所 | 東京 | 東富士線（[way 726559377](https://www.openstreetmap.org/way/726559377)） | 154 | [35.13872, 138.87821](https://www.openstreetmap.org/#map=18/35.13872/138.87821) | 77 m 先に 駿東変電所 | 113 m |
| 線の端の 300 m 以内に変電所 | 東京 | ちば野菊の里浄水場線（[way 1035805907](https://www.openstreetmap.org/way/1035805907)） | 154 | [35.75619, 139.89115](https://www.openstreetmap.org/#map=18/35.75619/139.89115) | 200 m 先に 矢切変電所 | 98 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 179417719](https://www.openstreetmap.org/way/179417719)） | 275 | [34.98921, 136.84431](https://www.openstreetmap.org/#map=18/34.98921/136.84431) | — | 89 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 253528811](https://www.openstreetmap.org/way/253528811)） | 275 | [35.04169, 136.90122](https://www.openstreetmap.org/#map=18/35.04169/136.90122) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 622454358](https://www.openstreetmap.org/way/622454358)） | 275 | [35.13530, 136.57610](https://www.openstreetmap.org/#map=18/35.13530/136.57610) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 170366049](https://www.openstreetmap.org/way/170366049)） | 275 | [35.13692, 137.01156](https://www.openstreetmap.org/#map=18/35.13692/137.01156) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 632100416](https://www.openstreetmap.org/way/632100416)） | 275 | [35.14282, 136.56028](https://www.openstreetmap.org/#map=18/35.14282/136.56028) | — | 1 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 211909768](https://www.openstreetmap.org/way/211909768)） | 275 | [35.17612, 136.81641](https://www.openstreetmap.org/#map=18/35.17612/136.81641) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 1028287078](https://www.openstreetmap.org/way/1028287078)） | 275 | [36.21914, 136.88126](https://www.openstreetmap.org/#map=18/36.21914/136.88126) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 199544553](https://www.openstreetmap.org/way/199544553)） | 275 | [37.20370, 138.28081](https://www.openstreetmap.org/#map=18/37.20370/138.28081) | — | 1 m |
| 線の端が何もない所で終わる | 中部 | 電発尾鷲連絡線（[way 445839393](https://www.openstreetmap.org/way/445839393)） | 154 | [34.06710, 136.17745](https://www.openstreetmap.org/#map=18/34.06710/136.17745) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 210090105](https://www.openstreetmap.org/way/210090105)） | 154 | [34.78731, 138.04215](https://www.openstreetmap.org/#map=18/34.78731/138.04215) | — | 279 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 1165383734](https://www.openstreetmap.org/way/1165383734)） | 154 | [34.87115, 136.52069](https://www.openstreetmap.org/#map=18/34.87115/136.52069) | — | 1 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 204310099](https://www.openstreetmap.org/way/204310099)） | 154 | [34.97159, 137.12558](https://www.openstreetmap.org/#map=18/34.97159/137.12558) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 192565281](https://www.openstreetmap.org/way/192565281)） | 154 | [34.98449, 137.90252](https://www.openstreetmap.org/#map=18/34.98449/137.90252) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 192745035](https://www.openstreetmap.org/way/192745035)） | 154 | [35.45395, 137.13494](https://www.openstreetmap.org/#map=18/35.45395/137.13494) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 209429365](https://www.openstreetmap.org/way/209429365)） | 154 | [35.69595, 137.74729](https://www.openstreetmap.org/#map=18/35.69595/137.74729) | — | 1 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 814581988](https://www.openstreetmap.org/way/814581988)） | 154 | [36.00573, 137.29472](https://www.openstreetmap.org/#map=18/36.00573/137.29472) | — | 0 m |
| 線の端が何もない所で終わる | 中部 | 名前なし（[way 815037707](https://www.openstreetmap.org/way/815037707)） | 154 | [36.15360, 137.23840](https://www.openstreetmap.org/#map=18/36.15360/137.23840) | — | 1 m |
| 線の端が何もない所で終わる | 中国 | 名前なし（[way 185941787](https://www.openstreetmap.org/way/185941787)） | 220 | [34.44514, 132.87067](https://www.openstreetmap.org/#map=18/34.44514/132.87067) | — | 67 m |
| 線の端が何もない所で終わる | 中国 | 名前なし（[way 151462889](https://www.openstreetmap.org/way/151462889)） | 220 | [34.44520, 132.76022](https://www.openstreetmap.org/#map=18/34.44520/132.76022) | — | 0 m |
| 線の端が何もない所で終わる | 北海道 | 京極幹線（[way 624389505](https://www.openstreetmap.org/way/624389505)） | 275 | [42.93764, 140.97134](https://www.openstreetmap.org/#map=18/42.93764/140.97134) | — | 0 m |
| 線の端が何もない所で終わる | 北陸 | 名前なし（[way 1239633349](https://www.openstreetmap.org/way/1239633349)） | 154 | [36.47665, 137.18773](https://www.openstreetmap.org/#map=18/36.47665/137.18773) | — | 0 m |
| 線の端が何もない所で終わる | 北陸 | 名前なし（[way 547580179](https://www.openstreetmap.org/way/547580179)） | 154 | [36.53719, 137.43834](https://www.openstreetmap.org/#map=18/36.53719/137.43834) | — | 0 m |
| 線の端が何もない所で終わる | 北陸 | 名前なし（[way 1256591815](https://www.openstreetmap.org/way/1256591815)） | 154 | [36.59514, 136.68648](https://www.openstreetmap.org/#map=18/36.59514/136.68648) | — | 0 m |
| 線の端が何もない所で終わる | 北陸 | 名前なし（[way 976024184](https://www.openstreetmap.org/way/976024184)） | 154 | [36.78578, 137.06422](https://www.openstreetmap.org/#map=18/36.78578/137.06422) | — | 0 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 324539814](https://www.openstreetmap.org/way/324539814)） | 500 | [35.52424, 135.34489](https://www.openstreetmap.org/#map=18/35.52424/135.34489) | — | 1 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 1301298483](https://www.openstreetmap.org/way/1301298483)） | 275 | [34.73210, 134.81509](https://www.openstreetmap.org/#map=18/34.73210/134.81509) | — | 0 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 1301298483](https://www.openstreetmap.org/way/1301298483)） | 275 | [34.73686, 134.80095](https://www.openstreetmap.org/#map=18/34.73686/134.80095) | — | 0 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 320444666](https://www.openstreetmap.org/way/320444666)） | 275 | [35.55898, 135.25380](https://www.openstreetmap.org/#map=18/35.55898/135.25380) | — | 0 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 159659128](https://www.openstreetmap.org/way/159659128)） | 154 | [34.61094, 135.60843](https://www.openstreetmap.org/#map=18/34.61094/135.60843) | — | 0 m |
| 線の端が何もない所で終わる | 関西 | 名前なし（[way 159036312](https://www.openstreetmap.org/way/159036312)） | 154 | [34.69817, 135.44842](https://www.openstreetmap.org/#map=18/34.69817/135.44842) | — | 0 m |
| 線の端が何もない所で終わる | 九州 | 川内原子力線（[way 1525026888](https://www.openstreetmap.org/way/1525026888)） | 500 | [31.83313, 130.19523](https://www.openstreetmap.org/#map=18/31.83313/130.19523) | — | 1 m |
| 線の端が何もない所で終わる | 九州 | 川内原子力線（[way 1525026888](https://www.openstreetmap.org/way/1525026888)） | 500 | [31.83344, 130.19521](https://www.openstreetmap.org/#map=18/31.83344/130.19521) | — | 35 m |
| 線の端が何もない所で終わる | 九州 | 松浦火力線（[way 176776864](https://www.openstreetmap.org/way/176776864)） | 500 | [33.34857, 129.68433](https://www.openstreetmap.org/#map=18/33.34857/129.68433) | — | 0 m |
| 線の端が何もない所で終わる | 九州 | 大分製鉄線（[way 1517875990](https://www.openstreetmap.org/way/1517875990)） | 220 | [33.25342, 131.65292](https://www.openstreetmap.org/#map=18/33.25342/131.65292) | — | 0 m |
| 線の端が何もない所で終わる | 九州 | 大分製鉄線（[way 1517875990](https://www.openstreetmap.org/way/1517875990)） | 220 | [33.25358, 131.65289](https://www.openstreetmap.org/#map=18/33.25358/131.65289) | — | 18 m |
| 線の端が何もない所で終わる | 九州 | 山家鳥栖線（[way 173296915](https://www.openstreetmap.org/way/173296915)） | 220 | [33.45774, 130.51630](https://www.openstreetmap.org/#map=18/33.45774/130.51630) | — | 0 m |
| 線の端が何もない所で終わる | 九州 | 新日鉄戸畑線（[way 1511503197](https://www.openstreetmap.org/way/1511503197)） | 220 | [33.90402, 130.82575](https://www.openstreetmap.org/#map=18/33.90402/130.82575) | — | 0 m |
| 線の端が何もない所で終わる | 四国 | 名前なし（[way 466221560](https://www.openstreetmap.org/way/466221560)） | 500 | [33.86073, 134.65037](https://www.openstreetmap.org/#map=18/33.86073/134.65037) | — | 1 m |
| 線の端が何もない所で終わる | 四国 | 名前なし（[way 661745203](https://www.openstreetmap.org/way/661745203)） | 187 | [34.12649, 133.66559](https://www.openstreetmap.org/#map=18/34.12649/133.66559) | — | 0 m |
| 線の端が何もない所で終わる | 四国 | 名前なし（[way 1191968009](https://www.openstreetmap.org/way/1191968009)） | 187 | [34.34905, 133.85256](https://www.openstreetmap.org/#map=18/34.34905/133.85256) | — | 1 m |
| 線の端が何もない所で終わる | 東北 | 阿武隈線（[way 1580336530](https://www.openstreetmap.org/way/1580336530)） | 275 | [36.91677, 140.81433](https://www.openstreetmap.org/#map=18/36.91677/140.81433) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 勿来幹線（[way 1556490127](https://www.openstreetmap.org/way/1556490127)） | 275 | [36.91725, 140.81341](https://www.openstreetmap.org/#map=18/36.91725/140.81341) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 1042235622](https://www.openstreetmap.org/way/1042235622)） | 275 | [38.66275, 140.90429](https://www.openstreetmap.org/#map=18/38.66275/140.90429) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 青海線（[way 618356286](https://www.openstreetmap.org/way/618356286)） | 154 | [37.01336, 137.79650](https://www.openstreetmap.org/#map=18/37.01336/137.79650) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 319098732](https://www.openstreetmap.org/way/319098732)） | 154 | [37.18137, 138.33216](https://www.openstreetmap.org/#map=18/37.18137/138.33216) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 1584367109](https://www.openstreetmap.org/way/1584367109)） | 154 | [37.68086, 140.34024](https://www.openstreetmap.org/#map=18/37.68086/140.34024) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 170197075](https://www.openstreetmap.org/way/170197075)） | 154 | [37.94403, 139.08222](https://www.openstreetmap.org/#map=18/37.94403/139.08222) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 103760550](https://www.openstreetmap.org/way/103760550)） | 154 | [38.26415, 141.01819](https://www.openstreetmap.org/#map=18/38.26415/141.01819) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 769008376](https://www.openstreetmap.org/way/769008376)） | 154 | [38.44990, 140.04689](https://www.openstreetmap.org/#map=18/38.44990/140.04689) | — | 0 m |
| 線の端が何もない所で終わる | 東北 | 名前なし（[way 721658981](https://www.openstreetmap.org/way/721658981)） | 154 | [39.26953, 141.86826](https://www.openstreetmap.org/#map=18/39.26953/141.86826) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 神流川線（[way 563756739](https://www.openstreetmap.org/way/563756739)） | 500 | [36.03395, 138.70539](https://www.openstreetmap.org/#map=18/36.03395/138.70539) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 住友金属線（[way 1082612596](https://www.openstreetmap.org/way/1082612596)） | 275 | [35.94174, 140.66346](https://www.openstreetmap.org/#map=18/35.94174/140.66346) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 常陸那珂火力線（[way 103827618](https://www.openstreetmap.org/way/103827618)） | 275 | [36.43570, 140.60958](https://www.openstreetmap.org/#map=18/36.43570/140.60958) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 東海原子力線（[way 658373455](https://www.openstreetmap.org/way/658373455)） | 275 | [36.46754, 140.60513](https://www.openstreetmap.org/#map=18/36.46754/140.60513) | — | 1 m |
| 線の端が何もない所で終わる | 東京 | 名前なし（[way 315662818](https://www.openstreetmap.org/way/315662818)） | 275 | [36.48431, 137.71842](https://www.openstreetmap.org/#map=18/36.48431/137.71842) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 旭硝子千葉線（[way 1133622347](https://www.openstreetmap.org/way/1133622347)） | 154 | [35.53324, 140.08849](https://www.openstreetmap.org/#map=18/35.53324/140.08849) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 柿生線;川崎火力線（[way 77166686](https://www.openstreetmap.org/way/77166686)） | 154 | [35.53398, 139.67178](https://www.openstreetmap.org/#map=18/35.53398/139.67178) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 東海鳥屋線（建設中）（[way 1220959276](https://www.openstreetmap.org/way/1220959276)） | 154 | [35.55212, 139.25576](https://www.openstreetmap.org/#map=18/35.55212/139.25576) | — | 585 m |
| 線の端が何もない所で終わる | 東京 | 戸越線（[way 90836518](https://www.openstreetmap.org/way/90836518)） | 154 | [35.59404, 139.64484](https://www.openstreetmap.org/#map=18/35.59404/139.64484) | — | 1 m |
| 線の端が何もない所で終わる | 東京 | 戸越線（[way 90836518](https://www.openstreetmap.org/way/90836518)） | 154 | [35.59746, 139.64763](https://www.openstreetmap.org/#map=18/35.59746/139.64763) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 桜ヶ丘線（[way 36737022](https://www.openstreetmap.org/way/36737022)） | 154 | [35.60838, 139.50903](https://www.openstreetmap.org/#map=18/35.60838/139.50903) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 名前なし（[way 638224923](https://www.openstreetmap.org/way/638224923)） | 154 | [35.78494, 138.42454](https://www.openstreetmap.org/#map=18/35.78494/138.42454) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 名前なし（[way 1140712967](https://www.openstreetmap.org/way/1140712967)） | 154 | [36.18280, 139.87885](https://www.openstreetmap.org/#map=18/36.18280/139.87885) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | コベルコパワー真岡線（[way 1061336374](https://www.openstreetmap.org/way/1061336374)） | 154 | [36.45865, 139.97220](https://www.openstreetmap.org/#map=18/36.45865/139.97220) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 原子力線（[way 1139127266](https://www.openstreetmap.org/way/1139127266)） | 154 | [36.46448, 140.60510](https://www.openstreetmap.org/#map=18/36.46448/140.60510) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 名前なし（[way 1139149695](https://www.openstreetmap.org/way/1139149695)） | 154 | [36.49455, 140.41750](https://www.openstreetmap.org/#map=18/36.49455/140.41750) | — | 0 m |
| 線の端が何もない所で終わる | 東京 | 新里連系線（[way 1149340788](https://www.openstreetmap.org/way/1149340788)） | 154 | [36.63893, 139.81438](https://www.openstreetmap.org/#map=18/36.63893/139.81438) | — | 0 m |

## 正典: 変電所でない点の座標に電圧の違う枝が集まる所（全件）

変圧器なしで電圧は変わらないので、交差しているだけの線か、同じ鉄塔に載る別の電圧の線とみられる。変電所が OSM に無いだけの所もある。正典では電圧ごとに別の点で、潮流計算の網もここに変圧器を張らない（介入 #57）ので、計算の上でもつながらない。

| 地域 | 電圧 | 枝の名前 | 位置 | 本系統 | 最寄りの変電所 |
|---|---|---|---|---|---|
| 中部 | 77 / 154 kV | 東京製鐵線・田原臨海支線・豊島分岐線・豊島分岐線-2 | [34.68215, 137.28610](https://www.openstreetmap.org/#map=18/34.68215/137.28610) | はい | 中部電力豊島変電所（922 m） |
| 中部 | 77 / 154 kV | 三方原分岐線-2・遠江浜松線・遠江神久呂線-2・遠江神久呂線-3・遠江高塚線 | [34.78419, 137.68478](https://www.openstreetmap.org/#map=18/34.78419/137.68478) | はい | 高丘町変電所（2,371 m） |
| 中部 | 77 / 154 kV | 秋葉浜松線・遠江磐田線・遠江貴布祢線-4 | [34.81200, 137.74154](https://www.openstreetmap.org/#map=18/34.81200/137.74154) | はい | 白昭変電所 154kV（1,235 m） |
| 中部 | 77 / 154 kV | 駿遠志太線-3・駿遠志太線-3;島田志太線-6;志太焼津線-1・駿遠志太線-3;志太焼津線-1 | [34.82282, 138.24366](https://www.openstreetmap.org/#map=18/34.82282/138.24366) | はい | 善左衛門三丁目変電所 77kV（629 m） |
| 中部 | 77 / 154 kV | 中部送電線_467・北勢変電所 (Hokusei Hendensho)~楠町北一色変電所線・大治田町楠-1・大治田町楠-2;塩浜楠-1・楠町北一色変電所~宮東町 | [34.92524, 136.61104](https://www.openstreetmap.org/#map=18/34.92524/136.61104) | はい | 大治田町変電所（1,159 m） |
| 中部 | 77 / 154 kV | 井川清水線・井川清水線-3;清水東清水線-1・清水変電所~富士市変電所線・清水安西線-1・清水東清水線-1 | [35.02586, 138.44805](https://www.openstreetmap.org/#map=18/35.02586/138.44805) | はい | 清水変電所 154kV（1,130 m） |
| 中部 | 77 / 154 kV | 中部電力パワーグリッド 77.0kV線・大高大府-1・東浦大府-3;大高大府-3 | [35.04085, 136.92009](https://www.openstreetmap.org/#map=18/35.04085/136.92009) | はい | 荒尾変電所（946 m） |
| 中部 | 77 / 154 kV | 木場分岐・飛島七宝・飛島名南1,2L-1・飛島名南連絡-2・飛島名南連絡-3・飛島蟹江-4 | [35.06313, 136.81745](https://www.openstreetmap.org/#map=18/35.06313/136.81745) | はい | 木場変電所（796 m） |
| 中部 | 77 / 154 kV | 多度分岐-2・西名古屋町屋・関西幹線 | [35.09396, 136.63173](https://www.openstreetmap.org/#map=18/35.09396/136.63173) | はい | 大山田変電所（773 m） |
| 中部 | 77 / 154 kV | 北豊田日進;北豊田名北-1・瀬戸分岐-1・猿投日進-3・猿投日進-4 | [35.12881, 137.08835](https://www.openstreetmap.org/#map=18/35.12881/137.08835) | はい | 三好ヶ丘変電所（1,651 m） |
| 中部 | 77 / 154 kV | 中部送電線_300・富士川宍原線-2・富士市変電所~Suruga線・東海鉄道岩渕線 | [35.13483, 138.60596](https://www.openstreetmap.org/#map=18/35.13483/138.60596) | はい | 富士市変電所 77kV（560 m） |
| 中部 | 77 / 154 kV | 岩渕-沼津線・東海鉄道岩渕線・東清水富士川南線-4;東清水富士川北線-5;富士川宍原線-2 | [35.13521, 138.60953](https://www.openstreetmap.org/#map=18/35.13521/138.60953) | はい | 富士市変電所 77kV（233 m） |
| 中部 | 77 / 154 kV | 七宝津島-1・七宝津島-2・七宝西尾張線 (Shippō Nishi-Owari Sen)・稲沢分岐-1・西尾張稲沢線 (Nishi-Owari Inazawa | [35.17011, 136.74364](https://www.openstreetmap.org/#map=18/35.17011/136.74364) | はい | 立込町三丁目変電所（1,253 m） |
| 中部 | 77 / 154 kV | chubu_line_1043・chubu_line_955・犬山上末連絡-1・電源名古屋岩倉線 | [35.31907, 136.97025](https://www.openstreetmap.org/#map=18/35.31907/136.97025) | はい | 桃花台変電所（1,441 m） |
| 中部 | 77 / 154 kV | 南大垣青柳線-4;南大垣青柳線-2;大垣青柳線-0・大垣青野線-1・東海幹線 (Tōkai-kansen) | [35.38206, 136.60285](https://www.openstreetmap.org/#map=18/35.38206/136.60285) | はい | 大垣変電所 (Ogaki Hendensho) 77kV（860 m） |
| 中部 | 77 / 154 kV | 南大垣大垣線;上面南大垣線-0・大垣上面線-1・大垣穂積線-1・西濃大垣線 | [35.38637, 136.61759](https://www.openstreetmap.org/#map=18/35.38637/136.61759) | はい | 大垣変電所 (Ogaki Hendensho) 154kV（557 m） |
| 中部 | 77 / 154 kV | 大垣穂積線-2・大垣穂積線-3・日置江分岐線・西濃加納線・西濃大垣線 | [35.40098, 136.67059](https://www.openstreetmap.org/#map=18/35.40098/136.67059) | はい | 穂積変電所（2,139 m） |
| 中部 | 77 / 154 kV | chubu_line_1058・中信木曽福島・字渡島変電所~読書水力発電所線・読書水力発電所~字渡島変電所線 | [35.59644, 137.59473](https://www.openstreetmap.org/#map=18/35.59644/137.59473) | はい | 字渡島変電所（685 m） |
| 中国 | 110 / 220 kV | 中国電力ネットワーク 220.0kV線・新広島変電所~本町四丁目変電所線・新広島連絡線・西高屋支線 | [34.45718, 132.74355](https://www.openstreetmap.org/#map=18/34.45718/132.74355) | はい | 西条変電所（3,290 m） |
| 中国 | 66 / 110 kV | 中国送電線_399・高梁支線・高梁有漢線 | [34.77657, 133.62503](https://www.openstreetmap.org/#map=18/34.77657/133.62503) | はい | 高梁変電所 66kV（1,096 m） |
| 北海道 | 33 / 66 kV | 江差線・江差線;鰔川線・石崎線・鰔川線 | [41.87290, 140.14382](https://www.openstreetmap.org/#map=18/41.87290/140.14382) | はい | 江差変電所 66kV（345 m） |
| 北海道 | 33 / 66 kV | 幌満第2線・幌満第二線・浦河東線・浦河東線;幌満第二線 | [42.08348, 143.03947](https://www.openstreetmap.org/#map=18/42.08348/143.03947) | はい | 幌満変電所 33kV（599 m） |
| 北海道 | 33 / 66 kV | 富川線・富川線;振内線;岩清水線;日高線・岩清水線・岩清水線;日高線・振内線 | [42.52748, 142.03377](https://www.openstreetmap.org/#map=18/42.52748/142.03377) | はい | 富川変電所 33kV（455 m） |
| 北海道 | 66 / 110 kV | leadin・上川線・北海道電力ネットワーク 66.0kV線 | [43.84035, 142.71094](https://www.openstreetmap.org/#map=18/43.84035/142.71094) | はい | 安足間変電所 110kV（166 m） |
| 北陸 | 77 / 154 kV | 松任久常線(#19~)・松任久常線(~#19)・笠間線 | [36.49432, 136.53718](https://www.openstreetmap.org/#map=18/36.49432/136.53718) | はい | 川北変電所（3,179 m） |
| 関西 | 22 / 77 kV | 佐野線・泉南佐野線・泉南南大阪線 | [34.38934, 135.36652](https://www.openstreetmap.org/#map=18/34.38934/135.36652) | はい | 久保変電所（690 m） |
| 関西 | 22 / 77 kV | 南河内喜志線・南河内喜志線;南河内道明寺線・南河内道明寺線 | [34.54220, 135.61675](https://www.openstreetmap.org/#map=18/34.54220/135.61675) | はい | 古市五丁目変電所（1,116 m） |
| 関西 | 77 / 154 kV | 堺港新生駒線;堺港八尾線・堺港松屋線・堺港長曽根線・泉北線・竜神線 | [34.56156, 135.44810](https://www.openstreetmap.org/#map=18/34.56156/135.44810) | はい | 石津西町変電所（467 m） |
| 関西 | 77 / 154 kV | 加美東六丁目変電所~八尾変電所線・堺港八尾線・金田線 | [34.61545, 135.57096](https://www.openstreetmap.org/#map=18/34.61545/135.57096) | はい | 長吉変電所（1,091 m） |
| 関西 | 22 / 77 kV | 奈良東線;新奈良奈良連絡線・奈良東線;櫟本線・関西幹線;櫟本線 | [34.62485, 135.80334](https://www.openstreetmap.org/#map=18/34.62485/135.80334) | はい | 新奈良変電所 77kV（653 m） |
| 関西 | 22 / 77 kV | 大蔵谷線;有瀬舞子線・大蔵谷線;舞子線;須磨線3/4L;須磨線1/2L・須磨線3/4L;須磨線1/2L | [34.67038, 135.08278](https://www.openstreetmap.org/#map=18/34.67038/135.08278) | はい | 名谷変電所（1,386 m） |
| 関西 | 77 / 275 kV | ;高砂臨海線 | [34.74465, 134.78450](https://www.openstreetmap.org/#map=18/34.74465/134.78450) | はい | 荒井変電所 22kV（2,130 m） |
| 関西 | 77 / 275 kV | ;高砂臨海線・送電線・高砂臨海線 | [34.74559, 134.77869](https://www.openstreetmap.org/#map=18/34.74559/134.77869) | はい | 高砂変電所 77kV（1,781 m） |
| 関西 | 77 / 275 kV | 姫路市変電所~飾磨区中島変電所線・送電線・関西電力送配電 77.0kV線・飾磨港線 | [34.77627, 134.67255](https://www.openstreetmap.org/#map=18/34.77627/134.67255) | はい | 姫路市変電所_2 275kV（414 m） |
| 関西 | 77 / 275 kV | 南姫路線・関西電力送配電 275.0kV線・関西電力送配電 77.0kV線 | [34.78281, 134.67864](https://www.openstreetmap.org/#map=18/34.78281/134.67864) | はい | 飾磨区中島変電所（323 m） |
| 関西 | 77 / 275 kV | 小曽根千里丘線・西大阪小曽根線、小曽根支線 | [34.78705, 135.51894](https://www.openstreetmap.org/#map=18/34.78705/135.51894) | はい | 関西電力 佐井寺変電所（1,067 m） |
| 関西 | 77 / 275 kV | 小曽根千里丘線・西大阪小曽根線、小曽根支線 | [34.78709, 135.51896](https://www.openstreetmap.org/#map=18/34.78709/135.51896) | はい | 関西電力 佐井寺変電所（1,065 m） |
| 関西 | 22 / 77 kV | 山口支線・有馬大池線・神戸三田線、有馬大池線 | [34.82215, 135.24994](https://www.openstreetmap.org/#map=18/34.82215/135.24994) | はい | 山口町金仙寺二丁目変電所 154kV（242 m） |
| 関西 | 22 / 77 kV | 淀川神足線・高槻上牧線・高槻支線 | [34.85860, 135.63464](https://www.openstreetmap.org/#map=18/34.85860/135.63464) | はい | 高槻変電所 22kV（754 m） |
| 関西 | 77 / 154 kV | 北大阪富田線・北大阪小曽根線・豊崎線・豊崎線;北大阪小曽根線 | [34.86915, 135.56749](https://www.openstreetmap.org/#map=18/34.86915/135.56749) | はい | 北大阪変電所 154kV（1,496 m） |
| 関西 | 22 / 77 kV | 勧進橋東線;横大路勧進橋線・深草支線・深草東支線 | [34.95037, 135.75502](https://www.openstreetmap.org/#map=18/34.95037/135.75502) | はい | 深草変電所 77kV（193 m） |
| 関西 | 77 / 154 kV | 西京都円町線・西京都向日町線・西院線・関西電力送配電 77.0kV線 | [34.96020, 135.70966](https://www.openstreetmap.org/#map=18/34.96020/135.70966) | はい | 向日町変電所 154kV（677 m） |
| 関西 | 77 / 154 kV | 大塚線・木幡新山科線・湖南新山科線;大塚線・高島線 | [34.96692, 135.83456](https://www.openstreetmap.org/#map=18/34.96692/135.83456) | はい | 大塚変電所（1,866 m） |
| 関西 | 77 / 154 kV | 堅田線・荒神口支線・蹴上線 | [35.00481, 135.83440](https://www.openstreetmap.org/#map=18/35.00481/135.83440) | はい | 大塚変電所（2,358 m） |
| 九州 | 66 / 110 kV | 九州電力送配電 110.0kV線・大王町一丁目変電所~船場町変電所線・日向変電所~大王町一丁目変電所線・船場町変電所~大王町一丁目変電所線 | [32.44129, 131.63742](https://www.openstreetmap.org/#map=18/32.44129/131.63742) | はい | 大王町一丁目変電所（871 m） |
| 九州 | 66 / 220 kV | kyushu_line_1532・南苅田北九州線・南苅田北九州線/苅田行橋線 | [33.78614, 130.99306](https://www.openstreetmap.org/#map=18/33.78614/130.99306) | はい | kyushu_sub_776（303 m） |
| 四国 | 66 / 187 kV | 四国電力送配電 187.0kV線・広野線・蔭平線 | [33.80365, 134.29422](https://www.openstreetmap.org/#map=18/33.80365/134.29422) | はい | 大殿変電所 66kV（161 m） |
| 四国 | 66 / 187 kV | 四国電力送配電 66.0kV線・西条火力線・西条火力線;西条喜多川線 | [33.92917, 133.16765](https://www.openstreetmap.org/#map=18/33.92917/133.16765) | はい | 喜多川変電所_2 187kV（278 m） |
| 東北 | 66 / 500 kV | 富岡線 / 岩井戸線・東京電力パワーグリッド 500.0kV線・東北電力ネットワーク 66.0kV線 | [37.31621, 141.01679](https://www.openstreetmap.org/#map=18/37.31621/141.01679) | はい | 楢葉町変電所 500kV（341 m） |
| 東北 | 66 / 154 kV | 南仙台線・南仙台線;福田町線・福田町線・蒲生支線 | [38.24220, 140.96369](https://www.openstreetmap.org/#map=18/38.24220/140.96369) | はい | 東若林変電所 66kV（1,261 m） |
| 東京 | 22 / 66 kV | クボタ小田原線・印刷局線 | [35.27619, 139.19166](https://www.openstreetmap.org/#map=18/35.27619/139.19166) | いいえ | 国府津変電所（480 m） |
| 東京 | 22 / 66 kV | 中井線・西湘線・西湘線; 二宮線 | [35.31558, 139.26410](https://www.openstreetmap.org/#map=18/35.31558/139.26410) | はい | 国府新宿変電所（1,332 m） |
| 東京 | 66 / 275 kV | 秦浜線;中綾線;綾瀬線・綾瀬浄水場線 | [35.41944, 139.42034](https://www.openstreetmap.org/#map=18/35.41944/139.42034) | はい | 中相模変電所 275kV（1,046 m） |
| 東京 | 66 / 154 kV | tokyo_line_4997・東北電力ネットワーク 154.0kV線・清里線・甲信幹線中線 | [35.78483, 138.41870](https://www.openstreetmap.org/#map=18/35.78483/138.41870) | はい | 北巨摩変電所 66kV（1,900 m） |
| 東京 | 66 / 275 kV | 豊岡線;上ノ原線・青梅線・青梅線;上ノ原線・飯能線 | [35.80016, 139.31584](https://www.openstreetmap.org/#map=18/35.80016/139.31584) | はい | 青梅変電所 66kV（622 m） |
| 東京 | 66 / 154 kV | 京北線;新倉線・戸田線・戸田線 / 荒川右岸線・笹目線 / 新倉線・笹目線;朝霞線 | [35.80426, 139.62271](https://www.openstreetmap.org/#map=18/35.80426/139.62271) | はい | 朝霞変電所（1,818 m） |
| 東京 | 66 / 154 kV | 南葛線・南葛線;武南線・美園線 / 鳩浦線 | [35.82851, 139.73468](https://www.openstreetmap.org/#map=18/35.82851/139.73468) | はい | 鳩ヶ谷変電所 154kV（708 m） |
| 東京 | 66 / 275 kV | ウインドパワーかしま線/JSS奥野谷線・深芝処理場線・神栖火力線・鹿島海浜線 | [35.91389, 140.70394](https://www.openstreetmap.org/#map=18/35.91389/140.70394) | はい | 北浜変電所（336 m） |
| 東京 | 33 / 66 kV | 三峰線 / 川又線・宮平線・宮平線 / 楢平線・川又線 | [35.95355, 138.92660](https://www.openstreetmap.org/#map=18/35.95355/138.92660) | はい | 楢平変電所（451 m） |
| 東京 | 154 / 500 kV | 佐波線・新新田線・新新田線;佐波線 | [36.22322, 139.21387](https://www.openstreetmap.org/#map=18/36.22322/139.21387) | はい | 新岡部変電所 154kV（367 m） |
| 東京 | 66 / 154 kV | 東太田線・東太田線/毛里田線・毛里田線/藪塚線/金山線・藪塚線 | [36.31568, 139.33113](https://www.openstreetmap.org/#map=18/36.31568/139.33113) | はい | 東毛変電所 275kV（1,863 m） |
| 東京 | 66 / 154 kV | 原子力線・原子力線 / 原電石神線・原電石神線・村松線 / 原電石神線 | [36.46597, 140.60466](https://www.openstreetmap.org/#map=18/36.46597/140.60466) | はい | 東海村変電所（1,391 m） |

## 作り直し方

```bash
AJG_OSM_RAW_TOWERS=<研究室の NAS の抽出> PYTHONPATH=. python scripts/audit_route_connectivity.py
```

閾値: 別の線まで 60 m・変電所まで 300 m・同じ名前の隙間 2,000 m。入力の SHA256 は docs/data/route_audit/audit.json に書いている。
