# BoardLink 多板互联防呆审查报告 — case2

## 1. 审查概览

- **工程对插关系**：`Board1` ↔ `Board2`
- **物理映射引脚数**：10 对
- **裁决模式**：`single_model` — 单模型默认审查（直接裁决为 CONFIRMED 允许写回）
- **参评审委模型**：1 位（`gemini`: `Gemini (Antigravity)`）
- **裁决分布**：`DETERMINISTIC`=4，`CONFIRMED`=1，`REVIEW_NEEDED`=0，允许写回（M5）=5 条

## 2. 审委投票汇总矩阵

| 编号 | 连接 | 引脚对 | 类别 | 严重度 | 确定性规则 | gemini | 票数 | 最终裁决 | 允许写回 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `BL-ELEC-PWRGND-conn_FPC1_FPC1-1_10` | `conn_FPC1_FPC1` | FPC1.1 <-> FPC1.10 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ELEC-PWRGND-conn_FPC1_FPC1-2_9` | `conn_FPC1_FPC1` | FPC1.2 <-> FPC1.9 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ELEC-PWRGND-conn_FPC1_FPC1-9_2` | `conn_FPC1_FPC1` | FPC1.9 <-> FPC1.2 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ELEC-PWRGND-conn_FPC1_FPC1-10_1` | `conn_FPC1_FPC1` | FPC1.10 <-> FPC1.1 | `power_conflict` | **CRITICAL** | ✅ | — | 0/1 | `DETERMINISTIC` | 是 |
| `BL-ADJ-MIRROR-001` | `conn_FPC1_FPC1` | FPC1.1 <-> FPC1.10, FPC1.2 <-> FPC1.9, FPC1.3 <-> FPC1.8, FPC1.4 <-> FPC1.7, FPC1.5 <-> FPC1.6, FPC1.6 <-> FPC1.5, FPC1.7 <-> FPC1.4, FPC1.8 <-> FPC1.3, FPC1.9 <-> FPC1.2, FPC1.10 <-> FPC1.1 | `spatial_mirror` | **CRITICAL** | — | ✅ | 1/1 | `CONFIRMED` | 是 |

## 3. 缺陷详情与证据

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_FPC1_FPC1-1_10` — 电源对地直接短路 (3V3 <-> GND)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_FPC1_FPC1`
- **涉及引脚对**：`FPC1.1 <-> FPC1.10`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] FPC1.1 (3V3) 与 FPC1.10 (GND) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_FPC1_FPC1-2_9` — 电源对地直接短路 (3V3 <-> GND)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_FPC1_FPC1`
- **涉及引脚对**：`FPC1.2 <-> FPC1.9`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] FPC1.2 (3V3) 与 FPC1.9 (GND) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_FPC1_FPC1-9_2` — 电源对地直接短路 (GND <-> 3V3)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_FPC1_FPC1`
- **涉及引脚对**：`FPC1.9 <-> FPC1.2`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] FPC1.9 (GND) 与 FPC1.2 (3V3) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [DETERMINISTIC] `BL-ELEC-PWRGND-conn_FPC1_FPC1-10_1` — 电源对地直接短路 (GND <-> 3V3)

- **类别 / 严重度**：`power_conflict` / **CRITICAL**
- **所属连接**：`conn_FPC1_FPC1`
- **涉及引脚对**：`FPC1.10 <-> FPC1.1`
- **检出模型与规则来源**：`deterministic_rules.electrical`
- **写回策略**：允许写回
- **网表证据**：[deterministic] FPC1.10 (GND) 与 FPC1.1 (3V3) 物理直连，构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。
- **修复建议**：立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，严禁电源网络与 GND 直接对插。

### [CONFIRMED] `BL-ADJ-MIRROR-001` — FPC 双上接座配同向排线导致 10Pin 全序首尾反转

- **类别 / 严重度**：`spatial_mirror` / **CRITICAL**
- **所属连接**：`conn_FPC1_FPC1`
- **涉及引脚对**：`FPC1.1 <-> FPC1.10`, `FPC1.2 <-> FPC1.9`, `FPC1.3 <-> FPC1.8`, `FPC1.4 <-> FPC1.7`, `FPC1.5 <-> FPC1.6`, `FPC1.6 <-> FPC1.5`, `FPC1.7 <-> FPC1.4`, `FPC1.8 <-> FPC1.3`, `FPC1.9 <-> FPC1.2`, `FPC1.10 <-> FPC1.1`
- **检出模型与规则来源**：`gemini (Gemini (Antigravity))`
- **写回策略**：允许写回
- **网表证据**：[gemini] conn_FPC1_FPC1 两端均为 top_contact 且采用 same_side 同向排线，几何投影算出 fpc_reversed=true，导致 Pin1~2(3V3) 直连对端 Pin10~9(GND)，且 SPI_SCK<->LCD_BL、SPI_MOSI<->LCD_CS、LCD_DC<->LCD_RST 全部首尾颠倒。
- **修复建议**：[gemini] 更换为 opposite_side（反向/异面金手指）FPC 排线，或将其中一端 FPC 座改为 bottom_contact 下接座。

## 4. 物理引脚映射明细

| 连接 | Board A 引脚 | Board A 网络 | Board B 引脚 | Board B 网络 | 位移 (mm) |
| --- | --- | --- | --- | --- | --- |
| `conn_FPC1_FPC1` | `FPC1.1` | `3V3` | `FPC1.10` | `GND` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.2` | `3V3` | `FPC1.9` | `GND` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.3` | `SPI_SCK` | `FPC1.8` | `LCD_BL` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.4` | `SPI_MOSI` | `FPC1.7` | `LCD_CS` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.5` | `LCD_DC` | `FPC1.6` | `LCD_RST` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.6` | `LCD_RST` | `FPC1.5` | `LCD_DC` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.7` | `LCD_CS` | `FPC1.4` | `SPI_MOSI` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.8` | `LCD_BL` | `FPC1.3` | `SPI_SCK` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.9` | `GND` | `FPC1.2` | `3V3` | 0.0000 |
| `conn_FPC1_FPC1` | `FPC1.10` | `GND` | `FPC1.1` | `3V3` | 0.0000 |
