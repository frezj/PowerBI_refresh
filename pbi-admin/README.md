# pbi-admin

Command line tool for Power BI admin tasks via the REST API.

The scripts in [PowerBI_refresh](https://github.com/frezj/PowerBI_refresh), [PowerBIActivityLog](https://github.com/frezj/PowerBIActivityLog), [TakeOverAll](https://github.com/frezj/TakeOverAll) and [download_all_PowerBI](https://github.com/frezj/download_all_PowerBI) each carry a copy of the same `pbi_client.py`. A fix in auth or retries has to be copied four times. `pbi-admin` puts the client and the tasks into one package that you install once with `pip`.

Status: work in progress. `refresh` and `activity-log` are here so far. The other scripts will be added as commands one by one. Until then they keep working as before.

| Script | Command |
|---|---|
| `Refresh_All.py` | `pbi-admin refresh` |
| `Check_Not_Refreshed.py` | `pbi-admin refresh --only-failed` |
| [`activity_log.py`](https://github.com/frezj/PowerBIActivityLog) | `pbi-admin activity-log` |

## Install

Python 3.9 or newer. The package is not on PyPI, install it from GitHub:

```bash
pip install "pbi-admin[dotenv] @ git+https://github.com/frezj/PowerBI_refresh.git#subdirectory=pbi-admin"
```

`[dotenv]` adds `python-dotenv`, so the tool can read a `.env` file. Leave it out if you set variables only in the environment.

`activity-log` writes to SQL Server and needs `pyodbc`. Add `[sql]` for it: `pbi-admin[dotenv,sql]`. `pyodbc` needs the Microsoft ODBC driver for SQL Server, on Linux also unixODBC. The other commands work without it.

From a local clone:

```bash
pip install -e "./pbi-admin[dotenv,sql]"
```

Both put a `pbi-admin` command on the PATH. `python -m pbi_admin` works too.

## Config

The same `PBI_*` variables as the scripts. See [Setup](../README.md#setup) in the main README for the full table and for how to set up a service principal.

| Variable | Description |
|---|---|
| `PBI_TENANT_ID` | Entra ID tenant id or domain |
| `PBI_CLIENT_ID`, `PBI_CLIENT_SECRET` | Service principal (recommended). Used when `PBI_CLIENT_SECRET` is set |
| `PBI_USERNAME`, `PBI_PASSWORD` | User name and password. Does not work with MFA |
| `PBI_WORKSPACE_IDS` | `refresh`: comma-separated workspace ids. Can be replaced with `--workspace` |
| `ACTIVITY_LOG_ODBC` | `activity-log`: ODBC connection string to SQL Server |
| `ACTIVITY_LOG_TABLE` | `activity-log`: target table, default `py.activity_log` |
| `ACTIVITY_LOG_RELOAD_HOURS` | `activity-log`: hours before the last loaded hour to load again, default `2` |

The tool reads `.env` from the current folder, if `python-dotenv` is installed. Environment variables win over values in `.env`.

## Usage

### refresh

```bash
# Refresh every dataset in PBI_WORKSPACE_IDS
pbi-admin refresh

# Refresh only datasets whose last refresh failed
pbi-admin refresh --only-failed

# Other workspaces than in PBI_WORKSPACE_IDS
pbi-admin refresh -w <workspace-id> -w <other-workspace-id>
pbi-admin refresh -w <workspace-id>,<other-workspace-id>

# Show what would be refreshed, start nothing
pbi-admin refresh --only-failed --dry-run
```

Push datasets are skipped. The command starts refreshes and does not wait for them to finish. In `--dry-run` it still reads datasets and refresh history, it only skips the `POST`.

Example output:

```
Dataset "Sales" would be refreshed. Failed refresh end time: 2024-05-14T03:12:40.103Z
Dataset "Finance" status: Completed. Last refresh end time: 2024-05-14T03:05:11.870Z
Done. Would trigger: 1, skipped: 1, failed: 0
```

### activity-log

Loads `ViewReport` events from the admin activity log to a SQL Server table, one row per report view. Run it every hour. Each run starts from the last loaded hour minus `ACTIVITY_LOG_RELOAD_HOURS` and replaces this window in one transaction, so late events are picked up and a re-run gives no duplicates. The activity log is an admin API: the service principal needs *Service principals can access read-only admin APIs* in the admin portal, a user needs the Fabric administrator role.

```bash
# Load since the last loaded hour
pbi-admin activity-log

# Reload a range of UTC dates or hours, --to is not included
pbi-admin activity-log --from 2026-11-28 --to 2026-11-29
pbi-admin activity-log --from 2026-11-30T06

# Print events, do not change the table
pbi-admin activity-log --dry-run

# Check auth and the API without a database
pbi-admin activity-log --dry-run --from 2026-11-30T06
```

Example output:

```
41 ViewReport events from 2026-11-30 07:00 to 2026-11-30 11:00 UTC
   anna@example.com Sales Daily sales 2026-11-30 07:15:02
   ...
Deleted 38 old rows, inserted 41 rows into py.activity_log
```

Without `--from`, `--dry-run` still reads `MAX(ActivityTime)` from the table to find the window. With `--from` it does not connect to the database at all.

The table, how the window works and the API limits (28 days of history, one UTC day per request, late events) are described in the [PowerBIActivityLog README](https://github.com/frezj/PowerBIActivityLog#readme). The command uses the same logic and the same variables.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Done. `refresh`: all datasets processed. `activity-log`: also when the window had no events |
| 1 | `refresh`: at least one workspace or dataset failed. Any command: API, token or database error. `activity-log` does not change the table then |
| 2 | Config error or wrong arguments, e.g. a missing variable, `pyodbc` not available, or `--from` not before `--to` |

Unlike the scripts, the commands do not wait for Enter at the end. It is made to run from a terminal or a scheduler, not by double-click.

## Development

```bash
pip install -e "./pbi-admin[dev]"
cd pbi-admin
ruff check .
pytest
```

`src/pbi_admin/client.py` is the same code as `pbi_client.py` in the repo root, so the scripts can still be copied without installing anything. If you change one file, change the other. `tests/test_client_copy.py` fails when they differ. The client itself is tested in the root `tests/`.

`src/pbi_admin/activity_log.py` has the same logic as `activity_log.py` in PowerBIActivityLog. It is another repo, so no test checks that they match. Fix bugs in both until the script there is replaced by the command.
