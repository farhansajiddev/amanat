"""Everything the dashboard and API need, built on the simulated world."""
from __future__ import annotations

import json
from collections import Counter
from importlib.resources import files
from pathlib import Path

from . import crypto, detect, registry, sim, trace

SEED, EPOCH = 11, detect.EPOCHS[1]
ADVICE = {0: ("No warnings", "No other bank has flagged this account. That is not proof that it is safe."),
          1: ("Check first", "This account shows some warning signs. Confirm the person by phone before you pay."),
          2: ("Pause", "This account looks risky. Wait, and confirm the person by phone before you pay."),
          3: ("High risk", "This account behaves like one that scammers use. Do not pay until you have checked in person.")}


def prepare(data: Path, seed: int = SEED) -> dict:
    """Run detection through the private network and save which accounts were flagged."""
    world = sim.build(seed=seed)
    _, members, _ = registry.create_network(list(sim.BANKS))
    out = detect.run(world, members, scopes=("network",))
    s = out["scores"]["network"]
    f = s[s.flagged]
    data.mkdir(parents=True, exist_ok=True)
    saved = {"seed": seed, "result": out["results"]["network"], "flags": [
        {"account": a, "bank": b, "band": 3 if x >= .8 else 2 if x >= .5 else 1}
        for a, b, x in zip(f.account, f.bank, f.score)]}
    (data / "flags.json").write_text(json.dumps(saved))
    return saved


class Service:
    def __init__(self, data: Path):
        saved = json.loads((data / "flags.json").read_text())
        self.world = sim.build(seed=saved["seed"])
        self.accounts = self.world.accounts.set_index("account")
        self.ledgers = trace.build_ledgers(self.world.transactions)
        self.registry, self.members, _ = registry.create_network(list(sim.BANKS))
        self.flags = {f["account"]: f["band"] for f in saved["flags"]}
        for b, member in self.members.items():
            mine = {("account", a): (band, "model") for a, band in self.flags.items() if a.startswith(b)}
            if mine:
                member.warn(EPOCH, mine)

    def check(self, bank: str, payee: str) -> dict:
        """What the payer's bank learns before a payment, and what it had to reveal to learn it."""
        payee = registry.normalise("account", payee)
        if payee not in self.accounts.index:
            raise KeyError("no such account in the simulation")
        member, item = self.members[bank], ("account", payee)
        signal = member.ask(EPOCH, [item]).get(item)
        own = self.flags.get(payee, 0) if payee.startswith(bank) else 0
        band = max(own, signal.band if signal else 0)
        # Blinding is random, so a fresh example shows exactly what the key holders receive.
        _, blinded = crypto.blind(f"{EPOCH}|account|{payee}".encode())
        token = member.tokens(EPOCH, [item])[item]
        title, advice = ADVICE[band]
        return {"bank": bank, "payee": payee, "payee_bank": payee[:3], "band": band, "title": title, "advice": advice,
                "flagged_by_others": signal.banks if signal else 0, "flagged_by_own_bank": bool(own),
                "sent_to_key_holders": blinded.hex(), "sent_to_registry": token[:registry.PREFIX], "token": token}

    def follow(self, tx: int, hours: float) -> dict:
        if tx not in self.world.transactions.index:
            raise KeyError("no such payment")
        t = self.world.transactions.loc[tx]
        return trace.trace(self.ledgers, t.dst, float(t.ts), float(t.amount), float(t.ts) + hours * 3600)

    def _cases(self, count: int = 8) -> list[dict]:
        found = []
        for c in self.world.complaints.itertuples():
            r = self.follow(c.tx, 24)
            t = self.world.transactions.loc[c.tx]
            banks = {s["dst"][:3] for s in r["steps"] if s["dst"] in self.accounts.index} | {t.dst[:3]}
            if len(banks) >= 3 and 5 <= len(r["steps"]) <= 12 and t.amount >= 30_000:
                found.append({"tx": int(c.tx), "amount": int(t.amount), "victim_bank": t.src[:3], "first": t.dst,
                              "banks": len(banks), "reported_after": round((c.reported - t.ts) / 3600, 2),
                              "steps": [{"h": round((s["ts"] - t.ts) / 3600, 4), "src": s["src"], "dst": s["dst"],
                                         "amount": s["amount"]} for s in sorted(r["steps"], key=lambda s: s["ts"])]})
        # Start with cases that move within the first hours but still have money left to save.
        def interest(c):
            return sum(x["h"] <= 1 for x in c["steps"]) >= 1, c["steps"][-1]["h"] >= 3, c["banks"], c["amount"]
        return sorted(found, key=interest, reverse=True)[:count]

    def _examples(self) -> list[dict]:
        truth = set(self.world.truth.account[self.world.truth.period == 1])
        tx = self.world.transactions
        senders = tx[tx.ts >= sim.PERIOD * sim.DAY].groupby("dst").src.nunique()
        mules = sorted(truth & set(self.accounts.index))
        def first(rows, n=1): return list(rows)[:n]
        chosen = [(a, "Mule account") for a in first((m for m in mules if self.flags.get(m) == 3), 2)]
        chosen += [(a, "Mule account that Amanat missed") for a in first(m for m in mules if m not in self.flags and senders.get(m, 0) > 2)]
        chosen += [(a, "Innocent customer, wrongly flagged") for a in first(a for a in self.flags if a not in truth)]
        for kind, label in (("dealer", "Car or property dealer"), ("shop", "Busy shop")):
            chosen += [(a, label) for a in first(a for a in self.accounts.index[self.accounts.kind == kind] if a not in self.flags)]
        personal = senders[senders.index.isin(self.accounts.index[self.accounts.kind == "personal"])]
        organiser = first(a for a in personal.sort_values(ascending=False).index if a not in truth and a not in self.flags)
        chosen += [(a, "Personal account with many senders") for a in organiser]
        out = []
        for account, label in chosen:
            bank = next(b for b in sim.BANKS if b != account[:3])
            out.append(self.check(bank, account) | {"label": label})
        return out

    def state(self) -> dict:
        bench = json.loads(files("amanat").joinpath("static/benchmark.json").read_text())
        return {"banks": sim.BANKS, "benchmark": bench, "cases": self._cases(), "examples": self._examples(),
                "recovery": trace.recovery_by_delay(self.world, self.ledgers),
                "world": {"accounts": len(self.accounts), "payments": len(self.world.transactions),
                          "complaints": len(self.world.complaints)},
                "registry": {"signals": self.registry.db.execute("SELECT COUNT(*) FROM signals").fetchone()[0],
                             "by_bank": dict(Counter(a[:3] for a in self.flags))}}


def page(state: dict, live: bool) -> str:
    html = files("amanat").joinpath("static/index.html").read_text(encoding="utf-8")
    blob = json.dumps(state | {"live": live}).replace("<", "\\u003c")
    return html.replace("/*DATA*/null", blob)
