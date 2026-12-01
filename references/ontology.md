# 实体、关系与证据本体

## 实体与作用域

| 类型 | 定义 | 典型实例 |
|---|---|---|
| researcher | 论文明确出现的作者或研究群体 | 具体作者、课题组 |
| material | 可跨研究复用的材料或物质概念 | 某合金、催化剂 |
| material_instance | 特定实验批次、样品或临床/实验对象 | Batch-A；同名不等于同一样品 |
| method | 通用实验、计算或分析方法 | CPFEM、质谱法 |
| model_instance | 论文特定模型、参数化或校准实例 | Model-A，不与通用方法合并 |
| task | 研究任务、目标或应用问题 | 疲劳抗性、分类任务 |
| metric | 测量或评价指标概念 | fatigue life；数值留在边上 |
| dataset | 明确数据集或划分实例 | Dataset-A |
| conclusion | 论文特定、带条件的结论 | study_specific 节点 |

`generic_concept` 才可由脚本执行跨篇 merge。`study_specific` 和 `instance` 可参与 distinct/uncertain 裁决，但脚本拒绝因别名相同而合并。确需表示同一物理对象时，应由任务提供外部永久标识并扩展规则，而不是绕过该安全约束。

## 有向关系

所有边均为 `subject_id → object_id`，必须含 predicate、polarity、claim_status、evidence_strength、qualifiers 和 evidence。

| predicate | 方向与使用约束 |
|---|---|
| uses | 使用者/方法 → 被使用方法、材料或工具 |
| investigates | 研究者/研究 → 任务或对象 |
| evaluates | 方法/研究 → 被评价任务、材料或指标 |
| based_on | 模型/方法实例 → 其依据的通用方法或数据 |
| calibrated_on | 模型实例 → 校准数据集；不得用于“使用某方法” |
| predicts | 模型实例 → 指标；值、单位、样品、条件写入 qualifiers |
| reports_value | 样品/实验实例 → 指标；不得把不同来源数值合并 |
| measured_on | 材料/方法 → 被测具体实例 |
| compares | 比较主体 → 比较对象；结果和条件写入 qualifiers |
| outperforms | 较优者 → 被比较者；负向命题使用 polarity=negative |
| supports | 证据/结论 → 被支持的命题或对象；强度不可超过原文 |
| contradicts | 命题/结果 → 被反驳命题；需显式矛盾证据，条件不同不自动等于矛盾 |
| has_condition | 对象/关系主体 → 明确条件实体 |

不得仅凭同段共现建立关系。数值、单位、温度、压力、样本、数据集划分、模型版本和适用范围保留在每条边的 qualifiers；不要合并为跨篇统一值。

## 认识状态

- `own_result`：本论文作者报告的本研究观察、计算或结论。
- `reported_by_others`：综述、引文或他人工作的转述；通常 indirect，不得当作本研究验证。
- `hypothesis`：作者提出但尚未由该处证据验证的假设。
- `direct`：短引直接表达该实体或有向关系。
- `indirect`：转述或需要上下文才能确认。
- `inferred`：Agent 推断；必须显式标出，且不能伪装成直接实验事实。

否定词、比较方向和限定条件应与原文一致。图中不存在某边不等于论文证明其否定。
