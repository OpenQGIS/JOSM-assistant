---
name: osm-admin-boundary
description: >-
  Use when editing Chinese OSM administrative boundaries in JOSM, generating
  township/subdistrict/village relation tags, verifying GB/NBS division codes,
  or batch-fetching and injecting admin_centre place nodes into .osm files.
---

# OSM 中国行政区划边界编辑与 `admin_centre` 注入工作流

## 1. 本地规范优先（SSOT）

开始任何行政区划属性查询或边界处理前，必须先读取：
- [admin_boundary_edit_guide.md](../../../docs/admin_boundary_edit_guide.md)
- [presets/boundary.txt](../../../presets/boundary.txt)（确保包含 `n/place=city,town,suburb,quarter,village`）

## 2. 乡镇/街道 Relation 标准模板与核验

输出 `admin_level=8` 关系标签时严格对齐本地模板：

```ini
type=boundary
boundary=administrative
admin_level=8
name=<标准全称>
name:zh=<标准全称>
name:en=<拼音> <Town|Township|Subdistrict>
ref:cn_stats=<9位统计用区划代码>
```

**必查项**：
1. 核验 2019 年后区划调整（撤乡设镇、撤镇设街道）与易混淆字（如「大平镇」非「太平镇」）。
2. 关系上**不挂** `place=*`；`admin_centre` 直接复用 OSM 现有 `place=town/suburb/village` 节点。
3. 边界 Way 上只留 `boundary=administrative` 和最高级别（数值最小）的 `admin_level`，不写 `name`。

## 3. 批量拉取并注入 `admin_centre` 节点

### Step 1：拉取带完整元数据的 `place` 节点

若 Python `urllib` 在 Windows 下遇到 SSL 证书校验失败，直接使用 PowerShell `Invoke-WebRequest` 拉取 `out meta;`：

```powershell
$q = '[out:xml][timeout:180];(node["place"~"^(city|town|suburb|quarter|village)$"](<bottom>,<left>,<top>,<right>););out meta;'
Invoke-WebRequest -Uri "https://overpass-api.de/api/interpreter" -Method Post -Body @{ data = $q } -Headers @{ "User-Agent" = "JOSM-assistant/1.0" } -OutFile "<places.osm>"
```

### Step 2：运行无损注入脚本（先 dry-run，核对后再 `--write`）

使用 [inject_admin_centres.py](./scripts/inject_admin_centres.py)：

```powershell
# 1. Dry-run 核对匹配结果
python .agents/skills/osm-admin-boundary/scripts/inject_admin_centres.py `
    --edit "<admin_edit.osm>" --places "<places.osm>" --admin-level 8

# 2. 确认无误后写入新文件（可选 --ids 23183751-23183794 限定范围）
python .agents/skills/osm-admin-boundary/scripts/inject_admin_centres.py `
    --edit "<admin_edit.osm>" --places "<places.osm>" --out "<admin_edit_centres.osm>" --write
```

- 纯 Python 零第三方依赖：闭环拼装 + 射线法空间包含判定 + 名称词干匹配 + 5 km 邻近精确名回退（兼容驻地位于相邻街道内的城关环状镇）。
- 仅注入匹配到的未修改原节点（保留 `version/timestamp/changeset/uid/user`，不加 `action`），仅给更新的 `<relation>` 添加 `role="admin_centre"` 并设 `action="modify"`。
- 输出到独立新文件（`*_centres.osm`），提醒用户关闭旧图层后**只打开并上传该单文件**。

## 4. 旧乡名 `place` 节点改名规范

修改 OSM 现有地名节点前，必须先读取原节点全部标签，保留 `wikidata`、`wikipedia`、`capital=8`、`alt_name`、`source:name` 等字段，仅更新 `name*`、`official_name`、`place:CN` 并补充 `old_name=<原名>`。
