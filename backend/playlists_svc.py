"""播放清单。"""
from __future__ import annotations

import time
from fastapi import APIRouter, Header, HTTPException

from audit_svc import write_audit, write_history
from auth import current_user, require_writer
from db import connect, rows_to_list
from locks import acquire, release
from policies import (
    assert_asset_ready,
    assert_playlist_items_ready,
    assert_shadow_asset_enterable,
    playlist_readiness,
)
from validators import require_code, require_playlist_status, require_positive_int, require_title, require_transition

router = APIRouter(prefix="/api/playlists", tags=["playlists"])

# 修链锁名：草稿入清单互斥。甲（正式条目）与乙（影子草案）共用同一把锁，
# 保证两路对打时只有一方落笔，败方零写入。
DRAFT_ITEM_LOCK = "草稿入清单互斥"


def _lock_key(playlist_id: int, asset_id: int) -> str:
    # 锁粒度 = (清单, 素材)：只互斥「同一草稿入同一清单」，不误伤其它素材的正常并发。
    return f"{DRAFT_ITEM_LOCK}:{playlist_id}:{asset_id}"


def _shadow_items(conn, playlist_id: int) -> list[dict]:
    return rows_to_list(
        conn.execute(
            """
            SELECT i.*, a.code asset_code, a.title asset_title, a.kind, a.status asset_status
            FROM playlist_item_shadows i JOIN assets a ON a.id=i.asset_id
            WHERE i.playlist_id=? AND i.status='open' ORDER BY i.seq
            """,
            (playlist_id,),
        ).fetchall()
    )


@router.get("")
def list_playlists(authorization: str | None = Header(default=None)):
    current_user(authorization)
    with connect() as conn:
        rows = rows_to_list(conn.execute("SELECT * FROM playlists ORDER BY id DESC").fetchall())
        for r in rows:
            info = playlist_readiness(conn, r["id"])
            r["shadow_count"] = conn.execute(
                "SELECT COUNT(*) c FROM playlist_item_shadows WHERE playlist_id=? AND status='open'",
                (r["id"],),
            ).fetchone()["c"]
            r["ready_to_publish"] = (
                r["status"] == "ready"
                and info["item_count"] > 0
                and info["draft_item_count"] == 0
            )
            r["blocked_reason"] = info["blocked_reason"]
    return {"items": rows}


@router.get("/{playlist_id}")
def get_playlist(playlist_id: int, authorization: str | None = Header(default=None)):
    current_user(authorization)
    with connect() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
        if not pl:
            raise HTTPException(404, "清单不存在")
        items = rows_to_list(
            conn.execute(
                """
                SELECT i.*, a.code asset_code, a.title asset_title, a.kind, a.resolution,
                       a.status asset_status
                FROM playlist_items i JOIN assets a ON a.id=i.asset_id
                WHERE i.playlist_id=? ORDER BY i.seq
                """,
                (playlist_id,),
            ).fetchall()
        )
        shadows = _shadow_items(conn, playlist_id)
        info = playlist_readiness(conn, playlist_id)
        playlist = dict(pl)
        playlist["ready_to_publish"] = (
            pl["status"] == "ready" and info["item_count"] > 0 and info["draft_item_count"] == 0
        )
        playlist.update(info)
    return {"playlist": playlist, "items": items, "shadow_items": shadows}


@router.post("")
def create_playlist(body: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    require_writer(user)
    code = require_code(body.get("code"), "清单编码")
    title = require_title(body.get("title"), "清单标题")
    status = require_playlist_status(body.get("status") or "draft")
    transition = require_transition(body.get("transition") or "cut")
    loop_flag = 1 if body.get("loop", True) else 0
    with connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO playlists(code,title,status,transition,loop_flag,owner,created_at) VALUES(?,?,?,?,?,?,?)",
                (code, title, status, transition, loop_flag, user["username"], time.time()),
            )
            pid = cur.lastrowid
            conn.commit()
        except Exception as exc:
            raise HTTPException(409, f"清单编码冲突: {exc}") from exc
    write_history("playlist", pid, "create", f"创建清单 {code}", user["username"])
    write_audit(user["username"], "playlist.create", {"id": pid})
    return {"id": pid, "code": code}


@router.post("/{playlist_id}/items")
def add_item(playlist_id: int, body: dict, authorization: str | None = Header(default=None)):
    """甲路径：正式条目。素材未可播则整笔拒写，正式条目零增。"""
    user = current_user(authorization)
    require_writer(user)
    asset_id = require_positive_int(body.get("asset_id"), "素材编号")
    seq = require_positive_int(body.get("seq"), "序号", 1, 999)
    dwell = require_positive_int(body.get("dwell_sec", 10), "停留秒", 1, 3600)
    lock_token = acquire(_lock_key(playlist_id, asset_id), user["username"])
    try:
        with connect() as conn:
            pl = conn.execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
            if not pl:
                raise HTTPException(404, "清单不存在")
            # 联查素材状态：状态闸先于任何写入，且与条目写入同事务。
            asset = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not asset:
                raise HTTPException(404, "素材不存在")
            assert_asset_ready(asset["status"])
            try:
                conn.execute(
                    "INSERT INTO playlist_items(playlist_id,asset_id,seq,dwell_sec) VALUES(?,?,?,?)",
                    (playlist_id, asset_id, seq, dwell),
                )
                conn.commit()
            except Exception as exc:
                raise HTTPException(409, f"序号冲突: {exc}") from exc
    except HTTPException as exc:
        if exc.status_code == 409:
            # 败方禁止成功句：只记拒绝，不记 add_item。
            write_history(
                "playlist",
                playlist_id,
                "add_item_rejected",
                f"拒绝加入素材 {asset_id} seq={seq}: {exc.detail}",
                user["username"],
            )
            write_audit(
                user["username"],
                "playlist.item_rejected",
                {"playlist_id": playlist_id, "asset_id": asset_id, "seq": seq, "reason": exc.detail},
            )
        raise
    finally:
        release(_lock_key(playlist_id, asset_id), lock_token)
    write_history("playlist", playlist_id, "add_item", f"加入素材 {asset_id} seq={seq}", user["username"])
    return {"ok": True}


@router.post("/{playlist_id}/shadow-items")
def add_shadow_item(playlist_id: int, body: dict, authorization: str | None = Header(default=None)):
    """乙路径：草稿只许影子条目草案，正式区零改。"""
    user = current_user(authorization)
    require_writer(user)
    asset_id = require_positive_int(body.get("asset_id"), "素材编号")
    seq = require_positive_int(body.get("seq"), "序号", 1, 999)
    dwell = require_positive_int(body.get("dwell_sec", 10), "停留秒", 1, 3600)
    lock_token = acquire(_lock_key(playlist_id, asset_id), user["username"])
    try:
        with connect() as conn:
            pl = conn.execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
            if not pl:
                raise HTTPException(404, "清单不存在")
            asset = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not asset:
                raise HTTPException(404, "素材不存在")
            assert_shadow_asset_enterable(asset["status"])
            try:
                cur = conn.execute(
                    "INSERT INTO playlist_item_shadows(playlist_id,asset_id,seq,dwell_sec,status,created_at,created_by) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (playlist_id, asset_id, seq, dwell, "open", time.time(), user["username"]),
                )
                sid = cur.lastrowid
                conn.commit()
            except Exception as exc:
                raise HTTPException(409, f"影子序号冲突: {exc}") from exc
    except HTTPException as exc:
        if exc.status_code == 409:
            write_audit(
                user["username"],
                "playlist.shadow_item_rejected",
                {"playlist_id": playlist_id, "asset_id": asset_id, "seq": seq, "reason": exc.detail},
            )
        raise
    finally:
        release(_lock_key(playlist_id, asset_id), lock_token)
    write_history("playlist", playlist_id, "shadow_add_item", f"影子草案素材 {asset_id} seq={seq}", user["username"])
    return {"id": sid, "path": "shadow", "status": "open"}


@router.post("/{playlist_id}/shadow-items/{shadow_id}/promote")
def promote_shadow_item(
    playlist_id: int,
    shadow_id: int,
    authorization: str | None = Header(default=None),
):
    """乙路径升正：素材 ready 才可原子落正式条目。"""
    user = current_user(authorization)
    require_writer(user)
    with connect() as conn:
        probe = conn.execute(
            "SELECT asset_id FROM playlist_item_shadows WHERE id=? AND playlist_id=?",
            (shadow_id, playlist_id),
        ).fetchone()
    if not probe:
        raise HTTPException(404, "影子条目不存在")
    asset_id = probe["asset_id"]
    lock_token = acquire(_lock_key(playlist_id, asset_id), user["username"])
    try:
        with connect() as conn:
            sh = conn.execute(
                "SELECT * FROM playlist_item_shadows WHERE id=? AND playlist_id=?",
                (shadow_id, playlist_id),
            ).fetchone()
            if not sh:
                raise HTTPException(404, "影子条目不存在")
            if sh["status"] != "open":
                raise HTTPException(409, "影子条目不可升正")
            asset = conn.execute("SELECT * FROM assets WHERE id=?", (sh["asset_id"],)).fetchone()
            if not asset:
                raise HTTPException(404, "素材不存在")
            assert_asset_ready(asset["status"])
            try:
                conn.execute(
                    "INSERT INTO playlist_items(playlist_id,asset_id,seq,dwell_sec) VALUES(?,?,?,?)",
                    (playlist_id, sh["asset_id"], sh["seq"], sh["dwell_sec"]),
                )
                conn.execute(
                    "UPDATE playlist_item_shadows SET status='promoted' WHERE id=?",
                    (shadow_id,),
                )
                conn.commit()
            except Exception as exc:
                raise HTTPException(409, f"序号冲突: {exc}") from exc
    except HTTPException as exc:
        if exc.status_code == 409:
            write_audit(
                user["username"],
                "playlist.shadow_promote_rejected",
                {"playlist_id": playlist_id, "shadow_id": shadow_id, "reason": exc.detail},
            )
        raise
    finally:
        release(_lock_key(playlist_id, asset_id), lock_token)
    write_history("playlist", playlist_id, "shadow_promote_item", f"升正影子条目 {shadow_id}", user["username"])
    return {"ok": True, "path": "shadow_promote", "asset_id": sh["asset_id"], "seq": sh["seq"]}


@router.patch("/{playlist_id}")
def patch_playlist(playlist_id: int, body: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    require_writer(user)
    with connect() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
        if not pl:
            raise HTTPException(404, "清单不存在")
        status = require_playlist_status(body.get("status", pl["status"]))
        title = require_title(body.get("title", pl["title"]), "清单标题")
        transition = require_transition(body.get("transition", pl["transition"]))
        if status == "ready":
            # 可播灯：必须联查每条目的素材状态，草稿脏行不得判齐套。
            assert_playlist_items_ready(conn, playlist_id)
        conn.execute(
            "UPDATE playlists SET title=?, status=?, transition=? WHERE id=?",
            (title, status, transition, playlist_id),
        )
        conn.commit()
    write_history("playlist", playlist_id, "patch", f"清单状态={status}", user["username"])
    return {"ok": True}
