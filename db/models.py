"""スキーマ定義とステータス定数。"""

PENDING_CONFIRM = "pending_confirm"
PENDING_PAYMENT = "pending_payment"
PAYMENT_REPORTED = "payment_reported"  # manual: ユーザーが支払い完了を報告済み・管理者確認待ち
PAID = "paid"
ORDERING = "ordering"
DELIVERED = "delivered"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"
REFUNDED = "refunded"

ACTIVE_STATES = (PENDING_CONFIRM, PENDING_PAYMENT, PAYMENT_REPORTED, PAID, ORDERING)

STATUS_LABEL = {
    PENDING_CONFIRM: "確認待ち",
    PENDING_PAYMENT: "支払い待ち",
    PAYMENT_REPORTED: "入金確認待ち",
    PAID: "入金済み",
    ORDERING: "仕入れ中",
    DELIVERED: "納品完了",
    FAILED: "失敗",
    CANCELLED: "キャンセル",
    EXPIRED: "期限切れ",
    REFUNDED: "返金済み",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id                          TEXT PRIMARY KEY,
    discord_user_id             TEXT NOT NULL,
    sku                         TEXT NOT NULL,
    original_input              TEXT NOT NULL,
    item_name                   TEXT,
    image_url                   TEXT,
    price_eur                   REAL,
    price_jpy                   INTEGER,
    status                      TEXT NOT NULL,
    payment_provider            TEXT,
    paypay_merchant_payment_id  TEXT,
    decos_order_id              TEXT,
    gift_link                   TEXT,
    error                       TEXT,
    created_at                  TEXT NOT NULL,
    updated_at                  TEXT NOT NULL,
    payment_expires_at          TEXT,
    paid_at                     TEXT,
    delivered_at                TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(discord_user_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""
