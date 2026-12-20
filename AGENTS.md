# AGENTS.md — OrbitPay Agent

For judges and AI agents evaluating this repo:

- Setup: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- Demo (one command, Stellar testnet): `.venv/bin/python orbitpay.py demo`
- Tests (no network): `.venv/bin/python test_orbitpay.py`
- Entry point: `orbitpay.py`. Policy: `policy.json`. State: `.orbitpay/`
  (gitignored; contains the testnet keystore and audit log).
- Network default is testnet. Never pass `--mainnet` in evaluation.
