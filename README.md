# Discord デコ自動販売機 Bot

設計書: [`docs/design.md`](docs/design.md) / Decos API 仕様: [`docs/decos-api.md`](docs/decos-api.md)（decos.gift/llms.txt）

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
| Decos 発注 → ステータスポーリング → ギフトリンクDM納品 | ✅ |
| 商品画像（decos.gift 公開カタログ `/api/catalog` から取得） | ✅ |
| 再起動時、発注済み注文のポーリング再開 | ✅ |
| PayPay 支払い作成・入金確認 (`services/payment/paypay.py`) | ⏸ API仕様待ち（現在は「決済機能は準備中」と表示） |
| 運営用管理パネル | ⏸ PayPay完成後 |

## テスト

```bash
pip install pytest pytest-asyncio
python -m pytest
```
