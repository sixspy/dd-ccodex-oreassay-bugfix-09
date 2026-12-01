"""矿批台账。"""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change, write_tx
from policies import SEALABLE_LOT_STATUSES

router = APIRouter(prefix="/api/lots", tags=["lots"])


class LotBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    mine_id: int
    ore_kind: str
    gross_tonnes: float
    note: str = ""


@router.get("")
def list_lots(
    user=Depends(current_user),
    mine_id: int | None = Query(None),
    status: str | None = Query(None),
):
    with connect() as conn:
        q = "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE 1=1"
        args: list = []
        if mine_id:
            q += " AND l.mine_id=?"
            args.append(mine_id)
        if status:
            q += " AND l.status=?"
            args.append(status)
        q += " ORDER BY l.id DESC"
        items = rows_to_list(conn.execute(q, args).fetchall())
        # 跨服务对账联查：列表带出封样计数与可封样位，供矿批页展示。
        for item in items:
            item["sealed_count"] = conn.execute(
                "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'",
                (item["id"],),
            ).fetchone()["c"]
            item["sealable"] = item["status"] in SEALABLE_LOT_STATUSES
        return items


@router.get("/{lot_id}")
def get_lot(lot_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE l.id=?",
            (lot_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        item = row_to_dict(row)
        # 跨服务对账联查：矿批详情带出封样计数与可封样位，矿批页不闪开。
        item["sealed_count"] = conn.execute(
            "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'", (lot_id,)
        ).fetchone()["c"]
        item["draft_count"] = conn.execute(
            "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='draft'", (lot_id,)
        ).fetchone()["c"]
        item["sealable"] = item["status"] in SEALABLE_LOT_STATUSES
        return item


@router.post("")
def create_lot(body: LotBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        mine = conn.execute("SELECT id FROM mines WHERE id=?", (body.mine_id,)).fetchone()
        if not mine:
            raise HTTPException(404, "矿山不存在")
        if conn.execute("SELECT id FROM ore_lots WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "矿批号重复")
        cur = conn.execute(
            "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (body.code, body.mine_id, body.ore_kind, body.gross_tonnes, "open", time.time(), body.note),
        )
        lid = cur.lastrowid
        audit(conn, user["username"], "lot.create", body.code, f"{body.gross_tonnes}t")
        record_change(conn, "ore_lots", lid, "status", "", "open", user["username"])
        conn.commit()
        return get_lot(lid, user)


@router.post("/{lot_id}/close")
def close_lot(lot_id: int, user=Depends(require_roles("assayer", "admin"))):
    """闭批：与封样共用「闭批拦封修锁」键，闭批与封样正面串行化。

    闭批本身不做封样侧判定的替代；封样侧另有 require_lot_sealable 跨表联查兜底，
    闭批后任何草稿样再封样一律被拦。
    """
    from locks import release, seal_lock_key, try_acquire

    key = seal_lock_key(lot_id)
    with write_tx() as conn:
        if not try_acquire(conn, key, user["username"], "闭批拦封修锁"):
            raise HTTPException(409, f"封样修锁被占用：{key}")
    try:
        with write_tx() as conn:
            row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
            if not row:
                raise HTTPException(404, "矿批不存在")
            conn.execute("UPDATE ore_lots SET status='closed' WHERE id=?", (lot_id,))
            record_change(conn, "ore_lots", lot_id, "status", row["status"], "closed", user["username"])
            audit(conn, user["username"], "lot.close", row["code"], "闭批")
    finally:
        try:
            with write_tx() as conn:
                release(conn, key, user["username"])
        except Exception:
            pass
    return get_lot(lot_id, user)


@router.post("/{lot_id}/mark-assaying")
def mark_assaying(lot_id: int, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        if row["status"] != "open":
            raise HTTPException(409, "仅开放矿批可进入化验中")
        conn.execute("UPDATE ore_lots SET status='assaying' WHERE id=?", (lot_id,))
        record_change(conn, "ore_lots", lot_id, "status", row["status"], "assaying", user["username"])
        audit(conn, user["username"], "lot.assaying", row["code"], "进入化验")
        conn.commit()
        return get_lot(lot_id, user)