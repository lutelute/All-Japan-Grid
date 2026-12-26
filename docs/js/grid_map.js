/**
 * Japan Power Grid Map - Static GitHub Pages version.
 *
 * Features:
 * - Layer visibility checkboxes (lines, substations, plants)
 * - Region filtering: click a region to show only its features
 * - Voltage tier files (275kv, 154kv, all) + client-side filter
 * - Plant category filter (utility / +IPP / all)
 * - Color modes: voltage class / region area
 */

// Voltage color scheme
const VOLTAGE_COLORS = {
    500: "#d62728",
    275: "#ff7f0e",
    220: "#e377c2",
    187: "#9467bd",
    154: "#2ca02c",
    132: "#17becf",
    110: "#1f77b4",
    77:  "#bcbd22",
    66:  "#8c564b",
    33:  "#c49c94",   // 介入#64(2026-11-15): 66 kV より低い級
    22:  "#f7b6d2",
    0:   "#cccccc",
};

// Region color scheme
const REGION_COLORS = {
    hokkaido: "#e6194b",
    tohoku:   "#3cb44b",
    tokyo:    "#4363d8",
    chubu:    "#f58231",
    hokuriku: "#911eb4",
    kansai:   "#42d4f4",
    chugoku:  "#f032e6",
    shikoku:  "#bfef45",
    kyushu:   "#fabebe",
    okinawa:  "#469990",
};
const REGION_NAMES_JA = {
    hokkaido: "\u5317\u6d77\u9053", tohoku: "\u6771\u5317", tokyo: "\u6771\u4eac",
    chubu: "\u4e2d\u90e8", hokuriku: "\u5317\u9678", kansai: "\u95a2\u897f",
    chugoku: "\u4e2d\u56fd", shikoku: "\u56db\u56fd", kyushu: "\u4e5d\u5dde",
    okinawa: "\u6c96\u7e04",
};
const REGION_ORDER = [
    "hokkaido","tohoku","tokyo","chubu","hokuriku",
    "kansai","chugoku","shikoku","kyushu","okinawa",
];

// 日本に実在する最高電圧は500kV。これを大きく超える値はOSMの多値タグ
// ("77000;6600"V 等)の連結パースミスによる異常値(例 770006.6kV)。捏造防止のため
// 不明扱いにし、既定の高電圧ビューに偽の500kV級として混入させない。
const KV_MAX_REAL = 1100;
function isCorruptKv(kv) { return !(kv > 0) || kv > KV_MAX_REAL; }

// 電圧表示の共通フォーマッタ(異常値は正直に「不明」と出す)
function fmtKv(kv) {
    if (kv == null || kv === "") return "Unknown";
    var n = +kv;
    if (isCorruptKv(n)) return "不明 (電圧タグ異常)";
    return n + " kV";
}

function voltageKvToBracket(kv) {
    if (isCorruptKv(kv)) return 0;   // 異常値/欠損 → 不明扱い(高電圧ビューから除外)
    if (kv >= 500) return 500;
    if (kv >= 275) return 275;
    if (kv >= 220) return 220;
    if (kv >= 187) return 187;
    if (kv >= 154) return 154;
    if (kv >= 132) return 132;
    if (kv >= 110) return 110;
    if (kv >= 77) return 77;
    if (kv >= 66) return 66;
    if (kv >= 33) return 33;   // 介入#64: 30・33・44 kV
    if (kv >= 15) return 22;   // 介入#64: 20・22・25 kV
    return 0;
}

function voltageColor(kv) {
    return VOLTAGE_COLORS[voltageKvToBracket(kv)] || "#cccccc";
}

function voltageLineWeight(kv) {
    if (kv >= 500) return 3;
    if (kv >= 275) return 2.5;
    if (kv >= 154) return 2;
    return 1.5;
}

// ── Voltage tier file mapping ──

function voltageTier(minKv) {
    if (minKv >= 500) return { suffix: "275kv", clientFilter: 500 };
    if (minKv >= 275) return { suffix: "275kv", clientFilter: 0 };
    if (minKv >= 154) return { suffix: "154kv", clientFilter: 0 };
    if (minKv >= 110) return { suffix: "all",   clientFilter: 110 };
    if (minKv >= 66)  return { suffix: "all",   clientFilter: 66 };
    return                    { suffix: "all",   clientFilter: 0 };
}

// Fuel type colors for power plants
const FUEL_COLORS = {
    nuclear: "#ff0000", coal: "#444444", gas: "#ff8800",
    oil: "#884400", hydro: "#0088ff", pumped_hydro: "#0044aa",
    wind: "#00cc88", solar: "#ffdd00", geothermal: "#cc4488",
    biomass: "#668833", waste: "#996633", tidal: "#006688",
    battery: "#aa00ff", unknown: "#999999",
};

// Fuel type display names [key, ja, en]
const FUEL_ENTRIES = [
    ["nuclear",     "原子力",   "Nuclear"],
    ["coal",        "石炭",     "Coal"],
    ["gas",         "ガス",     "Gas"],
    ["oil",         "石油",     "Oil"],
    ["hydro",       "水力",     "Hydro"],
    ["pumped_hydro","揚水",     "Pumped"],
    ["wind",        "風力",     "Wind"],
    ["solar",       "太陽光",   "Solar"],
    ["geothermal",  "地熱",     "Geothermal"],
    ["biomass",     "バイオマス","Biomass"],
    ["waste",       "廃棄物",   "Waste"],
    ["battery",     "蓄電池",   "Battery"],
    ["unknown",     "その他",   "Other"],
];

const FUEL_TYPES_ALL = FUEL_ENTRIES.map(function(e) { return e[0]; });

// 燃料種別フィルター（デフォルト全選択）
var fuelTypeFilter = new Set(FUEL_TYPES_ALL);

// ── Map state ──

var map;
var substationLayer = null;
var lineLayer = null;
var unroutedLayer = null;   // 線のうち、OSM の経路が見つからず直線のまま残った区間(破線)
var plantLayer = null;
var legendControl = null;
var legendVisible = true;
var sidebarVisible = true;
var regionsData = [];

// RE適地スコアオーバーレイ
var scoreTileLayer = null;
var scoreOpacity = 0.5;
var scoreVisible = false;
var keitouzuLayer = null;
var keitouzuVisible = false;
var keitouzuData = null;
var SCORE_TILE_BASE = "https://lutelute.github.io/japan-re-potential/tiles";

// 地形オーバーレイ
var terrainLayers = {};
var terrainOpacity = 0.65;
var TERRAIN_DEFS = {
    hillshade: {
        url: "https://cyberjapandata.gsi.go.jp/xyz/hillshademap/{z}/{x}/{y}.png",
        maxNativeZoom: 16, label: "陰影起伏図",
    },
    relief: {
        url: "https://cyberjapandata.gsi.go.jp/xyz/relief/{z}/{x}/{y}.png",
        maxNativeZoom: 15, label: "色別標高図",
    },
    slope: {
        url: "https://cyberjapandata.gsi.go.jp/xyz/slopemap/{z}/{x}/{y}.png",
        maxNativeZoom: 15, label: "傾斜量図",
    },
};

// Raw cached GeoJSON (before region filter)
var rawSubData = null;
var rawLineData = null;
var rawPlantData = null;

// Enriched data caches
var enrichedSubData = null;
var enrichedGenData = null;

// Per-tab state
var tabState = {
    voltage: { minKv: 275, region: "all" },
    region:  { minKv: 0,   region: "all" },
};
var selectedRegion = "all";
var plantFilter = "utility";
var colorMode = "voltage"; // "voltage" or "region"
// エリアのタブの色分け: "area"(エリアごと)か "freq"(50/60 Hz)。2026-11-07 追加(色分けの切替)
var areaColorBy = "area";
var FREQ_COLORS = { 50: "#4493f8", 60: "#f0883e" };
function regionFreq(region) {
    var r = (regionsData || []).find(function (x) { return x.id === region; });
    if (r && r.frequency_hz) return +r.frequency_hz;
    return { hokkaido: 50, tohoku: 50, tokyo: 50 }[region] ? 50 : 60;   // regions.json が読めないときの控え(config/regions.yaml と同じ)
}
var layerVisible = { lines: true, subs: true, plants: true };

// List panel state
var listSubsData = [];
var listLineData = [];
var listGenData = [];
var listCurrentTab = "subs";
var listCurrentSort = "name";
var listPanelVisible = true;

function initMap() {
    // 地図・背景地図・共有 canvas は js/agj_map.js(io 一新 2026-10-20)。変電所・発電所の専用 pane は
    // canvas を 3 枚重ねて線と変電所のホバー/クリックを塞いでいた(3e014ab7 から)ので作らない。
    // 上下は追加の順(線 → 変電所 → 発電所)で決まる
    // 線の当たり判定を広くする(既定 6 px → 10 px。全国〜中くらいの縮尺で線が選べなかった、2026-11-07)
    map = AGJMap.createMap("map", { center: [36.5, 137.0], zoom: 6, tolerance: 10 });

    // タイルの重ね表示(地形・適地スコア)は画像なのでイベントを取らない
    var terrainPane = map.createPane("terrainPane");
    terrainPane.style.zIndex = 280;
    terrainPane.style.pointerEvents = "none";
    var scorePane = map.createPane("scorePane");
    scorePane.style.zIndex = 300;
    scorePane.style.pointerEvents = "none";

    updateLegend();
}

// ── Legend ──

function updateLegend() {
    if (legendControl) { map.removeControl(legendControl); legendControl = null; }

    legendControl = L.control({ position: "bottomright" });
    legendControl.onAdd = function () {
        var div = L.DomUtil.create("div", "legend");
        var body = "";

        if (colorMode === "region" && areaColorBy === "freq") {
            body += "<h4>周波数</h4><div class='legend-grid'>";
            [50, 60].forEach(function (f) {
                body += '<div class="legend-item"><span class="legend-color" style="background:' + FREQ_COLORS[f] + '"></span>' + f + " Hz</div>";
            });
            body += "</div><p class='legend-note'>エリアの周波数で塗っています（東の 3 エリアが 50 Hz）。</p>";
        } else if (colorMode === "region") {
            body += "<h4>エリア</h4><div class='legend-grid'>";
            for (var i = 0; i < REGION_ORDER.length; i++) {
                var rid = REGION_ORDER[i];
                body +=
                    '<div class="legend-item">' +
                    '<span class="legend-color" style="background:' + REGION_COLORS[rid] + '"></span>' +
                    REGION_NAMES_JA[rid] + '</div>';
            }
            body += "</div>";
        } else {
            body += "<h4>電圧</h4><div class='legend-grid'>";
            var voltages = [500, 275, 220, 187, 154, 132, 110, 77, 66, 33, 22];
            for (var j = 0; j < voltages.length; j++) {
                var kv = voltages[j];
                body +=
                    '<div class="legend-item">' +
                    '<span class="legend-color" style="background:' + VOLTAGE_COLORS[kv] + '"></span>' +
                    kv + ' kV</div>';
            }
            body += "</div>";
        }

        body += "<div class='legend-item legend-dash'><span class='legend-dashline'></span>経路未取得（直線は仮）</div>";

        // Plants legend (always shown)
        body += "<h4 style='margin-top:8px'>発電所</h4><div class='legend-grid'>";
        var fuelEntries = [
            ["nuclear","原子力"],["coal","石炭"],["gas","ガス"],["oil","石油"],
            ["hydro","水力"],["wind","風力"],["solar","太陽光"],
            ["geothermal","地熱"],["biomass","バイオマス"]
        ];
        for (var k = 0; k < fuelEntries.length; k++) {
            var fkey = fuelEntries[k][0], flabel = fuelEntries[k][1];
            body +=
                '<div class="legend-item">' +
                '<span class="legend-color" style="background:' + FUEL_COLORS[fkey] +
                ';height:6px;border-radius:50%"></span>' +
                flabel + '</div>';
        }
        body += "</div>";

        // Collapsible header: on narrow screens the legend starts collapsed so it
        // does not cover the (already short) map. Desktop hides the toggle via CSS
        // and always shows the body, so desktop layout is unchanged.
        var collapsed = window.innerWidth <= 768;
        div.innerHTML =
            '<button type="button" class="legend-toggle" aria-expanded="' + (!collapsed) + '">' +
            '<span>凡例</span>' +
            '<span class="legend-chevron">' + (collapsed ? "▸" : "▾") + '</span>' +
            '</button>' +
            '<div class="legend-body">' + body + '</div>';
        if (collapsed) div.classList.add("legend-collapsed");

        var toggle = div.querySelector(".legend-toggle");
        L.DomEvent.on(toggle, "click", function (ev) {
            L.DomEvent.stop(ev);
            var isCollapsed = div.classList.toggle("legend-collapsed");
            toggle.setAttribute("aria-expanded", String(!isCollapsed));
            div.querySelector(".legend-chevron").textContent = isCollapsed ? "▸" : "▾";
        });
        L.DomEvent.disableClickPropagation(div);
        L.DomEvent.disableScrollPropagation(div);
        return div;
    };
    legendControl.addTo(map);
}

// ── Tab switching ──

function initTabs() {
    // タブの切り替えと URL の #tab-… は js/agj_tabs.js(io 一新 2026-10-20)。ここは
    // 系統図 ⇔ エリアの色分けの切り替えと、全画面表示にするタブだけを受け持つ
    AGJTabs.onChange(function (tabId, prevId) {
        document.body.classList.toggle("fullscreen-tab", tabId === "tab-ybus");
        if (tabId !== "tab-map" && tabId !== "tab-area") return;

        // 切り替える前のタブの状態を保存
        if (prevId === "tab-map" || prevId === "tab-area") tabState[colorMode].region = selectedRegion;

        var newMode = (tabId === "tab-area") ? "region" : "voltage";
        if (newMode !== colorMode) {
            colorMode = newMode;
            // 切り替え先のタブの状態を戻す
            selectedRegion = tabState[newMode].region;
            setActiveRegionBtn(selectedRegion === "all" ? null : selectedRegion, "#region-list");
            setActiveRegionBtn(selectedRegion === "all" ? null : selectedRegion, "#area-region-list");
            updateLegend();
            loadData(tabState[newMode].minKv);
        }
    });
}

// ── Filtering helpers ──

function filterByVoltage(geojson, minKv) {
    if (!minKv || minKv <= 0) return geojson;
    var filtered = geojson.features.filter(function (f) {
        var kv = f.properties._voltage_kv;
        return kv != null && kv >= minKv;
    });
    return { type: "FeatureCollection", features: filtered };
}

function filterByRegion(geojson, region) {
    if (!region || region === "all") return geojson;
    var filtered = geojson.features.filter(function (f) {
        return f.properties._region === region;
    });
    return { type: "FeatureCollection", features: filtered };
}

// ── Color helpers ──

function lineColor(feature) {
    if (colorMode === "region") {
        if (areaColorBy === "freq") return FREQ_COLORS[regionFreq(feature.properties._region)] || "#cccccc";
        return REGION_COLORS[feature.properties._region] || "#cccccc";
    }
    return voltageColor(feature.properties._voltage_kv || 0);
}

function subColor(feature) {
    if (colorMode === "region") {
        if (areaColorBy === "freq") return FREQ_COLORS[regionFreq(feature.properties._region)] || "#cccccc";
        return REGION_COLORS[feature.properties._region] || "#cccccc";
    }
    return voltageColor(feature.properties._voltage_kv || 0);
}

// ── Plant marker (canvas circleMarker for performance) ──

function plantMarker(latlng, fuel, mw) {
    var color = FUEL_COLORS[fuel] || FUEL_COLORS.unknown;
    var radius = mw >= 1000 ? 7 : mw >= 100 ? 5 : mw > 0 ? 3.5 : 2.5;
    return L.circleMarker(latlng, {
        radius: radius,
        fillColor: color,
        color: "#000",
        weight: 1,
        opacity: 0.9,
        fillOpacity: 0.85,
    });
}

// ── 詳細カード(クリック)の中身 ──
// クリックで右に出るカード(js/agj_map.js の AGJMap.showCard)。名前は OSM 由来なので AGJMap.esc を通す。

var FUEL_JA = {};
FUEL_ENTRIES.forEach(function (e) { FUEL_JA[e[0]] = e[1]; });

function cleanName(n) {
    return String(n || "").replace(/\s*\d+(?:\.\d+)?\s*kV$/i, "");
}

function osmLink(latlng) {
    return "https://www.openstreetmap.org/#map=16/" + latlng.lat.toFixed(5) + "/" + latlng.lng.toFixed(5);
}

function zoomAction(latlng, z) {
    return { text: "この場所に寄る", onClick: function () { map.flyTo(latlng, Math.max(map.getZoom(), z || 12)); } };
}

// OSM の素導体数(wires)の値を日本語に。single/double/triple/quad は 1 相あたりの電線の本数
var WIRES_JA = { single: "1 本（単導体）", double: "2 本", triple: "3 本", quad: "4 本", quintuple: "5 本", sextuple: "6 本",
                 octuple: "8 本" };
var LOC_JA = { underground: "地中", underwater: "海底", overground: "架空", overhead: "架空", indoor: "屋内" };
var UNKNOWN = '<span class="val-unknown">不明</span>';

// OSM のタグの値("2/1" は区間で違う・"double;single" は回線ごとに違う)を読みやすくする
function osmVal(v, dict, unit) {
    if (v == null || v === "") return UNKNOWN;
    var parts = String(v).split("/").map(function (seg) {
        return seg.split(";").map(function (x) {
            x = x.trim();
            if (dict && dict[x]) return dict[x];
            return x + (unit && /^\d+(\.\d+)?$/.test(x) ? unit : "");
        }).join("・");
    });
    if (parts.length > 1) return AGJMap.esc(parts.join(" / ")) + '<span class="val-note">（区間によって違う）</span>';
    return AGJMap.esc(parts[0]) + (String(v).indexOf(";") >= 0 ? '<span class="val-note">（回線ごと）</span>' : "");
}

// 正典の枝の値の根拠(par_src・wires_src。scripts/export_map_tiers_from_built.py が _ps・_ws に焼く)
var PAR_SRC_JA = { published: "電力会社の公表", manual: "航空写真などで 1 本ずつ確認", tag: "OSM のタグ",
                   cables: "推定：OSM の導体数 ÷ 3", adjacent: "推定：前後の区間と同じとした" };
var WIRES_SRC_JA = { impedance: "電力会社の公表のインピーダンス", capacity: "電力会社の公表の設備容量",
                     tag: "OSM のタグ", osm: "同じ線のほかの区間の OSM のタグ" };

function note(text) { return '<span class="val-note">（' + AGJMap.esc(text) + "）</span>"; }
function est(text) { return '<span class="val-est">（' + AGJMap.esc(text) + "）</span>"; }
function km(v) { return v == null ? "" : AGJMap.esc(v < 1 ? Math.round(v * 1000) + " m" : (v < 10 ? v.toFixed(1) : String(Math.round(v))) + " km"); }

// 回線数: 正典の値と、その根拠。OSM のタグが違う値のときは並べて出す
function circuitsRow(p) {
    if (!p._par) return UNKNOWN;
    var why = PAR_SRC_JA[p._ps];
    var h = AGJMap.esc(p._par + " 回線") + (!why ? '<span class="val-unknown">（記載なし。1 本の線を 1 回線と数えた）</span>'
                                          : why.indexOf("推定") === 0 ? est(why) : note(why));
    if (p._cir && p._ps !== "tag" && String(p._cir) !== String(p._par)) h += "<br>" + note("OSM のタグは " + String(p._cir).split("/").join(" / ") + " 回線");
    return h;
}

// 素導体数(1 相の電線の本数): 正典の値と根拠。無ければ OSM のタグ、それも無ければ不明
function wiresRow(p) {
    if (p._wc) return AGJMap.esc(p._wc + " 本") + note("1 相あたり。" + (WIRES_SRC_JA[p._ws] || "根拠の記載なし"));
    return osmVal(p._wir, WIRES_JA) + (p._wir ? note("1 相あたり。OSM のタグ") : "");
}

// 地中・海底: 正典が持つ長さ。無ければ架空
function cableRow(p) {
    if (!p._ug) return "なし（架空）";
    var sea = String(p._loc || "").indexOf("underwater") >= 0;
    return (p._km && p._ug >= 0.95 * p._km ? "全区間 " : "") + km(p._ug) + (sea ? note("海底を含む") : "");
}

// 線の形: どこから採った道筋か
function shapeRow(p) {
    if (p._geom === "straight") return '<span class="val-unknown">経路未取得（直線は仮・破線）</span>';
    if (p._geom === "partial") return 'OSM の経路。<span class="val-unknown">一部の区間は経路未取得（直線は仮・破線）</span>';
    if (p._geom === "found") return "OSM の線をたどる経路を探して当てた（正典の枝には形が無い）";
    var osm = p._osm && p._osm.length, guess = p._est ? km(p._est) + " は推定の道筋" + est("道路か、並んで走る線に沿わせた") : "";
    if (guess && p._km && p._est >= 0.95 * p._km) return "推定の道筋" + est("道路か、並んで走る線に沿わせた");
    return (osm ? "OSM の経路（鉄塔をたどる形）" : "OSM に無い線。地図と航空写真から採った") + (guess ? "。" + guess : "");
}

function lineCard(p, layer) {
    var mid = layer.getBounds().getCenter();
    var osmIds = p._osm || [];
    var osmLinks = osmIds.length ? osmIds.slice(0, 4).map(function (id) {
        return '<a href="https://www.openstreetmap.org/way/' + id + '" target="_blank" rel="noopener">way ' + id + "</a>";
    }).join("・") + (osmIds.length > 4 ? " ほか" : "")
        : p._geom ? "対応する OSM の線なし（引込み・同じ敷地のつなぎなど）" : "対応する OSM の線なし（電力会社の公表などから足した線）";
    return {
        kind: "送電線", color: voltageColor(p._voltage_kv || 0),
        title: p._display_name || "名称なし",
        sub: AGJMap.esc([fmtKv(p._voltage_kv), p._region_ja].filter(Boolean).join(" ・ ")),
        // 回線数・素導体数・地中の長さは正典の枝の値(根拠つき)。導体数・導体の種類・事業者は OSM のタグ。
        // どちらも scripts/export_map_tiers_from_built.py が焼く。無いものは「不明」と出し、値を作らない
        rows: [["電圧", AGJMap.esc(fmtKv(p._voltage_kv)) + (p._ks ? est("推定：つながる先の線の電圧") : "")],
               ["回線数", circuitsRow(p)],
               ["導体数", osmVal(p._cab, null, " 本") + (p._cab ? note("OSM のタグ") : "")],
               ["素導体数", wiresRow(p)],
               ["導体の種類", p._mat ? osmVal(p._mat) : UNKNOWN + note("OSM に記載なし")],
               ["長さ", km(p._km) || "—"],
               ["地中・海底", cableRow(p)],
               ["事業者", osmVal(p._op)],
               ["OSM", osmLinks],
               ["線の形", shapeRow(p)],
               ["地域", AGJMap.esc(p._region_ja || "—")],
               ["つながり", p._main === false ? "本系統から切れている" : "本系統"]],
        // 路線(OSM の way をまとめたもの)は js/osm_routes.js がカードを開いたあとに書き足し、路線の全体を光らせる
        html: window.OSMRoutes ? '<div class="osm-slot-line"><span class="osm-dim">OSM の路線を調べています…</span></div>' : "",
        actions: [{ text: "線の全体を見る", onClick: function () { map.flyToBounds(layer.getBounds(), { padding: [60, 60] }); } },
                  { text: "OpenStreetMap で見る", href: osmLink(mid), blank: true }],
        note: "OSM のタグと線の形は © OpenStreetMap contributors（ODbL）。" +
              "「推定」は計算や前後の線から当てた値で、どこかに書かれた値ではありません。" +
              "線路定数は、電圧・1 相の導体数・架空か地中か・電力会社ごとの代表値です（この線の実測ではありません）。",
        _after: function () { if (window.OSMRoutes) OSMRoutes.afterCanonCard(layer.feature); },
    };
}

var POSITION_JA = { gsi: "国土地理院の地図", photo: "航空写真", published: "公表の所在地",
                    line_end: "送電線の端", external_map: "外部の地図（おおよそ）" };

// 正典から数えた、級ごとの線。値は「275:4/8/2-4/1;66:6/11//2」= 級:線の数/回線数/1 相の導体数/地中の線の数
function levelRows(s) {
    return String(s).split(";").map(function (x) {
        var kv = x.split(":")[0], v = (x.split(":")[1] || "").split("/");
        var more = [v[2] ? "1 相 " + v[2].split("-").join("・") + " 導体" : "", +v[3] ? "地中を含む線 " + v[3] : ""].filter(Boolean).join("、");
        return AGJMap.esc((+kv > 0 ? kv + " kV" : "電圧不明") + "：" + v[0] + " 線 " + v[1] + " 回線") + (more ? note(more) : "");
    }).join("<br>");
}
// 公表の変圧器の台数。値は「275/66x3;66/6x2」。配電用の 6・3 は公表の 6.6・3.3 kV
var LOW_KV = { "6": "6.6", "3": "3.3" };
function bankRows(s) {
    return String(s).split(";").map(function (x) {
        var v = x.split("x"), kv = v[0].split("/");
        return AGJMap.esc(kv[0] + "/" + (LOW_KV[kv[1]] || kv[1]) + " kV × " + v[1] + " 台");
    }).join("<br>") + note("電力会社の公表");
}
var SITE_KIND_JA = { traction: "鉄道用変電所", industrial: "需要家変電所", plant: "発電所構内変電所", generation: "発電所構内変電所",
                     transition: "架空/地中切替所", switching: "開閉所", converter: "周波数変換所/直流変換所", compensation: "調相所" };

function subCard(p, layer) {
    var ll = layer.getLatLng(), name = cleanName(p.name || p._display_name);
    var rows = [["電圧", AGJMap.esc(fmtKv(p._voltage_kv != null ? p._voltage_kv : p.voltage_kv))],
                ["地域", AGJMap.esc(p._region_ja || p.region_ja || "—")]];
    if (p.category_ja || SITE_KIND_JA[p._kind]) rows.push(["種別", AGJMap.esc(p.category_ja || SITE_KIND_JA[p._kind])]);
    if (p.operator) rows.push(["運営", AGJMap.esc(p.operator)]);
    if (p.frequency_hz) rows.push(["周波数", AGJMap.esc(p.frequency_hz + " Hz")]);
    // OpenStreetMap に無く、電力会社の公表から足した変電所(位置の出どころも書く)
    if (p._supp) rows.push(["出どころ", (p._src_url ? '<a href="' + AGJMap.esc(p._src_url) + '" target="_blank" rel="noopener">電力会社の公表</a>' : "電力会社の公表") +
        '<span class="val-note">（OpenStreetMap には無い。位置: ' + AGJMap.esc(POSITION_JA[p._pos] || "不明") + "）</span>"]);
    if (p._main != null) rows.push(["つながり", p._main ? "本系統" : "本系統から切れている"]);
    // 着いている線と変圧器(正典と公表。src/model/canon_sites.py)
    if (p._lv) rows.push(["着いている線", levelRows(p._lv)]);
    if (p._tr) rows.push(["変圧器", bankRows(p._tr)]);
    // 同じ敷地の電圧ごとの母線(js/osm_routes.js が正典の変電所一覧から書き足す。1 つだけなら行ごと消す)
    if (window.OSMRoutes && name) rows.push(["母線の電圧", '<span class="osm-slot-site osm-dim">調べています…</span>']);
    return {
        kind: "変電所", color: subColor({ properties: p }),
        title: name || "名称なし",
        sub: AGJMap.esc(ll.lat.toFixed(4) + ", " + ll.lng.toFixed(4)),
        rows: rows,
        actions: [name ? { text: "SubSLD で変電所の中を見る", href: "./subsld.html?q=" + encodeURIComponent(name.replace(/変電所$/, "")) } : null,
                  zoomAction(ll, 14),
                  { text: "OpenStreetMap で見る", href: osmLink(ll), blank: true }].filter(Boolean),
        _after: function () { if (window.OSMRoutes && name) OSMRoutes.afterSubCard(name, ll.lat, ll.lng); },
    };
}

function plantCard(p, layer) {
    var ll = layer.getLatLng(), fuel = p.fuel_type || "unknown";
    var rows = [["燃料", AGJMap.esc(FUEL_JA[fuel] || fuel)],
                ["容量（OSM）", p.capacity_mw ? AGJMap.esc(fmtNum(p.capacity_mw) + " MW") : "—"]];
    if (p.capacity_mw_sourced != null) {
        rows.push(["公式の容量", "<b>" + AGJMap.esc(fmtNum(p.capacity_mw_sourced) + " MW") + "</b>" +
            (p.capacity_source_url ? ' <a href="' + AGJMap.esc(p.capacity_source_url) + '" target="_blank" rel="noopener">出典</a>' : "")]);
    }
    rows.push(["地域", AGJMap.esc(p._region_ja || "—")]);
    var coords = layer.feature && layer.feature.geometry ? layer.feature.geometry.coordinates : null;
    var enriched = coords && coords.length >= 2 ? lookupEnrichedGen(coords[0], coords[1]) : null;
    return {
        kind: "発電所", color: FUEL_COLORS[fuel] || FUEL_COLORS.unknown,
        title: p._display_name || "名称なし",
        sub: AGJMap.esc([FUEL_JA[fuel] || fuel, p.capacity_mw ? fmtNum(p.capacity_mw) + " MW" : ""].filter(Boolean).join(" ・ ")),
        rows: rows,
        html: p.capacity_source_note ? '<p class="agj-card-src">' + AGJMap.esc(p.capacity_source_note) + "</p>" : "",
        moreTitle: "UC 用の仮定値（例題用の一般既定値・実測ではありません）",
        more: enriched ? buildGenPopup(enriched) : "",
        actions: [zoomAction(ll, 13), { text: "OpenStreetMap で見る", href: osmLink(ll), blank: true }],
    };
}

// ── Layer rendering ──

function renderLayers() {
    clearLayers();

    if (!rawSubData || !rawLineData) return;

    // Filter by region
    var subData = filterByRegion(rawSubData, selectedRegion);
    var lineData = filterByRegion(rawLineData, selectedRegion);

    // Lines
    if (layerVisible.lines) {
        try {
            lineLayer = L.geoJSON(lineData, {
                style: function (feature) {
                    var kv = feature.properties._voltage_kv || 0;
                    return {
                        color: lineColor(feature),
                        weight: voltageLineWeight(kv),
                        opacity: 0.7,
                    };
                },
                onEachFeature: function (feature, layer) {
                    var p = feature.properties;
                    var kv = fmtKv(p._voltage_kv);
                    AGJMap.bindCard(layer, function () { return lineCard(p, layer); });
                    if (p._unr && p._unr.length) splitUnrouted(feature, layer);
                    layer.bindTooltip(
                        "送電線 " + (p._display_name || "名称なし") + " | " + kv +
                        (p._region_ja ? " | " + p._region_ja : ""),
                        { sticky: true });
                },
            }).addTo(map);
        } catch (e) { console.error("Lines render error:", e); }
    }

    // Substations (filter to Point only — some OSM ways are MultiPolygon)
    if (layerVisible.subs) {
        try {
            var subPoints = {
                type: "FeatureCollection",
                features: subData.features.filter(function (f) {
                    return f.geometry && f.geometry.type === "Point";
                }),
            };
            substationLayer = L.geoJSON(subPoints, {
                pointToLayer: function (feature, latlng) {
                    var kv = feature.properties._voltage_kv || 0;
                    var bracket = voltageKvToBracket(kv);
                    var radius = bracket >= 500 ? 5 : bracket >= 275 ? 4 : 3;
                    return L.circleMarker(latlng, {
                        radius: radius,
                        fillColor: subColor(feature),
                        color: "#fff",
                        weight: 0.8,
                        fillOpacity: 0.9,
                    });
                },
                onEachFeature: function (feature, layer) {
                    try {
                        var p = feature.properties;
                        // 変電所の属性は subs_*.geojson に焼き込み済み(_attr_source 付き)。export_map_tiers が
                        // OSM の id で結ぶ(2026-12-24 から。それまでは名前と座標で、当たりは 5 割ほど)
                        AGJMap.bindCard(layer, function () { return subCard(p, layer); });
                        var skv = fmtKv(p._voltage_kv);
                        layer.bindTooltip(
                            "変電所 " + (cleanName(p._display_name) || "名称なし") + " | " + skv +
                            (p._region_ja ? " | " + p._region_ja : ""),
                            { sticky: true });
                    } catch (e) { console.warn("Sub popup error:", e); }
                },
            }).addTo(map);
        } catch (e) { console.error("Substations render error:", e); }
    }

    // Plants (canvas circleMarkers — all visible, no clustering)
    if (layerVisible.plants && rawPlantData) {
        try {
            var plantData = filterByRegion(rawPlantData, selectedRegion);
            if (fuelTypeFilter.size < FUEL_TYPES_ALL.length) {
                plantData = {
                    type: "FeatureCollection",
                    features: plantData.features.filter(function(f) {
                        var fuel = f.properties.fuel_type || "unknown";
                        var key = FUEL_TYPES_ALL.indexOf(fuel) >= 0 ? fuel : "unknown";
                        return fuelTypeFilter.has(key);
                    })
                };
            }
            plantLayer = L.geoJSON(plantData, {
                pointToLayer: function (feature, latlng) {
                    var p = feature.properties;
                    var fuel = p.fuel_type || "unknown";
                    var mw = p.capacity_mw || 0;
                    return plantMarker(latlng, fuel, mw);
                },
                onEachFeature: function (feature, layer) {
                    try {
                        var p = feature.properties;
                        AGJMap.bindCard(layer, function () { return plantCard(p, layer); });
                        layer.bindTooltip(
                            "発電所 " + (p._display_name || "名称なし") + " | " +
                            (FUEL_JA[p.fuel_type || "unknown"] || p.fuel_type) +
                            (p.capacity_mw ? " | " + fmtNum(p.capacity_mw) + " MW" : ""),
                            { sticky: true });
                    } catch (e) { console.warn("Plant popup error:", e); }
                },
            }).addTo(map);
        } catch (e) { console.error("Plants render error:", e); }
    }

    updateStatus();
    buildLists();
}

// 線の形のうち、OSM の経路が見つからず直線のまま残った区間(_unr = 区間の始点の番号。
// scripts/export_map_tiers_from_built.py・src/topology/line_geometry.py)を、実線から外して破線で描く
function splitUnrouted(feature, layer) {
    var c = feature.geometry.coordinates, unr = {}, p = feature.properties;
    p._unr.forEach(function (j) { unr[j] = true; });
    var ll = function (x) { return L.latLng(x[1], x[0]); };
    var solid = [], dash = [], cur = [ll(c[0])];
    for (var j = 0; j < c.length - 1; j++) {
        if (unr[j]) {
            if (cur.length > 1) solid.push(cur);
            dash.push([ll(c[j]), ll(c[j + 1])]);
            cur = [ll(c[j + 1])];
        } else {
            cur.push(ll(c[j + 1]));
        }
    }
    if (cur.length > 1) solid.push(cur);
    layer.setLatLngs(solid.length ? solid : [[ll(c[0]), ll(c[0])]]);
    if (!unroutedLayer) unroutedLayer = L.layerGroup().addTo(map);
    var kv = p._voltage_kv || 0;
    var d = L.polyline(dash, { color: lineColor(feature), weight: voltageLineWeight(kv), opacity: 0.9, dashArray: "5 7",
                               renderer: AGJMap.renderer(map) });
    d._agjProps = p;     // 鉄塔のカードの「地図の線」から名前と電圧を引くため(js/tower_dots.js)
    AGJMap.bindCard(d, function () { return lineCard(p, layer); });
    d.bindTooltip("送電線 " + (p._display_name || "名称なし") + " | 経路未取得（直線は仮）", { sticky: true });
    d.addTo(unroutedLayer);
}

function updateStatus() {
    var subCount = substationLayer ? substationLayer.getLayers().length : 0;
    var lineCount = lineLayer ? lineLayer.getLayers().length : 0;
    var plantCount = plantLayer ? plantLayer.getLayers().length : 0;

    var regionLabel = "全国";
    if (selectedRegion !== "all") {
        var r = regionsData.find(function (rd) { return rd.id === selectedRegion; });
        if (r) regionLabel = r.name_ja;
    }

    var kvSel = document.getElementById(colorMode === "region" ? "area-min-kv" : "min-kv") || {};
    var minKv = parseFloat(kvSel.value || 0);
    var kvLabel = minKv >= 500 ? "500 kV" : minKv > 0 ? minKv + " kV 以上" : "すべての電圧";
    var n = function (x) { return x.toLocaleString("ja-JP"); };

    setStatus(regionLabel + " ・ " + kvLabel + "：変電所 " + n(subCount) + " ・ 送電線 " + n(lineCount) + " ・ 発電所 " + n(plantCount));
}

// ── Data loading ──

// 共有の URL(?route= / ?tower=)で開いたか。最初の loadData で表示を全国へ戻さないために使う
var keepSharedView = /[?&](route|tower)=/.test(location.search);

async function loadData(minKv) {
    if (minKv === undefined) {
        var sel = document.getElementById("min-kv");
        minKv = sel ? parseFloat(sel.value) : 275;
    }

    setStatus("Loading...");
    clearLayers();

    var tier = voltageTier(minKv);
    var cacheBust = "?v=" + Date.now();
    // 地図は正典(built)から書いた層を読む(scripts/export_map_tiers_from_built.py → data/map/)。
    // data/ 直下の同名ファイルは基底 OSM 由来(build_static_site.py)で、介入前の線を出していた(2026-10-21)
    var linesFile = "./data/map/lines_" + tier.suffix + ".geojson" + cacheBust;
    var subsFile  = "./data/map/subs_"  + tier.suffix + ".geojson" + cacheBust;

    try {
        var responses = await Promise.all([
            fetch(subsFile),
            fetch(linesFile),
        ]);

        if (!responses[0].ok || !responses[1].ok) {
            setStatus("Failed to load data");
            return;
        }

        rawSubData  = await responses[0].json();
        rawLineData = await responses[1].json();

        // Apply client-side voltage filter if needed
        if (tier.clientFilter > 0) {
            rawSubData  = filterByVoltage(rawSubData, tier.clientFilter);
            rawLineData = filterByVoltage(rawLineData, tier.clientFilter);
        }

        // Load plants
        await loadPlantData();

        renderLayers();

        // Zoom。共有の URL(?route= / ?tower=、js/osm_routes.js)で開いたときの最初の読み込みでは表示を動かさない。
        // 地図は作るときに全国の表示になっていて、路線・鉄塔へ寄せるのは OSMRoutes がする。ここで全国へ戻すと、
        // 送電線のデータの読み込みが鉄塔より遅いとき(公開サイト)に、寄せた表示を後から引き戻していた(2026-11-07)
        if (keepSharedView) {
            keepSharedView = false;
        } else if (selectedRegion === "all") {
            map.setView([36.5, 137.0], 6);
        } else {
            zoomToRegion(selectedRegion);
        }

    } catch (err) {
        setStatus("Error: " + err.message);
    }
}

async function loadPlantData() {
    rawPlantData = null;
    var cb = "?v=" + Date.now();

    try {
        var plantData;
        if (plantFilter === "utility") {
            var res = await fetch("./data/plants_utility.geojson" + cb);
            if (res.ok) plantData = await res.json();
        } else if (plantFilter === "ipp") {
            var responses = await Promise.all([
                fetch("./data/plants_utility.geojson" + cb),
                fetch("./data/plants_ipp.geojson" + cb),
            ]);
            if (responses[0].ok && responses[1].ok) {
                var d1 = await responses[0].json();
                var d2 = await responses[1].json();
                plantData = {
                    type: "FeatureCollection",
                    features: d1.features.concat(d2.features),
                };
            }
        } else {
            var res2 = await fetch("./data/plants_all.geojson" + cb);
            if (res2.ok) plantData = await res2.json();
        }
        rawPlantData = plantData || null;
    } catch (err) {
        console.error("Failed to load plants:", err);
    }
}

function zoomToRegion(region) {
    var r = regionsData.find(function (rd) { return rd.id === region; });
    if (!r || !r.bounding_box) return;
    var bb = r.bounding_box;
    map.fitBounds([
        [bb.lat_min, bb.lon_min],
        [bb.lat_max, bb.lon_max],
    ], { padding: [30, 30] });
}

function selectRegion(region) {
    selectedRegion = region || "all";
    tabState[colorMode].region = selectedRegion;
    // Update active button in both region lists
    setActiveRegionBtn(region, "#region-list");
    setActiveRegionBtn(region, "#area-region-list");
    renderLayers();

    if (selectedRegion === "all") {
        map.setView([36.5, 137.0], 6);
    } else {
        zoomToRegion(selectedRegion);
    }
}

function clearLayers() {
    if (substationLayer) { map.removeLayer(substationLayer); substationLayer = null; }
    if (lineLayer) { map.removeLayer(lineLayer); lineLayer = null; }
    if (unroutedLayer) { map.removeLayer(unroutedLayer); unroutedLayer = null; }
    if (plantLayer) { map.removeLayer(plantLayer); plantLayer = null; }
}

// ── Enriched data loaders ──

async function loadEnrichedData() {
    var cb = "?v=" + Date.now();
    // 変電所属性は subs_*.geojson に焼き込み済み(export_map_tiers_from_built.py)なので別fetch不要。
    // 発電所属性のみ別供給元から読む(発電所のDB正典化は別課題=本セッション対象外)。
    try {
        var res2 = await fetch("./data/generators.geojson" + cb);
        if (res2.ok) enrichedGenData = await res2.json();
    } catch (e) { console.warn("No enriched generators:", e); }
}

// ── Detail popup builders ──

function fmtNum(n) {
    if (n == null) return "-";
    if (typeof n === "number" && n >= 1000) return n.toLocaleString();
    return String(n);
}

function buildSubPopup(p) {
    var html = '<div class="detail-popup">';
    html += '<h3>' + (p.name || p._display_name || "(unnamed)") + '</h3>';
    var meta = [];
    if (p.operator) meta.push(p.operator);
    if (p.region_ja) meta.push(p.region_ja);
    if (meta.length) html += '<div class="popup-meta">' + meta.join(" | ") + '</div>';

    html += '<div class="popup-section"><div class="popup-section-title">Electrical</div><table>';
    var kvStr = p.voltage_kv != null ? p.voltage_kv + " kV" : "Unknown";
    if (p.voltage_source && p.voltage_source !== "osm") {
        // 電力会社の公表は緑、近くの線や種類からの推定は赤
        var kvCol = p.voltage_source === "utility_disclosure" ? "#2ecc71" : "#e94560";
        kvStr += ' <span style="color:' + kvCol + ';font-size:0.68rem">(' + p.voltage_source.replace(/_/g," ") + ')</span>';
    }
    html += '<tr><td>Voltage</td><td>' + kvStr + '</td></tr>';
    if (p.voltage_label) html += '<tr><td>Class</td><td>' + p.voltage_label + '</td></tr>';
    if (p.frequency_hz) html += '<tr><td>Frequency</td><td>' + p.frequency_hz + ' Hz</td></tr>';
    if (p.rating) html += '<tr><td>Rating</td><td>' + p.rating + '</td></tr>';
    html += '</table></div>';

    html += '<div class="popup-section"><div class="popup-section-title">Classification</div><table>';
    if (p.category_ja) html += '<tr><td>Type</td><td>' + p.category_ja + '</td></tr>';
    if (p.substation_type) html += '<tr><td>OSM Type</td><td>' + p.substation_type + '</td></tr>';
    if (p.gas_insulated != null) html += '<tr><td>GIS</td><td>' + (p.gas_insulated ? "Yes" : "No") + '</td></tr>';
    html += '</table></div>';

    if (p.operator || p.operator_en) {
        html += '<div class="popup-section"><div class="popup-section-title">Operator</div><table>';
        if (p.operator) html += '<tr><td>Name</td><td>' + p.operator + '</td></tr>';
        if (p.operator_en) html += '<tr><td>English</td><td>' + p.operator_en + '</td></tr>';
        html += '</table></div>';
    }

    if (p.ref || p.addr_city || p.website) {
        html += '<div class="popup-section"><div class="popup-section-title">Reference</div><table>';
        if (p.ref) html += '<tr><td>Ref</td><td>' + p.ref + '</td></tr>';
        if (p.addr_city) html += '<tr><td>City</td><td>' + p.addr_city + '</td></tr>';
        if (p.website) html += '<tr><td>Web</td><td><a href="' + p.website + '" target="_blank" style="color:#3498db">Link</a></td></tr>';
        html += '</table></div>';
    }
    html += '</div>';
    return html;
}

function buildGenPopup(p) {
    var fuel = (p.fuel_type_ja || "") + " / " + (p.fuel_type_en || "");
    var html = '<div class="detail-popup">';
    html += '<h3>' + (p.name || "Unknown") + '</h3>';
    var meta = [];
    if (p.operator) meta.push(p.operator);
    if (p.region) meta.push(p.region);
    if (meta.length) html += '<div class="popup-meta">' + meta.join(" | ") + '</div>';

    html += '<div class="popup-section"><div class="popup-section-title">Basic</div><table>';
    html += '<tr><td>Fuel</td><td>' + fuel + '</td></tr>';
    html += '<tr><td>Capacity</td><td>' + fmtNum(p.capacity_mw) + ' MW</td></tr>';
    // 出典必須DB(generator_capacity_sources)の検証済み容量。値は実Webソースの原文引用に紐づく。
    if (p.capacity_mw_sourced != null) {
        var gsrc = p.capacity_source_url
            ? '<a href="' + p.capacity_source_url + '" target="_blank" style="color:#3498db">出典</a>' : '';
        html += '<tr><td>公式容量</td><td><b>' + fmtNum(p.capacity_mw_sourced) + ' MW</b> ' +
            '<span style="color:#2ecc71;font-size:0.66rem">[' + (p.capacity_source_type || '') +
            '/' + (p.capacity_source_conf || '') + ']</span> ' + gsrc + '</td></tr>';
        if (p.capacity_source_note)
            html += '<tr><td></td><td style="font-size:0.6rem;color:#999">' + p.capacity_source_note + '</td></tr>';
    }
    html += '<tr><td>P_min</td><td>' + fmtNum(p.p_min_mw) + ' MW</td></tr>';
    html += '<tr><td>Dispatchable</td><td>' + (p.dispatchable ? "Yes" : "No") + '</td></tr>';
    html += '</table></div>';

    html += '<div class="popup-section"><div class="popup-section-title">Ramp & Timing</div><table>';
    html += '<tr><td>Ramp Up</td><td>' + fmtNum(p.ramp_up_mw_per_h) + ' MW/h</td></tr>';
    html += '<tr><td>Ramp Down</td><td>' + fmtNum(p.ramp_down_mw_per_h) + ' MW/h</td></tr>';
    html += '<tr><td>Min Up Time</td><td>' + fmtNum(p.min_up_time_h) + ' h</td></tr>';
    html += '<tr><td>Min Down Time</td><td>' + fmtNum(p.min_down_time_h) + ' h</td></tr>';
    html += '<tr><td>Startup Time</td><td>' + fmtNum(p.startup_time_h) + ' h</td></tr>';
    html += '<tr><td>Shutdown Time</td><td>' + fmtNum(p.shutdown_time_h) + ' h</td></tr>';
    html += '</table></div>';

    html += '<div class="popup-section"><div class="popup-section-title">Costs (JPY)</div><table>';
    html += '<tr><td>Startup</td><td>' + fmtNum(p.startup_cost_jpy) + '</td></tr>';
    html += '<tr><td>Shutdown</td><td>' + fmtNum(p.shutdown_cost_jpy) + '</td></tr>';
    html += '<tr><td>Fuel</td><td>' + fmtNum(p.fuel_cost_per_mwh_jpy) + ' /MWh</td></tr>';
    html += '</table></div>';

    html += '<div class="popup-section"><div class="popup-section-title">Efficiency & Emissions</div><table>';
    html += '<tr><td>Heat Rate</td><td>' + fmtNum(p.heat_rate_kj_per_kwh) + ' kJ/kWh</td></tr>';
    html += '<tr><td>CO2</td><td>' + fmtNum(p.co2_intensity_kg_per_mwh) + ' kg/MWh</td></tr>';
    if (p.capacity_factor != null) html += '<tr><td>Capacity Factor</td><td>' + (p.capacity_factor * 100).toFixed(0) + '%</td></tr>';
    html += '</table></div>';

    html += '<div class="popup-section"><div class="popup-section-title">Reliability & Lifecycle</div><table>';
    if (p.planned_outage_rate != null) html += '<tr><td>Planned Outage</td><td>' + (p.planned_outage_rate * 100).toFixed(1) + '%</td></tr>';
    if (p.forced_outage_rate != null) html += '<tr><td>Forced Outage</td><td>' + (p.forced_outage_rate * 100).toFixed(1) + '%</td></tr>';
    html += '<tr><td>Lifetime</td><td>' + fmtNum(p.typical_lifetime_years) + ' years</td></tr>';
    html += '<tr><td>Construction</td><td>' + fmtNum(p.typical_construction_years) + ' years</td></tr>';
    html += '</table></div>';

    html += '</div>';
    return html;
}

// ── Enriched data lookup by coordinates ──

var _enrichedSubIndex = null;
var _enrichedGenIndex = null;

function buildSpatialIndex(geojson) {
    if (!geojson || !geojson.features) return {};
    var idx = {};
    for (var i = 0; i < geojson.features.length; i++) {
        var f = geojson.features[i];
        if (!f.geometry || !f.geometry.coordinates) continue;
        var c = f.geometry.coordinates;
        if (c.length < 2 || c[0] == null || c[1] == null) continue;
        var key = c[0].toFixed(4) + "," + c[1].toFixed(4);
        idx[key] = f.properties;
    }
    return idx;
}

function lookupEnrichedSub(lon, lat) {
    if (!_enrichedSubIndex && enrichedSubData) {
        _enrichedSubIndex = buildSpatialIndex(enrichedSubData);
    }
    if (!_enrichedSubIndex) return null;
    var key = lon.toFixed(4) + "," + lat.toFixed(4);
    return _enrichedSubIndex[key] || null;
}

function lookupEnrichedGen(lon, lat) {
    if (!_enrichedGenIndex && enrichedGenData) {
        _enrichedGenIndex = buildSpatialIndex(enrichedGenData);
    }
    if (!_enrichedGenIndex) return null;
    var key = lon.toFixed(4) + "," + lat.toFixed(4);
    return _enrichedGenIndex[key] || null;
}

// ── Region list ──

function buildRegionList(containerId) {
    var list = document.getElementById(containerId);
    if (!list || !regionsData.length) return;

    list.innerHTML = "";

    // "All Regions" button
    var allBtn = document.createElement("button");
    allBtn.className = "region-btn active";
    allBtn.innerHTML = '<span>\u5168\u56fd</span>';
    allBtn.onclick = function () { selectRegion(null); };
    list.appendChild(allBtn);

    // Individual regions
    for (var i = 0; i < regionsData.length; i++) {
        (function (r) {
            var btn = document.createElement("button");
            btn.className = "region-btn";
            btn.dataset.region = r.id;
            var colorDot = '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' +
                (REGION_COLORS[r.id] || "#999") + ';margin-right:5px;vertical-align:middle"></span>';
            // 左バーを短く: 地域名だけをチップに。英語名と件数はマウスを置くと出す(io 一新 2026-10-21)
            btn.innerHTML = "<span>" + colorDot + r.name_ja + "</span>";
            btn.title = r.name_en + " ・ 変電所と送電線 " + (r.substations + r.lines).toLocaleString("ja-JP");
            btn.onclick = function () { selectRegion(r.id); };
            list.appendChild(btn);
        })(regionsData[i]);
    }
}

async function initRegionList() {
    try {
        var res = await fetch("./data/map/regions.json?v=" + Date.now());
        if (!res.ok) return;
        regionsData = await res.json();
        buildRegionList("region-list");
        buildRegionList("area-region-list");
    } catch (err) {
        console.error("Failed to load regions:", err);
    }
}

function setActiveRegionBtn(region, containerSelector) {
    var container = containerSelector || "#region-list";
    document.querySelectorAll(container + " .region-btn").forEach(function (btn) {
        btn.classList.toggle("active", btn.dataset.region === region);
    });
    if (!region) {
        var first = document.querySelector(container + " .region-btn:first-child");
        if (first) first.classList.add("active");
    }
}

// ── Status ──

function setStatus(msg) {
    var el = document.getElementById("status-text");
    if (el) el.textContent = msg;
}

// ── CSV Download ──

function geojsonToCSV(geojson, columns) {
    if (!geojson || !geojson.features || !geojson.features.length) return null;

    if (!columns) {
        var keySet = {};
        for (var i = 0; i < Math.min(geojson.features.length, 50); i++) {
            var p = geojson.features[i].properties;
            for (var k in p) {
                if (k.charAt(0) !== "_") keySet[k] = true;
            }
        }
        keySet["latitude"] = true;
        keySet["longitude"] = true;
        columns = Object.keys(keySet).sort();
    }

    var rows = [columns.join(",")];
    for (var j = 0; j < geojson.features.length; j++) {
        var feat = geojson.features[j];
        var props = feat.properties;
        var coords = feat.geometry ? feat.geometry.coordinates : [];
        var vals = [];
        for (var c = 0; c < columns.length; c++) {
            var col = columns[c];
            var val;
            if (col === "latitude") val = coords.length >= 2 ? coords[1] : "";
            else if (col === "longitude") val = coords.length >= 2 ? coords[0] : "";
            else val = props[col];

            if (val == null) val = "";
            val = String(val);
            if (val.indexOf(",") >= 0 || val.indexOf("\n") >= 0 || val.indexOf('"') >= 0) {
                val = '"' + val.replace(/"/g, '""') + '"';
            }
            vals.push(val);
        }
        rows.push(vals.join(","));
    }
    return rows.join("\n");
}

function downloadCSV(csv, filename) {
    var bom = "\uFEFF";
    var blob = new Blob([bom + csv], { type: "text/csv;charset=utf-8;" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
}

var GEN_CSV_COLUMNS = [
    "name", "operator", "region", "fuel_type", "fuel_type_ja", "fuel_type_en",
    "category", "dispatchable", "capacity_mw", "p_min_mw",
    "ramp_up_mw_per_h", "ramp_down_mw_per_h",
    "min_up_time_h", "min_down_time_h", "startup_time_h", "shutdown_time_h",
    "startup_cost_jpy", "shutdown_cost_jpy", "fuel_cost_per_mwh_jpy",
    "heat_rate_kj_per_kwh", "co2_intensity_kg_per_mwh",
    "planned_outage_rate", "forced_outage_rate", "capacity_factor",
    "typical_lifetime_years", "typical_construction_years",
    "latitude", "longitude",
];

var SUB_CSV_COLUMNS = [
    "osm", "name", "name_en", "name_reading", "operator", "operator_en",
    "region", "region_ja",
    "voltage_kv", "voltage_source", "voltage_label", "frequency_hz", "rating",
    "substation_type", "category", "category_ja", "gas_insulated", "building",
    "ref", "addr_city", "addr_province", "website", "operator_wikidata",
    "latitude", "longitude",
];

var LINE_CSV_COLUMNS = null;

async function downloadGeneratorsCSV() {
    var data = enrichedGenData;
    if (!data) {
        try {
            var res = await fetch("./data/generators.geojson");
            if (res.ok) data = await res.json();
        } catch (e) {}
    }
    if (!data) { alert("Generator data not available"); return; }
    var csv = geojsonToCSV(data, GEN_CSV_COLUMNS);
    downloadCSV(csv, "generators.csv");
}

async function downloadSubstationsCSV() {
    // CSV は全件フル属性のリッチな供給元(substations.geojson)を直接読む。
    // (マップ表示の属性は subs_*.geojson に焼き込み済みだが、CSV は全属性が価値)。
    var data = null;
    try {
        var res = await fetch("./data/substations.geojson");
        if (res.ok) data = await res.json();
    } catch (e) {}
    if (!data) { alert("Substation data not available"); return; }
    var csv = geojsonToCSV(data, SUB_CSV_COLUMNS);
    downloadCSV(csv, "substations.csv");
}

async function downloadLinesCSV() {
    var data = rawLineData;
    if (!data) {
        try {
            var res = await fetch("./data/map/lines_all.geojson");
            if (res.ok) data = await res.json();
        } catch (e) {}
    }
    if (!data) { alert("Line data not available"); return; }
    var csv = geojsonToCSV(data, LINE_CSV_COLUMNS);
    downloadCSV(csv, "transmission_lines.csv");
}

// ── List panel ──

var LIST_MAX = 1500; // 全国表示時の上限

function buildLists() {
    listSubsData = [];
    listLineData = [];
    listGenData  = [];

    // 変電所: 電圧フィルター反映済みの rawSubData から収集
    if (rawSubData && rawSubData.features) {
        for (var i = 0; i < rawSubData.features.length; i++) {
            var f = rawSubData.features[i];
            if (!f.geometry || f.geometry.type !== "Point") continue;
            var p = f.properties;
            var name = cleanName(p._display_name || p.name).trim();
            if (!name) continue;
            listSubsData.push({
                name: name,
                kv:   p._voltage_kv || 0,
                region:    p._region || "",
                region_ja: p._region_ja || REGION_NAMES_JA[p._region] || "",
                lat: f.geometry.coordinates[1],
                lon: f.geometry.coordinates[0],
            });
        }
    }

    // 送電線: rawLineData から名前付きラインを名前+リージョン単位で集約
    if (rawLineData && rawLineData.features) {
        var lineMap = {};
        for (var j = 0; j < rawLineData.features.length; j++) {
            var lf = rawLineData.features[j];
            if (!lf.geometry) continue;
            var lp = lf.properties;
            var lname = (lp._display_name || lp.name || "").trim();
            if (!lname) continue;
            var coords = lf.geometry.coordinates;
            if (!coords || !coords.length) continue;
            var mid = coords[Math.floor(coords.length / 2)];
            var key = lname + "\x00" + (lp._region || "");
            if (lineMap[key]) {
                lineMap[key].count++;
            } else {
                lineMap[key] = {
                    name: lname,
                    kv:   lp._voltage_kv || 0,
                    region:    lp._region || "",
                    region_ja: lp._region_ja || REGION_NAMES_JA[lp._region] || "",
                    lat: mid[1],
                    lon: mid[0],
                    count: 1,
                };
            }
        }
        listLineData = Object.values(lineMap);
    }

    // 発電所: rawPlantData から収集（表示フィルター反映済み）
    if (rawPlantData && rawPlantData.features) {
        for (var k = 0; k < rawPlantData.features.length; k++) {
            var gf = rawPlantData.features[k];
            if (!gf.geometry || !gf.geometry.coordinates) continue;
            var gp = gf.properties;
            var gname = (gp._display_name || gp.name || "").trim();
            if (!gname) continue;
            listGenData.push({
                name: gname,
                fuel: gp.fuel_type || "unknown",
                mw:   gp.capacity_mw || 0,
                region:    gp._region || "",
                region_ja: REGION_NAMES_JA[gp._region] || "",
                lat: gf.geometry.coordinates[1],
                lon: gf.geometry.coordinates[0],
            });
        }
    }

    renderListPanel();
}

function renderListPanel() {
    var subsEl  = document.getElementById("list-tab-subs");
    var lineEl  = document.getElementById("list-tab-lines");
    var genEl   = document.getElementById("list-tab-plants");
    if (!subsEl || !lineEl || !genEl) return;

    var sortedSubs  = sortListData(listSubsData.slice(), listCurrentSort, "sub");
    var sortedLines = sortListData(listLineData.slice(),  listCurrentSort, "line");
    var sortedGen   = sortListData(listGenData.slice(),   listCurrentSort, "gen");

    var truncSubs  = sortedSubs.length  > LIST_MAX;
    var truncLines = sortedLines.length > LIST_MAX;
    var truncGen   = sortedGen.length   > LIST_MAX;
    if (truncSubs)  sortedSubs  = sortedSubs.slice(0, LIST_MAX);
    if (truncLines) sortedLines = sortedLines.slice(0, LIST_MAX);
    if (truncGen)   sortedGen   = sortedGen.slice(0, LIST_MAX);

    function renderSubEntry(s) {
        return '<div class="list-entry" style="border-left-color:' + voltageColor(s.kv) + '"' +
            ' onclick="map.setView([' + s.lat + ',' + s.lon + '],14)">' +
            '<b>' + escHtml(s.name) + '</b>' +
            '<small>' + (s.kv > 0 ? s.kv + "kV" : "") + (s.region_ja ? " " + s.region_ja : "") + "</small>" +
            "</div>";
    }
    function renderLineEntry(l) {
        var countStr = l.count > 1 ? ' <span style="color:#e94560">×' + l.count + '</span>' : "";
        return '<div class="list-entry" style="border-left-color:' + voltageColor(l.kv) + '"' +
            ' onclick="map.setView([' + l.lat + ',' + l.lon + '],12)">' +
            '<b>' + escHtml(l.name) + countStr + '</b>' +
            '<small>' + (l.kv > 0 ? l.kv + "kV" : "") + (l.region_ja ? " " + l.region_ja : "") + "</small>" +
            "</div>";
    }
    function renderGenEntry(g) {
        return '<div class="list-entry" style="border-left-color:' + (FUEL_COLORS[g.fuel] || FUEL_COLORS.unknown) + '"' +
            ' onclick="map.setView([' + g.lat + ',' + g.lon + '],14)">' +
            '<b>' + escHtml(g.name) + '</b>' +
            '<small>' + g.fuel + (g.mw > 0 ? " " + g.mw + "MW" : "") + "</small>" +
            "</div>";
    }

    var truncMsg = '<div class="list-trunc">上位' + LIST_MAX + '件表示。リージョンを絞り込んでください。</div>';
    subsEl.innerHTML  = sortedSubs.map(renderSubEntry).join("")   + (truncSubs  ? truncMsg : "") || '<div class="list-empty">データなし</div>';
    lineEl.innerHTML  = sortedLines.map(renderLineEntry).join("") + (truncLines ? truncMsg : "") || '<div class="list-empty">データなし</div>';
    genEl.innerHTML   = sortedGen.map(renderGenEntry).join("")    + (truncGen   ? truncMsg : "") || '<div class="list-empty">データなし</div>';

    var tabs = document.querySelectorAll("#sublist .list-tab-btn");
    var counts = [sortedSubs.length, sortedLines.length, sortedGen.length];
    var labels = ["変電所", "送電線", "発電所"];
    tabs.forEach(function (btn, i) {
        btn.textContent = labels[i] + " (" + counts[i] + (i === 0 && truncSubs || i === 1 && truncLines || i === 2 && truncGen ? "+" : "") + ")";
    });
}

// 名前順: かな・漢字で始まる名前 → 英字 → 数字・記号で始まる名前(「3/4号 開閉所」「1丁目変電所」
// のように OSM の名前が欠けた行)。欠けた行が一覧の先頭を占めていた(io 一新 2026-10-21)
function nameRank(n) {
    if (/^[\u3040-\u30ff\u3400-\u9fff]/.test(n)) return 0;
    if (/^[A-Za-z]/.test(n)) return 1;
    return 2;
}

function byName(a, b) {
    return (nameRank(a.name) - nameRank(b.name)) || a.name.localeCompare(b.name, "ja");
}

function sortListData(arr, mode) {
    if (mode === "name")    return arr.sort(byName);
    if (mode === "voltage") return arr.sort(function (a, b) { return ((b.kv || b.mw || 0) - (a.kv || a.mw || 0)) || byName(a, b); });
    if (mode === "area")    return arr.sort(function (a, b) {
        // 北海道 → 沖縄 の順(地域 ID のアルファベット順ではなく)
        var ia = REGION_ORDER.indexOf(a.region), ib = REGION_ORDER.indexOf(b.region);
        var d = (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
        return d !== 0 ? d : byName(a, b);
    });
    return arr;
}

function escHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function showListTab(tab, btn) {
    listCurrentTab = tab;
    ["subs", "lines", "plants"].forEach(function (t) {
        var el = document.getElementById("list-tab-" + t);
        if (el) el.style.display = t === tab ? "" : "none";
    });
    document.querySelectorAll("#sublist .list-tab-btn").forEach(function (b) { b.classList.remove("active"); });
    if (btn) btn.classList.add("active");
}

function filterListPanel(q) {
    var el = document.getElementById("list-tab-" + listCurrentTab);
    if (!el) return;
    var ql = q.toLowerCase();
    el.querySelectorAll(".list-entry").forEach(function (e) {
        e.style.display = e.textContent.toLowerCase().indexOf(ql) >= 0 ? "" : "none";
    });
}

function sortListPanel(mode) {
    listCurrentSort = mode;
    document.querySelectorAll("#sublist .list-sort-btn").forEach(function (b) { b.classList.remove("active"); });
    var id = "listSort" + mode.charAt(0).toUpperCase() + mode.slice(1) + "Btn";
    var btn = document.getElementById(id);
    if (btn) btn.classList.add("active");
    renderListPanel();
}

// ── 発電所種別フィルター ──────────────────────────────────────

function buildFuelCheckboxes() {
    var container = document.getElementById("fuel-checkboxes-container");
    if (!container) return;
    container.innerHTML = "";
    FUEL_ENTRIES.forEach(function(entry) {
        var key = entry[0], nameJa = entry[1];
        var color = FUEL_COLORS[key] || FUEL_COLORS.unknown;

        var label = document.createElement("label");
        label.className = "fuel-cb-label";
        label.title = entry[2];

        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = fuelTypeFilter.has(key);
        cb.dataset.fuel = key;
        cb.addEventListener("change", function() {
            if (this.checked) fuelTypeFilter.add(key);
            else fuelTypeFilter.delete(key);
            renderLayers();
        });

        var dot = document.createElement("span");
        dot.className = "fuel-dot";
        dot.style.background = color;

        var name = document.createElement("span");
        name.className = "fuel-name";
        name.textContent = nameJa;

        label.appendChild(cb);
        label.appendChild(dot);
        label.appendChild(name);
        container.appendChild(label);
    });
}

function setAllFuelTypes(on) {
    if (on) {
        FUEL_TYPES_ALL.forEach(function(k) { fuelTypeFilter.add(k); });
    } else {
        fuelTypeFilter.clear();
    }
    var container = document.getElementById("fuel-checkboxes-container");
    if (container) {
        container.querySelectorAll("input[type=checkbox]").forEach(function(cb) {
            cb.checked = on;
        });
    }
    renderLayers();
}

// ── 地形オーバーレイ ──────────────────────────────────────────
function toggleTerrain(key, on) {
    var def = TERRAIN_DEFS[key];
    if (!def) return;
    if (on) {
        if (!terrainLayers[key]) {
            terrainLayers[key] = L.tileLayer(def.url, {
                pane: "terrainPane",
                opacity: terrainOpacity,
                maxNativeZoom: def.maxNativeZoom,
                maxZoom: 18,
                attribution: '&copy; <a href="https://maps.gsi.go.jp/development/ichiran.html">国土地理院</a>',
            });
        }
        terrainLayers[key].addTo(map);
    } else {
        if (terrainLayers[key]) map.removeLayer(terrainLayers[key]);
    }
}

function setTerrainOpacity(val) {
    terrainOpacity = val / 100;
    Object.keys(terrainLayers).forEach(function(key) {
        if (terrainLayers[key]) terrainLayers[key].setOpacity(terrainOpacity);
    });
}

// ── RE適地スコアオーバーレイ ─────────────────────────────────
function toggleScore(on) {
    scoreVisible = (on !== undefined) ? on : !scoreVisible;
    var chk = document.getElementById("chk-score");
    if (chk) chk.checked = scoreVisible;
    if (scoreVisible) {
        if (!scoreTileLayer) {
            scoreTileLayer = L.tileLayer(SCORE_TILE_BASE + "/{z}/{x}/{y}.png", {
                pane: "scorePane",
                opacity: scoreOpacity,
                maxNativeZoom: 9,
                maxZoom: 18,
            });
        }
        scoreTileLayer.addTo(map);
    } else {
        if (scoreTileLayer) map.removeLayer(scoreTileLayer);
    }
}

function setScoreOpacity(val) {
    scoreOpacity = val / 100;
    if (scoreTileLayer) scoreTileLayer.setOpacity(scoreOpacity);
}

// ── 系統図突合オーバーレイ (open-keitouzu 食い違い候補・未採用) ─────────
// 公式系統図のみが主張する接続。built正典には未採用(人間判断待ち)なので
// 本線とは別レイヤ・破線マゼンタで描く。幾何は両端直線で実経路ではない。
var KEITOUZU_COLOR = "#e91e63";
function toggleKeitouzu(on) {
    keitouzuVisible = (on !== undefined) ? on : !keitouzuVisible;
    var chk = document.getElementById("chk-keitouzu");
    if (chk) chk.checked = keitouzuVisible;
    if (!keitouzuVisible) {
        if (keitouzuLayer) map.removeLayer(keitouzuLayer);
        return;
    }
    if (keitouzuLayer) { keitouzuLayer.addTo(map); AGJMap.raise(substationLayer, plantLayer); return; }
    fetch("./data/keitouzu_divergent.geojson")
        .then(function (r) { return r.json(); })
        .then(function (data) {
            keitouzuData = data;
            var hint = document.getElementById("keitouzu-ov-hint");
            if (hint && data.features) hint.textContent = "(未採用" + data.features.length + "本)";
            keitouzuLayer = L.geoJSON(data, {
                style: function () {
                    return {
                        color: KEITOUZU_COLOR,
                        weight: 2.5,
                        opacity: 0.85,
                        dashArray: "7 6",
                    };
                },
                onEachFeature: function (feature, layer) {
                    var p = feature.properties;
                    var fromN = p.from_alias || p.from_name;
                    var toN = p.to_alias || p.to_name;
                    var sev = (p._built_hops === null || p._built_hops === undefined)
                        ? "断絶(builtでは別成分)" : "builtでは " + p._built_hops + " ホップ先";
                    var kHtml = (
                        "<b style='color:" + KEITOUZU_COLOR + "'>系統図のみの接続(未採用)</b><br>" +
                        "<b>" + (p.line || "無名") + "</b> " + p.voltage_kv + "kV<br>" +
                        fromN + " — " + toN + "<br>" +
                        "<span style='font-size:11px'>" + sev + "</span><br>" +
                        (p._xwalk_suspect ? "<span style='font-size:11px;color:#ff9800'>⚠ 直線" + p._span_deg + "度 — 名前照合の誤マッチ疑い(crosswalk側)</span><br>" : "") +
                        "<span style='font-size:11px;color:#666'>根拠: " + (p.evidence || "") + "</span><br>" +
                        "<span style='font-size:11px;color:#666'>出典: " + p.source_ref + " (open-keitouzu)</span><br>" +
                        "<span style='font-size:11px'>⚠ built正典で未再現の裁定待ち候補。直線描画=実経路ではない</span>"
                    );
                    AGJMap.bindCard(layer, function () {
                        return { kind: "系統図のみの接続（未採用）", color: KEITOUZU_COLOR,
                                 title: p.line || (fromN + " — " + toN), html: kHtml };
                    });
                    layer.bindTooltip(
                        "系統図のみ(未採用) " + (p.line || fromN + "—" + toN) + " | " + p.voltage_kv + "kV",
                        { sticky: true });
                },
            }).addTo(map);
            AGJMap.raise(substationLayer, plantLayer);
        })
        .catch(function (e) { console.error("keitouzu overlay load error:", e); });
}

function toggleListPanel(show) {
    listPanelVisible = show;
    var panel = document.getElementById("sublist");
    var toggleBtn = document.getElementById("list-toggle-btn");
    if (panel) panel.classList.toggle("visible", show);
    if (toggleBtn) toggleBtn.style.display = show ? "none" : "";
    if (show && rawSubData) buildLists();
    _syncUiToggles();
}

function toggleSidebar() {
    sidebarVisible = !sidebarVisible;
    var sidebar = document.getElementById("sidebar");
    if (sidebar) sidebar.style.display = sidebarVisible ? "" : "none";
    _syncUiToggles();
}

function toggleLegend() {
    legendVisible = !legendVisible;
    if (legendControl) {
        if (legendVisible) legendControl.addTo(map);
        else map.removeControl(legendControl);
    }
    _syncUiToggles();
}

function _syncUiToggles() {
    var b = document.getElementById("btn-toggle-sidebar");
    var l = document.getElementById("btn-toggle-legend");
    var p = document.getElementById("btn-toggle-list");
    if (b) b.classList.toggle("inactive", !sidebarVisible);
    if (l) l.classList.toggle("inactive", !legendVisible);
    if (p) p.classList.toggle("inactive", !listPanelVisible);
}

// ── 電圧のチップ(左バー) ──
// <div class="seg" data-for="min-kv"> のボタンを押すと、隠した select に値を入れて change を送る
// (既存の change の処理 = loadData をそのまま使う)。
function initSegments() {
    document.querySelectorAll(".seg[data-for]").forEach(function (seg) {
        var sel = document.getElementById(seg.dataset.for);
        if (!sel) return;
        function sync() {
            seg.querySelectorAll("button").forEach(function (b) {
                var on = b.dataset.v === sel.value;
                b.classList.toggle("active", on);
                b.setAttribute("aria-pressed", String(on));
            });
        }
        seg.querySelectorAll("button").forEach(function (b) {
            b.addEventListener("click", function () {
                if (sel.value === b.dataset.v) return;
                sel.value = b.dataset.v;
                sel.dispatchEvent(new Event("change"));
                sync();
            });
        });
        sel.addEventListener("change", sync);
        sync();
    });
}

function setAreaColorBy(v) {
    areaColorBy = v === "freq" ? "freq" : "area";
    document.querySelectorAll("#area-color-by button").forEach(function (b) { b.classList.toggle("active", b.dataset.v === areaColorBy); });
    updateLegend();
    renderLayers();
}

// ── Init ──

document.addEventListener("DOMContentLoaded", function () {
    initMap();
    initTabs();
    initSegments();
    // 詳細カードを出しているあいだは、右下の一覧パネルを隠す(css/map_ui.css)
    map.on("agjcardopen", function () { document.body.classList.add("agj-card-open"); });
    map.on("agjcardclose", function () { document.body.classList.remove("agj-card-open"); });
    initRegionList();
    buildFuelCheckboxes();

    // モバイル(≤768px)は一覧パネルを初期非表示にして地図を主役に(「☰ リスト」で開ける)
    if (window.matchMedia && window.matchMedia("(max-width: 768px)").matches) {
        toggleListPanel(false);
    }

    // Layer visibility checkboxes (synced across tabs)
    document.querySelectorAll(".layer-cb").forEach(function (cb) {
        cb.addEventListener("change", function () {
            var key = this.dataset.layer;
            layerVisible[key] = this.checked;
            // Sync all checkboxes with same data-layer
            document.querySelectorAll('.layer-cb[data-layer="' + key + '"]').forEach(function (el) {
                el.checked = layerVisible[key];
            });
            renderLayers();
        });
    });

    // Voltage filter (系統図 tab)
    var minKvSelect = document.getElementById("min-kv");
    if (minKvSelect) {
        minKvSelect.addEventListener("change", function () {
            var v = parseFloat(this.value);
            tabState.voltage.minKv = v;
            loadData(v);
        });
    }

    // Voltage filter (エリア tab)
    var areaMinKvSelect = document.getElementById("area-min-kv");
    if (areaMinKvSelect) {
        areaMinKvSelect.addEventListener("change", function () {
            var v = parseFloat(this.value);
            tabState.region.minKv = v;
            loadData(v);
        });
    }

    // Plant filter dropdown
    var plantFilterSelect = document.getElementById("plant-filter");
    if (plantFilterSelect) {
        plantFilterSelect.addEventListener("change", function () {
            plantFilter = this.value;
            loadPlantData().then(function () { renderLayers(); });
        });
    }

    // CSV download buttons
    var dlGen = document.getElementById("dl-generators");
    var dlSub = document.getElementById("dl-substations");
    var dlLines = document.getElementById("dl-lines");
    if (dlGen) dlGen.addEventListener("click", downloadGeneratorsCSV);
    if (dlSub) dlSub.addEventListener("click", downloadSubstationsCSV);
    if (dlLines) dlLines.addEventListener("click", downloadLinesCSV);

    // Load enriched data, then load map data
    loadEnrichedData().then(function () {
        loadData(275);
    });
});
