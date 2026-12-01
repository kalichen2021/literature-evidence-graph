# literature-evidence-graph

将两篇或更多科研论文转换为带逐段证据的知识图谱，执行真实查询，并导出 JSON、GraphML、CSV、Markdown、SVG 与 PNG。语义抽取由加载 Skill 的 Agent 完成；脚本不生成科研结论，而负责证据校验、显式对齐、查询、增量更新和质量门。

## 适用范围

- 已针对赛题修订输入设计：`primary-material.json`、`secondary-material.json`、`material.json`、`corpus-manifest.json`，以及可选的原始 JATS XML。
- `material.json` 只是汇总索引；存在 primary/secondary 文件时不会重复计为第三篇论文。
- 位置标识使用源文件的组织方 JATS `paragraph_id`，不虚构 PDF 页码。
- 当前自动索引面向含显式段落 ID 的 JSON。只有 PDF 或缺少段落 ID 的材料需先用环境 PDF/JATS 工具转换并人工核对，不能伪造定位。无 ID 文本会跳过；`corpus-index.json` 的 `skipped_paragraph_count`、`skip_reason_counts` 和 warnings 给出数量与接管路径。最小改造是保留原 `source_id`，依据原始 JATS ID 或经人工核验的稳定段落定位，将文本整理为 `paragraphs: [{paragraph_id, text}]` 后重跑 inspect。脚本不自动按 1、2、3 编号，因为自动序号不能冒充来源原生定位，也可能在文本变化后失效。

## 依赖与安装

- Python 3.10+；核心构建、查询和自查仅使用标准库。
- 图预览使用 Matplotlib 3.8+（开发验证版本 3.11.2）。安装到当前环境：`python -m pip install -r /skills/weekly-skill/requirements.txt`。评测环境若已提供兼容版本，无需重复安装。
- 所有资源均为相对 Skill 根目录引用的 UTF-8 文本，无个人路径、网络服务或私有数据依赖。

## 一次完整调用

```bash
python /skills/weekly-skill/scripts/kg.py inspect \
  --input /input \
  --output /app/work/corpus-index.json \
  --result-output /app/output

# Agent 阅读全文后编写 extraction.json、queries.json；可选 result-overrides.json。
# inspect 已先写 unable_to_judge/in_progress 骨架；最小抽取后尽早运行 build。
# build 只给 partial/built_pending_quality_gate，self_check 通过才转为 success。
python /skills/weekly-skill/scripts/kg.py build \
  --corpus /app/work/corpus-index.json \
  --extraction /app/work/extraction.json \
  --queries /app/work/queries.json \
  --overrides /app/work/result-overrides.json \
  --output /app/output \
  --case /input/case.json

python /skills/weekly-skill/scripts/render.py \
  --graph /app/output/graph.json \
  --output-prefix /app/output/graph-preview

python /skills/weekly-skill/scripts/self_check.py \
  --output /app/output \
  --case /input/case.json
```

`self_check.py` 默认把脚本父目录的父目录作为 Skill 根目录；也可用 `--skill-root /path/to/skill` 显式指定。若只复制脚本而根目录没有 SKILL.md，frontmatter 与资源检查标为 not_run，不会中断图谱结果检查；这不等于提交资源已经验收。

若没有额外合同字段，省略 `--overrides`。查询也可用 `kg.py query --graph ... --queries ... --task /input/task.md --output ...` 独立重跑。至少提供 3 个与实际任务和实际 canonical/member ID 对应的查询；每项以唯一 `task_requirement` 映射任务问题，并复制唯一、精确的 `task_quote` 供 task.md 校验。缺参数、非法类型、模板占位符或 task_quote 不匹配会判为 invalid，不能充数。

## 输入与输出

`extraction.json` 的字段和枚举见 `schemas/extraction.schema.json`，查询格式见 `schemas/queries.schema.json`。每条节点/边证据包括 `source_id`、`paragraph_id`、逐字短引 `quote`；构建脚本执行 NFKC 与空白归一化后的子串校验，并在输出中保留原始短引。

| 产物 | 内容 |
|---|---|
| `result.json` | case_id、状态、完整图谱、实际查询、来源、不确定性、对齐、冲突、变更、合同校验 |
| `graph.json` / `graph.graphml` | 可编程图谱与有向 GraphML 导出 |
| `nodes.csv` / `edges.csv` | 可复用表格，证据以 JSON 字段保留 |
| `graph.md` | 逐节点、逐边原文证据报告 |
| `query-results.json` | 每个查询的结果子图、证据绑定、状态和 unresolved |
| `graph-preview.svg` / `.png` | 可编辑矢量图及真实渲染预览；超过 40 节点时明确标注仅显示最高度节点 |
| `validation-report.json` / `quality-report.json` | 构建校验与独立质量门结果 |

## 增量更新

```bash
python /skills/weekly-skill/scripts/kg.py build \
  --corpus /app/work/corpus-index.json \
  --extraction /app/work/secondary-delta.json \
  --previous-graph /app/work/previous-graph.json \
  --queries /app/work/queries.json \
  --output /app/output \
  --case /input/case.json
```

增量模式的 extraction 是新增论文 delta，旧节点和边由 previous graph 带入；全量重建时不要重复传入旧图。旧 canonical ID 优先保留；合并旧节点时输出 `id_redirects`，所有新增、更新、不变、删除和冲突写入 `changes`。delta 中重复提交的跨篇 merge 若重定向后两端已是同一 canonical，会以 `decision=already_merged`、`applied=false`、`rejection_reason=already_merged_canonical` 留痕，不再产生非法端点错误；`original_left_node_id`、`original_right_node_id` 与 canonical 端点均可复核。distinct/uncertain 不得借此绕过自反异常。

## 最小合成接口示例（非正式案例结果）

示意输入为两篇 JSON，各含独立 `source_id` 及 `paragraphs: [{paragraph_id, text}]`；任务要求构建图谱并执行三个查询。调用上述 inspect → build → render → self_check。示意输出结构如下，仅说明接口，不是正式测试答案：

```json
{
  "case_id": "synthetic-demo",
  "status": "partial",
  "graph": {"nodes": [], "edges": []},
  "queries": [],
  "sources": [],
  "uncertainties": [],
  "changes": []
}
```

实际成功结果的 nodes/edges/queries 不得为空；上例空数组仅用于展示字段名称，不能通过质量门。

## 失败处理与自查

缺失文件、坏 JSON、未知来源、短引不匹配和非法枚举会记录错误；无有效证据的节点/边不会入图。数值 qualifiers 若未出现在有效短引前后 120 字符内，会记录 `numeric_qualifier_not_near_quote` warning；supports/contradicts 的邻近否定会记录 `possible_negation_mismatch` warning，正向 negated outperforms 则拒绝入图。warning 会进入 validation-report 和 quality-report，须由 Agent 回原文核查，不能被解释为语义校验已通过。可恢复时保留其他内容并标为 partial，不可判断时为 unable_to_judge。运行失败另标 `run_status: failed` 与 manual_handoff，不与“论文未报告”混同。查询 no_result 也不等于原文否定。self-check 是最终状态同步器：失败会把 graph、result、validation 同步降级；未提供 repeat 时重复性检查为 not_run。

重复运行时将另外两次输出目录传给 `self_check.py --repeat /path/run2 /path/run3`，比较排除时间戳和耗时后的语义 SHA-256。该一致性不能替代科学正确性；最终仍须抽查原文中的实体、方向、条件、否定和转述。

## 维护与限制

版本 1.3.0。本体与方向约束见 `references/ontology.md`，方法和维护规则见 `references/method.md`。自动短引校验只能证明引文存在于指定段落，数值邻近检查只证明数字位于短引局部上下文，均不能单独证明 Agent 的关系解释正确；平台固定案例的基础 Agent 对照增益也只能以平台实际结果为准。`run.build_runtime_seconds` 只覆盖确定性 build，不包括 Agent 阅读、渲染或质量门，不能冒充全流程效率。

维护记录（1.3.0）：

1. 修复增量重复 merge 的 canonical 自反误报，保留原始与重定向端点；验收使用本文“增量更新”命令，并检查 validation-report 不再出现 `invalid_alignment_endpoint`。
2. `self_check.py` 新增可选 `--skill-root`；隔离脚本验收命令为 `python self_check.py --output /app/output --case /input/case.json --skill-root /path/to/isolated-root`，缺 SKILL.md 时相关检查应为 not_run。
3. 新增数值邻近与强关系否定提示；验收用真实短引配合错误数值 qualifiers 运行 build/self_check，再检查两份报告的 `numeric_qualifier_not_near_quote` warning。
4. inspect 新增无 ID 跳过统计和接管说明；验收用含无 ID text 的 JSON 运行本文 inspect 命令，检查 skipped_paragraph_count、skip_reason_counts 且未生成新 ID。
5. GitHub 公开作品链接统一记录在提交根目录 `GITHUB_URL.txt`；提交前须确认未登录即可打开并定位到本作品。缺交或链接无效时，GitHub 附加项为 0，其他评分项仍按原规则计分。
