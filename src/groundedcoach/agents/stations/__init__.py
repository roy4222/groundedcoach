"""流程的站：一站一個檔 `<nn>_<名>.py`，模組裡要有 `station`（介面見 agents/base.py）。

段號 `<nn>` 小的先跑，同段號在 parallel 模式一起跑。這張票（D1d）只定介面，真的站由各自的票加：
05 正規化（D7a2）、10 取背景與標準、30 骨架、40 決策模型、45 休息建議（D5a3）、50 Coach（D6a）、
60 Verifier（D6b3）、62 逐下檢查清單（D6b5）、65 報告保底、70 存檔、80 System 1 對照（D6a4）。
站只能經 ctx.mcp／ctx.mcp_readonly 呼叫 MCP，不 import server、store、vision。
"""
