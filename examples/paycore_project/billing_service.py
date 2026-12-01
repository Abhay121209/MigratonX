from paycore_v2 import PayCoreClient, PayCoreAPIError

client = PayCoreClient(config={"api_key": "sk_live_98765", "timeout_ms": 15000})

async def process_order_payment(user_id: str, dollars: float) -> str:
    try:
        resp = await client.transactions.create(user_id=user_id, amount_cents=int(round(dollars * 100)), currency="USD")
        tx_id = resp.tx_id
        return f"SUCCESS:{tx_id}"
    except PayCoreAPIError as e:
        if e.code == "CARD_DECLINED":
            return "FAILED:DECLINED"
        elif e.code == "NETWORK_TIMEOUT":
            return "FAILED:NETWORK"
        else:
            raise




async def cancel_and_refund(tx_id: str, refund_dollars: float | None = None) -> bool:
    cents = int(refund_dollars * 100) if refund_dollars is not None else None
    res = await client.transactions.reverse(tx_id=tx_id, reason="customer_request", amount_cents=cents)
    return res.get("status") == "REFUNDED"
