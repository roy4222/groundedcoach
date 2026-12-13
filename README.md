# GroundedCoach

說話有根據的 AI 健身教練（輔大「AI語言模型系統整合」期中專案，期末在這個 repo 接著做）。

- 動作標準（ACE／NASM／NSCA）：`docs/standards/form_standards.md`
- 測試影片授權：`docs/standards/SOURCES.md`
- 動作規則檔：`src/groundedcoach/exercises/<動作>/rules.json`

## 開發

```bash
uv sync                      # Python 3.13（.python-version）；依賴見 pyproject.toml
scripts/verify               # ruff ＋ pytest；--quick 跳過需要真影片的測試
scripts/scan_public.sh       # 公開前掃描內網位址、帳號、金鑰、影片檔；--history 連 git 歷史一起掃
uv run python scripts/gen_env_example.py   # 從 env.d/*.env 重產 .env.example；--check 只比對
gh pr checks <PR 編號>       # 看 CI（.github/workflows/backend.yml，跑的就是 scripts/verify）
```

新的檢查放 `scripts/verify.d/`、環境變數放 `env.d/`、實驗結果放 `experiments/`：見 `docs/dev/README.md`。

資料與模型路徑用環境變數（或 `.env`）指定，不寫死：`GC_DATA_DIR`、`GC_VIDEO_DIR`、`GC_MODEL_DIR`、`GC_RUNS_DIR`、`OPENROUTER_API_KEY`…，完整清單見 `src/groundedcoach/config.py`。

## 查核（Verifier，ROY-673）

- 流程第 60 站 `agents/stations/60_verify.py`：Coach 草稿的每一句都用規則查（`verifier/checks/`）；不過、而且錯在文字本身（次數、講到看不到的項目、稱讚）就請語言模型改寫一次（提示詞經 MCP 取 `verifier_rewrite`；規則代號、證據這類程式填的欄位錯了，改文字救不了，直接換固定句），再查還不過、或改寫帶了事實裡沒有的數字，就換成固定句（`verifier/templates.py`）。
- 規則查過了，還要看句子引用的每條檢查（`check_ids`）在裁定表上能不能講（`can_say`）；有一條不能講就不算過，直接換固定句。這和合約 Report 的規則是同一條（ROY-759）。
- 固定句、改寫的句子照報告的 `lang`；中文報告的固定句用 `TOPIC_NAMES_ZH` 稱呼項目，改寫或 Coach 的句子帶英文字就不收。
- 改寫失敗的句子整句移到報告的 `removed`（原句不改），固定句放 `cannot_judge`；概況句也一樣，合約必填的概況段改指一句新 id（`<原 id>_undecidable`）的固定句。`summary`、`next_set_tip` 照合約跟著換成查核後的概況句、下一組句。不是 verified 的句子各寫一列 `runs/verification_log.csv`（19 欄，mode＝system2）。
- 建議根據率：`uv run python -m groundedcoach.verifier.grounding <報告檔>`。分母只算 `to_fix`、`did_well` 兩段裡 type 是 form 或 tempo 的句子（次數句、稱讚句、概況、下一組建議都不算；`removed`、`cannot_judge` 也不算）；分子是其中帶 `rule_id` 或模型機率（`basis.model`）、而且 `evidence` 不是空的句子。不是 100% 結束碼 1；出站時不是 100% 這個工作失敗。
