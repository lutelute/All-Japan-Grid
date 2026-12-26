# keitouzu 食い違い裁定キュー — 2026-12-26

元データ: `keitouzu_crosscheck_2026-12-26.json`（crosswalk 誤マッチ裁定後の食い違い 35 本）。
各行の原図リンク（Internet Archive）で公式系統図に当たり、verdict を JSON に記入する。
**採用（builtへの接続追加）は人間判断＋`docs/MODEL_INTERVENTIONS.md` 記帳が必須。**

- **A: 完全断絶（別成分） 5 本** — builtに経路が全く無い。最優先
- B: 遠距離接続 hop7+ 21 本
- C: 近距離 hop5-6 9 本 — 粒度差の可能性も残る

## A: 完全断絶（5本）

| ☐ | kV | 線名 | from — to | region | hops | 原図 |
|---|---|---|---|---|---:|---|
| ☐ | 500 | 基L46 | 無名発電所P1（基L46・基L47、基S24西） — 基S24 | chugoku | 断絶 | [原図](https://web.archive.org/web/20260806093657/https://www.energia.co.jp/nw/service/retailer/keitou/access/pdf/keitoukousei2025.pdf) |
| ☐ | 500 | 南福光連系所（BTB） | 南福光変電所 — 南福光 | inter | 断絶 | interconnect-pass-20260803 |
| ☐ | 220 | 基L23 | 基S12 — 基S13 | chugoku | 断絶 | [原図](https://web.archive.org/web/20260806093657/https://www.energia.co.jp/nw/service/retailer/keitou/access/pdf/keitoukousei2025.pdf) |
| ☐ | 220 | 基L47 | 無名発電所P1（基L46・基L47、基S24西） — 基S24 | chugoku | 断絶 | [原図](https://web.archive.org/web/20260806093657/https://www.energia.co.jp/nw/service/retailer/keitou/access/pdf/keitoukousei2025.pdf) |
| ☐ | 220 | — | 八代 — 宮原 | kyushu | 断絶 | [原図](https://www.kyuden.co.jp/td/service/wheeling/disclosure.html) |

## B: hop7+（21本）

| ☐ | kV | 線名 | from — to | region | hops | 原図 |
|---|---|---|---|---|---:|---|
| ☐ | DC | 飛騨信濃直流幹線 | 飛騨変換所 — 新信濃 | inter | 9 | interconnect-pass-20260803 |
| ☐ | 275 | 川崎豊洲線 | 東川崎 — 新豊洲 | tokyo | 7 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 小北線 | 小山 — 野木 | tokyo | 10 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 栃山線 | 小山 — 新栃木 | tokyo | 8 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 犀川線 | 新町 — 松川 | tokyo | 9 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 猪苗代新幹線（里） | 小山 — 河内 | tokyo | 9 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | H044 | 御所 — 加賀 | hokuriku | 9 | [原図](https://web.archive.org/web/20260806093448/https://www.rikuden.co.jp/nw_notification/attach/keitou_kikan01_jisseki_05.pdf) |
| ☐ | 154 | H063 | 御所 — 北金沢 | hokuriku | 11 | [原図](https://web.archive.org/web/20260806093448/https://www.rikuden.co.jp/nw_notification/attach/keitou_kikan01_jisseki_05.pdf) |
| ☐ | 154 | 30081 | 四日市火力変電所 — 西名古屋変電所 | chubu | 9 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 30100 | 西名古屋変電所 — 四日市火力変電所 | chubu | 9 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 50052 | 飯田変電所 — 南信変電所 | chubu | 7 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 60070 | 玉川変電所 — 三河変電所 | chubu | 7 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 小北線 | 南赤塚 — 小山 | tokyo | 10 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 猪苗代新幹線 | 五霞 — 小山 | tokyo | 10 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 猪苗代新幹線 | 東野田 — 小山 | tokyo | 10 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 基幹_送電線No.10 | 黒川 — 東川崎 | tokyo | 7 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 基幹_送電線No.10 | 百合ヶ丘 — 東川崎 | tokyo | 8 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 栃山線 | 簗瀬町 — 小山 | tokyo | 9 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 栃山線 | 栃山 — 小山 | tokyo | 9 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 66 | (43) | 21 — 10 | okinawa | 8 | [原図](https://web.archive.org/web/20260806095015/https://www.okiden.co.jp/shared/pdf/business-support/service/juyo-and-sohaiden/keitouzu1.pdf) |
| ☐ | 66 | (44) | 10 — 9 | okinawa | 10 | [原図](https://web.archive.org/web/20260806095015/https://www.okiden.co.jp/shared/pdf/business-support/service/juyo-and-sohaiden/keitouzu1.pdf) |

## C: hop5-6（9本）

| ☐ | kV | 線名 | from — to | region | hops | 原図 |
|---|---|---|---|---|---:|---|
| ☐ | 500 | 10 | 関ケ原開閉所 — 三重開閉所 | chubu | 5 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 500 | 11 | 関ケ原開閉所 — 岐阜開閉所 | chubu | 6 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 275 | 川崎高輪線 | 東川崎 — 高輪 | tokyo | 5 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 275 | 西南川越線 | 南川越 — 多摩 | tokyo | 6 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 275 | 753/751/780 | 駿河変電所 — 静岡変電所 | chubu | 6 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 基幹_送電線No.10 | 東川崎 — 西東京 | tokyo | 6 | [原図](http://web.archive.org/web/20260413144431/https://www4.tepco.co.jp/pg/consignment/system/pdf/jisseki_kikan.pdf?251028) |
| ☐ | 154 | 10362 | 名北変電所 — 岩塚変電所 | chubu | 5 | [原図](https://web.archive.org/web/20260806093227/https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/rule_63.pdf) |
| ☐ | 154 | 0574 | 仙台 — 泉 | tohoku | 6 | [原図](https://web.archive.org/web/20251017083234/https://nw.tohoku-epco.co.jp/consignment/system/demand/pdf/jisseki_kikan01_map_2024_02.pdf) |
| ☐ | 154 | 0742 | 根白石 — 泉 | tohoku | 6 | [原図](https://web.archive.org/web/20251017083234/https://nw.tohoku-epco.co.jp/consignment/system/demand/pdf/jisseki_kikan01_map_2024_02.pdf) |

---
生成: `scripts/keitouzu/gen_adjudication_queue.py`
