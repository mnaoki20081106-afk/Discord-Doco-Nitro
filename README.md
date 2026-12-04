# Discord デコ自動販売機 Bot

SKU ID / Discord Shop URL を指定してデコを購入できる自販機 Bot。
Decos.gift Reseller API で価格取得・仕入れを行い、ギフトリンクを購入者の DM に届ける。
設計書: [`docs/design.md`](docs/design.md)

> **支払いについて**: PayPay API は仕様変更のため **保留中**。現在は `PAYMENT_PROVIDER=manual`
> （ユーザーが送金→「支払い完了を報告」→ 管理者が承認ボタン）で運用する。
> PayPay は `services/payment/paypay.py` にインターフェースだけ用意してあり、実装後 `PAYMENT_PROVIDER=paypay` で切り替える。

## フロー

```
自販機パネル「デコを購入する」 or /buy input:<SKU or URL>
  → SKU 正規化 → Decos /quote → 画像解決
  → 「値段〇〇円、このデコでよろしいですか？」[注文する][キャンセル]
  → DM に支払い案内 [支払い完了を報告][キャンセル]（期限 30 分）
  → 管理者チャンネルに承認依頼 [入金確認OK][否認]
  → OK → Decos 残高チェック → /order → ギフトリンクをポーリング
  → 購入者の DM にギフトリンク送信（失敗時は /orders で再表示可）
```

## セットアップ

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 値を埋める
python -m bot.main
```

Discord Developer Portal で Bot を作成し、`bot` + `applications.commands` スコープで招待
（権限: メッセージ送信 / 埋め込みリンク）。特権 Intent は不要。

起動後、販売チャンネルで `/admin panel` を実行すると自販機パネルが設置される。

### 主な設定 (.env)

| 変数 | 内容 |
|---|---|
| `ADMIN_CHANNEL_ID` | 入金承認依頼・エラー・残高不足の通知先 |
| `ADMIN_ROLE_ID` | 管理コマンドを使えるロール（未設定ならサーバー管理権限者） |
| `EUR_JPY_RATE` / `FEE_RATE` / `MIN_PRICE_JPY` | `price_jpy = max(ceil(eur × rate × (1+fee)), min)` |
| `MANUAL_PAYMENT_INSTRUCTIONS` | DM に出す支払い案内（`{amount}` `{order_id}` 置換） |
| `PAYMENT_TIMEOUT_MINUTES` | 支払い期限 |
| `DECOS_ORDER_STATUS_PATH` / `DECOS_BALANCE_PATH` | Decos の注文状態・残高 API パス（ドキュメントに合わせて調整） |
| `DECOS_LOW_BALANCE_EUR` | これを下回ると管理者通知 |

## コマンド

**ユーザー**
- `/buy input:` — SKU か Shop URL で購入
- `/orders` — 自分の注文履歴（納品済みギフトリンクも本人にだけ再表示）

**管理者 `/admin`**
- `panel` — 自販機パネル設置
- `approve` / `reject` — 入金承認・否認（通知のボタンでも可）
- `retry [force_reorder]` — 残高不足・タイムアウト等で止まった注文の再実行
- `deliver gift_link:` — ギフトリンクを手動納品
- `refund` — 返金済みにマーク（返金自体は手動）
- `order` / `orders [status] [user]` — 注文確認
- `balance` — Decos 残高・売上・粗利
- `quote` — 仕入れ値と販売価格の確認のみ
- `setimage sku asset_or_url [kind]` — SKU の画像を登録（`data/sku_images.json`）

## 注文ステータス

`pending_confirm` → `pending_payment` → `payment_reported` → `paid` → `ordering` → `delivered`
異常系: `cancelled` / `expired` / `failed` / `refunded`

## 安全設計

- 状態遷移は DB の条件付き UPDATE で原子的に行い、二重承認・二重発注を防止
- Decos `/order` はリトライしない。通信エラーで結果不明な場合は自動で再発注せず管理者に確認を求める
- 残高不足時は `paid` のまま保留 → チャージ後 `/admin retry`
- 再起動時、`paid` / `ordering` の注文は自動で処理再開。ボタンは再起動後も有効
- ギフトリンクは DM と本人限定表示のみ。ログ上のギフトリンク・API キーはマスク
- DM を受け取れないユーザーは注文確定前に弾く

## 画像

1. `data/sku_images.json`（`/admin setimage` で登録）
   値は asset hash / 画像 URL / `{"type": "nameplate", "asset": "..."}`
2. Discord の collectibles 公開エンドポイント（取れれば）
3. 取れなければ名前と価格のみで確認画面

## テスト

```bash
pip install pytest pytest-asyncio
python -m pytest
```

## Decos API について

Decos のドキュメントには環境上アクセスできなかったため、レスポンス解析は寛容に実装している
（`items`/`price`/`name`、注文 ID は `id`/`order_id`、ギフトリンクはレスポンス全体から `discord.gift/...` を探索）。
実際の注文状態・残高エンドポイントが異なる場合は `.env` のパスを変更する。
