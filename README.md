# BoardLink — 多板互联防呆审查 Agent Skill

> **参赛话题**：`#嘉立创EDA AI生态热身赛`  
> **参赛赛道**：AI Agent 赛道  
> **项目定位**：面向嘉立创 EDA 专业版（`.eprj3` + CLI）的**跨工程多板系统级互联防呆审查 Agent Skill**

---

## 演示视频

> 2 分半钟完整演示：Case 3 零配置自动配对 → 三模型零误报审查 → 桌面窗口实时深红批注写回 → 一句话一键无痕清理

https://github.com/user-attachments/assets/85250120-6add-4cf6-b107-5cd660a02cba

---

## 实拍效果：原地深红批注写回前后对比（Case 3 实录）

> 复用桌面已打开的嘉立创 EDA 专业版实时窗口原地写回，深红高亮（`#D92B2B`）自动排布于电路下方留白区、零压线、不修改原网表；改图完成后支持 `--clean` 一键无痕销项。

| `Schematic2`（外设板）写回前 | `Schematic2`（外设板）红字写回后 |
| :---: | :---: |
| ![Schematic2 写回前](docs/evidence/case3_mixed_signal/sch2_before.png) | ![Schematic2 红字写回后](docs/evidence/case3_mixed_signal/sch2_after_red_annotations.png) |

**`Schematic1`（STM32 主控板）跨板同步红字写回实拍：**

![Schematic1 跨板同步红字写回](docs/evidence/case3_mixed_signal/sch1_after_red_annotations.png)

---

## 为什么需要 BoardLink？

传统 EDA 的 ERC 只能检查**单个工程内部**的电气连接。一旦进入模块化硬件开发（如 **核心板 + 扩展底板**、**主控板 + 采集/显示子板**、**FPC 排线板间互联**），单板工具就彻底失去了跨板视野，首板打样中最惨痛、最高频的翻车往往发生在“两块板扣在一起的那一刻”：

- **空间镜像错位**：2×N 双排针面对面扣合忘记做镜像，奇偶列整排互换；或 FPC 上/下接座配错同向/反向排线导致 Pin 1 与 Pin N 首尾反接。
- **电源轨碰撞**：A 板 `5V` 直连 B 板 `3.3V`，或镜像错位导致 `3.3V` 直连 `GND` 上电冒烟。
- **信号方向与电平冲突**：`UART_TX ↔ UART_TX` 直连、SPI 主从 `MOSI/MISO` 交叉错误、3.3V 与 5V/1.8V 跨压域直连无电平转换。
- **总线规范与悬空隐患**：跨板 I2C 两端均漏加上拉电阻；关键 `RESET` / `EN` / `CLK` 在对端悬空（NC）。
- **物理接口防呆缺失**：配对接插件 Pitch（如 `2.54mm` vs `2.0mm`）不一致、Pin 数不匹配。

---

## 核心技术架构：确定性几何自动配对 + 语义审查 + 原地红字写回

大模型直接靠文本做“三维空间镜像想象”极易产生幻觉。BoardLink 将**接插件配对发现、几何投影与网表拓扑提取**彻底收敛为确定性 Python 引擎，让宿主 Agent Skill 聚焦于**跨板电气语义推理与闭环工程标注**：

```mermaid
flowchart TD
    IN["单个多板 .eprj3 工程（或 --mating 配置）"] --> P1
    P1["Step 1 · 自动配对与确定性打包 (boardlink prepare --project)<br/>自动识别 B2B/FPC 接插件、推断对齐参数并提取双端局部子电路<br/>执行 Pitch/Pin数/电源碰撞确定性预检"] --> P2
    P2["Step 2 · 宿主模型语义审查与裁决 (boardlink adjudicate)<br/>单模型日常默认：直接裁决 CONFIRMED 并记录模型名<br/>（可选高危复核：双 Harness × 三模型盲审 ≥2 票多数决）"] --> P3
    P3["Step 3 · 原地红字批注写回与一键销项 (boardlink writeback)<br/>优先复用桌面 origin:user 实时窗口，红/橙字排布于电路下方留白区防压线<br/>改图完成后 --clean 一键无痕清除 [BoardLink]"]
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
├── SKILL.md                         # 正式 Agent Skill 规范（3 步极简主流程 + 可选三模型复核契约）
├── pyproject.toml                   # Python 包与 CLI 入口配置
├── docs/
│   ├── PROPOSAL.md                  # 赛事立项方案归档
│   ├── ACCEPTANCE.md                # 目标验收表（案例指标与多厂商评测矩阵）
│   ├── ARCHITECTURE.md              # 详细架构、几何变换模型与盲审 JSON 契约
│   └── evidence/                    # 脱敏固化的实机运行日志、报告与 format validate 证据
├── src/boardlink/
│   ├── cli.py                       # 命令行入口 (boardlink)
│   ├── models.py                    # 核心数据结构与 Schema 定义
│   ├── adjudicator.py               # 单模型默认直通 + 多模型投票裁决器
│   ├── parser/                      # .eprj3 (.esch2/.epcb2) 确定性解析器
│   ├── geometry/                    # 自动配对发现 (discover.py)、3D 刚体对插与 FPC 映射引擎
│   ├── rules/                       # 确定性电气与物理防呆规则
│   ├── reviewers/                   # 审查输出 Schema 校验与可选盲审适配器
│   └── eda_cli/                     # 嘉立创 EDA CLI (lceda-pro) 原地/副本红字写回引擎
├── skills/boardlink-audit/
│   └── SKILL.md                     # Skill 兼容入口索引（指向根目录 SKILL.md）
├── cases/                           # 真实双板 .eprj3 测试案例（受保护冻结基准目录）
└── tests/                           # 单元测试与回归测试
```

---

## 当前开发进度（Milestone）

- [x] **M0 · 项目立项与仓库初始化**：完成立项方案、目标验收表、架构与数据契约设计、CLI 与 Skill 基础骨架。
- [x] **M1 · `.eprj3` 实测解剖与确定性解析层**：基于 `lceda-pro v4.1.126` 权威 `doc format` 实测校准 `.esch2`/`.epcb2` 记录流与墓碑回放，实现 `boardlink.parser` 与 `boardlink inspect` 命令，并在真实 `.eprj3` 工程上实测通过。
- [x] **M2 · 刚体几何投影与 FPC 映射引擎**：实现板对板直插与 FPC 排线的 100% 确定性 Pin-to-Pin 映射及单元测试。
- [x] **M3 · 3 组真实双板 `.eprj3` 测试案例与单工程多板解析**：补齐单工程多板抽取与面对面异层刚体校准，归档 Case 1 ~ Case 3 真实 `.eprj3` 工程，冻结 `mating.json`/`expected.json` 基准并完成端到端回归测试。
- [x] **M4 · 主审 + 独立盲审引擎与多模型兼容评测**：完成局部子电路提取、隔离盲审打包（`boardlink prepare`）、自适应裁决器（`boardlink adjudicate`）、自动盲审适配器（`boardlink review`）与正式 `SKILL.md`；在 Case 3 上完成双 Harness × 三模型实盘盲审与 3/3 多数决归档（`cases/case3_mixed_signal/sample_audit_report.md`）。
- [x] **M5 · `lceda-pro` CLI 工程标注写回与 Agent Skill 零配置打磨**：封装 `boardlink.eda_cli` 桥接层与 `boardlink writeback` 写回引擎；新增免 `mating.json` 自动接插件配对（`--project`）、单模型默认直通裁决、默认原地写回（`cases/` 基准护栏阻断）、桌面 `origin: "user"` 实时会话复用探测、深红/橙红高亮与整张电路下方留白防压线排版，并在真实 `lceda-pro v4.1.126` 环境下完成全链路闭环验收。

---

## 本地环境准备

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
pytest -v
```

> 详细验收标准与案例预期结果请查看 [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)；技术实现与盲审协议设计请查看 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)；完整 Skill 规范请查看 [SKILL.md](SKILL.md)。

---

## 极简 3 步日常工作流（Agent Skill 主流程）

完整规范见根目录 [SKILL.md](SKILL.md)：

1. **Step 1 · 自动配对与打包（免手写 `mating.json`）**：
   ```powershell
   boardlink prepare --project <path.eprj3> --out-dir <out_dir>
   ```
   自动识别单工程多板接插件并生成 `mate_result.json`、`primary_input.json` 与 `blind_input.json`（若存在多组候选歧义会在 `ambiguities` 清晰提示供询问用户或通过 `--mating` 覆盖）。
2. **Step 2 · 当前宿主模型语义审查与裁决**：
   宿主模型读取 `SKILL.md` 与 `<out_dir>/primary_input.json` 输出 `review_primary.json` 后执行：
   ```powershell
   boardlink adjudicate `
     --mate <out_dir>/mate_result.json `
     --review <out_dir>/review_primary.json `
     --out-json <out_dir>/report.json `
     --out-md <out_dir>/report.md
   ```
   单模型模式下，语义缺陷直接裁决为 `CONFIRMED`（`allow_writeback = true`）并在报告中注明审委模型名。
3. **Step 3 · 默认原地红字批注写回与改图后一键销项**：
   ```powershell
   # 默认原地写回原工程（优先复用桌面已打开的 origin:"user" 实时窗口，绝不关闭用户窗口）
   boardlink writeback --report <out_dir>/report.json --project <path.eprj3>

   # 改图完成后一键无痕清除全部 [BoardLink] 批注
   boardlink writeback --project <path.eprj3> --clean
   ```
   `CRITICAL`/`HIGH` 批注设为深红（`#D92B2B`），`MEDIUM` 设为橙红（`#D97706`），自动排布在整张原理图电路主体下方留白区；对仓库冻结基准目录 `cases/` 严禁原地写回，基准复现需传入 `--out-project`。

### 可选进阶模式：高危板卡复核与跨模型基准评测（双 Harness × 三模型盲审）

当需要高危板卡交叉复核或多模型盲审防幻觉基准对比时，可在独立会话中产出 `review_gemini.json`、`review_claude.json`、`review_deepseek.json` 并同时传入 `boardlink adjudicate`（自动切换至 `>= 2` 票 `CONFIRMED`、单票降级 `REVIEW_NEEDED` 禁止写回的多数决模式）。

---

## 跨模型与跨宿主兼容性

BoardLink 采用**“确定性本地引擎 + 标准化 `SKILL.md` 规范”**的解耦架构：底层 `.eprj3`/`.esch2`/`.epcb2` 解析、自动配对、3D 几何投影、局部子电路提取及 `lceda-pro` 原地写回均由本地 Python 工具链确定性完成，不绑定任何单一厂商 SDK。大模型仅需读取 `SKILL.md`、调用 3 条标准 CLI 命令并基于结构化局部拓扑进行语义推理。

### 1. 大模型适配范围

| 模型梯队 | 代表模型 | 兼容状态 | 说明 |
| :--- | :--- | :--- | :--- |
| **主流旗舰模型（推荐）** | Gemini Pro、Claude、DeepSeek（V3/R1）、GPT-4o / o3 | **完整支持（实测零误报）** | 已通过 Gemini / Claude / DeepSeek 跨模型基准盲审，稳定命中跨压域与总线漏上拉且零误报 |
| **轻量 / 本地开源模型** | 各家 Flash / Mini 版本、本地 32B~70B 模型 | **基本可用** | 局部拓扑切片大幅降低了推理难度，偶发 JSON 字段格式抖动 |
| **极小模型（< 8B）** | 7B/8B 以下本地模型、无工具调用模型 | **不推荐** | 多步 CLI 调用与格式遵循稳定性不足 |

### 2. Agent 宿主（Harness）支持

* **开箱即用**：仓库同时提供根目录 `SKILL.md` 与标准路径 `skills/boardlink-audit/SKILL.md`，原生兼容 **Antigravity（反重力）、DeepSeek Harness（DSH）、Claude Code、Cursor、Windsurf、Cline / OpenCode** 等支持“本地文件读取 + 终端命令执行”的 Agent 宿主。
* **运行前提**：需运行在已安装 **嘉立创 EDA 专业版（`lceda-pro`）** 与 **Python 3.10+** 的本地环境中。纯网页版对话窗口因无法访问本地文件系统与 EDA 客户端，不支持直接运行完整闭环（仅可手动粘贴 `primary_input.json` 进行纯文本语义审查）。

---

## Case 1 ~ Case 4 实测数据总表与固化证据

| 案例 | 物理接口与对接场景 | 免配置自动配对 (`--project`) 与预检 | 语义审查与裁决 (`adjudicate`) | CLI 真实副本写回与校验 (`writeback --out-project` + `format validate` + `--clean`) |
| --- | --- | --- | --- | --- |
| **Case 1** (`case1_b2b_mirror`) | 2×5 双排针面对面扣合未镜像（`CASE1_1.H1` Bottom ↔ `CASE1_2.H1` Top） | 自动推断 `b2b_face_to_face` (`180°`)，10 对映射全部对齐，确定性检出 `2` 条 `3V3 ↔ GND` 短路（`CRITICAL`） | 2 条 `DETERMINISTIC` + 2 条 `CONFIRMED`（奇偶列互换 + 跨总线错位），见 [report.md](docs/evidence/case1_b2b_mirror/report.md) | 副本写回 `8` 条 `#D92B2B` 深红批注（双板各 4 条），`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 `8→0`，见 [writeback_and_validate.json](docs/evidence/case1_b2b_mirror/writeback_and_validate.json) |
| **Case 2** (`case2_fpc_reverse`) | 10Pin 0.5mm FPC 双上接座 + 同向排线 + 2P 机械耳（`Board1.FPC1` ↔ `Board2.FPC1`） | 自动识别 `fpc`（`top_contact + same_side`），过滤 2P 机械耳，识别 `fpc_reversed=true` 与 `4` 条电源短路 | 4 条 `DETERMINISTIC` + 1 条 `CONFIRMED`（10Pin 全序首尾反转），见 [report.md](docs/evidence/case2_fpc_reverse/report.md) | 副本写回 `10` 条 `#D92B2B` 深红批注（双板各 5 条），`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 `10→0`，见 [writeback_and_validate.json](docs/evidence/case2_fpc_reverse/writeback_and_validate.json) |
| **Case 3** (`case3_mixed_signal`) | 3.3V STM32 主控板 + 5V PCF8574 外设板 1×6 同向直插（`Board1.H1` ↔ `Board2.H2`） | 自动跳过 2P 电源端子 `H1` 并配对 `H1 ↔ H2`（`b2b_same_orientation` `0°`），6 对映射，`0` 误报 | 三模型 3/3 共识检出 `3` 条 `CONFIRMED`（I2C 缺上拉 + I2C 跨压域 + `CTRL_SIG` 跨压域），0 误报，见 [report.md](docs/evidence/case3_mixed_signal/report.md) | 副本写回 `6` 条 `#D92B2B` 深红批注（`Schematic1` y=`238.5..198.5`，`Schematic2` y=`420..380` 零压线），`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 `6→0`，见 [writeback_and_validate.json](docs/evidence/case3_mixed_signal/writeback_and_validate.json) |
| **Case 4** (边界与异常防呆) | Pitch 不一致（2.54mm vs 2.0mm / 2.50mm）、Pin 数不匹配、候选歧义、`cases/` 原地写回护栏 | 确定性物理防呆规则与歧义提示在 LLM 调用前精准 Fail-Fast 阻断 | — | `tests/test_discover.py`、`tests/test_geometry.py`、`tests/test_rules.py` 与 `tests/test_writeback.py` 全绿覆盖（52/52），见 [pytest_and_doctor.txt](docs/evidence/pytest_and_doctor.txt) |

### 3 组标准案例一键复现命令

> 说明：`cases/` 为仓库冻结基准目录，`boardlink writeback` 会主动阻断原地写回，基准复现请务必传入 `--out-project`；`lceda-pro format validate` 校验对象为 BoardLink 写回修改的原理图 `.esch2` 文件。

```powershell
# Case 1（2×5 双排针面对面未镜像）
boardlink prepare --project cases/case1_b2b_mirror/project/核心板与扩展板.eprj3 --out-dir outputs/repro/case1
# 若仅验证确定性规则可直接裁决（亦可附带宿主模型 review_primary.json）：
boardlink adjudicate --mate outputs/repro/case1/mate_result.json --out-json outputs/repro/case1/report.json --out-md outputs/repro/case1/report.md
boardlink writeback --report outputs/repro/case1/report.json --project cases/case1_b2b_mirror/project/核心板与扩展板.eprj3 --out-project outputs/repro/case1_annotated
lceda-pro format validate --file outputs/repro/case1_annotated/sch/Schematic1/P1.esch2
boardlink writeback --project outputs/repro/case1_annotated --clean

# Case 2（10Pin FPC 双上接座 + 同向排线反转）
boardlink prepare --project cases/case2_fpc_reverse/project/case2.eprj3 --out-dir outputs/repro/case2
boardlink adjudicate --mate outputs/repro/case2/mate_result.json --out-json outputs/repro/case2/report.json --out-md outputs/repro/case2/report.md
boardlink writeback --report outputs/repro/case2/report.json --project cases/case2_fpc_reverse/project/case2.eprj3 --out-project outputs/repro/case2_annotated
lceda-pro format validate --file outputs/repro/case2_annotated/sch/Schematic1/P1.esch2
boardlink writeback --project outputs/repro/case2_annotated --clean

# Case 3（3.3V STM32 + 5V PCF8574 混合信号 + 零误报基准，含完整主流程语义审查）
boardlink prepare --project cases/case3_mixed_signal/project/case3.eprj3 --out-dir outputs/repro/case3
# 由宿主模型读取 SKILL.md 与 outputs/repro/case3/primary_input.json 生成 outputs/repro/case3/review_primary.json 后执行：
boardlink adjudicate --mate outputs/repro/case3/mate_result.json --review outputs/repro/case3/review_primary.json --out-json outputs/repro/case3/report.json --out-md outputs/repro/case3/report.md
boardlink writeback --report outputs/repro/case3/report.json --project cases/case3_mixed_signal/project/case3.eprj3 --out-project outputs/repro/case3_annotated
lceda-pro format validate --file outputs/repro/case3_annotated/sch/Schematic1/P1.esch2
boardlink writeback --project outputs/repro/case3_annotated --clean
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

`#嘉立创EDA AI生态热身赛`
