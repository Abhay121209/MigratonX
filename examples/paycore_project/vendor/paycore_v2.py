from dataclasses import dataclass

class PayCoreAPIError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code

@dataclass
class TransactionResponse:
    tx_id: str
    state: str
    amount_cents: int

class _TransactionsNamespace:
    async def create(self, *, user_id: str, amount_cents: int, currency: str = "USD") -> TransactionResponse:
        if not isinstance(amount_cents, int):
            raise TypeError("amount_cents must be an integer in minor units")
        if amount_cents <= 0:
            raise PayCoreAPIError("Invalid amount", code="CARD_DECLINED")
        return TransactionResponse(tx_id=f"tx_{user_id}_{amount_cents}", state="SETTLED", amount_cents=amount_cents)

    async def reverse(self, *, tx_id: str, reason: str, amount_cents: int | None = None) -> dict:
        if not reason:
            raise ValueError("reason is required")
        return {"reversed_tx": tx_id, "reason": reason, "amount_cents": amount_cents, "status": "REFUNDED"}

class PayCoreClient:
    def __init__(self, config: dict):
        if not isinstance(config, dict) or "api_key" not in config or "timeout_ms" not in config:
            raise ValueError("PayCoreClient requires config dict with 'api_key' and 'timeout_ms'")
        self.config = config
        self.transactions = _TransactionsNamespace()
