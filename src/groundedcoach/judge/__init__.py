"""Form Judge（D3a）：某一下的關鍵幀＋題號 → 每題的選擇、機率、能不能判。

入口：service.ask_rep；經 MCP 是 judge_ask_rep（mcp/servers/judge.py）。
模型接在 providers/（介面見 providers/__init__.py）；門檻和逾時在 settings.py。
"""
