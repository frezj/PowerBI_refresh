import sys
from datetime import datetime, timedelta, timezone

import pytest
from responses import matchers

from pbi_admin import activity_log, cli
from pbi_admin.client import API_URL, ConfigError

URL = f'{API_URL}/admin/activityevents'
UTC = timezone.utc
NOW = datetime(2026, 11, 30, 10, 5, tzinfo=UTC)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def event(user='anna@example.com', workspace='Sales', artifact='Daily sales', time='2026-11-30T09:15:02'):
    e = {'Id': 'x', 'Activity': 'ViewReport', 'UserId': user, 'CreationTime': time}
    if workspace is not None:
        e['WorkSpaceName'] = workspace
    if artifact is not None:
        e['ArtifactName'] = artifact
    return e


def window(start, end):
    return [matchers.query_param_matcher({
        'startDateTime': start, 'endDateTime': end, '$filter': "Activity eq 'ViewReport'"})]


def events_page(api, *events, match=()):
    api.get(URL, json={'activityEventEntities': list(events), 'lastResultSet': True}, match=list(match))


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.fast_executemany = False
        self.rowcount = -1

    def execute(self, sql, params=()):
        self.conn.executed.append((sql, params))
        self.rowcount = self.conn.deleted

    def fetchone(self):
        return (self.conn.last_loaded,)

    def executemany(self, sql, rows):
        if self.conn.fail:
            raise RuntimeError('insert failed')
        self.conn.inserted.append((sql, list(rows), self.fast_executemany))

    def close(self):
        pass


class FakeConnection:
    def __init__(self, fail=False, last_loaded=None, deleted=0):
        self.fail = fail
        self.last_loaded = last_loaded
        self.deleted = deleted
        self.executed = []
        self.inserted = []
        self.committed = self.rolled_back = self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    monkeypatch.setattr(activity_log, 'utc_now', lambda: NOW)


# Config

def test_db_config_defaults():
    assert activity_log.load_db_config({'ACTIVITY_LOG_ODBC': 'DSN=x'}) == {
        'conn_str': 'DSN=x', 'table': 'py.activity_log', 'reload_hours': 2}


def test_db_config_connection_string():
    with pytest.raises(ConfigError, match='ACTIVITY_LOG_ODBC'):
        activity_log.load_db_config({})
    assert activity_log.load_db_config({}, require_conn=False)['conn_str'] is None


@pytest.mark.parametrize('value, ok', [('0', True), ('5', True), ('-1', False), ('1.5', False), ('two', False)])
def test_db_config_reload_hours(value, ok):
    env = {'ACTIVITY_LOG_ODBC': 'x', 'ACTIVITY_LOG_RELOAD_HOURS': value}
    if ok:
        assert activity_log.load_db_config(env)['reload_hours'] == int(value)
    else:
        with pytest.raises(ConfigError, match='ACTIVITY_LOG_RELOAD_HOURS'):
            activity_log.load_db_config(env)


@pytest.mark.parametrize('table, ok', [
    ('activity_log', True), ('py.activity_log', True), ('[DWH].[py].[activity_log]', True),
    ('log; DROP TABLE x', False), ('a.b.c.d', False), ("py.'log'", False), ('py. log', False),
])
def test_table_name_check(table, ok):
    env = {'ACTIVITY_LOG_ODBC': 'x', 'ACTIVITY_LOG_TABLE': table}
    if ok:
        assert activity_log.load_db_config(env)['table'] == table
    else:
        with pytest.raises(ConfigError):
            activity_log.load_db_config(env)


# Time window

def test_last_full_hour_in_utc():
    now = datetime(2026, 12, 1, 1, 30, tzinfo=timezone(timedelta(hours=3)))
    assert activity_log.last_full_hour(now) == (utc(2026, 11, 30, 21), utc(2026, 11, 30, 22))


@pytest.mark.parametrize('last_loaded, reload_hours, expected_start', [
    (datetime(2026, 11, 30, 9, 58), 2, utc(2026, 11, 30, 7)),   # 09:00 again and two hours before
    (datetime(2026, 11, 30, 9, 58), 0, utc(2026, 11, 30, 9)),
    (datetime(2026, 11, 29, 19, 40), 2, utc(2026, 11, 29, 17)),  # after a quiet night
    (None, 2, utc(2026, 11, 30, 7)),                             # empty table
])
def test_window_from_last_loaded(last_loaded, reload_hours, expected_start):
    assert activity_log.load_window(NOW, last_loaded, reload_hours) == (expected_start, utc(2026, 11, 30, 10))


def test_window_from_args():
    start, end = activity_log.load_window(NOW, start=utc(2026, 11, 20), end=utc(2026, 11, 21, 6))
    assert (start, end) == (utc(2026, 11, 20), utc(2026, 11, 21, 6))


def test_window_end_not_after_last_full_hour():
    assert activity_log.load_window(NOW, end=utc(2026, 12, 5))[1] == utc(2026, 11, 30, 10)


def test_window_not_older_than_retention(capsys):
    # Rows older than 28 days must not be deleted, the API cannot give them back
    assert activity_log.load_window(NOW, start=utc(2026, 10, 1))[0] == utc(2026, 11, 2, 11)
    assert 'keeps 28 days' in capsys.readouterr().out


def test_window_start_not_before_end():
    with pytest.raises(ConfigError, match='Nothing to load'):
        activity_log.load_window(NOW, start=utc(2026, 11, 30, 8), end=utc(2026, 11, 30, 8))


def test_day_chunks():
    assert activity_log.day_chunks(utc(2026, 11, 29, 17), utc(2026, 12, 1, 10)) == [
        (utc(2026, 11, 29, 17), utc(2026, 11, 30)),
        (utc(2026, 11, 30), utc(2026, 12, 1)),
        (utc(2026, 12, 1), utc(2026, 12, 1, 10)),
    ]
    assert activity_log.day_chunks(utc(2026, 11, 30, 21), utc(2026, 12, 1)) == [
        (utc(2026, 11, 30, 21), utc(2026, 12, 1))]


@pytest.mark.parametrize('value, expected', [
    ('2026-11-30', utc(2026, 11, 30)),
    ('2026-11-30T09', utc(2026, 11, 30, 9)),
    ('2026-11-30T09:45', utc(2026, 11, 30, 9)),
    ('2026-11-30T12:00+03:00', utc(2026, 11, 30, 9)),
])
def test_parse_hour_arg(value, expected):
    assert activity_log.parse_hour_arg(value) == expected


# API

def test_last_hour_of_day_stays_in_one_day(api, client):
    events_page(api, match=window("'2026-11-30T23:00:00.000Z'", "'2026-11-30T23:59:59.999Z'"))
    assert activity_log.get_activity_events(client, utc(2026, 11, 30, 23), utc(2026, 12, 1)) == []


def test_one_request_cannot_cross_midnight(client):
    with pytest.raises(ValueError):
        activity_log.get_activity_events(client, utc(2026, 11, 30, 23), utc(2026, 12, 1, 1))


def test_range_over_two_days_uses_two_requests(api, client):
    events_page(api, event(user='a'), match=window("'2026-11-29T22:00:00.000Z'", "'2026-11-29T23:59:59.999Z'"))
    events_page(api, event(user='b'), match=window("'2026-11-30T00:00:00.000Z'", "'2026-11-30T01:59:59.999Z'"))
    events = activity_log.get_events_range(client, utc(2026, 11, 29, 22), utc(2026, 11, 30, 2))
    assert [e['UserId'] for e in events] == ['a', 'b']


def test_all_pages_are_loaded(api, client):
    next1 = f'{URL}?continuationToken=%27page2%27'
    next2 = f'{URL}?continuationToken=%27page3%27'
    api.get(URL, json={'activityEventEntities': [event(user='a')], 'continuationUri': next1, 'lastResultSet': False})
    # The API can return an empty page in the middle
    api.get(next1, json={'activityEventEntities': [], 'continuationUri': next2, 'lastResultSet': False})
    api.get(next2, json={'activityEventEntities': [event(user='b')], 'continuationUri': None, 'lastResultSet': True})
    events = activity_log.get_activity_events(client, utc(2026, 11, 30, 9), utc(2026, 11, 30, 10))
    assert [e['UserId'] for e in events] == ['a', 'b']
    # The query is sent only with the first request, continuationUri has the rest
    assert 'startDateTime' in api.calls[0].request.url
    assert 'startDateTime' not in api.calls[1].request.url


# Rows

@pytest.mark.parametrize('value, expected', [
    ('2026-11-30T09:15:02', datetime(2026, 11, 30, 9, 15, 2)),
    ('2026-11-30T09:15:02Z', datetime(2026, 11, 30, 9, 15, 2)),
    ('2026-11-30T09:15:02.5Z', datetime(2026, 11, 30, 9, 15, 2, 500000)),
    ('2026-11-30T09:15:02.1234567', datetime(2026, 11, 30, 9, 15, 2, 123456)),
])
def test_parse_time(value, expected):
    assert activity_log.parse_time(value) == expected


def test_rows():
    rows = activity_log.to_rows([event(artifact="O'Brien's report"), event(workspace=None, artifact=None),
                                 event(time='2026-11-30T09:59:59.6Z')])
    assert rows == [
        ('anna@example.com', 'Sales', "O'Brien's report", datetime(2026, 11, 30, 9, 15, 2)),
        ('anna@example.com', None, None, datetime(2026, 11, 30, 9, 15, 2)),
        # datetime2(0) would round .6 up to 10:00:00, the next hour
        ('anna@example.com', 'Sales', 'Daily sales', datetime(2026, 11, 30, 9, 59, 59)),
    ]


# Database

START, END = utc(2026, 11, 30, 7), utc(2026, 11, 30, 10)


def test_last_loaded():
    conn = FakeConnection(last_loaded=datetime(2026, 11, 30, 9, 58))
    assert activity_log.get_last_loaded(conn, 'py.activity_log') == datetime(2026, 11, 30, 9, 58)
    assert conn.executed == [('SELECT MAX(ActivityTime) FROM py.activity_log', ())]


def test_replace_deletes_window_and_inserts():
    conn = FakeConnection(deleted=5)
    rows = activity_log.to_rows([event()])
    assert activity_log.replace_rows(conn, 'py.activity_log', START, END, rows) == 5
    # Naive UTC, same as in the table
    assert conn.executed == [('DELETE FROM py.activity_log WHERE ActivityTime >= ? AND ActivityTime < ?',
                              (datetime(2026, 11, 30, 7), datetime(2026, 11, 30, 10)))]
    assert conn.inserted == [('INSERT INTO py.activity_log (UserId, WorkSpaceName, ArtifactName, ActivityTime) '
                              'VALUES (?, ?, ?, ?)', rows, True)]
    assert conn.committed


def test_replace_without_rows_only_deletes():
    # executemany fails on an empty list in pyodbc
    conn = FakeConnection()
    activity_log.replace_rows(conn, 'py.activity_log', START, END, [])
    assert len(conn.executed) == 1 and conn.inserted == [] and conn.committed


def test_replace_rolls_back_on_error():
    conn = FakeConnection(fail=True)
    with pytest.raises(RuntimeError):
        activity_log.replace_rows(conn, 'py.activity_log', START, END, activity_log.to_rows([event()]))
    assert conn.rolled_back and not conn.committed


def test_run_twice_gives_same_rows(api, client):
    # The fake table: rows in the window are deleted, then inserted
    table = []
    for _ in range(2):
        events_page(api, event(), event(user='b'))
        conn = FakeConnection(last_loaded=datetime(2026, 11, 30, 9, 58))
        result = activity_log.sync(conn, lambda: client, 'py.activity_log')
        table = [r for r in table if not result.start.replace(tzinfo=None) <= r[3] < result.end.replace(tzinfo=None)]
        table += conn.inserted[0][1]
    assert len(table) == 2


# Command

@pytest.fixture
def env(monkeypatch, client, tmp_path):
    monkeypatch.chdir(tmp_path)  # no real .env from the developer folder
    monkeypatch.setenv('ACTIVITY_LOG_ODBC', 'DSN=test')
    monkeypatch.delenv('ACTIVITY_LOG_TABLE', raising=False)
    monkeypatch.delenv('ACTIVITY_LOG_RELOAD_HOURS', raising=False)
    monkeypatch.setattr(cli, 'connect', lambda: client)
    conns = []

    def connect_db(conn_str):
        assert conn_str == 'DSN=test'
        conns.append(FakeConnection(last_loaded=datetime(2026, 11, 30, 9, 58), deleted=3))
        return conns[-1]

    monkeypatch.setattr(activity_log, 'connect_db', connect_db)
    return conns


def test_command_reloads_last_hours(api, env, capsys):
    events_page(api, event(), event(user='b'), match=window("'2026-11-30T07:00:00.000Z'", "'2026-11-30T09:59:59.999Z'"))
    assert cli.main(['activity-log']) == 0
    [conn] = env
    assert conn.executed[0][0].startswith('SELECT MAX')
    assert conn.executed[1][1] == (datetime(2026, 11, 30, 7), datetime(2026, 11, 30, 10))
    assert len(conn.inserted[0][1]) == 2
    assert conn.committed and conn.closed
    out = capsys.readouterr().out
    assert '2 ViewReport events from 2026-11-30 07:00 to 2026-11-30 10:00 UTC' in out
    assert 'Deleted 3 old rows, inserted 2 rows into py.activity_log' in out


def test_command_from_to_skips_last_loaded(api, env):
    events_page(api, match=window("'2026-11-28T00:00:00.000Z'", "'2026-11-28T23:59:59.999Z'"))
    assert cli.main(['activity-log', '--from', '2026-11-28', '--to', '2026-11-29']) == 0
    [conn] = env
    assert [sql.split()[0] for sql, _ in conn.executed] == ['DELETE']


def test_command_clears_window_without_events(api, env):
    events_page(api)
    assert cli.main(['activity-log']) == 0
    [conn] = env
    assert conn.executed[1][0].startswith('DELETE') and conn.inserted == []


def test_dry_run_reads_but_does_not_write(api, env, capsys):
    events_page(api, event())
    assert cli.main(['activity-log', '--dry-run']) == 0
    [conn] = env
    assert [sql.split()[0] for sql, _ in conn.executed] == ['SELECT']
    assert not conn.committed and conn.closed
    assert 'Dry run, py.activity_log not changed' in capsys.readouterr().out


def test_dry_run_with_from_needs_no_database(api, env, monkeypatch):
    monkeypatch.delenv('ACTIVITY_LOG_ODBC')
    events_page(api, event())
    assert cli.main(['activity-log', '--dry-run', '--from', '2026-11-30T08']) == 0
    assert env == []


def test_api_error_does_not_delete(api, env, capsys):
    api.get(URL, status=403, body='Forbidden')
    assert cli.main(['activity-log']) == 1
    assert 'HTTP 403' in capsys.readouterr().err
    [conn] = env
    assert len(conn.executed) == 1 and conn.closed


@pytest.mark.parametrize('argv, message', [
    (['activity-log'], 'Missing environment variables: ACTIVITY_LOG_ODBC'),
    (['activity-log', '--from', '2026-11-30T09', '--to', '2026-11-30T09'], 'Nothing to load'),
])
def test_config_error_exits_with_2(env, monkeypatch, capsys, argv, message):
    if argv == ['activity-log']:
        monkeypatch.delenv('ACTIVITY_LOG_ODBC')
    assert cli.main(argv) == 2
    assert message in capsys.readouterr().err


def test_bad_date_exits_with_2(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(['activity-log', '--from', '30.11.2026'])
    assert e.value.code == 2


def test_missing_pyodbc_is_config_error(monkeypatch):
    monkeypatch.setitem(sys.modules, 'pyodbc', None)  # import pyodbc raises ImportError
    with pytest.raises(ConfigError, match=r'pbi-admin\[sql\]'):
        activity_log.connect_db('DSN=x')
