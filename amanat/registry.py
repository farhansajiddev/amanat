"""The shared warning list, and the client each bank uses to talk to it.

What each party can see:
  key holders   random-looking points, and which bank asked for how many
  registry      tokens, risk bands, which bank raised each, and which 1/4096 slice was looked up
  asking bank   for its own query only: how many other banks flagged it, and why
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass

from . import crypto

REASONS = {"model": "Behaves like a mule account", "complaint": "Received money from a reported scam"}
KINDS = ("account", "cnic", "phone", "device")
PREFIX = 3              # hex digits revealed per lookup
BATCH = 256


def normalise(kind: str, value: str) -> str:
    """Banks store the same identity in different formats; the tokens must still agree."""
    if kind not in KINDS:
        raise ValueError(f"unknown identifier type: {kind}")
    v = value.strip()
    if kind == "cnic":
        v = re.sub(r"\D", "", v)
        if len(v) != 13:
            raise ValueError("a CNIC has 13 digits")
    elif kind == "phone":
        v = re.sub(r"\D", "", v)
        v = re.sub(r"^(0092|92)(?=\d{10}$)", "0", v)
        if len(v) != 11 or not v.startswith("0"):
            raise ValueError("expected a number like 0300 1234567 or +92 300 1234567")
    elif not v:
        raise ValueError("empty identifier")
    return v.upper() if kind == "account" else v


class QuotaExceeded(Exception):
    pass


class Evaluator:
    """One bank's key share. The quota stops a member from trying every possible CNIC."""

    def __init__(self, share: crypto.KeyShare, daily_quota: int = 50_000):
        self._share, self.quota = share, daily_quota
        self.index, self.public = share.index, share.public
        self.used: Counter = Counter()

    def evaluate(self, requester: str, day: int, blinded: list[bytes]):
        if self.used[requester, day] + len(blinded) > self.quota:
            raise QuotaExceeded(f"{requester} reached its limit of {self.quota:,} lookups today")
        self.used[requester, day] += len(blinded)
        return crypto.evaluate(self._share, blinded)


@dataclass(frozen=True)
class Signal:
    banks: int              # how many other banks flagged this
    band: int               # highest risk band, 1-3
    reasons: tuple[str, ...]


class Registry:
    """Stores warnings by token. It cannot turn a token back into an account or a person."""

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS signals (
                token TEXT NOT NULL, epoch TEXT NOT NULL, bank TEXT NOT NULL,
                band INTEGER NOT NULL CHECK (band BETWEEN 1 AND 3), reason TEXT NOT NULL,
                PRIMARY KEY (epoch, token, bank)
            ) WITHOUT ROWID;
        """)
        self.log: list[tuple[str, str, str]] = []       # what a curious operator could record

    def publish(self, bank: str, epoch: str, rows: list[tuple[str, int, str]]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT INTO signals VALUES (?,?,?,?,?) ON CONFLICT DO UPDATE SET "
                "band=excluded.band, reason=excluded.reason",
                [(token, epoch, bank, band, reason) for token, band, reason in rows])

    def withdraw(self, bank: str, epoch: str, tokens: list[str]) -> None:
        """A cleared customer is removed. A bank can only withdraw what it published itself."""
        with self.db:
            self.db.executemany("DELETE FROM signals WHERE epoch=? AND token=? AND bank=?",
                                [(epoch, t, bank) for t in tokens])

    def bucket(self, bank: str, epoch: str, prefix: str) -> list[tuple[str, str, int, str]]:
        """Everything whose token starts with `prefix`, so the exact token asked for stays hidden."""
        if not re.fullmatch(rf"[0-9a-f]{{{PREFIX}}}", prefix):
            raise ValueError("bad prefix")
        self.log.append((bank, epoch, prefix))
        return self.db.execute(
            "SELECT token, bank, band, reason FROM signals WHERE epoch=? AND token >= ? AND token < ?",
            (epoch, prefix, prefix + "g")).fetchall()

    def expire(self, keep_epoch: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM signals WHERE epoch < ?", (keep_epoch,))


class Member:
    """A bank's connection to the network."""

    def __init__(self, bank: str, evaluators: list[Evaluator], threshold: int, registry: Registry):
        self.bank, self.registry, self.threshold = bank, registry, threshold
        self.evaluators = evaluators
        self._tokens: dict[tuple, str] = {}
        self.day = 0

    def tokens(self, epoch: str, items: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """Compute tokens with the key holders' help. The month is hashed in, so a token from one
        month cannot be linked to the next."""
        clean = {item: normalise(*item) for item in dict.fromkeys(items)}
        need = [i for i in clean if (epoch, i[0], clean[i]) not in self._tokens]
        for start in range(0, len(need), BATCH):
            part = need[start:start + BATCH]
            msgs = [f"{epoch}|{i[0]}|{clean[i]}".encode() for i in part]
            pairs = [crypto.blind(m) for m in msgs]
            blinded = [b for _, b in pairs]
            answers: dict[int, list[bytes]] = {}
            for ev in self.evaluators:
                if len(answers) == self.threshold:
                    break
                try:
                    got, proof = ev.evaluate(self.bank, self.day, blinded)
                except ConnectionError:             # offline: the next bank can take its place
                    continue
                if crypto.verify(ev.public, blinded, got, proof):
                    answers[ev.index] = got
            if len(answers) < self.threshold:
                raise RuntimeError(f"only {len(answers)} of the {self.threshold} key holders needed answered correctly")
            weights = crypto.lagrange(list(answers))
            for n, (item, msg, (r, _)) in enumerate(zip(part, msgs, pairs)):
                point = crypto.combine({i: a[n] for i, a in answers.items()}, weights)
                self._tokens[epoch, item[0], clean[item]] = crypto.finalize(msg, r, point)[:16].hex()
        return {i: self._tokens[epoch, i[0], v] for i, v in clean.items()}

    def warn(self, epoch: str, items: dict[tuple[str, str], tuple[int, str]]) -> None:
        tokens = self.tokens(epoch, list(items))
        self.registry.publish(self.bank, epoch, [(tokens[i], *items[i]) for i in items])

    def clear(self, epoch: str, items: list[tuple[str, str]]) -> None:
        self.registry.withdraw(self.bank, epoch, list(self.tokens(epoch, items).values()))

    def ask(self, epoch: str, items: list[tuple[str, str]]) -> dict[tuple[str, str], Signal]:
        """Return a Signal for each identifier that another bank has flagged."""
        tokens, buckets, found = self.tokens(epoch, items), {}, {}
        for item, token in tokens.items():
            prefix = token[:PREFIX]
            if prefix not in buckets:
                buckets[prefix] = self.registry.bucket(self.bank, epoch, prefix)
            hits = [h for h in buckets[prefix] if h[0] == token and h[1] != self.bank]
            if hits:
                found[item] = Signal(len({h[1] for h in hits}), max(h[2] for h in hits),
                                     tuple(sorted({h[3] for h in hits})))
        return found


def create_network(banks: list[str], threshold: int = 3, quota: int = 50_000, path=":memory:"):
    shares = crypto.distributed_keygen(len(banks), threshold)
    evaluators = [Evaluator(s, quota) for s in shares]
    registry = Registry(path)
    return registry, {b: Member(b, evaluators, threshold, registry) for b in banks}, evaluators
