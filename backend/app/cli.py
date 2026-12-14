"""Administrative commands.

    python -m app.cli create-admin --org "Acme" --email admin@example.com
        (password read from the ADMIN_PASSWORD environment variable or prompted)
    python -m app.cli create-demo-users
        (creates a demo organisation with admin/reviewer/uploader accounts; passwords
         come from DEMO_PASSWORD or are generated and printed once)
    python -m app.cli generate-samples ./samples
    python -m app.cli purge-documents --older-than-days 365          (dry run: only counts)
    python -m app.cli purge-documents --older-than-days 365 --yes    (permanently deletes)
"""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import string
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Organization, Role, Source, User
from app.security import hash_password, validate_password_strength
from app.services import audit


def _gen_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        p = "".join(secrets.choice(alphabet) for _ in range(16))
        try:
            validate_password_strength(p)
            return p
        except ValueError:
            continue


def _get_or_create_org(db, name: str) -> Organization:  # type: ignore[no-untyped-def]
    org = db.scalar(select(Organization).where(Organization.name == name))
    if org is None:
        org = Organization(name=name)
        db.add(org)
        db.flush()
    return org


def create_user(org_name: str, email: str, password: str, role: Role, full_name: str = "") -> bool:
    validate_password_strength(password)
    with get_sessionmaker()() as db:
        org = _get_or_create_org(db, org_name)
        if db.scalar(select(User).where(User.email == email.lower())):
            print(f"User {email} already exists; skipped")
            return False
        user = User(org_id=org.id, email=email.lower(), full_name=full_name, role=role,
                    password_hash=hash_password(password))
        db.add(user)
        db.flush()
        audit.record(db, org_id=org.id, action="user_created", entity_type="user", entity_id=user.id,
                     actor_type=Source.SYSTEM, details={"role": role.value, "via": "cli"})
        db.commit()
    print(f"Created {role.value} {email} in organisation '{org_name}'")
    return True


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--org", required=True)
    a.add_argument("--email", required=True)
    a.add_argument("--name", default="")
    sub.add_parser("create-demo-users")
    g = sub.add_parser("generate-samples")
    g.add_argument("directory", type=Path)
    pg = sub.add_parser("purge-documents", help="delete approved/rejected/failed documents older than N days")
    pg.add_argument("--older-than-days", type=int, required=True)
    pg.add_argument("--yes", action="store_true", help="really delete; without it nothing is changed")
    args = p.parse_args(argv)

    if args.cmd == "create-admin":
        pw = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
        create_user(args.org, args.email, pw, Role.ADMIN, args.name)
    elif args.cmd == "create-demo-users":
        env_pw = os.environ.get("DEMO_PASSWORD")
        generated = env_pw is None
        pw = env_pw or _gen_password()
        for role in Role:
            create_user("Demo Company", f"{role.value}@demo.local", pw, role, f"Demo {role.value.title()}")
        if generated:
            print(f"Demo password for all demo users (shown once): {pw}")
    elif args.cmd == "purge-documents":
        if args.older_than_days < 1:
            p.error("--older-than-days must be at least 1")
        from app.config import get_settings
        from app.services.retention import purge_documents
        from app.services.storage import LocalStorage

        settings = get_settings()
        with get_sessionmaker()() as db:
            result = purge_documents(db, LocalStorage(settings.storage_dir), older_than_days=args.older_than_days,
                                     dry_run=not args.yes)
        if args.yes:
            print(f"Deleted {result.deleted} document(s); {result.files_missing} stored file(s) could not be removed.")
        else:
            print(f"{result.matched} document(s) are older than {args.older_than_days} day(s) and finished. "
                  "Nothing was changed; add --yes to delete them permanently.")
    elif args.cmd == "generate-samples":
        from app.samples import write_samples

        for path in write_samples(args.directory):
            print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
