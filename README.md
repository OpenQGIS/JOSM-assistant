# JOSM-assistant

用于把大体积 OSM（`.osm` / `.osm.pbf`）按范围与要素预设裁剪成轻量数据的工具集。  
默认直接输出 **`.osm`（OSM XML）**，完整保留 `id`、`version`、`timestamp`、标签与引用关系，JOSM **无需插件**即可打开、`Ctrl+S` 保存与上传变更集；显式指定 `-o xxx.osm.pbf` 时也支持输出 PBF。

## 目录结构

```text
JOSM-assistant/
├── filters/                  # 数据提取路线
│   ├── josm_quick_filter.py  # 路线 A：osmium-tool CLI 快速裁剪（主入口）
│   ├── pyosmium_filter.py    # 路线 B：pyosmium 自定义 Python 过滤
│   ├── overpass_filter.py    # 路线 C：Overpass API 按需下载
│   ├── expressway_corridor.py# 路线 D：高速走廊分级缓冲拉取与分段通车参考层生成
│   ├── interchange_poi_ref.py# 多源高速互通 POI 交叉参考查询（高德/百度/天地图 + WGS-84 纠偏）
│   └── admin_boundary_ref.py # 行政边界拓扑拆线与分级只读参考层生成（镇界/村界/飞地分离）
├── styles/                   # JOSM MapCSS 辅助渲染样式
│   ├── josm_edit_ref.mapcss      # 通用只读参考层样式（高速通车 / 互通 POI / 行政边界参考与飞地）
│   └── admin_boundary_edit.mapcss# 行政边界编辑样式（区县/镇/村三档分色 + 未入关系孤立边界高亮警示）
├── configs/                  # 项目级高速走廊配置范例
│   └── sichuan_2026_expressways.json
├── docs/                     # 工程规范与防误改红线文档
│   ├── expressway_ref_spec.md
│   └── admin_boundary_edit_guide.md
├── tools/                    # 本地可视化辅助工作台与浏览器扩展
│   ├── interchange_workbench.html  # OSM / 高德 / 百度三联同步视角核对工作台（自动纠偏，免Key双击即用）
│   └── osm-id-split-ext/           # Chrome/Edge 扩展 v2.1：左3/4 OSM/iD + 右上纯净高德 + 右下纯净百度实时联动（单击地图跳转官网）
├── converters/               # 格式无损互转与逆向合入
│   ├── pbf_to_osm.py         # .osm.pbf -> .osm (XML)
│   ├── osm_to_pbf.py         # .osm (XML) -> .osm.pbf
│   └── merge_osm.py          # 将编辑后的 .osm 逆向合回全量底图（支持负ID避让 / 私有正ID映射）
├── presets/                  # 场景预设过滤表达式（可直接新增 .txt 扩展）
│   ├── area.txt              # 用地覆盖面（natural/landuse/water/waterway）
│   ├── forest.txt            # 森林、林地、灌木草地与林带覆盖
│   ├── wetland.txt           # 湿地、水域、河道与滨海滩涂用地
│   ├── toll.txt              # 高速收费站、互通、服务区与高等级路网
│   ├── road.txt              # 全量路网与转向限制
│   ├── building.txt          # 建筑轮廓与建筑点
│   ├── water.txt             # 水系与水域关系
│   ├── rail.txt              # 铁路与路线关系
│   ├── poi.txt               # 节点 POI
│   └── boundary.txt          # 行政边界
├── josm_assistant/           # 公共基础模块（osmium 探测、格式判定、健康体检与版本去重）
├── logs/                     # 实测运行日志与性能分析归档
└── CHANGELOG.md              # 版本变更记录
```

## 依赖

- [osmium-tool](https://osmcode.org/osmium-tool/)（`filters/josm_quick_filter.py`、`converters/*` 及引用检查使用；Windows 下支持自动探测 `Miniforge3`/`Miniconda3` 或 `OSMIUM_BIN` 环境变量）
- `pyosmium`（仅 `filters/pyosmium_filter.py` 需要）

## 常用示例

```bash
# 查看所有内置预设
python filters/josm_quick_filter.py --list-presets

# 提取用地覆盖面（默认同目录输出 hainan_area.osm）
python filters/josm_quick_filter.py D:/JOSM-data/hainan.osm --preset area

# 多预设叠加 + 按 bbox 空间切片（本地 Geofabrik PBF 路线）
python filters/josm_quick_filter.py D:/JOSM-data/hainan.osm.pbf --preset area --preset road --bbox 110.3,19.9,110.4,20.0 -o D:/JOSM-data/haikou_edit.osm

# 在线 Overpass 按预设拉取最新数据（单块片区，out meta 完整元数据，无孤立空点）
python filters/overpass_filter.py --bbox 109.4575,18.3076,109.7260,18.6664 --preset area --fetch -o D:/JOSM-data/hainan_area_fresh.osm

# 在线 Overpass 网格分块拉取 + gzip 流式传输 + 多镜像自动切换 + 断点续传 + 本地 osmium merge 去重合并
# （加 --clip 裁掉外省超大 relation 多余成员；加 --with-shared-ways 自动补拉与用地共点的道路/边界等父 way，防 JOSM 删面误删共用节点）
python filters/overpass_filter.py --bbox 108.6,18.1,111.1,20.2 --preset area --grid 3x3 --clip --with-shared-ways --fetch -o D:/JOSM-data/hainan_area_latest.osm

# 已有 .osm.pbf 直接转为 JOSM 免插件可读写的 .osm
python converters/pbf_to_osm.py D:/JOSM-data/hainan_area.osm.pbf

# 编辑后的 .osm 压回 .osm.pbf 存档
python converters/osm_to_pbf.py D:/JOSM-data/hainan_area.osm

# 逆向合回底图：继续在 JOSM 编辑上传（保留负 ID 与 action，自动避让负 ID 冲突）
python converters/merge_osm.py D:/JOSM-data/hainan.osm.pbf D:/JOSM-data/hainan_area.osm -o D:/JOSM-data/hainan_merged.osm

# 逆向合回底图：生成离线私有底图 PBF（所有负 ID 映射为 900 亿以上私有正 ID）
python converters/merge_osm.py D:/JOSM-data/hainan.osm.pbf D:/JOSM-data/hainan_area.osm --id-mode private --tag-local-id -o D:/JOSM-data/hainan_private.osm.pbf

# 高速分段通车一体化拉取（主线 300m + 互通 1000m 分级缓冲 + 双路并发 + 无损合并 + 只读分色参考层）
python filters/expressway_corridor.py --config configs/sichuan_2026_expressways.json -o D:/JOSM-data/2026_sichuan_expressways
# 在 JOSM 中：F12 -> 地图样式 -> + 添加 styles/josm_edit_ref.mapcss，随后同时拖入 *_edit.osm 和 *_ref.osm

# 多源高速互通 POI 交叉参考查询（先 --dry-run 离线聚出互通点；在 .env 配置 AMAP_KEY/BAIDU_AK/TIANDITU_TK 后正式查询）
python filters/interchange_poi_ref.py D:/JOSM-data/2026_sichuan_expressways/sichuan_2026_all5_edit.osm --dry-run
python filters/interchange_poi_ref.py D:/JOSM-data/2026_sichuan_expressways/sichuan_2026_all5_edit.osm -o D:/JOSM-data/2026_sichuan_expressways
```
