# Journey-6：隔离综合基准用例库

Journey-6 收纳已评审的 755 个用例，并保留原 J2 Case ID、来源范围、源 Case 哈希、执行器类型、基线结果和 J6 映射。生产仍只允许 Journey-3；J1～J5 的 QA 配置未改动。

## 分类

| 能力分类 | 数量 |
|---|---:|
| 文档提取 | 379 |
| 知识库问答 / Memoria | 200 |
| NL2SQL - Spider | 50 |
| NL2SQL - Enron | 53 |
| 文档解析 | 50 |
| Legacy / API | 23 |
| **合计** | **755** |

基线结果为 658 PASS、91 FAIL、4 UNCERTAIN、2 QUARANTINED。文档解析保留原始连续分数，并以 `weighted_score * 100 >= 60` 派生二元 PASS。基线只是历史合并证据，不代表在 J6 下重新执行了 755 题。

## ID 与批次

- 原 J2 ID 按数字排序，依次映射为 `J6-001`～`J6-755`。
- 每题的映射、来源包、原始执行器、Case SHA-256 和基线结果见 `suite.json`。
- 共分为 16 批：前 15 批各 50 题，最后一批 5 题。
- `memoria_feature` 和 `document_parsing` 是源 Runner 的自定义执行器，原值保存在 `journey6.source_executor`；标准加载字段仅用于目录校验，不声称通用 Runner 已支持这些评分器。

## 执行边界

根目录 `suites.json` 中 Journey-6 的 `cases` 故意保持为空，状态为 `import_only`。因此通用 CI 和生产工作流不会自动执行这些导入用例。Memoria、文档解析、NL2SQL 和文档提取仍需各自的专用执行/评分适配器；在适配器接入并明确启用 QA 批次之前，不应把 `cases` 直接加入通用套件。

## 校验

```bash
python3 tools/validate_journey6.py
python3 -m unittest tests.test_journey6_catalog tests.test_catalog_timeouts
python3 -m journey.catalog plan journey-6
```

`tools/import_journey6.py` 保留了一次性迁移的来源选择和重写逻辑。重复导入必须显式提供原工作区路径和 `--apply`；日常使用不需要源工作区。
