# 更新日志 (Changelog)

本项目所有重要变更均记录在此文件中。

## [2026-12-31]

### 新增
- **行政区划边界编辑快捷手册**（`docs/admin_boundary_edit_guide.md`）：沉淀五步编辑流程、常用 CLI 命令、中国 `admin_level` 4/5/6/8/10 对照表与关系标签模板、`admin_centre` vs `label` 节点规范、JOSM 高频快捷键、查找表达式与批量上传避坑清单。
- **项目级工作流 Skill**（`.agents/skills/osm-admin-boundary-workflow/SKILL.md`）：固化省村界提取、拓扑修复、外边界等级匹配、乡镇属性查询与边界 MapCSS 红线。

### 改进
- **行政边界拓扑清理与连续拼链重构**（`filters/admin_boundary_ref.py`）：
  - 内置 `--clean-topology` 平面拓扑修复，自动吸收相邻面微缝及原始 SHP 自带的 `< 500 m²` 极小跨镇/村孤立次部件，并剔除 `< 5m` 悬空毛刺与微缝碎环；
  - 镇级与村级飞地/内环判定彻底解耦（镇级基于融合镇面按 `≥ 0.01 km²` 独立判定），拼链严格按 `(layer, admin_level, is_outer, border_label)` 纯拓扑归属键分组，彻底消灭平直界线中间伪飞地截断与微三角断点。
- **未入关系边界“灰白未点亮 / 彩色已点亮”强对比与镇名缩放提前**（`styles/admin_boundary_edit.mapcss`、`styles/josm_edit_ref.mapcss`）：
  - 所有尚未加入 `type=boundary` 关系的边界线（含刚从 GeoJSON 粘贴进来仍带 `border_label` 的线）统一渲染为清爽浅银白短虚线，入关系后立即点亮为饱满彩色，全县总览即可秒辨进度；
  - 参考层镇街质心名提前至 `z12+`、镇街界沿线名提前至 `z15+` 显示。

## [2026-12-30]

### 新增
- **行政边界拓扑拆线与分级参考层工具**（`filters/admin_boundary_ref.py`）：将村/社区多边形 GeoJSON 拓扑去重拆解为唯一边界线并在三交点精确断开，按镇级（镇街界 `admin_level=8` + 外边界 `6`）与村级（村界 `10` + 飞地/内环高亮）分别导出纯线 GeoJSON（仅保留 `boundary`/`admin_level`/`border_label` 三核心字段）及只读锁死 `*_ref.osm`。
- **行政边界编辑样式**（`styles/admin_boundary_edit.mapcss`）与**通用只读参考样式**（`styles/josm_edit_ref.mapcss`，替代 `expressway_open_ref.mapcss`）：编辑样式支持区县（`4/5/6`）/镇街（`8`）/村（`10`）三档分级渲染，并利用父关系选择器自动高亮未加入 `type=boundary` 关系的孤立边界线。
- **原生 OSM 三联分屏联动扩展 v2.1**（`tools/osm-id-split-ext/`）：全面兼容 `openstreetmap.org/*` 浏览页与原生 iD 编辑页；单窗口内实现 **左 3/4 原生 OSM/iD + 右上 1/8 纯净高德 (GCJ-02) + 右下 1/8 纯净百度 (BD-09/腾讯)** 毫秒级同步联动（无官网小窗搜索框/广告遮挡），并支持 **单击地图任意位置按精确纠偏坐标直接跳转对应高德/百度官网** 查详情与街景（顶部可一键开关 `点图跳转`）。
- **三联同步视角核对工作台**（`tools/interchange_workbench.html`）：单窗口并排展示 **OSM (WGS-84) + 高德 (GCJ-02) + 百度 (BD-09，支持切腾讯备用)** 三块地图，内置精确双向坐标纠偏与百度墨卡托自定义投影，拖动/缩放任意一块视口其余两块毫秒级同步联动；支持直接粘贴 OSM 链接/坐标跳转、一键「iD 编辑当前点」、一键「推给 JOSM (8111)」、高德/百度网页直达及左侧清单进度勾选持久化。
- **工作台清单免 Key 一键导出**（`filters/interchange_poi_ref.py --export-workbench --dry-run`）：可从任意高速 `.osm` 自动聚出互通中心点并导出 `*_workbench.json`，直接在工作台导入巡检。

### 改进
- **行政边界样式清爽化与多区县拆线支持**（`styles/admin_boundary_edit.mapcss`、`styles/josm_edit_ref.mapcss`、`filters/admin_boundary_ref.py`）：
  - 移除未入关系孤立线的粗黄虚线外框（`casing-dashes`），改为柔和浅黄细实光晕且不误伤纯线 GeoJSON（`border_label`），整体收细各级别边界线宽与参考线宽度并禁用虚线空隙底色串色。
  - 修正参考样式不限缩放级别隐藏节点的问题：改为低缩放（`z-15`）隐藏普通折点，放大至 `z16+` 清晰恢复编辑层/GeoJSON 折点与交汇圆点（`major-z-index: 4.95` 置顶），`z17+` 同步显示只读参考层淡灰折点；同步将各级别边界线标注名显示阈值整体抬高 2–3 级（4 级 `z14+`、5/6 级 `z15+`、8 级 `z16+`、10 级 `z17+`）。
  - `admin_boundary_ref.py` 支持地级市多区县输入（自动区分跨区县界 `admin_level=6` 与镇街界 `admin_level=8`），新增 `--outer-level` 自动推断（单区县=6 / 多区县=5）及 `--osm-ref` 外边界最近线匹配算法（读取现有 OSM 2/4/5/6 级最高权威等级线，并在省/市界跨级切换处自动打断切分）；`josm_edit_ref.mapcss` 补齐 `province_outer`（4 级）与 `city_outer`（5 级）参考样式。
- **在建连接路/匝道与低等级路宽度分级**（`styles/better-id-layer.mapcss`）：
  - 在建连接路/匝道（`highway=construction` 且 `construction=*_link`）宽度对齐已建成匝道（`z16+` 为 `4`、`z15` 为 `1.73`、`z-14` 为 `1`），收紧虚线步长（`7,7` / `5,5` / `3,3`），并同步归入 `z17+` 匝道标注门槛。
  - 在建低等级路（`construction=service|footway|cycleway|path|track`）收细至 `3 / 1.5 / 1`。
  - 修复交点单选不可见问题：排除 `:selected` 冲突，单选连接点时高亮为 `8.5px` 红圆白边。

---

## [2026-12-29]

### 重构与安全加固
- **高速分段参考层升级为“白名单拓扑寻路切片引擎”**（`filters/expressway_corridor.py`、`configs/sichuan_2026_expressways.json`）：
  - **禁止默认标绿硬拦截**：若走廊配置将 `default_status` 设为 `planned_open`，脚本直接抛出异常中止，强制采用“默认保守（`not_open_yet` / `need_verify`）+ 显式白名单准入”原则。
  - **Dijkstra 拓扑起止点切片**：新增 `open_spans` 配置字段（起止枢纽坐标），沿 OSM 真实高速路网连通图寻路切片，并按三点全距（起点/中点/终点均在 `parallel_km=0.45 km` 内）自动捕获对向平行双幅及分离隧道，天然免疫同编号分叉支线误标（彻底根治西昭 `G7611` 与西香高速西昌支线 `G7611` 在川兴枢纽分叉的误标问题）。
- **新增防误改工程规范**：新增 `docs/expressway_ref_spec.md`，沉淀高速分段通车参考层六条强制红线（含互通两跳单独扩圈防漏拉外圈匝道规则）与 2026-12-29 复盘。
- **互通两跳单独扩圈与沿线铁路/服务区/在建区补全**（`filters/expressway_corridor.py`）：主线保持轻量 `300m` 缓冲，互通处升级为 `main(250m) -> links1(600m) -> interchanges(1000m)` 两跳扩圈；同步补拉主线及互通范围内的 `way["railway"]`（方便检查涉铁跨线桥 `bridge`/`layer` 冲突）、`highway=services|rest_area`（含主线中途独立服务区点/面）与 `landuse=construction`（在建施工区面/关系）。

### 新增
- **高速路名 + 桥隧名联合标注与命名核查**（`styles/better-id-layer.mapcss`）：
  - 在 `z15+` 提前显示高速、国省道、在建路及所有带 `bridge:name` / `tunnel:name` 的道路与铁路联合标注，按实际存在标签动态拼接为 `[ref] 路名`、`[ref] 路名 | 桥:桥名` 或 `[ref] 路名 | 隧:隧名`，并按缩放级别自动调整字号（`z15–16` / `z17–18` / `z19+`）。
  - 新增不规范桥隧命名即时警示（红字 + 亮黄光晕）：自动标出缺少 `bridge:name` / `tunnel:name` 但 `name` 含“桥/隧道/隧洞”的路段（`⚠ <name> [缺bridge:name]` / `[缺tunnel:name]`），以及既无 `name` 又无 `ref` 的高速主线（`⚠ 高速无路名`）。
  - **按缩放 + 线段长度智能截断与优雅降级**：利用 JOSM 内置 `waylength()` 按 `z15` ~ `z19+` 分档控制标注显示（如 `z16` 下 `≥300m` 显示完整联合标注，`150~300m` 自动降级仅显 `桥:/隧:` 精简名，`<150m` 自动隐藏防止截断与遮挡短线）；匝道（`*_link`）抬高至 `z17+` 显示；过短异常路段精简为单 `⚠` 符号。
  - **关联交点灰圆（`z16+` 稳定显示、`z15` 以下隐藏）**：全要素共用连接点（`way > node:connection`）在 `z16–17` 显示 `6.5px`、`z18+` 显示 `7.5px` 灰色实心圆，`z15` 及以下自动隐藏，既绕开 JOSM `way:selected > node` 缓存延迟问题，又保持缩小视图清爽不密集。
  - **高速关键点位标注清晰化**：为收费站（`barrier=toll_booth`）、互通出口（`highway=motorway_junction`）、服务区/停车区（`highway=services` / `rest_area`）添加 `z16+` 高对比度文字 + 纯白厚光晕，并上移 `text-offset-y` 错开高速线与沿线高速路名。
  - **字体与光晕精细化排版**：全图默认使用 `MiSans` 无衬线体（收费站、互通出口、服务区等关键 POI 使用 `MiSans Medium`），高速/主干道及桥隧联合标注使用 `Source Han Serif CN`（思源宋体）区分层次，并将文字白色描边光晕收细至 `1.0 ~ 1.2px`，彻底消除 Windows 下 Java 默认 `Dialog` 混排发虚与光晕过厚问题。
  - 新增三个独立样式开关（`qa_road_brgtun_labels`、`qa_brgtun_name_warn`、`id_selected_nodes`），可在 JOSM 样式面板右键按需开关。

---

## [2026-12-28]

### 新增
- **Better-iD 本地 Layer 增强版 MapCSS 样式**（`styles/better-id-layer.mapcss`）：
  - 基于 Better-iD 补全 OSM `layer=-5..+5` 及隐含 `bridge`/`tunnel` 上下盖压控制，将线本体与 `::core_bridge`/`::core_tunnel` 子层映射至 `major-z-index ∈ [2.26, 3.70]` 并关闭非 0 层自带 `casing`，实现多层立交桥梁连同桥边完整压过下层道路且不遮挡节点与标注。
  - 还原 iD 风格缩放分档比例：桥梁黑边按 `z16+`（`+4`）/ `z15`（`+3`）/ `z-14`（`+2`）收细，并通过 `dashes: 100000, 0` 触发 JOSM 真正的 `CAP_BUTT` 平头端点；隧道改为按缩放分档的虚线外框（`+3` / `+2`），补全 `bridge=boardwalk` 与 `tunnel=flooded`。
- **高速走廊分级缓冲拉取与分段通车参考层工具**（`filters/expressway_corridor.py`）：
  - 支持主线 `300m` + 互通/收费站 `1000m` 分级缓冲拉取，同步获取出口点（`motorway_junction`）、收费站点（`toll_booth`）、服务区、改移道路与连接线，且仅拉取 `route|restriction|destination_sign|enforcement` 关系头防止拉爆跨省数据。
  - 支持多高速走廊子块 2 路并发拉取、断点续传、按 `(type, id)` 无损去重合并为单一 `*_edit.osm`（解决共线枢纽如宜攀/西昭交汇冲突）。
  - 自动沿 OSM 真实高速主线按起止互通切片，生成带 `upload="never" locked="true"` 的只读分色参考层 `*_ref.osm` 及 Markdown 检查清单。
- **JOSM 高速分段通车 MapCSS 样式**（`styles/expressway_open_ref.mapcss`）：支持绿（计划开通）、红虚线（暂未开通勿改）、黄虚线（待公告复核）、蓝（既有已通）高亮带、起止拆线点标注以及多源 POI（收费站/出口/服务区）参考点图标。
- **多源高速互通 POI 交叉参考查询基础脚本**（`filters/interchange_poi_ref.py`）：支持从 `*_edit.osm` 自动聚类提取高速互通中心点、内置 WGS-84/GCJ-02 迭代反算（亚米级）与 BD-09 转换、支持高德（`AMAP_KEY`）/百度（`BAIDU_AK`）/天地图（`TIANDITU_TK`）可插拔周边查询并输出只读 `*_poi_ref.osm` 与交叉对照 `*_poi_ref.csv`。
- **范例配置与实测归档**：新增 `configs/sichuan_2026_expressways.json`（四川 2026 年底 5 条通车高速）与 `logs/2026-12-28_sichuan_expressways_workflow.md`。

### 改进与修复
- **API 密钥隔离加固**（`filters/interchange_poi_ref.py`、`.gitignore`）：支持从仓库外 `D:/JOSM-data/keys.txt` 读取密钥，并在 `.gitignore` 中忽略 `keys.txt` 与 `.env.*`。
- **西昭高速（G7611）西段参考切分修正**（`configs/sichuan_2026_expressways.json`）：纳入小庙北西南连接线，并将西乡南段标记为 `not_open_yet`。

---

## [2026-12-09]

### 新增
- **Overpass 共点父线条保护（`--with-shared-ways`）**（`filters/overpass_filter.py`）：通过 Overpass `way(bn.down)` 精准补拉与目标预设要素共用节点的父 way（如与用地粘连的公路、铁路、建筑等）及其完整节点，在不引入无关全量路网的前提下，避免 JOSM 删除/修改用地时误删共用节点导致上传 412 冲突。

### 修复
- **Overpass XML 有效性校验加固**（`filters/overpass_filter.py`）：`validate_overpass_xml()` 改为强制校验首部包含 `<osm` 且尾部包含 `</osm>`，修复备用镜像（如 `overpass.private.coffee`）返回带 `<?xml` 头的 XHTML 报错页时被误判为有效 OSM XML 的问题，并拦截传输截断的不完整响应。
- **多镜像 HTTPS 证书异常自动回退**（`filters/overpass_filter.py`）：多镜像故障转移模式下遇到单个镜像触发 `SSLCertVerificationError`（如 `maps.mail.ru` 自签名证书链）时不再直接终止，而是记录错误并继续轮换下一个镜像（仅在单镜像模式下立即报错退出）。

### 文档与日志
- **logs/**：归档海南全岛 `area` 预设 `3x3` 分块 + `--clip` 裁剪实测运行日志与异常排障记录（`logs/2026-12-09_hainan_area_overpass_3x3.md`）。

---

## [2026-12-04]

### 新增
- **OSM XML 健康体检与版本去重**（`josm_assistant/common.py`、`josm_assistant/__init__.py`）：
  - 新增 `inspect_osm_health()` 与 `report_osm_health()` 流式检查能力，自动统计孤立无标签空点（及来源 Top5）、孤立无标签空线、重复 `(type, id)` 记录、缺失 `version` 元数据及引用完整性，并接入三条过滤路线（`josm_quick_filter.py`、`pyosmium_filter.py`、`overpass_filter.py`）的输出校验环节。
  - 新增 `dedupe_osm_xml_versions()`：若分块合并期间因并发编辑导致同 `(type, id)` 出现多版本记录，自动保留最高 `version` 原地去重。
- **Overpass 预设复用、网格分块拉取与传输优化**（`filters/overpass_filter.py`）：
  - 支持 `--preset` 直接复用 `presets/*.txt` 要素预设及 `--list-presets` 查看预设；`--key` 支持 `key=val`、`key=v1,v2` 精确值匹配。
  - 新增 `--grid COLS×ROWS` 网格分块拉取、分块缓存目录（`--cache-dir` / `--keep-cache`）、中断后自动断点续传、礼貌间隔（`--delay`）、429/5xx/超时自动指数退避重试（`--retries`）以及本地 `osmium merge` 去重合并。
  - 启用 `Accept-Encoding: gzip` 压缩传输与 64 KB 流式分块读取，实时输出已接收大小、压缩比与耗时（大块下载提速约 6 倍）。
  - 内置多 Overpass 公共镜像列表（`overpass-api.de`、`overpass.private.coffee`、`maps.mail.ru`），默认在遇 429/5xx/超时重试时自动轮换故障转移。
  - 新增 `--clip` 选项：合并后按目标 `--bbox` 用 `osmium extract -s smart` 裁掉跨海/外省超大 relation 拖入的多余成员，显著减小输出体积。
  - 查询语句升级为 `(._;>;); out meta;`，按标准 type+ID 升序一次性去重输出完整元数据，避免拉取孤立空点或上传时误删服务器标签。
- **pyosmium 过滤增强**（`filters/pyosmium_filter.py`）：
  - `--key` 支持 `key=val`、`key=v1,v2` 规则解析。
  - 新增 `--include-nodes` 选项，支持同时提取命中标签的独立节点（POI），同时继续自动排除孤立无标签空点。

### 修复
- **Windows 非 ASCII 路径兼容**（`filters/pyosmium_filter.py`）：在 Windows 下遇到含中文或非 ASCII 路径时，通过临时 ASCII 硬链接/副本绕过 libosmium/pyosmium 打开路径失败的问题。
- **日志输出顺序乱序**（`filters/overpass_filter.py`、`filters/pyosmium_filter.py`）：统一改用带 `flush=True` 的 `common.log()`，修复 `osmium check-refs` 子进程输出抢在标题行之前打印的问题。
- **Overpass 上传元数据缺失与乱序**（`filters/overpass_filter.py`）：将原 `out body; >; out body qt;` 修复为 `(._;>;); out meta;`，补齐 JOSM 上传所需的 `version` 等元数据并恢复按 ID 升序输出。

### 文档与日志
- **logs/**：归档海南全省 `3x3` 分块实测日志与优化记录（`logs/2026-12-04_hainan_area_overpass_3x3.md`）。
- **README.md**：补充 `logs/` 目录说明、Overpass 单块片区按预设拉取与网格分块（含 `--clip`、gzip、多镜像故障转移）的常用示例。

---

## [2026-12-03]

### 新增
- **初始版本与目录重构**：确立 `filters/`（`josm_quick_filter.py`、`pyosmium_filter.py`、`overpass_filter.py`）、`converters/`（`pbf_to_osm.py`、`osm_to_pbf.py`）、`presets/` 与公共模块 `josm_assistant/` 四层结构，默认输出 JOSM 免插件可读写的 `.osm` XML。
- **内置编辑预设**：提供 `area`、`road`、`building`、`water`、`rail`、`poi`、`boundary`，并新增 `toll`、`wetland`、`forest` 三个专题预设。
- **逆向合入工具**（`converters/merge_osm.py`）：支持将 JOSM 编辑后的 `.osm` 逆向合回全量底图，提供负 ID 冲突避让与私有正 ID 映射（`--id-mode private`）两种模式。

### 改进
- **安全校验加固**：强化工作流安全检查、relation 递归引用完整性校验（`check-refs -r`）与 Overpass 返回 XML/remark 错误校验。
- **水工要素补全**：在 `area` 与 `wetland` 预设中纳入线状/点状水坝、堰与堤防（dam、weir、dyke）。
