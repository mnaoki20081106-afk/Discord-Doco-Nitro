# Discord デコ自動仕入れBot 設計書

**バージョン**: 1.1  
**作成日**: 2026-12-05  
**目的**: Claude等のAIに実装を依頼するための設計ドキュメント

---

## 1. 概要

ユーザーがDiscord Botに **SKU ID** または **Discord ShopのURL** を入力すると、Decos.giftのResellerAPIで価格を取得し、画像付きで確認を取る。  
ユーザーがOKした後にPayPay（Web Payment）で入金を受け、入金確認後にDecosで自動仕入れし、ギフトリンクをユーザーのDMに送信する。

### メインフロー

```
ユーザーが SKU または Discord Shop URL を入力
        ↓
Decos /quote で価格取得 + 商品名取得
        ↓
画像を解決して表示
        ↓
「値段〇〇円、このデコでよろしいですか？」確認ボタン
        ↓ OK
PayPay Web Payment で支払いコード生成・ユーザーに提示
        ↓ 入金完了検知
Decos /order で仕入れ実行
        ↓
ギフトリンク取得後、ユーザーのDMに送信
```

---

## 2. 技術スタック（Python推奨）

PayPay側がPythonで扱いやすいため、全体をPythonで統一する。

| 項目 | 推奨技術 | 備考 |
|------|----------|------|
| 言語 | Python 3.11+ | |
| Discordライブラリ | discord.py 2.x | 非同期対応が強い |
| HTTPクライアント | httpx または aiohttp | Decos / PayPay呼び出し用 |
| データベース | SQLite（aiosqlite）または PostgreSQL | 小規模ならSQLiteで十分 |
| 決済 | PayPay Open Payment API（Web Payment） | 公式Python SDK or 自前実装 |
| 仕入れ先 | Decos.gift Reseller API | REST |
| 環境変数管理 | python-dotenv | |
| ホスティング | VPS / Railway / Render など | Webhook受信可能な環境 |

**補足**:
- PayPay公式はJava/Node寄りだが、Pythonでの実装事例・非公式SDKが存在する。必要に応じてHMAC署名を自前で実装する。
- discord.pyは成熟しており、Modal・Button・Embedの扱いが容易。

---

## 3. 入力対応仕様

ユーザー入力は以下の2形式を受け付ける。

### 3.1 SKU ID
- 例: `1207048049571139584`
- 数字のみの長い文字列

### 3.2 Discord Shop URL
- 例: `https://discord.com/shop#itemSkuId=1207048049571139584`
- または `https://discord.com/shop/...` 形式
- 正規表現で `itemSkuId=(\d+)` を抽出してSKUに変換する

**実装時の処理**:
1. 入力文字列を受け取る
2. URLの場合はSKUを抽出
3. 抽出失敗・不正な形式の場合はエラーメッセージを返す
4. 有効なSKUに正規化してからDecos APIを呼ぶ

Decos APIは両方の形式を `links` フィールドで直接受け付け可能だが、Bot側で正規化しておくと管理しやすい。

---

## 4. 外部API仕様

### 4.1 Decos.gift Reseller API

- **Base URL**: `https://decos.gift`
- **認証**: リクエストヘッダー `X-API-Key: deco_xxxxxxxx`
- **前提**: 事前にEUR残高をチャージしておくこと

#### Quote（価格取得）

```
POST /api/v1/quote
Content-Type: application/json
X-API-Key: deco_...

{
  "links": "1207048049571139584"
}
```

または

```json
{
  "links": "https://discord.com/shop#itemSkuId=1207048049571139584"
}
```

複数の場合は改行区切り。

**レスポンス例**:
```json
{
  "items": [
    {
      "sku": "1207048049571139584",
      "name": "Some Decoration Name",
      "price": 1.45
    }
  ]
}
```

- `price` はリセラー価格（EUR）

#### Order（仕入れ）

```
POST /api/v1/order
Content-Type: application/json
X-API-Key: deco_...

{
  "links": "1207048049571139584"
}
```

- 残高から即時引き落とし
- ギフトリンク生成は非同期（約1分/件程度）
- 注文後にステータスをポーリングして `discord.gift/...` 形式のリンクを取得する
- ギフトリンクの有効期限は約47時間

### 4.2 PayPay Web Payment

- 公式ドキュメント: PayPay for Developers の「ウェブペイメント」
- 主なエンドポイント:
  - `POST /v2/codes` … 支払いコード（QR/URL）作成
  - `GET /v2/codes/payments/{merchantPaymentId}` … 決済状況確認
- ユーザーには支払い用URLを提示
- 入金完了は **Webhook** 推奨（ポーリングでも可）
- 加盟店登録とSandboxでの十分なテストが必須

### 4.3 デコ画像の取得

Decosのquoteレスポンスには画像URLが含まれない可能性が高い。

**対応方針（優先順）**:

1. **ローカルマッピングDB**を用意する（SKU → asset hash）
2. Discordのcollectibles関連エンドポイントでSKUからassetを解決する
3. 画像取得に失敗した場合は「名前 + 価格」のみで確認画面を出す（フォールバック）

アバターデコレーションのCDN例:
```
https://cdn.discordapp.com/avatar-decoration-presets/{asset}.png?size=256
```

ネームプレートやエフェクトは別のパスになる場合があるため、種類ごとに対応を分ける。

---

## 5. データモデル

### orders テーブル

| カラム名 | 型 | 説明 |
|----------|-----|------|
| id | TEXT (UUID) | 主キー |
| discord_user_id | TEXT | 注文したDiscordユーザーID |
| sku | TEXT | 正規化後のSKU |
| original_input | TEXT | ユーザーが入力した元の文字列（SKU or URL） |
| item_name | TEXT | 商品名 |
| price_eur | REAL | Decos仕入れ価格（EUR） |
| price_jpy | INTEGER | ユーザーへの請求額（円） |
| status | TEXT | 後述のステータス |
| paypay_merchant_payment_id | TEXT | PayPayのmerchantPaymentId |
| decos_order_id | TEXT | Decos側の注文ID（あれば） |
| gift_link | TEXT | 最終的に送信したギフトリンク |
| created_at | DATETIME | 作成日時 |
| updated_at | DATETIME | 更新日時 |
| paid_at | DATETIME | 入金確認日時 |
| delivered_at | DATETIME | 納品日時 |

### status の値

- `pending_confirm` … 確認待ち
- `pending_payment` … 支払い待ち
- `paid` … 入金済み・仕入れ待ち
- `ordering` … Decos注文中
- `delivered` … 納品完了
- `failed` … 失敗
- `cancelled` … キャンセル
- `expired` … 支払い期限切れ

---

## 6. ユーザーフロー詳細

### Step 1: 入力受付

- スラッシュコマンド例: `/buy input:（SKUまたはURL）`
- またはボタン → Modalで入力
- 入力値を正規化（URLならSKU抽出）

### Step 2: 価格・画像確認

1. Decos `/quote` を呼び出す
2. 画像を解決（可能なら）
3. Embedで以下を表示:
   - 商品名
   - 請求額（円）
   - デコ画像（取得できた場合）
   - 「この内容で注文しますか？」ボタン（OK / キャンセル）

**円換算ルール**は必ず明示する（例）:
```
price_jpy = math.ceil(price_eur * EUR_JPY_RATE * (1 + FEE_RATE))
```
- `EUR_JPY_RATE`: 固定レート or 外部APIで取得
- `FEE_RATE`: 利益・手数料（例: 0.15 = 15%）

### Step 3: 支払い

- OKが押されたらPayPayで支払いコードを作成
- ユーザーに支払いURLをDMで送信（推奨）
- 有効期限を短めに設定（例: 15〜30分）
- 注文ステータスを `pending_payment` に更新

### Step 4: 入金確認後

1. PayPayで支払い完了を検知（Webhook優先）
2. ステータスを `paid` に更新
3. Decos `/order` を実行
4. ギフトリンクが生成されるまでポーリング
5. ユーザーのDMにギフトリンクを送信
6. ステータスを `delivered` に更新

---

## 7. 重要な設計上の注意点

### 残高管理（Decos）
- Decosは前払いEUR残高方式
- ボット側で残高を監視し、不足しそうな場合は管理者に通知する仕組みを入れる
- ユーザーからのPayPay入金とDecos残高は完全に分離して管理する

### 為替・手数料
- Decos = EUR、PayPay = JPY
- 円換算レートと手数料（利益率）を最初に決定し、コード上で固定または設定可能にする

### エラーハンドリング
以下をすべてカバーする:
- 不正なSKU / URL
- Quote失敗（存在しない商品など）
- PayPay支払いタイムアウト・失敗
- Decos注文失敗（残高不足・一時エラー）
- ギフトリンク取得失敗
- DM送信失敗（ユーザーがDMを拒否している場合など）

失敗時はユーザーに分かりやすいメッセージを返し、必要に応じて返金フローを用意する。

### セキュリティ
- すべてのAPIキー（Decos / PayPay / Discord Token）は環境変数で管理
- 支払い完了の判定は必ずサーバー側で行う
- ギフトリンクは**絶対に公開チャンネルに出さない**（DMのみ）
- ログに機密情報を出さない

### Discord側の制約
- Interactionの有効期限に注意
- コンポーネントのタイムアウト処理を実装
- 大量注文時のレート制限を考慮

---

## 8. 推奨ディレクトリ構成

```
project/
├── bot/
│   ├── __init__.py
│   ├── main.py                 # エントリーポイント
│   ├── cogs/
│   │   └── buy.py              # /buy コマンド・インタラクション
│   └── views/
│       └── confirm.py          # 確認ボタンView
├── services/
│   ├── decos.py                # Decos quote / order
│   ├── paypay.py               # PayPay code作成・決済確認
│   ├── image_resolver.py       # SKU → 画像URL解決
│   └── currency.py             # EUR→JPY換算
├── db/
│   ├── models.py
│   └── orders.py
├── utils/
│   └── parser.py               # SKU / URL 正規化
├── config.py                   # 設定読み込み
├── .env.example
└── requirements.txt
```

---

## 9. 環境変数例（.env）

```env
DISCORD_TOKEN=your_discord_bot_token
DISCORD_GUILD_ID=optional_guild_id

DECOS_API_KEY=deco_xxxxxxxx

PAYPAY_API_KEY=...
PAYPAY_API_SECRET=...
PAYPAY_MERCHANT_ID=...

EUR_JPY_RATE=160.0
FEE_RATE=0.15

DATABASE_URL=sqlite+aiosqlite:///./bot.db
```

---

## 10. 実装優先順位

1. SKU / URL正規化 + Decos quote → 確認ボタンまでの基本フロー
2. 画像解決（可能な範囲で）
3. PayPay支払いコード作成と入金検知
4. Decos order + ギフトリンク取得・DM送信
5. エラー処理・管理者通知・残高監視
6. 注文履歴確認コマンド（管理者用）
7. ログ整備・運用改善

---

## 11. 補足・今後の拡張候補

- 人気デコのプリセット選択（Select Menu）
- 名前検索機能（別途カタログキャッシュが必要）
- 複数商品の一括注文
- 管理者向け残高・売上ダッシュボード
- 返金自動化

---

**この設計書をClaudeに渡す際の指示例**:

> この設計書に従って、Python + discord.py でDiscordデコ自動仕入れBotを実装してください。  
> SKUとDiscord Shop URLの両方に対応し、PayPay Web PaymentとDecos.gift APIを使用します。  
> まずは基本フロー（入力 → quote → 確認）から実装を始めてください。
