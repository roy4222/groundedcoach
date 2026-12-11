# X7a_mcp_parallel: parallel vs sequential MCP calls, and in-process mount vs HTTP vs cross-machine proxy

> How to rerun: [README.md](README.md) (Traditional Chinese). Script: `scripts/bench_mcp.py`. Bench server: `bench_server.py` in this folder.

## Question

1. When the orchestrator sends several MCP tool calls at once (one `fastmcp.Client`, `asyncio.gather`), how much faster is that than calling them one by one? Separately for a tool that waits (like a model API call) and for a CPU-bound sync tool.
2. How much does each way of reaching a sub-server cost per call: mounted in the same process as the main server, local HTTP, proxy to another machine, or direct to another machine? This is the evidence for the 2026-12-10 decision to run all sub-servers in one process on the Pi.
3. In the real pipeline, how long does a job take with `GC_ORCH_MODE=sequential` vs `parallel`, in total and per station?

Expectation (not a pass/fail threshold): waiting tools speed up close to 4× for 4 calls; CPU-bound sync tools do not, because of the GIL; every extra hop adds per-call overhead; the fastmcp 4.0.3 proxy opens a new backend connection for every request, so it should cost more than a direct connection.

## Setup

| Item | Table 1, local (inproc, http) | Table 1, cross-machine (proxy, direct) | Table 2 (pipeline) |
|---|---|---|---|
| machine | Mac mini (Apple M4, 4 performance + 6 efficiency cores), `hw.model` Mac16,10. Shared with other agent sessions: 1-minute load average 5.7–8.9 during the runs | TBD (client: same Mac mini; server: Raspberry Pi 5 8GB) | TBD |
| network | n/a: in-memory transport (inproc) and loopback 127.0.0.1 (http) | TBD (tailnet; `tailscale status` direct or relay; through `tailscale serve` TLS proxy) | n/a (in-memory) |
| versions | macOS 26.2 arm64, Python 3.13.12, fastmcp 4.0.3, mcp 2.2.0 | TBD | TBD |
| date | 2026-12-11, run A 11:23 +08:00, run B 11:24 +08:00 | TBD | TBD |
| commit | `e551606` (both runs, clean tree) | TBD | TBD |

Command, from the repo root (run twice, back to back; `--machine` only sets the label):

```bash
uv run python scripts/bench_mcp.py --rounds 30 --max-seconds 900 \
  --machine "Mac mini (Apple M4, 4P+6E cores), Mac16,10, macOS 26.2 arm64" \
  --out experiments/X7a_mcp_parallel/raw/<start time>_local.json
```

What is measured (Table 1):

- Bench server tools: `wait` = `asyncio.sleep(100 ms)`; `cpu` = 1,200,000 rounds of a pure-Python loop that holds the GIL. `cpu` is a sync tool, so fastmcp 4.0.3 runs it in a thread pool. The work is a fixed number of rounds, not "busy until 100 ms": with threads, a time-based loop would let each thread do only part of the work and fake a speed-up.
- One batch = 4 calls to the same tool. Sequential: each call waits for the previous one. Parallel: the 4 calls go out at once on the same `Client` (`asyncio.gather`). Metric: wall time of the whole batch.
- Each round runs every target × tool × both modes. The order of sequential and parallel alternates every round. Round 0 is a warm-up and is not counted; 30 rounds are counted, so n = 30 per cell.
- Paths:
  - `inproc`: client → main server built by `build_main()` in the same process (in-memory transport) → bench server mounted as namespace `bench`.
  - `http`: client → HTTP on 127.0.0.1 → the same main server in a child process (`python -m groundedcoach.mcp --transport http`) → mounted bench server.
  - `proxy`: client → main server in the same process → fastmcp proxy → HTTP → bench server on the other machine.
  - `direct`: client → HTTP → bench server on the other machine.
- The main server includes the audit middleware (one JSONL row per call, written to a temp folder). The bench server is the only mounted sub-server.
- "Tool time per call" is what the tool measured itself. "Overhead per call" is (sequential batch wall time − sum of the 4 tool times) / 4: transport, protocol and audit cost per call.

## Numbers

### Table 1: bench server, 4 calls per batch (run A)

| Target | Tool | Mode | n | p50 (ms) | p95 (ms) | Tool time per call, p50 (ms) | Overhead per call, p50 (ms) | Speed-up (seq p50 / par p50) |
|---|---|---|---|---|---|---|---|---|
| inproc | wait | sequential | 30 | 419.4 | 423.8 | 102.1 | 2.9 | |
| inproc | wait | parallel | 30 | 108.4 | 113.2 | 102.1 | | 3.87× |
| inproc | cpu | sequential | 30 | 278.9 | 408.1 | 66.0 | 3.0 | |
| inproc | cpu | parallel | 30 | 291.2 | 400.0 | 66.4 | | 0.96× |
| http | wait | sequential | 30 | 430.7 | 445.5 | 102.0 | 6.2 | |
| http | wait | parallel | 30 | 116.1 | 126.9 | 102.0 | | 3.71× |
| http | cpu | sequential | 30 | 286.7 | 454.0 | 68.3 | 5.8 | |
| http | cpu | parallel | 30 | 299.6 | 461.0 | 68.1 | | 0.96× |
| proxy | wait, cpu | both | 0 | TBD | TBD | TBD | TBD | TBD — not measured: needs the bench server on the Pi (ROY-658 step 2) and the D1g remote mount (ROY-642), neither merged yet |
| direct | wait, cpu | both | 0 | TBD | TBD | TBD | TBD | TBD — not measured: needs the bench server on the Pi (ROY-658 step 2) |

### Rerun on the same commit (run B, started right after run A)

Load average (1 min) at start: run A 5.68, run B 6.69; at the end of run B 8.87.

| Target | Tool | Mode | p50 run A (ms) | p50 run B (ms) | Difference | Tool time per call, A → B (ms) | Speed-up A → B |
|---|---|---|---|---|---|---|---|
| inproc | wait | sequential | 419.4 | 421.7 | +0.6% | 102.1 → 101.8 | |
| inproc | wait | parallel | 108.4 | 111.0 | +2.4% | 102.1 → 102.4 | 3.87× → 3.80× |
| inproc | cpu | sequential | 278.9 | 396.8 | +42.3% | 66.0 → 93.6 | |
| inproc | cpu | parallel | 291.2 | 415.2 | +42.6% | 66.4 → 123.0 | 0.96× → 0.96× |
| http | wait | sequential | 430.7 | 436.9 | +1.5% | 102.0 → 102.1 | |
| http | wait | parallel | 116.1 | 118.8 | +2.3% | 102.0 → 102.2 | 3.71× → 3.68× |
| http | cpu | sequential | 286.7 | 421.0 | +46.9% | 68.3 → 100.5 | |
| http | cpu | parallel | 299.6 | 434.2 | +44.9% | 68.1 → 115.7 | 0.96× → 0.97× |

The `wait` rows reproduce within 2.4%. The `cpu` rows do not: the same 1,200,000 rounds took 66 ms per call in run A and 94–123 ms in run B, because the machine got busier and the work was more often scheduled on efficiency cores. The speed-up ratio of the `cpu` rows stays the same (0.96–0.97×). Overhead per call in run B: inproc 4.0 / 3.9 ms, http 7.6 / 8.0 ms (wait / cpu).

### Table 2: real pipeline, `GC_ORCH_MODE` sequential vs parallel

| Mode | Jobs | Job wall time p50 / p95 (ms) | Per-station p50 (ms) | Decision model |
|---|---|---|---|---|
| sequential | 0 | TBD | TBD | TBD |
| parallel | 0 | TBD | TBD | TBD |

TBD — not measured: `src/groundedcoach/agents/stations/` has no stations on `main` yet; D1f (ROY-633) adds the pipeline. The script already runs this table (`--pipeline-jobs 10`, plus one warm-up job per mode, modes interleaved) and prints "not measured" until stations exist. The decision model will be labelled `FAKE` until the real models (ROY-607) are in.

Raw files (environment, parameters, and every batch including the warm-up round):

- `raw/20261211T112302_local.json` (run A)
- `raw/20261211T112415_local.json` (run B)

## Conclusion

### Table 3: when does parallel help?

| Case | Parallel faster? | Numbers (run A, 4 calls per batch) |
|---|---|---|
| Tools that mostly wait (model API over the network, I/O), same process | Yes, 3.87× | 419.4 → 108.4 ms. A parallel batch takes about one call plus 6 ms |
| Same, main server over local HTTP | Yes, 3.71× | 430.7 → 116.1 ms |
| Pure-Python CPU-bound sync tool, same process | No, 0.96× (slightly slower) | 278.9 → 291.2 ms. The 4 calls share one GIL, so they run one at a time anyway |
| Same, main server in another process over HTTP | No, 0.96× | 286.7 → 299.6 ms. All 4 calls still land in one server process |
| Cross-machine proxy, direct to another machine | TBD | Not measured yet (see Table 1) |

Answers:

1. For waiting tools, sending 4 calls at once is 3.7–3.9× faster than one by one, close to the ideal 4×. For a pure-Python CPU-bound sync tool, it is not faster at all (0.96–0.97× in both runs). So the parallel orchestrator mode pays off for stations that call the decision models (network waits), not for pure-Python CPU work inside one server process.
2. Mounting in the same process costs about 3 ms per call (2.9–4.0 ms, including the audit row). Going through local HTTP costs 5.8–8.0 ms per call, roughly twice as much. Recommended mounting for now: mount every sub-server in the same process as the main server, which is what the 2026-12-10 decision does. The cross-machine cost (proxy vs direct) is TBD and will decide whether a proxy is acceptable when something has to move off the Pi.
3. Pipeline: TBD (Table 2).

Limits:

- One machine, shared with other agent sessions (load average 5.7–8.9 on 10 cores). Absolute `cpu` times moved by more than 40% between two back-to-back runs; compare `cpu` rows by their speed-up ratio, not by their absolute p50. The `wait` rows and the speed-up ratios reproduced within 2.4%.
- The `cpu` tool is pure Python. Native libraries that release the GIL while they compute (for example ONNX Runtime inference) may parallelize differently; not measured here.
- `wait` stands in for network calls; real model APIs add their own variance.
- Only Table 1 local rows are measured. Proxy, direct and the whole of Table 2 are TBD.

Next:

- After ROY-658 (Pi install, step 2) and ROY-642 (D1g remote mount) are merged: run the bench server on the Pi behind `tailscale serve` and measure `proxy` and `direct` (steps in README.md), then fill the cross-machine column of Setup and the TBD rows.
- After ROY-633 (D1f pipeline) is merged: run Table 2 with 10 jobs per mode; rerun it with the real decision models after ROY-607.
