# BoardLink 目标验收表

> 本验收表与立项方案严格一一对应，用于开发期自检及赛事终审逐项核验。每一项指标均须提供**可复现命令 + 真实运行日志 / 截图证据**。

---

## 一、 核心功能与工程接入验收项

| 编号 | 验收目标 | 权重 | 验证方式与量化标准 | 当前状态 | 证据位置 |
| --- | --- | --- | --- | --- | --- |
| **G1** | `.eprj3` 双工程确定性解析 | 20% | 真实解析双板 `.eprj3` 内的原理图网表、芯片引脚/局部外围上下拉器件，以及 PCB 接插件封装、贴装层（Top/Bottom）、旋转角度与焊盘绝对坐标 | 已完成 (M1) | `src/boardlink/parser/`, `tests/test_parser.py`, `docs/evidence/pytest_and_doctor.txt` |
| **G2** | 确定性几何投影与 FPC 映射引擎 | 20% | 对板对板面对面/同向直插与 FPC 上下接座×同反向排线执行刚体/置换映射，输出唯一物理映射表，单元测试通过率 100% | 已完成 (M2) | `src/boardlink/geometry/`, `src/boardlink/rules/physical.py`, `tests/test_geometry.py`, `docs/evidence/pytest_and_doctor.txt` |
| **G3** | 5 类跨板缺陷检出与零误报控制 | 25% | 完整覆盖空间镜像、电源碰撞、方向/电平冲突、总线规范/悬空、Pitch/Pin 防呆；在 Case 1~4 上预设缺陷召回率 100%，Case 3 正常引脚误报率为 0 | 已完成 (M4) | `cases/`, `docs/evidence/case1_b2b_mirror/report.md`, `docs/evidence/case2_fpc_reverse/report.md`, `docs/evidence/case3_mixed_signal/report.md`, `docs/evidence/pytest_and_doctor.txt` |
| **G4** | 单模型直通与多模型隔离盲审裁决 | 15% | 盲审引擎仅接收确定性映射表与双板局部网表，不接收主审推理；支持单模型日常直通与多模型多数决共识/分歧裁决并输出证据复核报告 | 已完成 (M5) | `src/boardlink/context.py`, `src/boardlink/adjudicator.py`, `src/boardlink/reviewers/`, `docs/evidence/case3_mixed_signal/review_*.json`, `docs/evidence/case3_mixed_signal/report.md` |
| **G5** | 嘉立创 EDA CLI 写回与闭环复验 | 15% | 调用 `lceda-pro` CLI 在出错工程接插件旁真实写回深红/橙红审查标注，修改后原理图 `.esch2` 全数通过 `format validate`，且支持 `--clean` 一键幂等清除 | 已完成 (M5) | `src/boardlink/eda_cli/`, `docs/evidence/case1_b2b_mirror/writeback_and_validate.json`, `docs/evidence/case2_fpc_reverse/writeback_and_validate.json`, `docs/evidence/case3_mixed_signal/writeback_and_validate.json`, [docs/evidence/case3_mixed_signal/sch2_before.png](evidence/case3_mixed_signal/sch2_before.png), [docs/evidence/case3_mixed_signal/sch2_after_red_annotations.png](evidence/case3_mixed_signal/sch2_after_red_annotations.png), [docs/evidence/case3_mixed_signal/sch1_after_red_annotations.png](evidence/case3_mixed_signal/sch1_after_red_annotations.png), [完整演示视频（Case 3 全链路实录）](https://github.com/user-attachments/assets/85250120-6add-4cf6-b107-5cd660a02cba) |
| **G6** | Agent Skill 与多厂商兼容复现 | 5% | 提供标准 `SKILL.md` 及零配置 CLI 主流程；在 Case 3 上完成 Google + Anthropic + DeepSeek 双 Harness × 三模型隔离盲审，确定性主流程全案例可跨模型复现 | 已完成 (M5) | `SKILL.md`, `skills/boardlink-audit/SKILL.md`, `docs/evidence/case3_mixed_signal/`, `README.md` |

---

## 二、 标准测试案例验收基准（`cases/`）

| 案例编号 | 双板场景与物理对接方式 | 预设缺陷 / 测试边界（Ground Truth） | 核心验收标准 | 当前状态 | 视觉证据 |
| --- | --- | --- | --- | --- | --- |
| **Case 1** | **核心板 + 扩展底板（双排针直插）**<br/>2×5 排针，`CASE1_1.H1` (Bottom) 面对面扣入 `CASE1_2.H1` (Top)<br/>*（注：相对立项初期 `2×10` 草案精简收敛为更紧凑、同等覆盖奇偶镜像与电源/多总线错位的 `2×5` 实测工程）* | 1. 排针未镜像导致奇偶列整排互换（1↔2..10↔9）<br/>2. `3V3` 与 `GND` 电源对地硬短路 + SPI/UART/I2C 信号错位 | 免配置 `prepare --project` 100% 检出 2 条 `3V3 ↔ GND` 短路，语义层检出奇偶错位与跨总线冲突；CLI 副本写回 8 条 `#D92B2B` 标注，`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 8→0 | 已完成（`docs/evidence/case1_b2b_mirror/`） | CLI 写回校验日志已固化（`writeback_and_validate.json`） |
| **Case 2** | **主板 + 显示子板（FPC 排线）**<br/>10Pin 0.5mm FPC 双上接座（`Board1.FPC1` ↔ `Board2.FPC1`）配同向排线（`same_side`），含 2P 机械耳 | 1. 自动过滤 2P 机械固定耳（`signal_pin_count=10`）<br/>2. `fpc_reversed=true`（1↔10 首尾反转）<br/>3. 反转导致 `3V3` 直连 `GND` 短路（4 条） | 免配置 `prepare --project` 100% 过滤机械耳、识别首尾反转与 4 条电源短路，语义层检出全序首尾反转；CLI 副本写回 10 条 `#D92B2B` 标注，`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 10→0 | 已完成（`docs/evidence/case2_fpc_reverse/`） | CLI 写回校验日志已固化（`writeback_and_validate.json`） |
| **Case 3** | **3.3V STM32 主控板 + 5V PCF8574 外设板（混合信号防呆）**<br/>1×6 单排针（`Board1.H1` ↔ `Board2.H2`）同向直连 | 1. `CTRL_SIG` 3.3V/5V 跨压域直连无电平转换<br/>2. 跨板 I2C（SDA/SCL）两端均漏加上拉电阻<br/>3. `GND`/`3V3`/`LED_DRV` 正常引脚零误报 | 确定性层输出 0 条缺陷（0 误报），三模型 3/3 共识检出 3 条 `CONFIRMED`；CLI 副本写回 6 条 `#D92B2B` 标注，`.esch2` `format validate` 全 `ok: true`，`--clean` 清零 6→0 | 已完成（`docs/evidence/case3_mixed_signal/`） | [docs/evidence/case3_mixed_signal/sch2_before.png](evidence/case3_mixed_signal/sch2_before.png)<br/>[docs/evidence/case3_mixed_signal/sch2_after_red_annotations.png](evidence/case3_mixed_signal/sch2_after_red_annotations.png)<br/>[docs/evidence/case3_mixed_signal/sch1_after_red_annotations.png](evidence/case3_mixed_signal/sch1_after_red_annotations.png)<br/>[完整演示视频（2 分半钟全链路实录）](https://github.com/user-attachments/assets/85250120-6add-4cf6-b107-5cd660a02cba) |
| **Case 4** | **物理接口异常与边界输入防呆**<br/>配对 Pitch 不一致（2.54mm vs 2.0mm / 2.50mm）、Pin 数不匹配、缺 `.epcb2`/`PAD_NET`、候选歧义与 `cases/` 原地写回护栏 | 1. Pitch / Pin 数物理不匹配<br/>2. 非法输入或缺失网表<br/>3. `cases/` 冻结目录原地写回拦截 | **仓库已交付 3 组完整可运行的 `.eprj3` 实机工程（满足官方至少 3 组可运行案例要求）**，Case 4 异常防呆已通过自动化单元测试完整覆盖：`tests/test_geometry.py`（`test_physical_mismatch_rules_pitch_pincount_and_alignment`、`test_pitch_tolerance_boundary_254_vs_250_and_101_vs_100`、`test_missing_epcb2_or_pad_net_raises_clear_error`）、`tests/test_discover.py`（`test_discover_reports_ambiguity_and_prepare_prompts_confirmation`）与 `tests/test_writeback.py`（`test_copy_on_write_and_inplace_cases_guard`） | 单元测试全覆盖（`docs/evidence/pytest_and_doctor.txt`） | — |

---

## 三、 全球主流模型厂商兼容性实测矩阵

> 规则：使用**同一作品版本**验证；Case 1、Case 2、Case 4 的几何投影、机械耳过滤与电源/物理防呆规则由**确定性 Python 引擎保障 100% 跨模型一致**，Case 3 为包含多器件子电路的隐性电气语义零误报基准，已完成双 Harness × 三模型实盘独立盲审。以下如实记录各模型实测覆盖情况：

| 模型厂商 | 模型名称与版本 | 接入方式 | Case 1 (确定性+语义) | Case 2 (确定性+语义) | Case 3 (三模型零误报基准) | Case 4 (物理防呆单测) | 固化证据路径 |
| --- | --- | --- | :---: | :---: | :---: | :---: | --- |
| **Google** | Gemini (Antigravity) | Antigravity 主审 | ✅ 实测通过（4 条写回+清理） | ✅ 实测通过（5 条写回+清理） | ✅ 3/3 共识，0 误报 | ✅ 确定性单测全绿 | `docs/evidence/case1_b2b_mirror/report.md`<br/>`docs/evidence/case2_fpc_reverse/report.md`<br/>`docs/evidence/case3_mixed_signal/review_gemini.json` |
| **Anthropic** | Claude (Antigravity) | Antigravity 空白会话（独立盲审） | ➖ 确定性引擎跨模型一致（未单独跑 LLM 会话） | ➖ 确定性引擎跨模型一致（未单独跑 LLM 会话） | ✅ 3/3 共识，0 误报 | ➖ 确定性单测全绿 | `docs/evidence/case3_mixed_signal/review_claude.json`<br/>`docs/evidence/case3_mixed_signal/report.md` |
| **DeepSeek** | deepseek-chat | DeepSeek Harness（跨平台独立盲审） | ➖ 确定性引擎跨模型一致（未单独跑 LLM 会话） | ➖ 确定性引擎跨模型一致（未单独跑 LLM 会话） | ✅ 3/3 共识，0 误报 | ➖ 确定性单测全绿 | `docs/evidence/case3_mixed_signal/review_deepseek.json`<br/>`docs/evidence/case3_mixed_signal/report.md` |
| *(可扩展更多厂商)* | — | OpenAI 兼容协议 / 本地 `SKILL.md` | 遵循 `SKILL.md` 即可接入 | 遵循 `SKILL.md` 即可接入 | 遵循 `SKILL.md` 即可接入 | — | `SKILL.md`, `src/boardlink/reviewers/dsh.py` |

---

## 四、 视觉与完整演示视频验收

> 2 分半钟完整演示（Case 3 零配置自动配对 → 三模型零误报审查 → 桌面窗口实时深红批注写回 → 一句话一键无痕清理），与上方 3 张实拍对比截图一并完成视觉与演示验收闭环：

https://github.com/user-attachments/assets/85250120-6add-4cf6-b107-5cd660a02cba
