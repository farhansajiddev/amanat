"""Follow stolen money from bank to bank after a complaint, and say what can still be frozen.

Each bank answers only for its own accounts. The request that travels is "this payment reached your
customer; how much of it is left?", so a bank learns nothing about accounts further back.

Stolen and clean money mix in one account. We use first-in-first-out on the money received after
the stolen payment: outgoing payments spend the stolen part first. That is the cautious choice for
finding where the money went, but it can overstate the trail, so a freeze needs human review.
"""
from __future__ import annotations

import bisect
import heapq
from collections import defaultdict

import pandas as pd


class Ledger:
    """One bank's own records: outgoing payments of its customers, in time order."""

    def __init__(self, bank: str):
        self.bank = bank
        self.out: dict[str, list] = defaultdict(list)       # account -> [(ts, tx, dst, amount)]

    def between(self, account: str, start: float, stop: float) -> list:
        rows = self.out[account]
        return rows[bisect.bisect_right(rows, (start, float("inf"))):bisect.bisect_right(rows, (stop, float("inf")))]


def build_ledgers(transactions: pd.DataFrame) -> dict[str, Ledger]:
    ledgers: dict[str, Ledger] = {}
    for t in transactions.sort_values("ts").itertuples():
        bank = t.src[:3]
        if t.src[3:].isdigit():
            ledgers.setdefault(bank, Ledger(bank)).out[t.src].append((t.ts, t.id, t.dst, t.amount))
    return ledgers


def trace(ledgers: dict[str, Ledger], dst: str, ts: float, amount: float, now: float,
          max_hops: int = 8, min_amount: float = 100) -> dict:
    """Return where `amount`, received by `dst` at `ts`, is at time `now`."""
    held: dict[str, float] = defaultdict(float)
    used: dict[int, float] = defaultdict(float)     # part of each payment already explained
    steps, gone = [], 0.0
    queue = [(ts, 0, dst, amount)]
    while queue:
        at, hop, account, money = heapq.heappop(queue)
        if not account[3:].isdigit():               # cash or abroad: out of reach
            gone += money
            continue
        ledger = ledgers.get(account[:3])
        if hop < max_hops and ledger:
            for when, tx, to, paid in ledger.between(account, at, now):
                part = min(money, paid - used[tx])
                if part < min_amount:
                    continue
                used[tx] += part
                money -= part
                steps.append({"tx": tx, "ts": when, "src": account, "dst": to, "amount": round(part), "hop": hop + 1})
                heapq.heappush(queue, (when, hop + 1, to, part))
                if money < min_amount:
                    break
        held[account] += money
    freeze = sorted(({"account": a, "bank": a[:3], "amount": round(v)} for a, v in held.items() if v >= min_amount),
                    key=lambda x: -x["amount"])
    return {"steps": steps, "freeze": freeze, "recoverable": sum(f["amount"] for f in freeze),
            "gone": round(gone), "amount": round(amount)}


def recovery_by_delay(world, ledgers, hours=(0.25, 0.5, 1, 2, 4, 8, 24)) -> list[dict]:
    """How much could be frozen if every scam were reported after a fixed delay?

    `one_bank` freezes only what is still in the first account; `network` follows it everywhere.
    """
    first = world.transactions[world.transactions.scam.notna()].drop_duplicates("scam")
    out = []
    for h in hours:
        total = one = net = 0
        for t in first.itertuples():
            r = trace(ledgers, t.dst, t.ts, t.amount, t.ts + h * 3600)
            total += t.amount
            net += r["recoverable"]
            one += sum(f["amount"] for f in r["freeze"] if f["account"] == t.dst)
        out.append({"hours": h, "one_bank": one / total, "network": net / total})
    return out
