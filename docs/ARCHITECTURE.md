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

## 2. 对接契约：`interconnect.yaml` 规范草案

为了兼顾人类易用性与评测可复现性，每个多板审查任务均由一个声明式配置文件驱动（Agent 也可根据自然语言自动生成供用户确认）：

```yaml
schema_version: "0.1"
name: "case1-core-baseboard"
boards:
  board_a:
    name: "CoreBoard"
    project: "./board_a_core.eprj3"
  board_b:
    name: "BaseBoard"
    project: "./board_b_base.eprj3"

connections:
  - id: "conn_main_header"
    type: "board_to_board"          # board_to_board | fpc_cable | wire_harness
    mating_mode: "face_to_face"     # face_to_face | same_side_stack
    board_a_ref: "J1"               # Board A 接插件位号
    board_b_ref: "J2"               # Board B 接插件位号
    alignment:
      mode: "pin1_to_pin1"          # pin1_to_pin1 | centroid | explicit_rotation
      flip_axis: "y"                # 面对面扣合时的翻转轴 (x | y)
      rotation_deg: 0               # 额外平面旋转角 (0 | 90 | 180 | 270)
    expected_pitch_mm: 2.54
```

FPC 排线对接示例：

```yaml
connections:
  - id: "conn_display_fpc"
    type: "fpc_cable"
    board_a_ref: "J1"
    board_a_contact: "top"          # top | bottom
    board_b_ref: "J1"
    board_b_contact: "top"          # top | bottom
    cable_type: "type_a"            # type_a (同向) | type_b (反向)
    expected_pitch_mm: 0.5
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

### M4 解耦式三步工作流

1. **`boardlink prepare --mating <mating.json> --out-dir <dir>`**：执行几何映射、确定性规则与 `src/boardlink/context.py` 局部子电路提取（含直连器件、有源 IC `power_rails` / `supply_voltages_v`、上下拉电阻 `pull_up_resistors` / `pull_down_resistors` 与串联链路），输出 `mate_result.json`、`primary_input.json` 与脱敏隔离的 `blind_input.json`。
2. **`boardlink review --input <blind_input.json> --out <review_deepseek.json>`**：优先调用本地 DSH CLI 或 OpenAI 兼容 API（如 DeepSeek，密钥仅从环境变量 / `.env` 读取）对 `blind_input.json` 执行独立盲审。
3. **`boardlink adjudicate --mate <mate_result.json> --review <r1.json> [--review <r2.json> ...] --out-json <report.json> --out-md <report.md>`**：自适应聚合任意份数审委报告，按 `(connection_id, canonical_pin_pairs, category)` 对齐并执行硬裁决规则：
   - 确定性规则命中 → `DETERMINISTIC`（模型不可推翻，允许写回）；
   - ≥ 2 位独立审委命中（如 `3/3`、`2/3`、`2/2`）→ `CONFIRMED`（允许写回）；
   - 仅 1 位审委命中（如 `1/3`、`1/2`、`1/1`）→ 降级为 `REVIEW_NEEDED`（保留供人工复核，禁止写回）。
