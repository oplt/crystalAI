"""Explicit migration support policy for the active Alembic chain."""

SUPPORTED_REVISIONS = frozenset(
    {
        "505f8e3a40c9",
        "8a1c2d3e4f5a",
        "9b2d4e6f8a0c",
        "e7a91c4d2f60",
        "a6c8e1f3b205",
        "c2d5e9a1f7b3",
        "c4d8e2f1a903",
        "f1a7c3e9b2d4",
        "b4e1c7a93f20",
        "c8f2a4d6b901",
        "d1c7f9a3b602",
        "e3b7c9a1d502",
        "f4a8d1c2e603",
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
