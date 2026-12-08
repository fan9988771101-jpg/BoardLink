# BoardLink — 多板互联防呆审查 Agent

> **参赛话题**：`#嘉立创EDA AI生态热身赛`  
> **参赛赛道**：AI Agent 赛道  
> **项目定位**：面向嘉立创 EDA 专业版（`.eprj3` + CLI）的**跨工程多板系统级互联防呆审查 Agent**

---

## 为什么需要 BoardLink？

传统 EDA 的 ERC 只能检查**单个工程内部**的电气连接。一旦进入模块化硬件开发（如 **核心板 + 扩展底板**、**主控板 + 采集/显示子板**、**FPC 排线板间互联**），单板工具就彻底失去了跨板视野，首板打样中最惨痛、最高频的翻车往往发生在“两块板扣在一起的那一刻”：

- **空间镜像错位**：2×N 双排针面对面扣合忘记做镜像，奇偶列整排互换；或 FPC 上/下接座配错同向/反向排线导致 Pin 1 与 Pin N 首尾反接。
- **电源轨碰撞**：A 板 `5V` 直连 B 板 `3.3V`，或镜像错位导致 `3.3V` 直连 `GND` 上电冒烟。
- **信号方向与电平冲突**：`UART_TX ↔ UART_TX` 直连、SPI 主从 `MOSI/MISO` 交叉错误、3.3V 与 5V/1.8V 跨压域直连无电平转换。
- **总线规范与悬空隐患**：跨板 I2C 两端均漏加上拉电阻；关键 `RESET` / `EN` / `CLK` 在对端悬空（NC）。
- **物理接口防呆缺失**：配对接插件 Pitch（如 `2.54mm` vs `2.0mm`）不一致、Pin 数不匹配。

---

## 核心技术架构：确定性几何解析 + 多模型独立盲审 + CLI 工程写回

大模型直接靠文本做“三维空间镜像想象”极易产生幻觉。BoardLink 将**几何与拓扑计算**彻底收敛为确定性 Python 代码，把大模型的优势聚焦于**跨板电气语义推理与异构交叉复核**：

```mermaid
flowchart TD
    IN["Board_A.eprj3 + Board_B.eprj3 + interconnect.yaml"] --> P1
    P1["1. 确定性解析与几何投影层 (Python)<br/>解析 .esch2/.epcb2 网表、局部子电路、封装层别与焊盘坐标<br/>刚体变换 / FPC 置换生成唯一 Pin-to-Pin 映射表"] --> P2
    P2["2. 确定性预检层 (Rules)<br/>Pitch/Pin 数校验 + 明确电源轨/地碰撞检测"] --> P3
    P2 --> P4
    P3["3. 主控语义初审 Agent<br/>(Google Gemini / Antigravity 或任意配置模型)<br/>结合两端芯片引脚语义与外围器件分析隐性电气风险"] --> P5
    P4["4. 独立盲审校验引擎<br/>(DeepSeek / DSH 等异构模型，上下文完全隔离)<br/>不看主审推理，仅凭映射表与局部网表独立复核"] --> P5
    P5["5. 证据裁决与落盘层<br/>共识项 CONFIRMED / 分歧项二次举证复核<br/>输出 Markdown 体检报告 + 调用 lceda-pro CLI 写回工程标注"]
```

---

## 核心审查矩阵（5 大维度）

| 审查维度 | 典型翻车场景 | 校验机制 |
| --- | --- | --- |
| **1. 空间镜像错位** | 2×N 双排针面对面直插奇偶反；FPC 上接座配同向排线导致首尾反接 | 提取 PCB 贴装层（Top/Bottom）、旋转角与焊盘绝对坐标，执行确定性 3D 刚体投影或 FPC 序列置换 |
| **2. 电源轨碰撞** | 5V 直连 3.3V、电源直连 GND、AGND/DGND 误接 | 跨板合并供电网络并校验电压标称域一致性 |
| **3. 信号方向与电平冲突** | UART TX-TX 直连、SPI 主从交叉错误、5V 与 3.3V 无电平转换直连 | 结合两端芯片引脚语义、方向属性与供电域做兼容审查 |
| **4. 总线规范与悬空** | 跨板 I2C 双端均漏上拉电阻；RESET/EN/CLK 对端 NC | 合并双板接插件外围局部子电路（上下拉/串联器件）核验总线闭环 |
| **5. 物理接口防呆** | 配对 Pitch 不一致（2.54mm vs 2.0mm）、Pin 数不匹配 | 核对两板接插件物理焊盘间距与引脚总数 |

---

## 仓库结构

```text
BoardLink/
├── README.md                        # 项目说明与快速上手
├── SKILL.md                         # 正式 Agent Skill 规范（双 Harness × 三模型协同工作流与审查契约）
├── pyproject.toml                   # Python 包与 CLI 入口配置
├── docs/
│   ├── PROPOSAL.md                  # 赛事立项方案归档
│   ├── ACCEPTANCE.md                # 目标验收表（案例指标与多厂商评测矩阵）
│   └── ARCHITECTURE.md              # 详细架构、几何变换模型与盲审 JSON 契约
├── src/boardlink/
│   ├── cli.py                       # 命令行入口 (boardlink)
│   ├── models.py                    # 核心数据结构与 Schema 定义
│   ├── parser/                      # .eprj3 (.esch2/.epcb2) 确定性解析器
│   ├── geometry/                    # 3D 刚体对插与 FPC 映射计算引擎
│   ├── rules/                       # 确定性电气与物理防呆规则
│   ├── reviewers/                   # 多厂商主审 + 隔离盲审 + 证据裁决器
│   └── eda_cli/                     # 嘉立创 EDA CLI (lceda-pro) 写回标注桥接
├── skills/boardlink-audit/
│   └── SKILL.md                     # Skill 兼容入口索引（指向根目录 SKILL.md）
├── cases/                           # 真实双板 .eprj3 测试案例
└── tests/                           # 单元测试与回归测试
```

---

## 当前开发进度（Milestone）

- [x] **M0 · 项目立项与仓库初始化**：完成立项方案、目标验收表、架构与数据契约设计、CLI 与 Skill 基础骨架。
- [x] **M1 · `.eprj3` 实测解剖与确定性解析层**：基于 `lceda-pro v4.1.126` 权威 `doc format` 实测校准 `.esch2`/`.epcb2` 记录流与墓碑回放，实现 `boardlink.parser` 与 `boardlink inspect` 命令，并在真实 `.eprj3` 工程上实测通过。
- [x] **M2 · 刚体几何投影与 FPC 映射引擎**：实现板对板直插与 FPC 排线的 100% 确定性 Pin-to-Pin 映射及单元测试。
- [x] **M3 · 3 组真实双板 `.eprj3` 测试案例与单工程多板解析**：补齐单工程多板抽取与面对面异层刚体校准，归档 Case 1 ~ Case 3 真实 `.eprj3` 工程，冻结 `mating.json`/`expected.json` 基准并完成端到端回归测试。
- [x] **M4 · 主审 + 独立盲审引擎与多模型兼容评测**：完成局部子电路提取、隔离盲审打包（`boardlink prepare`）、多模型投票裁决器（`boardlink adjudicate`）、自动盲审适配器（`boardlink review`）与正式 `SKILL.md`；在 Case 3 上完成双 Harness（Antigravity + DeepSeek Harness）× 三模型（Gemini + Claude + DeepSeek）实盘盲审与 3/3 多数决归档（`cases/case3_mixed_signal/sample_audit_report.md`）。
- [x] **M5 · `lceda-pro` CLI 工程标注写回与闭环校验**：封装 `boardlink.eda_cli` 桥接层与 `boardlink writeback` 写回引擎（裁决门禁、Copy-on-Write 副本保护、幂等清理、`--dry-run` 预演、`waitForPersistReady` 落盘屏障与 `format validate` 校验）；在真实 `lceda-pro v4.1.126` 环境下完成 Case 3 与 Case 1 副本写回、网表复验与幂等重跑闭环验收。

---

## 本地环境准备（开发中）

```bash
# 1. 克隆仓库
git clone https://github.com/fan9988771101-jpg/BoardLink.git
cd BoardLink

# 2. 创建虚拟环境并安装开发版
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# 3. 检查环境状态
boardlink doctor
pytest
```

> 详细验收标准与案例预期结果请查看 [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)；技术实现与盲审协议设计请查看 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)；完整跨平台协同操作指南请查看 [SKILL.md](SKILL.md)。

---

## 双 Harness × 三模型协同审查（Agent Skill 入口）

BoardLink 采用 **「双 Harness（Antigravity + DeepSeek Harness）× 三模型（Gemini + Claude + DeepSeek）」** 协同审查流程，通过本地文件契约完全解耦，完整规范与触发模板见根目录 [SKILL.md](SKILL.md)：

1. **生成标准审查包**：`boardlink prepare --mating <mating.json> --out-dir <out_dir>` 产出 `mate_result.json`、`primary_input.json` 与脱敏隔离的 `blind_input.json`。
2. **主审（Antigravity / Gemini）**：读取 `SKILL.md` 与 `primary_input.json`，输出并校验 `review_gemini.json`。
3. **双端独立盲审（严格隔离）**：
   - 在 **Antigravity 空白 Claude 会话** 仅读取 `SKILL.md` 与 `blind_input.json`，输出 `review_claude.json`；
   - 在 **DeepSeek Harness** 独立会话仅读取 `SKILL.md` 与 `blind_input.json`，输出 `review_deepseek.json`（保留 `boardlink review` 作为 API/CLI 自动降级通道）。
4. **确定性 2/3 多数决裁决**：`boardlink adjudicate --mate <out_dir>/mate_result.json --review <out_dir>/review_gemini.json --review <out_dir>/review_claude.json --review <out_dir>/review_deepseek.json --out-json <out_dir>/report.json --out-md <out_dir>/report.md`，输出投票矩阵并仅允许 `DETERMINISTIC` / `CONFIRMED`（`>=2/3`）进入写回。
5. **Copy-on-Write 原理图标注写回与格式校验**：先执行 `boardlink writeback --report <out_dir>/report.json --mating <mating.json> --out-project outputs/writeback/<case>_annotated --dry-run` 预审，再去除 `--dry-run` 调用 `lceda-pro` CLI 将 `[BoardLink]` 标注写回副本 `.esch2` 并自动通过 `format validate` 校验（重复执行或传入 `--clean` 自动幂等去重）。

---

## 5 分钟端到端完整复现指南

以下以真实案例 **Case 3（3.3V STM32 主控板 + 5V PCF8574 外设板）** 与 **Case 1（2×5 双排针面对面未镜像）** 为例，展示从解析、盲审、裁决到 `lceda-pro` 真实写回的完整命令序列（Windows PowerShell）：

```powershell
# 1. 环境与 EDA CLI 连通性自检（需本机安装嘉立创 EDA 专业版 v4.1.70+ 并配置 PATH）
boardlink doctor
pytest -v

# 2. 确定性几何投影 + 局部子电路提取 + 隔离审查包生成
boardlink prepare `
  --mating cases/case3_mixed_signal/mating.json `
  --out-dir outputs/case3_m4b

# 3. 执行主审与独立盲审（遵循 SKILL.md 模板；或使用自动降级通道 boardlink review）
#    产物：outputs/case3_m4b/review_gemini.json, review_claude.json, review_deepseek.json

# 4. 确定性 2/3 多数决裁决
boardlink adjudicate `
  --mate outputs/case3_m4b/mate_result.json `
  --review outputs/case3_m4b/review_gemini.json `
  --review outputs/case3_m4b/review_claude.json `
  --review outputs/case3_m4b/review_deepseek.json `
  --out-json outputs/case3_m4b/audit_report.json `
  --out-md outputs/case3_m4b/audit_report.md

# 5. 写回前无头预演（--dry-run 不修改任何工程、不启动 lceda-pro）
boardlink writeback `
  --report outputs/case3_m4b/audit_report.json `
  --mating cases/case3_mixed_signal/mating.json `
  --out-project outputs/writeback/case3_annotated `
  --dry-run

# 6. 真实调用 lceda-pro 将 CONFIRMED 标注写回 Copy-on-Write 副本并自动 format validate
boardlink writeback `
  --report outputs/case3_m4b/audit_report.json `
  --mating cases/case3_mixed_signal/mating.json `
  --out-project outputs/writeback/case3_annotated

# 7. 验证写回后副本仍可正常解析，且重复写回（--clean）幂等无叠字
boardlink dump outputs/writeback/case3_annotated --board Board1
boardlink writeback `
  --report outputs/case3_m4b/audit_report.json `
  --mating cases/case3_mixed_signal/mating.json `
  --out-project outputs/writeback/case3_annotated `
  --clean
```

---

## Case 1 ~ Case 4 实测数据总表

| 案例 | 物理接口与对接场景 | 确定性预检 (`prepare` / `mate`) | 语义盲审与裁决 (`adjudicate`) | CLI 真实写回与校验 (`writeback` + `format validate`) |
| --- | --- | --- | --- | --- |
| **Case 1** (`case1_b2b_mirror`) | 2×5 双排针面对面扣合未镜像（`CASE1_1.H1` Bottom ↔ `CASE1_2.H1` Top） | 10 对映射全部对齐，确定性检出 `2` 条 `3V3 ↔ GND` 短路（`CRITICAL`） | 2 条 `DETERMINISTIC`（`allow_writeback = true`） | 副本 `outputs/writeback/case1_annotated` 实测写回 `4` 条 `[BoardLink]`（`Schematic1` 2 条 + `Schematic2` 2 条），`format validate` 全 `ok: true`，重跑 `--clean` 幂等清理 4→4，`dump`/`mate` 网表无损 |
| **Case 2** (`case2_fpc_reverse`) | 10Pin 0.5mm FPC 双上接座 + 同向排线 + 2P 机械耳（`Board1.FPC1` ↔ `Board2.FPC1`） | 过滤 2P 机械耳（`signal_pin_count=10`），识别 `fpc_reversed=true` 与 `4` 条电源短路 | 4 条 `DETERMINISTIC`（`CRITICAL`） | 回归测试全量覆盖确定性投影与规则检出（`tests/test_cases.py`） |
| **Case 3** (`case3_mixed_signal`) | 3.3V STM32 主控板 + 5V PCF8574 外设板 1×6 同向直插（`Board1.H1` ↔ `Board2.H2`） | 6 对映射，`0` 条确定性缺陷（正常引脚 `GND`、`3V3`、`LED_DRV` 零误报） | 双 Harness × 三模型（Gemini + Claude + DeepSeek）`3/3` 全票共识检出 `3` 条 `CONFIRMED`（I2C 缺上拉 + I2C 跨压域 + `CTRL_SIG` 跨压域），0 误报 | 副本 `outputs/writeback/case3_annotated` 实测写回 `6` 条 `[BoardLink]`（`H1` 3 条 + `H2` 3 条），`waitForPersistReady` 落盘耗时 `559ms`，`format validate` 全 `ok: true`，重跑 `--clean` 幂等清理 6→6，`dump`/`mate` 网表无损 |
| **Case 4** (边界与异常防呆) | Pitch 不一致（2.54mm vs 2.0mm / 2.50mm）、Pin 数不匹配、缺失 `PAD_NET` | 确定性物理防呆规则在 LLM 调用前精准 Fail-Fast 阻断 | — | `tests/test_geometry.py`、`tests/test_rules.py` 与 `tests/test_writeback.py` 门禁全绿覆盖 |

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

`#嘉立创EDA AI生态热身赛`
