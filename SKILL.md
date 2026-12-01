---
name: literature-evidence-graph
description: "Build and verify a queryable evidence-bound knowledge graph from multiple scientific papers. Trigger for literature knowledge graph construction, cross-paper entity/relation extraction, alias alignment with merge/non-merge decisions, JATS paragraph provenance, graph queries, incremental paper updates, or GraphML/CSV/JSON export. Reads actual case files and never substitutes prepared answers."
---

# Literature Evidence Graph

将实际论文材料转换为可查询、可回查、可增量更新的证据图谱。Agent 负责科研语义阅读与关系判断；脚本负责确定性的证据校验、对齐约束、真实查询、稳定 ID、导出与质量门。

## 适用条件与事实边界

- 必须读取 `/input/case.json`、`/input/task.md`、`corpus-manifest.json`、两篇实际正文及用户问题；路径不同时采用用户提供的等价路径。
- `material.json` 是两篇段落的汇总索引，不是第三篇论文；primary/secondary 文件同时存在时优先使用二者。原始 XML 仅用于核对线性化公式，不新增来源。
- 根级 DOI/title/authors 属于第一篇，不得套到第二篇。每篇使用独立 source_id，并核对 manifest 的 DOI、作者、哈希和许可。
- 本题位置是组织方 JATS `paragraph_id`，不是 PDF 页码。没有 PDF 页码时不得把自建页面称为原论文页码，不推断未提供的图像像素、补充附件或底层实验数据。
- 不得根据领域标签、文件名或模型常识补造实体、关系、数值、阴性结论或平台分数。

## 路径与依赖

评测安装目录为 `/skills/weekly-skill`，工作目录为 `/app/work`，实际交付目录为 `/app/output`。始终使用绝对脚本路径，不依赖当前目录。核心脚本只需 Python 标准库；SVG/PNG 预览需要 Matplotlib 3.8+，安装方式见 `README.md` 和 `requirements.txt`。

## 执行流程

### 1. 识别合同并建立语料索引

先记录 `case.json.output_contract` 的全部字段及 task.md 的实体、关系、查询和交付要求，再运行：

```bash
python /skills/weekly-skill/scripts/kg.py inspect --input /input --output /app/work/corpus-index.json --result-output /app/output
```

检查索引中的两个 source_id、段落数、skipped_paragraph_count、skip_reason_counts 和 warnings。无显式 paragraph_id 的文本会被跳过并给出人工接管说明；不得为了让构建继续而自动编号。inspect 会立即在 `/app/output` 写入 `unable_to_judge + in_progress` 的 result.json 骨架；固定双论文缺源、空段落、manifest 不一致或许可缺失会标为失败并以非零码停止后续构建。随后阅读 primary-material.json 与 secondary-material.json 全文，而非只看索引或文件标签；如正文内联公式不清楚，回查对应原始 XML。若材料缺失或索引为空，明确区分材料缺失、无法解析和运行失败，并保留部分结果。

### 2. 逐篇抽取并尽早保存

按 `/skills/weekly-skill/schemas/extraction.schema.json` 编写 `/app/work/extraction.json`。先保存覆盖任务核心对象和关键结论的最小合法版本，再补充高价值节点/边。最小抽取和三个有效查询形成后立即执行一次步骤 5–7，在最终目录留下 partial，再迭代丰富。将 900 秒视为硬上限：在预计预算 70% 前完成首次 build，并预留最后 15% 用于 render、self_check 和回读，不得只保存 work 中间稿。中间文件放 `/app/work`，不得放入提交资源。

实体优先覆盖 researcher、material、material_instance、method、model_instance、task、metric、dataset、conclusion，按原文需要增删，不为凑类型创建不存在对象。详细定义和关系方向见 `references/ontology.md`。

每个实质节点必须有：

- 唯一、可读的 `node_id`，建议使用论文前缀；原文支持的 `name`、`aliases`。
- 正确的 `entity_type` 与 `scope`：`generic_concept`、`study_specific` 或 `instance`。
- 至少一条 `source_id + paragraph_id + quote` 证据；quote 是该段落的原文短引。

每条边必须有 subject、predicate、object、`polarity`、`claim_status`、`evidence_strength`、qualifiers 和证据。数值、单位、样品、数据集划分、模型版本和实验条件留在各来源自己的 qualifiers 中，不得合成跨篇统一结论。

### 3. 跨篇对齐与冲突

对共享规范化名称/别名的跨篇候选逐项回原文裁决，不允许脚本自动合并：

- `merge`：仅限同 entity_type、同为 generic_concept；理由和证据覆盖两侧来源。
- `distinct`：同名但不同对象，尤其物理样品、模型实例、数据集、研究特定结论；写明不可合并证据。
- `uncertain`：证据不足以决定；保留候选与人工接管点，不强行归一。

相同通用方法/材料术语不表示相同物理样品、模型实例、数据集或条件。同篇 JSON/Markdown/XML 不算跨篇证据。来源内矛盾与不同条件下的差异分别写入 conflicts，引用具体 edge_id 并保留双方；未报告与无法判断写入 uncertainties，并绑定原文证据。若完整阅读后确无跨篇候选或不确定性，分别在 extraction 顶层写 `alignment_status: no_cross_paper_candidates` 或 `uncertainty_status: none_identified`，不得为通过检查而凑记录。

### 4. 编写真实查询

根据 task.md 和实际图节点编写至少 3 个查询到 `/app/work/queries.json`，格式见 `schemas/queries.schema.json` 和 `assets/queries.template.json`。每个查询必须有非空 question、唯一的 `task_requirement`（对应任务中的具体问题）、从 task.md 逐字复制的 `task_quote`、合法类型和参数；task_quote 经 NFKC/空白归一化后必须是 task.md 的精确子串，且各查询不得重复。缺参数、未知类型、REPLACE/TODO/PENDING 占位、task_quote 不匹配或重复任务映射均判为 invalid，不计入三个查询；三个全空 no_result 也不能替代有证据的查询覆盖。按任务选择 neighbors、relation、path、search，优先覆盖跨篇差异、关系方向/条件和可追溯路径。模板占位 ID 必须替换为实际 canonical ID 或 member_node_ids，不得手写查询答案。

### 5. 构建、校验和导出

```bash
python /skills/weekly-skill/scripts/kg.py build --corpus /app/work/corpus-index.json --extraction /app/work/extraction.json --queries /app/work/queries.json --output /app/output --case /input/case.json
```

脚本校验节点/边/辅助记录证据，执行查询并生成 graph.json、graph.graphml、nodes.csv、edges.csv、graph.md、query-results.json、result.json 和 validation-report.json。build 后状态至多为 `partial + built_pending_quality_gate`，只有后续 self_check 通过才转为 success。无有效证据的节点/边不得入图；校验失败的负向关系也不能保留。

若原 output_contract 含标准字段以外的字段，在 `/app/work/result-overrides.json` 中根据实际结果逐字段填写，并添加 `--overrides /app/work/result-overrides.json`。只允许 output_contract 声明的新增字段；点号路径会递归写入嵌套对象。null、空白字符串和空集合占位不视为完成（合法的空 uncertainties/conflicts 等需另有明确状态），0 和 false 是合法值。case_id、status、run_status、graph、queries、sources、uncertainties、alignments、conflicts、changes、artifacts、validation、run 等核心字段受保护，不能覆盖。

### 6. 渲染真实预览

```bash
python /skills/weekly-skill/scripts/render.py --graph /app/output/graph.json --output-prefix /app/output/graph-preview
```

生成可编辑 SVG 与真实 PNG。图仅用于浏览；逐节点/逐边复核仍以 graph.md 和 query-results.json 为准。大图的截断节点策略必须查看标题说明，不得把预览截断当作完整图谱。

### 7. 独立质量门与回读

```bash
python /skills/weekly-skill/scripts/self_check.py --output /app/output --case /input/case.json
```

若质量门失败，回到实际原文和 extraction 修复后重跑，不得直接修改质量报告。人工抽查每个 merge/distinct、定量边、否定边、转述边及至少一个查询子图。脚本会在 qualifiers 数值未出现在有效短引前后 120 字符内时写 `numeric_qualifier_not_near_quote` warning，并对 supports/contradicts 的邻近否定写 `possible_negation_mismatch` warning；正向 negated outperforms 会被拒绝。所有此类 warning 均须回原文复核，不得为消除 warning 而修改原文或编造数值。NFKC/空白归一化短引匹配只证明引文位置存在，数值邻近只证明相应数字出现在局部上下文中；二者均不证明关系方向、单位、样品同一性、条件或否定解释正确。

同输入重复运行可用 `--repeat /path/run2 /path/run3` 比较排除时间戳和耗时后的语义 SHA-256；未提供 repeat 时报告 not_run，不算已验证重复性。该指纹只表示一致，不表示科学准确；基础 Agent 对照增益只报告平台实际测量结果。

### 8. 增量更新

新增论文时保留旧 graph.json，针对新论文写 delta extraction，并运行：

```bash
python /skills/weekly-skill/scripts/kg.py build --corpus /app/work/corpus-index.json --extraction /app/work/secondary-delta.json --previous-graph /app/work/previous-graph.json --queries /app/work/queries.json --output /app/output --case /input/case.json
```

旧节点和边自动带入，旧 canonical ID 优先保持；changes 分类 added、updated、unchanged、removed、merged、conflict_retained，id_redirects 保留旧 canonical ID 的合并去向。若 delta 的 merge 两端经旧 member→canonical 重定向后已经相同，系统只写 `already_merged` 信息记录并保留原始/canonical 端点，不报非法端点；distinct/uncertain 自反仍是错误。全量重建不要把完整 extraction 误当 delta。增量后同样执行 render 和 self_check。

## 状态与异常处理

- `success`：合同完整且质量门通过；`partial`：保留部分已验证结果并列出限制；`unable_to_judge`：材料不足以形成科学结果。
- `run_status: failed`：软件或输入运行失败，另写 manual_handoff；不得与“论文未报告”混同。
- 单篇或单条证据失败时尽量保留其他有效内容。缺文件、坏 JSON、未知来源、段落错配、非法枚举和查询错误均须显式记录；损坏旧图不得信任，已有产物标记可能过期。
- 渲染失败写 render-error.json 并降级主结果；质量门失败同步降级 graph.json、result.json 和 validation-report.json，不得保留虚报 success。
- 查询 `no_result` 表示当前图中无匹配，不是原文否定；`unresolved` 表示有结果但仍存在冲突、间接性或路径边界。

## 交付前最后检查

确保 `/app/output/result.json` 含原 case_id、全部原 output_contract 字段、主图谱、至少 3 个实际查询、来源、不确定性、对齐/冲突和变更记录。确保 SVG/PNG 真实存在，资源不超过 50 个 UTF-8 文本文件、单文件 500 KB、总计 2 MB，且无符号链接。最小合成接口示例、维护信息和限制见 README.md；不要提交开发样例或正式测试预制答案。
