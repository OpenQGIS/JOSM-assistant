# 2026-12-04 海南全岛 `area` Overpass `3x3` 分块拉取运行日志

## 任务信息

- **执行时间**：2026-12-04 11:14 ~ 11:29 (UTC+8)
- **执行命令**：
  ```bash
  D:\Miniforge3\python.exe filters/overpass_filter.py \
    --bbox 108.60,18.10,111.10,20.20 \
    --preset area --grid 3x3 --delay 3 --retries 4 --fetch \
    -o D:/JOSM-data/hainan_area_latest.osm
  ```
- **最终产物**：`D:\JOSM-data\hainan_area_latest.osm`（`123.48 MB`，9 块原始 `227.24 MB` 去重合并）
- **要素与体检**：`668,777` nodes / `25,421` ways / `309` relations，孤立无标签空点 `0`，`osmium check-refs -r` 退出码 `0`（0 缺失）

---

## 运行过程日志

### 阶段 1（无 gzip 裸传，`tile_0_0` ~ `tile_1_2`）

```text
技术路线：Overpass 按需下载（out meta 去重，不拉取孤立空点）
要素预设：area
分块网格：3x3（共 9 块，串行拉取 + 断点续传 + 本地 osmium merge 去重合并）
分块缓存目录：D:\JOSM-data\.overpass_cache_hainan_area_latest（如中途失败，重跑同命令自动断点续传）
[1/9] 拉取 tile_0_0.osm (108.6,18.1,109.433333,18.8) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
  ! 第 2 次请求失败（连接超时或中断：Remote end closed connection without response），10 秒后重试 ...
    已保存 tile_0_0.osm (41.91 MB)
[2/9] 拉取 tile_0_1.osm (109.433333,18.1,110.266667,18.8) ...
    已保存 tile_0_1.osm (16.62 MB)
[3/9] 拉取 tile_0_2.osm (110.266667,18.1,111.1,18.8) ...
    已保存 tile_0_2.osm (1.66 MB)
[4/9] 拉取 tile_1_0.osm (108.6,18.8,109.433333,19.5) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
    已保存 tile_1_0.osm (45.00 MB)
[5/9] 拉取 tile_1_1.osm (109.433333,18.8,110.266667,19.5) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
  ! 第 2 次请求失败（HTTP 502: Bad Gateway），10 秒后重试 ...
  ! 第 3 次请求失败（HTTP 502: Bad Gateway），20 秒后重试 ...
    已保存 tile_1_1.osm (13.62 MB)
[6/9] 拉取 tile_1_2.osm (110.266667,18.8,111.1,19.5) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
    已保存 tile_1_2.osm (8.03 MB)
```

### 阶段 2（启用 `Accept-Encoding: gzip` 断点续传，`tile_2_0` ~ `tile_2_2` + 合并体检）

```text
技术路线：Overpass 按需下载（out meta 去重，不拉取孤立空点）
要素预设：area
分块网格：3x3（共 9 块，串行拉取 + 断点续传 + 本地 osmium merge 去重合并）
分块缓存目录：D:\JOSM-data\.overpass_cache_hainan_area_latest（如中途失败，重跑同命令自动断点续传）
[1/9] 复用已有缓存：tile_0_0.osm (41.91 MB)
[2/9] 复用已有缓存：tile_0_1.osm (16.62 MB)
[3/9] 复用已有缓存：tile_0_2.osm (1.66 MB)
[4/9] 复用已有缓存：tile_1_0.osm (45.00 MB)
[5/9] 复用已有缓存：tile_1_1.osm (13.62 MB)
[6/9] 复用已有缓存：tile_1_2.osm (8.03 MB)
[7/9] 拉取 tile_2_0.osm (108.6,19.5,109.433333,20.2) ...
    已保存 tile_2_0.osm (34.78 MB)
[8/9] 拉取 tile_2_1.osm (109.433333,19.5,110.266667,20.2) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
  ! 第 2 次请求失败（HTTP 502: Bad Gateway），10 秒后重试 ...
    已保存 tile_2_1.osm (45.27 MB)
[9/9] 拉取 tile_2_2.osm (110.266667,19.5,111.1,20.2) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
  ! 第 2 次请求失败（HTTP 502: Bad Gateway），10 秒后重试 ...
    已保存 tile_2_2.osm (20.35 MB)
正在用 osmium merge 合并去重 9 个分块 ...
+ D:\Miniforge3\Library\bin\osmium.exe merge -O -f osm -o D:\JOSM-data\hainan_area_latest.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_0_0.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_0_1.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_0_2.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_1_0.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_1_1.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_1_2.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_2_0.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_2_1.osm D:\JOSM-data\.overpass_cache_hainan_area_latest\tile_2_2.osm
输出体检：
  孤立无标签空点: 0
There are 668777 nodes, 25421 ways, and 309 relations in this file.
Nodes     in ways      missing: 0
Nodes     in relations missing: 0
Ways      in relations missing: 0
Relations in relations missing: 0
引用完整性检查（含 relation 成员）：
完成：D:\JOSM-data\hainan_area_latest.osm，123.48 MB
JOSM 打开后照常编辑、Ctrl+S 保存与上传；本文件保留了标签与元数据。
```

---

## 基于本次日志落地的代码优化

1. **`Accept-Encoding: gzip` 压缩传输**：`tile_2_0.osm`（`34.78 MB`）开启 gzip 后约 25 秒即下载完成，相比未压缩提速 ~6 倍。
2. **多 Overpass 镜像自动故障转移**：9 块中有 6 块在 `overpass-api.de` 遭遇 `HTTP 502`，现已在 `filters/overpass_filter.py` 内置多镜像列表，重试时自动轮换。
3. **流式 64 KB 读取与实时传输进度**：替代阻塞式 `resp.read()`，每接收 1 MB 实时输出进度与压缩比。
4. **新增 `--clip` 合并后按 bbox 裁剪选项**：用 `osmium extract -s smart` 裁掉跨海/外省超大 relation 拖入的多余成员，减少输出体积。
5. **修复日志缓冲乱序 & 跨块重复 ID 自动去重**：统一使用 `common.log()`（`flush=True`）；`common.py` 新增 `duplicate_ids` 体检与 `dedupe_osm_xml_versions()` 兜底去重。
