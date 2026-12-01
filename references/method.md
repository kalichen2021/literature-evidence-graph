# 方法、边界与维护

## 方法分工

Agent 阅读全文并作语义判断，脚本只执行可确定化的工作：段落索引、短引匹配、数值邻近提示、否定提示、类型/作用域约束、显式合并、ID 保持、图查询、格式导出和重复性指纹。这样既利用 Agent 的科研阅读能力，又避免把正则匹配当成实体关系抽取。

## 来源与定位规则

1. primary 和 secondary 各自维护 source_id、DOI、title、authors、文件哈希和段落。根级 case 元数据只用于第一篇缺失字段的回填，manifest 可回填两篇缺失字段；DOI URL 与裸 DOI 归一后比较，哈希按不区分大小写的十六进制比较。不得把第一篇元数据传播给第二篇已有字段。
2. material.json 是汇总索引，primary/secondary 同时存在时优先读取后者；secondary-publisher.xml 用于核对线性化公式，不新增第三来源。
3. 短引必须是指定 source_id + paragraph_id 下正文的 NFKC/空白归一化子串。locator_type 固定标为 source_native_paragraph_id，不生成虚假页码。若 manifest 的 source_hash 未指明可核对的参考文件，只记录并标为 source_hash_not_verified，不声称已验证。
4. 同篇 JSON/Markdown/XML 不算跨篇证据。通用材料或方法同名不证明样品、模型实例、数据集或实验条件相同。
5. 未报告、无法判断、来源内冲突、跨来源条件差异和运行失败分别记录。两个 source_id 都必须实际贡献节点证据和边证据，仅登记来源不算完成双论文图谱。

## 数值与极性辅助核对

边 qualifiers 中的数值会展开为字段路径，并在任一有效短引前后各 120 字符的来源段落上下文中查找相同数字或常见千分位表示。未找到时写 `numeric_qualifier_not_near_quote` warning，不自动删除边。正向 outperforms 的短引若在 outperform 邻近位置含 not/never/no，则判为 negation_mismatch 并拒绝；正向 supports/contradicts 的类似情况写 `possible_negation_mismatch` warning，交由 Agent 阅读完整句子。机器只能证明“引文位置存在”和“数值出现在引文附近”，不能证明数值属于同一对象、单位换算正确、关系方向正确或条件匹配；语义方向、条件、单位、样品同一性、否定和转述必须由 Agent 回原文逐条复核。

## 对齐算法

名称与别名经 NFKC、casefold、去非字母数字字符后生成候选。候选只表示 needs_review，绝不自动合并。Agent 必须回原文给出 merge、distinct 或 uncertain 以及两侧来源证据。脚本只执行同 entity_type、同 generic_concept 作用域的显式 merge；distinct 优先于冲突的 merge。合并节点保留 member_node_ids、全部别名和去重证据。

## 查询语义

- neighbors：按有向边筛选 in/out/both，可带 predicate；返回中心及相邻节点和边。
- relation：按主体、客体、谓词筛选；正负极性并存时保持 unresolved，不生成普遍结论。
- path：先用 BFS 确定目标最短深度，再仅沿距离递增层枚举最多 20 条最短路径；不静默推断反向或无向路径。
- search：在实体名称和别名中做大小写不敏感检索；空结果不证明原文否定。

每条查询以 task_requirement 表达任务映射，并以 task_quote 复制 task.md 的实质原文短语；构建和最终门均执行 NFKC/空白归一化精确子串与归一化去重检查。该校验防止无关或占位查询充数，但仍需 Agent 判断问题语义是否匹配。

所有查询由脚本执行，返回子图、证据绑定和 unresolved。模板中的占位 ID 必须替换为实际 canonical 或 member ID。

## 增量与稳定性

增量模式将旧图与新增 delta 合并，优先沿用旧 canonical ID。changes 分类 added、updated、unchanged、removed、merged、conflict_retained；id_redirects 保留被合并旧 canonical ID 的目标。merge 端点经旧 member→canonical 重定向后若相同，说明该决策已在旧图中实施：系统生成 `already_merged` 信息记录，applied=false，并保留 original/canonical 端点；这不是新的 Agent 输入枚举，extraction.schema.json 仍只接受 merge/distinct/uncertain。distinct/uncertain 的自反端点继续报错。语义指纹排除时间戳和实际耗时，用于同输入重复运行比较；它不是科学准确率分数。

## 维护规则与资源边界

修改本体时同步更新 ontology.md、extraction.schema.json、SKILL.md 和验证逻辑；修改输出时同步更新 README 和 self_check.py。每个变更须用双来源、同名不同实例、否定关系、无结果查询和缺失输入做回归测试。机器确定结构、短引位置、数值邻近距离、合并安全约束、输出一致性和指纹一致性；Agent 必须人工确认关系方向语义、条件/单位/样品同一性、否定与转述，以及合并裁决的最终科学判断。脚本单独复制而缺少 SKILL.md 时，self_check 将资源/frontmatter 检查标为 not_run，不得把它写成资源验证通过。提交资源最多 50 个 UTF-8 文本文件，单文件不超过 500 KB，总计不超过 2 MB，不得使用符号链接或预制正式答案。GitHub 附加分需真实公开链接，未提供时不得生成占位 URL。

## 已知限制

自动索引依赖显式段落 ID；扫描 PDF、无 ID 的 JATS 或复杂公式需人工核对。无 ID 文本会被跳过并计数，接管路径是使用环境 PDF/JATS 工具补充真实显式 paragraph_id，或人工整理为带可追溯 ID 的 JSON 后重跑；不自动编号。短引匹配和数值邻近不能证明语义解释正确，预览图也不能替代逐边审查。内部样例只证明软件路径运行，不构成固定官方案例成绩或相对基础 Agent 的实测增益。
