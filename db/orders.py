"""orders テーブルへのアクセス。"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from . import models as m


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_order_id() -> str:
    # 送金メッセージに書きやすい短めのID
    return "D" + secrets.token_hex(4).upper()


class OrderRepo:
    def __init__(self, path: str):
        self._path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.executescript(m.SCHEMA)
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "DB not connected"
        return self._db

    async def create(self, *, user_id: int, sku: str, original_input: str, item_name: str,
                     image_url: str | None, price_eur: float, price_jpy: int) -> dict[str, Any]:
        oid = new_order_id()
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
        async with self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id.upper(),)) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def update(self, order_id: str, **fields: Any) -> None:
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        await self.db.execute(f"UPDATE orders SET {cols} WHERE id = ?", (*fields.values(), order_id))
        await self.db.commit()

    async def transition(self, order_id: str, from_states: tuple[str, ...] | str, to_state: str,
                         **fields: Any) -> bool:
        """from_states のときだけ to_state に遷移（二重処理防止）。成功で True。"""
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

    async def list_by_status(self, *states: str) -> list[dict[str, Any]]:
        ph = ",".join("?" for _ in states)
        async with self.db.execute(
            f"SELECT * FROM orders WHERE status IN ({ph}) ORDER BY created_at", states
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def list_recent(self, limit: int = 20, user_id: int | None = None,
                          status: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM orders WHERE 1=1"
        args: list[Any] = []
        if user_id is not None:
            q += " AND discord_user_id = ?"
            args.append(str(user_id))
        if status:
            q += " AND status = ?"
            args.append(status)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        async with self.db.execute(q, args) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def count_active_for_user(self, user_id: int) -> int:
        ph = ",".join("?" for _ in m.ACTIVE_STATES)
        async with self.db.execute(
            f"SELECT COUNT(*) FROM orders WHERE discord_user_id = ? AND status IN ({ph})",
            (str(user_id), *m.ACTIVE_STATES),
        ) as cur:
            row = await cur.fetchone()
        return int(row[0])

    async def expired_pending(self) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM orders WHERE status = ? AND payment_expires_at IS NOT NULL AND payment_expires_at < ?",
            (m.PENDING_PAYMENT, now_iso()),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def stale_confirm(self, minutes: int = 15) -> list[dict[str, Any]]:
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

    async def get_setting(self, key: str) -> str | None:
        async with self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.db.commit()
