# BoardLink 标准测试案例集（`cases/`）

本目录存放用于验证与复现 BoardLink 多板互联防呆审查能力的真实 `.eprj3` 测试案例工程、对接配置文件（`mating.json`）与冻结预期基准（`expected.json`）。3 组真实双板工程均已完成归档并冻结 M3 确定性基准。

---

## 一、 核心案例总览

| 目录 | 物理场景 | 对接配置 | 确定性规则预期 (`deterministic_expected`) | LLM 语义预期 (`llm_semantic_expected`) |
| --- | --- | --- | --- | --- |
| `case1_b2b_mirror/` | 核心板 + 扩展底板（2×5 双排针面对面未镜像） | `b2b_face_to_face` (`CASE1_1.H1` ↔ `CASE1_2.H1`, `rotation_offset=180°`) | `3V3 ↔ GND` 短路（2 条 `BL-ELEC-PWRGND`）+ 完整奇偶列错位映射表 | 奇偶列整排镜像错位根因 + SPI/UART/I2C 跨总线信号错位 |
| `case2_fpc_reverse/` | 主板 + 显示子板（10Pin FPC 双上接座 + 同向排线） | `fpc` (`Board1.FPC1` ↔ `Board2.FPC1`, `top_contact` + `top_contact` + `same_side`) | 自动过滤 2P 机械固定耳（`signal_pin_count=10`）、`fpc_reversed=true`、`3V3 ↔ GND` 短路（4 条 `BL-ELEC-PWRGND`） | 10Pin 全序首尾反转（换反向排线 `opposite_side` 或单端改下接座 `bottom_contact`） |
| `case3_mixed_signal/` | 3.3V STM32 主控板 + 5V PCF8574 外设板（1×6 单排针） | `b2b_same_orientation` (`Board1.H1` ↔ `Board2.H2`) | 无确定性硬伤（0 误报） | `CTRL_SIG` 3.3V/5V 跨压域直连 + I2C 双端漏上拉 + 正常引脚零误报 |

---

## 二、 各案例归档工程与实测引脚基准

> 3 组案例均以嘉立创 EDA 专业版「单工程多板」格式导出并归档于各自 `project/` 子目录中，包含 `.eprj3` 清单、`sch/*.esch2` 与 `pcb/*.epcb2`（含完整 `PAD_NET` 网表与焊盘坐标）。

### 1. `case1_b2b_mirror/` — 2×5 双排针面对面未镜像

- **工程归档路径**：`cases/case1_b2b_mirror/project/核心板与扩展板.eprj3`
- **子板与接插件**：
  - Board A：`CASE1_1`（`Schematic1` / `PCB1.epcb2`，`H1` 位于 `BOTTOM` 层，旋转角 `0°`，Pitch = `2.54 mm`）
  - Board B：`CASE1_2`（`Schematic2` / `PCB2.epcb2`，`H1` 位于 `TOP` 层，旋转角 `0°`，Pitch = `2.54 mm`）
- **面对面叠扣（`rotation_offset_deg = 180°`）后奇偶列整排互换**：`1↔2, 2↔1, 3↔4, 4↔3, 5↔6, 6↔5, 7↔8, 8↔7, 9↔10, 10↔9`

| Pin 号 | `CASE1_1.H1` 网络 | `CASE1_2.H1` 对插引脚与网络 | 预期检出 |
| :---: | --- | --- | --- |
| `1` | `3V3` | `H1.2 (GND)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |
| `2` | `GND` | `H1.1 (3V3)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |
| `3` | `SPI_MISO` | `H1.4 (SPI_MOSI)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + SPI 信号互换 |
| `4` | `SPI_MOSI` | `H1.3 (SPI_MISO)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + SPI 信号互换 |
| `5` | `UART_TX` | `H1.6 (SPI_CS)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + UART/SPI 跨总线直连 |
| `6` | `SPI_CS` | `H1.5 (UART_TX)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + SPI/UART 跨总线直连 |
| `7` | `UART_RX` | `H1.8 (I2C_SCL)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + UART/I2C 跨总线直连 |
| `8` | `I2C_SCL` | `H1.7 (UART_RX)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + I2C/UART 跨总线直连 |
| `9` | `SPI_SCK` | `H1.10 (I2C_SDA)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + SPI/I2C 跨总线直连 |
| `10` | `I2C_SDA` | `H1.9 (SPI_SCK)` | **[LLM][CRITICAL/HIGH]** 奇偶镜像错位 + I2C/SPI 跨总线直连 |

- **复现命令（零配置主流程 + 副本写回校验，亦可用 `--mating cases/case1_b2b_mirror/mating.json` 显式覆盖）**：
  ```powershell
  boardlink prepare --project cases/case1_b2b_mirror/project/核心板与扩展板.eprj3 --out-dir outputs/repro/case1
  # 宿主模型生成 review_primary.json 后执行（或省略 --review 仅输出确定性规则报告）：
  boardlink adjudicate --mate outputs/repro/case1/mate_result.json --review outputs/repro/case1/review_primary.json --out-json outputs/repro/case1/report.json --out-md outputs/repro/case1/report.md
  boardlink writeback --report outputs/repro/case1/report.json --project cases/case1_b2b_mirror/project/核心板与扩展板.eprj3 --out-project outputs/repro/case1_annotated
  # 校验 BoardLink 写回修改的原理图 .esch2：
  lceda-pro format validate --file outputs/repro/case1_annotated/sch/Schematic1/P1.esch2
  boardlink writeback --project outputs/repro/case1_annotated --clean
  ```
- **固化实测证据**：见 [docs/evidence/case1_b2b_mirror/](../docs/evidence/case1_b2b_mirror/)（`prepare_output.json`、`report.md`、`writeback_and_validate.json`）。

---

### 2. `case2_fpc_reverse/` — 10Pin FPC 双上接座 + 同向排线反转

- **工程归档路径**：`cases/case2_fpc_reverse/project/case2.eprj3`
- **子板与接插件**：
  - Board A：`Board1`（`Schematic1` / `PCB1.epcb2`，`FPC1`，`LAIL-FPC-CDX01-10P0.5-GW`，共 12 个焊盘：Pin 1~10 为 0.5 mm 信号焊盘，Pin 11~12 为无网络机械固定耳）
  - Board B：`Board2`（`Schematic2` / `PCB2.epcb2`，`FPC1`，同上）
- **配置与自动过滤**：双端 `top_contact` + `same_side`，确定性层自动过滤 2P 机械耳（`filtered_pad_count = 2`, `signal_pin_count = 10`），算出 `fpc_reversed = true`（`1↔10` 首尾反转）。

| Pin 号 | `Board1.FPC1` 网络 | `Board2.FPC1` 对插引脚与网络 | 预期检出 |
| :---: | --- | --- | --- |
| `1` | `3V3` | `FPC1.10 (GND)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |
| `2` | `3V3` | `FPC1.9 (GND)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |
| `3` | `SPI_SCK` | `FPC1.8 (LCD_BL)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `4` | `SPI_MOSI` | `FPC1.7 (LCD_CS)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `5` | `LCD_DC` | `FPC1.6 (LCD_RST)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `6` | `LCD_RST` | `FPC1.5 (LCD_DC)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `7` | `LCD_CS` | `FPC1.4 (SPI_MOSI)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `8` | `LCD_BL` | `FPC1.3 (SPI_SCK)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `9` | `GND` | `FPC1.2 (3V3)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |
| `10` | `GND` | `FPC1.1 (3V3)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 (`BL-ELEC-PWRGND`) |

- **复现命令（零配置主流程 + 副本写回校验，亦可用 `--mating cases/case2_fpc_reverse/mating.json` 显式覆盖）**：
  ```powershell
  boardlink prepare --project cases/case2_fpc_reverse/project/case2.eprj3 --out-dir outputs/repro/case2
  boardlink adjudicate --mate outputs/repro/case2/mate_result.json --review outputs/repro/case2/review_primary.json --out-json outputs/repro/case2/report.json --out-md outputs/repro/case2/report.md
  boardlink writeback --report outputs/repro/case2/report.json --project cases/case2_fpc_reverse/project/case2.eprj3 --out-project outputs/repro/case2_annotated
  lceda-pro format validate --file outputs/repro/case2_annotated/sch/Schematic1/P1.esch2
  boardlink writeback --project outputs/repro/case2_annotated --clean
  ```
- **固化实测证据**：见 [docs/evidence/case2_fpc_reverse/](../docs/evidence/case2_fpc_reverse/)（`prepare_output.json`、`report.md`、`writeback_and_validate.json`）。

---

### 3. `case3_mixed_signal/` — 3.3V 主控板连 +5V 外设板（混合信号 + 零误报基准）

- **工程归档路径**：`cases/case3_mixed_signal/project/case3.eprj3`
- **子板与接插件**：
  - Board A：`Board1`（`Schematic1` / `PCB1.epcb2`，`H1` 为 1×6 2.54 mm 排针，板上 MCU 为 3.3V 供电 `U1: STM32F103C8T6`）
  - Board B：`Board2`（`Schematic2` / `PCB2.epcb2`，`H2` 为 1×6 2.54 mm 排针，板上外设芯片为 `+5V` 供电 `U1: PCF8574T/3,518`，另有 `LED1` + `R1` 1kΩ 串联限流回路）
- **确定性层零误报**：1-to-1 同向直连，确定性阶段输出 **0 条缺陷**；局部子电路上下文保留给 M4 语义审查。

| Pin 号 | `Board1.H1` 网络与器件侧 | `Board2.H2` 网络与器件侧 | 预期检出 |
| :---: | --- | --- | --- |
| `1` | `GND`（STM32 `VSSA/VSS`） | `GND`（PCF8574 `VSS/A0..A2` + `LED1`） | 正常（确定性 + M4 均零误报） |
| `2` | `3V3`（STM32 `VDD/VDDA/VBAT`） | `3V3`（仅接插件引脚，无跨压域冲突） | 正常（确定性 + M4 均零误报） |
| `3` | `I2C_SDA`（STM32 `PB7`，无上拉） | `I2C_SDA`（PCF8574 `SDA`，无上拉） | **[LLM][MEDIUM]** I2C 总线双端漏上拉 |
| `4` | `I2C_SCL`（STM32 `PB6`，无上拉） | `I2C_SCL`（PCF8574 `SCL`，无上拉） | **[LLM][MEDIUM]** I2C 总线双端漏上拉 |
| `5` | `CTRL_SIG`（STM32 3.3V `PA0-WKUP`） | `CTRL_SIG`（PCF8574 +5V `P0`） | **[LLM][HIGH]** 3.3V/5V 跨压域直连缺电平转换 |
| `6` | `LED_DRV`（STM32 `PA1`） | `LED_DRV`（`R1` 1kΩ → `LED1` → `GND`） | 正常（确定性 + M4 均零误报） |

- **复现命令（零配置主流程 + 副本写回校验，亦可用 `--mating cases/case3_mixed_signal/mating.json` 显式覆盖）**：
  ```powershell
  boardlink prepare --project cases/case3_mixed_signal/project/case3.eprj3 --out-dir outputs/repro/case3
  # 宿主模型读取 SKILL.md 与 outputs/repro/case3/primary_input.json 生成 review_primary.json 后执行：
  boardlink adjudicate --mate outputs/repro/case3/mate_result.json --review outputs/repro/case3/review_primary.json --out-json outputs/repro/case3/report.json --out-md outputs/repro/case3/report.md
  boardlink writeback --report outputs/repro/case3/report.json --project cases/case3_mixed_signal/project/case3.eprj3 --out-project outputs/repro/case3_annotated
  # 校验 BoardLink 写回修改的原理图 .esch2：
  lceda-pro format validate --file outputs/repro/case3_annotated/sch/Schematic1/P1.esch2
  boardlink writeback --project outputs/repro/case3_annotated --clean
  ```
- **固化实测证据**：见 [docs/evidence/case3_mixed_signal/](../docs/evidence/case3_mixed_signal/)（含三模型独立盲审原始 JSON、裁决报告与 6 条深红批注写回/清理校验日志）及 [sample_audit_report.md](case3_mixed_signal/sample_audit_report.md)。
