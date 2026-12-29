# 高速公路分段通车参考层防误改规范

本规范用于约束 `filters/expressway_corridor.py` 及所有高速通车配置文件（`configs/*.json`）的编写与校验，防止在 OSM/JOSM 批量更新通车高速时因参考层误标而误改未通车路段或同编号支线。

---

## 一、五条强制红线（必须全部遵守）

### 1. 白名单准入原则（禁止默认标绿）
* **强制要求**：每条走廊的 `default_status` **只允许设为 `not_open_yet`（红虚线）或 `need_verify`（黄虚线）**。
* **硬拦截机制**：`expressway_corridor.py` 在运行期强制校验——若配置中出现 `default_status: "planned_open"`，脚本直接抛出异常中止，杜绝“先全标绿再挖洞排除”的黑名单误标风险。
* **原则**：**宁可漏标绿，绝不可误标绿**（漏标最多提醒复核，误标会导致把未通高速上传为 `motorway` 误导导航）。

### 2. 拓扑起止点寻路切片（禁止用纯矩形框替代主线切片）
* **强制要求**：所有计划通车区间必须在配置中通过 `open_spans` 声明**精确的起止枢纽坐标**（`start: [lat, lon]`, `end: [lat, lon]`），由脚本在 OSM 真实路网连通图上运行 **Dijkstra 最短路径** 切片。
* **双幅分离隧道兼容**：路径命中后，仅当候选 way 的**起点、中点、终点三点同时**落入主线中心线 `parallel_km`（默认 `0.45 km`）内时才纳入对向平行双幅车道；从枢纽分叉出去的支线（即便共用同一高速编号，如 `G7611` 西昭主线与西香西昌支线在川兴枢纽分叉）因末端迅速偏离主线，**天然免疫误标**。

### 3. 禁止凭“剩余条数”盲断，必须核查残段走向
* 刷新参考层后，凡是某条高速出现少量残留 `planned_open`（如仅剩十几条 way），**必须核查其坐标与地理走向**，确认它确实在计划通车区间内，而不是漏网的支线或相邻未通项目。

### 4. 只读锁死防误上传
* 生成的参考层 `*_ref.osm` 必须携带 `<osm version="0.6" upload="never" locked="true">`，全负 ID、不带 `highway=*` 标签，既不触发 JOSM Validator，又从格式层面杜绝误上传至 OSM 主库。

### 5. 未知边界一律标黄（`need_verify`）
* 若官方通告仅给出模糊里程或隧道名，而 OSM 中无法唯一锚定切分点（例如宜攀高速金宁段“对坪互通至中坝隧道进口”），一律归入 `need_verify`（黄虚线）提醒人工核对最终公告，禁止强行标绿。

### 6. 互通匝道必须两跳扩圈（主线保持窄缓冲，仅互通处单独放大）
* **禁止**对任何用于 JOSM 编辑/巡检的文件使用单跳窄缓冲（如仅 `around.main:200`）拉取匝道——喇叭型/苜蓿叶互通的外圈回环与收费站广场常距主线 300～800 米，窄缓冲会漏拉外圈已有匝道，导致 JOSM 中看似空白而被误重画。
* **标准策略**：主线沿线保持轻量 **`300m`** 缓冲（不拖入无关路网），但在互通节点处强制做**两跳单独放大**：`main(250m) → links1(600m 抓齐外圈与收费广场匝道) → interchanges(1000m 拉全周边接驳路与收费站)`。
* **沿线服务区、在建区与铁路同步拉取**：主线 `300m` 与互通 `1000m` 范围内同步拉取 `way["railway"]`（便于 JOSM Validator 检查上跨/下穿铁路的 `bridge`/`tunnel`/`layer` 冲突）、`highway=services|rest_area`（点/面）及 `landuse=construction`（面/multipolygon 关系），避免高速通车后遗留施工围合区、漏标涉铁立交或漏改中途独立服务区。

---

## 二、典型事故复盘（2026-12-29 西香支线误标绿线事件）

* **现象**：在四川 2026 年底 5 条高速参考层 v1 中，西昌川兴枢纽往南经大兴乡延伸的 14 条 `G7611`（~9.8 km）被误标为绿色 `planned_open`。
* **根因**：
  1. v1 配置对 `xizhao_G7611` 使用了黑名单写法（`default_status: "planned_open"`）+ 经纬度矩形框排除（`lat <= 27.85`）；
  2. 西香高速西昌支线（2029 年才通车）同样标为 `ref=G7611` 且从川兴枢纽（`lat 27.933`）向南分叉，矩形框北界少划了 `0.08°`，导致大兴—川兴段被误染绿。
* **根治**：v2 已全面重构为**白名单拓扑寻路切片 + `default_status="planned_open"` 硬拦截**，实测零经纬度黑名单规则下即可 100% 将西香支线全部识别为 `not_open_yet`（16 ways / ~10.7 km）。

---

## 三、JOSM 高速核查常用查找表达式（实测可用）

| 核查目标 | JOSM 标准模式（`Ctrl+F`） | MapCSS 选择器模式 |
| :--- | :--- | :--- |
| **已通高速匝道缺少 `oneway` 标签** | `highway=motorway_link -oneway:` | `way[highway=motorway_link][!oneway]` |
| **高速主线缺少路名或编号** | `highway=motorway -name: -ref:` | `way[highway=motorway][!name][!ref]` |
| **残留未改通的在建匝道** | `highway=construction construction=motorway_link` | `way[highway=construction][construction=motorway_link]` |
| **含“桥/隧道”但缺 `bridge:name`/`tunnel:name`** | `highway=* name~"桥\|隧道" -bridge:name: -tunnel:name:` | `way[highway][name=~"桥\|隧道"][!"bridge:name"][!"tunnel:name"]` |

> **踩坑备忘**：在 JOSM 标准查找模式中，判断“缺少某键”应写 **`-key:`**（末尾带冒号）或 **`-(key=*)`**，不要写裸的 `-key=*`（可能被解析异常导致无匹配结果）。
