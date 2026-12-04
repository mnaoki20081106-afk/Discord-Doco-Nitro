# Discord デコ自動販売機 Bot

設計書: [`docs/design.md`](docs/design.md) / Decos API 仕様: [`docs/decos-api.md`](docs/decos-api.md)

## 購入の流れ（全自動）

```
購入パネル「デコを購入する」→ デコの URL（または SKU）入力
  → 画像と価格を表示 → [PayPay で支払う] [LTC で支払う] [キャンセル]
     PayPay: 送金リンク入力 → 受取（金額一致を確認）
     LTC   : 送金先アドレスと金額を表示 → 着金・承認を自動確認
  → Decos で仕入れ → 購入者の DM にギフトリンク（取引終了）
```

## 管理用総括パネル `/admin panel`

コマンドはこれだけ（サーバー管理者のみ）。実行したチャンネルに管理パネルを設置し、エラー等の通知もそこに届く。

| 機能 | 内容 |
|---|---|
| PayPay ログイン / OTP 入力 | 受取用アカウントにログイン（SMS 認証対応）。以後1時間ごとに自動更新、失敗時は通知 |
| LTC ウォレット追加 / 削除 | 受取アドレスを登録（実在アドレスか確認）。複数登録可 |
| LTC 承認数 | 何承認で入金確定するか（1〜6） |
| 購入パネル設置 | チャンネルを選ぶと設置（既存パネルは置き換え） |
| 販売 ON/OFF | 停止中は購入パネルが受付しない |
| 価格設定 | 1€あたりの円・手数料率（`price_jpy = ceil(€ × レート × (1+手数料))`） |
| 注文一覧 | 最新20件 |
| 要対応注文 | PayPay一時保留・受取結果不明・仕入れ失敗。入金確認後に「仕入れて納品」または「取引終了」 |

## 支払い

- **PayPay**: `vendor/paypaython`（受け取ったライブラリそのまま）で購入者の送金リンクを受け取る。
  ログイン情報は `vendor/paypaython/data/` に暗号化保存（git 管理外）。
- **LTC**: 注文ごとに端数を付けた一意の金額を提示し、litecoinspace.org で着金を確認。
  レートは CoinGecko の LTC/JPY。期限 30 分（期限内に送金検知されたものは承認まで待つ）。

## ボタン絵文字

`assets/emoji/paypay.gif` `assets/emoji/ltc.gif` を起動時に Bot のアプリ絵文字として自動登録して使う。

## 起動

```bash
pip install -r requirements.txt
cp .env.example .env   # DISCORD_TOKEN と DECOS_API_KEY
python -m bot.main
```

1. 管理用チャンネルで `/admin panel`
2. パネルから PayPay ログイン・LTC ウォレット追加
3. 「購入パネルを設置するチャンネルを選択」で販売チャンネルを選ぶ

## テスト

```bash
pip install pytest pytest-asyncio
python -m pytest
```
