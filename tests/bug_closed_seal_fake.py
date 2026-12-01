"""闭批仍封样埋雷案 · 失败测乙（oreassay-bugfix-09）。

口径乙（本卷唯一口径，勿与甲路径混用）：总览须把闭批封样当假绿。
本文件只叙总览账实对账 —— 闭批封样不得计入有效封样，须单列漂移；
争用叙见 bug_closed_seal_race.py，禁止混句。

失败测乙盯总览把闭批封样当假绿。
"""
from __future__ import annotations

import sqlite3
import time

from fastapi.testclient import TestClient

import app as appmod
import db as dbmod


def _client(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "case.db")
    appmod.init_db()
    return TestClient(appmod.app)


def login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _scalar(sql, args=()):
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _seed_and_close(client, h, prefix):
    stamp = time.time_ns() % 10**9
    lot = client.post(
        "/api/lots",
        headers=h,
        json={"code": f"LOT-{prefix}-{stamp}", "mine_id": 1, "ore_kind": "铜精矿", "gross_tonnes": 1200},
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-{prefix}-{stamp}", "lot_id": lot["id"], "weight_kg": 2.1},
    ).json()
    client.post(f"/api/lots/{lot['id']}/close", headers=h)
    return lot, sample


def _inject_closed_seal(lot_id, sample_id):
    """直接落一条闭批封样脏数据 —— 模拟埋雷后的账实漂移。"""
    conn = sqlite3.connect(dbmod.DB_PATH)
    try:
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by='seed' WHERE id=?",
            (time.time(), sample_id),
        )
        conn.commit()
    finally:
        conn.close()


def test_dashboard_closed_seal_is_fake_green(tmp_path, monkeypatch):
    """失败测乙：闭批封样不得计入有效封样，总览须单列漂移并标假绿。"""
    with _client(tmp_path, monkeypatch) as client:
        h = login(client)
        lot, sample = _seed_and_close(client, h, "DASH")
        _inject_closed_seal(lot["id"], sample["id"])

        # 库内真值：全库 sealed 行数与该批闭批封样真值。
        raw_total = _scalar("SELECT COUNT(*) c FROM sample_seals WHERE status='sealed'")["c"]
        raw_closed = _scalar(
            "SELECT COUNT(*) c FROM sample_seals s JOIN ore_lots l ON l.id=s.lot_id "
            "WHERE s.status='sealed' AND l.status='closed'"
        )["c"]
        assert raw_closed >= 1

        d = client.get("/api/dashboard", headers=h).json()
        # 埋雷现状：总览把闭批封样当有效封样（samples_sealed 虚高），故先红。
        assert d["seal_drift"] >= 1, "闭批封样须计入漂移"
        assert d["closed_lot_seals"] >= 1, "闭批封样须单列"
        assert d["sealed_total"] == raw_total, "库内真值须完整可见"
        assert d["samples_sealed"] == d["sealed_total"] - d["seal_drift"], "有效封样须扣漂移"
        assert d["samples_sealed"] == raw_total - raw_closed, "有效封样不得把闭批封样算正"

        # 总览须标假绿警示位。
        assert d["fake_green"] is True
        assert "闭批" in d["fake_green_hint"] or "漂移" in d["fake_green_hint"]
        # 矿批分状态里该批仍记 closed。
        assert d["lots_by_status"].get("closed", 0) >= 1


def test_dashboard_clean_case_no_fake_green(tmp_path, monkeypatch):
    """控制组：无闭批封样时总览不误报假绿。"""
    with _client(tmp_path, monkeypatch) as client:
        h = login(client)
        d = client.get("/api/dashboard", headers=h).json()
        assert d["seal_drift"] == 0
        assert d["closed_lot_seals"] == 0
        assert d["samples_sealed"] == d["sealed_total"]
        assert d["fake_green"] is False