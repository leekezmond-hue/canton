"""Estimated Global Synchronizer traffic fee for one ledger command.

The sandbox charges no fees, so every figure here is an estimate from the
parameters and rules in ``docs/fee-assumptions.md``, never a measurement. The
defaults below must match that page; change both together and give the page
a new version date.

``fee_columns`` returns the fee inputs and outputs under the names of their
``transaction_log`` columns, so each row records the assumptions behind its
estimate and can be recomputed with other values later.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Any

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .db_models import LedgerStep
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from db_models import LedgerStep


BYTES_PER_MB = Decimal(1_000_000)
COLUMN_PLACES = Decimal("1E-10")  # the NUMERIC(28,10) columns keep 10 decimal places

# Participants that receive each step's message, assuming each party runs on
# its own participant. See "Recipients per step" in docs/fee-assumptions.md.
RECIPIENTS = {"SETUP": 2, "PROPOSE": 3, "APPROVE": 4, "REJECT": 3, "WITHDRAW": 3}


@dataclass(frozen=True)
class FeeAssumptions:
    version: str = "2026-12-11"
    est_message_bytes: int = 20_000  # the base case; the low and high cases are 5,000 and 50,000
    surcharge_per_recipient: Decimal = Decimal("0.0004")  # readVsWriteScalingFactor of 4 basis points
    traffic_price_usd_per_mb: Decimal = Decimal("60")
    cc_price_usd: Decimal = Decimal("0.068514")
    reward_ratio: Decimal = Decimal("0")  # not a featured app
    calibrated: bool = False


CURRENT = FeeAssumptions()


def fee_columns(step: LedgerStep, *, committed: bool, assumptions: FeeAssumptions = CURRENT) -> dict[str, Any]:
    """Return the fee columns of the ``transaction_log`` row for one command.

    A rejected command is assumed to fail before anything reaches the
    sequencer (rule 3), so it records a message of 0 bytes and every output
    is 0. The free base rate is treated as used up (rule 2), so all traffic is
    billable.
    """

    recipients = RECIPIENTS[step]
    message_bytes = assumptions.est_message_bytes if committed else 0
    # The column holds whole bytes. The 5, 20 and 50 KB cases divide exactly.
    traffic_bytes = int(
        (message_bytes * (1 + recipients * assumptions.surcharge_per_recipient)).to_integral_value(ROUND_DOWN)
    )
    billable_bytes = traffic_bytes
    fee_usd = (billable_bytes / BYTES_PER_MB * assumptions.traffic_price_usd_per_mb).quantize(COLUMN_PLACES)
    cc_burned = (fee_usd / assumptions.cc_price_usd).quantize(COLUMN_PLACES)
    return {
        "assumptions_version": assumptions.version,
        "recipients": recipients,
        "est_message_bytes": message_bytes,
        "traffic_price_usd_per_mb": assumptions.traffic_price_usd_per_mb,
        "cc_price_usd": assumptions.cc_price_usd,
        "reward_ratio": assumptions.reward_ratio,
        "calibrated": assumptions.calibrated,
        "est_traffic_bytes": traffic_bytes,
        "est_billable_bytes": billable_bytes,
        "est_fee_usd": fee_usd,
        "est_cc_burned": cc_burned,
        "est_cc_rewarded": (cc_burned * assumptions.reward_ratio).quantize(COLUMN_PLACES),
    }
