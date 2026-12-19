# Part B｜AI 產出程式碼審查＋驗證測試

本目錄是 Part B 的題目與測試環境。題目要求請看考題卷 Part B；這裡只說明檔案與怎麼跑。

```
part_b/
├── buggy_pipeline.py     ← 審查標的：「由 AI Coding Agent 生成」的 PySpark 訂單管線（宣稱已通過測試）
├── conftest.py           ← 測試 fixture（spark、tmp_lakehouse、make_orders/make_members/make_products/make_fx）。請勿修改
├── tests/
│   └── test_example.py   ← 示範測試（兩條都會通過，用來確認環境）。你的測試請另外寫 tests/test_*.py
├── sample_data/landing/  ← 幾十列的迷你 CSV，示範上游長什麼樣；可餵給 load_sources("2026-07-01", lakehouse="sample_data")
├── Dockerfile            ← PySpark 4.1 + Delta 4.3 + pytest（對齊 Microsoft Fabric Runtime 2.0）
├── requirements.txt      ← 不用 Docker 時的套件清單（需 Java 17 或 21）
└── run_tests.sh / run_tests.ps1   ← 一鍵在 Docker 內跑測試的腳本
```

## 怎麼跑測試

**建議用 Docker**（Windows／macOS／Linux 皆同；第一次建置約 3～5 分鐘，需下載約 600MB）：

```bash
cd part_b
docker build -t lion-partb .
docker run --rm -v "${PWD}:/work" lion-partb                       # 跑 tests/ 底下全部測試
docker run --rm -v "${PWD}:/work" lion-partb pytest tests/test_example.py -q   # 只跑示範測試
```

> Windows PowerShell 可直接用 `${PWD}`；cmd.exe 請改成 `%cd%`。
> 也可以直接執行隨附腳本：`./run_tests.sh`（macOS／Linux／Git Bash）或 `.\run_tests.ps1`（PowerShell；若被執行原則擋下，改用 `powershell -ExecutionPolicy Bypass -File .\run_tests.ps1`）。

**不用 Docker**：安裝 Java 17 或 21，然後 `pip install -r requirements.txt`，在 `part_b/` 目錄執行 `pytest -q`。
Windows 原生環境跑 Spark 需要 winutils，問題較多，不建議。

先跑一次 `tests/test_example.py`，兩條都綠燈代表環境正常。環境建置時間不計入題目的建議投入時間。

## 寫測試的規則（閱卷會自動執行）

1. 檔名 `tests/test_*.py`，用 `from buggy_pipeline import ...` 匯入被測函式。
2. 每一條測試都必須在 `buggy_pipeline.py` 上**失敗**（它在抓一個你審查報告裡列出的問題），並且在「正確的實作」上**會通過**。
   閱卷時會把你的測試拿去跑三種版本：這份 buggy 版、我們的正確版、以及若干只含單一瑕疵的變體。**在正確版上失敗的測試不計分**。
3. 測試資料請用 `conftest.py` 的 `make_*` helper 自己建最小案例（通常 1～3 列就夠），不要讀 `../dataset/` 的檔案、不要把題目資料的特定數值寫死在斷言裡。
4. 需要寫 Delta 表的測試（例如驗證重跑）請用 `tmp_lakehouse` fixture 當路徑，不要寫到固定目錄。
5. 最多計分 5 條（依 pytest 收集順序取前 5 條），所以請挑你認為最嚴重的問題來寫；測試名稱要讓人看得出在驗什麼性質。
6. 請勿修改 `conftest.py`；閱卷時一律以原版 conftest 執行。

## 繳交

- 審查報告（格式不拘，逐項列出問題、業務影響、修法，最後給部署結論）
- `tests/` 目錄（你新增的測試檔）
