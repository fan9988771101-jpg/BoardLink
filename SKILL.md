---
name: boardlink
description: >-
  BoardLink 多板互联防呆审查 Agent Skill：面向嘉立创 EDA 专业版（`.eprj3` + `lceda-pro` CLI），
  默认 3 步极简工作流——① 自动扫描配对并打包上下文（免手写 `mating.json`）→ ② 当前宿主单模型完成语义审查与裁决 →
  ③ 默认原地红字批注写回与改图后一键 `--clean` 销项；同时保留“双 Harness × 三模型独立盲审”作为可选高危复核与基准评测模式。
---

# BoardLink — 多板互联防呆审查 Agent Skill

## 1. Skill 定位与核心原则

BoardLink 是面向嘉立创 EDA 专业版（`.eprj3` + `lceda-pro` CLI）的**跨板系统级互联防呆审查 Skill**：

- **零配置自动配对**：单工程多板项目直接传入 `--project <path.eprj3>`，`boardlink prepare` / `boardlink mate` 自动扫描接插件并按「引脚数一致 + Pitch 匹配 + 封装/类型匹配」推断对接关系（异层双排针 `BOTTOM↔TOP` → `b2b_face_to_face`，同款 FPC → `fpc` `top_contact + same_side`，同层单排针 → `b2b_same_orientation`）。存在多组候选歧义时，在输出中列出 `ambiguities` 供宿主 Agent 询问用户或由 `--mating` 显式覆盖。
- **几何与网表计算全部确定性完成**：物理 `Pin-to-Pin` 映射、3D 刚体翻面镜像、FPC 序列置换、Pitch/Pin 数校验与明确电源轨碰撞全部由确定性 Python 引擎完成，严禁大模型靠文本脑补空间翻面。
- **单模型日常默认 + 多模型可选复核**：
  - **默认日常模式（1 份审委报告）**：适配普通用户在单一宿主/单模型下开箱即用。`boardlink adjudicate` 将审委报出的语义缺陷直接裁决为 `CONFIRMED`（`allow_writeback = true`），并在报告中注明审委模型名。
  - **可选高危复核模式（≥ 2 份审委报告，双 Harness × 三模型盲审）**：用于开发期跨模型基准验证或高危板卡复核，维持 `>= 2` 票 `CONFIRMED`、单票降级 `REVIEW_NEEDED`（`allow_writeback = false` 禁止写回）的防幻觉投票机制。
- **默认原地红字写回 + 实时窗口复用 + 防压线排版**：`boardlink writeback` 默认直接写回原 `.eprj3` 工程；若检测到本地桌面端正打开同一工程（`origin: "user"` 会话），优先复用该窗口实现所见即所得实时标注（且**严禁关闭用户会话**）；`CRITICAL`/`HIGH` 批注为深红（`#D92B2B`），`MEDIUM` 为橙红（`#D97706`），统一排布在整张原理图电路主体（含芯片、GND/电源符与网络标签）下方的留白区域，彻底杜绝压线与遮挡；工程师修图后执行 `--clean` 一键无痕清除全部 `[BoardLink]` 批注。
  - **安全护栏**：严禁对仓库冻结基准目录 `cases/` 原地写回（检测到目标在 `cases/` 下且未传 `--out-project` 时直接阻断并提示）。

---

## 2. 默认主流程：极简 3 步闭环（日常开箱即用）

```mermaid
flowchart LR
    S1["Step 1 · 自动配对与打包<br/>boardlink prepare --project &lt;path.eprj3&gt; --out-dir &lt;out_dir&gt;"] --> S2
    S2["Step 2 · 当前宿主模型语义审查与裁决<br/>审查 primary_input.json → review_&lt;model&gt;.json<br/>boardlink adjudicate → report.json + report.md"] --> S3
    S3["Step 3 · 默认原地红字批注与销项<br/>boardlink writeback --report ... --project &lt;path.eprj3&gt;<br/>修图后 --clean 一键清除 [BoardLink]"]
```

### Step 1 · 自动配对与确定性打包（免手写 `mating.json`）

```powershell
boardlink prepare --project <path.eprj3> --out-dir <out_dir>
```

- 产出 `<out_dir>/mate_result.json`、`<out_dir>/primary_input.json` 与脱敏 `<out_dir>/blind_input.json`。
- 若输出 `"needs_user_confirmation": true` 与 `"ambiguities"`（同规格接插件存在多组候选），**宿主 Agent 应先向用户确认具体配对关系**，或生成/传入 `--mating <mating.json>` 显式覆盖：
  ```powershell
  boardlink prepare --mating <mating.json> --out-dir <out_dir>
  ```

### Step 2 · 当前宿主模型完成语义审查并裁决

1. 宿主模型读取本 `SKILL.md` 与 `<out_dir>/primary_input.json`（**严禁读取任何 `expected.json`**），结合确定性映射与局部子电路上下文（`power_rails`、`supply_voltages_v`、`pull_up_resistors`、`pull_down_resistors`、`series_paths`），按第 4 节 `ReviewerOutput` 契约输出 `<out_dir>/review_primary.json` 并运行第 4.5 节校验命令确认返回 `OK`。
2. 执行单模型裁决生成报告（报告中会自动记录 `adjudication_mode: "single_model"` 与审委模型名）：

```powershell
boardlink adjudicate `
  --mate <out_dir>/mate_result.json `
  --review <out_dir>/review_primary.json `
  --out-json <out_dir>/report.json `
  --out-md <out_dir>/report.md
```

### Step 3 · 默认原地红字写回与改图后一键销项

```powershell
# 1. （可选）无头预演：核对 gating、红/橙色标注文本与防压线坐标
boardlink writeback --report <out_dir>/report.json --project <path.eprj3> --dry-run

# 2. 默认原地写回原 .eprj3 工程（若桌面已打开该工程则复用 origin:"user" 实时窗口）
boardlink writeback --report <out_dir>/report.json --project <path.eprj3>

# 3. 若目标是仓库冻结基准 cases/ 目录（或需要隔离副本），必须显式指定 --out-project：
boardlink writeback --report <out_dir>/report.json --project <path.eprj3> --out-project outputs/writeback/<case>_annotated

# 4. 工程师改图完成后，一键无痕清除全部 [BoardLink] 批注：
boardlink writeback --project <path.eprj3> --clean
```

**写回门禁与排版规范**：
1. **裁决门禁**：严格只写回 `verdict` 为 `DETERMINISTIC` 或 `CONFIRMED` 且 `allow_writeback != false` 的缺陷；多模型模式下任何 `REVIEW_NEEDED` / `REJECTED` 一律拦截跳过。
2. **`cases/` 基准护栏**：严禁对 `cases/` 下工程原地写回；检测到 `cases/` 且未传 `--out-project` 时报错阻断。
3. **高亮配色与整图防压线排版**：通过 `SCH_SourcePrimitiveText.add` + `SCH_PrimitiveText.modify({ textColor })` + `SCH_Document.save()` 落盘，`CRITICAL`/`HIGH` 设为 `#D92B2B`（深红）、`MEDIUM` 设为 `#D97706`（橙红）；坐标综合整张原理图全部器件（含 `GND`/电源符）、导线与网络标签的最低包围盒 Y 坐标，统一排布在电路主体下方留白区（固定行距 `20` = 200 mil），保证与元器件/GND/图框零重叠且全页通过 `lceda-pro format validate`。
4. **会话安全与落盘校验**：仅关闭本工具自建的 `origin: "cli"` 会话（`--destroy`），**严禁关闭或中断用户桌面会话（`origin: "user"`）**。

---

## 3. 可选进阶模式：高危板卡复核与跨模型基准评测（双 Harness × 三模型盲审）

当面对高风险电源/高速互联板卡复核，或开展多模型防呆基准评测时，可启用 **「双 Harness（Antigravity + DeepSeek Harness）× 三模型（Gemini + Claude + DeepSeek）」独立盲审**，利用本地文件契约完全解耦并触发 `>= 2` 票多数决防幻觉门禁：

```mermaid
flowchart LR
    S0["prepare --project / --mating<br/>产出 mate_result / primary_input / blind_input"] --> S1
    S0 --> S2
    S0 --> S3
    S1["主审 (Antigravity / Gemini)<br/>读 primary_input.json → review_gemini.json"] --> S4
    S2["盲审 #1 (Antigravity 全新空白 Claude 会话)<br/>仅读 blind_input.json → review_claude.json"] --> S4
    S3["盲审 #2 (DeepSeek Harness 独立会话)<br/>仅读 blind_input.json → review_deepseek.json"] --> S4
    S4["boardlink adjudicate (≥2 票 CONFIRMED / 1 票降级 REVIEW_NEEDED)<br/>→ report.json + report.md"] --> S5
    S5["boardlink writeback<br/>仅写回 DETERMINISTIC / CONFIRMED"]
```

- **自动降级通道**：无交互终端场景可通过 `boardlink review --input <out_dir>/blind_input.json --out <out_dir>/review_deepseek.json` 批跑盲审。
- **多模型裁决命令**：
  ```powershell
  boardlink adjudicate `
    --mate <out_dir>/mate_result.json `
    --review <out_dir>/review_gemini.json `
    --review <out_dir>/review_claude.json `
    --review <out_dir>/review_deepseek.json `
    --out-json <out_dir>/report.json `
    --out-md <out_dir>/report.md
  ```
- **多模型裁决硬规则**：
  1. **确定性规则至上**：确定性规则命中的缺陷恒为 `DETERMINISTIC`（`allow_writeback = true`）。
  2. **多数决确认（`>= 2` 票）**：在传入 `>= 2` 份审委报告时，获得 `>= 2` 位独立审委一致检出的语义缺陷裁决为 `CONFIRMED`（`allow_writeback = true`）。
  3. **单模存疑降级（`1` 票）**：仅被 `1` 位审委检出（如 `1/3`、`1/2`）时降级为 `REVIEW_NEEDED`（`allow_writeback = false`，仅写入报告供人工复核，严禁写回工程）。

---

## 4. `ReviewerOutput` 严格 JSON 契约

所有审委文件（如 `review_primary.json`、`review_gemini.json`、`review_claude.json`、`review_deepseek.json`）必须为 **UTF-8 纯 JSON 对象**，严格遵守 `src/boardlink/reviewers/schema.py` 定义的 `REVIEWER_OUTPUT_JSON_SCHEMA`：

### 4.1 顶层字段规范

| 字段 | 必填 | 类型 | 说明与约束 |
| --- | --- | --- | --- |
| `reviewer_id` | 是 | `string` (非空) | 审委标识（如 `"gemini"` / `"claude"` / `"deepseek"` / 当前宿主模型标识） |
| `model` | 是 | `string` (非空) | 实际执行审查的模型名称（会直接写入最终审计报告） |
| `summary` | 否 | `string` | 简洁审查总结（覆盖已核查连接、正常项确认与检出缺陷概览） |
| `findings` | 是 | `array<object>` | 检出缺陷列表；确认无缺陷时必须显式输出空数组 `[]` |

### 4.2 `findings[*]` 单条缺陷字段规范

| 字段 | 必填 | 类型 | 说明与约束 |
| --- | --- | --- | --- |
| `id` | 否 | `string` | 建议按 `REV-<reviewer_id>-001` 顺序编号；缺省时校验器自动补齐 |
| `category` | 是 | `enum` | 仅限：`spatial_mirror` \| `power_conflict` \| `signal_level_dir` \| `bus_floating` \| `physical_mismatch` |
| `severity` | 是 | `enum` | 仅限：`CRITICAL` \| `HIGH` \| `MEDIUM` \| `INFO` |
| `connection_id` | 是 | `string` (非空) | 必须与输入包 `connections[*].connection_id` 完全一致 |
| `title` | 是 | `string` (非空) | 一句话准确概括问题本质（含网络名/问题类型） |
| `pin_pairs` | 是 | `array<string>` (非空) | 涉及的物理引脚对列表，至少 1 项，格式见第 4.3 节 |
| `evidence` | 是 | `string` (非空) | 必须引用真实位号、引脚号、网络名及上下文实证数组 |
| `recommendation` | 是 | `string` (非空) | 可落地的硬件修改建议 |

### 4.3 `pin_pairs` 规范化与合并粒度标准（对齐关键）

1. **统一端点格式**：每项必须写成 `"<BOARD_A_REF>.<PIN_A> <-> <BOARD_B_REF>.<PIN_B>"`（例如 `"H1.5 <-> H2.5"`）。**Board A 必须始终在 `<->` 左侧，Board B 必须始终在 `<->` 右侧**，不要把网络名混入端点或随意调换左右顺序。
2. **单引脚独立缺陷**：仅影响单对引脚的缺陷，`pin_pairs` 使用单元素数组，如 `["H1.5 <-> H2.5"]`。
3. **成组总线共享同一根因**：同一条总线（例如 I2C 的 `SDA` 与 `SCL`）共享同一缺陷类别与根因时，应合并为同一条 finding，并将各引脚对按引脚编号升序写入 `pin_pairs`，如 `["H1.3 <-> H2.3", "H1.4 <-> H2.4"]`。
4. **不同缺陷类别必须拆分**：若同一组引脚同时存在不同 `category` 的独立根因，必须拆分为两条独立的 finding 分别报告。

### 4.4 标准输出示例（通用脱敏结构）

```json
{
  "reviewer_id": "claude",
  "model": "Claude (Antigravity)",
  "summary": "已完成 conn_example (J1 <-> J2) 全部引脚审查：确认正常电源/地及已限流驱动引脚无误，检出 1 处跨压域直连风险。",
  "findings": [
    {
      "id": "REV-claude-001",
      "category": "signal_level_dir",
      "severity": "HIGH",
      "connection_id": "conn_example",
      "title": "GPIO_SIG 3.3V 与 5V 跨压域直连无电平转换",
      "pin_pairs": [
        "J1.4 <-> J2.4"
      ],
      "evidence": "J1.4 (GPIO_SIG) 在 Board A 直连 U1(MCU_A, power_rails=['3V3', 'GND'], supply_voltages_v=[3.3]) 引脚 PA2；对端 J2.4 (GPIO_SIG) 在 Board B 直连 U2(IO_EXP_B, power_rails=['5V', 'GND'], supply_voltages_v=[5.0]) 引脚 P1，双端 passive_components 均为 []，无电平转换或限流隔离器件。",
      "recommendation": "在 GPIO_SIG 链路上增加 3.3V<->5V 双向电平转换器，或统一两端器件供电域。"
    }
  ]
}
```

### 4.5 一键 Schema 校验命令

每次生成或保存 `review_<id>.json` 后，**必须**激活虚拟环境并在仓库根目录执行校验命令确认返回 `OK`（Windows PowerShell 先执行 `.\.venv\Scripts\Activate.ps1`，macOS/Linux 执行 `source .venv/bin/activate`）：

```bash
python -c "from boardlink.reviewers.schema import load_reviewer_output; out = load_reviewer_output('<out_dir>/review_<id>.json'); print('OK:', out.reviewer_id, out.model, len(out.findings))"
```

---

## 5. 缺陷分类标准与严重度分级

### 5.1 五大缺陷分类（`DefectCategory`）

| `category` 枚举值 | 中文维度 | 判定依据与必查字段 |
| --- | --- | --- |
| `spatial_mirror` | 空间镜像错位 | 双排针面对面翻面未镜像导致奇偶列互换，或 FPC 同/反向排线配错上下接座导致 `1 <-> N` 首尾反转；结合 `fpc_reversed`、`mode` 与两侧物理网络映射判定 |
| `power_conflict` | 电源轨碰撞 | 不同标称电压电源轨直连（如 `5V <-> 3V3`）、电源轨直连 `GND`、或 `AGND/DGND` 非预期混接；核查 `board_a_net` / `board_b_net` 与所连电源网络 |
| `signal_level_dir` | 信号方向与电平冲突 | ① 跨压域直连无电平转换：核查双端直连有源 IC（`component_kind == "ic"`）的 `power_rails` 与 `supply_voltages_v`（如 `3.3V` vs `5.0V` / `1.8V`），同时核查 `passive_components` 是否存在分压/限流/电平转换器件；② 信号方向对撞：`TX <-> TX`、`RX <-> RX`、输出推挽直连输出推挽、SPI 主从 `MOSI/MISO` 接反 |
| `bus_floating` | 总线规范与悬空隐患 | ① 开漏总线（如 I2C `SDA`/`SCL`、1-Wire、`INT`/`ALERT` 开漏线）双端 `pull_up_resistors` 均为空 `[]` 且无合理上拉链路；② 关键控制脚（`RESET`/`EN`/`BOOT`/`CLK`）在对端悬空（`NC` 或 `connected_components` 为空且无上下拉电阻） |
| `physical_mismatch` | 物理接口防呆缺失 | 配对接插件 `pitch_mm` 不一致、有效信号脚数不一致、`unmatched_a` / `unmatched_b` 非空、或 `max_displacement_mm` 超出焊盘对齐容差 |

### 5.2 严重度分级（`Severity`）

| `severity` | 判定标准 | 写回高亮色 |
| --- | --- | --- |
| `CRITICAL` | 上电即可能烧毁器件或导致系统永久损坏：如电源对地直接短路、高压轨与低压轨直接碰撞、镜像反接导致电源脚灌入信号脚或反极性供电 | `#D92B2B`（深红） |
| `HIGH` | 明确破坏电气兼容或导致功能完全失效/长期可靠性损伤：如跨压域（`3.3V <-> 5V`）无电平转换直连、UART `TX-TX` 对撞、I2C 双端完全缺失上拉导致总线无法通信、关键 `RESET`/`EN` 悬空失控 | `#D92B2B`（深红） |
| `MEDIUM` | 存在边缘余量不足、总线噪声敏感、缺少建议端接/限流/上下拉偏置或单端潜在兼容性风险，但不至于立刻损坏器件 | `#D97706`（橙红） |
| `INFO` | 提示性信息或建议人工二次确认的良性差异（无明确故障证据时优先不报，勿用 `INFO` 凑数） | `#2563EB`（提示蓝） |

---

## 6. 防误报守则与盲审隔离铁律

### 6.1 防误报 6 条守则

1. **零臆测铁律**：严禁编造输入 JSON 中不存在的电阻、二极管、电平转换芯片或电压值。一切推断必须以输入文件中的 `net_name`、`connected_components`、`passive_components`、`pull_up_resistors`、`pull_down_resistors`、`series_paths`、`power_rails` 与 `supply_voltages_v` 为准。
2. **正常共地与同压电源轨豁免**：`GND <-> GND` 或同标称电压电源轨直连（如 `3V3 <-> 3V3`、`5V <-> 5V`），只要无不同电压冲突或电源对地短路，属于完全正常连接；**即使某一侧 `connected_components` 为空数组 `[]`（例如电源经接插件给子板局部负载或由外部供电），也严禁误报为“悬空”或“缺陷”**。
3. **串联限流 / 终端负载路径豁免**：若引脚通过无源器件形成明确合理的串联驱动链路——例如 `series_paths` 呈现 `R1(1kΩ) -> $1N18 -> LED1(...) -> GND`，或 `passive_components` 中 `role == "series"` 并正确终结到负载与地/电源——属于正常限流驱动电路，**严禁误报为缺上拉、悬空或信号冲突**。
4. **推挽信号豁免**：普通的推挽 GPIO、LED 驱动脚、UART `TX/RX`、SPI `SCK/MOSI/MISO/CS` 无需额外上拉电阻；**严禁对非开漏普通信号线套用 `bus_floating`（缺上拉）规则**。
5. **不捏造未提供属性**：若上下文未提供 IC 内部是否“5V tolerant”或内部弱上拉参数，不得凭空假设来放过明显的跨压域或外设漏上拉问题；反之，也不得在缺乏网表证据时强行判定为冲突。
6. **宁缺毋滥，允许零缺陷**：若所有引脚对经过核验均无确凿缺陷，必须诚实返回 `"findings": []`。

### 6.2 盲审上下文隔离铁律（仅多模型盲审模式适用）

凡在可选多模型复核中担任 **独立盲审（Claude / DeepSeek Harness）** 的会话，必须严格遵守：
- **只能读取** `<out_dir>/blind_input.json` 与本 `SKILL.md`。
- **严禁读取、搜索或引用** `<out_dir>/primary_input.json`、`<out_dir>/mate_result.json`、任何其他审委的 `review_*.json`、裁决 `report.*`、`cases/*/expected.json` 或原始 `.eprj3` 工程文件。
- 盲审报告的 `summary` 与 `evidence` 不得提及任何其他模型的意见或病例名称（`case_name`）。

---

## 7. 可直接复用的独立盲审触发指令模板（可选多模型复核用）

### 模板 A · Antigravity / Claude 独立空白会话盲审

```text
请以独立硬件互联盲审工程师身份执行 BoardLink 盲审（reviewer_id = "claude"）：
1. 仅读取仓库根目录 SKILL.md 与 <out_dir>/blind_input.json（严禁读取 primary_input.json、mate_result.json、review_*.json 或任何 expected.json）。
2. 严格遵循 SKILL.md 中的 ReviewerOutput JSON 契约、pin_pairs 格式规范与防误报守则，仅依据 blind_input.json 中的真实局部子电路证据独立审查所有 pin_pairs。
3. 将纯 JSON 结果保存至 <out_dir>/review_claude.json，并运行 SKILL.md 第 4.5 节的校验命令验证通过。
```

### 模板 B · DeepSeek Harness 跨平台独立盲审

```text
请以独立硬件互联盲审工程师身份执行 BoardLink 盲审（reviewer_id = "deepseek"）：
1. 仅读取仓库根目录 SKILL.md 与 <out_dir>/blind_input.json（严禁读取 primary_input.json、mate_result.json、review_*.json 或任何 expected.json）。
2. 严格遵循 SKILL.md 中的 ReviewerOutput JSON 契约、pin_pairs 格式规范与防误报守则，仅依据 blind_input.json 中的真实局部子电路证据独立审查所有 pin_pairs。
3. 将纯 JSON 结果保存至 `<out_dir>/review_deepseek.json`，并在已激活虚拟环境的仓库根目录运行以下命令验证通过：
   python -c "from boardlink.reviewers.schema import load_reviewer_output; out = load_reviewer_output('<out_dir>/review_deepseek.json'); print('OK:', out.reviewer_id, out.model, len(out.findings))"
```
