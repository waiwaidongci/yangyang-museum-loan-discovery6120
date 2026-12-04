# 社区博物馆可借展件操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `register_museum` | museum_code |
| 2 | `register_museum` | museum_code |
| 3 | `catalog_exhibit` | edition |
| 4 | `catalog_exhibit` | edition |
| 5 | `set_loan_calendar` | revision |
| 6 | `set_loan_calendar` | revision |
| 7 | `record_packing_review` | revision |
| 8 | `discover_exhibits` | object_codes, decision_counts |
| 9 | `explain_search_gaps` | reason_counts |
| 10 | `quote_loan` | decision |
| 11 | `compare_routes` | clear_positions |
| 12 | `place_hold` | status, travel_start, travel_end |
| 13 | `place_hold` | HTTP 422 |
| 14 | `confirm_hold` | status, revision |
| 15 | `discover_exhibits` | object_codes, decision_counts |
| 16 | `release_hold` | status, revision |
| 17 | `discover_exhibits` | object_codes |
| 18 | `record_packing_review` | revision |
| 19 | `quote_loan` | decision, reasons |
| 20 | `record_packing_review` | revision |
| 21 | `quote_loan` | decision, reasons |
| 22 | `record_packing_review` | revision |
| 23 | `discover_exhibits` | object_codes |
