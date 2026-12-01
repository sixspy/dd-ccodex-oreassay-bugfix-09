"""闭批仍封样埋雷案 · 并发失败测（oreassay-bugfix-09）。

并发位「闭批拦封修锁」：双路并发抢同一矿批的封样锁；
争用败方留痕但不记成功，正式封样票零增。禁止跳过。
本文件只叙并发争用；口径叙见 red/fake 两篇，修锚壬见 anchor 篇，禁止混句。

本测直接驱动真实的 samples_svc.seal_sample 处理器（两线程并发），
以 samples_svc._seal_gate 注入确定性争用窗口，禁靠 sleep 撞运气。
"""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi import HTTPException

import db as dbmod
import locks
import samples_svc


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "race.db")
    dbmod.init_db()
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        stamp = time.time_ns() % 10**9
        conn.execute(
            "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (f"LOT-RACE-{stamp}", 1, "铜精矿", 900, "open", time.time(), "并发夹具"),
        )
        lot_id = conn.execute("SELECT MAX(id) id FROM ore_lots").fetchone()["id"]
        conn.execute(
            "INSERT INTO sample_seals(code,lot_id,status,weight_kg,taken_at) VALUES(?,?,?,?,?)",
            (f"SMP-RACE-{stamp}", lot_id, "draft", 2.0, time.time()),
        )
        sample_id = conn.execute("SELECT MAX(id) id FROM sample_seals").fetchone()["id"]
        # 闭批 —— 双路都摸到闭批态，抢的是「闭批拦封修锁」。
        conn.execute("UPDATE ore_lots SET status='closed' WHERE id=?", (lot_id,))
        conn.commit()
        return {"lot_id": lot_id, "sample_id": sample_id, "code": f"SMP-RACE-{stamp}"}
    finally:
        conn.close()


def _count(sql, args=()):
    conn = sqlite3.connect(dbmod.DB_PATH)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


def test_duel_bug_closed_seal_loser_no_formal(seeded, monkeypatch):
    """并发双路 duel_bug_closed_seal：败方留痕不记成功，正式封样零增。"""
    lot_id = seeded["lot_id"]
    sample_id = seeded["sample_id"]
    code = seeded["code"]

    before = _count(
        "SELECT COUNT(*) FROM sample_seals WHERE lot_id=? AND status='sealed'", (lot_id,)
    )
    assert before == 0

    # 确定性门：甲路抢锁后停在门内，乙路必然撞上被占用的修锁。
    gate_entered = threading.Event()
    gate_release = threading.Event()
    key = locks.seal_lock_key(lot_id)

    def gate(holder, k):
        if holder == "assayer" and k == key:
            gate_entered.set()
            gate_release.wait(timeout=3.0)

    monkeypatch.setattr(samples_svc, "_seal_gate", gate)

    out = {}

    def run(holder):
        try:
            samples_svc.seal_sample(sample_id, user={"username": holder, "role": "admin"})
            out[holder] = "ok"
        except HTTPException as e:
            out[holder] = {"status": e.status_code, "detail": e.detail}

    a = threading.Thread(target=run, args=("assayer",))
    b = threading.Thread(target=run, args=("admin",))
    a.start()
    assert gate_entered.wait(timeout=2.0), "甲路未抢到闭批拦封修锁"
    b.start()
    b.join(timeout=3.0)
    # 乙路应已被占用挡回。
    assert not b.is_alive(), "乙路未收敛"
    gate_release.set()
    a.join(timeout=3.0)
    assert not a.is_alive(), "甲路未收敛"

    # 甲胜：闭批拦封 409；乙败：争用 409。
    assert out["assayer"]["status"] == 409, out
    assert out["admin"]["status"] == 409, out
    assert "闭批" in out["assayer"]["detail"] or "闭批不得封样" in out["assayer"]["detail"]
    assert "争用" in out["admin"]["detail"] or "被占用" in out["admin"]["detail"]

    after = _count(
        "SELECT COUNT(*) FROM sample_seals WHERE lot_id=? AND status='sealed'", (lot_id,)
    )
    assert after == before, "争用败方不得写正式，正式封样票须零增"
    assert _count("SELECT COUNT(*) FROM sample_seals WHERE id=? AND status='draft'", (sample_id,)) == 1

    # 败方留痕、禁记成功（只核本并发样，勿把种子沿革误判）。
    lost = _count(
        "SELECT COUNT(*) FROM audit_logs WHERE action='sample.seal_blocked' AND detail LIKE '%争用败阵%'"
    )
    won_block = _count(
        "SELECT COUNT(*) FROM audit_logs WHERE action='sample.seal_blocked' AND target=?",
        (code,),
    )
    won_seal = _count(
        "SELECT COUNT(*) FROM audit_logs WHERE action='sample.seal' AND target=?", (code,)
    )
    assert lost >= 1, "败阵会话须留痕"
    assert won_block >= 1, "胜方闭批拦封须留痕"
    assert won_seal == 0, "败阵不得记成功，亦不得出现成功封样审计"

    # 修锁收敛后释放，无残留占用。
    conn = sqlite3.connect(dbmod.DB_PATH)
    try:
        holder = locks._holder(conn, key)
    finally:
        conn.close()
    assert holder is None, "修锁须在封样收敛后释放"
