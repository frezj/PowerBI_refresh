import subprocess
import sys

import pytest

import pbi_admin
from pbi_admin import cli
from pbi_admin.client import API_URL

WS = f'{API_URL}/groups'


@pytest.fixture
def env(monkeypatch, client, tmp_path):
    monkeypatch.setenv('PBI_WORKSPACE_IDS', 'ws1,ws2')
    monkeypatch.setattr(cli, 'connect', lambda: client)
    monkeypatch.chdir(tmp_path)  # no real .env from the developer folder


def no_datasets(api, *workspaces):
    for workspace in workspaces:
        api.get(f'{WS}/{workspace}/datasets', json={'value': []})


def test_workspaces_from_env(api, env, capsys):
    no_datasets(api, 'ws1', 'ws2')
    assert cli.main(['refresh']) == 0
    assert 'Done. Triggered: 0, skipped: 0, failed: 0' in capsys.readouterr().out


def test_workspace_option_wins_over_env(api, env):
    no_datasets(api, 'a', 'b', 'c')
    assert cli.main(['refresh', '-w', 'a, b', '--workspace', 'c']) == 0
    assert [c.request.url for c in api.calls] == [f'{WS}/{w}/datasets' for w in 'abc']


def test_dry_run_summary(api, env, capsys):
    api.get(f'{WS}/ws1/datasets', json={'value': [{'id': 'd1', 'name': 'Sales'}]})
    assert cli.main(['refresh', '-w', 'ws1', '--dry-run']) == 0
    assert 'Done. Would trigger: 1, skipped: 0, failed: 0' in capsys.readouterr().out


def test_failure_exits_with_1(api, env, capsys):
    api.get(f'{WS}/ws1/datasets', status=403)
    assert cli.main(['refresh', '-w', 'ws1']) == 1
    assert '  failed: workspace ws1' in capsys.readouterr().out


def test_reads_dotenv_from_current_folder(api, env, monkeypatch, tmp_path):
    monkeypatch.delenv('PBI_WORKSPACE_IDS')
    (tmp_path / '.env').write_text('PBI_WORKSPACE_IDS=from-dotenv\n')
    no_datasets(api, 'from-dotenv')
    assert cli.main(['refresh']) == 0


@pytest.mark.parametrize('argv, message', [
    (['refresh'], 'Config error: Missing environment variables: PBI_WORKSPACE_IDS'),
    (['refresh', '-w', ' , '], 'Config error: --workspace has no workspace ids'),
])
def test_config_error_exits_with_2(env, monkeypatch, capsys, argv, message):
    monkeypatch.delenv('PBI_WORKSPACE_IDS')
    assert cli.main(argv) == 2
    assert message in capsys.readouterr().err


def test_unexpected_error_prints_traceback(env, monkeypatch, capsys):
    def broken():
        raise RuntimeError('boom')
    monkeypatch.setattr(cli, 'connect', broken)
    assert cli.main(['refresh']) == 1
    assert 'RuntimeError: boom' in capsys.readouterr().err


def test_command_is_required(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 2


def test_python_m_entry_point():
    result = subprocess.run([sys.executable, '-m', 'pbi_admin', '--version'],
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == f'pbi-admin {pbi_admin.__version__}'
