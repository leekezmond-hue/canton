#!/usr/bin/env python3
"""Generate local bearer credentials without changing Canton ledger state.

The script reads the party IDs written by ``scripts/setup_canton.sh`` and
writes only token hashes, party IDs and expiry timestamps to an external file.
The plaintext tokens are printed once for the local operator and are never
stored in the repository.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import os
import tempfile


REPO_ROOT = Path(__file__).resolve().parents[1]


def outside_repository(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise SystemExit("Refusing to write credentials inside the repository.")
    return resolved


def load_parties(path: Path) -> dict[str, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read Canton state file: {path}") from exc
    parties = payload.get("parties") if isinstance(payload, dict) else None
    if not isinstance(parties, dict):
        raise SystemExit("Canton state file has no party mapping. Run setup_canton.sh first.")
    result = {alias: parties.get(alias) for alias in ("BankA", "BankB")}
    if any(not isinstance(value, str) or "::" not in value for value in result.values()):
        raise SystemExit("Canton state file must contain full BankA and BankB party IDs.")
    if len(set(result.values())) != 2:
        raise SystemExit("BankA and BankB must have different Canton party IDs.")
    return result  # type: ignore[return-value]


def write_credentials(path: Path, payload: dict[str, object], force: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        raise SystemExit(f"Credentials file already exists: {path}; use --force to rotate it.")
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = handle.name
            os.chmod(temporary, 0o600)
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if temporary and Path(temporary).exists():
            Path(temporary).unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-file",
        default=os.getenv("CANTON_STATE_FILE", str(Path(tempfile.gettempdir()) / "canton-settlement-parties.json")),
        type=Path,
    )
    parser.add_argument(
        "--output",
        default=os.getenv("CANTON_CREDENTIALS_FILE", str(Path(tempfile.gettempdir()) / "canton-settlement-credentials.json")),
        type=Path,
    )
    parser.add_argument("--ttl-seconds", type=int, default=int(os.getenv("CANTON_AUTH_TOKEN_TTL_SECONDS", "86400")))
    parser.add_argument("--force", action="store_true", help="rotate an existing credentials file")
    args = parser.parse_args()
    if args.ttl_seconds <= 0:
        raise SystemExit("--ttl-seconds must be positive.")

    parties = load_parties(args.state_file)
    output = outside_repository(args.output)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=args.ttl_seconds)).isoformat().replace("+00:00", "Z")
    tokens: dict[str, str] = {}
    entries = []
    for alias in ("BankA", "BankB"):
        token = secrets.token_urlsafe(32)
        tokens[alias] = token
        entries.append({
            "party": alias,
            "partyId": parties[alias],
            "tokenHash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "expiresAt": expires_at,
        })
    write_credentials(output, {"version": 1, "credentials": entries}, args.force)

    print(f"Credentials file: {output}")
    print(f"Expires at: {expires_at}")
    for alias in ("BankA", "BankB"):
        print(f"{alias}_TOKEN={tokens[alias]}")


if __name__ == "__main__":
    main()
