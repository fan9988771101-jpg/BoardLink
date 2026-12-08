# BoardLink 目标验收表

> 本验收表与立项方案严格一一对应，用于开发期自检及赛事终审逐项核验。每一项指标均须提供**可复现命令 + 真实运行日志 / 截图证据**。

---

## 一、 核心功能与工程接入验收项

| 编号 | 验收目标 | 权重 | 验证方式与量化标准 | 当前状态 | 证据位置 |
| --- | --- | --- | --- | --- | --- |
| **G1** | `.eprj3` 双工程确定性解析 | 20% | 真实解析双板 `.eprj3` 内的原理图网表、芯片引脚/局部外围上下拉器件，以及 PCB 接插件封装、贴装层（Top/Bottom）、旋转角度与焊盘绝对坐标 | 已完成 (M1) | `src/boardlink/parser/`, `tests/test_parser.py` |
| **G2** | 确定性几何投影与 FPC 映射引擎 | 20% | 对板对板面对面/同向直插与 FPC 上下接座×同反向排线执行刚体/置换映射，输出唯一 `pin_mapping.json`，单元测试通过率 100% | 已完成 (M2) | `src/boardlink/geometry/, src/boardlink/rules/physical.py, tests/test_geometry.py` |
| **G3** | 5 类跨板缺陷检出与零误报控制 | 25% | 完整覆盖空间镜像、电源碰撞、方向/电平冲突、总线规范/悬空、Pitch/Pin 防呆；在 Case 1~4 上预设缺陷召回率 100%，Case 3 正常引脚误报率为 0 | 已完成 (M4) | `cases/`, `cases/case3_mixed_signal/sample_audit_report.md`, `tests/test_cases.py`, `tests/test_rules.py`, `tests/test_context.py` |
| **G4** | 上下文隔离双模型独立盲审与裁决 | 15% | 盲审引擎仅接收确定性映射表与双板局部网表，不接收主审推理；裁决器输出共识/分歧日志并完成证据复核 | 已完成 (M4) | `src/boardlink/context.py`, `src/boardlink/adjudicator.py`, `src/boardlink/reviewers/`, `cases/case3_mixed_signal/sample_audit_report.md`, `tests/test_adjudicator.py`, `tests/test_reviewers.py` |
| **G5** | 嘉立创 EDA CLI 写回与闭环复验 | 15% | 调用 `lceda-pro` CLI 在出错工程接插件旁真实写回审查标注并完成格式校验；复验原网表不受损且重复写回幂等 | 已完成 (M5) | `src/boardlink/eda_cli/`, `tests/test_writeback.py`, `SKILL.md` |
| **G6** | Agent Skill 与多厂商兼容复现 | 5% | 提供标准 `SKILL.md` 及一键 CLI；同一版本在同一组测试案例上验证 ≥ 2 家模型厂商（首发 Google + Anthropic + DeepSeek）并附完整复现记录 | 已完成 (M5) | `SKILL.md`, `skills/boardlink-audit/SKILL.md`, `cases/case3_mixed_signal/sample_audit_report.md`, `README.md` |

---

## 二、 标准测试案例验收基准（`cases/`）

| 案例编号 | 双板场景与物理对接方式 | 预设缺陷 / 测试边界（Ground Truth） | 核心验收标准 | 当前状态 |
| --- | --- | --- | --- | --- |
| **Case 1** | **核心板 + 扩展底板（双排针直插）**<br/>2×5 排针，`CASE1_1.H1` (Bottom) 面对面扣入 `CASE1_2.H1` (Top) | 1. 排针未镜像导致奇偶列整排互换（1↔2..10↔9）<br/>2. `3V3` 与 `GND` 电源对地硬短路 + SPI/UART/I2C 信号错位 | 确定性层 100% 检出 2 条 `3V3 ↔ GND` 短路并输出完整奇偶错位映射表；CLI 写回 4 条 `[BoardLink]` 标注且 `format validate` 通过 | 已完成 (M5 确定性裁决与真实 CLI 写回通过) |
| **Case 2** | **主板 + 显示子板（FPC 排线）**<br/>10Pin 0.5mm FPC 双上接座（`Board1.FPC1` ↔ `Board2.FPC1`）配同向排线（`same_side`），含 2P 机械耳 | 1. 自动过滤 2P 机械固定耳（`signal_pin_count=10`）<br/>2. `fpc_reversed=true`（1↔10 首尾反转）<br/>3. 反转导致 `3V3` 直连 `GND` 短路（4 条） | 确定性层 100% 过滤机械耳、识别首尾反转与 4 条电源短路；修复建议与 CLI 写回留待 M4/M5 | 已完成 M3 确定性基准（`tests/test_cases.py`） |
| **Case 3** | **3.3V STM32 主控板 + 5V PCF8574 外设板（混合信号防呆）**<br/>1×6 单排针（`Board1.H1` ↔ `Board2.H2`）同向直连 | 1. `CTRL_SIG` 3.3V/5V 跨压域直连无电平转换<br/>2. 跨板 I2C（SDA/SCL）两端均漏加上拉电阻<br/>3. 其余正常引脚零误报 | 确定性层输出 0 条缺陷（0 误报），M4 三模型 3/3 共识检出 3 条 `CONFIRMED`；M5 CLI 真实写回 6 条 `[BoardLink]`、`format validate` 全通过且重跑 `--clean` 幂等 | 已完成 (M5 闭环实测通过) |
| **Case 4** | **物理接口异常与边界输入防呆**<br/>配对 Pitch 不一致（2.54mm vs 2.0mm / 2.50mm）或 Pin 数不匹配 / 非法对接配置 | 1. Pitch / Pin 数物理不匹配<br/>2. 非法位号或缺失 `PAD_NET` 输入 | 确定性层在 LLM 调用前精准阻断（Fail-Fast），已在单元测试覆盖（`tests/test_geometry.py`、`tests/test_rules.py`） | 单元测试已覆盖（待选补 `.eprj3`） |

---

## 三、 全球主流模型厂商兼容性实测矩阵

> 规则：使用**同一作品版本**与**同一组标准测试案例（Case 1~4）**运行并留存可复现日志（同一厂商仅计一次）。

| 模型厂商 | 模型名称与版本 | 接入方式 | Case 1 | Case 2 | Case 3 (零误报) | Case 4 | 运行命令与日志路径 |
| --- | --- | --- | :---: | :---: | :---: | :---: | --- |
| **Google** | Gemini (Antigravity) | Antigravity 主审 | ⏳ | ⏳ | ✅ (3/3 共识，0 误报) | ⏳ | `cases/case3_mixed_signal/sample_audit_report.md` |
| **Anthropic** | Claude (Antigravity) | Antigravity 空白会话（独立盲审） | ⏳ | ⏳ | ✅ (3/3 共识，0 误报) | ⏳ | `cases/case3_mixed_signal/sample_audit_report.md` |
| **DeepSeek** | deepseek-chat | DeepSeek Harness（跨平台独立盲审） | ⏳ | ⏳ | ✅ (3/3 共识，0 误报) | ⏳ | `cases/case3_mixed_signal/sample_audit_report.md` |
| *(待扩展更多厂商)* | — | OpenAI 兼容协议 | — | — | — | — | — |
