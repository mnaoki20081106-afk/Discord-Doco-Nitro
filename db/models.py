"""スキーマ定義とステータス（設計書 5章）。"""

PENDING_CONFIRM = "pending_confirm"
PENDING_PAYMENT = "pending_payment"
PAID = "paid"
ORDERING = "ordering"
DELIVERED = "delivered"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id                          TEXT PRIMARY KEY,
    discord_user_id             TEXT NOT NULL,
    sku                         TEXT NOT NULL,
    original_input              TEXT NOT NULL,
    item_name                   TEXT,
    price_eur                   REAL,
    price_jpy                   INTEGER,
    status                      TEXT NOT NULL,
    paypay_merchant_payment_id  TEXT,
    decos_order_id              TEXT,
    gift_link                   TEXT,
    created_at                  TEXT NOT NULL,
    updated_at                  TEXT NOT NULL,
    payment_expires_at          TEXT,
    paid_at                     TEXT,
    delivered_at                TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""
