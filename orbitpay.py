#!/usr/bin/env python3
"""OrbitPay Agent — policy-guarded payments for AI agents on Stellar.

An AI agent should never hold an unbounded wallet. OrbitPay sits between
the agent and its Stellar account and enforces a spending policy on every
payment request before anything is signed:

  * per-transaction cap
  * rolling 24h daily cap
  * destination allowlist (optional)
  * mandatory memo (so every payment is auditable)
  * append-only JSONL audit log of every decision, approved or denied

Default network is Stellar TESTNET. Mainnet requires an explicit
--mainnet flag plus ORBITPAY_ALLOW_MAINNET=1 in the environment, so an
agent cannot wander onto real funds by accident.

Usage:
  python orbitpay.py demo          # end-to-end testnet demo, one command
  python orbitpay.py wallet        # show/create the agent wallet (testnet)
  python orbitpay.py balance
  python orbitpay.py pay <dest> <amount_xlm> <memo>
  python orbitpay.py audit         # print the audit log
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from stellar_sdk import Asset, Keypair, Network, Server, TransactionBuilder
from stellar_sdk.exceptions import NotFoundError

HERE = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("ORBITPAY_HOME", HERE / ".orbitpay"))
KEYSTORE = STATE_DIR / "keystore.json"
AUDIT_LOG = STATE_DIR / "audit.jsonl"
POLICY_FILE = HERE / "policy.json"

TESTNET_HORIZON = "https://horizon-testnet.stellar.org"
MAINNET_HORIZON = "https://horizon.stellar.org"
FRIENDBOT = "https://friendbot.stellar.org"


# ---------------------------------------------------------------- policy
@dataclass
class Policy:
    per_tx_cap_xlm: Decimal = Decimal("5")
    daily_cap_xlm: Decimal = Decimal("20")
    allowlist: list[str] = field(default_factory=list)  # empty = any dest
    require_memo: bool = True
    max_memo_len: int = 28  # Stellar text memo limit

    @classmethod
    def load(cls) -> "Policy":
        if POLICY_FILE.exists():
            raw = json.loads(POLICY_FILE.read_text())
            return cls(
                per_tx_cap_xlm=Decimal(str(raw.get("per_tx_cap_xlm", "5"))),
                daily_cap_xlm=Decimal(str(raw.get("daily_cap_xlm", "20"))),
                allowlist=list(raw.get("allowlist", [])),
                require_memo=bool(raw.get("require_memo", True)),
            )
        return cls()


class PolicyDenied(Exception):
    pass


def audit(event: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    event = {"ts": int(time.time()), **event}
    with AUDIT_LOG.open("a") as fh:
        fh.write(json.dumps(event) + "\n")


def spent_last_24h() -> Decimal:
    if not AUDIT_LOG.exists():
        return Decimal("0")
    cutoff = int(time.time()) - 86400
    total = Decimal("0")
    for line in AUDIT_LOG.read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("decision") == "approved" and e.get("ts", 0) >= cutoff:
            total += Decimal(str(e.get("amount_xlm", "0")))
    return total


def check_policy(policy: Policy, dest: str, amount: Decimal, memo: str) -> None:
    """Raise PolicyDenied with a human reason, or return None if allowed."""
    if amount <= 0:
        raise PolicyDenied("amount must be positive")
    if amount > policy.per_tx_cap_xlm:
        raise PolicyDenied(
            f"amount {amount} XLM exceeds per-transaction cap "
            f"{policy.per_tx_cap_xlm} XLM")
    if policy.allowlist and dest not in policy.allowlist:
        raise PolicyDenied("destination is not on the allowlist")
    if policy.require_memo and not memo.strip():
        raise PolicyDenied("a memo is required for every agent payment")
    if len(memo.encode()) > policy.max_memo_len:
        raise PolicyDenied(f"memo exceeds {policy.max_memo_len} bytes")
    spent = spent_last_24h()
    if spent + amount > policy.daily_cap_xlm:
        raise PolicyDenied(
            f"daily cap reached: {spent} XLM spent in last 24h, "
            f"cap is {policy.daily_cap_xlm} XLM")


# ---------------------------------------------------------------- wallet
def load_or_create_wallet() -> Keypair:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if KEYSTORE.exists():
        secret = json.loads(KEYSTORE.read_text())["secret"]
        return Keypair.from_secret(secret)
    kp = Keypair.random()
    KEYSTORE.write_text(json.dumps({"secret": kp.secret, "public": kp.public_key}))
    KEYSTORE.chmod(0o600)
    return kp


def fund_testnet(public_key: str) -> None:
    url = f"{FRIENDBOT}?addr={public_key}"
    req = urllib.request.Request(url, headers={"User-Agent": "orbitpay-agent/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def get_balance(server: Server, public_key: str) -> Decimal | None:
    try:
        acct = server.accounts().account_id(public_key).call()
    except NotFoundError:
        return None
    for bal in acct["balances"]:
        if bal["asset_type"] == "native":
            return Decimal(bal["balance"])
    return Decimal("0")


# ---------------------------------------------------------------- payment
def pay(server: Server, passphrase: str, kp: Keypair, policy: Policy,
        dest: str, amount: Decimal, memo: str) -> str:
    """Policy-check, sign and submit one payment. Returns the tx hash."""
    try:
        check_policy(policy, dest, amount, memo)
    except PolicyDenied as exc:
        audit({"decision": "denied", "dest": dest,
               "amount_xlm": str(amount), "memo": memo, "reason": str(exc)})
        raise
    resp = None
    last_exc: Exception | None = None
    for _attempt in range(3):  # rebuild each time so the sequence is fresh
        source = server.load_account(kp.public_key)
        tx = (
            TransactionBuilder(source, passphrase, base_fee=100)
            .add_text_memo(memo)
            .append_payment_op(dest, Asset.native(), str(amount))
            .set_timeout(60)
            .build()
        )
        tx.sign(kp)
        try:
            resp = server.submit_transaction(tx)
            break
        except Exception as exc:  # transient network/proxy failure
            last_exc = exc
            time.sleep(2)
    if resp is None:
        raise RuntimeError(f"submit failed after retries: {last_exc}")
    audit({"decision": "approved", "dest": dest, "amount_xlm": str(amount),
           "memo": memo, "tx_hash": resp["hash"]})
    return resp["hash"]


def network_for(args) -> tuple[Server, str, str]:
    if getattr(args, "mainnet", False):
        if os.environ.get("ORBITPAY_ALLOW_MAINNET") != "1":
            sys.exit("Refusing mainnet: set ORBITPAY_ALLOW_MAINNET=1 explicitly.")
        return Server(MAINNET_HORIZON), Network.PUBLIC_NETWORK_PASSPHRASE, "mainnet"
    return Server(TESTNET_HORIZON), Network.TESTNET_NETWORK_PASSPHRASE, "testnet"


# ---------------------------------------------------------------- commands
def cmd_wallet(args) -> None:
    kp = load_or_create_wallet()
    print(f"Agent wallet (public): {kp.public_key}")
    print(f"Keystore: {KEYSTORE} (mode 600, secret never printed)")


def cmd_balance(args) -> None:
    server, _, net = network_for(args)
    kp = load_or_create_wallet()
    bal = get_balance(server, kp.public_key)
    print(f"{net} balance of {kp.public_key}: "
          f"{'account not funded yet' if bal is None else str(bal) + ' XLM'}")


def cmd_pay(args) -> None:
    server, passphrase, net = network_for(args)
    kp = load_or_create_wallet()
    try:
        tx_hash = pay(server, passphrase, kp, Policy.load(),
                      args.dest, Decimal(args.amount), args.memo)
    except PolicyDenied as exc:
        sys.exit(f"DENIED by policy: {exc}")
    print(f"Paid {args.amount} XLM on {net}. Tx: {tx_hash}")


def cmd_audit(args) -> None:
    if AUDIT_LOG.exists():
        print(AUDIT_LOG.read_text(), end="")
    else:
        print("(audit log empty)")


def cmd_demo(args) -> None:
    """One-command end-to-end demo on testnet."""
    server, passphrase, _ = network_for(args)
    policy = Policy.load()
    agent = load_or_create_wallet()
    print(f"1. Agent wallet: {agent.public_key}")
    if get_balance(server, agent.public_key) is None:
        print("   Funding from Friendbot (testnet)...")
        fund_testnet(agent.public_key)
    print(f"   Balance: {get_balance(server, agent.public_key)} XLM")

    merchant = Keypair.random()
    fund_testnet(merchant.public_key)
    print(f"2. Merchant wallet: {merchant.public_key} (funded)")

    print("3. Agent requests a payment inside policy: 1.5 XLM, memo set")
    tx_hash = pay(server, passphrase, agent, policy,
                  merchant.public_key, Decimal("1.5"), "invoice-001-api-credits")
    print(f"   APPROVED. Tx hash: {tx_hash}")
    print(f"   Verify: https://stellar.expert/explorer/testnet/tx/{tx_hash}")

    print("4. Agent tries to overspend: 100 XLM in one payment")
    try:
        pay(server, passphrase, agent, policy,
            merchant.public_key, Decimal("100"), "invoice-002")
        print("   ERROR: policy failed to block this")
    except PolicyDenied as exc:
        print(f"   DENIED by policy: {exc}")

    print("5. Agent tries a payment with no memo")
    try:
        pay(server, passphrase, agent, policy,
            merchant.public_key, Decimal("1"), "")
        print("   ERROR: policy failed to block this")
    except PolicyDenied as exc:
        print(f"   DENIED by policy: {exc}")

    print(f"6. Merchant balance now: {get_balance(server, merchant.public_key)} XLM")
    print("7. Audit log (every decision recorded):")
    cmd_audit(args)
    print("Demo complete. All on Stellar testnet; no real funds involved.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mainnet", action="store_true",
                        help="use mainnet (requires ORBITPAY_ALLOW_MAINNET=1)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo").set_defaults(fn=cmd_demo)
    sub.add_parser("wallet").set_defaults(fn=cmd_wallet)
    sub.add_parser("balance").set_defaults(fn=cmd_balance)
    p = sub.add_parser("pay")
    p.add_argument("dest")
    p.add_argument("amount")
    p.add_argument("memo")
    p.set_defaults(fn=cmd_pay)
    sub.add_parser("audit").set_defaults(fn=cmd_audit)
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
