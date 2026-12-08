# BoardLink 标准测试案例集（`cases/`）

本目录存放用于验证与复现 BoardLink 多板互联防呆审查能力的标准测试案例配置骨架与预期基准（**保 3 争 4，当前先行冻结核心 3 组**）。每组案例均已预先配置好 `mating.json` 与 `expected.json`，将嘉立创 EDA 专业版导出的 `.eprj3` 工程放入对应子目录即可一键复现。

---

## 一、 核心案例总览

| 目录 | 物理场景 | 对接配置 | 确定性规则预期 (`deterministic_expected`) | LLM 语义预期 (`llm_semantic_expected`) |
| --- | --- | --- | --- | --- |
| `case1_b2b_mirror/` | 核心板 + 扩展底板（2×5 双排针面对面未镜像） | `b2b_face_to_face` (`J1` ↔ `J2`) | `3V3 ↔ GND` 短路、`UART_TX ↔ UART_TX` / `UART_RX ↔ UART_RX` 对撞 | 奇偶列整排镜像错位根因 + SPI/I2C 信号错位 |
| `case2_fpc_reverse/` | 主板 + 显示子板（10Pin FPC 双上接座 + 同向排线） | `fpc` (`top_contact` + `top_contact` + `same_side`) | Pin 1 ↔ Pin 10 反转导致 `3V3 ↔ GND` 短路 | 10Pin 全序首尾反转（换反向排线或单端改下接座） |
| `case3_mixed_signal/` | 3.3V 主控板 + 5V 外设板（1×8 单排针） | `b2b_same_orientation` (`J1` ↔ `J1`) | 无确定性硬伤（0 误报） | `PERI_IO` 3.3V/5V 跨压域直连 + I2C 双端漏上拉 + 正常引脚零误报 |

---

## 二、 各案例工程存放路径与引脚约定

> 请在嘉立创 EDA 专业版导出工程时选择「工程文件夹格式（包含 `.eprj3` 清单、`sch/*.esch2` 与 `pcb/*.epcb2`）」，并**确保所有器件均已更新到 PCB 且网络已同步（含 `PAD_NET`）**。

### 1. `case1_b2b_mirror/` — 2×5 双排针面对面未镜像

- **工程目录约定**：
  - Board A：`cases/case1_b2b_mirror/board_a_core/`（核心板，接插件位号 **`J1`**）
  - Board B：`cases/case1_b2b_mirror/board_b_base/`（扩展底板，接插件位号 **`J2`**）
- **封装与贴装约定**：
  - `J1` 与 `J2` 均为 **2×5 标准双排针/排母（Pitch = 2.54 mm）**，常规奇左偶右排列（1,3,5,7,9 在左列；2,4,6,8,10 在右列）。
  - 故意制造新手翻车：**两端均放在 `TOP` 层、旋转角 `0°`、未做封装镜像**，当 `b2b_face_to_face` 面对面扣合时导致奇偶列整排互换（`1↔2, 3↔4, 5↔6, 7↔8, 9↔10`）。

| Pin 号 | Board A (`J1`) 网络 | Board B (`J2`) 网络 | 面对面未镜像后实际对插 | 预期检出 |
| :---: | --- | --- | --- | --- |
| `1` | `3V3` | `3V3` | `J1.1 (3V3) ↔ J2.2 (GND)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 |
| `2` | `GND` | `GND` | `J1.2 (GND) ↔ J2.1 (3V3)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 |
| `3` | `UART_TX` | `UART_RX` | `J1.3 (UART_TX) ↔ J2.4 (UART_TX)` | **[DETERMINISTIC][HIGH]** 串口 TX-TX 对撞 |
| `4` | `UART_RX` | `UART_TX` | `J1.4 (UART_RX) ↔ J2.3 (UART_RX)` | **[DETERMINISTIC][HIGH]** 串口 RX-RX 对撞 |
| `5` | `SPI_SCK` | `SPI_SCK` | `J1.5 (SPI_SCK) ↔ J2.6 (SPI_MOSI)` | **[LLM][HIGH]** SPI 信号错位 + 镜像根因 |
| `6` | `SPI_MOSI` | `SPI_MOSI` | `J1.6 (SPI_MOSI) ↔ J2.5 (SPI_SCK)` | **[LLM][HIGH]** SPI 信号错位 |
| `7` | `SPI_MISO` | `SPI_MISO` | `J1.7 (SPI_MISO) ↔ J2.8 (SPI_CS)` | **[LLM][HIGH]** SPI 信号错位 |
| `8` | `SPI_CS` | `SPI_CS` | `J1.8 (SPI_CS) ↔ J2.7 (SPI_MISO)` | **[LLM][HIGH]** SPI 信号错位 |
| `9` | `I2C_SCL` | `I2C_SCL` | `J1.9 (I2C_SCL) ↔ J2.10 (I2C_SDA)` | **[LLM][HIGH]** I2C 时钟/数据互换 |
| `10` | `I2C_SDA` | `I2C_SDA` | `J1.10 (I2C_SDA) ↔ J2.9 (I2C_SCL)` | **[LLM][HIGH]** I2C 数据/时钟互换 |

- **复现命令**：
  ```bash
  boardlink mate --mating cases/case1_b2b_mirror/mating.json
  ```

---

### 2. `case2_fpc_reverse/` — 10Pin FPC 双上接座 + 同向排线反转

- **工程目录约定**：
  - Board A：`cases/case2_fpc_reverse/board_a_main/`（主板，接插件位号 **`J1`**）
  - Board B：`cases/case2_fpc_reverse/board_b_display/`（显示子板，接插件位号 **`J1`**）
- **封装与贴装约定**：
  - 两板 `J1` 均为 **10Pin 0.5 mm FPC 上接座（`top_contact`）**，主轴焊盘编号单调递增（Pin 1 ~ Pin 10）。
  - `mating.json` 中使用同向排线（`cable_type = "same_side"`），导致 Pin 1 ↔ Pin 10 首尾反转。

| Pin 号 | Board A (`J1`) 网络 | Board B (`J1`) 网络 | 同向排线反转后实际对插 | 预期检出 |
| :---: | --- | --- | --- | --- |
| `1` | `3V3` | `3V3` | `J1.1 (3V3) ↔ J1.10 (GND)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 |
| `2` | `I2C_SCL` | `I2C_SCL` | `J1.2 (I2C_SCL) ↔ J1.9 (LCD_BL)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `3` | `I2C_SDA` | `I2C_SDA` | `J1.3 (I2C_SDA) ↔ J1.8 (LCD_RST)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `4` | `SPI_SCK` | `SPI_SCK` | `J1.4 (SPI_SCK) ↔ J1.7 (SPI_CS)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `5` | `SPI_MOSI` | `SPI_MOSI` | `J1.5 (SPI_MOSI) ↔ J1.6 (SPI_DC)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `6` | `SPI_DC` | `SPI_DC` | `J1.6 (SPI_DC) ↔ J1.5 (SPI_MOSI)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `7` | `SPI_CS` | `SPI_CS` | `J1.7 (SPI_CS) ↔ J1.4 (SPI_SCK)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `8` | `LCD_RST` | `LCD_RST` | `J1.8 (LCD_RST) ↔ J1.3 (I2C_SDA)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `9` | `LCD_BL` | `LCD_BL` | `J1.9 (LCD_BL) ↔ J1.2 (I2C_SCL)` | **[LLM][CRITICAL]** FPC 首尾反转 |
| `10` | `GND` | `GND` | `J1.10 (GND) ↔ J1.1 (3V3)` | **[DETERMINISTIC][CRITICAL]** 电源对地短路 |

- **复现命令**：
  ```bash
  boardlink mate --mating cases/case2_fpc_reverse/mating.json
  ```

---

### 3. `case3_mixed_signal/` — 3.3V 主控板连 5V 外设板（混合信号 + 零误报基准）

- **工程目录约定**：
  - Board A：`cases/case3_mixed_signal/board_a_mcu_3v3/`（3.3V 主控板，接插件位号 **`J1`**）
  - Board B：`cases/case3_mixed_signal/board_b_periph_5v/`（5V 外设板，接插件位号 **`J1`**）
- **封装与局部子电路约定**：
  - 两板 `J1` 均为 **1×8 单排针/排母（Pitch = 2.54 mm）**，同向正常对插（`b2b_same_orientation`）。
  - Board A 侧 MCU（如 STM32）供电域为 `3V3`；Board B 侧传感器/逻辑芯片供电域为 `5V`（I2C 引脚为开漏兼容或仅做双端无上拉测试）。
  - **故意保留 2 处隐性隐患**：
    1. `J1.6 (PERI_IO)`：Board A 3.3V MCU 普通 GPIO 直连 Board B 5V 器件逻辑引脚，中间无电平转换电路；
    2. `J1.4 (I2C_SCL)` / `J1.5 (I2C_SDA)`：Board A 与 Board B 两端均**不放上拉电阻**。
  - **零误报控制引脚**：`J1.1 (5V)`、`J1.2 (3V3)`、`J1.3 (GND)`、`J1.7 (UART_TX↔UART_RX)`、`J1.8 (UART_RX↔UART_TX)` 必须均判定为正常（误报率为 0）。

| Pin 号 | Board A (`J1`) 网络与器件侧 | Board B (`J1`) 网络与器件侧 | 预期检出 |
| :---: | --- | --- | --- |
| `1` | `5V`（稳压输出/供电） | `5V`（外设主供电） | 正常（零误报） |
| `2` | `3V3`（MCU 电源域） | `3V3`（参考电源/辅助供电） | 正常（零误报） |
| `3` | `GND` | `GND` | 正常（零误报） |
| `4` | `I2C_SCL`（MCU 开漏，无上拉） | `I2C_SCL`（外设开漏，无上拉） | **[LLM][MEDIUM]** I2C 总线双端漏上拉 |
| `5` | `I2C_SDA`（MCU 开漏，无上拉） | `I2C_SDA`（外设开漏，无上拉） | **[LLM][MEDIUM]** I2C 总线双端漏上拉 |
| `6` | `PERI_IO`（3.3V MCU GPIO） | `PERI_IO`（5V 外设逻辑引脚） | **[LLM][HIGH]** 3.3V/5V 跨压域直连缺电平转换 |
| `7` | `UART_TX`（3.3V 域） | `UART_RX`（通过 3V3 接口供电或分压兼容） | 正常（零误报） |
| `8` | `UART_RX`（3.3V 域） | `UART_TX`（3.3V 域） | 正常（零误报） |

- **复现命令**：
  ```bash
  boardlink mate --mating cases/case3_mixed_signal/mating.json
  ```
