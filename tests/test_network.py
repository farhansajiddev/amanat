import pytest

from amanat import detect, registry, sim
from amanat.registry import create_network, normalise

BANKS = list(sim.BANKS)
CNIC = ("cnic", "00000-1234567-8")


def test_formats_agree():
    assert normalise("phone", "+92 300 1234567") == normalise("phone", "0300-1234567")
    assert normalise("cnic", "00000-1234567-8") == "0000012345678"
    with pytest.raises(ValueError):
        normalise("cnic", "123")


def test_warning_reaches_other_banks_only():
    _, m, _ = create_network(BANKS)
    m["MRG"].warn("2026-12", {CNIC: (3, "model")})
    assert m["TEZ"].ask("2026-12", [("cnic", "0000012345678")])[("cnic", "0000012345678")].banks == 1
    assert m["MRG"].ask("2026-12", [CNIC]) == {}            # its own flag is not corroboration
    assert m["TEZ"].ask("2027-01", [CNIC]) == {}            # warnings do not follow people for ever


def test_cleared_customer_disappears_and_others_cannot_clear_them():
    _, m, _ = create_network(BANKS)
    m["MRG"].warn("e", {CNIC: (2, "model")})
    m["KNR"].clear("e", [CNIC])
    assert m["TEZ"].ask("e", [CNIC])
    m["MRG"].clear("e", [CNIC])
    assert not m["TEZ"].ask("e", [CNIC])


def test_registry_never_sees_identifiers():
    reg, m, _ = create_network(BANKS)
    m["MRG"].warn("e", {CNIC: (3, "model"), ("phone", "03001234567"): (1, "model")})
    m["TEZ"].ask("e", [CNIC])
    stored = "\n".join(reg.db.iterdump()) + repr(reg.log)
    assert "1234567" not in stored
    assert all(len(prefix) == registry.PREFIX for *_, prefix in reg.log)


def test_quota_stops_guessing_every_cnic():
    _, m, _ = create_network(BANKS, quota=100)
    with pytest.raises(registry.QuotaExceeded):
        m["TEZ"].ask("e", [("cnic", f"{n:013d}") for n in range(101)])


def test_survives_two_offline_banks_but_not_three():
    _, m, evaluators = create_network(BANKS)

    def offline(*_):
        raise ConnectionError
    evaluators[0].evaluate = evaluators[1].evaluate = offline
    m["MRG"].warn("e", {CNIC: (3, "model")})
    assert m["TEZ"].ask("e", [CNIC])
    evaluators[2].evaluate = offline
    with pytest.raises(RuntimeError):
        m["KNR"].ask("e", [CNIC])


def test_a_lying_key_holder_is_skipped():
    _, m, evaluators = create_network(BANKS)
    honest = evaluators[0].evaluate

    def lying(*args):
        answers, proof = honest(*args)
        return answers[::-1][:-1] + [answers[0]] if len(answers) > 1 else [b"\x02" + answers[0][1:]], proof
    evaluators[0].evaluate = lying
    m["MRG"].warn("e", {CNIC: (3, "model")})
    evaluators[0].evaluate = honest
    assert m["TEZ"].ask("e", [CNIC])


def test_private_matching_gives_the_same_detections_as_direct_comparison():
    world = sim.build(seed=3, people=900, rings=10)
    _, members, _ = create_network(BANKS)
    private = detect.run(world, members, scopes=("network",))
    direct = detect.run(world, scopes=("network",))
    assert private["results"] == direct["results"]
