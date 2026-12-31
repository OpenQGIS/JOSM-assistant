# JOSM-assistant 工作区规范

- **本地文档优先（SSOT）**：涉及 OSM 标注规范、边界属性、高速编号或 JOSM 操作时，先检查并遵循 `docs/` 下既有文档（如 `docs/admin_boundary_edit_guide.md`、`docs/expressway_ref_spec.md`）及 `presets/`，不得跳过本地规范直接按通用外部惯例输出。
- **不直接覆盖编辑中的 `.osm` 文件**：对用户正在 JOSM 中打开的 `.osm` 执行批量注入或处理时，必须输出为新文件（如 `*_centres.osm`），保留原文件作备份，且仅对实际修改的对象标记 `action="modify"`。
