"""闭批仍封样埋雷案 · 失败测甲（oreassay-bugfix-09）。

口径甲（本卷唯一口径，勿与乙路径混用）：闭批偷封整笔拒写回滚，封样正式票零增。
本文件只叙口径 —— 拦封、回滚、留痕；争用叙见 bug_closed_seal_race.py，禁止混句。
失败测甲盯 closed 仍增正式封样。
"""
from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

import app as appmod
import db as dbmod


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "case.db")
    appmod.init_db()
    with TestClient(appmod.app) as c:
        yield c


def login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def scalar(sql, args=()):
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def seed_pair(client, h, prefix):
    stamp = time.time_ns() % 10**9
    lot = client.post(
        "/api/lots",
        headers=h,
        json={"code": f"LOT-{prefix}-{stamp}", "mine_id": 1, "ore_kind": "铜精矿", "gross_tonnes": 1200},
    )
    assert lot.status_code == 200, lot.text
    lot = lot.json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-{prefix}-{stamp}", "lot_id": lot["id"], "weight_kg": 2.3},
    )
    assert sample.status_code == 200, sample.text
    return lot, sample.json()


def closed_lot_with_draft(client, h, prefix="FIX"):
    """缺陷夹具钉 closed lot still seal：闭批后仍留可封草稿样。"""
    lot, sample = seed_pair(client, h, prefix)
    close = client.post(f"/api/lots/{lot['id']}/close", headers=h)
    assert close.status_code == 200, close.text
    assert close.json()["status"] == "closed"
    return lot, sample


def test_closed_lot_still_seal_red(client):
    """失败测甲：闭批矿批再封样，正式封样票不得增加，整笔回滚留痕。"""
    h = login(client)
    lot, sample = closed_lot_with_draft(client, h)

    before = scalar(
        "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'", (lot["id"],)
    )["c"]
    assert before == 0

    seal = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    # 埋雷现状：closed 仍可 seal（200），故先红。
    assert seal.status_code == 409, seal.text

    after = scalar(
        "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'", (lot["id"],)
    )["c"]
    assert after == before, "闭批偷封后正式封样票增加"

    detail = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert detail["status"] == "draft", "闭批封样须整笔回滚，草稿样不得升正"
    assert detail["lot_status"] == "closed"

    # 跨表沿革不得留下 sealed 成功记录。
    changes = client.get(f"/api/history/entity/sample_seals/{sample['id']}", headers=h).json()
    assert all(ch["new_value"] != "sealed" for ch in changes)

    # 留痕但不得记成功。
    audits = client.get("/api/audit", headers=h).json()
    assert any(
        a["action"] == "sample.seal_blocked" and a["target"] == sample["code"] for a in audits
    ), "闭批拦封须留痕"
    assert not any(
        a["action"] == "sample.seal" and a["target"] == sample["code"] for a in audits
    ), "败阵不得记成功"

    # 矿批页不得闪开。
    assert client.get(f"/api/lots/{lot['id']}", headers=h).json()["status"] == "closed"


def test_closed_lot_blocks_new_sample_red(client):
    """失败测甲补：修闭批口径必拦新样 —— 闭批口不得放新样入封样线。"""
    h = login(client)
    lot, _ = seed_pair(client, h, "NEW")
    assert client.post(f"/api/lots/{lot['id']}/close", headers=h).status_code == 200

    before = scalar("SELECT COUNT(*) c FROM sample_seals WHERE lot_id=?", (lot["id"],))["c"]
    r = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-NEW2-{time.time_ns() % 10**9}", "lot_id": lot["id"], "weight_kg": 1.9},
    )
    # 埋雷现状：闭批仍可登记新样（200），故先红。
    assert r.status_code == 409, r.text
    after = scalar("SELECT COUNT(*) c FROM sample_seals WHERE lot_id=?", (lot["id"],))["c"]
    assert after == before


def test_open_lot_seal_still_works_control(client):
    """控制组：开放矿批封样不受拦封波及，禁单点误伤。"""
    h = login(client)
    lot, sample = seed_pair(client, h, "CTL")
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "sealed"
