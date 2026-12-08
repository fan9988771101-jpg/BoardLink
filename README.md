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
- [ ] **M5 · `lceda-pro` CLI 工程标注写回与演示视频**：完成缺陷自动写回、修复复验闭环与全流程复现验证。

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
4. **确定性 2/3 多数决裁决**：`boardlink adjudicate --mate <out_dir>/mate_result.json --review <out_dir>/review_gemini.json --review <out_dir>/review_claude.json --review <out_dir>/review_deepseek.json --out-json <out_dir>/report.json --out-md <out_dir>/report.md`，输出投票矩阵并仅允许 `DETERMINISTIC` / `CONFIRMED`（`>=2/3`）进入 M5 写回。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

`#嘉立创EDA AI生态热身赛`
