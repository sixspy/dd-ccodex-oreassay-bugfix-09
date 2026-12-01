"""审计日志只读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])

# 闭批拦封相关审计动作；供封样页跨表对账联查，区分拦封痕迹与成功封样。
SEAL_AUDIT_ACTIONS = ("sample.seal", "sample.seal_blocked", "seal.duel_lost")


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    target: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        if target:
            q += " AND target=?"
            args.append(target)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/seal-reconcile")
def seal_reconcile(
    user=Depends(current_user),
    lot_id: int | None = Query(None),
):
    """闭批拦封跨表对账：成功封样 vs 拦封痕迹同窗分列，禁记败阵成功。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT a.id, a.actor, a.action, a.target, a.detail, a.created_at, "
            "s.code sample_code, s.status sample_status, s.lot_id, l.status lot_status "
            "FROM audit_logs a "
            "LEFT JOIN sample_seals s ON s.code=a.target "
            "LEFT JOIN ore_lots l ON l.id=s.lot_id "
            "WHERE a.action IN ('sample.seal','sample.seal_blocked','seal.duel_lost') "
            + ("AND s.lot_id=? " if lot_id else "")
            + "ORDER BY a.id DESC LIMIT 200",
            (lot_id,) if lot_id else (),
        ).fetchall()
        out = rows_to_list(rows)
        sealed_ok = sum(1 for r in out if r["action"] == "sample.seal")
        blocked = sum(1 for r in out if r["action"] == "sample.seal_blocked")
        duel_lost = sum(1 for r in out if r["action"] == "seal.duel_lost")
        drift = sum(
            1 for r in out if r["action"] == "sample.seal" and r["lot_status"] == "closed"
        )
        return {
            "events": out,
            "sealed_ok": sealed_ok,
            "blocked": blocked,
            "duel_lost": duel_lost,
            "closed_lot_seal_drift": drift,
            "reconciled": drift == 0,
        }