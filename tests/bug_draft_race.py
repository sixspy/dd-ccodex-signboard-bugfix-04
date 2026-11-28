"""锁红 · 修链锁名「草稿入清单互斥」两路对打。

双路压测走 duel_draft_item_pack：同一草稿素材、同一清单，甲（正式条目）与乙（影子草案）
并发抢占。修复前无锁双成：甲路径把草稿直写正式区、乙路径不存在。修复后仅胜方成功，
败方零正式且禁止成功句。争用核销在 acquire 单段内完成。
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

from db import init_db  # noqa: E402
from app import app  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    db = tmp_path / "app.db"
    monkeypatch.setattr("db.DB_PATH", db)
    monkeypatch.setattr("db.DATA", tmp_path)
    if db.exists():
        db.unlink()
    init_db()
    yield


async def _login(client, username="writer", password="writer123"):
    r = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


async def duel_draft_item_pack(client, headers, requests):
    """双路压测包：两条请求同一栅栏放行，返回按入参顺序的响应。"""
    barrier = asyncio.Barrier(len(requests))

    async def fire(build):
        await barrier.wait()
        return await build()

    return await asyncio.gather(*[fire(build) for build in requests])


def _client():
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def _ids(client, h):
    assets = (await client.get("/api/assets", headers=h)).json()["items"]
    playlists = (await client.get("/api/playlists", headers=h)).json()["items"]
    screens = (await client.get("/api/screens", headers=h)).json()["items"]
    windows = (await client.get("/api/windows", headers=h)).json()["items"]
    return (
        next(a for a in assets if a["code"] == "img_draft"),
        next(a for a in assets if a["code"] == "img_welcome"),
        next(p for p in playlists if p["code"] == "pl_lift_loop"),
        next(s for s in screens if s["code"] == "scr_lift_b3"),
        next(w for w in windows if w["code"] == "win_workday"),
    )


def test_duel_official_vs_shadow_draft(client=None):
    async def run():
        async with _client() as c:
            h = await _login(c)
            draft, _, pl, _, _ = await _ids(c, h)
            before = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()["items"]

            async def official():
                return await c.post(
                    f"/api/playlists/{pl['id']}/items",
                    headers=h,
                    json={"asset_id": draft["id"], "seq": 31, "dwell_sec": 10},
                )

            async def shadow():
                return await c.post(
                    f"/api/playlists/{pl['id']}/shadow-items",
                    headers=h,
                    json={"asset_id": draft["id"], "seq": 32, "dwell_sec": 10},
                )

            r_off, r_sh = await duel_draft_item_pack(c, h, [official, shadow])

            # 甲：草稿整笔拒写
            assert r_off.status_code == 409, f"甲路径必须拒写: {r_off.status_code} {r_off.text}"
            assert r_off.json().get("ok") is not True
            # 乙：草稿只许影子草案
            assert r_sh.status_code == 200, f"乙路径应接受影子草案: {r_sh.status_code} {r_sh.text}"
            assert r_sh.json().get("path") == "shadow"

            detail = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()
            assert len(detail["items"]) == len(before), "正式条目零增"
            assert all(i["asset_code"] != "img_draft" for i in detail["items"])
            assert sum(1 for s in detail["shadow_items"] if s["asset_code"] == "img_draft") == 1

            hists = (await c.get("/api/history", headers=h)).json()["items"]
            assert not any(x["action"] == "add_item" for x in hists), "败方禁止成功句"
            assert sum(1 for x in hists if x["action"] == "shadow_add_item") == 1

            audits = (await c.get("/api/audit/recent?limit=200", headers=h)).json()["items"]
            assert any(a["action"] == "playlist.item_rejected" for a in audits)

    asyncio.run(run())


def test_duel_shadow_vs_shadow_single_winner():
    """两路乙并发：锁 + 唯一约束下仅一方成功，影子一条、正式零改。"""

    async def run():
        async with _client() as c:
            h = await _login(c)
            draft, _, pl, _, _ = await _ids(c, h)
            before = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()["items"]

            def shadow():
                return c.post(
                    f"/api/playlists/{pl['id']}/shadow-items",
                    headers=h,
                    json={"asset_id": draft["id"], "seq": 41, "dwell_sec": 10},
                )

            r1, r2 = await duel_draft_item_pack(c, h, [shadow, shadow])
            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [200, 409], f"必须一胜一败: {codes} {r1.text} {r2.text}"
            loser = r1 if r1.status_code == 409 else r2
            assert loser.json().get("ok") is not True

            detail = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()
            assert len(detail["items"]) == len(before)
            assert sum(1 for s in detail["shadow_items"] if s["asset_code"] == "img_draft") == 1
            hists = (await c.get("/api/history", headers=h)).json()["items"]
            assert sum(1 for x in hists if x["action"] == "shadow_add_item") == 1

    asyncio.run(run())


def test_duel_official_vs_official_draft_no_double_write():
    """两路甲并发：修复前双成（正式条目 +2），修复后双拒且正式零增。"""

    async def run():
        async with _client() as c:
            h = await _login(c)
            draft, _, pl, _, _ = await _ids(c, h)
            before = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()["items"]

            def official(seq):
                return c.post(
                    f"/api/playlists/{pl['id']}/items",
                    headers=h,
                    json={"asset_id": draft["id"], "seq": seq, "dwell_sec": 10},
                )

            r1, r2 = await duel_draft_item_pack(c, h, [lambda: official(51), lambda: official(52)])
            assert [r1.status_code, r2.status_code] == [409, 409], (
                f"两路皆须拒写: {r1.status_code}/{r2.status_code} {r1.text} {r2.text}"
            )
            detail = (await c.get(f"/api/playlists/{pl['id']}", headers=h)).json()
            assert len(detail["items"]) == len(before), "正式条目零增"
            hists = (await c.get("/api/history", headers=h)).json()["items"]
            assert not any(x["action"] == "add_item" for x in hists)

    asyncio.run(run())


def test_lock_same_holder_cannot_double_acquire():
    """争用核销：同一用户名两次抢同一键，第二次必须 409（同名不得双成）。"""
    from locks import acquire, release
    from fastapi import HTTPException

    token = acquire("duel:probe", "writer")
    try:
        with pytest.raises(HTTPException) as ei:
            acquire("duel:probe", "writer")
        assert ei.value.status_code == 409
    finally:
        release("duel:probe", token)
    # 释放后另一路可抢
    t2 = acquire("duel:probe", "writer")
    release("duel:probe", t2)


def test_lock_scope_does_not_block_other_assets():
    """互斥粒度 = (清单, 素材)，不同素材的并发加条目不得被误伤。"""
    import threading
    from locks import acquire, release

    t1 = acquire("草稿入清单互斥:1:11", "writer")
    try:
        t2 = acquire("草稿入清单互斥:1:12", "writer")  # 同清单不同素材
        release("草稿入清单互斥:1:12", t2)
    finally:
        release("草稿入清单互斥:1:11", t1)


def test_ready_asset_concurrent_adds_are_not_serialized_out():
    """不同素材并发加条目：两路 ready 素材互不阻塞，均成功。"""
    import threading

    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        h = _sync_login(c)
        assets = c.get("/api/assets", headers=h).json()["items"]
        r1 = next(a for a in assets if a["code"] == "vid_safety")
        r2 = next(a for a in assets if a["code"] == "tick_notice")
        pls = c.get("/api/playlists", headers=h).json()["items"]
        pl = next(p for p in pls if p["code"] == "pl_meet_guide")
        base = len(c.get(f"/api/playlists/{pl['id']}", headers=h).json()["items"])
        bar = threading.Barrier(2)
        out = []

        def add(aid, seq):
            bar.wait()
            out.append(c.post(f"/api/playlists/{pl['id']}/items", headers=h,
                              json={"asset_id": aid, "seq": seq, "dwell_sec": 10}).status_code)

        ts = [threading.Thread(target=add, args=(r1["id"], 81)),
              threading.Thread(target=add, args=(r2["id"], 82))]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert out == [200, 200], out
        assert len(c.get(f"/api/playlists/{pl['id']}", headers=h).json()["items"]) == base + 2


def _sync_login(c, username="writer", password="writer123"):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}
