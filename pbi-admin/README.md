# pbi-admin

Command line tool for Power BI admin tasks via the REST API.

The scripts in [PowerBI_refresh](https://github.com/frezj/PowerBI_refresh), [PowerBIActivityLog](https://github.com/frezj/PowerBIActivityLog), [TakeOverAll](https://github.com/frezj/TakeOverAll) and [download_all_PowerBI](https://github.com/frezj/download_all_PowerBI) each carry a copy of the same `pbi_client.py`. A fix in auth or retries has to be copied four times. `pbi-admin` puts the client and the tasks into one package that you install once with `pip`.

Status: work in progress. Only `refresh` is here so far. The other scripts will be added as commands one by one. Until then they keep working as before.

| Script | Command |
|---|---|
| `Refresh_All.py` | `pbi-admin refresh` |
| `Check_Not_Refreshed.py` | `pbi-admin refresh --only-failed` |

## Install

Python 3.9 or newer. The package is not on PyPI, install it from GitHub:

```bash
pip install "pbi-admin[dotenv] @ git+https://github.com/frezj/PowerBI_refresh.git#subdirectory=pbi-admin"
```

`[dotenv]` adds `python-dotenv`, so the tool can read a `.env` file. Leave it out if you set variables only in the environment.

From a local clone:

```bash
pip install -e "./pbi-admin[dotenv]"
```

Both put a `pbi-admin` command on the PATH. `python -m pbi_admin` works too.

## Config

The same `PBI_*` variables as the scripts. See [Setup](../README.md#setup) in the main README for the full table and for how to set up a service principal.

| Variable | Description |
|---|---|
| `PBI_TENANT_ID` | Entra ID tenant id or domain |
| `PBI_CLIENT_ID`, `PBI_CLIENT_SECRET` | Service principal (recommended). Used when `PBI_CLIENT_SECRET` is set |
| `PBI_USERNAME`, `PBI_PASSWORD` | User name and password. Does not work with MFA |
| `PBI_WORKSPACE_IDS` | Comma-separated workspace ids. Can be replaced with `--workspace` |

The tool reads `.env` from the current folder, if `python-dotenv` is installed. Environment variables win over values in `.env`.

## Usage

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

Exit codes:

| Code | Meaning |
|---|---|
| 0 | All datasets processed |
| 1 | At least one workspace or dataset failed, or the token request failed |
| 2 | Config error or wrong arguments |

Unlike the scripts, the command does not wait for Enter at the end. It is made to run from a terminal or a scheduler, not by double-click.

## Development

```bash
pip install -e "./pbi-admin[dev]"
cd pbi-admin
ruff check .
pytest
```

`src/pbi_admin/client.py` is the same code as `pbi_client.py` in the repo root, so the scripts can still be copied without installing anything. If you change one file, change the other. `tests/test_client_copy.py` fails when they differ. The client itself is tested in the root `tests/`.
