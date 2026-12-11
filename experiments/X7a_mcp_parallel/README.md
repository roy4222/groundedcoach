# X7a：平行呼叫 MCP 比依序快多少；同程序掛載、本機 HTTP、proxy、直連各差多少

一支指令量三張表要的數字，結果頁是 [RESULT.md](RESULT.md)（英文），原始 JSON 放 `raw/`。

| 檔案 | 做什麼 |
|---|---|
| `scripts/bench_mcp.py` | 量測腳本（表一、表二） |
| `bench_server.py` | 量測用的小 MCP server：`wait`（`asyncio.sleep`）、`cpu`（固定圈數的純 Python 迴圈）。不掛進產品 |
| `run_remote.sh` | 跨機器兩組的一鍵腳本：Pi 開小 server、`tailscale serve`、量、收尾並印收尾證據 |
| `raw/<開始時間>_<哪一組>.json` | 每次量測的完整結果：環境、參數、每批的毫秒（含暖機那輪） |

不做的事：上傳到報告的分段延遲（X7b）、即時路徑（X7c）、調整產品預設值（結論回報主腦）。

## 量什麼

**表一**：同一個工具呼叫 `--calls` 次（預設 4），一批「依序」（一個等完再下一個）、一批「平行」（同一個 `fastmcp.Client` 用 `asyncio.gather` 同時發），量整批的牆上時間。

| target | 路徑 |
|---|---|
| `inproc` | client → 主 server（`build_main()`，含稽核 middleware）在同一個程序、記憶體內連線 → 掛載的小 server |
| `http` | client → 本機 HTTP → 主 server（子程序跑 `python -m groundedcoach.mcp --transport http`）→ 掛載的小 server |
| `proxy` | client → 同程序的主 server → D1g 的遠端掛載（`GC_MCP_REMOTE_BENCH`，fastmcp proxy，每個請求開一條新的後端連線）→ HTTP → 別台的小 server |
| `direct` | client → HTTP → 別台的小 server |

- 每一輪：每個 target × 每個工具 × 依序與平行各一批；依序、平行的先後每輪交換。第 0 輪是暖機，不算。
- `cpu` 是同步工具，每次跑固定的圈數（`--cpu-iters`，預設 1,200,000；Mac mini M4 的效能核單獨跑約 100 毫秒）。各 target、各次重跑都做一樣多的運算。
  - 不在各程序啟動時校正：校正時剛好排到效能核或節能核，各程序的量就不同，結果就比不了。
  - 不用「忙到時間到為止」：fastmcp 4.0.3 把同步工具丟到 thread pool，那樣平行會假的變快。
  - 表上「Tool time per call」是工具自己量到的時間：這台有 4 個效能核、6 個節能核，負載高時會排到節能核，同樣的圈數會變慢。
- 表上其他兩欄：
  - 「Overhead per call」（依序列）：整批時間減掉 4 次工具時間，再除以 4。就是連線、協定、稽核的成本。
  - 「Concurrency」（平行列）：4 次工具時間加總 ÷ 整批時間。接近 4＝真的同時在跑；接近 1＝其實一個接一個跑。
- `wait` 用 `asyncio.sleep`，不用 `time.sleep`。
- 主 server 的稽核檔寫到暫存資料夾，量完連同子程序一起清掉（只停自己開的 PID）。

**表二**：`Client(build_main())` 跑 `src/groundedcoach/agents/stations/` 的站，`sequential` 與 `parallel`（`GC_ORCH_MODE` 的兩個值）各跑 `--pipeline-jobs` 個相同的工作（預設 10，另加 1 個暖機），交錯跑。記每個工作的總時間與每站毫秒，並標明決策模型用哪一家（`GC_JUDGE_PROVIDER`；假模型標 `FAKE`）。

- 沒有 D1f 的分析站（`vision`、`judge`）時寫 not measured。main 已經有後段的站（rest、coach、verify…），但前段不在時它們一跑就 failed，整個工作只剩 retention 0 毫秒；那不是流程的時間，所以不量。
- 有分析站但沒給 `--pipeline-video` 時也寫 not measured（vision 站要影片）。
- 有任何一站 failed 或 timeout 的工作不算進表（非必要的站 failed 時工作照樣是 done），結束碼 1，stderr 列出是哪幾站。

## 本機兩組（inproc、http）

在 repo 根目錄：

```bash
T=$(mktemp -d)
uv run python scripts/bench_mcp.py --rounds 30 --out $T/x7a.json
echo "exit=$?"
```

- 沒給 `--remote` 時，proxy、direct 兩列印 `not measured` 加原因，結束碼照樣是 0。
- 約 1–2 分鐘（機器很忙時 2–3 分鐘）。這台同時有別的工作在跑時數字會飄：JSON 的 `env.load_avg_1_5_15`、`env.load_avg_end` 記開始與結束時的負載，核對方法見文末。

| 結束碼 | 意思 |
|---|---|
| 0 | 量完（量不到的格子寫 not measured） |
| 1 | 有呼叫或工作失敗、本機 HTTP 主 server 起不來、或超過 `--max-seconds` |
| 2 | 參數錯誤；或給了 `--remote` 卻沒設 token 的環境變數 |
| 130 | 被中斷（Ctrl-C、SIGTERM、SIGHUP）；自己開的本機 HTTP 子程序會先收掉 |

常用參數：`--targets`（逗號分隔）、`--calls`、`--wait-ms`、`--cpu-iters`、`--pipeline-jobs`（0＝不跑表二）、`--machine`、`--remote-machine`、`--network`、`--max-seconds`（預設 1800）。完整說明：`uv run python scripts/bench_mcp.py --help`。

## 跨機器兩組（proxy、direct）

另一台是 Pi 5，在 Mac mini（或任何在 tailnet 上、ssh 得到 Pi 的機器）跑。要先有：

- Pi 上裝好後端的 venv（X4a，`deploy/pi/push.sh`；腳本只用 Pi 的 `fitness_coach/gc-final/.venv/bin/python` 跑小 server，小 server 只依賴 fastmcp）。
- 這台的 venv 有 D1g（`groundedcoach.mcp.remote`）：proxy 那一組走產品的遠端掛載（`GC_MCP_REMOTE_BENCH`＋`GC_MCP_REMOTE_BENCH_TOKEN`，在 `build_main()` 的安裝點掛上，排在稽核與唯讀守門之前），不自己另接 proxy。
- Pi 上的 `tailscale serve` 不用 sudo（`tailscale set --operator=$USER`）。

權限照 Boss 12/10 給的：Pi 上的程式只聽 127.0.0.1；對 tailnet 只用 `tailscale serve`，不開 Funnel。

一支指令做完（repo 根目錄，先 `uv sync`）：

```bash
export GC_PI_SSH='<user>@<host>'      # 只放 shell，不進 repo
bash experiments/X7a_mcp_parallel/run_remote.sh --dry-run          # 先看步驟（不連 Pi）
bash experiments/X7a_mcp_parallel/run_remote.sh --remote-machine "Raspberry Pi 5 8GB"
echo "exit=$?"
```

腳本做的事（`run_remote.sh` 開頭有完整說明）：

1. 前置檢查，還沒動 Pi：Pi 的 venv 有 fastmcp；Pi 上 127.0.0.1:8790 沒人聽；`tailscale serve` 的 8443 沒人用（有人用就停，不動別人的設定）；讀 Pi 在 tailnet 上的名稱。
2. 這台產生測試 token（只放環境變數，不印、不寫檔）。
3. 把 `bench_server.py` 複製到 Pi 的 `fitness_coach/gc-final/.tmp/x7a-<時間>-<PID>/`；token 走 ssh 的 stdin（不出現在 Pi 的程序清單），`nohup setsid` 啟動，`--max-seconds 1800`（忘了收也會自己結束）。用 `ss` 抓真正在聽的 PID，而且那個 PID 的指令列要是這次的暫存資料夾。
4. Pi：`tailscale serve --bg --https=8443 http://127.0.0.1:8790`。
5. 這台：`tailscale ping` 看是直連（direct）還是中繼（relay），只記這個字，寫進 `--network`。
6. 這台：`scripts/bench_mcp.py --targets inproc,http,proxy,direct --pipeline-jobs 0`，四組同一次交錯跑；網址只走環境變數 `GC_BENCH_REMOTE`，JSON 不記網址。原始檔：`raw/<開始時間>_remote.json`。
7. 收尾（成功、失敗、Ctrl-C 都會跑）：只關自己開的那一條 serve（`--https=8443 off`）；只停自己記下的 PID（先確認指令列）；刪掉暫存資料夾（`.tmp` 是這次才建的也收掉）。不用 `tailscale serve reset`，不按名稱殺程序。最後印「收尾證據」：`tailscale serve status`、`ps -p <PID>`、`ls <暫存資料夾>`。把這段貼到票上（驗收第 4 條）；裡面有主機名，不要進 repo。

| 結束碼 | 意思 |
|---|---|
| 0 | 量完，而且收乾淨 |
| 1 | 量測失敗（收尾照樣跑） |
| 2 | 參數或前置檢查不過，Pi 上沒動任何東西 |
| 3 | 量完但收尾沒收乾淨：看收尾證據，手動收 |
| 130 | 被中斷（收尾照樣跑） |

常用參數：`--rounds`（預設 30）、`--targets`、`--port`（Pi 本機埠，預設 8790）、`--serve-port`（預設 8443）、`--pi-root`（預設 `fitness_coach/gc-final`）、`--max-seconds`、`--out`。

離線測試：`uv run pytest tests/test_x7a_run_remote.py -q`。用假的 ssh、tailscale、uv，在本機跑真的 `bench_server.py` 當 Pi，驗步驟和收尾（含 Ctrl-C、serve 套用後 ssh 斷線），不驗跨機器的數字。「Pi 上的指令」用 Linux 的 `ss` 和 `/proc`，所以只在 Linux 跑，macOS 上會 skip。

注意：之前這裡的手動步驟 2 寫成 `read -r GC_BENCH_TOKEN && export GC_BENCH_TOKEN && nohup setsid … &`。`&` 會把整串都丟進背景，背景的 stdin 是 `/dev/null`，`read` 讀不到 token，小 server 不會起來。要手動做的話，先 `read`，再另起一句 `nohup … &`（腳本就是這樣寫的）。

## 審查的人怎麼重跑

1. checkout 這個分支，`uv sync`。
2. 跑「本機兩組」那段，記下指令、結束碼、輸出全文。
3. 核對：
   - 表裡 inproc、http 各 4 列、n 都是 30；proxy、direct 寫 not measured 或（量過跨機器後）有數字。
   - 第一行會印開始與結束時的負載（`load_avg_start`、`load_avg_end`）。在 Mac mini 上，拿 RESULT.md「All four runs」裡負載最接近的那一次比 p50；在 x86_64 Linux 上，拿「Second machine」那兩次比：
     - `wait` 列與 Speed-up 不太受負載影響，應該差不到 20%。
     - `cpu` 列的絕對時間跟負載走（同樣的圈數，負載 6 時每次 66 毫秒、負載 17–40 時 178–249 毫秒）。負載差很多時，`cpu` 列只比 Speed-up。
   - 結果頁的數字可以直接從原始檔重印：`uv run python scripts/bench_mcp.py --summarize experiments/X7a_mcp_parallel/raw/<檔名>.json`。
4. 離線測試：`uv run pytest tests/test_bench_mcp.py -q`（用本機另一個程序當「別台」，驗 proxy、direct 的程式路徑；那不是跨機器的數字）。
