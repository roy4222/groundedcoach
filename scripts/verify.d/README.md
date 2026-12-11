# scripts/verify.d：驗證步驟一項一檔

`scripts/verify` 跑完 ruff、pytest 之後，依檔名順序跑這裡的每個檔。
任何一個結束碼非 0，`scripts/verify` 就停下、印出是哪個檔，並用那個結束碼結束。
CI（`.github/workflows/backend.yml`）跑的就是 `scripts/verify`，所以加在這裡的檢查，每個 PR 都會跑。

## 加一項檢查

- 新增一個檔就好，不要改 `scripts/verify`（多張票同時改同一個檔會衝突）。
- 檔名：`<nn>_<名>.sh`，`nn` 兩位數決定順序，號碼不要跟別的檔重複。名字只用英數、`_`、`-`、`.`。
- 這個資料夾只放 `*.sh` 和這份 README；其他檔名會讓 `scripts/verify` 直接失敗（結束碼 2）。
- 用 `bash` 執行，工作目錄是 repo 根，stdin 是 `/dev/null`。
- 要用 Python 套件時寫 `uv run --no-sync python …`（`scripts/verify` 已經 `uv sync` 過；`--quick` 不 sync）。
- `scripts/verify --quick` 時環境變數 `GC_VERIFY_QUICK=1`，否則是 `0`。慢的檢查在 `1` 時可以略過，但要印一行說明略過了什麼。
- 不能用任何 secret：CI 上沒有。
- 檢查本體寫成獨立腳本（例：`scripts/xxx_check.py`），這裡只放一兩行的掛勾，方便單獨跑。

## 現有的檢查

| 檔 | 做什麼 |
|---|---|
| `00_scan_public.sh` | 公開前掃描工作樹（`scripts/scan_public.sh`）：內網位址、帳號、金鑰開頭、影片與模型檔 |
| `30_e2e_slice.sh` | 上傳到報告整條路（`scripts/e2e_slice.sh`）：合成影片 → API → 202 → done → 報告過合約檢查；驗收列的步驟都要 done、經 MCP、有進度與平行時間 |

## 自己試

```bash
printf 'exit 1\n' > scripts/verify.d/99_fail.sh
scripts/verify --quick; echo "rc=$?"   # 非 0，最後一行指出 scripts/verify.d/99_fail.sh
rm scripts/verify.d/99_fail.sh
```
