import json

import pytest
from fastapi.testclient import TestClient

from amanat import sim
from amanat.api import create_app


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    world = sim.build(seed=11)
    mule = world.truth.account[world.truth.period == 1].iloc[0]
    (folder / "flags.json").write_text(json.dumps(
        {"seed": 11, "result": {}, "flags": [{"account": mule, "bank": mule[:3], "band": 3}] + [
            {"account": a, "bank": a[:3], "band": 3} for a in sorted(world.truth.account[world.truth.period == 1])[:9]]}))
    c = TestClient(create_app(folder))
    c.mule = mule
    c.case = int(world.complaints.tx.iloc[0])
    return c


def test_check_warns_and_hides_the_account(client):
    other = next(b for b in sim.BANKS if b != client.mule[:3])
    r = client.post("/api/check", json={"bank": other, "payee": f" {client.mule.lower()} "}).json()
    assert r["band"] == 3 and r["flagged_by_others"] == 1
    assert len(r["sent_to_registry"]) == 3 and client.mule not in r["sent_to_key_holders"]


def test_bad_requests(client):
    assert client.post("/api/check", json={"bank": "MRG", "payee": "nobody"}).status_code == 404
    assert client.post("/api/check", json={"bank": "XXX", "payee": client.mule}).status_code == 422
    assert client.post("/api/trace", json={"tx": 10**9, "hours": 1}).status_code == 404
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400


def test_waiting_never_recovers_more(client):
    left = [client.post("/api/trace", json={"tx": client.case, "hours": h}).json()["recoverable"] for h in (.1, 1, 6, 24)]
    assert left == sorted(left, reverse=True)
