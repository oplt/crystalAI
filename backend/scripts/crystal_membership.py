"""Installation-operator provisioning for the shared Crystal workspace.

From the repository root, run:
backend/.venv/bin/python -m backend.scripts.crystal_membership --user-id USER --role owner
Roles are owner/editor/viewer. Use --revoke instead of --role to disable access.
"""

import argparse
import asyncio

from sqlalchemy import select

from backend.core.db.session import SessionLocal
from backend.modules.crystal.models import CrystalRole, CrystalWorkspaceMember
from backend.modules.identity.models import User


async def provision(user_id: str, role: str | None, *, revoke: bool) -> None:
    async with SessionLocal() as db, db.begin():
        user = await db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
        if user is None:
            raise ValueError("An existing active application user is required.")
        member = await db.get(CrystalWorkspaceMember, user_id)
        if revoke:
            if member is not None:
                member.active = False
            return
        if role is None or role not in set(CrystalRole):
            raise ValueError("An explicit Crystal role is required.")
        if member is None:
            db.add(CrystalWorkspaceMember(user_id=user_id, role=role, active=True))
        else:
            member.role = role
            member.active = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--role", choices=list(CrystalRole))
    action.add_argument("--revoke", action="store_true")
    args = parser.parse_args()
    asyncio.run(provision(args.user_id, args.role, revoke=args.revoke))


if __name__ == "__main__":
    main()
