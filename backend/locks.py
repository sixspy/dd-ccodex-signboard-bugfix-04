"""写入短锁，防并发双写。"""
from __future__ import annotations

import time
import uuid
from fastapi import APIRouter, Header, HTTPException

from auth import current_user, require_writer
from db import connect

router = APIRouter(prefix="/api/locks", tags=["locks"])


def acquire(lock_key: str, holder: str, ttl_sec: int = 20) -> str:
    """争用核销单段：一条条件 UPSERT 同时完成「查占用 + 抢锁 + 续期」。

    单条语句在 SQLite 内原子执行，杜绝 SELECT/INSERT 之间的双成窗口。
    每次抢锁生成唯一持有凭证（token），续期只认同名同凭证，杜绝同名双成。
    抢锁失败时不写任何行，调用方据此整笔拒写。
    """
    token = f"{holder}@{uuid.uuid4().hex}"
    now = time.time()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO write_locks(lock_key,holder,expires_at) VALUES(?,?,?) "
            "ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder, expires_at=excluded.expires_at "
            "WHERE write_locks.expires_at <= ? OR write_locks.holder = excluded.holder",
            (lock_key, token, now + ttl_sec, now),
        )
        conn.commit()
        if cur.rowcount != 1:
            row = conn.execute(
                "SELECT holder FROM write_locks WHERE lock_key=?",
                (lock_key,),
            ).fetchone()
            current = row["holder"].split("@", 1)[0] if row else "未知"
            raise HTTPException(409, f"资源锁定中：{current}")
    return token


def release(lock_key: str, token: str) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM write_locks WHERE lock_key=? AND holder=?",
            (lock_key, token),
        )
        conn.commit()


@router.post("/acquire")
def api_acquire(body: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    require_writer(user)
    key = (body.get("lock_key") or "").strip()
    if not key:
        raise HTTPException(400, "缺少 lock_key")
    token = acquire(key, user["username"], int(body.get("ttl_sec") or 20))
    return {"ok": True, "lock_key": key, "holder": user["username"], "token": token}


@router.post("/release")
def api_release(body: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    require_writer(user)
    key = (body.get("lock_key") or "").strip()
    token = (body.get("token") or "").strip()
    release(key, token)
    return {"ok": True}
