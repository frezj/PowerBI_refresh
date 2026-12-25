"""pbi-admin command line. Exit codes: 0 ok, 1 something failed, 2 config or usage error."""
import argparse
import os
import sys
import traceback

from . import __version__, activity_log
from .client import ConfigError, PowerBIError, connect, load_dotenv_file, load_workspace_ids
from .refresh import refresh_workspaces


def split_ids(values):
    # -w a,b -w c -> [a, b, c]
    return [i.strip() for value in values for i in value.split(',') if i.strip()]


def cmd_refresh(args):
    workspace_ids = split_ids(args.workspace) if args.workspace else load_workspace_ids()
    if not workspace_ids:
        raise ConfigError('--workspace has no workspace ids')
    client = connect()
    summary = refresh_workspaces(client, workspace_ids, only_failed=args.only_failed, dry_run=args.dry_run)
    verb = 'Would trigger' if args.dry_run else 'Triggered'
    print(f'Done. {verb}: {len(summary.triggered)}, skipped: {len(summary.skipped)}, '
          f'failed: {len(summary.failed)}')
    for name in summary.failed:
        print(f'  failed: {name}')
    return 1 if summary.failed else 0


def cmd_activity_log(args):
    # Dry run with --from reads only the API, so it works without a database
    need_db = not (args.dry_run and args.start)
    db = activity_log.load_db_config(require_conn=need_db)
    conn = activity_log.connect_db(db['conn_str']) if need_db else None
    try:
        activity_log.sync(conn, connect, db['table'], db['reload_hours'],
                          start=args.start, end=args.end, dry_run=args.dry_run)
    finally:
        if conn is not None:
            conn.close()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog='pbi-admin',
        description='Power BI admin tasks via the REST API. '
                    'Config is read from PBI_* environment variables or from .env in the current folder.')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    commands = parser.add_subparsers(dest='command', metavar='command')
    commands.required = True

    refresh = commands.add_parser(
        'refresh', help='trigger dataset refreshes',
        description='Trigger a refresh for every dataset in the workspaces. Push datasets are skipped. '
                    'The command does not wait for refreshes to finish.')
    refresh.add_argument('-w', '--workspace', action='append', metavar='ID',
                         help='workspace id, can be repeated or comma-separated. Default: PBI_WORKSPACE_IDS')
    refresh.add_argument('--only-failed', action='store_true',
                         help='refresh only datasets whose last refresh failed')
    refresh.add_argument('--dry-run', action='store_true',
                         help='show which datasets would be refreshed, do not start refreshes')
    refresh.set_defaults(func=cmd_refresh)

    log = commands.add_parser(
        'activity-log', help='load report views from the activity log to SQL Server',
        description='Load ViewReport events to a SQL Server table. Each run continues from the last loaded hour '
                    'and replaces the last ACTIVITY_LOG_RELOAD_HOURS hours, so a re-run gives no duplicates. '
                    'Needs ACTIVITY_LOG_ODBC and the pyodbc package.')
    log.add_argument('--from', dest='start', type=activity_log.parse_hour_arg, metavar='HOUR',
                     help='reload from this UTC hour instead of the last loaded hour, e.g. 2026-11-30 or 2026-11-30T09')
    log.add_argument('--to', dest='end', type=activity_log.parse_hour_arg, metavar='HOUR',
                     help='reload up to this UTC hour (not included). Default: end of the last full hour')
    log.add_argument('--dry-run', action='store_true',
                     help='read events and print them, do not change the table. '
                          'With --from no database connection is needed')
    log.set_defaults(func=cmd_activity_log)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    load_dotenv_file(os.getcwd())
    try:
        return args.func(args)
    except ConfigError as e:
        print(f'Config error: {e}', file=sys.stderr)
        return 2
    except PowerBIError as e:
        print(f'Error: {e}', file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc()
        return 1
