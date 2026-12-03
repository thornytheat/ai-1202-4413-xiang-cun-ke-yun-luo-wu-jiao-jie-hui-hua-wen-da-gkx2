# 乡村客运落物交接会话问答的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“车里丢东西”，查找当前有效叫法“落物交接”并保留位置。 | lexicon | `src/ruralhandoff/lost_property_terms/contracts.py` `src/ruralhandoff/lost_property_terms/phrases.py` `src/ruralhandoff/lost_property_terms/service.py` | `tests/test_lost_property_terms.py` |
| M2 目录增量与签发 | 规程发行员隔离坏行，签发或恢复乡村客车落物交接规程相关名册。 | stage、publish、restore | `src/ruralhandoff/route_handbooks/contracts.py` `src/ruralhandoff/route_handbooks/changes.py` `src/ruralhandoff/route_handbooks/service.py` | `tests/test_route_handbooks.py` |
| M3 准入和限制 | 公开摘录与班线专用交接手册分别授权。窗口与限制版本按请求时刻读取。 | restrictions | `src/ruralhandoff/route_clearance/contracts.py` `src/ruralhandoff/route_clearance/eligibility.py` `src/ruralhandoff/route_clearance/service.py` | `tests/test_route_clearance.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | handoff | `src/ruralhandoff/clause_discovery/contracts.py` `src/ruralhandoff/clause_discovery/matching.py` `src/ruralhandoff/clause_discovery/service.py` | `tests/test_clause_discovery.py` |
| M5 特征兼容 | 按采样和到达双时点读取复核间隔小时，跨来源对账标注待复核，并提供明确的目录兜底。 | observations | `src/ruralhandoff/handbook_review/contracts.py` `src/ruralhandoff/handbook_review/history.py` `src/ruralhandoff/handbook_review/service.py` | `tests/test_handbook_review.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排附原文段落的落物交接答复，按观测分层排定引文次序并区分可照办与仅供参考。 | handoff | `src/ruralhandoff/answer_spans/contracts.py` `src/ruralhandoff/answer_spans/selection.py` `src/ruralhandoff/answer_spans/service.py` | `tests/test_answer_spans.py` |
| M7 签发和回读 | 生成附原文段落的落物交接答复的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/ruralhandoff/quote_register/contracts.py` `src/ruralhandoff/quote_register/audit.py` `src/ruralhandoff/quote_register/service.py` | `tests/test_quote_register.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/ruralhandoff/lost_property_terms/service.py` | `tests/test_lost_property_terms.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/ruralhandoff/route_clearance/eligibility.py` | `tests/test_route_clearance.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/ruralhandoff/route_handbooks/service.py` | `tests/test_route_handbooks.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/ruralhandoff/clause_discovery/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/ruralhandoff/handbook_review/history.py` | `tests/test_handbook_review.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/ruralhandoff/clause_discovery/service.py` | `tests/test_clause_discovery.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/ruralhandoff/lost_property_terms/phrases.py` | `tests/test_lost_property_terms.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/ruralhandoff/clause_discovery/matching.py` | `tests/test_clause_discovery.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/ruralhandoff/clause_discovery/service.py` | `tests/test_clause_discovery.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/ruralhandoff/quote_register/audit.py` | `tests/test_quote_register.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-55 | 观测过期或格式不合回退默认间隔 | 较小的兜底数值把条文顶到实测正常规程前 | 引文先按 `measured/pending_review/baseline` 分层再比数值 | `src/ruralhandoff/answer_spans/selection.py` | `tests/test_answer_spans.py::TestDecision::test_baseline_cannot_outrank_a_measured_clause` |
| TRAP-56 | 迟到观测回填到查单前的采样点 | 事后到达的读数改变历史引文与读数 | 采样与交付双时点过滤，按原时点重查只见当时版本 | `src/ruralhandoff/handbook_review/history.py` | `tests/test_handbook_review.py::TestSignal::test_late_backfilled_observation_never_changes_the_original_as_of_decision` |
| TRAP-57 | 登记点报正常、别站报超限 | 单边读数直接盖过另一边，争议被静默撤下 | 各来源最新读数超容许差即待复核，双方新读数对齐才撤警示 | `src/ruralhandoff/handbook_review/history.py` | `tests/test_service_entry.py::TestCrossOriginReview::test_dispute_warns_then_aligned_readings_retire_the_warning` |
| TRAP-58 | 班线只剩争议条文可查 | 无实测可照办规程时退回空答案或误称可照办 | 降级 `cited_reference`，保留引文并标注仅供值台参考 | `src/ruralhandoff/answer_spans/selection.py` | `tests/test_service_entry.py::TestCrossOriginReview::test_route_with_only_disputed_clauses_answers_reference_only` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。
