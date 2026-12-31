---
name: osm-admin-boundary-workflow
description: >-
  End-to-end OSM/JOSM Chinese administrative boundary workflow (admin_level 4/5/6/8/10)
  for JOSM-assistant: fetching Overpass boundaries, extracting/cleaning provincial village
  SHP/GeoJSON into junction-split layered ref files with OSM outer-level matching, auditing
  OSM coverage/deviations, querying town/village relation tags, and maintaining clean
  boundary MapCSS styles. Use whenever the user asks to pull/audit/update administrative
  boundaries, extract reference data from village shapefiles, query town/village polygon
  attributes, or tweak admin boundary MapCSS styles in JOSM.
---

# OSM / JOSM 行政区划边界工作流

## 1. 本地 GIS 工具链（Windows 实测路径）

- **Python + Shapely + osmium**：`D:\miniforge3\python.exe`、`D:\miniforge3\Library\bin\osmium.exe`
- **GDAL / OGR**：`D:\QGIS-3.44.12\bin\ogr2ogr.exe`、`D:\QGIS-3.44.12\bin\ogrinfo.exe`
- **中文表名/字段名 SHP 过滤规范**：必须加 `-dialect SQLite` 与 `-t_srs EPSG:4326`（例：`-sql "SELECT * FROM \"四川省_村界\" WHERE 市级 = '资阳市'"`）。

## 2. 标准执行流程

1. **提取参考面**：用 `ogr2ogr` 按目标市/区县从省村界 SHP 导出 `*_villages.geojson`，核对区县/乡镇/村数量、空字段与精确 BBOX。
2. **拉取 OSM 现有边界**：
   ```bash
   D:\miniforge3\python.exe filters/overpass_filter.py \
       --bbox <W,S,E,N> --preset boundary --clip --fetch \
       -o D:/JOSM-data/<area>_boundary/<area>_admin_edit.osm
   ```
   - `--clip` 裁剪外围省/邻市远端成员后，`check-refs -r` 报外围关系缺远端成员属正常现象，JOSM 可正常打开。
3. **生成干净分层参考层（强制拓扑清理 + 外边界等级匹配）**：
   ```bash
   D:\miniforge3\python.exe filters/admin_boundary_ref.py \
       <villages.geojson> -o <out_dir> --prefix <prefix> \
       --district-field 区县级 --town-field 乡镇级 --village-field 村级名 \
       --clean-topology --osm-ref <area>_admin_edit.osm
   ```
   - **必须加 `--clean-topology`**：自动吸收相邻面微缝与 `< 500 m²` 跨镇孤立次部件，杜绝平直镇界中间断线、1m 假三镇三角及闭合小点。
   - **必须加 `--osm-ref`**：最外圈自动按最近线匹配 OSM 既有 `4/5/6` 级并在跨级处切分（无 `--osm-ref` 时按单区县=6、多区县=5 兜底）。
   - **防覆写红线**：若用户已在编辑原目录数据，重新生成参考层**必须输出到独立新目录**（如 `clean_v2/`），严禁覆盖正在编辑的 `*_admin_edit.osm` 或原参考文件。
4. **OSM 现状核查**：
   - 按 `admin_level=5/6/8/10` 空间归属统计覆盖率（缺哪些镇/村），并对市/区县面计算 IoU、差异面积及最大偏差（计算 Hausdorff 前先 `simplify(0.0002)` 避免 O(N·M) 卡死）。

## 3. 乡镇/村属性查询输出规范

当用户询问某乡镇/村的多边形属性时，同时提供：
1. **参考属性**：市/区县/乡镇名称与区划代码、几何类型（有无飞地/内环）、近似面积（km²）、代表点坐标、BBOX 及下辖村列表（顺手标注哪些村在 OSM 已有 `admin_level=10` 关系）。
2. **可直接粘贴进 JOSM 关系的标签块**：
   ```ini
   type=boundary
   boundary=administrative
   admin_level=8
   name=<中文名>
   name:zh=<中文名>
   name:en=<Pinyin Town/Township/Subdistrict>
   ```

## 4. 行政边界 MapCSS 样式修改红线

修改 `styles/admin_boundary_edit.mapcss` 与 `styles/josm_edit_ref.mapcss` 时必须遵守：
- **禁止粗虚线套虚线**：严禁给虚线边界加 `casing-dashes`，防止不同步虚线叠成“毛毛虫”；线宽保持克制（`1.0 ~ 3.6px`），虚线必须显式设置 `dashes-background-opacity: 0`。
- **已入关系 vs 未入关系强对比**：所有 `way[boundary=administrative]!.in_boundary_rel`（**不得排除**刚粘贴进来带 `border_label` 的线）统一渲染为清爽浅银白短虚线（待点亮）；加入 `type=boundary` 关系后立即点亮为对应级别饱和彩色。
- **节点按缩放分级显隐**：严禁不限缩放级别写 `symbol-shape: none`；仅在低缩放（`z-15`）隐藏普通折点，放大至 `z16+` 清晰显示折点与交汇圆点并设 `major-z-index: 4.95` 置顶。
- **标注缩放阈值基准**：编辑层沿线名 `4级 z14+`、`5/6级 z15+`、`8级 z16+`、`10级 z17+`；参考层镇质心名 `z12+`、镇界线 `z15+`。

## 5. 延伸参考

- 人读版编辑快捷手册：[docs/admin_boundary_edit_guide.md](../../../docs/admin_boundary_edit_guide.md)（含 `admin_centre` vs `label` 规范、JOSM 快捷键、`Shift+Y` 简化与批量上传设置排查）。
