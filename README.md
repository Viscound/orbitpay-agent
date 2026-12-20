# OrbitPay Agent

**Policy-guarded Stellar payments for AI agents.**

AI agents are getting wallets — x402 and agent payments went live on
Stellar in 2026. But an agent with an unbounded wallet is one bad prompt
away from draining it. OrbitPay sits between the agent and its Stellar
account and enforces a spending policy on *every* payment request before
anything is signed:

- **Per-transaction cap** — no single payment above the limit
- **Rolling 24h daily cap** — computed from the audit log
- **Destination allowlist** — optional; empty means any destination
- **Mandatory memo** — every payment carries an auditable reason
- **Append-only audit log** — every decision, approved *and* denied,
  recorded as JSONL with the transaction hash

Testnet is the default. Mainnet requires both an explicit `--mainnet`
flag **and** `ORBITPAY_ALLOW_MAINNET=1`, so an agent cannot wander onto
real funds by accident.

## Who it is for

Anyone running an AI agent that pays for API credits, data, compute or
services on Stellar — and wants hard spending limits plus a paper trail
instead of trusting the model with the keys.

## How to run

Requires Python 3.10+.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python orbitpay.py demo
```

The demo is one command, end to end on **Stellar testnet**: it creates
(or reuses) the agent wallet, funds it from Friendbot, creates a merchant
wallet, pays 1.5 XLM inside policy, then shows two policy denials
(overspend and missing memo) and prints the audit log.

Other commands:

```bash
.venv/bin/python orbitpay.py wallet     # show agent wallet public key
.venv/bin/python orbitpay.py balance    # testnet balance
.venv/bin/python orbitpay.py pay <dest> <amount_xlm> <memo>
.venv/bin/python orbitpay.py audit      # print the audit log
.venv/bin/python test_orbitpay.py       # policy unit tests, no network
```

Policy lives in `policy.json`:

```json
{"per_tx_cap_xlm": "5", "daily_cap_xlm": "20", "allowlist": [], "require_memo": true}
```

State (keystore + audit log) lives in `.orbitpay/` by default, or
`$ORBITPAY_HOME`. The keystore is written mode `600` and the secret key
is never printed.

## Proof it runs (testnet)

- Agent wallet: `GDINAVEDT2LJ4GUZY3X5EEAXDSUKEKC7LJOMZCKMND5UGLZSPYOB4GYA`
- Approved payment tx:
  [`26c12d44a9b31a84266cead7c6c3ea3de7680ed17a7199f097b9b97a748c018e`](https://stellar.expert/explorer/testnet/tx/26c12d44a9b31a84266cead7c6c3ea3de7680ed17a7199f097b9b97a748c018e)
  — 1.5 XLM with memo `invoice-001-api-credits`, merchant balance went
  10000 → 10001.5 XLM.

## Honest status

Working: policy engine (caps, allowlist, memo, daily window), testnet
wallet creation + Friendbot funding, real signed payments via Horizon,
audit log, unit tests, one-command demo.

Not yet: Soroban smart-account delegation (the policy currently runs
client-side before signing; moving enforcement on-chain with delegated
auth is the next step), stablecoin assets (XLM only for now), and a
hosted dashboard. Mainnet is code-complete but deliberately gated and
untested with real funds.

## License

MIT.
