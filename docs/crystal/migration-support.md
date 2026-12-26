# Crystal migration support

## Supported chain

The current supported migration chain is additive and has exactly one head:

1. `505f8e3a40c9` - current fresh database baseline.
2. `8a1c2d3e4f5a` - adds explicit inspection stage-lineage JSON fields.

An existing database is supported only when Alembic reports one of these revisions
and the database has not been manually rewritten or stamped outside a reviewed
migration.

`505f8e3a40c9` already includes:

- calibration tables, indexes and the calibration scope unique constraint
- stage and lineage fields used by inspections
- training job lease, heartbeat, snapshot, evaluation and dependency fields
- training outbox fields and indexes

It does not add duplicate columns for these features.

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
2. Confirm `alembic current` is `505f8e3a40c9` or `8a1c2d3e4f5a`.
3. Run `alembic upgrade head` in a maintenance window.
4. Run `alembic check` and verify calibration, inspection-result, training-job
   and training-outbox constraints and indexes.

For an unsupported historical revision:

1. Stop upgrades.
2. Restore or retain a verified backup.
3. Inventory the actual schema and row counts.
4. Review and add a forward-only, additive corrective migration.
5. Test the migration against a disposable copy with representative data before
   any production action.

No stamp/reset workaround is approved.
