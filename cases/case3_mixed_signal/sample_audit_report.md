# BoardLink 多板互联防呆审查报告 — case3_mixed_signal

## 1. 审查概览

- **工程对插关系**：`Board1` ↔ `Board2`
- **物理映射引脚数**：6 对
- **参评盲审模型数**：3 位（`gemini`: `Gemini (Antigravity)`、`claude`: `Claude (Antigravity)`、`deepseek`: `deepseek-chat`）
- **裁决分布**：`DETERMINISTIC`=0，`CONFIRMED`=3，`REVIEW_NEEDED`=0，允许写回（M5）=3 条

## 2. 审委投票汇总矩阵

| 编号 | 连接 | 引脚对 | 类别 | 严重度 | 确定性规则 | gemini | claude | deepseek | 票数 | 最终裁决 | 允许写回 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `BL-ADJ-BUS-001` | `conn_mixed_hdr` | H1.3 <-> H2.3, H1.4 <-> H2.4 | `bus_floating` | **HIGH** | — | ✅ | ✅ | ✅ | 3/3 | `CONFIRMED` | 是 |
| `BL-ADJ-SIG-002` | `conn_mixed_hdr` | H1.3 <-> H2.3, H1.4 <-> H2.4 | `signal_level_dir` | **HIGH** | — | ✅ | ✅ | ✅ | 3/3 | `CONFIRMED` | 是 |
| `BL-ADJ-SIG-003` | `conn_mixed_hdr` | H1.5 <-> H2.5 | `signal_level_dir` | **HIGH** | — | ✅ | ✅ | ✅ | 3/3 | `CONFIRMED` | 是 |

## 3. 缺陷详情与证据

### [CONFIRMED] `BL-ADJ-BUS-001` — I2C 总线（I2C_SDA / I2C_SCL）双端均缺失上拉电阻

- **类别 / 严重度**：`bus_floating` / **HIGH**
- **所属连接**：`conn_mixed_hdr`
- **涉及引脚对**：`H1.3 <-> H2.3`, `H1.4 <-> H2.4`
- **检出模型与规则来源**：`gemini`, `claude`, `deepseek`
- **写回策略**：允许写回
- **网表证据**：[gemini] H1.3 <-> H2.3 (I2C_SDA: Board1.U1 STM32F103C8T6 引脚 43 PB7 <-> Board2.U1 PCF8574T/3,518 引脚 15 SDA) 与 H1.4 <-> H2.4 (I2C_SCL: Board1.U1 引脚 42 PB6 <-> Board2.U1 引脚 14 SCL) 在 Board1 与 Board2 两侧的 pull_up_resistors 均为 []，且 passive_components 均为 []。开漏 I2C 总线双端均无外部上拉电阻，无法拉高总线电平，导致通信失效。 | [claude] H1.3 (I2C_SDA) 在 Board1 仅直连 U1(STM32F103C8T6) PB7(pin 43)，H1.4 (I2C_SCL) 仅直连 U1 PB6(pin 42)；对端 H2.3 (I2C_SDA) 仅直连 U1(PCF8574T/3,518) SDA(pin 15)，H2.4 (I2C_SCL) 仅直连 U1 SCL(pin 14)。四个端点的 pull_up_resistors、pull_down_resistors、passive_components、series_paths 均为 []，整条 I2C 开漏总线没有任何上拉链路。 | [deepseek] Board A H1.3 (I2C_SDA) 直连 U1(STM32F103C8T6) PB7 引脚，pull_up_resistors=[]；Board B H2.3 (I2C_SDA) 直连 U1(PCF8574T/3,518) SDA 引脚 15，pull_up_resistors=[]。Board A H1.4 (I2C_SCL) 直连 U1(STM32F103C8T6) PB6 引脚，pull_up_resistors=[]；Board B H2.4 (I2C_SCL) 直连 U1(PCF8574T/3,518) SCL 引脚 14，pull_up_resistors=[]。I2C 为开漏总线，双端均无任何上拉电阻，总线无法产生逻辑高电平。
- **修复建议**：[gemini] 为 I2C_SDA 与 I2C_SCL 补充外部上拉电阻（典型值 2.2kΩ–4.7kΩ）；结合跨压域问题，建议配合双向 I2C 电平转换器在 3V3 与 +5V 两侧分别上拉，或统一至 3V3 域上拉。 | [claude] 在 I2C_SDA 和 I2C_SCL 上各加一个上拉电阻（典型 4.7kΩ），上拉到与电平转换方案一致的电源轨（例如在电平转换器两侧分别上拉到 3V3 和 +5V）。 | [deepseek] 在 I2C_SDA 与 I2C_SCL 上各增加上拉电阻至合适的电源轨（建议 3.3V 侧各加 4.7kΩ 至 3V3），确保总线能正常拉高。

### [CONFIRMED] `BL-ADJ-SIG-002` — I2C 总线（I2C_SDA / I2C_SCL）跨压域直连无电平转换（3.3V STM32 <-> +5V PCF8574）

- **类别 / 严重度**：`signal_level_dir` / **HIGH**
- **所属连接**：`conn_mixed_hdr`
- **涉及引脚对**：`H1.3 <-> H2.3`, `H1.4 <-> H2.4`
- **检出模型与规则来源**：`gemini`, `claude`, `deepseek`
- **写回策略**：允许写回
- **网表证据**：[gemini] I2C_SDA (H1.3 <-> H2.3) 与 I2C_SCL (H1.4 <-> H2.4) 在 Board1 连接 U1(STM32F103C8T6, PB7/PB6, power_rails=['3V3', 'GND'], supply_voltages_v=[3.3])，在 Board2 直连 U1(PCF8574T/3,518, SDA/SCL, power_rails=['+5V', 'GND'], supply_voltages_v=[5.0])，双端 passive_components 均为 []。PCF8574 在 +5V 供电下逻辑高阈值 VIH(min)=0.7*5V=3.5V 高于 3.3V 域上拉电平，若直接上拉至 +5V 又会向 3.3V 域引入 5V 电压风险。 | [claude] Board1 侧 H1.3/H1.4 直连 U1(STM32F103C8T6) PB7/PB6，power_rails=['3V3','GND']，supply_voltages_v=[3.3]；Board2 侧 H2.3/H2.4 直连 U1(PCF8574T/3,518) SDA(pin 15)/SCL(pin 14)，power_rails=['+5V','GND']，supply_voltages_v=[5.0]。两侧 passive_components 均为 []，没有电平转换或隔离器件。 | [deepseek] Board A H1.3/H1.4 直连 U1(STM32F103C8T6, supply_voltages_v=[3.3]) 的 PB7(SDA)/PB6(SCL)；Board B H2.3/H2.4 直连 U1(PCF8574T/3,518, supply_voltages_v=[5.0]) 的 SDA(引脚15)/SCL(引脚14)。双端 passive_components 均为 []，无电平转换器件。PCF8574T 在 5.0V 供电下 VIH(min)=0.7×VDD=3.5V，而 STM32F103C8T6 在 3.3V 供电下输出高电平最高约 3.3V，无法可靠满足对端输入高电平阈值。
- **修复建议**：[gemini] 在 I2C_SDA 与 I2C_SCL 上增加双向开漏 I2C 电平转换器（如双 N-MOSFET BSS138 电平转换或 PCA9306）并在 3V3 侧与 +5V 侧各自配置上拉电阻，或将 PCF8574T 供电统一为 3V3。 | [claude] 在 I2C_SDA 和 I2C_SCL 上加 I2C 双向电平转换（例如 PCA9306，或 BSS138 MOSFET 电平转换电路），或者把 PCF8574 改为 3.3V 供电以统一电压域。 | [deepseek] 在 I2C SDA/SCL 链路上增加 3.3V↔5.0V 双向电平转换器（如 PCA9306 或 NMOS+上拉方案），或将 PCF8574T 侧供电改为 3.3V 并统一上拉至 3.3V。

### [CONFIRMED] `BL-ADJ-SIG-003` — CTRL_SIG 跨压域直连无电平转换（3.3V STM32 PA0-WKUP <-> +5V PCF8574 P0）

- **类别 / 严重度**：`signal_level_dir` / **HIGH**
- **所属连接**：`conn_mixed_hdr`
- **涉及引脚对**：`H1.5 <-> H2.5`
- **检出模型与规则来源**：`gemini`, `claude`, `deepseek`
- **写回策略**：允许写回
- **网表证据**：[gemini] H1.5 (CTRL_SIG) 在 Board1 直连 U1(STM32F103C8T6, 引脚 10 PA0-WKUP, power_rails=['3V3', 'GND'], supply_voltages_v=[3.3])；对端 H2.5 (CTRL_SIG) 在 Board2 直连 U1(PCF8574T/3,518, 引脚 4 P0, power_rails=['+5V', 'GND'], supply_voltages_v=[5.0])，双端 passive_components 均为 []。+5V 供电的 PCF8574 P0 准双向输出高电平可拉至 5V 对 3.3V 域 PA0-WKUP 构成过压/倒灌风险，且 STM32 3.3V 高电平低于 +5V PCF8574 的典型 VIH(min)=0.7*5V=3.5V 阈值。 | [claude] H1.5 (CTRL_SIG) 在 Board1 直连 U1(STM32F103C8T6) PA0-WKUP(pin 10)，power_rails=['3V3','GND']，supply_voltages_v=[3.3]；对端 H2.5 (CTRL_SIG) 在 Board2 直连 U1(PCF8574T/3,518) P0(pin 4)，power_rails=['+5V','GND']，supply_voltages_v=[5.0]。两侧 passive_components、pull_up_resistors、pull_down_resistors、series_paths 均为 []，没有电平转换或限流器件。 | [deepseek] Board A H1.5 (CTRL_SIG) 直连 U1(STM32F103C8T6, supply_voltages_v=[3.3]) PA0-WKUP 引脚 10；Board B H2.5 (CTRL_SIG) 直连 U1(PCF8574T/3,518, supply_voltages_v=[5.0]) P0 引脚 4。双端 passive_components 均为 []，无电平转换或分压器件。PCF8574T 在 5.0V 供电下 VIH(min)=0.7×5.0V=3.5V，STM32 3.3V GPIO 输出高电平无法可靠驱动对端识别为逻辑高。
- **修复建议**：[gemini] 在 CTRL_SIG 链路上增加 3.3V<->5V 双向电平转换电路（或串联限流/钳位保护并确保逻辑阈值兼容），或将 Board2 PCF8574T 供电域统一改为 3V3。 | [claude] 在 CTRL_SIG 上加 3.3V<->5V 电平转换器（或串联限流电阻加钳位保护），或者统一两端器件的供电电压域。 | [deepseek] 在 CTRL_SIG 信号链路上增加 3.3V→5.0V 电平转换（如 74LVC1T45 或 NMOS+上拉），或统一两端器件供电域至相同电压。

## 4. 物理引脚映射明细

| 连接 | Board A 引脚 | Board A 网络 | Board B 引脚 | Board B 网络 | 位移 (mm) |
| --- | --- | --- | --- | --- | --- |
| `conn_mixed_hdr` | `H1.1` | `GND` | `H2.1` | `GND` | 0.0000 |
| `conn_mixed_hdr` | `H1.2` | `3V3` | `H2.2` | `3V3` | 0.0000 |
| `conn_mixed_hdr` | `H1.3` | `I2C_SDA` | `H2.3` | `I2C_SDA` | 0.0000 |
| `conn_mixed_hdr` | `H1.4` | `I2C_SCL` | `H2.4` | `I2C_SCL` | 0.0000 |
| `conn_mixed_hdr` | `H1.5` | `CTRL_SIG` | `H2.5` | `CTRL_SIG` | 0.0000 |
| `conn_mixed_hdr` | `H1.6` | `LED_DRV` | `H2.6` | `LED_DRV` | 0.0000 |
