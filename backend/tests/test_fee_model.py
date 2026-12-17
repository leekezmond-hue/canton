"""The fee model against the worked example in docs/fee-assumptions.md."""

from dataclasses import replace
from decimal import Decimal

import pytest

from backend.fee_model import CURRENT, RECIPIENTS, fee_columns


CENT = Decimal("0.01")


def settlement(assumptions=CURRENT, second_step="APPROVE"):
    """PROPOSE plus a second step, both committed: bytes, USD fee and net CC."""

    rows = [fee_columns(step, committed=True, assumptions=assumptions) for step in ("PROPOSE", second_step)]
    net_cc = sum(row["est_cc_burned"] - row["est_cc_rewarded"] for row in rows)
    return (
        sum(row["est_traffic_bytes"] for row in rows),
        sum(row["est_fee_usd"] for row in rows).quantize(CENT),
        net_cc.quantize(CENT),
    )


def test_one_approve_in_the_base_case():
    row = fee_columns("APPROVE", committed=True)
    assert row["recipients"] == 4
    assert row["est_message_bytes"] == 20_000
    assert row["est_traffic_bytes"] == row["est_billable_bytes"] == 20_032
    assert row["est_fee_usd"] == Decimal("1.20192")
    assert row["est_cc_burned"] == Decimal("17.5426920046")
    assert row["est_cc_rewarded"] == 0


@pytest.mark.parametrize(
    "message_bytes, expected",
    [
        (5_000, (10_014, Decimal("0.60"), Decimal("8.77"))),
        (20_000, (40_056, Decimal("2.40"), Decimal("35.08"))),
        (50_000, (100_140, Decimal("6.01"), Decimal("87.70"))),
    ],
    ids=["low", "base", "high"],
)
def test_one_settlement_matches_the_worked_example(message_bytes, expected):
    assert settlement(replace(CURRENT, est_message_bytes=message_bytes)) == expected


def test_a_featured_app_gets_three_quarters_back():
    _, _, net_cc = settlement(replace(CURRENT, reward_ratio=Decimal("0.75")))
    assert net_cc == Decimal("8.77")


def test_a_rejected_trade_costs_almost_the_same_as_a_settled_one():
    traffic_bytes, _, _ = settlement(second_step="REJECT")
    assert traffic_bytes == 40_048


def test_a_rejected_command_is_free_but_keeps_its_inputs():
    row = fee_columns("APPROVE", committed=False)
    assert row["recipients"] == 4
    assert row["est_message_bytes"] == 0
    assert row["est_traffic_bytes"] == row["est_billable_bytes"] == 0
    assert row["est_fee_usd"] == row["est_cc_burned"] == row["est_cc_rewarded"] == 0
    assert row["assumptions_version"] == "2026-12-11"
    assert row["calibrated"] is False


def test_every_ledger_step_has_a_recipient_count():
    assert set(RECIPIENTS) == {"SETUP", "PROPOSE", "APPROVE", "REJECT", "WITHDRAW"}


def test_traffic_is_rounded_down_to_whole_bytes():
    row = fee_columns("PROPOSE", committed=True, assumptions=replace(CURRENT, est_message_bytes=5_001))
    assert row["est_traffic_bytes"] == 5_007  # 5,001 x 1.0012 = 5,007.0012
