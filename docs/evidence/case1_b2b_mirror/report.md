# BoardLink 多板互联防呆审查报告 — 核心板与扩展板

## 1. 审查概览

- **工程对插关系**：`CASE1_1` ↔ `CASE1_2`
- **物理映射引脚数**：10 对
- **裁决模式**：`single_model` — 单模型默认审查（直接裁决为 CONFIRMED 允许写回）
- **参评审委模型**：1 位（`gemini`: `Gemini (Antigravity)`）
- **裁决分布**：`DETERMINISTIC`=2，`CONFIRMED`=2，`REVIEW_NEEDED`=0，允许写回（M5）=4 条

## 2. 审委投票汇总矩阵

| 编号 | 连接 | 引脚对 | 类别 | 严重度 | 确定性规则 | gemini | 票数 | 最终裁决 | 允许写回 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `BL-ELEC-PWRGND-conn_H1_H1-1_2` | `conn_H1_H1` | H1.1 <-> H1.2 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ELEC-PWRGND-conn_H1_H1-2_1` | `conn_H1_H1` | H1.2 <-> H1.1 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ADJ-MIRROR-001` | `conn_H1_H1` | H1.1 <-> H1.2, H1.2 <-> H1.1, H1.3 <-> H1.4, H1.4 <-> H1.3, H1.5 <-> H1.6, H1.6 <-> H1.5, H1.7 <-> H1.8, H1.8 <-> H1.7, H1.9 <-> H1.10, H1.10 <-> H1.9 | `spatial_mirror` | **CRITICAL** | — | ✅ | 1/1 | `CONFIRMED` | 是 |
| `BL-ADJ-SIG-002` | `conn_H1_H1` | H1.3 <-> H1.4, H1.4 <-> H1.3, H1.5 <-> H1.6, H1.6 <-> H1.5, H1.7 <-> H1.8, H1.8 <-> H1.7, H1.9 <-> H1.10, H1.10 <-> H1.9 | `signal_level_dir` | **HIGH** | — | ✅ | 1/1 | `CONFIRMED` | 是 |

## 3. 缺陷详情与证据

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_H1_H1-1_2` — 电源对地直接短路 (3V3 <-> GND)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_H1_H1`
- **涉及引脚对**：`H1.1 <-> H1.2`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] H1.1 (3V3) 与 H1.2 (GND) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_H1_H1-2_1` — 电源对地直接短路 (GND <-> 3V3)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_H1_H1`
- **涉及引脚对**：`H1.2 <-> H1.1`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] H1.2 (GND) 与 H1.1 (3V3) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [CONFIRMED] `BL-ADJ-MIRROR-001` — 2x5 双排针面对面扣合未做封装镜像导致奇偶列整排互换

- **类别 / 严重度**：`spatial_mirror` / **CRITICAL**
- **所属连接**：`conn_H1_H1`
- **涉及引脚对**：`H1.1 <-> H1.2`, `H1.2 <-> H1.1`, `H1.3 <-> H1.4`, `H1.4 <-> H1.3`, `H1.5 <-> H1.6`, `H1.6 <-> H1.5`, `H1.7 <-> H1.8`, `H1.8 <-> H1.7`, `H1.9 <-> H1.10`, `H1.10 <-> H1.9`
- **检出模型与规则来源**：`gemini (Gemini (Antigravity))`
- **写回策略**：允许写回
- **网表证据**：[gemini] conn_H1_H1 采用 b2b_face_to_face (rotation_offset_deg=180.0, CASE1_1.H1 BOTTOM <-> CASE1_2.H1 TOP)，所有 10 对物理引脚均发生奇偶列互换 (1<->2..10<->9)，导致 3V3<->GND 短路及全排信号错位。
- **修复建议**：[gemini] 将其中一块板的 2x5 排针封装做镜像或对调奇偶列网络定义，确保面对面扣合时同名网络一一对齐。

### [CONFIRMED] `BL-ADJ-SIG-002` — 奇偶错位导致 SPI / UART / I2C 跨总线信号互连冲突

- **类别 / 严重度**：`signal_level_dir` / **HIGH**
- **所属连接**：`conn_H1_H1`
- **涉及引脚对**：`H1.3 <-> H1.4`, `H1.4 <-> H1.3`, `H1.5 <-> H1.6`, `H1.6 <-> H1.5`, `H1.7 <-> H1.8`, `H1.8 <-> H1.7`, `H1.9 <-> H1.10`, `H1.10 <-> H1.9`
- **检出模型与规则来源**：`gemini (Gemini (Antigravity))`
- **写回策略**：允许写回
- **网表证据**：[gemini] H1.3(SPI_MISO)<->H1.4(SPI_MOSI)、H1.5(UART_TX)<->H1.6(SPI_CS)、H1.7(UART_RX)<->H1.8(I2C_SCL)、H1.9(SPI_SCK)<->H1.10(I2C_SDA) 等 8 组信号因奇偶列互换全部跨总线错接。
- **修复建议**：[gemini] 先修复双排针镜像定义，使 SPI/UART/I2C 各信号对端正确匹配，并核对主从 TX/RX 交叉关系。

## 4. 物理引脚映射明细

| 连接 | Board A 引脚 | Board A 网络 | Board B 引脚 | Board B 网络 | 位移 (mm) |
| --- | --- | --- | --- | --- | --- |
| `conn_H1_H1` | `H1.1` | `3V3` | `H1.2` | `GND` | 0.0000 |
| `conn_H1_H1` | `H1.2` | `GND` | `H1.1` | `3V3` | 0.0000 |
| `conn_H1_H1` | `H1.3` | `SPI_MISO` | `H1.4` | `SPI_MOSI` | 0.0000 |
| `conn_H1_H1` | `H1.4` | `SPI_MOSI` | `H1.3` | `SPI_MISO` | 0.0000 |
| `conn_H1_H1` | `H1.5` | `UART_TX` | `H1.6` | `SPI_CS` | 0.0000 |
| `conn_H1_H1` | `H1.6` | `SPI_CS` | `H1.5` | `UART_TX` | 0.0000 |
| `conn_H1_H1` | `H1.7` | `UART_RX` | `H1.8` | `I2C_SCL` | 0.0000 |
| `conn_H1_H1` | `H1.8` | `I2C_SCL` | `H1.7` | `UART_RX` | 0.0000 |
| `conn_H1_H1` | `H1.9` | `SPI_SCK` | `H1.10` | `I2C_SDA` | 0.0000 |
| `conn_H1_H1` | `H1.10` | `I2C_SDA` | `H1.9` | `SPI_SCK` | 0.0000 |
