"""写入策略与风险闸。"""
from __future__ import annotations

from fastapi import HTTPException


def assert_zone_risk_for_outdoor(zone_type: str, risk_level: int) -> None:
    if zone_type == "outdoor" and risk_level < 3:
        raise HTTPException(400, "室外分区风险等级至少为 3")


def assert_playlist_ready(status: str) -> None:
    if status != "ready":
        raise HTTPException(409, "仅可播清单可发布上屏")


def assert_window_open(status: str) -> None:
    if status != "open":
        raise HTTPException(409, "时段窗未开放，禁止发布")


def assert_screen_online(status: str) -> None:
    if status == "maintenance":
        raise HTTPException(409, "维保中的屏幕禁止发布")


def assert_asset_ready(status: str) -> None:
    if status != "ready":
        raise HTTPException(409, "素材未可播（草稿/退役）不得加入正式清单")


def playlist_readiness(conn, playlist_id: int) -> dict:
    """跨表账实：正式条目数、非可播素材条目数、可否上屏。

    读侧兜底：历史脏行（草稿直插正式区）也必须被识别，不得假绿。
    """
    row = conn.execute(
        """
        SELECT COUNT(*) total,
               SUM(CASE WHEN a.status != 'ready' THEN 1 ELSE 0 END) bad
        FROM playlist_items i JOIN assets a ON a.id=i.asset_id
        WHERE i.playlist_id=?
        """,
        (playlist_id,),
    ).fetchone()
    total = row["total"] or 0
    bad = row["bad"] or 0
    if bad:
        reason = f"含 {bad} 条未可播素材（草稿/退役），不得上屏"
    elif total == 0:
        reason = "空清单不可上屏"
    else:
        reason = ""
    return {
        "item_count": total,
        "draft_item_count": bad,
        "blocks_publish": bad > 0,
        "blocked_reason": reason,
    }


def assert_playlist_items_ready(conn, playlist_id: int) -> None:
    info = playlist_readiness(conn, playlist_id)
    if info["draft_item_count"]:
        raise HTTPException(409, info["blocked_reason"])
    if info["item_count"] == 0:
        raise HTTPException(409, info["blocked_reason"])


def assert_shadow_asset_enterable(status: str) -> None:
    """乙路径：草稿只许影子草案；退役素材连影子都不许。"""
    if status not in ("draft", "ready"):
        raise HTTPException(409, "已退役素材不得进入清单草案")


def assert_resolution_compatible(screen_res: str, asset_res: str) -> None:
    if screen_res != asset_res and not asset_res.startswith(screen_res.split("x")[0]):
        # 允许同宽不同高的宽松匹配；完全无关则拒绝
        sw = screen_res.split("x")[0]
        aw = asset_res.split("x")[0]
        if sw != aw:
            raise HTTPException(409, "素材分辨率与屏幕不兼容")


def assert_override_payload(effect: str, playlist_id, asset_id) -> None:
    if effect == "force_playlist" and not playlist_id:
        raise HTTPException(400, "强制清单须指定清单")
    if effect == "force_asset" and not asset_id:
        raise HTTPException(400, "强制单素材须指定素材")
    if effect == "force_blank" and (playlist_id or asset_id):
        raise HTTPException(400, "强制空屏不得附带清单或素材")


POLICY_NOTES = [
    "客户可见区发布须有变更历史可追溯",
    "紧急撤屏后正式发布版本不得静默回写",
    "单屏覆盖激活时求值优先覆盖条目",
    "影子草案升正前正式区零改",
    "维保屏幕只允许查看不可发布",
]
