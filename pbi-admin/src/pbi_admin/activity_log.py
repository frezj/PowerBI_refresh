"""Load ViewReport events from the activity log to SQL Server.

Same logic as activity_log.py in https://github.com/frezj/PowerBIActivityLog.
"""
import argparse
import os
import re
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from .client import ConfigError

ACTIVITY = 'ViewReport'
DEFAULT_TABLE = 'py.activity_log'
DEFAULT_RELOAD_HOURS = 2
COLUMNS = ['UserId', 'WorkSpaceName', 'ArtifactName', 'ActivityTime']

# API returns only the last 28 days
RETENTION = timedelta(days=28)

# schema.table or [db].[schema].[table], no spaces or quotes
TABLE_RE = re.compile(r'^(\[?\w+\]?\.){0,2}\[?\w+\]?$')


class Result(NamedTuple):
    start: datetime
    end: datetime
    rows: list
    deleted: int  # None in dry run


# Read database settings from env. require_conn=False: connection string may be missing.
def load_db_config(env=None, require_conn=True):
    env = os.environ if env is None else env
    conn_str = env.get('ACTIVITY_LOG_ODBC')
    if require_conn and not conn_str:
        raise ConfigError('Missing environment variables: ACTIVITY_LOG_ODBC')
    table = env.get('ACTIVITY_LOG_TABLE') or DEFAULT_TABLE
    if not TABLE_RE.match(table):
        raise ConfigError(f'ACTIVITY_LOG_TABLE is not a valid table name: {table!r}')
    reload_hours = env.get('ACTIVITY_LOG_RELOAD_HOURS') or str(DEFAULT_RELOAD_HOURS)
    if not reload_hours.isdecimal():
        raise ConfigError(f'ACTIVITY_LOG_RELOAD_HOURS must be a whole number >= 0: {reload_hours!r}')
    return {'conn_str': conn_str, 'table': table, 'reload_hours': int(reload_hours)}


def utc_now():
    return datetime.now(timezone.utc)


def floor_hour(value):
    return value.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


# Start and end of the last full hour in UTC
def last_full_hour(now):
    end = floor_hour(now)
    return end - timedelta(hours=1), end


# --from / --to: UTC date or date and hour, e.g. 2026-11-30 or 2026-11-30T09
def parse_hour_arg(value):
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f'not a date: {value!r}, use 2026-11-30 or 2026-11-30T09') from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return floor_hour(parsed)


# Window to (re)load: from the last loaded hour minus reload_hours to the end of the last full hour.
# The last hours are loaded again because events can show up in the log up to an hour late.
def load_window(now, last_loaded=None, reload_hours=DEFAULT_RELOAD_HOURS, start=None, end=None):
    last_start, last_end = last_full_hour(now)
    end = min(end or last_end, last_end)
    if start is None:
        last_hour = floor_hour(last_loaded.replace(tzinfo=timezone.utc)) if last_loaded else last_start
        start = last_hour - timedelta(hours=reload_hours)
    # Older events are not in the API any more. Do not delete them from the table.
    earliest = floor_hour(now) - RETENTION + timedelta(hours=1)
    if start < earliest:
        print(f'Activity log keeps 28 days, start moved from {start:%Y-%m-%d %H:%M} to {earliest:%Y-%m-%d %H:%M} UTC')
        start = earliest
    if start >= end:
        raise ConfigError(f'Nothing to load: start {start:%Y-%m-%d %H:%M} is not before end {end:%Y-%m-%d %H:%M}')
    return start, end


# Split [start, end) at UTC midnight, the API takes one day per request
def day_chunks(start, end):
    chunks = []
    while start < end:
        midnight = (start + timedelta(days=1)).replace(hour=0)
        chunks.append((start, min(midnight, end)))
        start = chunks[-1][1]
    return chunks


# API wants ISO 8601 UTC in single quotes
def format_time(value):
    return "'{}.{:03d}Z'".format(value.strftime('%Y-%m-%dT%H:%M:%S'), value.microsecond // 1000)


# Get activity events in [start, end). All pages, via continuationUri.
def get_activity_events(client, start, end, activity=ACTIVITY):
    # Start and end must be in the same UTC day, so 23:00-00:00 ends at 23:59:59.999
    last = end - timedelta(milliseconds=1)
    if start.date() != last.date():
        raise ValueError(f'{start} and {end} are not in the same UTC day')
    params = {
        'startDateTime': format_time(start),
        'endDateTime': format_time(last),
        '$filter': f"Activity eq '{activity}'",
    }
    return list(client.get_all('admin/activityevents', key='activityEventEntities', params=params,
                               action='Failed to get activity events'))


# Same, for a range over several days
def get_events_range(client, start, end, activity=ACTIVITY):
    events = []
    for chunk_start, chunk_end in day_chunks(start, end):
        events.extend(get_activity_events(client, chunk_start, chunk_end, activity))
    return events


# CreationTime comes as '2023-05-23T08:06:47', sometimes with fraction or Z
def parse_time(value):
    value = value.rstrip('Z')
    if '.' in value:
        value, fraction = value.split('.', 1)
        value = f'{value}.{(fraction + "000000")[:6]}'
    return datetime.fromisoformat(value)


# Keep only the columns we load. Some events have no workspace or artifact name.
# Seconds only: datetime2(0) would round 09:59:59.6 to the next hour.
def to_rows(events):
    return [(e.get('UserId'), e.get('WorkSpaceName'), e.get('ArtifactName'),
             parse_time(e['CreationTime']).replace(microsecond=0))
            for e in events]


# Latest ActivityTime in the table (naive UTC), None if the table is empty
def get_last_loaded(conn, table):
    cursor = conn.cursor()
    try:
        cursor.execute(f'SELECT MAX(ActivityTime) FROM {table}')
        row = cursor.fetchone()
        return row[0] if row else None
    finally:
        cursor.close()


# Delete [start, end) and insert rows in one transaction, so a re-run gives no duplicates
def replace_rows(conn, table, start, end, rows):
    params = (start.replace(tzinfo=None), end.replace(tzinfo=None))
    cursor = conn.cursor()
    try:
        cursor.execute(f'DELETE FROM {table} WHERE ActivityTime >= ? AND ActivityTime < ?', params)
        deleted = cursor.rowcount
        if rows:
            cursor.fast_executemany = True
            cursor.executemany(f"INSERT INTO {table} ({', '.join(COLUMNS)}) VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
    return deleted


def connect_db(conn_str):
    try:
        import pyodbc  # optional, only this command needs it
    except ImportError as e:
        # On Linux the import also fails when unixODBC (libodbc.so) is missing
        raise ConfigError(f'Cannot import pyodbc: {e}. Install it with: pip install "pbi-admin[sql]", '
                          'on Linux also unixODBC and the Microsoft ODBC driver') from None
    return pyodbc.connect(conn_str)


def sync(conn, connect_api, table, reload_hours=DEFAULT_RELOAD_HOURS, start=None, end=None, dry_run=False):
    """Load events since the last loaded hour, or for [start, end), and replace them in the table.

    conn is read only when start is None. connect_api is called after the window is known,
    so a database error shows up before the token request.
    dry_run: read the table and the API, but do not delete or insert.
    """
    last_loaded = get_last_loaded(conn, table) if start is None else None
    start, end = load_window(utc_now(), last_loaded, reload_hours, start, end)
    client = connect_api()
    rows = to_rows(get_events_range(client, start, end))
    print(f'{len(rows)} {ACTIVITY} events from {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC')
    for row in rows[:10]:
        print('  ', *row)
    if dry_run:
        print(f'Dry run, {table} not changed')
        return Result(start, end, rows, None)
    deleted = replace_rows(conn, table, start, end, rows)
    print(f'Deleted {deleted} old rows, inserted {len(rows)} rows into {table}')
    return Result(start, end, rows, deleted)
