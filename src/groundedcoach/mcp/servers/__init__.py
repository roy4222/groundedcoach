"""子 server 放這裡：一個檔一個 namespace，主 server 啟動時依檔名順序自動掛載。

每個檔 `<namespace>.py` 要有兩個名字：

    NAMESPACE = "vision"   # 小寫英文字母開頭，只能有小寫英數與底線；不能和別的檔重複
    server = FastMCP("vision")

掛載後的名字（fastmcp 4.0.3 的 Namespace transform）：
    tool、prompt：  <namespace>_<原名>          例 lookup → vision_lookup
    resource、模板： <scheme>://<namespace>/<原路徑>  例 gc://rules/{x} → gc://vision/rules/{x}

底線開頭的檔（例 `_helpers.py`）和子資料夾不會被掃。
4.0.3 上不要用：帶 `{?query}` 的 resource 模板、沒有 `://` 的 URI、工具回傳 ResourceLink。
"""
