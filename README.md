# Discord デコ自動販売機 Bot

設計書: [`docs/design.md`](docs/design.md)

コマンドなし。起動すると `PANEL_CHANNEL_ID` のチャンネルに購入パネルを自動設置（再起動時は既存パネルを更新）。

## フロー（全自動）

```
購入パネル「デコを購入する」→ SKU / Shop URL 入力
  → Decos /quote → 「値段〇〇円、このデコでよろしいですか？」[OK][キャンセル]
  → DMに PayPay 支払いページ
  → 入金検知 → Decos /order → ギフトリンクを DM に送信
```

## 起動

```bash
pip install -r requirements.txt
cp .env.example .env
python -m bot.main
```

## 実装状況

| 項目 | 状態 |
|---|---|
| 購入パネル自動設置・入力モーダル | ✅ |
| SKU / Shop URL 正規化 | ✅ |
| Decos quote（設計書の仕様どおり） | ✅ |
| 価格確認画面 / キャンセル / 期限切れ処理 | ✅ |
| 入金検知 → 自動仕入れ → DM納品 の流れ | ✅（下記の仕様待ち部分を除く） |
| PayPay 支払い作成・入金確認 (`services/payment/paypay.py`) | ⏸ API仕様待ち（現在は「決済機能は準備中」と表示） |
| Decos 注文レスポンス・ギフトリンク取得 (`DecosClient.get_gift_link`) | ⏸ API仕様待ち |
| decos.gift からの画像取得 (`DecosClient.get_image_url`) | ⏸ API仕様待ち |
| 運営用管理パネル | ⏸ PayPay完成後 |

## テスト

```bash
pip install pytest pytest-asyncio
python -m pytest
```
