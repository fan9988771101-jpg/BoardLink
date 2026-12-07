# `.eprj3` 工程格式实测解剖笔记（Schema Notes）

> **实测样本**：`samples/liion_555_demo/`（嘉立创 EDA 专业版 `v4.1.126.e878aa07` 导出的真实 `.eprj3` 文件夹工程，原工程名 `锂电池555呼吸灯板`）  
> **权威校验来源**：本地安装版 `lceda-pro doc format --class-name <Type>`（`v4.1.126`）与样本文件实测比对。

---

## 1. 文件夹化 `.eprj3` 工程目录布局

`.eprj3` 不是压缩包，而是明文文件夹工程（编辑器与磁盘双向同步）：

```text
<ProjectName>/
├── <ProjectName>.eprj3          # 工程清单 JSON（name、format="folder"、profile.schematics/sheets/pcbs）
├── sch/
│   └── <SchematicName>/
│       ├── <SheetName>.esch2    # 原理图页记录流（含内嵌 SYMBOL / FOOTPRINT / DEVICE / SCH_PAGE 块）
│       └── <SchematicName>.ecfg # 原理图规则配置
├── pcb/
│   └── <PcbName>.epcb2          # PCB 记录流（含内嵌 FOOTPRINT / PCB 块）
└── panel/
    └── <PanelName>.epan2        # 拼板记录流
```

---

## 2. `.esch2` / `.epcb2` 记录流与墓碑回放规则

每个 `.esch2` / `.epcb2` 文件由按行排列的管道分隔 JSON 记录组成（LF 换行）：

- **有效记录**：`{"type":"<TYPE>","ticket":<N>,"id":"<ID>"}||{...JSON载荷...}|`
- **墓碑（已删除）记录**：`{"type":"<TYPE>","ticket":<N>,"id":"<ID>"}|||`（中间载荷为空）
- **文档分块**：每遇一条 `{"type":"DOCHEAD",...}||{"docType":"...","uuid":"..."}|` 即开启新文档块：
  - `.esch2` 中常见 `docType`：`SYMBOL`、`FOOTPRINT`、`DEVICE`、`SCH_PAGE`
  - `.epcb2` 中常见 `docType`：`FOOTPRINT`、`PCB`
- **回放规则**：在每个 `DOCHEAD` 块内，按文件顺序以 `(type, id)` 为键回放；若遇到载荷为空的 `|||` 记录，必须从当前活跃集合中删除该键，否则会误读已删除的历史残留元件。

---

## 3. 核心字段实测路径对照表（严禁猜测，全部经样本实测）

| 审查所需字段 | 所在文件 | `DOCHEAD.docType` | 记录 `type` & 关联键 | 精确字段路径与取值说明 |
| --- | --- | --- | --- | --- |
| **工程名称** | `*.eprj3` | JSON 根对象 | — | `manifest["name"]`（如 `"锂电池555呼吸灯板"`） |
| **接插件位号（Designator）** | `sch/*/*.esch2` & `pcb/*.epcb2` | `SCH_PAGE` / `PCB` | `ATTR`（`data.parentId == comp_id` 且 `data.key == "Designator"`） | `data.value`（如 `"J1"`、`"J2"`；注意网络标号/电源符号可能为 `null`，需过滤空值） |
| **器件名（DeviceName）** | `sch/*/*.esch2` & `pcb/*.epcb2` | `SCH_PAGE` / `PCB` / `DEVICE` | `COMPONENT` | `data.attrs["DeviceName"]`（线格式为 JSON 字符串，如 `'{"name":"TYPE-C-31-M-17",...}'`）；或对应 `DEVICE` 块 `META.title` |
| **封装名（Footprint）** | `pcb/*.epcb2`（主） / `sch/*/*.esch2` | `PCB` → `FOOTPRINT` | `PCB` 中 `ATTR(parentId=comp_id, key="Footprint")` → 查 `FOOTPRINT` 块 `uuid` | `FOOTPRINT` 块的 `META.title`（如 `"USB-C-SMD_10P-P1.00-L6.8-W8.9"`、`"CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN"`）；或 `COMPONENT.attrs["FootprintName"]` |
| **引脚号（Pin Number）** | `pcb/*.epcb2`（焊盘） & `sch/*/*.esch2`（符号） | `FOOTPRINT` / `SYMBOL` | PCB：`PAD`；SCH：`PIN` + `ATTR(parentId=pin_id, key="Pin Number")` | PCB `PAD`：`data.num`（字符串，如 `"1"`～`"6"`，屏蔽壳焊盘常为 `"0"`）；SCH `ATTR`：`data.value` |
| **引脚名与电气类型（Pin Name / Pin Type）** | `sch/*/*.esch2` | `SYMBOL`（通过 `SCH_PAGE` 中 `ATTR(key="Symbol")` 的 `uuid` 关联） | `ATTR(parentId=pin_id)` | `key == "Pin Name"` → `data.value`（如 `"B12"`、`"CC1"`、`"BAT"`）；`key == "Pin Type"` → `data.value`（如 `"IN"`、`"Undefined"`） |
| **关联网表（Net Name）** | `pcb/*.epcb2`（权威解算结果） | `PCB` | `PAD_NET`（键式 `id`：`["PAD_NET","<comp_id>","<padNum>","<padLocalId>"]`） | `data.padNet`（如 `"VBUS_5V"`、`"CC1"`、`"VBAT"`、`"GND"`，未连线为 `""`） |
| **PCB 贴装层（Top/Bottom）** | `pcb/*.epcb2` | `PCB` | `COMPONENT` | `data.layerId`（依据 `ELayerCode`：`1` = `TOP` 顶层铜层，`2` = `BOTTOM` 底层铜层，`12` = `MULTI` 多层焊盘） |
| **PCB 旋转角度（Rotation）** | `pcb/*.epcb2` | `PCB` | `COMPONENT` | `data.angle`（角度制，**逆时针为正**，如 `0`、`90`、`180`、`270`） |
| **器件原点与焊盘局部坐标 `(x, y)`** | `pcb/*.epcb2` | `PCB` + `FOOTPRINT` | `PCB` `COMPONENT` + `FOOTPRINT` `PAD` | 器件原点：`COMPONENT.x`、`COMPONENT.y`（**单位：1 mil = 0.0254 mm**）；焊盘局部原点：`PAD.centerX`、`PAD.centerY`（**单位：1 mil**）、`PAD.padAngle`（逆时针度） |

---

## 4. 坐标系与板级焊盘坐标变换实测验证

通过实测 `samples/liion_555_demo/pcb/PCB1.epcb2` 中 `SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL`（Pin 1 `(-75, -102.36)` → Pin 4 `(75, -102.36)` → Pin 5 `(75, 102.36)` → Pin 8 `(-75, 102.36)`）与 `CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN`（Pin 1 与 Pin 2 间距实测精确等于 `2.000 mm`），并与 `doc format --class-name TPcbBase` 交叉核验：

1. **单位**：`.epcb2` 中全部坐标与长度单位严格为 **`1 mil = 0.0254 mm`**（不同于 `.esch2` 的 `0.01 inch`）。
2. **坐标轴**：右手笛卡尔坐标系（X 向右、Y 向上），`angle` **逆时针为正**。
3. **局部到板级变换公式**：
   - 当器件位于顶层（`layerId == 1`）：$(x_l, y_l) = (\text{centerX}, \text{centerY})$
   - 当器件位于底层（`layerId == 2`）：先沿局部 Y 轴水平镜像 $(x_l, y_l) = (-\text{centerX}, \text{centerY})$
   - 再逆时针旋转 $\theta = \text{angle}$ 并平移至器件原点：
     $$X_{\text{mm}} = \big(x_{\text{comp}} + x_l \cos\theta - y_l \sin\theta\big) \times 0.0254$$
     $$Y_{\text{mm}} = \big(y_{\text{comp}} + x_l \sin\theta + y_l \cos\theta\big) \times 0.0254$$
4. **机械耳/屏蔽壳焊盘注意**：真实连接器（如样本中的 `J1` Type-C 有 4 个 `num="0"` 屏蔽脚，`J2` PH 座有 2 个未连网机械固定脚 `num="3","4"`）在估算 Pitch 时必须排除屏蔽脚与空网机械焊盘，否则会把 2.00mm Pitch 误算为机械耳跨距（6.304mm）。
