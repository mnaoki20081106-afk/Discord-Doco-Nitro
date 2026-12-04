"""スキーマ定義とステータス。"""

PENDING_CONFIRM = "pending_confirm"    # 価格提示中
PENDING_PAYMENT = "pending_payment"    # 支払い待ち
PAYMENT_HOLD = "payment_hold"          # PayPay 一時保留（要対応）
PAYMENT_REVIEW = "payment_review"      # 受取結果不明（要対応）
PAID = "paid"
ORDERING = "ordering"
DELIVERED = "delivered"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"

NEEDS_ATTENTION = (PAYMENT_HOLD, PAYMENT_REVIEW, FAILED)

STATUS_LABEL = {
    PENDING_CONFIRM: "価格提示中",
    PENDING_PAYMENT: "支払い待ち",
    PAYMENT_HOLD: "PayPay保留",
    PAYMENT_REVIEW: "受取結果不明",
    PAID: "入金済み",
    ORDERING: "仕入れ中",
    DELIVERED: "納品完了",
    FAILED: "失敗",
    CANCELLED: "キャンセル",
    EXPIRED: "期限切れ",
}

METHOD_PAYPAY = "paypay"
METHOD_LTC = "ltc"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id                  TEXT PRIMARY KEY,
    discord_user_id     TEXT NOT NULL,
    sku                 TEXT NOT NULL,
    original_input      TEXT NOT NULL,
    item_name           TEXT,
    image_url           TEXT,
    price_eur           REAL,
    price_jpy           INTEGER,
    status              TEXT NOT NULL,
    payment_method      TEXT,
    paypay_payment_id   TEXT,
    ltc_address         TEXT,
    ltc_amount_sats     INTEGER,
    ltc_txid            TEXT UNIQUE,
    decos_order_id      TEXT,
    gift_link           TEXT,
    note                TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    payment_expires_at  TEXT,
    paid_at             TEXT,
    delivered_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

CREATE TABLE IF NOT EXISTS ltc_wallets (
    address     TEXT PRIMARY KEY,
    label       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""
