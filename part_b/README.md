# Part B｜AI 產出程式碼審查與驗證測試（交付說明）

本目錄包含雄獅資訊資料工程師 Take-Home 考題 **Part B** 的完整程式碼審查報告（B-1）與自動化驗證測試（B-2）。比照 `part_a/` 之唯讀隔離原則，原始考題包 `../candidate_package/part_b/`（含 `buggy_pipeline.py`、`conftest.py`、`tests/test_example.py`）均保持**原封不動、零修改**。

---

## 1. 交付文件與目錄總覽

```text
part_b/
├── README.md                          # 本說明文件（快速重現指令、審查結論與變體驗證摘要）
├── docs/
│   └── code_review_report.md          # B-1 程式碼審查報告（10 項 P0/P1 缺陷、Part A 金額量化、延伸品質缺口、實測排雷、部署結論）
└── tests/
    └── test_buggy_pipeline.py         # B-2 驗證測試（剛好 5 條 pytest，收集順序排於 test_example.py 之前，覆蓋 7 項核心缺陷）
```

---

## 2. 環境需求與快速重現

- **對齊環境**：Python 3.12 + OpenJDK 17 + `pyspark==4.1.1` + `delta-spark==4.3.1` + `pytest`（詳見 `candidate_package/part_b/Dockerfile` 與 `requirements.txt`）。

### 方式 A｜使用 Docker（於專案根目錄 `liontravel_20261030/` 執行，無需改動 `candidate_package/`）

```powershell
# 1. 建置官方測試映像檔（首次約 3～5 分鐘）
docker build -t lion-partb candidate_package/part_b

# 2. 執行本交付的 5 條驗證測試（預期：5 failed，代表 5 條皆成功抓出 buggy_pipeline.py 缺陷）
docker run --rm -v "${PWD}:/repo" -w /repo -e PYTHONPATH=/repo/candidate_package/part_b lion-partb pytest -p conftest -p no:cacheprovider part_b/tests/test_buggy_pipeline.py -v
```

### 方式 B｜放入閱卷環境 `tests/` 執行（官方自動化評測模式）

直接將 `part_b/tests/test_buggy_pipeline.py` 複製至閱卷環境之 `tests/` 目錄，並維持原版 `conftest.py`：
- 檔名 `test_buggy_pipeline.py` 依字母序排在 `test_example.py` 之前，確保依 pytest 收集順序取前 5 條時全部命中本測試檔。
- 對 `buggy_pipeline.py` 執行預期為 **5 failed**（另 `test_example.py` 為 2 passed）；對正確實作預期為 **5 passed**。

### 方式 C｜WSL Ubuntu / Linux 本地環境（於專案根目錄執行）

```bash
PYTHONPATH=candidate_package/part_b \
JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
PYSPARK_PYTHON="$HOME/.venvs/lion-partb/bin/python" \
SPARK_LOCAL_IP=127.0.0.1 \
~/.venvs/lion-partb/bin/pytest -p conftest -p no:cacheprovider part_b/tests/test_buggy_pipeline.py -v
```

---

## 3. 審查結論與缺陷摘要（完整分析見 [`docs/code_review_report.md`](docs/code_review_report.md)）

- **部署結論**：**⛔ 拒絕部署（BLOCK DEPLOYMENT）**
- 實測對 `sample_data/`（12 列 / 10 筆唯一訂單）執行 `buggy_pipeline.py`，10 筆訂單在 `convert_currency` 被蒸發至只剩 3 筆，接著在 `build_fact` 又膨脹成 5 列；全檔共盤點出 **6 項 P0 致命缺陷** 與 **4 項 P1 高風險缺陷**（另含 4 項對照 Part A 之進階品質缺口與 2 項實測排雷非 bug）：

| 編號 | 嚴重度 | 函式 | 問題摘要 | Part A 實測影響 | 對應 B-2 測試 |
|---|---|---|---|---|---|
| **B-01** | **P0** | `convert_currency` | 匯率寫反：`amount / rate` 而非 `amount * rate` | USD 縮水 962 倍（-66.92 億）、JPY 暴增 23.7 倍（+782.23 億） | Test 1 |
| **B-02** | **P0** | `convert_currency` | `fx_rates` 用 `inner` join（且不含 `TWD`） | **74,683 筆 / 203.69 億（66.75% GMV）** 蒸發；`fx_missing` 消失 | Test 2 |
| **B-03** | **P0** | `update_dim_member` | SCD2 `valid_to` 硬編碼 `9999-12-31` | **799 位**多版本會員（1,598 列）全為 `is_current=True` | Test 3 |
| **B-04** | **P0** | `build_fact` | 關聯 `dim_member` 缺 Point-in-Time 時間區間 | **11,281 筆**訂單倍增（**+30.67 億**）並引爆 Delta MERGE 錯誤 | Test 3 |
| **B-05** | **P0** | `build_fact` | 與 `products` 用 `inner` join | **120 筆 / 3,293.05 萬** 孤兒產品訂單靜默遺失 | 報告涵蓋 |
| **B-06** | **P0** | `write_fact` | Delta `MERGE` 缺 `updated_ts` 水位守門 | `day2` **25 筆**取消單被舊 `paid` 覆寫復活（**+743.11 萬**） | Test 5 |
| **B-07** | **P1** | `clean_orders` | 未將非標準幣別 `NTD` 正規化為 `TWD` | **200 筆 / 5,187.35 萬** 遺失或誤判 `fx_missing` | Test 4 |
| **B-08** | **P1** | `convert_currency` | 匯率對齊日期誤用 `updated_ts` 而非 `order_date` | **30,993 筆**跨日金額漂移（絕對差 2,889 萬）、**1,859 列**缺匯率 | Test 1 |
| **B-09** | **P1** | `main` | 算出 `bad` 後漏呼叫 `write_quarantine()` | **50 筆**負數單（-1,212 萬）與全部異常列無聲蒸發 | 報告涵蓋 |
| **B-10** | **P1** | `write_fact` | 驗證筆數對全表呼叫 `.collect()` | 正式環境必然引發 **Driver OOM Crash** | 報告涵蓋 |

---

## 4. 驗證測試防誤殺與單一瑕疵變體實測結果

於 WSL Ubuntu（OpenJDK 17 + Python 3.12 + PySpark 4.1.1 + Delta 4.3.1）實測確認：

| 測試對象 | `test_buggy_pipeline.py` (5 條) | 結果說明 |
|---|---|---|
| **原版 `buggy_pipeline.py`** | **5 FAILED / 0 PASSED** | 5 條皆精準失敗（49.24s） |
| **修正版 A**（`NTD → TWD` 修於 `clean_orders`） | **5 PASSED / 0 FAILED** | 0 誤殺 |
| **修正版 B**（`NTD` 處理於 `convert_currency`） | **5 PASSED / 0 FAILED** | 0 誤殺（驗證不綁死內部實作位置） |
| **7 組單一瑕疵變體**（逐一僅保留 B-01 / B-02 / B-03 / B-04 / B-06 / B-07 / B-08） | **每組均精準 `4 PASSED / 1 FAILED`** | 7/7 單一瑕疵全數精準攔截，無交叉干擾 |
