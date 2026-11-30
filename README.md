# AGY 繁體中文化工具（zh-TW）

將 Google Antigravity（AGY）桌面版介面一鍵完整繁體中文化，並能自動適應 AGY 的頻繁版本更新。

## 特色

- 一鍵中文化 / 還原英文 / 檢查更新重新套用
- 版本指紋（Hash）偵測 AGY 更新或檔案被覆蓋
- 執行期 DOM 注入 + 詞庫精確匹配，不硬寫死 UI 路徑
- 自動備份原始 `app.asar`，原子性寫入，失敗自動回滾
- 進程檢查、權限檢查、macOS/Linux/Windows 路徑自動偵測
- 本地詞庫（JSON）＋可選 LLM 補翻＋執行期自動收集未翻譯字串
- 台灣繁體中文規範，保護指令、快捷鍵、專有名詞

## 安裝依賴

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 啟動 GUI

直接執行 `dist/AGY-zh-TW.exe`（單檔封裝，已含執行期 JS 與詞庫），或原始碼模式：

```bash
python run.py
```

命令列（測試 / 自動化）：

```bash
python cli.py detect
python cli.py status
python cli.py apply --dry-run
python cli.py restore
python cli.py fingerprint --deep
python cli.py scan --bundles 4 --out data/corpus.json
```

## 專案結構

```
gui/        主視窗、儀表板、詞庫、待翻譯、更新、日誌、設定
core/       偵測、ASAR 讀寫、修補、詞庫、LLM、收集器、狀態
runtime/    注入 AGY 的 JS（preload / main / 翻譯器 / 選單鉤子）
data/       種子詞庫與受保護詞彙
docs/       架構、維護、安全說明
tests/      單元測試
```

## AGY 更新時的標準流程

1. 啟動工具 → 儀表板會自動比對 `app.asar` 與 `language_server.exe` 的雜湊。
2. 若偵測到 AGY 已更新（或中文化失效），狀態顯示「需要重新套用」。
3. 關閉 Antigravity，按「檢查更新 / 重新套用」或「重新套用」。
4. 工具會自動備份新的原始檔、重建 `app.asar`、同步詞庫。
5. 若新版本出現新介面字串，執行期收集器會自動累積到「待翻譯」頁，可手動或 LLM 補翻。

## 注意

- 修改 `app.asar` 前必須關閉 Antigravity（含背景 language_server）。
- macOS 修改 app.asar 會破壞程式碼簽章，預設停用；如需使用請在設定中開啟實驗選項並自行重新簽章。
- API 金鑰以明文儲存在使用者資料目錄的 `settings.json`，請妥善保管。
