# OSM / JOSM 行政区划边界编辑快捷手册

> 面向日常在 JOSM 中精细化更新中国省 / 市 / 区县 / 乡镇 / 村界的一页式速查指南。

---

## 一、五步标准流程

1. **拉取 OSM 现有边界**：用 `overpass_filter.py` 拉取目标范围的最新 `boundary=administrative`（含接边上级关系）。
2. **生成分层参考层**：用 `admin_boundary_ref.py` 把参考面（村界/镇界 GeoJSON）拆成三交点打断的镇级/村级 `*_ref.osm`（只读锁死，防误传），加 `--osm-ref` 自动对齐外边界 4/5/6 级。
3. **加载两套 MapCSS 样式**：JOSM 启用 `admin_boundary_edit.mapcss` + `josm_edit_ref.mapcss`。
4. **编辑与建关系**：先改区县/镇界、再细化村界；共边在三交点按 **`P`** 打断，新建 `type=boundary` 关系并复用现有 `place=*` 节点作 `admin_centre`。
5. **简化并批量上传**：对新导入/新画的密点线按 **`Shift+Y`** 简化路径，确认上传模式为**单次请求 / 分块 1000** 后上传。

---

## 二、常用命令速查

### 1. 拉取 OSM 最新行政区底图
```bash
python filters/overpass_filter.py ^
    --bbox 104.41,29.65,105.78,30.66 ^
    --preset boundary --clip --fetch ^
    -o D:/JOSM-data/ziyang_boundary/ziyang_admin_edit.osm
```
> `--clip` 会裁掉省/邻市超出 bbox 的远处成员，此时 `osmium check-refs -r` 提示外围关系缺失部分远端成员属于正常现象，JOSM 可正常打开编辑。

### 2. 生成分层只读参考层（自动匹配 OSM 外边界 4/5/6 级）
```bash
python filters/admin_boundary_ref.py ^
    D:/JOSM-data/ziyang_boundary/ziyang_villages_clean.geojson ^
    -o D:/JOSM-data/ziyang_boundary ^
    --prefix ziyang ^
    --district-field 区县级 --town-field 乡镇级 --village-field 村级名 ^
    --osm-ref D:/JOSM-data/ziyang_boundary/ziyang_admin_edit.osm
```
- 不传 `--outer-level` 时自动推断：**单区县输入默认 `6`，多区县（地级市）默认 `5`**；
- 加上 `--osm-ref` 后，最外圈边界会在 `3.0 km` 内匹配最近 OSM 高等级线，自动识别出 **4 级省界 / 5 级市界 / 6 级县界** 并在跨级切换点自动打断。
- **排障提示**：若原始 SHP 相邻村面存在微米级缝隙，直接拆线会爆出数万条碎线，需先做平面拓扑修复（`set_precision` + `unary_union` + `polygonize` 吸收微缝）再拆线。

---

## 三、中国行政级别与标准标签模板

### 1. `admin_level` 分级与样式配色对照

| `admin_level` | 对应行政区 | 线型与配色（`admin_boundary_edit.mapcss`） | 标注显示缩放 |
| :---: | :--- | :--- | :---: |
| **`4`** | 省 / 直辖市 / 自治区 | 深靛紫实线（`#4A148C`） | `z14+` |
| **`5`** | 地级市 / 自治州 | 紫色实线（`#8E24AA`） | `z15+` |
| **`6`** | 区 / 县 / 县级市 | 玫红实线（`#D81B60`） | `z15+` |
| **`8`** | 镇 / 乡 / 街道 | 暖橙虚线（`#F57C00`） | `z16+` |
| **`10`** | 行政村 / 社区 | 青蓝虚线（`#00ACC1`） | `z17+` |

### 2. 共边红线（最重要）
- **一条边界线（Way）同时属于多个级别关系时，`admin_level` 必须取最高级别（数值最小）**。
  - 例：川渝交界处某条线同时属于 四川省(4)、重庆市(4)、资阳市(5)、安岳县(6)、石羊镇(8) → 该 Way 上只写 **`admin_level=4`**，绝不可降级改成 `6` 或 `8`。
- 边界 **Way** 上只需保留最精简的 2 个标签（不要在 Way 上写 `name=`，名称写在 Relation 上）：
  ```ini
  boundary=administrative
  admin_level=8
  ```

### 3. 行政区关系（Relation）标准标签模板（直接复制）
```ini
type=boundary
boundary=administrative
admin_level=8
name=石羊镇
name:zh=石羊镇
name:en=Shiyang Town
```
> 可选补充：国家统计局区划代码 `ref:cn_stats=512021110`（或 `ref=512021110`）。乡译 `Township`、镇译 `Town`、街道译 `Subdistrict`、村译 `Village`、社区译 `Community`。

---

## 四、关系中的点成员规范（`admin_centre` vs `label`）

在老数据（如地级市关系）里常看到两个点，其实是两种不同角色：

| 角色 (`role`) | 含义与位置 | 节点标签要求 | 数量规范 |
| :--- | :--- | :--- | :--- |
| **`admin_centre`** | 行政中心 / 驻地（主城或镇政府驻地，不一定在几何中心） | **直接复用现有的 `place=city/town/village/suburb` 节点** | **0–1 个（推荐加 1 个）** |
| **`label`** | 地图文字标注点（多边形视觉/几何中心） | 无 `place=*` 的纯辅助点（或仅 `name`），**严禁再挂 `place=*`** | **0–1 个（通常省略）** |

- **最佳实践**：新建乡镇/村关系时，**只拉 1 个点**——把现有 `place=town` / `place=village` 节点加入关系并设角色为 **`admin_centre`** 即可；不要在几何中心新建重复的 `place=*` 点（会导致地图渲染出两个重名地名）。
- 遇到既有老关系里原本就有的双点，只要未造成 `place=*` 重复，保持原样即可。

---

## 五、JOSM 样式与高效操作速查

### 1. 样式启用顺序（`F12` → 地图样式）
1. `styles/better-id-layer.mapcss`（底图综合样式，可选）
2. `styles/admin_boundary_edit.mapcss`（编辑层五级分色 + 放大展开父关系名 + 孤立线浅黄光晕提示）
3. `styles/josm_edit_ref.mapcss`（只读 `*_ref.osm` 五级参考线 + 飞地/内环菱形提示 + 三交点红圈）

> **注意**：`*_ref.osm`（只读参考）与 `*_lines.geojson`（纯线待拷）**不要同时勾选显示在同一视野**，否则两层线条重叠会显得杂乱；修改样式后右键样式点 **从磁盘重新加载（Reload from disk）** 生效。

### 2. 高频快捷键

| 快捷键 | 功能 | 行政区编辑典型场景 |
| :---: | :--- | :--- |
| **`P`** | 拆分路径（Split Way） | 在三交点把一条长界线拆开，分别挂入不同乡镇关系 |
| **`C`** | 合并路径（Combine Way） | 合并同一段无分叉的碎边界线 |
| **`J`** | 将节点并入路径（Join Node to Way） | 把新建镇界端点精确挂到既有区县/省界上 |
| **`M`** | 合并重叠节点（Merge Nodes） | 消除两段边界端点未共点的微缝 |
| **`Shift+Y`** | 简化路径（Simplify Way） | **上传前必做**：砍掉 SHP 带来的 70%–80% 冗余密点 |
| **`Alt+Shift+V`** | 校验器（Validator） | 上传前检查未闭合边界、重节点、孤立边界线 |
| **`Ctrl+Shift+U`** | 上传数据（Upload） | 切到「高级」确认批量模式后提交 |

### 3. 常用查找表达式（`Ctrl+F`）

| 核查目标 | JOSM 标准查找表达式 |
| :--- | :--- |
| 找出所有未加入任何关系的孤立边界线 | `type:way boundary=administrative -parent(type=boundary)` |
| 找出缺少 `admin_level` 的边界线 | `type:way boundary=administrative -admin_level:` |
| 找出当前层中所有 8 级乡镇关系 | `type:relation boundary=administrative admin_level=8` |

---

## 六、高频踩坑与避雷清单

1. **上传极慢、一个一个对象在传**
   - **原因**：JOSM「上传 → 高级」里误勾了 **「单独上传每个对象（Upload each object individually）」**（常见于之前冲突排查后被 JOSM 记住）。
   - **解决**：改回 **「在单次请求中上传数据」**（< 5,000 对象）或 **「按对象分块上传」块大小 `1000`**（5,000–10,000 对象）。
2. **变更集超限（> 10,000 对象）**
   - 原始村界 SHP 折点极密，直接粘贴很容易爆单次变更集上限。**先选中新线按 `Shift+Y` 简化路径**，再按镇或分片上传。
3. **在省界/市界/县界上按 `P` 拆线前，必须确认父关系已加载**
   - 如果外边界属于 `四川省`、`资阳市`、邻县等关系，确保这些关系都在当前 `*_admin_edit.osm` 图层里再按 `P` 拆线，JOSM 才会自动把拆出的两段线同时更新进所有父关系，不会把邻区边界拆断。
4. **飞地与内环别漏角色**
   - 参考层中标为 **洋红点划线 + 菱形点** 的为飞地/内环：外飞地成员角色填 **`outer`**，内洞（被别镇包围的洞）成员角色填 **`inner`**。
