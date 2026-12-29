# Amanat

**Banks warn each other about mule accounts without revealing their customers.**

Scammers move stolen money through "mule" accounts at several banks and wallets. Each bank sees one
piece of the trail. Amanat lets banks share warnings privately, checks a receiver before a payment,
and follows stolen money across banks after a complaint.

> Research prototype. All banks, people and payments are simulated. Do not use it with real data.

## Results

Six simulated worlds of about 9,000 accounts each, tested on mule networks the detector had never seen:

| Setup | Mule accounts caught | Innocent accounts wrongly flagged (of ~7,270) |
|---|---|---|
| Each bank alone | 86.0% | 38 |
| **Banks warning each other** | **93.0%** | **37** |
| All data pooled (comparison only) | 96.8% | 48 |

- **Privacy costs no accuracy.** A test checks that private matching gives the same detections as comparing raw data.
- **Fast reports matter.** One hour after a theft, 76% of the money could still be frozen by tracing it across banks, against 42% in the first account alone. After 24 hours: 10% and 5% (one world).
- **A dishonest bank does limited damage.** One bank falsely reported 1,200 innocent accounts across the six worlds. Other banks flagged 5 of them, but total wrong flags rose from 37 to 56 per world.
- **It did not help on outside data.** On Santander's `gen_fraud_graph`, banks alone caught 11.3% and cooperating banks 9.2% (pooled: 20.8%). That data has no banks, devices or realistic timing. The gain above depends on patterns I built into my own simulator.

## Run it

**Windows:** double-click `start-amanat.bat`. It sets up Python 3.12 and the packages, then opens the dashboard.

**Any system** (Python 3.10 or newer):

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
amanat demo                        # http://127.0.0.1:8000
pytest
amanat benchmark --seeds 11 21     # a minute or more per seed
```

`data/flags.json` holds saved detections, so the demo starts quickly. Delete it to rerun detection
through the private network, which takes a few minutes. `docs/demo.html` is the dashboard as one file.

## How it works

```
 Bank (own customers only)              Key holders: any 3 of 5 banks
   local model -> risky accounts
   blind identifier  ------------------>  multiply by key share + proof
   unblind, get token  <----------------
        |
        v
   Shared warning list: token, risk, bank      (cannot turn a token back into a person)
        |
        v
   Other banks ask about their payment partners -> new model features -> repeat 3 times
```

| File | What it does |
|---|---|
| `crypto.py` | Threshold OPRF on ristretto255, distributed key generation, proofs of correct answers |
| `registry.py` | Shared warning list, quotas, private lookups |
| `detect.py` | Features, per-bank models, and the alone / network / pooled comparison |
| `trace.py` | Following stolen money bank by bank |
| `sim.py` | Banks, customers, mule rings and innocent look-alikes |

### Why not share hashed CNICs?

A CNIC has 13 digits, so anyone holding a hash can try every possibility. Amanat's tokens need a
secret key that no one holds: five banks each keep one share, and three must help with each lookup.
Quotas stop a member from guessing in bulk. The construction follows RFC 9497, and the tests check
it against the official vectors.

### Why a fair comparison matters

All three setups use the same features, model and training labels. Thresholds are set on training
data, at 0.5% of innocent customers. Mule rings in the test month are new. Innocent look-alikes
include committee (kameti) organisers, car and property dealers, freelancers and shops.

## Threat model

| Party | Learns | Does not learn |
|---|---|---|
| Key holders | How many lookups each bank makes | Which accounts or people |
| Warning list | Tokens, risk levels, which bank warned, which 1/4096 slice was requested | Identities or payments |
| Asking bank | How many other banks flagged one identifier | Other banks' customers |

**Not protected against:**
- three or more banks working together, who could rebuild the key
- a warning list that compares request times with other information
- a member that slowly guesses identifiers within its quota

## Limits

- I designed both the fraud and the detector, so the results are likely optimistic.
- Models train on complete labels. Real banks confirm only some mule accounts.
- The banks and key holders run in one process. Real use needs separate servers, authenticated channels and an audited cryptographic library.
- Tracing assumes stolen money leaves an account first, so it can overstate the trail.
- Warnings affect real people. They should trigger human review and an appeal route, never an automatic block.
- Real use would need bank partners, legal review and probably State Bank of Pakistan approval.

## Next steps

1. Run each bank as its own service with mutual TLS.
2. Train with partial and delayed labels.
3. Ask fraud analysts which patterns the simulator is missing.

## Credits

Test vectors: CFRG's `draft-irtf-cfrg-voprf`. Outside data generator: Santander `gen_fraud_graph` (Apache-2.0).
