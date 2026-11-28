"""写口红 · signboard-bugfix-04「草稿素材仍可加入清单」。

口径：甲路径（整笔拒写）。草稿/退役素材加条目必须 409，正式条目零增；
成功时不得留下任何成功句（history/audit）。本文件在修复前应全红。

案名：草稿入单埋雷案。修链锁名：草稿入清单互斥。
"""
from __future__ import annotations

import os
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


def _items(client, h, pid):
    return client.get(f"/api/playlists/{pid}", headers=h).json()["items"]


def _add(client, h, pid, asset_id, seq, dwell=10):
    return client.post(
        f"/api/playlists/{pid}/items",
        headers=h,
        json={"asset_id": asset_id, "seq": seq, "dwell_sec": dwell},
    )


def test_elevator_draft_asset_cannot_join(client):
    """复现点：电梯厅清单 pl_lift_loop 加入草稿 img_draft。修复后 409 且零增。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    before = _items(client, h, pl["id"])

    r = _add(client, h, pl["id"], draft["id"], seq=9)
    assert r.status_code == 409, f"草稿素材不应加入清单: {r.status_code} {r.text}"
    detail = r.json()["detail"]
    assert ("草稿" in detail) or ("未可播" in detail) or ("可播" in detail), detail

    after = _items(client, h, pl["id"])
    assert len(after) == len(before), "正式条目必须零增"
    assert all(i["asset_code"] != "img_draft" for i in after)


def test_retired_asset_cannot_join(client):
    h = _login(client)
    r = client.post(
        "/api/assets",
        headers=h,
        json={"code": "img_retired", "title": "已退役图", "kind": "image", "status": "retired"},
    )
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    pl = _playlist(client, h, "pl_event_temp")
    before = _items(client, h, pl["id"])
    resp = _add(client, h, pl["id"], aid, seq=1)
    assert resp.status_code == 409, resp.text
    assert len(_items(client, h, pl["id"])) == len(before)


def test_ready_asset_still_allowed(client):
    h = _login(client)
    ready = _asset(client, h, "img_welcome")
    pl = _playlist(client, h, "pl_event_temp")
    r = _add(client, h, pl["id"], ready["id"], seq=1)
    assert r.status_code == 200, r.text
    assert any(i["asset_code"] == "img_welcome" for i in _items(client, h, pl["id"]))


def test_draft_rejection_precedes_seq_conflict(client):
    """整笔拒写：素材闸必须先于序号写入，不得以「序号冲突」冒充拒绝。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    before = _items(client, h, pl["id"])
    r = _add(client, h, pl["id"], draft["id"], seq=1)  # seq=1 已被占用
    assert r.status_code == 409, r.text
    assert "素材" in r.json()["detail"], r.json()["detail"]
    assert "序号" not in r.json()["detail"], r.json()["detail"]
    assert len(_items(client, h, pl["id"])) == len(before)


def test_rejection_has_no_success_sentence_and_is_audited(client):
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    r = _add(client, h, pl["id"], draft["id"], seq=9)
    assert r.status_code == 409, r.text
    assert r.json().get("ok") is not True

    hists = client.get("/api/history", headers=h).json()["items"]
    assert not any(x["action"] == "add_item" for x in hists), "败方禁止成功句"

    audits = client.get("/api/audit/recent?limit=200", headers=h).json()["items"]
    assert any(a["action"] == "playlist.item_rejected" for a in audits), "拒绝必须进审计"


def test_viewer_cannot_add_item_auth_unchanged(client):
    """鉴权不动：只读账号仍 403。"""
    h = _login(client, "viewer", "viewer123")
    ready = _asset(client, h, "img_welcome")
    pl = _playlist(client, h, "pl_event_temp")
    r = _add(client, h, pl["id"], ready["id"], seq=1)
    assert r.status_code == 403


def test_draft_asset_reports_playlist_ineligibility(client):
    """素材服务：草稿必须自报不可入清单；可播素材可入。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    ready = _asset(client, h, "img_welcome")
    assert draft["can_enter_playlist"] is False
    assert draft["official_item_count"] == 0
    assert ready["can_enter_playlist"] is True


def test_shadow_draft_promote_requires_ready(client):
    """乙路径升正：素材仍为草稿时整笔拒升；ready 后才可落正式条目。"""
    h = _login(client)
    draft = _asset(client, h, "img_draft")
    pl = _playlist(client, h, "pl_lift_loop")
    before = _items(client, h, pl["id"])

    sh = client.post(
        f"/api/playlists/{pl['id']}/shadow-items",
        headers=h,
        json={"asset_id": draft["id"], "seq": 61, "dwell_sec": 10},
    )
    assert sh.status_code == 200, sh.text
    sid = sh.json()["id"]
    assert len(_items(client, h, pl["id"])) == len(before), "影子落库不得改正式条目"

    blocked = client.post(f"/api/playlists/{pl['id']}/shadow-items/{sid}/promote", headers=h, json={})
    assert blocked.status_code == 409, blocked.text
    assert "草稿" in blocked.json()["detail"]
    assert len(_items(client, h, pl["id"])) == len(before)

    assert client.patch(f"/api/assets/{draft['id']}", headers=h, json={"status": "ready"}).status_code == 200
    ok = client.post(f"/api/playlists/{pl['id']}/shadow-items/{sid}/promote", headers=h, json={})
    assert ok.status_code == 200, ok.text
    after = _items(client, h, pl["id"])
    assert len(after) == len(before) + 1
    assert any(i["asset_code"] == "img_draft" for i in after)


def test_ready_asset_cannot_be_demoted_while_on_air(client):
    """素材服务：已上屏清单里的 ready 素材不得回退为草稿（否则正式区暗藏草稿）。"""
    h = _login(client)
    ready = _asset(client, h, "img_welcome")  # 在 pl_lobby_day / pl_meet_guide，均已上屏
    r = client.patch(f"/api/assets/{ready['id']}", headers=h, json={"status": "draft"})
    assert r.status_code == 409, r.text
    assert "上屏" in r.json()["detail"] or "可播" in r.json()["detail"]
    row = _asset(client, h, "img_welcome")
    assert row["status"] == "ready", "正式素材状态零改"


def test_draft_asset_without_publish_can_be_demoted(client):
    """未上屏素材允许正常流转。"""
    h = _login(client)
    r = client.post(
        "/api/assets",
        headers=h,
        json={"code": "img_flow", "title": "流转图", "kind": "image", "status": "ready"},
    )
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    assert client.patch(f"/api/assets/{aid}", headers=h, json={"status": "draft"}).status_code == 200
