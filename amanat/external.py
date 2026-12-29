"""Load data from Santander's open-source gen_fraud_graph, so not every test is on our own fraud.

  git clone https://github.com/SantanderAI/gen-fraud-graph && pip install ./gen-fraud-graph
  gen-fraud-graph --scale 0.0005 --fraud-rings 80 --hardness high --output santander/0
  gen-fraud-graph --scale 0.0005 --fraud-rings 80 --hardness high --output santander/1

It has no banks, identities or devices, and gives every ordinary payment the same timestamp. We
assign banks at random, so only the money links can help here.
"""
from __future__ import annotations

import random
from pathlib import Path

import pandas as pd

from .sim import BANKS, DAY, PERIOD, World


def load_santander(folders: list[Path], seed: int = 0) -> World:
    r, accounts, txs, truth = random.Random(seed), [], [], []
    for period, folder in enumerate(folders):
        names = {a: f"{r.choice(list(BANKS))}{period}{i:06d}" for i, a in enumerate(
            pd.concat([pd.read_csv(f, usecols=["account_id"]) for f in sorted((folder / "accounts").glob("*.csv"))]).account_id)}
        accounts += [{"account": n, "bank": n[:3], "cnic": f"c{n}", "phone": f"p{n}", "device": f"d{n}",
                      "opened_day": period * PERIOD - 365, "kind": "personal"} for n in names.values()]
        parts = sorted((folder / "transactions").glob("*.csv")) + [folder / "fraud/transactions_fraud.csv"]
        tx = pd.concat([pd.read_csv(f, usecols=["src_id", "dst_id", "amount", "timestamp"]) for f in parts])
        seconds = pd.to_datetime(tx.timestamp).astype("datetime64[s]").astype("int64")
        txs.append(pd.DataFrame({"ts": period * PERIOD * DAY + seconds - seconds.min() + 1.0,
                                 "src": tx.src_id.map(names), "dst": tx.dst_id.map(names), "amount": tx.amount}))
        cases = pd.read_csv(folder / "fraud/fraud_cases.csv")
        truth += [{"account": names[a], "period": period, "ring": f"{period}-{c.pattern_id}", "layer": 1}
                  for c in cases.itertuples() for a in c.involved_accounts.split("|")]
    # The descriptions are dropped: fraud rows are literally labelled "shell company payment".
    tx = pd.concat(txs, ignore_index=True).sort_values("ts", ignore_index=True)
    tx.insert(0, "id", range(len(tx)))
    return World(pd.DataFrame(accounts), tx.assign(scam=None), pd.DataFrame(),
                 pd.DataFrame(truth).drop_duplicates(["account", "period"]))
