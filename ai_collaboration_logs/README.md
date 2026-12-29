# AI 協作紀錄總覽（Antigravity Session Logs）

本目錄收錄本次雄獅資訊資料工程師 Take-Home 評量（Part A、Part B、Part C、進階模組 E 與兩組隔離盲審 Subagent）之完整 AI 協作紀錄，每段對話均同時提供：
1. **易讀版 Markdown 對話檔**（`*.md`，由完整未截斷紀錄轉出，保留每次 User Prompt、互動澄清、權限干預與 Assistant 回覆及工具呼叫摘要）；
2. **原始 Session Log**（`raw/*.jsonl`，Antigravity 原生 `transcript.jsonl` 稽核原檔，已通過自動化敏感金鑰掃描，零憑證外洩）。

---

## 對話紀錄清單

| 編號 | 階段 | 易讀版 Markdown | 原始 Session Log | Conversation ID |
|---|---|---|---|---|
| 01 | **Part A｜旅遊訂單資料倉建置**（規劃、剖析、SCD2 重構與 20 項 DQ 補齊） | [01_part_a.md](01_part_a.md) | [raw/01_part_a.jsonl](raw/01_part_a.jsonl) | `6f7569bc-6bd1-4660-ad1c-91b066d9e470` |
| 02 | **Part A 延伸追問｜Gold 層 `fact_order` 金額定義確認** | [02_part_a_gold_amount.md](02_part_a_gold_amount.md) | [raw/02_part_a_gold_amount.jsonl](raw/02_part_a_gold_amount.jsonl) | `51bf2482-4510-4b76-9893-0b51b8af0468` |
| 03 | **Part B｜AI 產出程式碼審查與驗證測試**（WSL 環境排雷、審查與 5 條測試選題） | [03_part_b.md](03_part_b.md) | [raw/03_part_b.jsonl](raw/03_part_b.jsonl) | `3f2f0d49-c326-4196-883d-2615db8ba406` |
| 04 | **Part C｜Microsoft Fabric 平台架構設計**（初稿除錯、三大取捨拍板與模組選題） | [04_part_c.md](04_part_c.md) | [raw/04_part_c.jsonl](raw/04_part_c.jsonl) | `32600176-49b0-4f9c-8fc9-074dc1cc9e35` |
| 05 | **進階模組 E｜AI 問數評分守門、總覽與協作報告** | [05_module_e.md](05_module_e.md) | [raw/05_module_e.jsonl](raw/05_module_e.jsonl) | `b855d910-98f0-4b9c-976e-826d53c9f13a` |
| 05a | **進階模組 E｜隔離盲審 Subagent（A01–A06）** | [05a_module_e_judge_A01_A06.md](05a_module_e_judge_A01_A06.md) | [raw/05a_module_e_judge_A01_A06.jsonl](raw/05a_module_e_judge_A01_A06.jsonl) | `b674cce5-1b1d-4a7d-8ff6-ec9b07afbc86` |
| 05b | **進階模組 E｜隔離盲審 Subagent（A07–A12）** | [05b_module_e_judge_A07_A12.md](05b_module_e_judge_A07_A12.md) | [raw/05b_module_e_judge_A07_A12.jsonl](raw/05b_module_e_judge_A07_A12.jsonl) | `35902675-80bc-4270-ba28-656b6a4089fa` |

---

## 重新同步指令（選用）

若在最終結束對話後欲將 `05_module_e` 的最後一輪補齊至最新狀態，可於本機專案根目錄執行：

```powershell
python ai_collaboration_logs/export_transcripts.py --source-brain
```
