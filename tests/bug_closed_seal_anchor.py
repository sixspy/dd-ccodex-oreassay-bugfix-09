"""闭批仍封样埋雷案 · 修刻壬锚（oreassay-bugfix-09）。

修锚壬：跨文件对账独篇，勿复用功能枪。
本文件独立对账：闭批拦封后，sample_seals / ore_lots / audit_logs /
change_history / sample_seals(latest) 五处账实同窗对平。
不与 red/fake/race 三篇复用任何断言函数或夹具。
"""
from __future__ import annotations

import sqlite3
import time

from fastapi.testclient import TestClient

import app as appmod
import db as dbmod


def _rows(sql, args=()):
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_cross_file_reconcile_after_block(tmp_path, monkeypatch):
    """修锚壬：闭批拦封后五表同窗对账，账实不得漂移。"""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "anchor.db")
    appmod.init_db()
    with TestClient(appmod.app) as client:
        h = {
            "Authorization": "Bearer "
            + client.post(
                "/api/auth/login", json={"username": "assayer", "password": "assay123"}
            ).json()["token"]
        }
        stamp = time.time_ns() % 10**9
        lot = client.post(
            "/api/lots",
            headers=h,
            json={
                "code": f"LOT-ANCHOR-{stamp}",
                "mine_id": 1,
                "ore_kind": "铜精矿",
                "gross_tonnes": 700,
            },
        ).json()
        sample = client.post(
            "/api/samples",
            headers=h,
            json={"code": f"SMP-ANCHOR-{stamp}", "lot_id": lot["id"], "weight_kg": 2.0},
        ).json()
        client.post(f"/api/lots/{lot['id']}/close", headers=h)

        seal = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
        assert seal.status_code == 409, seal.text

        # 1) sample_seals 现态：仍为 draft。
        s = _rows("SELECT status FROM sample_seals WHERE id=?", (sample["id"],))[0]
        assert s["status"] == "draft"

        # 2) sample_seals 封样计数：该批零正式封样。
        n = _rows(
            "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'",
            (lot["id"],),
        )[0]["c"]
        assert n == 0

        # 3) ore_lots：闭批后仍 closed，未被封样反推改状态。
        lotrow = _rows("SELECT status FROM ore_lots WHERE id=?", (lot["id"],))[0]
        assert lotrow["status"] == "closed"

        # 4) change_history：sample_seals 无 sealed 成功沿革。
        ch = _rows(
            "SELECT new_value FROM change_history WHERE entity_type='sample_seals' AND entity_id=?",
            (sample["id"],),
        )
        assert all(r["new_value"] != "sealed" for r in ch)

        # 5) audit_logs：有拦封痕迹，无成功封样。
        audits = _rows(
            "SELECT action,target FROM audit_logs WHERE action IN ('sample.seal','sample.seal_blocked')"
        )
        targets = {(r["action"], r["target"]) for r in audits}
        assert ("sample.seal_blocked", sample["code"]) in targets
        assert ("sample.seal", sample["code"]) not in targets

        # 总览漂移与库内真值同窗对平。
        d = client.get("/api/dashboard", headers=h).json()
        assert d["sealed_total"] == d["samples_sealed"] + d["seal_drift"]
        assert d["closed_lot_seals"] == d["seal_drift"]

        # 6) 审计服务跨表对账：拦封痕迹与成功封样同窗分列，无闭批封样漂移。
        rec = client.get(f"/api/audit/seal-reconcile?lot_id={lot['id']}", headers=h).json()
        assert rec["reconciled"] is True
        assert rec["closed_lot_seal_drift"] == 0
        assert rec["blocked"] >= 1
        assert rec["sealed_ok"] == 0
