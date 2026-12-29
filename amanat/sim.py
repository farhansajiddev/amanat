"""Simulate five institutions, their customers and the mule networks hidden among them.

Everything is invented: institutions, people, identity numbers and payments. CNIC-like values start
with 00000, which is not a real area code.

The innocent accounts include the hard cases that make naive detectors fail in Pakistan:
  * committee (kameti) organisers collect from 12-25 people, then pay it all to one person
  * car and property dealers receive large sums and pass most of them on the same day
  * freelancers receive money from abroad and forward it to family
  * shops collect many small payments and pay suppliers in bulk
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

import pandas as pd

BANKS = {"MRG": "Margalla Bank", "CHB": "Chenab Bank", "KNR": "Kinara Bank",
         "TEZ": "TezPay", "JEB": "JebWallet"}
WEIGHTS = [22, 18, 12, 26, 22]
DAY = 86400
CASH, ABROAD = "CASH", "ABROAD"         # the edges of the simulated world
PERIOD = 30                             # days; mule rings live in one period only


@dataclass
class World:
    accounts: pd.DataFrame
    transactions: pd.DataFrame
    complaints: pd.DataFrame
    truth: pd.DataFrame                 # account, period, ring, layer. Detectors never see this


@dataclass
class _Builder:
    rng: random.Random
    people: list = field(default_factory=list)
    accounts: dict = field(default_factory=dict)
    intents: list = field(default_factory=list)     # (ts, src, dst, amount, scam)
    truth: list = field(default_factory=list)
    scams: dict = field(default_factory=dict)
    owned: dict = field(default_factory=dict)

    def person(self) -> int:
        i = len(self.people)
        self.people.append({"cnic": f"00000{i:08d}", "phone": f"0300{i:07d}", "device": f"dev-{i}"})
        self.owned[i] = []
        return i

    def account(self, person: int, bank: str, opened: float, kind="personal", device=None) -> str:
        acc = f"{bank}{len(self.accounts):07d}"
        p = self.people[person]
        self.accounts[acc] = {"account": acc, "bank": bank, "cnic": p["cnic"], "phone": p["phone"],
                              "device": device or p["device"], "opened_day": opened, "kind": kind}
        self.owned[person].append(acc)
        return acc

    def pay(self, ts, src, dst, amount, scam=None):
        if amount >= 1 and src != dst:
            self.intents.append((ts, src, dst, round(amount), scam))

    def daytime(self, day: float) -> float:
        return (int(day) + min(max(self.rng.gauss(15, 4), 6), 23.9) / 24) * DAY


def build(seed: int = 11, people: int = 6000, days: int = 60, rings: int = 34) -> World:
    r = random.Random(seed)
    b = _Builder(r)
    pick_bank = lambda: r.choices(list(BANKS), WEIGHTS)[0]

    for _ in range(people):
        p = b.person()
        for bank in dict.fromkeys(pick_bank() for _ in range(r.choices([1, 2, 3], [62, 30, 8])[0])):
            b.account(p, bank, -r.expovariate(1 / 500) if r.random() < .9 else r.uniform(0, days))
    main = {p: r.choice(a) for p, a in b.owned.items()}

    def special(kind, n):
        out = []
        for _ in range(n):
            out.append(b.account(b.person(), pick_bank(), -r.uniform(60, 1500), kind))
        return out

    employers, shops, suppliers = special("employer", 60), special("shop", 350), special("supplier", 50)
    organisers = r.sample(range(people), 70)
    dealers, freelancers = special("dealer", 45), r.sample(range(people), 180)

    # --- ordinary life ----------------------------------------------------------------------
    active = lambda acc, ts: b.accounts[acc]["opened_day"] * DAY <= ts
    for p in range(people):
        acc = main[p]
        friends = [main[r.randrange(people)] for _ in range(r.randint(3, 9))]
        haunts = r.sample(shops, 5)
        income = r.lognormvariate(10.9, .55)
        if r.random() < .55:
            boss, payday = r.choice(employers), r.randint(0, 4)
            for month in range(days // 30):
                b.pay(b.daytime(month * 30 + payday), boss, acc, income)
        else:
            for _ in range(r.randint(2, 9)):
                b.pay(b.daytime(r.uniform(0, days)), CASH, acc, income * r.uniform(.05, .5))
        for _ in range(int(r.expovariate(1 / 7))):
            b.pay(b.daytime(r.uniform(0, days)), acc, r.choice(friends), r.lognormvariate(7.8, 1))
        for _ in range(int(r.expovariate(1 / 8))):
            b.pay(b.daytime(r.uniform(0, days)), acc, r.choice(haunts), r.lognormvariate(6.9, .8))
        for _ in range(r.randint(1, 6)):
            b.pay(b.daytime(r.uniform(0, days)), acc, CASH, income * r.uniform(.05, .4))
        for other in b.owned[p]:            # moving money between one's own accounts
            for _ in range(r.randint(0, 3)):
                b.pay(b.daytime(r.uniform(0, days)), acc, other, income * r.uniform(.05, .4))
    for s in shops:
        for d in range(r.randint(1, 5), days, r.randint(3, 7)):
            b.pay(b.daytime(d), s, r.choice(suppliers), r.lognormvariate(9.6, .6))
    for p in organisers:
        members = [main[r.randrange(people)] for _ in range(r.randint(12, 25))]
        share, due = r.choice([2000, 5000, 5000, 10000]), r.randint(3, 24)
        for month in range(days // 30):
            for m in members:
                b.pay(b.daytime(month * 30 + due + r.random() * 1.5), m, main[p], share)
            b.pay((month * 30 + due + 2.2 + r.random() * .4) * DAY, main[p], members[month], share * len(members))
    for d in dealers:
        for _ in range(r.randint(2, 7)):
            t, amount = b.daytime(r.uniform(0, days - 1)), r.lognormvariate(12.4, .5)
            buyer = main[r.randrange(people)]
            b.pay(t - 1800, CASH, buyer, amount * 1.02)
            b.pay(t, buyer, d, amount)
            b.pay(t + r.uniform(.3, 10) * 3600, d, main[r.randrange(people)], amount * r.uniform(.85, .97))
    for p in freelancers:
        family = [main[r.randrange(people)] for _ in range(2)]
        for _ in range(r.randint(1, 6)):
            t, amount = b.daytime(r.uniform(0, days - 2)), r.lognormvariate(10.9, .6)
            b.pay(t, ABROAD, main[p], amount)
            if r.random() < .6:
                b.pay(t + r.uniform(.2, 30) * 3600, main[p], r.choice(family), amount * r.uniform(.3, .9))

    # --- mule rings -------------------------------------------------------------------------
    spare = [p for p in range(people) if p not in set(organisers) | set(freelancers)]
    r.shuffle(spare)
    ordinary = [main[p] for p in range(people)]
    for ring in range(rings * 2):
        period = ring % 2
        begin = period * PERIOD + r.uniform(1, 12)
        handler, layers = f"handler-{ring}", {1: [], 2: [], 3: []}
        for slot in range(r.randint(6, 10)):
            layer = 1 if slot < 2 else 2 if slot < 5 else 3
            shared = handler if r.random() < .4 else None
            if r.random() < .5:             # a real person rents out an account they already use
                accs = [main[spare.pop()]]
                if shared:
                    b.accounts[accs[0]]["device"] = shared
            else:                           # opened for the purpose, sometimes at two institutions
                p = b.person()
                accs = [b.account(p, bank, begin - r.uniform(1, 25), "personal", shared)
                        for bank in dict.fromkeys(pick_bank() for _ in range(r.choice([1, 1, 2])))]
            for acc in accs:
                layers[layer].append(acc)
                b.truth.append({"account": acc, "period": period, "ring": ring, "layer": layer})
                for _ in range(r.randint(0, 6)):        # camouflage
                    b.pay(b.daytime(period * PERIOD + r.uniform(0, 29)), r.choice(ordinary), acc, r.lognormvariate(7.5, .8))
                    b.pay(b.daytime(period * PERIOD + r.uniform(0, 29)), acc, r.choice(shops), r.lognormvariate(6.5, .8))
        patience = r.choice([.3, .6, 1.5, 6])   # typical hours the ring lets money rest
        for _ in range(r.randint(4, 14)):
            t = b.daytime(min(begin + r.uniform(0, 17), (period + 1) * PERIOD - 1.5))
            scam, amount = f"S{len(b.scams):05d}", min(r.lognormvariate(10.6, .9), 900_000)
            victim, first = r.choice(ordinary), r.choice(layers[1])
            b.scams[scam] = {"scam": scam, "ring": ring, "victim": victim, "ts": t, "amount": round(amount)}
            b.pay(t - 60, CASH, victim, amount * 1.05)
            b.pay(t, victim, first, amount, scam)
            frontier = [(t, first, amount * r.uniform(.93, .99))]
            for layer in (2, 3):
                following = []
                for at, acc, money in frontier:
                    parts = r.randint(1, 3)
                    for _ in range(parts):
                        when = at + r.expovariate(1 / patience) * 3600 + 120
                        if r.random() < (.12 if layer == 2 else .4):
                            b.pay(when, acc, CASH, money / parts, scam)
                        else:
                            nxt = r.choice(layers[layer])
                            b.pay(when, acc, nxt, money / parts, scam)
                            following.append((when, nxt, money / parts * r.uniform(.95, 1)))
                frontier = following
            for at, acc, money in frontier:
                b.pay(at + r.expovariate(1 / patience) * 3600 + 120, acc, CASH, money, scam)

    # --- run it all in time order, never letting a balance go negative -----------------------
    balance = {a: r.lognormvariate(8.8, 1) for a in b.accounts}
    for a in employers + suppliers:
        balance[a] = 1e12
    rows = []
    for ts, src, dst, amount, scam in sorted(b.intents, key=lambda x: x[0]):
        if ts < 0 or ts >= days * DAY:
            continue
        if any(x in b.accounts and not active(x, ts) for x in (src, dst)):
            continue
        if src in balance:
            if balance[src] < amount:
                continue
            balance[src] -= amount
        if dst in balance:
            balance[dst] += amount
        rows.append((len(rows), ts, src, dst, amount, scam))
    tx = pd.DataFrame(rows, columns=["id", "ts", "src", "dst", "amount", "scam"])

    complaints = []
    first_leg = tx[tx.scam.notna()].drop_duplicates("scam").set_index("scam")
    for s in b.scams.values():
        if s["scam"] in first_leg.index and r.random() < .5:
            delay = min(r.lognormvariate(1.2, 1.2), 200) * 3600     # median about 3.3 hours
            complaints.append(s | {"tx": int(first_leg.id[s["scam"]]), "reported": s["ts"] + delay})
    return World(pd.DataFrame(b.accounts.values()), tx, pd.DataFrame(complaints),
                 pd.DataFrame(b.truth).drop_duplicates(["account", "period"]))
