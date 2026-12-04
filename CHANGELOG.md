# 更新日志 (Changelog)

本项目所有重要变更均记录在此文件中。

## [2026-12-04]

### 新增
- **OSM XML 健康体检**（`josm_assistant/common.py`、`josm_assistant/__init__.py`）：新增 `inspect_osm_health()` 与 `report_osm_health()` 流式检查能力，自动统计孤立无标签空点（及来源 Top5）、孤立无标签空线、缺失 `version` 元数据及引用完整性，并接入三条过滤路线（`josm_quick_filter.py`、`pyosmium_filter.py`、`overpass_filter.py`）的输出校验环节。
- **Overpass 预设复用与网格分块拉取**（`filters/overpass_filter.py`）：
  - 支持 `--preset` 直接复用 `presets/*.txt` 要素预设及 `--list-presets` 查看预设；`--key` 支持 `key=val`、`key=v1,v2` 精确值匹配。
  - 新增 `--grid COLS×ROWS` 网格分块拉取、分块缓存目录（`--cache-dir` / `--keep-cache`）、中断后自动断点续传、礼貌间隔（`--delay`）、429/5xx/超时自动指数退避重试（`--retries`）以及本地 `osmium merge` 去重合并。
  - 查询语句升级为 `(._;>;); out meta;`，按标准 type+ID 升序一次性去重输出完整元数据，避免拉取孤立空点或上传时误删服务器标签。
- **pyosmium 过滤增强**（`filters/pyosmium_filter.py`）：
  - `--key` 支持 `key=val`、`key=v1,v2` 规则解析。
  - 新增 `--include-nodes` 选项，支持同时提取命中标签的独立节点（POI），同时继续自动排除孤立无标签空点。

### 修复
- **Windows 非 ASCII 路径兼容**（`filters/pyosmium_filter.py`）：在 Windows 下遇到含中文或非 ASCII 路径时，通过临时 ASCII 硬链接/副本绕过 libosmium/pyosmium 打开路径失败的问题。

### 文档
- **README.md**：补充 Overpass 单块片区按预设拉取与网格分块拉取合并的常用示例。

---

## [2026-12-03]

### 新增
- **初始版本与目录重构**：确立 `filters/`（`josm_quick_filter.py`、`pyosmium_filter.py`、`overpass_filter.py`）、`converters/`（`pbf_to_osm.py`、`osm_to_pbf.py`）、`presets/` 与公共模块 `josm_assistant/` 四层结构，默认输出 JOSM 免插件可读写的 `.osm` XML。
- **内置编辑预设**：提供 `area`、`road`、`building`、`water`、`rail`、`poi`、`boundary`，并新增 `toll`、`wetland`、`forest` 三个专题预设。
- **逆向合入工具**（`converters/merge_osm.py`）：支持将 JOSM 编辑后的 `.osm` 逆向合回全量底图，提供负 ID 冲突避让与私有正 ID 映射（`--id-mode private`）两种模式。

### 改进
- **安全校验加固**：强化工作流安全检查、relation 递归引用完整性校验（`check-refs -r`）与 Overpass 返回 XML/remark 错误校验。
- **水工要素补全**：在 `area` 与 `wetland` 预设中纳入线状/点状水坝、堰与堤防（dam、weir、dyke）。
