"""端點檔：每個 `<名>.py` 要有 `routes`（Starlette 的 Route 或 WebSocketRoute 清單）。

app 建立時依檔名順序掃描註冊（`app.discover_routes`）；加端點只加檔，不改 app.py。
底線開頭的檔不掃。
"""
