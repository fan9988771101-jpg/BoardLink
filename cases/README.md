# BoardLink 标准测试案例集（`cases/`）

本目录存放用于验证与复现 BoardLink 多板互联防呆审查能力的 **4 组真实双板 `.eprj3` 工程案例**（将在 M3 阶段在嘉立创 EDA 专业版中逐一构建并提交完整工程与基准配置）：

| 目录（规划） | 场景 | 预设基准 | 状态 |
| --- | --- | --- | --- |
| `case1_dual_row_header/` | 核心板 + 扩展底板（2×10 双排针面对面直插） | 奇偶列未镜像错位 + `UART_TX ↔ UART_TX` 冲突 | 规划中 (M3) |
| `case2_fpc_reversal/` | 主板 + 显示/采集子板（10Pin FPC 上接座 + 同向排线） | Pin 1 ↔ Pin 10 首尾反转 + `3.3V ↔ GND` 短路 | 规划中 (M3) |
| `case3_mixed_signal/` | 主控板 + 传感器子板（单排针 + 电源端子） | 5V/3.3V 跨压域直连 + I2C 双端漏上拉 + 正常引脚零误报 | 规划中 (M3) |
| `case4_physical_mismatch/` | 异常边界防呆测试（Pitch/Pin 数不匹配与非法配置） | 确定性层 Fail-Fast 阻断与结构化异常提示 | 规划中 (M3) |

每个案例目录将统一包含：
- `board_a_*.eprj3` / `board_b_*.eprj3`：真实可由嘉立创 EDA 专业版打开的双板工程
- `interconnect.yaml`：标准化物理对接描述
- `expected.json`：预设缺陷真值表（用于自动化回归测试与多厂商模型评分）
- `README.md`：单案例复现命令与预期输出说明
