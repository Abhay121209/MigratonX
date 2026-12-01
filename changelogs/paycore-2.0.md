# PayCore SDK v2.0.0 Changelog — Breaking Changes

## 1. Client Initialization (`PayCoreClient`)
- **Removed:** Positional `api_key` and `timeout` arguments in `PayCoreClient(api_key, timeout=30)`.
- **New:** Must pass a `config` dict: `PayCoreClient(config={"api_key": "...", "timeout_ms": 30000})`. Note that `timeout` (seconds) is now `timeout_ms` (milliseconds).

## 2. Charging Customers (`charge_card` -> `transactions.create`)
- **Renamed & Moved:** `client.charge_card(user_id, amount, currency="USD")` is removed. Use `await client.transactions.create(user_id=..., amount_cents=..., currency=...)` instead (now asynchronous; enclosing function must be `async def`).
- **Amount Format:** `amount` is no longer a `float` in dollars (e.g., `19.99`). It must be an `int` in minor units/cents (e.g., `round(dollars * 100)` -> `1999`).
- **Return Type Change:** Previously returned a raw transaction ID string (`"tx_123"`). Now returns a `TransactionResponse` object where the ID is accessed via `.tx_id` and status via `.state`.

## 3. Refunding (`refund_transaction` -> `transactions.reverse`)
- **Signature Change:** `client.refund_transaction(tx_id, partial_amount=None)` is replaced by `await client.transactions.reverse(tx_id=tx_id, reason="customer_request", amount_cents=...)` (now asynchronous; enclosing function must be `async def`).
- `reason` is now a required keyword argument (defaults to `"customer_request"` when migrating legacy calls).

## 4. Exception Handling
- **Removed:** `PayCoreDeclinedError` and `PayCoreNetworkError` have been consolidated into a single `PayCoreAPIError` with a `.code` attribute (`"CARD_DECLINED"` or `"NETWORK_TIMEOUT"`).
