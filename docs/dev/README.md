# 開發說明

給要改這個 repo 的人：怎麼驗證、CI 跑什麼、新的檢查／環境變數／實驗結果放哪裡。

## 指令

| 指令 | 做什麼 |
|---|---|
| `scripts/verify` | `uv sync`、ruff、全部 pytest，再依序跑 `scripts/verify.d/*.sh`。CI 跑的就是這個 |
| `scripts/verify --quick` | 不 `uv sync`、跳過 slow／pi 測試；`verify.d` 照跑，帶 `GC_VERIFY_QUICK=1` |
| `scripts/scan_public.sh` | 公開前掃描工作樹；`--history` 連 git 歷史一起掃 |
| `uv run python scripts/gen_env_example.py` | 從 `env.d/*.env` 重產 `.env.example`；`--check` 只比對 |

`scripts/verify` 的結束碼：0 全綠；其他是第一個失敗步驟的結束碼，最後一行寫出是哪一步（例：`verify: FAIL at scripts/verify.d/00_scan_public.sh (rc=1)`）。

## CI（`.github/workflows/backend.yml`）

- 觸發：每個 PR（每次推新 commit 都重跑），以及推到 `main`。分支上的 push 不另外跑，省 Actions 額度。
- 環境：`ubuntu-24.04`、Python 3.13（uv 裝）、ffmpeg（apt 裝，log 裡印 `ffmpeg -version`）。
- 步驟：`scan`（`scripts/scan_public.sh`，有內網資訊就在這步紅）→ 裝 ffmpeg → `uv sync` → `verify`（`scripts/verify`）。
- 設 `UV_LOCKED=1`：`uv.lock` 跟 `pyproject.toml` 對不上就紅。改了依賴要一起提交 `uv lock` 的結果。
- 不用任何 secret。只跑 Linux：`src/groundedcoach/lockedfile.py` 用 `fcntl`，Windows 不支援。
- CI 上沒有 `GC_SCAN_DENYLIST`（repo 外的真實字串清單），只掃通用樣式，也不掃歷史。帶清單、連歷史的完整掃描由主腦在本機跑：`GC_SCAN_DENYLIST=<清單檔> scripts/scan_public.sh --history`。
- 看結果：`gh pr checks <PR 編號>`；看 log：`gh run view <run id> --log-failed`。

## 加一項檢查：`scripts/verify.d/`

一項一檔：`scripts/verify.d/<nn>_<名>.sh`。只新增檔，不改 `scripts/verify`。規則見 `scripts/verify.d/README.md`。

## 加環境變數：`env.d/`

一張票一個片段：`env.d/<票代號>.env`，只放變數名與一行說明，不放值。`.env.example` 交付前統一重產，各票不重產。規則見 `env.d/README.md`。

程式讀設定的入口是 `src/groundedcoach/config.py`；`.env` 由它載入（`GC_ENV_FILE` 可以換檔名）。

## 實驗結果：`experiments/`

一個實驗一個資料夾 `experiments/<代號>_<名>/`（例 `X1a_decision_probe`；沒有代號用三位數流水號），結果寫成 `RESULT.md`（英文），照 `experiments/_template/RESULT.md`：Question、Setup（machine、network、versions、date、commit）、Numbers（沒量到寫 `TBD`）、Conclusion。規則見 `experiments/README.md`。
