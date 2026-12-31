"""Explicit migration support policy for the active Alembic chain."""

SUPPORTED_REVISIONS = frozenset(
    {
        "5a77384792ae",
        "9c30d7a1b4ef",
        "7f2a9c4e1d83",
    }
)
UNSUPPORTED_REVISIONS = frozenset(
    {
        "0001",
        "9bd472ca8e9e",
        "13dd54000ada",
        "k1f7a8b9c0d1",
        "l2a8b9c0d1e2",
        "7b42c9d1e805",
    }
)


def reject_unsupported_revision(revision: str | None) -> None:
    if revision is None:
        return
    if revision in UNSUPPORTED_REVISIONS:
        raise RuntimeError(
            "Unsupported Alembic revision "
            f"{revision}. This installation is not supported by the active migration "
            "chain. Restore from a verified backup or explicitly plan an additive migration "
            "before upgrading. No stamp/reset operation is performed."
        )
    if revision not in SUPPORTED_REVISIONS:
        raise RuntimeError(
            f"Unknown Alembic revision {revision}. Refusing an unsupported migration. "
            "No stamp/reset operation is performed."
        )
