"""化验台总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect
from models import H3_CANDIDATES, SKELETON

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str, args=()) -> int:
            return conn.execute(sql, args).fetchone()[0]

        lots_by = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) c FROM ore_lots GROUP BY status").fetchall()
        }
        sealed_total = c("SELECT COUNT(*) FROM sample_seals WHERE status='sealed'")
        # 闭批矿批下的封样属账实漂移，不得计入有效封样。
        # 注意：released 批的封样为其正常生命周期的历史封样，合法有效，不计漂移；
        # 仅人为 closed 批下的封样才属「闭批偷封」漂移。
        closed_lot_seals = c(
            "SELECT COUNT(*) FROM sample_seals s JOIN ore_lots l ON l.id=s.lot_id "
            "WHERE s.status='sealed' AND l.status='closed'"
        )
        seal_drift = closed_lot_seals
        samples_sealed = sealed_total - seal_drift
        samples_draft = c("SELECT COUNT(*) FROM sample_seals WHERE status='draft'")
        official_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='official' AND status='active'"
        )
        moisture_locked = c("SELECT COUNT(*) FROM moisture_cuts WHERE status='locked'")
        settle_posted = c("SELECT COUNT(*) FROM settle_tonnes WHERE status='posted'")
        ship_released = c("SELECT COUNT(*) FROM ship_releases WHERE status='released'")
        pending_assay = c("SELECT COUNT(*) FROM assay_runs WHERE status='running'")
        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": SKELETON,
            "h3_candidates": list(H3_CANDIDATES),
            "mines": c("SELECT COUNT(*) FROM mines"),
            "ore_lots": c("SELECT COUNT(*) FROM ore_lots"),
            "lots_by_status": lots_by,
            "samples_sealed": samples_sealed,
            "samples_draft": samples_draft,
            "sealed_total": sealed_total,
            "closed_lot_seals": closed_lot_seals,
            "seal_drift": seal_drift,
            "fake_green": seal_drift > 0,
            "fake_green_hint": (
                f"闭批封样漂移 {seal_drift} 条：闭批矿批下仍有封样，账实不符，须复核对账"
                if seal_drift > 0
                else ""
            ),
            "official_grade_certs": official_certs,
            "moisture_locked": moisture_locked,
            "settle_posted": settle_posted,
            "ship_released": ship_released,
            "assay_running": pending_assay,
            "open_rejects": c("SELECT COUNT(*) FROM reject_reasays WHERE status='open'"),
            "lab_benches": c("SELECT COUNT(*) FROM lab_benches"),
        }