---
name: graphical-abstract
description: 将论文、图表、数据和用户原图整理为一页有证据边界的图形摘要；生成或局部修改分层可编辑 SVG，导出真实 PNG/PDF，并保留主张映射、来源、变更和可读性检查。适用于 graphical abstract、研究摘要图、论文机制与结果一图总结、原图局部修订；不用于无来源的创意海报。
---

# Graphical Abstract

把研究问题、方法、一个核心结果及其证据支持的结论压缩为一页。先判断证据，再绘图；不得用视觉强调补偿证据不足。

## 1. 输入发现与边界

安装后，本 Skill 的根目录为 `/skills/weekly-skill`。所有资源均用相对于该目录的路径，不依赖开发机路径。

1. 读取 `/input/case.json` 和 `/input/task.md`，逐个保留 `case_id`、`output_contract` 的全部字段及题面约束。枚举 `/input` 中实际论文、附件、数据、原图和字体说明；不得根据题名、领域标签或预设文件名补造内容。
2. 在 `/app/work` 建立材料清单，记录文件名、类型、大小、SHA-256、可读性和提取方式。文本、CSV/JSON 可直接读取；PDF 优先使用已有解析文本，否则用 `pdftotext -layout`。图像必须实际查看，SVG 必须解析结构。无法读取时记录具体缺口。
3. 先列检查表：目标画布与阅读顺序、必须保留的信息、允许编辑范围、禁止改动项、需要交付的格式。原图修订从真实原稿副本开始；未获授权不重排整图、不替换数据、不删除限定条件。
4. 将材料判断与确定性绘制分开。模型生成 `/app/work/design.json`；脚本只验证并渲染该文件，不承担科研事实推断。

可运行以下命令生成材料清单并在已有设计时继续渲染：

```bash
python /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --output /app/output \
  --design /app/work/design.json
```

`--design` 可省略；省略时依次查找 `/app/work/design.json`、`case.json` 内联的 `design_spec` 或 `graphical_abstract`。三者均无时，只输出材料清单和 `result.json`，状态为 `needs_input`，不得生成无依据的图。

## 2. 先建立候选主张与证据

在绘图前，把候选主张写入 `design.json` 的 `claims`。每项必须包含：

- 稳定 `id`、准确 `text`、`relation`（`causal`、`associational` 或 `descriptive`）；
- `evidence`：来源 `source_id`、页码/图表/数据行列等 `locator`，以及与原文一致的数值、方向、单位、组别和不确定度；
- `limitations`：适用人群、实验条件、代理指标、样本量、统计不确定性或尚未验证的环节；
- `selected`、`selection_reason`；未选项目另写 `tradeoff_reason`，说明因证据较弱、偏离研究问题、信息重复或画布限制而未突出。

只选择一个有证据的主结果作为视觉中心。相关性设计使用“相关/关联”等表述；只有在材料明确支持识别假设与因果结论时才使用因果语言。区分实测数据、作者推断和绘图示意；示意元素在图内或备注中标记 `示意`，不得伪装成数据。

使用稳定 ID 连接 `来源 → evidence → claim → SVG 图元 → 图例/备注`。完整映射由脚本写入 `claim_map.json`，候选取舍无需全部挤入画布。

## 3. 设计与绘制

### 3.1 一页阅读顺序

默认顺序为 `研究问题 → 方法 → 核心结果 → 结论`。核心结果占据最大证据面板；方法与结论服务于该结果，不堆砌论文全部内容。保留：

- 比较方向及其语义，不能仅凭红绿或长短判断；
- 数值量纲、组别名称、比例尺、刻度、图例与必要的不确定度；
- 与结论同范围的限定条件，避免把局部条件扩大为普遍结论。

`primary_visual.kind` 为 `bar` 时，数值仅来自选中主张的 `evidence.visual`。`scale.min/max/ticks`、`unit`、`groups` 和 `direction` 必填；柱高、数值标签和图例共用同一组映射。`qualitative` 仅用于有来源但不适合数值绘图的结果。

### 3.2 分层与可编辑性

自动生成图的 SVG 使用 `layer-background`、`layer-structure`、`layer-methods`、`layer-evidence`、`layer-conclusion`、`layer-annotations`。文字保留为 SVG 文本，柱、线、箭头和标记保持独立对象并带稳定 ID；不得把整页栅格化后嵌入 SVG。

图例和图形共用 `group.id → color/label` 映射。数据图元带 `data-claim-id`、`data-source-id` 和 `data-group-id`，便于追踪与后续修改。

### 3.3 原图局部改动

当任务要求修改原图时，设置 `mode: "edit_source"` 并提供 `source_svg.path` 与 `source_svg.edits`。支持：

- `set_text`：修改指定对象文字；
- `set_attribute`：修改白名单内的位置、尺寸、颜色、线宽、字体或路径属性；
- `remove`：删除明确授权的对象。

每项编辑必须提供 `target_id`、`reason`、`claim_id` 和 `source_id`。脚本只定位这些 ID，核对非目标对象未变，保留原稿副本、实际前后值、理由和回退信息。若数值改变，同步检查对应标签、比例尺、图例、主张与结论；不得只改柱子而保留旧数值。原图是位图、无法解析或目标 ID 不唯一时，不猜测坐标覆盖，转为人工确认。

## 4. 导出与复核

尽早保存首版及 `result.json`，再复查和修复。标准输出为：

- `graphical_abstract.svg`：分层可编辑主文件；
- `graphical_abstract.png`：由最终 SVG 实际导出的目标尺寸位图；
- `graphical_abstract.pdf`：由最终 SVG 实际导出的单页 PDF；
- `graphical_abstract_thumbnail.png`：长边不超过 400 px 的真实缩略图；
- `claim_map.json`、`validation_report.json`、`source_audit.json`、`edit_log.json`；
- `result.json`：完整保留 `case_id` 和原始 `output_contract`，另记文件、来源、状态、局限、不确定性、版本、变更和人工确认事项；原图编辑还输出 `original_source.svg`。

自动检查包括：契约字段、来源定位、唯一对象 ID、分层、文本可编辑性、数值/单位/组别/方向/比例尺/图例联动、目标尺寸、PNG 非空、PDF 页数与文本、元素裁切和文本框重叠。关键标题、主结果和结论另按缩略图尺寸估算字号并检查对比度；必须同时查看目标 PNG 与缩略图，自动检查通过不等于科学内容正确。

## 5. 缺证与失败降级

- **结果缺证**：选中主张设 `status: "missing_evidence"`，删除数值图或改为证据缺口占位，不显示杜撰的方向、柱高、比例尺或显著性。脚本输出 `degraded` 状态，图中明确写“证据不足，不展示数值或方向”，保留可核实的研究问题、方法和限定。
- **材料缺失或冲突**：在 `result.json` 区分 `needs_input`、`degraded` 和 `failed`，记录冲突来源及无法判定项；不得静默选择一个方便解释。
- **导出依赖缺失**：保留分层 SVG、主张映射和检查记录；PNG/PDF 标为未生成并列出安装依赖，绝不以改扩展名、空白文件或截图冒充导出。
- **局部编辑失败**：保留原稿和失败日志，不交付看似成功但未核对的修改稿。
- **自动复核失败**：先修复布局、映射或导出；不能修复时标出受影响检查并请求人工确认，不宣称已完成。

## 6. 脚本接口与依赖

Python 3.10+；PNG/PDF 导出需要 `CairoSVG>=2.7,<3`，位图检查需要 `Pillow>=10,<13`，PDF 结构检查推荐 `PyMuPDF>=1.24,<2`。安装：

```bash
python -m pip install -r /skills/weekly-skill/requirements.txt
```

PDF 文本抽取使用可选的 Poppler `pdftotext`。脚本探测 Microsoft YaHei/SimHei、PingFang SC 或 `fc-list :lang=zh` 提供的本地中文字体，并将实际选择写入清单；只检测到 Arial/DejaVu Sans 而设计包含中文时判定字体检查失败。完整字段见 `references/design.schema.json` 和 `references/design_guide.md`。

仅渲染已有设计：

```bash
python /skills/weekly-skill/scripts/render_ga.py \
  --design /app/work/design.json --work /app/work --output /app/output
python /skills/weekly-skill/scripts/check_outputs.py \
  --design /app/work/design.json --output /app/output
```

最小合成输入见 `examples/minimal_design.json`，其中数值仅演示接口。预期输出为一张 1200×675 的 SVG/PNG/PDF、缩略图及四份 JSON 记录；主面板显示两个明确标注为合成的组别，不代表任何真实研究结论。

完成前检查 `result.json` 中每个契约交付物是否存在、路径可打开、来源与状态一致，并记录实际执行和未验证项。无真实对照时，不报告得分、提速或增益数值。
