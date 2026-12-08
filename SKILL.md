---
name: boardlink
description: >-
  BoardLink 多板互联防呆审查标准 Skill：基于确定性几何投影与局部子电路提取，
  驱动「双 Harness（Antigravity + DeepSeek Harness）× 三模型（Gemini + Claude + DeepSeek）」
  通过本地文件契约解耦完成跨 .eprj3 多板互联主审、独立盲审与 2/3 多数决裁决。
---

# BoardLink — 双 Harness × 三模型多板互联防呆审查 Skill

## 1. Skill 定位与架构原则

BoardLink 采用 **「双 Harness（Antigravity + DeepSeek Harness）× 三模型（Gemini + Claude + DeepSeek）」** 协同架构，所有跨模型协作均通过**本地文件契约**完全解耦执行，避免跨平台进程调度或外部 API 密钥强耦合：

- **几何与网表计算全部确定性完成**：严禁让大模型通过文本脑补 3D 翻面镜像、旋转角或 FPC 序列反转。物理 `Pin-to-Pin` 映射、Pitch/Pin 数校验、明确电源轨短路/碰撞均由确定性 Python 引擎（`boardlink prepare`）离线生成。
- **大模型聚焦跨板电气语义推理**：仅基于 `boardlink prepare` 提取的双端局部子电路上下文（直连 IC 引脚、供电域 `power_rails` / `supply_voltages_v`、上下拉 `pull_up_resistors` / `pull_down_resistors`、串联链路 `series_paths`）识别隐性跨压域直连、总线上拉缺失、开漏/推挽方向冲突等隐患。
- **独立盲审与严格上下文隔离**：主审与两位独立盲审通过物理分离的会话运行，严禁向盲审模型透传主审推理过程、确定性结论或真值基准文件。
- **确定性 2/3 多数决裁决**：通过 `boardlink adjudicate` 对齐各审委输出与确定性规则，杜绝单一模型幻觉直接污染工程写回。
- **自动降级通道说明**：仓库保留 `boardlink review` CLI 作为非交互式 API / DSH CLI 自动批跑降级通道，并非双 Harness 协同工作流的前置依赖。

---

## 2. 双 Harness × 三模型标准协同工作流

以目标工程配置文件 `<mating.json>` 和输出目录 `<out_dir>`（例如 `outputs/case3_m4b`）为例，按以下阶段顺序执行：

```mermaid
flowchart LR
    S0["Stage 0: boardlink prepare<br/>生成 mate_result / primary_input / blind_input"] --> S1
    S0 --> S2
    S0 --> S3
    S1["Stage 1: Antigravity / Gemini<br/>主审 primary_input.json → review_gemini.json"] --> S4
    S2["Stage 2: Antigravity / Claude<br/>全新空白会话盲审 blind_input.json → review_claude.json"] --> S4
    S3["Stage 3: DeepSeek Harness<br/>跨平台独立盲审 blind_input.json → review_deepseek.json"] --> S4
    S4["Stage 4: boardlink adjudicate<br/>确定性 2/3 多数决裁决 → report.json + report.md"] --> S5
    S5["Stage 5: boardlink writeback<br/>Copy-on-Write 副本写回 + format validate"]
```

### Stage 0 · 确定性打包（本地 CLI）

```powershell
boardlink prepare --mating <mating.json> --out-dir <out_dir>
```

产出 3 份核心文件契约：
1. `<out_dir>/mate_result.json`：完整物理映射表与确定性物理/电气预检结果（`findings`），供最终裁决与人工溯源。
2. `<out_dir>/primary_input.json`：包含 `mate_result`、`connections`（含每对引脚双端局部子电路上下文）、`deterministic_findings` 与 `output_schema`，专供 **Stage 1 主审**使用。
3. `<out_dir>/blind_input.json`：脱敏隔离审查包，已剥离 `case_name`、`mating_file`、`mate_result`、`deterministic_findings` 等标识与先验结论，仅保留 `connections` 局部子电路证据与 `output_schema`，专供 **Stage 2 / Stage 3 独立盲审**使用。

### Stage 1 · Antigravity / Gemini 主审（Primary Review）

- **运行环境**：Antigravity（Gemini 会话）
- **允许读取**：本 `SKILL.md` 与 `<out_dir>/primary_input.json`
- **禁止读取**：任何 `expected.json` 或历史基准答案文件
- **输出产物**：`<out_dir>/review_gemini.json`（`reviewer_id = "gemini"`），并运行 Schema 校验命令确认通过。

### Stage 2 · Antigravity / Claude 独立空白会话盲审（Blind Review #1）

- **运行环境**：Antigravity 中**全新开启的空白 Claude 会话**（严禁复用主审会话上下文）
- **允许读取**：本 `SKILL.md` 与 `<out_dir>/blind_input.json`
- **隔离红线（严禁读取）**：`primary_input.json`、`mate_result.json`、`review_gemini.json`、任何 `report.*`、`expected.json` 及病例目录原始工程
- **输出产物**：`<out_dir>/review_claude.json`（`reviewer_id = "claude"`），并运行 Schema 校验命令确认通过。

### Stage 3 · DeepSeek Harness 跨平台独立盲审（Blind Review #2）

- **运行环境**：独立的 **DeepSeek Harness** 会话（跨平台异构验证）
- **允许读取**：本 `SKILL.md` 与 `<out_dir>/blind_input.json`
- **隔离红线（严禁读取）**：`primary_input.json`、`mate_result.json`、`review_gemini.json`、`review_claude.json`、任何 `report.*`、`expected.json`
- **输出产物**：`<out_dir>/review_deepseek.json`（`reviewer_id = "deepseek"`），并运行 Schema 校验命令确认通过。
- *降级备注*：如需无人值守脚本批跑，可改用 `boardlink review --input <out_dir>/blind_input.json --out <out_dir>/review_deepseek.json`（需预先配置本地 DSH CLI 或环境变量中的 API Key）。

### Stage 4 · 确定性 2/3 多数决裁决（本地 CLI）

集齐主审与两份独立盲审 JSON 后执行确定性裁决（自适应 0..N 份审委输出，三模型场景下执行 2/3 多数决）：

```powershell
boardlink adjudicate `
  --mate <out_dir>/mate_result.json `
  --review <out_dir>/review_gemini.json `
  --review <out_dir>/review_claude.json `
  --review <out_dir>/review_deepseek.json `
  --out-json <out_dir>/report.json `
  --out-md <out_dir>/report.md
```

确定性裁决硬规则（对齐 `src/boardlink/adjudicator.py`）：
1. **规范键对齐**：所有规则与模型检出项均按 `(connection_id, canonical_pin_pairs, category)` 归一化归并；同一 `reviewer_id` 对同一规范键最多计 1 票，防止重复刷票。
2. **确定性规则至上**：凡确定性物理/电气规则命中的缺陷，裁决恒为 `DETERMINISTIC`（`allow_writeback = true`），大模型不可推翻。
3. **多数决确认（`>= 2` 票）**：无确定性命中但获得 `>= 2` 位独立审委一致检出的缺陷（如 `3/3` 或 `2/3`），裁决为 `CONFIRMED`（`allow_writeback = true`）。
4. **单模存疑降级（`1` 票）**：仅被 `1` 位审委检出（如 `1/3`、`1/2`、`1/1`），裁决降级为 `REVIEW_NEEDED`（保留于报告供人工复核，`allow_writeback = false`，严禁自动写回工程）。

### Stage 5 · CLI 工程标注写回与格式校验（`boardlink writeback`）

仅消费 `report.json` 中 `allow_writeback == true`（即 `DETERMINISTIC` 与 `CONFIRMED`）的缺陷条目，通过 `lceda-pro` CLI 将 `[BoardLink]` 结构化审查标注写回**副本 `.eprj3` 工程**的原理图，并在退出前对全部修改过的 `.esch2` 文件执行 `lceda-pro format validate` 校验：

```powershell
# 1. 写回前预演（推荐必选）：不启动 lceda-pro，生成写回清单 JSON 与 JS 脚本供人工预审
boardlink writeback `
  --report <out_dir>/report.json `
  --mating <mating.json> `
  --out-project outputs/writeback/<case>_annotated `
  --dry-run

# 2. 真实写回：Copy-on-Write 复制源工程至副本目录，调用 lceda-pro Source API 写回并完成格式校验
boardlink writeback `
  --report <out_dir>/report.json `
  --mating <mating.json> `
  --out-project outputs/writeback/<case>_annotated

# 3. 幂等重跑 / 单独清理旧 [BoardLink] 标注：
#    重跑同一 --out-project 或传入 --clean 会先清理已有 [BoardLink] 标注再写入新标注；
#    不传 --report 仅传 --clean 时，仅清理全部 [BoardLink] 旧标注
boardlink writeback `
  --mating <mating.json> `
  --out-project outputs/writeback/<case>_annotated `
  --clean
```

**写回前确认门禁（缺一不可）**：
1. **裁决门禁**：严格只写回 `verdict` 为 `DETERMINISTIC` 或 `CONFIRMED` 且 `allow_writeback != false` 的缺陷；任何 `REVIEW_NEEDED` 或 `REJECTED` 条目一律在门禁层拦截跳过（并在输出 JSON `gating.skipped_count` 记录跳过数量），严禁写回未达成共识的存疑项。
2. **Copy-on-Write 基准保护**：`--out-project` 严禁指向源工程目录或 `cases/` 基准目录；所有修改仅作用于复制出的工程副本，确保冻结基准工程零污染。
3. **预演确认与幂等防重叠**：正式写回前应先通过 `--dry-run` 核对 `gating`、`additions` 坐标与 `removals`；同一原理图重复执行写回时自动清理已有 `[BoardLink]` 文本图元，按接插件包围盒下方（或安全边界上方）固定行距 `20`（200 mil）垂直排列，避免叠字与遮挡器件主体。
4. **Windows 会话与落盘校验铁律**：写回后强制调用 `SCH_SourceDocument.waitForPersistReady({ projectId })` 等待落盘完成，仅关闭本次创建的 `origin: "cli"` 会话（`--destroy`），严禁关闭用户桌面会话（`origin: "user"`），并对每个修改的 `.esch2` 文件执行 `lceda-pro format validate` 确认 `ok: true`。

---

## 3. `ReviewerOutput` 严格 JSON 契约

所有主审与盲审文件（`review_gemini.json`、`review_claude.json`、`review_deepseek.json`）必须为 **UTF-8 纯 JSON 对象**，严格遵守 `src/boardlink/reviewers/schema.py` 定义的 `REVIEWER_OUTPUT_JSON_SCHEMA`：

### 3.1 顶层字段规范

| 字段 | 必填 | 类型 | 说明与约束 |
| --- | --- | --- | --- |
| `reviewer_id` | 是 | `string` (非空) | 固定审委标识：`"gemini"` / `"claude"` / `"deepseek"` |
| `model` | 是 | `string` (非空) | 实际执行审查的模型名称（如 `"Gemini (Antigravity)"`、`"Claude (Antigravity)"`、`"deepseek-chat"`） |
| `summary` | 否 | `string` | 简洁审查总结（覆盖已核查连接、正常项确认与检出缺陷概览） |
| `findings` | 是 | `array<object>` | 检出缺陷列表；确认无缺陷时必须显式输出空数组 `[]` |

### 3.2 `findings[*]` 单条缺陷字段规范

| 字段 | 必填 | 类型 | 说明与约束 |
| --- | --- | --- | --- |
| `id` | 否 | `string` | 建议按 `REV-<reviewer_id>-001` 顺序编号；缺省时校验器自动补齐 |
| `category` | 是 | `enum` | 仅限：`spatial_mirror` \| `power_conflict` \| `signal_level_dir` \| `bus_floating` \| `physical_mismatch` |
| `severity` | 是 | `enum` | 仅限：`CRITICAL` \| `HIGH` \| `MEDIUM` \| `INFO` |
| `connection_id` | 是 | `string` (非空) | 必须与输入包 `connections[*].connection_id` 完全一致 |
| `title` | 是 | `string` (非空) | 一句话准确概括问题本质（含网络名/问题类型） |
| `pin_pairs` | 是 | `array<string>` (非空) | 涉及的物理引脚对列表，至少 1 项，格式见第 3.3 节 |
| `evidence` | 是 | `string` (非空) | 必须引用真实位号、引脚号、网络名及上下文实证数组 |
| `recommendation` | 是 | `string` (非空) | 可落地的硬件修改建议 |

### 3.3 `pin_pairs` 规范化与合并粒度标准（投票对齐关键）

为确保三模型在不同 Harness 下输出的缺陷能被 `boardlink adjudicate` 精准对齐投票，**所有审委必须严格遵守以下写法**：

1. **统一端点格式**：每项必须写成 `"<BOARD_A_REF>.<PIN_A> <-> <BOARD_B_REF>.<PIN_B>"`（例如 `"H1.5 <-> H2.5"`）。**Board A 必须始终在 `<->` 左侧，Board B 必须始终在 `<->` 右侧**，不要把网络名混入端点或随意调换 A/B 左右顺序。
2. **单引脚独立缺陷**：仅影响单对引脚的缺陷（例如某个控制脚跨压域直连），`pin_pairs` 使用单元素数组，如 `["H1.5 <-> H2.5"]`。
3. **成组总线共享同一根因**：同一条总线（例如 I2C 的 `SDA` 与 `SCL`）共享**同一缺陷类别与根因**（如同时双端缺失上拉电阻，或同一总线同时跨压域直连）时，应合并为同一条 finding，并将各引脚对按引脚编号升序写入 `pin_pairs`，如 `["H1.3 <-> H2.3", "H1.4 <-> H2.4"]`。
4. **不同缺陷类别必须拆分**：若同一组引脚同时存在不同 `category` 的独立根因（例如一条 I2C 总线既缺失上拉电阻 `bus_floating`，又存在跨压域直连 `signal_level_dir`），必须拆分为两条独立的 finding，分别归类报告。

### 3.4 标准输出示例（通用脱敏结构）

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

### 3.5 一键 Schema 校验命令

每次生成或保存 `review_<id>.json` 后，**必须**在仓库根目录执行校验命令确认返回 `OK`：

```powershell
.\.venv\Scripts\python.exe -c "from boardlink.reviewers.schema import load_reviewer_output; out = load_reviewer_output('<out_dir>/review_<id>.json'); print('OK:', out.reviewer_id, out.model, len(out.findings))"
```

---

## 4. 缺陷分类标准与严重度分级

### 4.1 五大缺陷分类（`DefectCategory`）

| `category` 枚举值 | 中文维度 | 判定依据与必查字段 |
| --- | --- | --- |
| `spatial_mirror` | 空间镜像错位 | 双排针面对面翻面未镜像导致奇偶列互换，或 FPC 同/反向排线配错上下接座导致 `1 <-> N` 首尾反转；结合 `fpc_reversed`、`mode` 与两侧物理网络映射判定 |
| `power_conflict` | 电源轨碰撞 | 不同标称电压电源轨直连（如 `5V <-> 3V3`）、电源轨直连 `GND`、或 `AGND/DGND` 非预期混接；核查 `board_a_net` / `board_b_net` 与所连电源网络 |
| `signal_level_dir` | 信号方向与电平冲突 | ① 跨压域直连无电平转换：核查双端直连有源 IC（`component_kind == "ic"`）的 `power_rails` 与 `supply_voltages_v`（如 `3.3V` vs `5.0V` / `1.8V`），同时核查 `passive_components` 是否存在分压/限流/电平转换器件；② 信号方向对撞：`TX <-> TX`、`RX <-> RX`、输出推挽直连输出推挽、SPI 主从 `MOSI/MISO` 接反 |
| `bus_floating` | 总线规范与悬空隐患 | ① 开漏总线（如 I2C `SDA`/`SCL`、1-Wire、`INT`/`ALERT` 开漏线）双端 `pull_up_resistors` 均为空 `[]` 且无合理上拉链路；② 关键控制脚（`RESET`/`EN`/`BOOT`/`CLK`）在对端悬空（`NC` 或 `connected_components` 为空且无上下拉电阻） |
| `physical_mismatch` | 物理接口防呆缺失 | 配对接插件 `pitch_mm` 不一致、有效信号脚数不一致、`unmatched_a` / `unmatched_b` 非空、或 `max_displacement_mm` 超出焊盘对齐容差 |

### 4.2 严重度分级（`Severity`）

| `severity` | 判定标准 |
| --- | --- |
| `CRITICAL` | 上电即可能烧毁器件或导致系统永久损坏：如电源对地直接短路、高压轨与低压轨直接碰撞、镜像反接导致电源脚灌入信号脚或反极性供电 |
| `HIGH` | 明确破坏电气兼容或导致功能完全失效/长期可靠性损伤：如跨压域（`3.3V <-> 5V`）无电平转换直连、UART `TX-TX` 对撞、I2C 双端完全缺失上拉导致总线无法通信、关键 `RESET`/`EN` 悬空失控 |
| `MEDIUM` | 存在边缘余量不足、总线噪声敏感、缺少建议端接/限流/上下拉偏置或单端潜在兼容性风险，但不至于立刻损坏器件 |
| `INFO` | 提示性信息或建议人工二次确认的良性差异（无明确故障证据时优先不报，勿用 `INFO` 凑数） |

---

## 5. 防误报守则（Anti-False-Positive Rules）与盲审隔离铁律

### 5.1 防误报 6 条守则

1. **零臆测铁律**：严禁编造输入 JSON 中不存在的电阻、二极管、电平转换芯片或电压值。一切推断必须以输入文件中的 `net_name`、`connected_components`、`passive_components`、`pull_up_resistors`、`pull_down_resistors`、`series_paths`、`power_rails` 与 `supply_voltages_v` 为准。
2. **正常共地与同压电源轨豁免**：`GND <-> GND` 或同标称电压电源轨直连（如 `3V3 <-> 3V3`、`5V <-> 5V`），只要无不同电压冲突或电源对地短路，属于完全正常连接；**即使某一侧 `connected_components` 为空数组 `[]`（例如电源经接插件给子板局部负载或由外部供电），也严禁误报为“悬空”或“缺陷”**。
3. **串联限流 / 终端负载路径豁免**：若引脚通过无源器件形成明确合理的串联驱动链路——例如 `series_paths` 呈现 `R1(1kΩ) -> $1N18 -> LED1(...) -> GND`，或 `passive_components` 中 `role == "series"` 并正确终结到负载与地/电源——属于正常限流驱动电路，**严禁误报为缺上拉、悬空或信号冲突**。
4. **推挽信号豁免**：普通的推挽 GPIO、LED 驱动脚、UART `TX/RX`、SPI `SCK/MOSI/MISO/CS` 无需额外上拉电阻；**严禁对非开漏普通信号线套用 `bus_floating`（缺上拉）规则**。
5. **不重复捏造已有/未知属性**：若上下文未提供 IC 内部是否“5V tolerant”或内部弱上拉参数，不得凭空假设“可能内置上拉/可能耐压”来放过明显的跨压域或外设漏上拉问题；反之，也不得在缺乏网表证据时把正常信号强行判定为冲突。
6. **宁缺毋滥，允许零缺陷**：若所有引脚对经过核验均无确凿缺陷，必须诚实返回 `"findings": []`。

### 5.2 盲审上下文隔离铁律

凡担任 **独立盲审（Stage 2 Claude / Stage 3 DeepSeek Harness）** 的会话，必须严格遵守：
- **只能读取** `<out_dir>/blind_input.json` 与本 `SKILL.md`。
- **严禁读取、搜索或引用** `<out_dir>/primary_input.json`、`<out_dir>/mate_result.json`、任何其他审委的 `review_*.json`、裁决 `report.*`、`cases/*/expected.json` 或原始 `.eprj3` 工程文件。
- 盲审报告的 `summary` 与 `evidence` 不得提及任何其他模型的意见或病例名称（`case_name`）。

---

## 6. 可直接复用的独立盲审触发指令模板

### 模板 A · Antigravity / Claude 独立空白会话盲审

```text
请以独立硬件互联盲审工程师身份执行 BoardLink 盲审（reviewer_id = "claude"）：
1. 仅读取仓库根目录 SKILL.md 与 <out_dir>/blind_input.json（严禁读取 primary_input.json、mate_result.json、review_*.json 或任何 expected.json）。
2. 严格遵循 SKILL.md 中的 ReviewerOutput JSON 契约、pin_pairs 格式规范与防误报守则，仅依据 blind_input.json 中的真实局部子电路证据独立审查所有 pin_pairs。
3. 将纯 JSON 结果保存至 <out_dir>/review_claude.json，并运行 SKILL.md 第 3.5 节的校验命令验证通过。
```

### 模板 B · DeepSeek Harness 跨平台独立盲审

```text
请以独立硬件互联盲审工程师身份执行 BoardLink 盲审（reviewer_id = "deepseek"）：
1. 仅读取仓库根目录 SKILL.md 与 <out_dir>/blind_input.json（严禁读取 primary_input.json、mate_result.json、review_*.json 或任何 expected.json）。
2. 严格遵循 SKILL.md 中的 ReviewerOutput JSON 契约、pin_pairs 格式规范与防误报守则，仅依据 blind_input.json 中的真实局部子电路证据独立审查所有 pin_pairs。
3. 将纯 JSON 结果保存至 <out_dir>/review_deepseek.json，并运行以下命令验证通过：
   .\.venv\Scripts\python.exe -c "from boardlink.reviewers.schema import load_reviewer_output; out = load_reviewer_output('<out_dir>/review_deepseek.json'); print('OK:', out.reviewer_id, out.model, len(out.findings))"
```
