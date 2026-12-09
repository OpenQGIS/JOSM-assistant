# 2026-12-09 海南全岛 `area` Overpass `3x3` + `--clip` 分块拉取运行日志

## 任务信息

- **执行时间**：2026-12-09 16:23 ~ 16:32 (UTC+8)
- **执行命令**：
  ```bash
  D:\Miniforge3\python.exe filters/overpass_filter.py \
    --bbox 108.60,18.10,111.10,20.20 \
    --preset area --grid 3x3 --clip \
    --endpoint https://overpass-api.de/api/interpreter \
    --delay 3 --retries 6 --fetch \
    -o D:/JOSM-data/hainan_area_20261209.osm
  ```
- **最终产物**：`D:\JOSM-data\hainan_area_20261209.osm`（`123.61 MB`，9 块去重合并后经 `osmium extract -s smart` 按 bbox 裁剪）
- **要素与体检**：`669,455` nodes / `25,441` ways / `309` relations（较 2026-12-04 新增 `+678` nodes、`+20` ways），孤立无标签空点 `0`，`osmium check-refs -r` 退出码 `0`（0 缺失）

---

## 运行过程日志

### 异常排查与修复记录

1. **XHTML 报错页绕过校验**：首次拉取 `tile_0_0.osm` 时，主站返回 `HTTP 502` 后切至 `overpass.private.coffee`，该镜像返回以 `<?xml version="1.0" encoding="UTF-8"?>` 开头的 XHTML 报错页（`runtime error: open64: 2 No such file or directory /opt/osm/db//osm3s_osm_base Unix_Socket::7`）。原 `validate_overpass_xml()` 使用 `head.startswith(b"<?xml") or b"<osm" in head` 导致误判为有效 OSM XML 并写入 `0.00 MB` 缓存。已修复为强制校验 `b"<osm" in head` 与 `b"</osm>" in payload[-256:]`。
2. **多镜像 SSL 证书异常直接中断**：拉取 `tile_1_0.osm` 时，备用镜像 `maps.mail.ru` 触发 `SSLCertVerificationError`（`self-signed certificate in certificate chain`），原逻辑直接抛出终止而非回退至下一个镜像。已修复为多镜像模式下仅记录错误并继续轮换，单镜像模式下才立即报错退出；本次实测随后指定 `--endpoint https://overpass-api.de/api/interpreter` 完成剩余分块。

### 完整拉取与合并体检日志（断点续传 `tile_1_0` ~ `tile_2_2`）

```text
技术路线：Overpass 按需下载（out meta 去重，不拉取孤立空点）
要素预设：area
分块网格：3x3（共 9 块，串行拉取 + 断点续传 + 本地 osmium merge 去重合并）
分块缓存目录：D:\JOSM-data\.overpass_cache_hainan_area_20261209（如中途失败，重跑同命令自动断点续传）
[1/9] 复用已有缓存：tile_0_0.osm (41.91 MB)
[2/9] 复用已有缓存：tile_0_1.osm (16.62 MB)
[3/9] 复用已有缓存：tile_0_2.osm (1.66 MB)
[4/9] 拉取 tile_1_0.osm (108.6,18.8,109.433333,19.5) ...
    传输中：已接收 1.0 MB (49.8s)
    传输中：已接收 2.0 MB (50.6s)
    传输中：已接收 3.0 MB (51.8s)
    传输中：已接收 4.0 MB (52.1s)
    传输中：已接收 5.0 MB (52.7s)
    传输完成：压缩 5.32 MB → XML 45.12 MB（53.0s）
    已保存 tile_1_0.osm (45.12 MB)
[5/9] 拉取 tile_1_1.osm (109.433333,18.8,110.266667,19.5) ...
    传输中：已接收 1.0 MB (33.4s)
    传输完成：压缩 1.46 MB → XML 13.62 MB（33.6s）
    已保存 tile_1_1.osm (13.62 MB)
[6/9] 拉取 tile_1_2.osm (110.266667,18.8,111.1,19.5) ...
  ! 第 1 次请求失败（HTTP 502: Bad Gateway），5 秒后重试 ...
    传输完成：压缩 0.87 MB → XML 8.03 MB（32.8s）
    已保存 tile_1_2.osm (8.03 MB)
[7/9] 拉取 tile_2_0.osm (108.6,19.5,109.433333,20.2) ...
    传输中：已接收 1.0 MB (48.1s)
    传输中：已接收 2.0 MB (54.9s)
    传输中：已接收 3.0 MB (59.2s)
    传输中：已接收 4.0 MB (62.9s)
    传输完成：压缩 4.25 MB → XML 34.78 MB（64.4s）
    已保存 tile_2_0.osm (34.78 MB)
[8/9] 拉取 tile_2_1.osm (109.433333,19.5,110.266667,20.2) ...
    传输中：已接收 1.0 MB (44.6s)
    传输中：已接收 2.0 MB (46.9s)
    传输中：已接收 3.0 MB (48.6s)
    传输中：已接收 4.0 MB (49.9s)
    传输中：已接收 5.0 MB (51.2s)
    传输完成：压缩 5.48 MB → XML 45.27 MB（51.4s）
    已保存 tile_2_1.osm (45.27 MB)
[9/9] 拉取 tile_2_2.osm (110.266667,19.5,111.1,20.2) ...
    传输中：已接收 1.0 MB (51.1s)
    传输中：已接收 2.0 MB (54.0s)
    传输完成：压缩 2.22 MB → XML 20.35 MB（54.2s）
    已保存 tile_2_2.osm (20.35 MB)
正在用 osmium merge 合并去重 9 个分块 ...
+ D:\Miniforge3\Library\bin\osmium.exe merge -O -f osm -o D:\JOSM-data\hainan_area_20261209.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_0_0.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_0_1.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_0_2.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_1_0.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_1_1.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_1_2.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_2_0.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_2_1.osm D:\JOSM-data\.overpass_cache_hainan_area_20261209\tile_2_2.osm
按目标 bbox 裁剪外围超大 relation 多余成员（smart 策略保留完整 way）...
+ D:\Miniforge3\Library\bin\osmium.exe extract -O -s smart -b 108.6,18.1,111.1,20.2 -f osm -o D:\JOSM-data\hainan_area_20261209.osm.clip.tmp D:\JOSM-data\hainan_area_20261209.osm
输出体检：
  孤立无标签空点: 0
引用完整性检查（含 relation 成员）：
There are 669455 nodes, 25441 ways, and 309 relations in this file.
Nodes     in ways      missing: 0
Nodes     in relations missing: 0
Ways      in relations missing: 0
Relations in relations missing: 0
完成：D:\JOSM-data\hainan_area_20261209.osm，123.61 MB
JOSM 打开后照常编辑、Ctrl+S 保存与上传；本文件保留了标签与元数据。
```
