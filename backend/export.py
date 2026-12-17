"""Export ``transaction_log`` for the research note, as CSV or JSON.

One record per command submitted to the ledger, committed or rejected,
oldest first, linked by ``trade_id``. Amounts are exact decimal strings,
never floats, and times are UTC in ISO 8601. Party ids are shortened to the
name before ``::`` (``BankA``), because the rest changes whenever the sandbox
restarts. Fee columns are estimates unless ``calibrated`` is true.

From the repository root, with ``DATABASE_URL`` set:

    python -m backend.export --out transaction_log.csv
    python -m backend.export --format json --trade-id trade-1
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
import sys
from typing import Any, Iterable, Optional, TextIO

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .db import Database, list_transaction_log
    from .db_models import TransactionLogEntry
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from db import Database, list_transaction_log
    from db_models import TransactionLogEntry


# The order of the export's columns. created_count and archived_count are
# derived from the template lists, as Dex's data spec asks; the rest are
# transaction_log columns with the same names.
COLUMNS = (
    "log_id", "recorded_at", "trade_id", "scenario", "step", "acting_party", "command_id",
    "outcome", "error_code", "update_id", "ledger_offset", "synchronizer_id",
    "created_count", "archived_count", "created_templates", "archived_templates", "stakeholders",
    "notional", "currency", "payload_bytes",
    "assumptions_version", "calibrated", "recipients", "est_message_bytes",
    "traffic_price_usd_per_mb", "cc_price_usd", "reward_ratio",
    "est_traffic_bytes", "est_billable_bytes", "est_fee_usd", "est_cc_burned", "est_cc_rewarded", "est_net_cc",
)


def short_name(party: str) -> str:
    return party.split("::", 1)[0]


def _plain(value: Any) -> Any:
    """Write a Decimal in plain digits (never 0E-10) and a time in UTC."""

    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


def export_record(entry: TransactionLogEntry) -> dict[str, Any]:
    """One row as JSON-ready values, in the order of ``COLUMNS``."""

    row = {name: _plain(value) for name, value in entry.model_dump().items()}
    row["acting_party"] = short_name(row["acting_party"])
    row["stakeholders"] = [short_name(party) for party in row["stakeholders"]]
    row["created_count"] = len(row["created_templates"])
    row["archived_count"] = len(row["archived_templates"])
    return {name: row[name] for name in COLUMNS}


def write_csv(records: Iterable[dict[str, Any]], out: TextIO) -> None:
    """Write CSV with a header row. Lists are joined with ``;`` and a missing value is left empty."""

    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for record in records:
        writer.writerow(
            ";".join(value) if isinstance(value, list) else ("" if value is None else value)
            for value in record.values()
        )


def write_json(records: Iterable[dict[str, Any]], out: TextIO) -> None:
    json.dump(list(records), out, indent=2)
    out.write("\n")


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Export transaction_log for the research note.")
    parser.add_argument("--format", choices=("csv", "json"), default="csv")
    parser.add_argument("--trade-id", help="export one trade only")
    parser.add_argument("--out", help="file to write; standard output if omitted")
    args = parser.parse_args(argv)

    try:
        database = Database.from_env()
    except RuntimeError as exc:
        parser.error(str(exc))
    try:
        with database.transaction() as conn:
            records = [export_record(entry) for entry in list_transaction_log(conn, args.trade_id)]
    finally:
        database.close()

    write = write_csv if args.format == "csv" else write_json
    with open(args.out, "w", newline="", encoding="utf-8") if args.out else nullcontext(sys.stdout) as out:
        write(records, out)


if __name__ == "__main__":
    main()
