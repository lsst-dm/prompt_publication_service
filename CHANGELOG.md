# Releases

## 3.1.0

- Fix a bug where the per-visit dataset lookup query was being generated incorrectly, losing the constraint matching datasets to visits.
- Add an index on the `dataset.visit` column to speed up lookups of datasets to publish for a visit.
- Fix initializing the state database from scratch with alembic (foreign key constraint names had changed).
- Temporarily disable publication of per-day/per-run datasets (DM-57122) and of log/metadata provenance datasets.
- Rework the Google repository init script so it no longer needs access to the USDF `prompt_prep` repo.
- The Google init script now sets up Postgres permissions.
- Add a per-visit log message for Google publishing.
- Make the origin of exceptions that bubble up out of a task clearer in the logs.
- Enable logging for `aiokafka` to help debug Kafka broker connection failures.

## 3.0.0

- Rework database schema to track a list of "publishable" datasets provided by daytime AP.
- Publish each visit separately as an atomic unit.
- Trigger visit publication based on daytime AP results.
- Update dataset type configuration.

## 2.0.0

- Update database schema so that all datasets are associated with a visit ID.
- Handle day-end messages sent from Prompt Processing Butler Writer (by ignoring them.)
- Switch Postgres driver from `asyncpg` to `psycopg` 3 to align with `daf_butler`.
- Update all libraries to the latest versions.

## 1.0.0

Initial release.
