"""Re-seal every stored credential with the current key.

    cd api && .venv/bin/python -m platform_api.rotate_keys            # re-seal what needs it
    cd api && .venv/bin/python -m platform_api.rotate_keys --check    # only count, change nothing

Run after adding a new local key (ENC_KEYS, newest first) or switching to AWS KMS (KMS_KEY_ID). Each value is opened
with whichever key sealed it and sealed again with the current one, one row at a time; nothing is written in clear
text. Once it reports nothing left to re-seal, old local keys can be removed from ENC_KEYS.
"""
from __future__ import annotations

import argparse
import sys

from platform_api.config import get_settings
from platform_api.db import JiraCredential, KaptureCredential, SessionLocal, audit, init_db
from platform_api.security import Vault, VaultError

SEALED_COLUMNS = ((JiraCredential, "token_enc"), (KaptureCredential, "password_enc"))


def rotate(db, vault: Vault, dry_run: bool = False) -> dict[str, int]:
    counts = {"checked": 0, "resealed": 0, "failed": 0}
    for model, column in SEALED_COLUMNS:
        for row in db.query(model).all():
            counts["checked"] += 1
            value = getattr(row, column)
            if not vault.needs_reseal(value):
                continue
            try:
                plain = vault.open(value)
            except VaultError:
                counts["failed"] += 1
                continue
            if not dry_run:
                setattr(row, column, vault.seal(plain))
            counts["resealed"] += 1
    if not dry_run:
        audit(db, "keys_rotated", outcome="ok", scheme=vault.current_scheme, checked=counts["checked"],
              resealed=counts["resealed"], failed=counts["failed"])
        db.commit()
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="count values that need re-sealing; change nothing")
    args = ap.parse_args()
    s = get_settings()
    s.validate()
    init_db(s.database_url, migrate=False)
    vault = Vault.from_settings(s)
    with SessionLocal() as db:
        counts = rotate(db, vault, dry_run=args.check)
    verb = "would re-seal" if args.check else "re-sealed"
    print(f"{counts['checked']} stored values checked, {verb} {counts['resealed']}, {counts['failed']} could not be "
          f"opened (their key is missing). Current key: {vault.current_scheme}.")
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
