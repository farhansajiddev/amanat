"""Threshold oblivious pseudorandom function (OPRF) over ristretto255.

Why not just share hashes? A CNIC has 13 digits and a mobile number has fewer useful ones, so
anyone holding plain hashes can try every possibility. Here the "hash" needs a secret key that no
single party has: each bank holds one share, and any three of five must help with every lookup.

  requester              evaluators (3 of 5 banks)
  B = r * H(x)   ----->  Z_i = k_i * B, plus a proof that k_i is their committed share
  N = r^-1 * sum(L_i * Z_i) = k * H(x)          (Lagrange interpolation)
  token = SHA-512(x, N)

The evaluators see only B, a uniformly random point, so they learn nothing about x. Built on RFC
9497 (OPRF, ristretto255-SHA512) and RFC 9380 (hash to group). With a single key holder the output
is identical to the RFC, and the tests check that against the official vectors.

Point arithmetic is libsodium's constant-time code, called through `rbcl`. Scalars are Python
integers, which are not constant-time: fine for research, not for production.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field

import rbcl

L = 2**252 + 27742317777372353535851937790883648493     # order of the group
CONTEXT = b"OPRFV1-\x00-ristretto255-SHA512"

_mul = rbcl.crypto_scalarmult_ristretto255
_add = rbcl.crypto_core_ristretto255_add
_base = rbcl.crypto_scalarmult_ristretto255_base


def mul(k: int, point: bytes) -> bytes:
    if k % L == 0:
        raise ValueError("zero scalar")
    return _mul((k % L).to_bytes(32, "little"), point)


def base(k: int) -> bytes:
    return _base((k % L).to_bytes(32, "little"))


def random_scalar() -> int:
    return secrets.randbelow(L - 1) + 1


def expand_message(msg: bytes, dst: bytes) -> bytes:
    """expand_message_xmd with SHA-512 and 64 bytes of output (RFC 9380, section 5.3.1)."""
    dst_prime = dst + bytes([len(dst)])
    b0 = hashlib.sha512(bytes(128) + msg + (64).to_bytes(2, "big") + b"\0" + dst_prime).digest()
    return hashlib.sha512(b0 + b"\x01" + dst_prime).digest()


def hash_to_group(msg: bytes) -> bytes:
    return rbcl.crypto_core_ristretto255_from_hash(expand_message(msg, b"HashToGroup-" + CONTEXT))


def blind(msg: bytes, r: int | None = None) -> tuple[int, bytes]:
    r = r or random_scalar()
    return r, mul(r, hash_to_group(msg))


def finalize(msg: bytes, r: int, evaluated: bytes) -> bytes:
    n = mul(pow(r, -1, L), evaluated)
    return hashlib.sha512(len(msg).to_bytes(2, "big") + msg + len(n).to_bytes(2, "big") + n
                          + b"Finalize").digest()


# --- a shared key that nobody ever holds in full --------------------------------------------

@dataclass(frozen=True)
class KeyShare:
    index: int                          # 1..n
    secret: int = field(repr=False)     # keep it out of logs and tracebacks
    public: bytes                       # secret * G, known to all, so a wrong answer is provable


def _public_eval(commitments: list[bytes], x: int) -> bytes:
    total = commitments[0]
    for power, c in enumerate(commitments[1:], 1):
        total = _add(total, mul(pow(x, power, L), c))
    return total


def distributed_keygen(n: int, t: int) -> list[KeyShare]:
    """Joint Feldman key generation. Each party deals a random polynomial of degree t-1 and commits
    to it; each checks what it was dealt; the final key is the sum of everyone's secret.

    The parties run in one process here. Over a network the messages need private channels and a
    round for complaints.
    """
    if not 1 < t <= n:
        raise ValueError("need 1 < threshold <= parties")
    polys = [[random_scalar() for _ in range(t)] for _ in range(n)]
    commitments = [[base(c) for c in poly] for poly in polys]
    shares = []
    for j in range(1, n + 1):
        dealt = [sum(c * pow(j, e, L) for e, c in enumerate(poly)) % L for poly in polys]
        for value, commitment in zip(dealt, commitments):
            if base(value) != _public_eval(commitment, j):
                raise ValueError("a dealer sent a share that does not match its commitment")
        secret = sum(dealt) % L
        shares.append(KeyShare(j, secret, base(secret)))
    return shares


def lagrange(indices: list[int]) -> dict[int, int]:
    out = {}
    for i in indices:
        num = den = 1
        for j in indices:
            if j != i:
                num, den = num * j % L, den * (j - i) % L
        out[i] = num * pow(den, -1, L) % L
    return out


def combine(parts: dict[int, bytes], weights: dict[int, int] | None = None) -> bytes:
    total = None
    for i, weight in (weights or lagrange(list(parts))).items():
        term = mul(weight, parts[i])
        total = term if total is None else _add(total, term)
    return total


# --- proof that an evaluator used its committed share (batched Chaum-Pedersen) ---------------

def _challenge(*parts: bytes) -> int:
    h = hashlib.sha512(b"Amanat-DLEQ-v1")
    for p in parts:
        h.update(len(p).to_bytes(4, "big") + p)
    return int.from_bytes(h.digest(), "little") % L


def _composite(public: bytes, blinded: list[bytes], answers: list[bytes]) -> tuple[bytes, bytes]:
    """Fold a batch into one pair. The weights depend on every element, so none can be gamed."""
    seed = hashlib.sha512(public + b"".join(blinded) + b"".join(answers)).digest()
    m = z = None
    for i, (b, a) in enumerate(zip(blinded, answers)):
        w = int.from_bytes(hashlib.sha512(seed + i.to_bytes(4, "big")).digest(), "little") % L
        wb, wa = mul(w, b), mul(w, a)
        m, z = (wb, wa) if m is None else (_add(m, wb), _add(z, wa))
    return m, z


def evaluate(share: KeyShare, blinded: list[bytes]) -> tuple[list[bytes], tuple[int, int]]:
    answers = [mul(share.secret, b) for b in blinded]
    m, z = _composite(share.public, blinded, answers)
    r = random_scalar()
    c = _challenge(share.public, m, z, base(r), mul(r, m))
    return answers, (c, (r - c * share.secret) % L)


def verify(public: bytes, blinded: list[bytes], answers: list[bytes], proof: tuple[int, int]) -> bool:
    c, s = proof
    if len(blinded) != len(answers) or not blinded or c % L == 0 or s % L == 0:
        return False
    try:
        m, z = _composite(public, blinded, answers)
        t1, t2 = _add(base(s), mul(c, public)), _add(mul(s, m), mul(c, z))
    except (ValueError, RuntimeError, TypeError):       # not a valid group element
        return False
    return c == _challenge(public, m, z, t1, t2)
