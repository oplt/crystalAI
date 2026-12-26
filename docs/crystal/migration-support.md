# Crystal migration support

## Supported chain

The active migration graph is additive and has exactly one head,
`d1c7f9a3b602`. Existing databases are supported only when Alembic reports a
revision in this active graph and the schema has not been manually rewritten or
stamped outside a reviewed migration.

The graph starts at `505f8e3a40c9` and proceeds through
`8a1c2d3e4f5a`, `9b2d4e6f8a0c`, `e7a91c4d2f60`, and
`a6c8e1f3b205`. From there, `c2d5e9a1f7b3` and
`c4d8e2f1a903` are additive branches that merge at `f1a7c3e9b2d4`;
the merged graph continues through `b4e1c7a93f20` and `c8f2a4d6b901` to the
current head.

The initial revision already defines calibration tables, inspection lineage,
training lease/snapshot/evaluation fields and the training outbox. Later
revisions add industrial dispatch, analytics, tracking, robotics state and
versioned recipe checksums. Do not add duplicate columns or rewrite applied
revisions to reconcile this history.

## Unsupported historical revisions

The following revision IDs appeared in repository history but are not members of
the active migration graph:

- `0001`
- `9bd472ca8e9e`
- `13dd54000ada`
- `k1f7a8b9c0d1`
- `l2a8b9c0d1e2`
- `7b42c9d1e805`

No deployment inventory was available to establish which of these revisions was
ever installed in a production database. They must not be assumed supported.
The runtime migration environment rejects these stamped revisions explicitly.
It does not rewrite `alembic_version`, reset the database or stamp a replacement
revision.

## Upgrade procedure

For a supported database:

1. Take and verify a PostgreSQL backup.
2. Confirm `alembic current` is a revision in the active graph above.
3. Run `alembic upgrade head` in a maintenance window.
4. Run `alembic check` and verify calibration, inspection, training, dispatch,
   tracking and robotics constraints and indexes.

For an unsupported historical revision:

1. Stop upgrades.
2. Restore or retain a verified backup.
3. Inventory the actual schema and row counts.
4. Review and add a forward-only, additive corrective migration.
5. Test the migration against a disposable copy with representative data before
   any production action.

No stamp/reset workaround is approved.
