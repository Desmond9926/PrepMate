"""默认不让测试场次触发本机付费服务。队列集成测试单独启用。"""
import pytest


@pytest.fixture(autouse=True)
def disable_report_worker(monkeypatch):
    monkeypatch.setattr('growth_dashboard.ENABLE_WORKER', False)
