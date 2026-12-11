# X7a：平行呼叫 MCP 比依序快多少；同程序掛載、本機 HTTP、proxy、直連各差多少

一支指令量三張表要的數字，結果頁是 [RESULT.md](RESULT.md)（英文），原始 JSON 放 `raw/`。

| 檔案 | 做什麼 |
|---|---|
| `scripts/bench_mcp.py` | 量測腳本（表一、表二） |
| `bench_server.py` | 量測用的小 MCP server：`wait`（`asyncio.sleep`）、`cpu`（固定圈數的純 Python 迴圈）。不掛進產品 |
| `raw/<開始時間>_<哪一組>.json` | 每次量測的完整結果：環境、參數、每批的毫秒（含暖機那輪） |

不做的事：上傳到報告的分段延遲（X7b）、即時路徑（X7c）、調整產品預設值（結論回報主腦）。

## 量什麼

**表一**：同一個工具呼叫 `--calls` 次（預設 4），一批「依序」（一個等完再下一個）、一批「平行」（同一個 `fastmcp.Client` 用 `asyncio.gather` 同時發），量整批的牆上時間。

| target | 路徑 |
|---|---|
| `inproc` | client → 主 server（`build_main()`，含稽核 middleware）在同一個程序、記憶體內連線 → 掛載的小 server |
| `http` | client → 本機 HTTP → 主 server（子程序跑 `python -m groundedcoach.mcp --transport http`）→ 掛載的小 server |
| `proxy` | client → 同程序的主 server → fastmcp proxy → HTTP → 別台的小 server |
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

**表二**：`Client(build_main())` 跑 `src/groundedcoach/agents/stations/` 的站，`sequential` 與 `parallel`（`GC_ORCH_MODE` 的兩個值）各跑 `--pipeline-jobs` 個相同的工作（預設 10，另加 1 個暖機），交錯跑。記每個工作的總時間與每站毫秒，並標明決策模型用哪一家（`GC_JUDGE_PROVIDER`；假模型標 `FAKE`）。還沒有站時寫 not measured。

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

另一台是 Pi 5。要等兩件事：X4a 步驟 2（ROY-658，Pi 上裝好後端的 venv）與 D1g（ROY-642，主 server 的遠端掛載）。
權限照 Boss 12/10 給的：Pi 上的程式只聽 127.0.0.1；對 tailnet 只用 `tailscale serve`，不開 Funnel。

1. 在 Mac mini 產生這次用的測試 token（只放在這個 shell 的環境變數，不寫檔、不印）：

   ```bash
   export GC_BENCH_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
   ```

2. 在 Pi 啟動小 server（token 走 stdin，不出現在 Pi 的程序清單），記下印出的 PID：

   ```bash
   ssh "$GC_PI_SSH" 'cd ~/fitness_coach/gc-final && read -r GC_BENCH_TOKEN && export GC_BENCH_TOKEN &&
     nohup setsid .venv/bin/python app/experiments/X7a_mcp_parallel/bench_server.py \
       --port 8790 --max-seconds 1800 > run/x7a_bench.log 2>&1 < /dev/null & echo "pid=$!"' <<< "$GC_BENCH_TOKEN"
   ```

   `--max-seconds 1800`：忘了停也會在 30 分鐘後自己結束。

3. 在 Pi 用 `tailscale serve` 開給 tailnet（對外用另一個埠 8443），並記下連線是直連還是中繼：

   ```bash
   ssh "$GC_PI_SSH" 'tailscale serve --bg --https 8443 http://127.0.0.1:8790 && tailscale serve status'
   tailscale status | grep <Pi 的機器名>     # 看 direct 或 relay
   ```

4. 在 Mac mini 量（網址是 Pi 在 tailnet 上的 HTTPS 名稱，只放環境變數，不進 repo；JSON 也不記網址）：

   ```bash
   export GC_BENCH_REMOTE=https://<Pi 的機器名>.<tailnet 名>.ts.net:8443/mcp
   uv run python scripts/bench_mcp.py --rounds 30 --targets inproc,http,proxy,direct \
     --remote-machine "Raspberry Pi 5 8GB" --network "tailnet <direct|relay>, via tailscale serve (TLS)" \
     --out experiments/X7a_mcp_parallel/raw/<開始時間>_remote.json
   ```

5. 收尾（只關自己開的那一條 serve、只停自己記下的 PID；不用 `tailscale serve reset`，不按名稱殺程序）：

   ```bash
   ssh "$GC_PI_SSH" 'tailscale serve --https=8443 off; kill <pid>; sleep 1;
     tailscale serve status; ps -p <pid> -o pid,cmd || echo "pid <pid> gone"'
   ```

   把這段輸出貼到票上（驗收第 4 條）。

## 審查的人怎麼重跑

1. checkout 這個分支，`uv sync`。
2. 跑「本機兩組」那段，記下指令、結束碼、輸出全文。
3. 核對：
   - 表裡 inproc、http 各 4 列、n 都是 30；proxy、direct 寫 not measured 或（量過跨機器後）有數字。
   - 第一行會印開始與結束時的負載（`load_avg_start`、`load_avg_end`）。拿 RESULT.md「All four runs」裡負載最接近的那一次比 p50：
     - `wait` 列與 Speed-up 不太受負載影響，應該差不到 20%。
     - `cpu` 列的絕對時間跟負載走（同樣的圈數，負載 6 時每次 66 毫秒、負載 17–40 時 178–249 毫秒）。負載差很多時，`cpu` 列只比 Speed-up。
   - 結果頁的數字可以直接從原始檔重印：`uv run python scripts/bench_mcp.py --summarize experiments/X7a_mcp_parallel/raw/<檔名>.json`。
4. 離線測試：`uv run pytest tests/test_bench_mcp.py -q`（用本機另一個程序當「別台」，驗 proxy、direct 的程式路徑；那不是跨機器的數字）。
