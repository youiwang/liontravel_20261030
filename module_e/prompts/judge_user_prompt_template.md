# 待評測案件（Evaluation Case）

## 1. 數倉 Schema 與資料剖析事實（Warehouse Context）
{warehouse_context}

## 2. 權威語意定義（Authoritative Semantic Definitions）
{semantic_definitions}

## 3. 待審查之問答紀錄（Candidate Answer）
- **Answer ID**: `{answer_id}`
- **Question ID**: `{question_id}`
- **業務問題（Question）**: {question}
- **生成 SQL**:
```sql
{sql}
```
- **服務宣稱結果（Stated Result）**: `{stated_result}`
- **服務解釋文字（Explanation）**: `{explanation}`

## 4. 確定性規則層檢核證據（Deterministic Rule Layer Evidence）
- **R1 SQL 安全與白名單檢查 (`sql_safety`)**: `{r1_status}` — {r1_detail}
- **R2 SQL 可執行性 (`sql_executable`)**: `{r2_status}` — {r2_detail}
- **實際執行結果 (`actual_result`)**: `{actual_result}`
- **R3 宣稱結果與實際結果比對 (`result_match`)**: `{r3_status}` — {r3_detail}
- **靜態與執行診斷訊號（僅供輔助參考，仍須結合業務語意獨立判斷）**:
{diagnostic_signals}

---

請嚴格依 System Prompt 的三大維度 Rubric、防誤殺校準規則與 JSON Schema 輸出判決結果。
