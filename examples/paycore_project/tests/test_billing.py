import asyncio
import inspect
from billing_service import process_order_payment, cancel_and_refund, client

def test_client_config():
    assert client.config["api_key"] == "sk_live_98765"
    assert client.config["timeout_ms"] == 15000

def test_process_order_payment_success():
    assert inspect.iscoroutinefunction(process_order_payment), "Must be migrated to async def"
    result = asyncio.run(process_order_payment("usr_42", 49.99))
    assert result == "SUCCESS:tx_usr_42_4999"

def test_process_order_payment_declined():
    result = asyncio.run(process_order_payment("usr_42", -10.0))
    assert result == "FAILED:DECLINED"

def test_cancel_and_refund():
    assert inspect.iscoroutinefunction(cancel_and_refund), "Must be migrated to async def"
    ok = asyncio.run(cancel_and_refund("tx_usr_42_4999", 20.00))
    assert ok is True
