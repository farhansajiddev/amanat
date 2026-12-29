"""Mule-account detection, compared under three levels of cooperation.

  alone    each bank uses only its own customers' records and its own flags
  network  the same, plus yes/no answers to "has another bank flagged this account, identity or
           device?". No transactions or customer lists move between banks
  pooled   every record in one place: not legal or realistic, but it shows the ceiling

Models, features and training labels are the same in all three. Only the visible flags (and, for
`pooled`, the training rows) differ, so any gain comes from cooperation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from .sim import ABROAD, CASH, DAY, PERIOD, World

LOCAL = ["age", "n_in", "n_out", "amt_in", "amt_out", "senders", "receivers", "max_in", "in_cv",
         "pass_2h", "pass_24h", "cash_share", "abroad_share", "new_sender_share", "peak_day_share",
         "device_peers"]
SHARED = ["in_flagged", "in_flagged_share", "out_flagged", "out_flagged_share", "same_cnic", "same_device"]
ROUNDS = 3
BUDGET = 0.005      # each bank may flag 0.5% of its innocent customers


def local_features(world: World, period: int) -> pd.DataFrame:
    """One row per active account, using only what its own bank can see."""
    tx = world.transactions
    tx = tx[(tx.ts >= period * PERIOD * DAY) & (tx.ts < (period + 1) * PERIOD * DAY)]
    acc = world.accounts.set_index("account")
    inc, out = dict(list(tx.groupby("dst"))), dict(list(tx.groupby("src")))
    peers = acc.groupby(["bank", "device"]).size()
    empty, rows = tx.iloc[:0], []
    for a in sorted((set(inc) | set(out)) & set(acc.index)):
        i, o, info = inc.get(a, empty), out.get(a, empty), acc.loc[a]
        total_in, total_out = i.amount.sum(), o.amount.sum()
        ot, cum = o.ts.to_numpy(), np.concatenate([[0], o.amount.cumsum()])
        passed = {}
        for hours in (2, 24):               # share of money in that leaves again within the window
            lo, hi = np.searchsorted(ot, i.ts), np.searchsorted(ot, i.ts + hours * 3600)
            passed[hours] = np.minimum(cum[hi] - cum[lo], i.amount).sum() / total_in if total_in else 0
        rows.append({
            "account": a, "bank": info.bank, "cnic": info.cnic, "device": info.device,
            "age": min((period + 1) * PERIOD - info.opened_day, 400),
            "n_in": len(i), "n_out": len(o), "amt_in": np.log1p(total_in), "amt_out": np.log1p(total_out),
            "senders": i.src.nunique(), "receivers": o.dst.nunique(),
            "max_in": np.log1p(i.amount.max()) if len(i) else 0,
            "in_cv": i.amount.std() / i.amount.mean() if len(i) > 1 else 0,
            "pass_2h": passed[2], "pass_24h": passed[24],
            "cash_share": o.amount[o.dst == CASH].sum() / total_out if total_out else 0,
            "abroad_share": i.amount[i.src == ABROAD].sum() / total_in if total_in else 0,
            "new_sender_share": (~i.src.duplicated(keep=False)).mean() if len(i) else 0,
            "peak_day_share": i.groupby((i.ts // DAY).astype(int)).amount.sum().max() / total_in if total_in else 0,
            "device_peers": peers[info.bank, info.device] - 1,
        })
    mules = set(world.truth.account[world.truth.period == period])
    df = pd.DataFrame(rows)
    df["mule"] = df.account.isin(mules)
    return df


def _links(world: World, df: pd.DataFrame, period: int) -> pd.DataFrame:
    tx = world.transactions
    tx = tx[(tx.ts >= period * PERIOD * DAY) & (tx.ts < (period + 1) * PERIOD * DAY)]
    known = set(df.account)
    tx = tx[tx.src.isin(known) | tx.dst.isin(known)]
    return tx.groupby(["src", "dst"], as_index=False).amount.sum()


def shared_features(df: pd.DataFrame, links: pd.DataFrame, flagged: set, scope: str,
                    asked: dict | None = None, planted: set = frozenset()) -> pd.DataFrame:
    """Turn flags into features.

    alone    a bank recognises only flags it raised itself
    network  plus the answers from other banks. `asked` holds real answers from the private
             registry; without it they are computed directly, which gives the same result faster
    planted  accounts that a dishonest member falsely reported (for the poisoning test)
    """
    bank = df.set_index("account").bank
    flags = pd.Series(df.account.isin(flagged).to_numpy(dtype=int), index=df.index)
    out = pd.DataFrame(0.0, index=df.account, columns=SHARED)
    for me, other, prefix in (("dst", "src", "in"), ("src", "dst", "out")):
        e = links[links[me].isin(bank.index)]
        mine = e[me].map(bank).to_numpy()
        same = mine == e[other].map(bank).to_numpy()
        hit = e[other].isin(flagged).to_numpy()
        if scope == "alone":
            hit = hit & same
        elif asked is not None:
            hit = (hit & same) | np.array([("account", o) in asked[m] for m, o in zip(mine, e[other])])
        else:
            hit = hit | e[other].isin(planted).to_numpy()
        total = e.groupby(me).amount.sum()
        bad = e[hit].groupby(me).amount.agg(["size", "sum"])
        out.loc[bad.index, f"{prefix}_flagged"] = bad["size"]
        out.loc[bad.index, f"{prefix}_flagged_share"] = bad["sum"] / total[bad.index]
    lied = pd.Series(df.account.isin(planted).to_numpy(dtype=int), index=df.index)
    for kind, name in (("cnic", "same_cnic"), ("device", "same_device")):
        value = flags.groupby([df.bank, df[kind]]).transform("sum") - flags    # not its own flag
        if scope != "alone":
            if asked is not None:
                others = [asked[b][kind, k].banks if (kind, k) in asked[b] else 0
                          for b, k in zip(df.bank, df[kind])]
            else:
                per = pd.DataFrame({"k": df[kind], "b": df.bank, "f": flags}).groupby(["k", "b"]).f.max()
                total_banks = per.groupby("k").sum()
                here = per.reindex(pd.MultiIndex.from_arrays([df[kind], df.bank])).to_numpy()
                others = df[kind].map(total_banks).to_numpy() - here
                if kind == "cnic":
                    others = others + lied.groupby(df.cnic).transform("max").to_numpy()
            value = value + np.asarray(others)
        out[name] = value.to_numpy()
    return out.reset_index(drop=True)


def ask_registry(members: dict, epoch: str, df: pd.DataFrame, links: pd.DataFrame) -> dict:
    """Every bank privately checks its customers' identities, devices and payment partners."""
    bank, asked = df.set_index("account").bank, {}
    for b, member in members.items():
        own = df[df.bank == b]
        partners = set(links.src[links.dst.map(bank) == b]) | set(links.dst[links.src.map(bank) == b])
        partners -= {CASH, ABROAD} | set(own.account)
        items = [("account", x) for x in sorted(partners)]
        items += [(k, v) for k in ("cnic", "device") for v in own[k].unique()]
        asked[b] = member.ask(epoch, items)
    return asked


def warn_registry(members: dict, epoch: str, df: pd.DataFrame, flagged: set, score: np.ndarray) -> None:
    """Every bank replaces its earlier warnings with its current ones."""
    for b, member in members.items():
        own = (df.bank == b).to_numpy()
        items = {}
        for acc, cnic, device, s in zip(df.account[own], df.cnic[own], df.device[own], score[own]):
            if acc in flagged:
                band = 3 if s >= .8 else 2 if s >= .5 else 1
                for key in (("account", acc), ("cnic", cnic), ("device", device)):
                    items[key] = (max(band, items.get(key, (0,))[0]), "model")
        with member.registry.db:
            member.registry.db.execute("DELETE FROM signals WHERE bank=? AND epoch=?", (b, epoch))
        member.warn(epoch, items)


def _model():
    return HistGradientBoostingClassifier(max_leaf_nodes=8, min_samples_leaf=15, learning_rate=.06,
                                          max_iter=150, l2_regularization=2, random_state=0)


def _fit_score(xtr, y, xte):
    """Return out-of-fold training scores, so flags in later rounds are not over-optimistic."""
    folds = StratifiedKFold(5, shuffle=True, random_state=0)
    oof = cross_val_predict(_model(), xtr, y, cv=folds, method="predict_proba")[:, 1]
    return oof, _model().fit(xtr, y).predict_proba(xte)[:, 1]


EPOCHS = ("2026-11", "2026-12")


def run(world: World, members: dict | None = None, scopes=("alone", "network", "pooled"),
        poison: int = 0) -> dict:
    """Train on period 0 and test on period 1, whose mule rings are all new.

    With `members`, the network setting talks to the real private registry.
    `poison` makes one bank falsely report that many innocent accounts during the test period.
    """
    sets = [local_features(world, p) for p in (0, 1)]
    links = [_links(world, df, p) for p, df in enumerate(sets)]
    tr, te = sets
    banks = sorted(tr.bank.unique())
    liar = banks[0]
    pool = te.account[~te.mule & (te.bank != liar)]
    planted = set(pool.sample(min(poison, len(pool)), random_state=0)) if poison else set()
    kind = world.accounts.set_index("account").kind
    results, scores = {}, {}
    for scope in scopes:
        flags, score, history = [set(), set()], [None, None], []
        for _ in range(ROUNDS):
            x = []
            for p, df in enumerate(sets):
                asked = None
                if members and scope == "network":
                    if flags[p]:
                        warn_registry(members, EPOCHS[p], df, flags[p], score[p])
                    asked = ask_registry(members, EPOCHS[p], df, links[p])
                shared = shared_features(df, links[p], flags[p], scope, asked,
                                         planted if p and scope == "network" else frozenset())
                x.append(pd.concat([df[LOCAL], shared], axis=1).to_numpy(float))
            score = [np.zeros(len(tr)), np.zeros(len(te))]
            hit, flags = np.zeros(len(te), bool), [set(), set()]
            for group in ([banks] if scope == "pooled" else [[b] for b in banks]):
                a, b = tr.bank.isin(group).to_numpy(), te.bank.isin(group).to_numpy()
                y = tr.mule[a].to_numpy()
                score[0][a], score[1][b] = _fit_score(x[0][a], y, x[1][b])
                cut = np.quantile(score[0][a][~y], 1 - BUDGET)  # threshold from training data only
                flags[0] |= set(tr.account[a][score[0][a] > cut])
                hit[b] = score[1][b] > cut
            flags[1] = set(te.account[hit])
            history.append(float(hit[te.mule].mean()))
        y = te.mule.to_numpy()
        if members and scope == "network":
            warn_registry(members, EPOCHS[1], te, flags[1], score[1])
        results[scope] = {
            "mules": int(y.sum()), "caught": int((y & hit).sum()), "recall": float(hit[y].mean()),
            "false_flags": int((~y & hit).sum()), "innocent": int((~y).sum()),
            "precision": float(y[hit].mean()),
            "average_precision": float(average_precision_score(y, score[1])),
            "recall_by_round": history,
            "per_bank": {b: {"mules": int((y & (te.bank == b)).sum()),
                             "caught": int((y & hit & (te.bank == b)).sum())} for b in banks},
            "wrongly_flagged_kinds": te.account[~y & hit].map(kind).value_counts().to_dict(),
        }
        if poison:
            results[scope]["planted"] = len(planted)
            results[scope]["planted_flagged"] = int(te.account[hit].isin(planted).sum())
        scores[scope] = te[["account", "bank", "cnic", "device", "mule"]].assign(score=score[1], flagged=hit)
    return {"results": results, "scores": scores}
