# Scripts

This directory contains scripts that run as scheduled Cloud Run Jobs, plus
`purge_user_data.py`, which is run by hand by a system maintainer.

## cleanup_old_datasets.py

Deletes user-uploaded dataset files older than 7 days from GCS to comply with data retention policies.

**What it deletes:**
- Files matching: `gs://example-bucket/users/*/jobs/*/data/*`
- Older than 7 days (based on GCS creation time)

### Local Usage

```bash
# Dry run
uv run python scripts/cleanup_old_datasets.py --dry-run

# Run cleanup
uv run python scripts/cleanup_old_datasets.py

# Custom age
uv run python scripts/cleanup_old_datasets.py --max-age-days 3
```

### Cloud Run Setup

See [INFRASTRUCTURE.md](../INFRASTRUCTURE.md) for Cloud Run job and scheduler creation commands.

---

## settle_credits.py

Settles the Asta credits held for runs that ended while no one was watching. Run it every
10 minutes when `CREDITS_BACKEND=asta`; see
[Experiment credits](../docs/configuration.md#experiment-credits).

**What it does:**
- Reads the index of open credit holds, not every run
- Refreshes each indexed run's status from the job backend
- Charges finished runs for the experiments they completed and returns the rest of the hold
- Drops entries whose hold has already expired in the credits service, uncharged

Settlement is idempotent, so overlapping runs are safe. With any other credits backend there
are no open holds, so the job can be scheduled before switching to `asta`.

It needs the same store and job backend settings as the API (`STORAGE_BACKEND`, `GCS_BUCKET`,
`JOB_BACKEND`, and the Cloud Run job settings), plus `ASTA_CREDITS_URL`, `ASTA_BASE_URL`, and
`ASTA_CREDITS_TOKEN` when the credits service requires one.

### Local Usage

```bash
# Sweep open holds
uv run python scripts/settle_credits.py

# Rebuild the index from every run first (recovery only: reads every run)
uv run python scripts/settle_credits.py --reindex
```

---

## purge_user_data.py

Permanently erases one user's data to satisfy a GDPR "right to be forgotten"
request. **Maintainer-only and interactive** — it is not scheduled, and the
purge helpers it calls are deliberately not reachable from any HTTP route or
from `JobManager`.

Unlike `soft_delete_job` (which keeps results and metadata) and
`cleanup_old_datasets.py` (which only expires uploads past the retention
window), this preserves nothing and cannot be undone.

**What it erases**, in whichever object store `STORAGE_BACKEND` selects (the
keys are the same in a GCS bucket and a local data directory, and the script
prints the store's root URI so you can confirm which one you are about to
erase from):

| Surface | Key |
|---|---|
| Uploaded datasets, results, run metadata | `users/{sub}/**` |
| Credits profile | `users/{sub}/user.json` |
| Shared-run index entries naming the user | `index/shared-runs/*` |

**What it does not erase** — each needs its own request, and the script prints
this list on every run: the dataset copies AutoDiscovery hands to the Asta
workspaces bucket (`owners/{uuid}/`) plus the asta-context-service artifacts
registered from them, the Asta user record and threads, the Auth0 profile, and
application logs. Once a dataset has been copied into the workspaces bucket and
a session started on it, that copy belongs to Asta; AutoDiscovery is a client of
that system and does not delete from it.

The metrics dashboard's job snapshot needs no maintenance: it is derived by
rescanning the job directories, so the subject's rows fall out of it on the next
refresh once the directories are gone.

### Usage

```bash
# 1. Inventory the subject's data. Deletes nothing, prompts for nothing.
uv run python scripts/purge_user_data.py --sub 'google-oauth2|123' --dry-run

# ...with every object path, not just the counts
uv run python scripts/purge_user_data.py --sub 'google-oauth2|123' --dry-run --show-paths

# 2. Purge. Prints the same inventory, then requires the sub to be retyped.
uv run python scripts/purge_user_data.py --sub 'google-oauth2|123'
```

The confirmation step needs a TTY, so run it attached (`docker run -it ...`) —
without one the script refuses rather than proceeding unattended. It also
refuses when the subject has jobs in a non-terminal state, since a still-running
job would write new data after the purge; cancel those first.

