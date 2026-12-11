"""tests/mcp 共用設定。

ROY-677（D1c）：假站預設開（GC_MCP_STUBS 沒設＝on），build_main() 會把命名表上缺的元件都補上。
這個資料夾的測試多半在比「掛了哪些元件」，所以測試時預設關掉；要看假站的測試自己設 on
（或 delenv）。打開後假元件會出現，由 tests/mcp/test_stubs.py 的
test_conftest_defaults_stubs_off_and_on_brings_them_back 確認。
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _stubs_off_by_default(monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")
