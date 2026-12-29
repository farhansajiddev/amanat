import json
from pathlib import Path

import pytest

from amanat import crypto as c

VECTORS = json.loads((Path(__file__).parent / "data/rfc9497_ristretto255.json").read_text())


@pytest.mark.parametrize("v", VECTORS["vectors"])
def test_matches_rfc_9497(v):
    key = int.from_bytes(bytes.fromhex(VECTORS["skSm"]), "little")
    msg, r = bytes.fromhex(v["Input"]), int.from_bytes(bytes.fromhex(v["Blind"]), "little")
    _, blinded = c.blind(msg, r)
    assert blinded.hex() == v["BlindedElement"]
    evaluated = c.mul(key, blinded)
    assert evaluated.hex() == v["EvaluationElement"]
    assert c.finalize(msg, r, evaluated).hex() == v["Output"]


def token(shares, use, msg=b"cnic|1"):
    r, b = c.blind(msg)
    return c.finalize(msg, r, c.combine({i: c.evaluate(shares[i - 1], [b])[0][0] for i in use}))


def test_any_three_shares_agree_and_two_do_not():
    shares = c.distributed_keygen(5, 3)
    assert token(shares, [1, 2, 3]) == token(shares, [5, 2, 4]) == token(shares, [1, 3, 4, 5])
    assert token(shares, [1, 2]) != token(shares, [1, 2, 3])


def test_wrong_answers_are_caught():
    shares = c.distributed_keygen(3, 2)
    blinded = [c.blind(m)[1] for m in (b"a", b"b", b"c")]
    answers, proof = c.evaluate(shares[0], blinded)
    public = shares[0].public
    assert c.verify(public, blinded, answers, proof)
    assert not c.verify(public, blinded, [answers[0], c.mul(5, answers[1]), answers[2]], proof)
    assert not c.verify(public, blinded, [answers[1], answers[0], answers[2]], proof)
    assert not c.verify(public, blinded, [b"\xff" * 32] * 3, proof)
    assert not c.verify(shares[1].public, blinded, answers, proof)


def test_same_question_looks_different_every_time():
    assert c.blind(b"same")[1] != c.blind(b"same")[1]


def test_secret_share_is_not_printed():
    share = c.distributed_keygen(3, 2)[0]
    assert str(share.secret) not in repr(share)
