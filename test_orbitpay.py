"""Unit tests for the OrbitPay policy engine (no network needed).

Run: python -m pytest test_orbitpay.py -q   (or plain: python test_orbitpay.py)
"""
from decimal import Decimal

import orbitpay
from orbitpay import Policy, PolicyDenied, check_policy

DEST = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"


def expect_denied(policy, dest, amount, memo):
    try:
        check_policy(policy, dest, Decimal(amount), memo)
    except PolicyDenied:
        return
    raise AssertionError(f"expected denial for {amount} memo={memo!r}")


def test_inside_policy_passes():
    check_policy(Policy(), DEST, Decimal("1.5"), "invoice-1")


def test_per_tx_cap():
    expect_denied(Policy(), DEST, "100", "invoice-2")


def test_memo_required():
    expect_denied(Policy(), DEST, "1", "")


def test_memo_too_long():
    expect_denied(Policy(), DEST, "1", "x" * 29)


def test_allowlist():
    policy = Policy(allowlist=["GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBX"])
    expect_denied(policy, DEST, "1", "invoice-3")


def test_daily_cap(monkeypatch=None):
    orig = orbitpay.spent_last_24h
    orbitpay.spent_last_24h = lambda: Decimal("19.5")
    try:
        expect_denied(Policy(), DEST, "1", "invoice-4")
    finally:
        orbitpay.spent_last_24h = orig


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("All policy tests passed.")
