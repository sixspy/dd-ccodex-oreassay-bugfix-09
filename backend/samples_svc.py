"""取样封样。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change, write_tx
from locks import release, seal_lock_key, try_acquire
from policies import SEALABLE_LOT_STATUSES, require_lot_open, require_lot_sealable

router = APIRouter(prefix="/api/samples", tags=["samples"])

# 并发位「闭批拦封修锁」键由 locks.seal_lock_key 集中命名，勿在此重复拼接。


def _seal_gate(holder: str, key: str) -> None:
    """修锁持有期测试缝：默认空操作，并发测可注入以稳定争用窗口。"""
    return None


class SampleBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    lot_id: int
    weight_kg: float
    bench_label: str = ""
    note: str = ""


def _seal_block_reason(conn, sample_id: int) -> str | None:
    """跨服务联查：返回拦封原因；可封样返回 None。

    同窗联查 sample_seals 与 ore_lots 两张表，闭批/已发运矿批一律拦封。
    """
    row = conn.execute(
        "SELECT s.id, s.code, s.status, s.lot_id, l.status lot_status "
        "FROM sample_seals s JOIN ore_lots l ON l.id=s.lot_id WHERE s.id=?",
        (sample_id,),
    ).fetchone()
    if not row:
        return "矿样不存在"
    if row["status"] != "draft":
        return "仅草稿样可封样"
    if row["lot_status"] not in SEALABLE_LOT_STATUSES:
        return f"矿批状态为 {row['lot_status']}，闭批不得封样"
    return None


@router.get("")
def list_samples(
    user=Depends(current_user),
    lot_id: int | None = Query(None),
    status: str | None = Query(None),
):
    with connect() as conn:
        q = (
            "SELECT s.*, l.code lot_code, l.status lot_status FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE 1=1"
        )
        args: list = []
        if lot_id:
            q += " AND s.lot_id=?"
            args.append(lot_id)
        if status:
            q += " AND s.status=?"
            args.append(status)
        q += " ORDER BY s.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/{sample_id}")
def get_sample(sample_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT s.*, l.code lot_code, l.status lot_status FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE s.id=?",
            (sample_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿样不存在")
        return row_to_dict(row)


@router.post("")
def register_sample(body: SampleBody, user=Depends(require_roles("assayer", "admin"))):
    with write_tx() as conn:
        # 修闭批口径必拦新样：闭批矿批不得再登记封样草稿。
        require_lot_open(conn, body.lot_id)
        if conn.execute("SELECT id FROM sample_seals WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "样品号重复")
        cur = conn.execute(
            "INSERT INTO sample_seals(code,lot_id,status,weight_kg,taken_at,bench_label,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (body.code, body.lot_id, "draft", body.weight_kg, time.time(), body.bench_label, body.note),
        )
        sid = cur.lastrowid
        audit(conn, user["username"], "sample.register", body.code, f"{body.weight_kg}kg")
        record_change(conn, "sample_seals", sid, "status", "", "draft", user["username"])
    return get_sample(sid, user)


@router.post("/{sample_id}/seal")
def seal_sample(sample_id: int, user=Depends(require_roles("assayer", "admin"))):
    """draft→sealed 设置 sealed_at；闭批矿批整笔拒写回滚，正式封样零增。"""
    holder = user["username"]
    sample = None
    blocked_reason: str | None = None

    # 先摸样，拿加锁键；不存在直接 404。
    with connect() as conn:
        sample = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
        if not sample:
            raise HTTPException(404, "矿样不存在")

    key = seal_lock_key(sample["lot_id"])
    # 修锁：抢「闭批拦封修锁」，败阵会话留痕不记成功。
    # 争用结果先落定（提交）再抛，防败阵留痕被回滚吞掉。
    acquired = False
    with write_tx() as conn:
        acquired = try_acquire(conn, key, holder, "闭批拦封修锁")
        if not acquired:
            audit(conn, holder, "sample.seal_blocked", sample["code"], "闭批拦封修锁争用败阵")
    if not acquired:
        raise HTTPException(409, f"封样修锁被占用：{key}")

    try:
        _seal_gate(holder, key)
        # 口径判定与落账同在一个写事务，杜绝判 open 落 sealed 的漂移。
        with write_tx() as conn:
            row = conn.execute(
                "SELECT * FROM sample_seals WHERE id=?", (sample_id,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "矿样不存在")
            if row["status"] != "draft":
                raise HTTPException(409, "仅草稿样可封样")
            blocked_reason = _seal_block_reason(conn, sample_id)
            if blocked_reason is not None:
                raise HTTPException(409, blocked_reason)
            require_lot_sealable(conn, row["lot_id"])

            now = time.time()
            conn.execute(
                "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?",
                (now, holder, sample_id),
            )
            record_change(conn, "sample_seals", sample_id, "status", "draft", "sealed", holder)
            audit(conn, holder, "sample.seal", row["code"], "封样冻结")
    except HTTPException:
        # 整笔回滚后，单独提交拦封留痕（不得记成功）。
        if blocked_reason is not None:
            with write_tx() as conn:
                audit(conn, holder, "sample.seal_blocked", sample["code"], f"闭批拦封：{blocked_reason}")
        raise
    finally:
        # 释放修锁：即便释放异常也不得掩盖主路径结果（持有者为自身，正常不抛）。
        try:
            with write_tx() as conn:
                release(conn, key, holder)
        except Exception:
            pass

    return get_sample(sample_id, user)
