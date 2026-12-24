# open-keitouzu × built 正典 突合検証 — 2026-12-24

公式系統図PDF由来の論理トポロジ [open-keitouzu](https://github.com/ibarapascal/open-keitouzu)
(CC BY 4.0, pinned `db1c6c6`) を、AGJ built 正典 (`docs/data/built/all.json`) と突合した。
**スクリーニングのみ。候補の採用は人間判断＋`docs/MODEL_INTERVENTIONS.md` 記帳が必須。**

## サマリ

- crosswalk の ajg 対応 **641 件が 100.0% built ノード ID に完全解決**（先方が v1.6.0 データセットに突合済み）
- keitouzu active 辺 1487 本のうち両端解決 772 本:
  - 直接隣接一致 (hop=1): **563** (72.9%)
  - 粒度差整合 (hop=2..4): **176** (22.8%) — builtが中間変電所で区間分割
  - **食い違い候補: 33** (4.3%) — 公式図は接続を主張、builtで再現されず
    - 内訳: **完全断絶(別成分) 5** ／ 遠距離接続 hop7+ 20 ／ 近距離 hop5-6 8 — 断絶が裁定の最優先
- 両端未解決（crosswalk 未対応の変電所を含む辺）: 689 本 — 将来の充填候補
- crosswalk 誤マッチ裁定による除外で検査対象外となった辺: 26 本（除外対応 16 件、`keitouzu_xwalk_adjudication_*.md` 参照）

## region 別

| region | hop=1 | hop=2..4 | 食い違い | 未解決 | 誤マッチ除外 |
|---|---:|---:|---:|---:|---:|
| tokyo | 212 | 86 | 14 | 137 | 2 |
| tohoku | 98 | 23 | 2 | 123 | 5 |
| chubu | 60 | 26 | 7 | 105 | 11 |
| kansai | 11 | 4 | 0 | 144 | 0 |
| okinawa | 25 | 6 | 2 | 65 | 6 |
| kyushu | 52 | 15 | 1 | 31 | 1 |
| hokuriku | 15 | 4 | 2 | 38 | 1 |
| hokkaido | 29 | 6 | 0 | 13 | 0 |
| chugoku | 29 | 4 | 3 | 9 | 0 |
| shikoku | 23 | 1 | 0 | 19 | 0 |
| inter | 9 | 1 | 2 | 5 | 0 |

## 食い違い候補（人間判断待ちのスクリーニング一覧）

keitouzu 側の判読根拠（`ev:`）付き。keitouzu も人手 review を経ていないため、
**「どちらかが誤っている」ことしか言えない**。地中線の多い都市部は built（OSM由来）が
構造的に見えない領域であることに留意。

| kV | 線名 | from | to | region | conf | 根拠(抜粋) |
|---|---|---|---|---|---|---|
| 154 | 基幹_送電線No.10 | 東川崎 | 西東京 | tokyo | extracted | 柿生線の下に併記される経路名。柿生線の別名の可能性あり; 東川崎への帰属は下段クラスタとの同一站判断に依存; ↓104; ↑127;uncertain;ev:同… |
| 154 | 小北線 | 小山 | 野木 | tokyo | extracted | ev:同一線名ラベル「小北線」が 小山 と 野木 の2ノードにのみ出現（両端一致） |
| 275 | 川崎高輪線 | 東川崎 | 高輪 | tokyo | verified | ↑1170; ↓1170; 両端は異なるPDF: 154kv+kikan;uncertain;ev:同一線名ラベル「川崎高輪線」が 東川崎 と 高輪 の2ノード… |
| 154 | 栃山線 | 小山 | 新栃木 | tokyo | extracted | ev:同一線名ラベル「栃山線」が 小山 と 新栃木 の2ノードにのみ出現（両端一致） |
| 154 | 犀川線 | 新町 | 松川 | tokyo | extracted | 両端は異なるページ: 2,6;ev:同一線名ラベル「犀川線」が 新町 と 松川 の2ノードにのみ出現（両端一致） |
| 154 | 猪苗代新幹線（里） | 小山 | 河内 | tokyo | extracted | 両端は異なるページ: 2,7;ev:同一線名ラベル「猪苗代新幹線（里）」が 小山 と 河内 の2ノードにのみ出現（両端一致） |
| 275 | 川崎豊洲線 | 東川崎 | 新豊洲 | tokyo | verified | 同一線名が3ノード以上に出現した多端線。定向復核パスで隣接を確定。原confidence=likely。復核メモ: T分岐の分岐点が図上に描かれていないため、大… |
| 154 | H044 | 御所 | 加賀 | hokuriku | extracted | 加賀は154kV図では275kV変電所記号(HSS005);ev:御所右端から東へ進み直角に折れて加賀(二重丸)上端に入るL字線、ラベル垂線距離9.4 |
| 154 | H063 | 御所 | 北金沢 | hokuriku | extracted | 相手端は分岐点であり北金沢と直結ではない。御所寄りに×平常時開放点あり;uncertain;ev:御所から伸びる線がH043(新富山–北金沢)線上にT分岐。分岐… |
| 500 | 10 | 関ケ原開閉所 | 三重開閉所 | chubu | extracted | ev:p1「500kV・275kV系統構成図」の太線(500kV)をベクトル追跡し、高倍率切出図で母線・開閉所記号を目視確認 |
| 500 | 11 | 関ケ原開閉所 | 岐阜開閉所 | chubu | extracted | ev:p1「500kV・275kV系統構成図」の太線(500kV)をベクトル追跡し、高倍率切出図で母線・開閉所記号を目視確認 |
| 154 | 10362 | 名北変電所 | 岩塚変電所 | chubu | extracted | local(2025年度基本系統)版のみに記載;uncertain;ev:交差検証源（local p1）のベクトル解析 |
| 154 | 30081 | 四日市火力変電所 | 西名古屋変電所 | chubu | extracted | uncertain;ev:ベクトル解析：赤字送電線番号30081が付いた線分から両方向に追跡し、最初に到達した母線／変電所記号 |
| 154 | 30100 | 西名古屋変電所 | 四日市火力変電所 | chubu | extracted | ev:ベクトル解析：赤字送電線番号30100が付いた線分から両方向に追跡し、最初に到達した母線／変電所記号 |
| 154 | 50052 | 飯田変電所 | 南信変電所 | chubu | extracted | kikan/local版と一致;ev:ベクトル解析：赤字送電線番号50052が付いた線分から両方向に追跡し、最初に到達した母線／変電所記号 |
| 154 | 60070 | 玉川変電所 | 三河変電所 | chubu | extracted | 交差検証版では 三河変電所=植田変電所（不一致）;uncertain;ev:ベクトル解析：赤字送電線番号60070が付いた線分から両方向に追跡し、最初に到達した… |
| 500 | 基L46 | 無名発電所P1（基L46・基L47、基S24西） | 基S24 | chugoku | extracted | 対向端は名称記載のない発電所;ev:太線。□発電所記号から基S24の円へ。ラベルは太字＝50万V |
| 220 | 基L23 | 基S12 | 基S13 | chugoku | extracted | 基S12の灰色矢印は基S12ラベルの引出線であって基L23のものではないことを高倍率切出で確認;uncertain;ev:細線。基S12から北東へ基S13へ。回… |
| 220 | 基L47 | 無名発電所P1（基L46・基L47、基S24西） | 基S24 | chugoku | extracted | ラベル位置が発電所の北東側にあり、別方向の線を指す可能性も否定できない;uncertain;ev:□発電所と基S24の間には太線（基L46）とやや細い線の2条が… |
| 66 | (43) | 21 | 10 | okinawa | extracted | 地中;ev:線番ラベルから最近傍の線分を選び、同電圧の最直進継続で追跡(1区間, ラベル-線距離3.0pt) |
| 66 | (44) | 10 | 9 | okinawa | extracted | 地中;ev:線番ラベルから最近傍の線分を選び、同電圧の最直進継続で追跡(2区間, ラベル-線距離1.6pt) |
| 220 |  | 八代 | 宮原 | kyushu | extracted | 跨图拼接（依「至○○」引出标注）;uncertain;ev:[23yatsushiro] 八代／変電所 ++ 至宮原／EXT@30; [23yatsushiro… |
| 154 | 0574 | 仙台 | 泉 | tohoku | extracted | 拡大図と本体図をまたぐ（同名変電所で接合）;ev:送電線番号ラベル 0574（番号枠→引出線→矢印先端で線分に帰属、先端-線分距離 0.6pt）；線幅1.5pt… |
| 154 | 0742 | 根白石 | 泉 | tohoku | extracted | ev:送電線番号ラベル 0742（番号枠→引出線→矢印先端で線分に帰属、先端-線分距離 4.8pt）；線幅1.5pt=154kV；図上経路 (143.9,599… |
| DC | 飛騨信濃直流幹線 | 飛騨変換所 | 新信濃 | inter | verified | link_class=inter_area ／ R2:中部側=chuden kikan p1 を x150-430/y130-330 で描画：ラベル『飛騨変換所… |
| 500 | 南福光連系所（BTB） | 南福光変電所 | 南福光 | inter | verified | link_class=inter_area ／ R2:中部側=chuden kikan p1 x150-430/y130-330 の描画で、岐阜開閉所から北へ延… |
| 154 | 小北線 | 南赤塚 | 小山 | tokyo | inferred | 孤立站の原図照合で補完 2026-08-04; agent_conf=uncertain; ev:p2 y≈455/470 の横コリドー(図上ラベル「小北線」x… |
| 154 | 猪苗代新幹線 | 五霞 | 小山 | tokyo | inferred | 孤立站の原図照合で補完 2026-08-04; agent_conf=likely; ev:p2 y≈501/519 の横コリドー(図上ラベル「猪苗代新幹線」x… |
| 154 | 猪苗代新幹線 | 東野田 | 小山 | tokyo | inferred | 孤立站の原図照合で補完 2026-08-04; agent_conf=likely; ev:p2 y≈501/519 の横コリドー(図上ラベル「猪苗代新幹線」x… |
| 154 | 基幹_送電線No.10 | 黒川 | 東川崎 | tokyo | extracted | 孤立站の原図照合で補完 2026-08-04; agent_conf=verified; ev:p5 導体cid=4533。両端bay: 西東京154kV『基幹… |
| 154 | 基幹_送電線No.10 | 百合ヶ丘 | 東川崎 | tokyo | extracted | 孤立站の原図照合で補完 2026-08-04; agent_conf=verified; ev:p5 導体cid=4533。両端bay: 西東京154kV『基幹… |
| 154 | 栃山線 | 簗瀬町 | 小山 | tokyo | inferred | 孤立站の原図照合で補完 2026-08-04; agent_conf=likely; ev:p7 abs(1540,1100) bank 12+11=23MWh… |
| 154 | 栃山線 | 栃山 | 小山 | tokyo | inferred | 孤立站の原図照合で補完 2026-08-04; agent_conf=likely; ev:p7 abs(1724,1120) 緑⊠ のみ(母線・bank表記な… |

全候補の機械可読版（ajg ノード ID・別名・source_ref 込み）: `keitouzu_crosscheck_2026-12-24.json`

---
生成: `scripts/keitouzu/crosscheck_keitouzu.py`（fetch は `fetch_keitouzu.py`）
