# BoardLink 系统架构与技术规范

## 1. 设计原则：把空间几何交给数学，把电气语义交给双模型

在多板互联评审任务中，单纯让大模型阅读网表或文字描述去“想象”板子翻面扣合后的镜像关系，极易产生左右颠倒、奇偶混淆等幻觉。BoardLink 采用严格的 **四层解耦架构**：

1. **确定性解析层（`boardlink.parser`）**：离线直读 `.eprj3` 工程中的 `.esch2`（原理图）与 `.epcb2`（PCB）记录，提取接插件位号、引脚网络、关联器件局部子电路（芯片引脚、串联电阻、上下拉电阻、电平转换器等）、PCB 贴装层（Top/Bottom）、旋转角度与焊盘绝对物理坐标。字段定义以当前安装版本 `lceda-pro doc format --class-name <type>` 为权威真值。
2. **确定性几何与规则层（`boardlink.geometry` + `boardlink.rules`）**：
   - **板对板直插（Board-to-Board）**：将 Board A 接插件的焊盘板级坐标按对接方式（如 `face_to_face` 绕轴翻转 180° 并对齐定位基准 Pin / 封装中心）做 3D 刚体变换到 Board B 坐标系，通过欧氏距离最近邻匹配生成唯一物理 `(Pin_A ↔ Pin_B)` 映射，同时直接检出 Pitch 不一致或 Pin 数不匹配。
   - **FPC 排线互联（FPC Cable）**：根据两端接插件触点面（`top_contact` / `bottom_contact`）与排线类型（同向 `type_a` / 反向 `type_b`）执行确定性一维序列置换：
     - 同向排线（金手指同面）：两端同为上接或同为下接时触发 **1 ↔ N 首尾反转**；一上一下时为 **1 ↔ 1 正序对接**。
     - 反向排线（金手指异面）：两端同为上接或同为下接时为 **1 ↔ 1 正序对接**；一上一下时触发 **1 ↔ N 首尾反转**。
   - **确定性预检规则**：在进入 LLM 之前，直接对映射表执行物理防呆（Pitch / Pin 数 / 残余错位坐标）和明确电源轨碰撞（如 `5V ↔ 3V3`、`VCC ↔ GND`）判定。
3. **主审 + 隔离独立盲审 + 裁决层（`boardlink.reviewers`）**：
   - **输入包（`AuditContextPacket`）**：仅包含确定性生成的 `PinPair` 列表及每个引脚在 A/B 两板背后的**局部子电路摘要**（芯片型号/引脚名/供电域/上下拉器件），不包含整板无关噪声。
   - **主控语义审查（Primary Reviewer）**：输出结构化缺陷列表（JSON Schema）。
   - **独立盲审引擎（Blind Reviewer）**：**严禁传入主审的思维链、提示或结论**，由异构模型（例如主审 Gemini + 盲审 DeepSeek）在隔离上下文中独立执行审查并输出同构 JSON。
   - **证据裁决器（Arbiter）**：
     - 双方共同检出的缺陷 → 标记 `CONFIRMED`；
     - 仅单方检出的缺陷 → 触发**证据核验**（必须绑定具体的物理引脚对与局部网表证据），无法提供充分证据的疑似幻觉降级为 `REVIEW_NEEDED` 或剔除，确保正常引脚零误报。
4. **CLI 工程写回与报告层（`boardlink.eda_cli`）**：
   - 生成人类可读的《多板互联体检报告（Markdown）》与完整 Pin-to-Pin 对账表；
   - 通过嘉立创 EDA 专业版 CLI（`lceda-pro`）打开目标 `.eprj3` 工程，在出错接插件附近自动写入结构化审查标注（如 `[BL-01][CRITICAL] Pin3/4 镜像错位: 3V3 <-> GND`），并支持导出标注截图与修复后的二次复验闭环。

---

## 2. 对接契约：零配置自动发现（`--project`）与可选 `mating.json`

BoardLink 支持两种等价的对插输入模式：

1. **零配置自动配对（日常推荐）**：直接传入单工程多板 `.eprj3` 目录或清单文件（`--project <path.eprj3>`），`boardlink.geometry.discover` 会按「引脚数一致 + Pitch 匹配 + 封装/类型匹配」自动推断接插件配对关系（异层双排针 `BOTTOM↔TOP` → `b2b_face_to_face`，同款 FPC → `fpc`，同层单排针 → `b2b_same_orientation`）；若存在多组候选歧义，则在输出中列出 `ambiguities` 供确认。
2. **显式对接配置文件（`--mating <mating.json>`，基准复现/歧义覆盖）**：

板对板面对面直插示例（`cases/case1_b2b_mirror/mating.json`）：

```json
{
  "case_name": "case1_b2b_mirror",
  "board_a": "./project",
  "board_b": "./project",
  "board_a_name": "CASE1_1",
  "board_b_name": "CASE1_2",
  "connections": [
    {
      "connection_id": "conn_b2b_main",
      "board_a_ref": "H1",
      "board_b_ref": "H1",
      "mode": "b2b_face_to_face",
      "rotation_offset_deg": 180.0,
      "flip_axis": "y",
      "pitch_tolerance_mm": 0.03,
      "pad_tolerance_mm": 0.15
    }
  ]
}
```

FPC 排线对接示例（`cases/case2_fpc_reverse/mating.json`）：

```json
{
  "case_name": "case2_fpc_reverse",
  "board_a": "./project",
  "board_b": "./project",
  "board_a_name": "Board1",
  "board_b_name": "Board2",
  "connections": [
    {
      "connection_id": "conn_fpc_display",
      "board_a_ref": "FPC1",
      "board_b_ref": "FPC1",
      "mode": "fpc",
      "contact_a": "top_contact",
      "contact_b": "top_contact",
      "cable_type": "same_side",
      "pitch_tolerance_mm": 0.03,
      "pad_tolerance_mm": 0.15
    }
  ]
}
```

---

## 3. 审查输出、隔离盲审流与多模型裁决契约

所有审查器（确定性规则、主审、独立盲审）统一输出标准 `Finding` 对象（`ReviewerOutput` 契约定义于 `src/boardlink/reviewers/schema.py`）：

- `id`: 唯一缺陷编号（如 `BL-MIRROR-001` / `BL-ADJ-SIG-001`）
- `category`: 5 大维度枚举之一（`spatial_mirror` / `power_conflict` / `signal_level_dir` / `bus_floating` / `physical_mismatch`）
- `severity`: `CRITICAL` / `HIGH` / `MEDIUM` / `INFO`
- `connection_id`: 所属对接关系 ID
- `pin_pairs`: 涉及的物理引脚对列表（如 `["H1.5 <-> H2.5"]`）
- `evidence`: 必须引用确定性解析出的网络名、器件位号、IC 供电轨或上下拉拓扑
- `recommendation`: 可执行的工程修复建议
- `verdict`: 裁决状态（`DETERMINISTIC` / `CONFIRMED` / `REVIEW_NEEDED` / `REJECTED`）
- `allow_writeback`: 是否允许 M5 写回原理图（仅 `DETERMINISTIC` 与 `CONFIRMED` 为 `true`）
- `sources`: 检出该缺陷的来源列表（如 `["deterministic_rules.electrical"]` 或 `["gemini", "claude", "deepseek"]`）

### 解耦式三步工作流与自适应裁决规则

1. **`boardlink prepare --project <path.eprj3> --out-dir <dir>`**（或 `--mating <mating.json>`）：执行自动配对发现、几何映射、确定性规则与 `src/boardlink/context.py` 局部子电路提取（含直连器件、有源 IC `power_rails` / `supply_voltages_v`、上下拉电阻 `pull_up_resistors` / `pull_down_resistors` 与串联链路），输出 `mate_result.json`、`primary_input.json` 与脱敏隔离的 `blind_input.json`。
2. **语义审查（单模型默认 / 可选多模型独立盲审）**：当前宿主模型直接审查 `primary_input.json` 输出 `review_primary.json`；高危复核模式下可通过独立空白会话或 `boardlink review --input <blind_input.json> --out <review_deepseek.json>` 产出多份独立盲审结果。
3. **`boardlink adjudicate --mate <mate_result.json> --review <r1.json> [--review <r2.json> ...] --out-json <report.json> --out-md <report.md>`**：自适应聚合任意份数审委报告，按 `(connection_id, canonical_pin_pairs, category)` 对齐并执行裁决规则：
   - **确定性规则至上**：确定性规则命中的缺陷恒为 `DETERMINISTIC`（模型不可推翻，`allow_writeback = true`）；
   - **单模型日常默认模式（传入 `1` 份审委报告，`adjudication_mode = "single_model"`）**：审委检出的语义缺陷直通裁决为 `CONFIRMED`（`allow_writeback = true`），并在报告中注明审委模型名；
   - **多模型多数决复核模式（传入 `≥ 2` 份审委报告，`adjudication_mode = "multi_model"`）**：获得 `≥ 2` 位独立审委一致命中（如 `3/3`、`2/3`、`2/2`）→ `CONFIRMED`（`allow_writeback = true`）；仅被 `1` 位审委命中（如 `1/3`、`1/2`）→ 降级为 `REVIEW_NEEDED`（保留供人工复核，`allow_writeback = false` 禁止写回）。
