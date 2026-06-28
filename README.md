# OSM Urban Analysis — Grasshopper Python Toolkit

> **CDRF 2026 Design Research**
> 基於真實都市地理空間理論的 Grasshopper / Rhino 分析工具組

---

## 目錄 Table of Contents

1. [系統概覽](#系統概覽)
2. [理論依據](#理論依據)
3. [元件說明](#元件說明)
   - [osm-gh.py — OSM 資料抓取與分析](#1-osm-ghpy--osm-資料抓取與分析)
   - [gh_landuse_filter.py — 土地使用資料流拆分](#2-gh_landuse_filterpy--土地使用資料流拆分)
   - [gh_dev_intensity.py — 開發強度模擬](#3-gh_dev_intensitypy--開發強度模擬)
   - [gh_vacant_sim.py — 空白地塊開發模擬](#4-gh_vacant_simpy--空白地塊開發模擬)
4. [複雜資料結構說明](#複雜資料結構說明)
5. [GH 接線架構](#gh-接線架構)
6. [使用方法](#使用方法)
7. [關鍵可調參數速查](#關鍵可調參數速查)
8. [參考文獻](#參考文獻)

---

## 系統概覽

本工具組在 **Grasshopper (Rhino 7/8)** 環境中以 GH Python Script 元件執行，透過 OpenStreetMap Overpass API 抓取真實都市資料，並依照學界認可之都市設計理論進行分析與視覺化。

```
┌─────────────────────────────────────────────────────────────┐
│                        WORKFLOW                             │
│                                                             │
│   Rhino 邊界曲線                                             │
│         │                                                   │
│         ▼                                                   │
│   ┌─────────────┐   building_tree (DataTree)                │
│   │  osm-gh.py  │ ──────────────────────────────────────┐   │
│   │  OSM 抓取   │   road_curves / poi_pts / landuse     │   │
│   └─────────────┘                                       │   │
│                                                         │   │
│         ┌───────────────────────────────────────────────┘   │
│         ▼                                                   │
│   ┌──────────────────┐   out_breps (filtered by use)        │
│   │ gh_landuse_      │ ───────────────────────────────┐     │
│   │ filter.py        │                                │     │
│   └──────────────────┘                                │     │
│                                                       │     │
│         ┌─────────────────────────────────────────────┘     │
│         ▼                                                   │
│   ┌──────────────────┐   out_breps (height-modified)        │
│   │ gh_dev_          │ ── 視覺化 / 3D 輸出                   │
│   │ intensity.py     │                                      │
│   └──────────────────┘                                      │
│                                                             │
│   ┌──────────────────┐   bldg_breps / open_space            │
│   │ gh_vacant_       │ ── 開發情境比較                       │
│   │ sim.py (獨立)    │                                      │
│   └──────────────────┘                                      │
└─────────────────────────────────────────────────────────────┘
```

---

## 理論依據

| 分析模組 | 理論來源 | 核心概念 |
|---------|---------|---------|
| 土地使用分類 | Lynch (1960) *Image of the City* | District 作為都市意象五元素之一 |
| 土地使用類別標準 | APA LBCS (2001) | Land-Based Classification Standards |
| 建物形態指標 | Moudon (1997) | BCR 建蔽率 / FAR 容積率 |
| 地塊形態學 | Conzen (1960) *Alnwick, Northumberland* | 基地分割的形態週期 |
| 道路網路整合度 | Hillier & Hanson (1984) *The Social Logic of Space* | Space Syntax 節點度數代理值 |
| 利益關係者分析 | Freeman (1984) *Strategic Management* | 依土地使用加權的關係人圖譜 |
| POI 可及性 | Hansen (1959) | 重力模型接近度評分 |
| 開發強度梯度 | Calthorpe (1993) *The Next American Metropolis* | TOD 三圈密度模型 |
| 圍合式街廓 | Conzen (1960) | 歐洲傳統院落型街廓 |
| 排屋地塊劃分 | Duany & Plater-Zyberk (1991) | New Urbanism 步行街廓 |
| 高塔型開發 | Le Corbusier / CIAM (1933) | 點塔於景觀中 |
| 都市多樣性 | Jacobs (1961) *Death and Life of Great American Cities* | 四條件自動核對 |
| 台灣法規容積 | 都市計畫法施行細則 §30 | 住一~商四各分區 FAR 上限 |

---

## 元件說明

### 1. `osm-gh.py` — OSM 資料抓取與分析

**功能：** 以 Rhino 邊界曲線向 OpenStreetMap Overpass API 查詢，輸出建物、道路、POI、土地使用區塊，並依土地使用類別組織為 Grasshopper DataTree。

#### GH 輸入參數

| 參數名稱 | 型別 | 說明 | 典型值 |
|---------|------|------|-------|
| `boundary` | Curve | Rhino 世界 XY 中的封閉邊界曲線（單位：公尺） | 手繪多邊形 |
| `origin_lat` | float | Rhino 世界原點的緯度 | `25.0478`（台北） |
| `origin_lon` | float | Rhino 世界原點的經度 | `121.5319` |
| `floor_h` | float | 每層樓高（公尺）；台灣建築法預設 3.2 m | `3.2` |
| `run` | bool | 設為 True 觸發抓取 | `True` |

#### GH 輸出參數

| 參數名稱 | 型別 | 說明 |
|---------|------|------|
| `building_breps` | list\[Brep\] | 所有建物擠出 Brep（平坦列表） |
| `building_colors` | list\[Color\] | 依土地使用類別的 APA LBCS 標準色 |
| `building_meta` | list\[str\] | 每棟建物的 JSON 字串（見下方結構） |
| `building_tree` | **DataTree** | 依土地使用分支的建物 Brep（重要） |
| `building_color_tree` | **DataTree** | 對應色彩 DataTree |
| `building_meta_tree` | **DataTree** | 對應 JSON metadata DataTree |
| `lu_keys` | list\[str\] | DataTree 分支索引對應的土地使用名稱列表 |
| `road_curves` | list\[Curve\] | 道路曲線 |
| `road_meta` | list\[str\] | 含 Space Syntax 整合度分數的 JSON |
| `poi_pts` | list\[Point3d\] | POI 座標 |
| `poi_meta` | list\[str\] | 含 Hansen 可及性評分的 JSON |
| `landuse_curves` | list\[Curve\] | 土地使用區塊輪廓線 |
| `analysis_report` | str | 形態指標 + 路網摘要文字報告 |
| `stakeholder_report` | str | Freeman 利益關係者分析報告 |

#### DataTree 分支結構

`building_tree` 的分支順序由 `LAND_USE_ORDER` 決定（程式碼第 80 行）：

```
Branch {0}  →  residential   住宅
Branch {1}  →  commercial    商業
Branch {2}  →  retail        零售
Branch {3}  →  industrial    工業
Branch {4}  →  institutional 機關
Branch {5}  →  education     教育
Branch {6}  →  healthcare    醫療
Branch {7}  →  religious     宗教
Branch {8}  →  transport     交通
Branch {9}  →  leisure       休閒
Branch {10} →  park          公園
Branch {11} →  mixed_use     混合使用
Branch {12} →  unknown       未分類
```

> ⚠️ **重要**：`lu_keys` 輸出列表的索引對應 DataTree 分支編號。若要單獨取用住宅建物，
> 在 `gh_landuse_filter.py` 的 `filter_use` 輸入 `"residential"`，即取 Branch {0}。

#### `building_meta` JSON 結構

```json
{
  "land_use":     "residential",
  "height_m":     9.6,
  "footprint_m2": 142.5,
  "name":         "建物名稱（若有）",
  "levels":       "3",
  "addr_street":  "中山北路",
  "addr_housen":  "12",
  "building_tag": "apartments"
}
```

---

### 2. `gh_landuse_filter.py` — 土地使用資料流拆分

**功能：** 從 `osm-gh.py` 的 DataTree 輸出中，按土地使用類別萃取平坦列表，讓不同使用類型能接入獨立的下游元件。

#### 關鍵可調項目

```python
# filter_use 輸入範例（以逗號分隔多個類別）：
"residential"                    # 只取住宅
"commercial,retail"              # 取商業 + 零售
"residential,commercial,mixed_use"  # 混合使用區
""                               # 空字串 = 傳回所有類別
```

#### GH 輸出

| 參數名稱 | 說明 |
|---------|------|
| `out_breps` | 篩選後的建物 Brep 平坦列表 |
| `out_colors` | 對應色彩 |
| `out_meta` | 對應 JSON metadata |
| `out_labels` | 每個建物的土地使用標籤（用於圖例） |
| `summary` | 各類別數量文字摘要 |

---

### 3. `gh_dev_intensity.py` — 開發強度模擬

**功能：** 將現有建物 Brep 的高度依目標 FAR / BCR 或 TOD 梯度重新縮放，輸出修改後的量體與強度報告。

> **理論**：Moudon (1997) 形態指標 + Calthorpe (1993) TOD 三圈模型 + 台灣建築法分區容積

#### 三種運算模式 (`mode` 參數)

| `mode` | 名稱 | 算法 | 使用時機 |
|--------|------|------|---------|
| `0` | 均勻 FAR 縮放 | `new_h = old_h × (target_FAR / current_FAR)` | 整體提升容積 |
| `1` | TOD 梯度 | `new_h = old_h × scale × tod_multiplier(distance)` | 捷運站周邊模擬 |
| `2` | 台灣法規上限 | 縮放後取 `min(new_h, zone_FAR_limit × floor_h / BCR)` | 法定容積驗核 |

#### TOD 密度梯度（`mode=1`，Calthorpe 1993）

```
距離捷運站 0–200 m   → 密度係數 1.00 (核心 core)
距離捷運站 200–400 m → 密度係數 0.65 (一般 general)
距離捷運站 400–800 m → 密度係數 0.35 (次要 secondary)
距離捷運站 > 800 m   → 密度係數 0.15 (背景 background)
```

#### 台灣法規容積上限（`mode=2`，`zone_type` 參數）

```python
# zone_type 可填入下列台灣分區代碼：
TAIWAN_FAR_LIMITS = {
    "住一": (0.6,  0.30),   # (FAR上限, BCR上限)
    "住二": (1.2,  0.35),
    "住三": (1.5,  0.45),
    "住四": (2.25, 0.55),
    "住五": (3.0,  0.60),
    "商一": (3.0,  0.55),
    "商二": (5.0,  0.65),
    "商三": (6.0,  0.70),
    "商四": (8.0,  0.75),
    "工業": (2.0,  0.55),
    "混合": (3.0,  0.60),
}
```

#### 高度縮放實作說明

Brep 不是從頭重建，而是**對每棟建物以其 Z=0 底面中心為軸心縮放**：

```python
# gh_dev_intensity.py 第 88–97 行
bb = brep.GetBoundingBox(True)
cx = (bb.Min.X + bb.Max.X) * 0.5
cy = (bb.Min.Y + bb.Max.Y) * 0.5
pivot_plane = rg.Plane(rg.Point3d(cx, cy, 0), ...)
xf = rg.Transform.Scale(pivot_plane, 1.0, 1.0, new_h / old_h)
dup = brep.DuplicateBrep()
dup.Transform(xf)
```

> ⚠️ 此方法保留 XY 位置不動，僅縮放 Z 軸。若建物底面不在 Z=0，需先平移。

---

### 4. `gh_vacant_sim.py` — 空白地塊開發模擬

**功能：** 給定一個空白地塊邊界曲線，依五種都市設計形態學原型（`typology` 0–4）模擬地塊分割、建物量體和開放空間。

#### 五種開發形態 (`typology` 參數)

| `typology` | 名稱 | 理論來源 | 幾何邏輯 |
|------------|------|---------|---------|
| `0` | **圍合式街廓** Perimeter Block | Conzen (1960) | 向內偏移 × 2 → Boolean Difference |
| `1` | **獨棟高塔** Point Tower | CIAM 1933 | 中心矩形 BCR × site_area |
| `2` | **排屋** Row House | Duany & Plater-Zyberk (1991) | 依 frontage_w 分割長軸 |
| `3` | **裙樓+高塔** Podium Tower | 亞洲高密度都市 | 裙樓偏移 + 高塔疊加 |
| `4` | **TOD 混合使用** | Calthorpe (1993) | 三圈乘數決定層數 |

#### 排屋分割算法（`typology=2`）

```
地塊邊界框
      │
      ▼
判斷長軸方向（X 或 Y）
      │
      ▼
沿短軸以 frontage_w 等分 → n 個地塊
      │
      ▼
每個地塊扣除 setback_f（前）/ setback_r（後）/ setback_s（側）
      │
      ▼
剩餘面積 = 建物足跡 → 高度 = target_FAR × plot_site / footprint × floor_h
```

#### 圍合式街廓幾何（`typology=0`）

```python
# gh_vacant_sim.py simulate_perimeter_block()
outer_crv  = offset_inward(parcel, setback_f)          # 臨街面
court_crv  = offset_inward(parcel, setback_f + ring_depth)  # 庭院邊界
outer_solid = extrude(outer_crv, height)
court_solid = extrude(court_crv, height)
ring_brep   = Brep.CreateBooleanDifference(outer_solid, court_solid)
# ring_depth 由 target_BCR 反推：courtyard_area = outer_area × (1 - BCR)
```

#### Jacobs (1961) 四條件自動核對

程式執行後的 `dev_report` 輸出會自動評估：

```
條件 1 混合使用  → 是否含商業裙樓（typology 3/4 ✓，0/1/2 建議補充）
條件 2 短街廓    → 量測地塊周長，與 Jacobs 建議值 ≤ 180 m 比較
條件 3 建築年齡混合 → 提示保留現有建物（模擬為全新，需手動評估）
條件 4 密度集中  → 檢查 FAR ≥ 1.5（低於此值提出警告）
```

---

## 複雜資料結構說明

### Grasshopper DataTree

`osm-gh.py` 的 `building_tree` 使用 GH DataTree 結構，**與一般 list 不同**：

```
building_tree  (DataTree[object])
├── {0}  residential  → [Brep, Brep, Brep, ...]   ← 所有住宅建物
├── {1}  commercial   → [Brep, Brep, ...]
├── {2}  retail       → [Brep, ...]
...
└── {12} unknown      → [Brep, ...]
```

在 Grasshopper 中，DataTree 輸出需接到能接受 Tree 的元件（如 `Custom Preview`），
或先接 `Flatten` 元件轉為平坦列表。

**在 Python 中讀取特定分支：**
```python
from Grasshopper.Kernel.Data import GH_Path
branch_0 = building_tree.Branch(GH_Path(0))  # 取 residential
```

### JSON Metadata 字串

每個建物、道路、POI 的 metadata 都是 **JSON 序列化字串**，需用 `json.loads()` 解析：

```python
import json
meta = json.loads(building_meta[0])
print(meta["height_m"])      # → 9.6
print(meta["land_use"])      # → "residential"
print(meta["footprint_m2"])  # → 142.5
```

在 GH 中可用 `Panel` 直接讀 JSON 字串，或接 `gh_landuse_filter.py` 做進一步處理。

### 道路 JSON 含 Space Syntax 分數

```json
{
  "highway":     "primary",
  "name":        "中山北路",
  "maxspeed":    "50",
  "lanes":       "4",
  "oneway":      "no",
  "surface":     "asphalt",
  "integration": 0.847,
  "note":        "integration: Space Syntax local connectivity proxy (Hillier 1984)"
}
```

`integration` 值域 \[0, 1\]，越高表示該路段在路網中越具整合性（越多路段交會）。

---

## GH 接線架構

```
[Panel: origin_lat]  [Panel: origin_lon]  [Panel: floor_h]
         │                   │                    │
         └───────────────────┴────────────────────┘
                             │
[Curve: boundary] ─── ┌──────────────┐ ─── building_tree ───► [gh_landuse_filter]
[Toggle: run]    ──── │  osm-gh.py   │ ─── road_curves   ───► [Custom Preview]
                      └──────────────┘ ─── poi_pts        ───► [Point Display]
                                       ─── analysis_report ──► [Panel]
                                       ─── lu_keys ────────► [gh_landuse_filter]

[gh_landuse_filter]
  in: building_tree, lu_keys
  in: filter_use ◄── [Panel: "residential"]
  out: out_breps ──► [gh_dev_intensity]
  out: out_meta  ──► [gh_dev_intensity]

[gh_dev_intensity]
  in: in_breps ◄── out_breps
  in: in_meta  ◄── out_meta
  in: target_FAR ◄── [Number Slider: 0.6~8.0]
  in: mode       ◄── [Number Slider: 0/1/2]
  in: zone_type  ◄── [Panel: "商三"]
  out: out_breps ──► [Custom Preview] + bldg_colors

[Curve: parcel] ───► [gh_vacant_sim]
  in: typology  ◄── [Number Slider: 0~4]
  in: target_FAR ◄── [Number Slider]
  in: target_BCR ◄── [Number Slider: 0.1~0.8]
  out: bldg_breps ──► [Custom Preview]
  out: dev_report ──► [Panel]
```

---

## 使用方法

### 環境需求

- **Rhino 7** 或 **Rhino 8**（含 Grasshopper）
- Python 版本：IronPython 2.7（GH 內建）
- 網路連線（抓取 OSM Overpass API）

### 步驟

1. 開啟 Rhino，在 **Top 視圖**以世界 XY 平面繪製分析範圍邊界曲線
2. 開啟 Grasshopper，新增 **Python Script** 元件（GH → Maths → Script → Python Script）
3. 以 ZUI（元件左下角 `+` 按鈕）新增輸入 / 輸出參數（名稱需與文件中完全一致）
4. 將各 `.py` 檔內容貼入對應的 Python Script 元件
5. 設定 `origin_lat` / `origin_lon`（查詢方法：在 Google Maps 右鍵點擊基地範圍中心）
6. 連接線路後將 `run` 切換為 `True`

### 取得原點座標

```
1. 在 Rhino 中，Rhino 世界原點 (0,0,0) 對應現實中某個地理座標
2. 通常將基地左下角或中心設為 (0,0,0)
3. 在 Google Maps 點擊該位置 → 右下角會顯示 "緯度, 經度"
4. 將這兩個數字分別填入 origin_lat 和 origin_lon
```

---

## 關鍵可調參數速查

### 色彩分類（`osm-gh.py` 第 64–89 行）

```python
LAND_USE_COLORS = {
    'residential': drawing.Color.FromArgb(255, 255, 210,  90),  # 黃色
    'commercial':  drawing.Color.FromArgb(255, 220,  70,  50),  # 紅色
    # 修改 RGB 值即可自訂各類別顯示色
}
```

### OSM 查詢逾時（`osm-gh.py` 第 199 行）

```python
query = "[out:json][timeout:90];\n"  # 改大數值（秒）解決大範圍查詢超時
```

### 建物高度預設值（`osm-gh.py` 第 304–310 行）

```python
type_defaults = {
    "house":      6.4,    # 獨棟住宅
    "apartments": 15.0,   # 公寓大樓
    "commercial": 9.6,    # 商業建物
    # OSM 缺少高度資料時使用這些預設值，可依當地特性調整
}
```

### 圍合街廓庭院深度（`gh_vacant_sim.py` 第 155–162 行）

```python
court_side = math.sqrt(max(court_area, 1.0))
outer_side = math.sqrt(max(outer_area, 1.0))
ring_depth = max(4.0, (outer_side - court_side) * 0.5)
# ring_depth 最小值 4.0 m，可調整為當地最小建築深度
```

### TOD 三圈乘數（`gh_dev_intensity.py` 第 51–56 行）

```python
TOD_ZONES = [
    (200,  1.00),   # core 圈：0–200 m → 100% 密度
    (400,  0.65),   # general 圈：200–400 m → 65%
    (800,  0.35),   # secondary 圈：400–800 m → 35%
    (9999, 0.15),   # 800 m 以外 → 15%
    # 修改 radius 或 multiplier 以符合不同 TOD 設計策略
]
```

---

## 參考文獻

```
Alexander, C., Ishikawa, S., & Silverstein, M. (1977). A Pattern Language. Oxford University Press.

Calthorpe, P. (1993). The Next American Metropolis. Princeton Architectural Press.

Conzen, M. R. G. (1960). Alnwick, Northumberland: A Study in Town-Plan Analysis.
  Institute of British Geographers.

Cover, T. M., & Hart, P. E. (1967). Nearest neighbor pattern classification.
  IEEE Transactions on Information Theory, 13(1), 21–27.

Duany, A., & Plater-Zyberk, E. (1991). Towns and Town-Making Principles. Rizzoli.

Freeman, R. E. (1984). Strategic Management: A Stakeholder Approach. Pitman.

Hansen, W. G. (1959). How accessibility shapes land use.
  Journal of the American Institute of Planners, 25(2), 73–76.

Hillier, B., & Hanson, J. (1984). The Social Logic of Space. Cambridge University Press.

Jacobs, J. (1961). The Death and Life of Great American Cities. Random House.

Le Corbusier. (1933). La Ville Radieuse / Athens Charter. CIAM.

Lynch, K. (1960). The Image of the City. MIT Press.

Moudon, A. V. (1997). Urban morphology as an emerging interdisciplinary field.
  Urban Morphology, 1(1), 3–10.

內政部營建署 (2016). 都市計畫法施行細則 §30. 台灣。

Snyder, J. P. (1987). Map Projections—A Working Manual. USGS Professional Paper 1395.

Warmerdam, F. (2008). The Geospatial Data Abstraction Library.
  Open Source Approaches in Spatial Data Handling, 87–104.
```

---

## 授權

本工具組為設計研究用途，引用請標明出處。  
OSM 資料版權歸 [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) 所有（ODbL 授權）。
