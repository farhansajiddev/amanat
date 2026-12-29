import pandas as pd
import pytest

from amanat import sim, trace


def ledgers(*rows):
    return trace.build_ledgers(pd.DataFrame(rows, columns=["id", "ts", "src", "dst", "amount"]))


def test_follows_money_across_banks_and_into_cash():
    book = ledgers((1, 10, "MRG0000001", "TEZ0000002", 600), (2, 20, "TEZ0000002", "CASH", 200))
    r = trace.trace(book, "MRG0000001", 0, 1000, now=100)
    assert {f["account"]: f["amount"] for f in r["freeze"]} == {"MRG0000001": 400, "TEZ0000002": 400}
    assert r["gone"] == 200


def test_ignores_payments_before_the_theft_and_after_now():
    book = ledgers((1, 5, "MRG0000001", "CASH", 900), (2, 50, "MRG0000001", "CASH", 900))
    assert trace.trace(book, "MRG0000001", 10, 1000, now=40)["recoverable"] == 1000


def test_loops_end():
    book = ledgers((1, 10, "MRG0000001", "TEZ0000002", 500), (2, 20, "TEZ0000002", "MRG0000001", 500),
                   (3, 30, "MRG0000001", "TEZ0000002", 500))
    assert trace.trace(book, "MRG0000001", 0, 500, now=99)["freeze"] == [
        {"account": "TEZ0000002", "bank": "TEZ", "amount": 500}]


@pytest.fixture(scope="module")
def world():
    return sim.build(seed=3, people=1200, rings=8)


def test_no_money_is_created_or_lost(world):
    book = trace.build_ledgers(world.transactions)
    for c in world.complaints.itertuples():
        t = world.transactions.loc[c.tx]
        r = trace.trace(book, t.dst, t.ts, t.amount, c.reported)
        assert r["recoverable"] + r["gone"] == pytest.approx(t.amount, abs=110 * (len(r["steps"]) + 1))


def test_simulation_is_repeatable_and_rings_are_new(world):
    again = sim.build(seed=3, people=1200, rings=8)
    pd.testing.assert_frame_equal(world.transactions, again.transactions)
    rings = world.truth.groupby("period").ring.agg(set)
    assert not rings[0] & rings[1]
