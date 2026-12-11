# X7a_mcp_parallel: parallel vs sequential MCP calls, and in-process mount vs HTTP vs cross-machine proxy

> How to rerun: [README.md](README.md) (Traditional Chinese). Script: `scripts/bench_mcp.py`. Bench server: `bench_server.py` in this folder.
> To check any number below against its raw file: `uv run python scripts/bench_mcp.py --summarize experiments/X7a_mcp_parallel/raw/<file>.json`.

## Question

1. When the orchestrator sends several MCP tool calls at once (one `fastmcp.Client`, `asyncio.gather`), how much faster is that than calling them one by one? Separately for a tool that waits (like a model API call) and for a CPU-bound sync tool.
2. How much does each way of reaching a sub-server cost per call: mounted in the same process as the main server, local HTTP, proxy to another machine, or direct to another machine? This is the evidence for the 2026-12-10 decision to run all sub-servers in one process on the Pi.
3. In the real pipeline, how long does a job take with `GC_ORCH_MODE=sequential` vs `parallel`, in total and per station?

Expectation (not a pass/fail threshold): waiting tools speed up close to 4× for 4 calls; CPU-bound sync tools do not, because of the GIL; every extra hop adds per-call overhead; the fastmcp 4.0.3 proxy opens a new backend connection for every request, so it should cost more than a direct connection.

## Setup

| Item | Table 1, local (inproc, http) | Table 1, cross-machine (proxy, direct) | Table 2 (pipeline) |
|---|---|---|---|
| machine | Mac mini (Apple M4, 4 performance + 6 efficiency cores), `hw.model` Mac16,10. Shared with other agent sessions; the 1-minute load average of each run is in the tables below | TBD (client: same Mac mini; server: Raspberry Pi 5 8GB) | TBD |
| network | n/a: in-memory transport (inproc) and loopback 127.0.0.1 (http) | TBD (tailnet; `tailscale status` direct or relay; through the `tailscale serve` TLS proxy) | n/a (in-memory) |
| versions | macOS 26.2 arm64, Python 3.13.12, fastmcp 4.0.3, mcp 2.2.0 | TBD | TBD |
| date | 2026-12-11, four runs: 11:23, 11:24, 11:35, 11:37 (+08:00) | TBD | TBD |
| commit | runs 1–2 `e551606`, runs 3–4 `3e9ba1d`, all clean trees. Between the two commits `bench_server.py` and the measuring loop did not change; only reporting and error handling did | TBD | TBD |

Command, from the repo root (`--machine` only sets the label):

```bash
uv run python scripts/bench_mcp.py --rounds 30 --max-seconds 900 \
  --machine "Mac mini (Apple M4, 4P+6E cores), Mac16,10, macOS 26.2 arm64" \
  --out experiments/X7a_mcp_parallel/raw/<start time>_local.json
```

What is measured (Table 1):

- Bench server tools: `wait` = `asyncio.sleep(100 ms)`; `cpu` = 1,200,000 rounds of a pure-Python loop that holds the GIL. `cpu` is a sync tool, so fastmcp 4.0.3 runs it in anyio's thread pool (`fastmcp/tools/function_tool.py`). The work is a fixed number of rounds, not "busy until 100 ms": with threads, a time-based loop would let each thread do only part of the work and fake a speed-up.
- One batch = 4 calls to the same tool. Sequential: each call waits for the previous one. Parallel: the 4 calls go out at once on the same `Client` (`asyncio.gather`). Metric: wall time of the whole batch.
- Each round runs every target × tool × both modes. The order of sequential and parallel alternates every round. Round 0 is a warm-up and is not counted; 30 rounds are counted, so n = 30 per cell.
- Paths:
  - `inproc`: client → main server built by `build_main()` in the same process (in-memory transport) → bench server mounted as namespace `bench`.
  - `http`: client → HTTP on 127.0.0.1 → the same main server in a child process (`python -m groundedcoach.mcp --transport http`) → mounted bench server.
  - `proxy`: client → main server in the same process → D1g remote mount (`GC_MCP_REMOTE_BENCH` + `GC_MCP_REMOTE_BENCH_TOKEN`, installed by `build_main()` before the audit middleware and the read-only guard; a fastmcp proxy that opens a new backend connection for every request) → HTTP → bench server on the other machine.
  - `direct`: client → HTTP → bench server on the other machine.
- The main server includes the audit middleware (one JSONL row per call, written to a temp folder). The bench server is the only mounted sub-server.
- Derived columns:
  - Tool time per call: what the tool measured itself.
  - Overhead per call (sequential rows): (batch wall time − sum of the 4 tool times) / 4. This is the transport, protocol and audit cost per call.
  - Concurrency (parallel rows): sum of the 4 tool times / batch wall time. Near 4 means the calls really ran at the same time; near 1 means they ran one after another.

## Numbers

### Table 1: bench server, 4 calls per batch (run 1, the least loaded run)

Run 1: `raw/20261211T112302_local.json`, load average 5.68 at start, 6.69 at the end.

| Target | Tool | Mode | n | p50 (ms) | p95 (ms) | Tool time per call, p50 (ms) | Overhead per call, p50 (ms) | Concurrency, p50 | Speed-up (seq p50 / par p50) |
|---|---|---|---|---|---|---|---|---|---|
| inproc | wait | sequential | 30 | 419.4 | 423.8 | 102.1 | 2.9 | | |
| inproc | wait | parallel | 30 | 108.4 | 113.2 | 102.1 | | 3.77 | 3.87× |
| inproc | cpu | sequential | 30 | 278.9 | 408.1 | 66.0 | 3.0 | | |
| inproc | cpu | parallel | 30 | 291.2 | 400.0 | 66.4 | | 0.98 | 0.96× |
| http | wait | sequential | 30 | 430.7 | 445.5 | 102.0 | 6.2 | | |
| http | wait | parallel | 30 | 116.1 | 126.9 | 102.0 | | 3.53 | 3.71× |
| http | cpu | sequential | 30 | 286.7 | 454.0 | 68.3 | 5.8 | | |
| http | cpu | parallel | 30 | 299.6 | 461.0 | 68.1 | | 0.96 | 0.96× |
| proxy | wait, cpu | both | 0 | TBD | TBD | TBD | TBD | TBD | TBD — not measured: needs a run from the Mac mini against the Pi (`run_remote.sh`); the D1g remote mount (ROY-642) is not merged yet |
| direct | wait, cpu | both | 0 | TBD | TBD | TBD | TBD | TBD | TBD — not measured: needs a run from the Mac mini against the Pi (`run_remote.sh`) |

### All four runs (same command, back to back in pairs)

Load average (1 min) at start → end of each run, out of 10 cores: run 1 5.68 → 6.69; run 2 6.69 → 8.87; run 3 20.33 → 17.09; run 4 17.09 → 40.29. Runs 3–4 were taken while other sessions overloaded the machine.

| Target | Tool | Mode | p50 run 1 (ms) | p50 run 2 (ms) | p50 run 3 (ms) | p50 run 4 (ms) | Tool time per call, runs 1/2/3/4 (ms) | Speed-up, runs 1/2/3/4 |
|---|---|---|---|---|---|---|---|---|
| inproc | wait | sequential | 419.4 | 421.7 | 456.7 | 441.2 | 102.1 / 101.8 / 102.1 / 102.1 | |
| inproc | wait | parallel | 108.4 | 111.0 | 120.0 | 118.6 | 102.1 / 102.4 / 102.6 / 102.3 | 3.87 / 3.80 / 3.81 / 3.72× |
| inproc | cpu | sequential | 278.9 | 396.8 | 784.8 | 1073.2 | 66.0 / 93.6 / 177.7 / 231.3 | |
| inproc | cpu | parallel | 291.2 | 415.2 | 610.0 | 732.5 | 66.4 / 123.0 / 301.0 / 368.0 | 0.96 / 0.96 / 1.29 / 1.47× |
| http | wait | sequential | 430.7 | 436.9 | 489.1 | 473.0 | 102.0 / 102.1 / 102.1 / 102.1 | |
| http | wait | parallel | 116.1 | 118.8 | 134.5 | 129.3 | 102.0 / 102.2 / 102.1 / 103.0 | 3.71 / 3.68 / 3.64 / 3.66× |
| http | cpu | sequential | 286.7 | 421.0 | 919.3 | 1210.5 | 68.3 / 100.5 / 186.7 / 248.8 | |
| http | cpu | parallel | 299.6 | 434.2 | 651.6 | 759.5 | 68.1 / 115.7 / 308.1 / 388.5 | 0.96 / 0.97 / 1.41 / 1.59× |

Overhead per call (sequential, wait / cpu): inproc 2.9 / 3.0, 4.0 / 3.9, 11.1 / 12.2, 8.7 / 8.9 ms; http 6.2 / 5.8, 7.6 / 8.0, 19.9 / 21.5, 16.5 / 16.2 ms.
Concurrency of the parallel `cpu` batches: inproc 0.98, 1.21, 1.94, 2.03; http 0.96, 1.04, 1.81, 1.87.

### Second machine, local rows only: Linux x86_64 VM (12 vCPU), 2 runs

Same command and parameters on a second machine, to check that the local rows reproduce somewhere else. The proxy and direct rows of these runs are "not measured" (no `--remote`).

- Machine: Linux 6.17 x86_64 VM, 12 vCPU Intel Xeon w7-2595X, 62 GB RAM. Shared with many other jobs: heavy jobs on this machine wait in a queue of at most 4, and these two runs ran inside that queue. Load average (1 min) at start → end: run A 29.50 → 14.18, run B 14.18 → 16.10 (12 vCPUs, so the machine was overloaded at the start of run A and busy during run B).
- Python 3.13.15, fastmcp 4.0.3, mcp 2.2.0. Date 2026-12-11 15:04 and 15:05 (+08:00). Commit `52825d5`, run from a clean checkout of that commit.
- Command: `uv run python scripts/bench_mcp.py --rounds 30 --targets inproc,http,proxy,direct --machine "Linux x86_64 VM, 12 vCPU Intel Xeon w7-2595X, shared with other jobs" --max-seconds 900 --out <raw file>`; exit 0 both times.
- Raw: `raw/20261211T150423_local_linux.json` (run A), `raw/20261211T150553_local_linux.json` (run B).

| Target | Tool | Mode | n | p50 run A (ms) | p50 run B (ms) | p95 run A / B (ms) | Tool time per call, A / B (ms) | Overhead per call (seq) or concurrency (par), A / B | Speed-up, A / B |
|---|---|---|---|---|---|---|---|---|---|
| inproc | wait | sequential | 30 | 415.4 | 416.6 | 424.4 / 425.9 | 100.2 / 100.2 | 3.6 / 3.9 ms | |
| inproc | wait | parallel | 30 | 110.4 | 110.9 | 112.7 / 116.2 | 101.4 / 101.3 | 3.68 / 3.66 | 3.76 / 3.76× |
| inproc | cpu | sequential | 30 | 394.6 | 425.3 | 526.5 / 567.0 | 92.8 / 102.1 | 3.8 / 4.0 ms | |
| inproc | cpu | parallel | 30 | 412.9 | 433.7 | 467.8 / 514.2 | 366.0 / 374.3 | 3.45 / 3.51 | 0.96 / 0.98× |
| http | wait | sequential | 30 | 441.9 | 446.9 | 454.1 / 463.5 | 100.4 / 100.4 | 9.9 / 10.8 ms | |
| http | wait | parallel | 30 | 128.7 | 130.2 | 146.0 / 140.2 | 101.5 / 101.7 | 3.15 / 3.11 | 3.43 / 3.43× |
| http | cpu | sequential | 30 | 407.3 | 450.8 | 586.0 / 533.3 | 92.8 / 100.2 | 9.8 / 10.2 ms | |
| http | cpu | parallel | 30 | 424.9 | 468.5 | 492.2 / 593.9 | 355.8 / 393.3 | 3.29 / 3.32 | 0.96 / 0.96× |

What differs from the Mac mini: the parallel `cpu` batches have a concurrency of 3.3–3.5 here, against 0.96–1.21 on the Mac mini at normal load. On this machine the 4 threads take turns holding the GIL, so each call's own time grows about 4× (93–102 ms → 356–393 ms). On the Mac mini they ran one after another. The outcome is the same: a parallel `cpu` batch is not faster (0.96–0.98×). The `wait` rows agree with the Mac mini; the overhead per call is about 4 ms in process and 10 ms over local HTTP (2.5–2.7×), a little higher than the Mac mini at normal load, as expected for a busy machine.

### Table 2: real pipeline, `GC_ORCH_MODE` sequential vs parallel

| Mode | Jobs | Job wall time p50 / p95 (ms) | Per-station p50 (ms) | Decision model |
|---|---|---|---|---|
| sequential | 0 | TBD | TBD | TBD |
| parallel | 0 | TBD | TBD | TBD |

TBD — not measured: the analysis stations of the pipeline (`vision`, `judge`) are not on `main` yet; D1f (ROY-633) adds them. `main` already has the later stations (`rest`, `coach`, `verify`, `system1_compare`, `retention`). Without the analysis stations those fail at once and a "job" is only `retention` at 0 ms (a trial on 2026-12-11 gave 0.3 ms per job), which is not a pipeline time. So the script prints "not measured" until `vision` and `judge` exist and `--pipeline-video` is given, and it does not count any job in which a station failed or timed out (exit code 1, the failed stations are listed). The script runs this table with `--pipeline-jobs 10`, plus one warm-up job per mode, modes interleaved. The decision model will be labelled `FAKE` until the real models (ROY-607) are in.

Raw files (environment, load averages, parameters, and every batch including the warm-up round):

- Mac mini: `raw/20261211T112302_local.json` (run 1), `raw/20261211T112415_local.json` (run 2), `raw/20261211T113531_local.json` (run 3), `raw/20261211T113744_local.json` (run 4).
- Linux VM: `raw/20261211T150423_local_linux.json` (run A), `raw/20261211T150553_local_linux.json` (run B).

## Conclusion

### Table 3: when does parallel help?

| Case | Parallel faster? | Numbers (4 calls per batch) |
|---|---|---|
| Tools that mostly wait (model API over the network, I/O), same process | Yes, 3.72–3.87× in all four Mac mini runs, 3.76× in both Linux VM runs | Run 1: 419.4 → 108.4 ms. A parallel batch takes about one call plus 6–10 ms |
| Same, main server over local HTTP | Yes, 3.64–3.71× (Mac mini), 3.43× (Linux VM) | Run 1: 430.7 → 116.1 ms |
| Pure-Python CPU-bound sync tool, same process | No. 0.96× on the Mac mini at normal load (runs 1–2), 0.96–0.98× on the Linux VM. Only under heavy overload of the Mac mini 1.29–1.47× (runs 3–4), and then every call was 2.7–3.5× slower than at normal load | Mac mini run 1: 278.9 → 291.2 ms (concurrency 0.98, the calls ran one after another). Linux VM run A: 394.6 → 412.9 ms (concurrency 3.45, the threads took turns on the GIL) |
| Same, main server in another process over HTTP | No. 0.96–0.97× (Mac mini, normal load), 0.96× (Linux VM). Mac mini under heavy overload: 1.41–1.59× | Mac mini run 1: 286.7 → 299.6 ms; Linux VM run A: 407.3 → 424.9 ms |
| Cross-machine proxy, direct to another machine | TBD | Not measured yet (Table 1) |

Answers:

1. For waiting tools, sending 4 calls at once is 3.4–3.9× faster than one by one (ideal: 4×), in every run on both machines. For a pure-Python CPU-bound sync tool, it is not faster: 0.96–0.97× on the Mac mini at normal load, 0.96–0.98× on the Linux VM. Only one thread runs Python at a time (the GIL); the concurrency of 0.96–1.21 shows the 4 calls in fact ran one after another, because the CPU-bound thread also slows down the event loop that has to dispatch the next request. Under heavy overload (runs 3–4) the parallel CPU batches were 1.3–1.6× faster than the sequential ones, but they were still slower in absolute time than the sequential batches at normal load (610–760 ms vs 279–421 ms). The reason for that gain was not investigated. So the parallel orchestrator mode pays off for stations that wait on the decision models, not for pure-Python CPU work inside one server process.
2. Mounting in the same process costs 2.9–4.0 ms per call at normal load, including the audit row (3.6–4.0 ms on the busy Linux VM). Local HTTP costs 5.8–8.0 ms per call, about twice as much (9.8–10.8 ms on the Linux VM, 2.5–2.7×). Under heavy load both grow, to 8.7–12.2 ms and 16.2–21.5 ms. Recommended mounting for now: mount every sub-server in the same process as the main server, which is what the 2026-12-10 decision does. The cross-machine cost (proxy vs direct) is TBD; it will decide whether a proxy is acceptable when something has to move off the Pi.
3. Pipeline: TBD (Table 2).

Limits:

- Both machines were shared with other agent sessions and jobs. Absolute `cpu` times change a lot with machine load: the same 1,200,000 rounds took 66 ms per call in run 1 and 231 ms in run 4. A rerun should compare `cpu` rows only with a run at a similar load average (the raw JSON records it); compare `wait` rows and speed-up ratios across runs. Between runs 1 and 2 (load 6–9) every `wait` p50 stayed within 2.4%; under heavy load (runs 3–4) the `wait` p50s were up to 16% higher.
- The `cpu` tool is pure Python. Native libraries that release the GIL while they compute (for example ONNX Runtime inference) were not measured. fastmcp itself does not serialize sync tools: it runs each one in anyio's thread pool.
- `wait` stands in for network calls; real model APIs add their own variance.
- Only the local rows of Table 1 are measured. Proxy, direct and the whole of Table 2 are TBD.
- These are Mac mini and x86_64 Linux VM numbers. The product runs on the Pi (Linux, arm64), where the in-process and HTTP rows should also be measured. How the threads share the GIL differed between the two machines (see "Second machine"), so the Pi's `cpu` rows may look like either.

Next:

- After ROY-642 (D1g remote mount) is merged and the Pi has the backend venv (ROY-658): on the Mac mini, `bash experiments/X7a_mcp_parallel/run_remote.sh --remote-machine "Raspberry Pi 5 8GB"`. It starts the bench server on the Pi behind `tailscale serve`, measures all four targets in one interleaved run, always cleans up only its own PID and serve port, and prints the cleanup evidence for the ticket (README.md). Also run the local rows on the Pi. Then fill the cross-machine column of Setup and the TBD rows.
- After ROY-633 (D1f pipeline) is merged: run Table 2 with 10 jobs per mode. Rerun it with the real decision models after ROY-607.
