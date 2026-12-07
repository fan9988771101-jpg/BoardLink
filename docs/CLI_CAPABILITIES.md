# 嘉立创 EDA 专业版 CLI（`lceda-pro`）实测能力摸底报告

> **实测日期**：2026-12-07  
> **实测环境**：Windows 11 x64，大陆版嘉立创 EDA 专业版桌面客户端  
> **客户端版本**：`JLCEDA Pro 4.1.126.e878aa07`（Build `v41.2.1-jlc-sa-win-x64.6`）  
> **可执行文件路径**：`D:/立创/lceda-pro/lceda-pro.exe`（已在 `PATH` 中，可直接调用 `lceda-pro`）  
> **桥接状态实测**：`lceda-pro doctor` → `ok: true`, `connected: true`, `versionMatch: true`  
> **当前运行模式实测**：`lceda-pro mode query` → `HALF_OFFLINE`

---

## 1. 实测可用顶层 CLI 命令清单（来自 `lceda-pro --help`）

| 命令 | 实测可用性 | 用途说明 |
| --- | :---: | --- |
| `lceda-pro doctor` | ✅ 实测通过 | 探测本地编辑器桥接连通性与版本一致性（`endpoint`、`connected`、`versionMatch`） |
| `lceda-pro mode query` / `mode switch` | ✅ 实测通过 | 查询当前运行模式（`ONLINE` / `HALF_OFFLINE` / `OFFLINE`）；支持在 `offline` 与 `half_offline` 间切换 |
| `lceda-pro open [--path <eprj3>] [--headless]` | ✅ 帮助确认 | 打开 `.eprj3` 文件夹工程并返回 `sessionId`（与磁盘双向同步） |
| `lceda-pro session list` / `close` / `abort` | ✅ 实测通过 | 列举当前用户/CLI 窗口会话并安全关闭 CLI 创建的会话（关闭时加 `--destroy`） |
| `lceda-pro invoke --session <id> --code-file <js>` | ✅ 帮助确认 | 在编辑器命令空间执行异步 JS 调用 `eda.*` API，返回标准 JSON 信封 |
| `lceda-pro functions --session <id>` | ✅ 帮助确认 | 列出当前会话中注册的扩展命令 |
| `lceda-pro doc api` / `doc format` / `doc external` | ✅ 实测通过 | 渐进式查询当前版本权威 API 与 `.esch2`/`.epcb2` 数据格式（须配合 `--search` / `--class-name` / `--method-name`） |
| `lceda-pro format validate --file <path>` | ✅ 实测通过 | 离线校验 `.esch2`/`.epcb2`/`.epan2` 完整记录流的结构、必填字段与引用完整性（已对 `samples/liion_555_demo/sch/Schematic1/P1.esch2` 实测返回 `value.ok: true`） |
| `lceda-pro --mcp stdio \| http` | ✅ 帮助确认 | 作为标准 MCP Server 运行 |
| `lceda-pro activate` / `stop` | ✅ 帮助确认 | 唤起窗口 / 优雅停止后台服务（自动化脚本禁止未经用户允许调用 `stop`） |

---

## 2. 与 BoardLink 强相关的核心 API 能力实测（来自 `lceda-pro doc api --class-name`）

以下接口均已在 `v4.1.126` 实测确认存在及方法签名，为后续 **M5（CLI 工程标注写回与复验闭环）** 扫清风险：

| 目标场景 | 权威 API 类 & `callPath` | 实测存在的方法 | 结论与注意事项 |
| --- | --- | --- | --- |
| **原理图缺陷标注写回** | `SCH_SourcePrimitiveText` (`eda.sch_SourcePrimitiveText`) | `add`, `remove` | ✅ **支持快速异步 Source 写回**，无需打开对应图纸页签即可在出错接插件旁写入文本审查标注 |
| **落盘一致性屏障** | `SCH_SourceDocument` (`eda.sch_SourceDocument`) | `getPersistState`, `waitForPersistReady` | ✅ **v4.1.106+ 已内置**，写回后必须 `await waitForPersistReady({ projectId })` 才能保证磁盘 `.esch2` 已刷新 |
| **原理图网表与截图导出** | `SCH_ManufactureData` (`eda.sch_ManufactureData`) | `getNetlistFile`, `getBomFile`, `getPngFile`, `getExportDocumentFile` | ✅ **支持导出原理图 PNG 截图与网表**，可直接用于标注前后对比验收 |
| **PCB 网表与坐标/制造文件导出** | `PCB_ManufactureData` (`eda.pcb_ManufactureData`) | `getNetlistFile`, `getPickAndPlaceFile`, `getBomFile`, `getGerberFile`, `get3DFile` | ✅ **支持导出 PCB 网表与 PnP 坐标表**，可用于交叉校验离线 `.epcb2` 解析器精度 |
| **PCB 器件与焊盘实时读取** | `PCB_PrimitiveComponent` (`eda.pcb_PrimitiveComponent`)<br/>`PCB_PrimitivePad` (`eda.pcb_PrimitivePad`) | `getAll`, `getAllPinsByPrimitiveId`, `modify`<br/>`getAll`, `modify` | ✅ **PCB 画布 API 稳定可用**（注意：PCB Source API 目前为 alpha，M1 采用离线直读 `.epcb2` 确定性方案，M5 如需在 PCB 侧核验或操作则优先走稳定的 `PCB_Primitive*` 画布 API） |

---

## 3. Windows 调用关键避坑事项（实测确认）

1. **PowerShell 直接捕获 stdout 为空**：`lceda-pro --help` 明确提示在 PowerShell 中不能使用 `$x = & lceda-pro ...` 或重定向 `>`，会得到空字符串。**在 Python 中应统一使用 `subprocess.run([exe, ...], capture_output=True, text=True, encoding="utf-8")` 调用**（本次已实测 100% 稳定捕获完整 UTF-8 JSON 输出）。
2. **路径规范**：传给 CLI 及 `invoke` JS 的路径统一使用正斜杠 `/`（如 `D:/Antigravity/JLC/BoardLink/...`）。
3. **不关闭用户窗口**：`session list` 中 `origin: "user"` 的会话属于用户当前打开的工程，自动化桥接只操作并关闭自己 `open` 出的 `origin: "cli"` 会话（带 `--destroy`）。
4. **允许写入目录约束**：`SYS_FileSystem` 仅允许读写 `config.json` 中 `APP_PROJECT_DIR` 列出的工程根目录及其子目录；离线 `.eprj3` 副本则可由 Python 直接解析任意路径。
