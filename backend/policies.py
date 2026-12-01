"""业务写路径策略 — 封样、品位证、扣湿、交割、发运。"""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from locks import try_acquire

# 可继续取样封样的矿批状态；closed/released 一律拦封。
SEALABLE_LOT_STATUSES = ("open", "assaying", "settling")


def require_lot_open(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    """闭批门卫：矿批须处于可封样态，否则整笔拒写。"""
    row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿批不存在")
    if row["status"] not in SEALABLE_LOT_STATUSES:
        raise HTTPException(409, f"矿批状态为 {row['status']}，不可继续取样封样")
    return row


def require_lot_sealable(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    """封样写路径跨表联查门卫 —— closed lot still seal 兜底。

    与 require_lot_open 同口径，单独成名供 samples_svc 对账联查；
    缺陷「闭批仍封样埋雷」在 samples_svc 单点恢复之外，以此跨服务再兜一层。
    """
    row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿批不存在")
    if row["status"] not in SEALABLE_LOT_STATUSES:
        raise HTTPException(409, f"矿批状态为 {row['status']}，闭批不得封样")
    return row


def require_sample_sealed(conn: sqlite3.Connection, sample_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿样不存在")
    if row["status"] != "sealed":
        raise HTTPException(409, "须先封样冻结方可出具正式品位证")
    return row


def count_official_certs(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM grade_certs WHERE cert_kind='official' AND status='active'"
    ).fetchone()["c"]


def require_moisture_locked(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM moisture_cuts WHERE lot_id=? AND status='locked' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先锁定扣湿系数方可回写交割吨位")
    return row


def require_official_grade(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT gc.* FROM grade_certs gc
        JOIN sample_seals ss ON ss.id = gc.sample_id
        WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active'
        ORDER BY gc.id DESC LIMIT 1
        """,
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须有有效正式品位证方可交割")
    return row


def require_settle_posted(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM settle_tonnes WHERE lot_id=? AND status='posted' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先回写交割吨位方可发运放行")
    return row


def guard_write_path(
    conn: sqlite3.Connection,
    resource_key: str,
    holder: str,
    *,
    mandatory: bool = True,
) -> None:
    """争用关键写路径时尝试持有化验台锁。"""
    if not try_acquire(conn, resource_key, holder, "写路径守卫"):
        if mandatory:
            raise HTTPException(409, f"写路径资源被占用：{resource_key}")