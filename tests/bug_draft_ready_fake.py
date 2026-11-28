"""旁路红 · 假绿跨服务落点。

口径乙：草稿只许影子条目草案，正式条目零改。可播灯/求值不得把含草稿条目当成齐套。
本文件在修复前应全红：现网草稿直插正式区，可播灯与求值假绿。
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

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


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _login(client, username="writer", password="writer123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _asset(client, h, code):
    return next(a for a in client.get("/api/assets", headers=h).json()["items"] if a["code"] == code)


def _playlist(client, h, code):
    return next(p for p in client.get("/api/playlists", headers=h).json()["items"] if p["code"] == code)


def _force_draft_into_official(playlist_id: int, asset_id: int) -> None:
    """绕过接口直接落正式条目，模拟升级前已存在的脏行（修复必须读侧兜底）。"""
    with sqlite3.connect(os.environ["SB_TEST_DB"]) as conn:
        conn.execute(
            "INSERT INTO playlist_items(playlist_id,asset_id,seq,dwell_sec) VALUES(?,?,?,?)",
            (playlist_id, asset_id, 77, 10),
        )
        conn.commit()


@pytest.fixture()
def sbdb(tmp_path, monkeypatch):
    db = tmp_path / "app.db"
    monkeypatch.setattr("db.DB_PATH", db)
    monkeypatch.setattr("db.DATA", tmp_path)
    monkeypatch.setenv("SB_TEST_DB", str(db))
    if db.exists():
        db.unlink()
    init_db()
    return str(db)


def test_ready_light_excludes_legacy_dirty_draft_item(client, sbdb):
    """可播灯：历史脏行（草稿直插正式区）不得被判齐套。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    _force_draft_into_official(pl["id"], draft["id"])

    body = client.get(f"/api/playlists/{pl['id']}", headers=h).json()
    assert body["playlist"]["blocks_publish"] is True, "含草稿条目不得判齐套"
    assert body["playlist"]["draft_item_count"] >= 1
    assert body["playlist"]["ready_to_publish"] is False


def test_playlist_list_carries_block_reason(client, sbdb):
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    _force_draft_into_official(pl["id"], draft["id"])
    row = next(p for p in client.get("/api/playlists", headers=h).json()["items"] if p["id"] == pl["id"])
    assert row["ready_to_publish"] is False
    assert row["blocked_reason"], "必须给出非法条目原因"


def test_publish_official_rejects_playlist_with_draft_items(client, sbdb):
    """发布服务兜底：含草稿条目的正式清单不得升版本上屏。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    _force_draft_into_official(pl["id"], draft["id"])
    screens = client.get("/api/screens", headers=h).json()["items"]
    screen = next(s for s in screens if s["code"] == "scr_lobby_side")
    win = next(w for w in client.get("/api/windows", headers=h).json()["items"] if w["code"] == "win_workday")
    r = client.post(
        "/api/publish/official",
        headers=h,
        json={"screen_id": screen["id"], "playlist_id": pl["id"], "window_id": win["id"], "summary": "脏清单发布"},
    )
    assert r.status_code == 409, r.text
    assert "草稿" in r.json()["detail"] or "未" in r.json()["detail"]
    assert not any(
        p["playlist_code"] == "pl_lift_loop" and p["screen_code"] == "scr_lobby_side"
        for p in client.get("/api/publish/official", headers=h).json()["items"]
    ), "正式发布区零增"


def test_evaluate_flags_draft_items(client, sbdb):
    """在线求值：正式发布下含草稿条目，必须标 not_screen_ready，不得假绿。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    _force_draft_into_official(pl["id"], draft["id"])
    screen = next(s for s in client.get("/api/screens", headers=h).json()["items"] if s["code"] == "scr_lift_b3")
    ev = client.post(
        "/api/evaluate/screen",
        headers=h,
        json={"screen_id": screen["id"], "now_hm": "10:00", "weekday": "1"},
    )
    assert ev.status_code == 200, ev.text
    body = ev.json()
    assert body["screen_ready"] is False
    assert body["draft_item_count"] >= 1
    assert any(i["asset_status"] == "draft" for i in body["play"]["items"])


def test_dashboard_surfaces_draft_items(client, sbdb):
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    _force_draft_into_official(pl["id"], draft["id"])
    d = client.get("/api/dashboard", headers=h).json()
    assert d["draft_playlist_items"] >= 1, "总览必须暴露草稿条目污染"


def test_asset_page_ready_counts_do_not_include_draft(client):
    """素材页计数不得把草稿算进可播。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    assets = client.get("/api/assets", headers=h).json()["items"]
    real_ready = sum(1 for a in assets if a["status"] == "ready")
    assert d["ready_assets"] == real_ready


def test_patch_playlist_to_ready_blocked_by_draft_items(client, sbdb):
    """可播灯：清单转 ready 必须联查条目素材状态。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_event_temp")
    _force_draft_into_official(pl["id"], draft["id"])
    r = client.patch(f"/api/playlists/{pl['id']}", headers=h, json={"status": "ready"})
    assert r.status_code == 409, r.text
    assert "草稿" in r.json()["detail"] or "可播" in r.json()["detail"]
    row = next(p for p in client.get("/api/playlists", headers=h).json()["items"] if p["id"] == pl["id"])
    assert row["status"] == "draft", "正式清单状态零改"


def test_evaluate_override_force_asset_flags_draft(client):
    """求值服务：强制单素材指向草稿时不得假绿。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    screen = next(s for s in client.get("/api/screens", headers=h).json()["items"] if s["code"] == "scr_lobby_main")
    r = client.post(
        "/api/overrides/official",
        headers=h,
        json={"screen_id": screen["id"], "effect": "force_asset", "asset_id": draft["id"]},
    )
    assert r.status_code == 200, r.text
    ev = client.post(
        "/api/evaluate/screen",
        headers=h,
        json={"screen_id": screen["id"], "now_hm": "10:00", "weekday": "1"},
    )
    assert ev.status_code == 200, ev.text
    assert ev.json()["screen_ready"] is False
