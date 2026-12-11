# <ID>_<name>: <one-line title>

> Copy this folder to `experiments/<ID>_<name>/` (e.g. `X1a_decision_probe`) and fill every section.
> Keep all four sections even if one is short. Write `TBD` for anything not measured yet.

## Question

What do we want to know, and what decision does the answer feed into?
One or two sentences. If there is a hypothesis or a pass/fail threshold, state it here.

## Setup

| Item | Value |
|---|---|
| machine | Role and hardware, e.g. `Raspberry Pi 5 8GB` or `Mac mini M4 16GB`. No hostnames, IPs or user names. |
| network | e.g. `offline`, `home Wi-Fi 5 GHz`, `wired LAN`, `phone hotspot`. Say `n/a` if nothing goes over the network. |
| versions | OS, Python, and the packages or models that matter (e.g. `onnxruntime 1.20.1`, `MoveNet Lightning`). |
| date | `YYYY-MM-DD` (timezone if the time of day matters). |
| commit | Short SHA of this repo when measured (`git rev-parse --short HEAD`); add `+dirty` if there were uncommitted changes. |

Command(s) used, copied exactly:

```bash
TBD
```

Inputs (data, videos, prompts): name them and say where they come from. Do not commit videos or model files.

## Numbers

Raw numbers first, one row per run or per condition. Say the unit in every column header.
Anything not measured is `TBD` — never leave a cell blank and never guess a value.

| Condition | Metric (unit) | Value | Notes |
|---|---|---|---|
| TBD | TBD | TBD | TBD |

Raw files (CSV, logs) go next to this file and are listed here.

## Conclusion

Answer the Question in one or two sentences, based only on the Numbers above.
Then: limits of this measurement, and what to do next.
