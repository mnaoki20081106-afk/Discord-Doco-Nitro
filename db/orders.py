"""DBアクセス（注文・LTCウォレット・設定）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from . import models as m


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OrderRepo:
    def __init__(self, path: str):
        self._path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(m.SCHEMA)
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "DB not connected"
        return self._db

    # ------------------------------------------------------------------ orders
    async def create(self, *, user_id: int, sku: str, original_input: str, item_name: str,
                     image_url: str | None, price_eur: float, price_jpy: int) -> dict[str, Any]:
        oid = str(uuid.uuid4())
        ts = now_iso()
        await self.db.execute(
            """INSERT INTO orders (id, discord_user_id, sku, original_input, item_name, image_url,
                   price_eur, price_jpy, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (oid, str(user_id), sku, original_input, item_name, image_url, price_eur, price_jpy,
             m.PENDING_CONFIRM, ts, ts),
        )
        await self.db.commit()
        return await self.get(oid)  # type: ignore[return-value]

    async def get(self, order_id: str) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def transition(self, order_id: str, from_states: tuple[str, ...] | str, to_state: str,
                         **fields: Any) -> bool:
        """現在の状態が from_states のときだけ to_state に遷移する（二重処理防止）。"""
        if isinstance(from_states, str):
            from_states = (from_states,)
        fields["status"] = to_state
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        ph = ",".join("?" for _ in from_states)
        cur = await self.db.execute(
            f"UPDATE orders SET {cols} WHERE id = ? AND status IN ({ph})",
            (*fields.values(), order_id, *from_states),
        )
        await self.db.commit()
        return cur.rowcount == 1

    async def update(self, order_id: str, **fields: Any) -> None:
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        await self.db.execute(f"UPDATE orders SET {cols} WHERE id = ?", (*fields.values(), order_id))
        await self.db.commit()

    async def list_by_status(self, *states: str) -> list[dict[str, Any]]:
        ph = ",".join("?" for _ in states)
        async with self.db.execute(
            f"SELECT * FROM orders WHERE status IN ({ph}) ORDER BY created_at", states
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def list_recent(self, limit: int) -> list[dict[str, Any]]:
        async with self.db.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (limit,)) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def pending_ltc(self) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM orders WHERE status = ? AND payment_method = ?", (m.PENDING_PAYMENT, m.METHOD_LTC)
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def ltc_amount_in_use(self, address: str, sats: int) -> bool:
        async with self.db.execute(
            "SELECT 1 FROM orders WHERE ltc_address = ? AND ltc_amount_sats = ? AND status IN (?, ?)",
            (address, sats, m.PENDING_PAYMENT, m.PENDING_CONFIRM),
        ) as cur:
            return await cur.fetchone() is not None

    async def ltc_txid_used(self, txid: str) -> bool:
        async with self.db.execute("SELECT 1 FROM orders WHERE ltc_txid = ?", (txid,)) as cur:
            return await cur.fetchone() is not None

    async def expired_pending(self) -> list[dict[str, Any]]:
        """期限切れの支払い待ち（LTC で着金検知済みのものは除く）。"""
        async with self.db.execute(
            "SELECT * FROM orders WHERE status = ? AND payment_expires_at < ? AND ltc_txid IS NULL",
            (m.PENDING_PAYMENT, now_iso()),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def stale_confirm(self, minutes: int) -> list[dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        async with self.db.execute(
            "SELECT * FROM orders WHERE status = ? AND created_at < ?", (m.PENDING_CONFIRM, cutoff)
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def sales_summary(self) -> dict[str, Any]:
        async with self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(price_jpy),0), COALESCE(SUM(price_eur),0) FROM orders WHERE status = ?",
            (m.DELIVERED,),
        ) as cur:
            c, jpy, eur = await cur.fetchone()
        return {"count": c, "jpy": jpy, "eur": eur}

    # ------------------------------------------------------------------ LTC wallets
    async def add_wallet(self, address: str, label: str) -> bool:
        try:
            await self.db.execute("INSERT INTO ltc_wallets(address, label, created_at) VALUES (?,?,?)",
                                  (address, label, now_iso()))
        except aiosqlite.IntegrityError:
            return False
        await self.db.commit()
        return True

    async def remove_wallet(self, address: str) -> None:
        await self.db.execute("DELETE FROM ltc_wallets WHERE address = ?", (address,))
        await self.db.commit()

    async def wallets(self) -> list[dict[str, Any]]:
        async with self.db.execute("SELECT * FROM ltc_wallets ORDER BY created_at") as cur:
            return [dict(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------------ settings
    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        async with self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return row[0] if row else default

    async def set_setting(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.db.commit()
