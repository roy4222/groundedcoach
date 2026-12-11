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
