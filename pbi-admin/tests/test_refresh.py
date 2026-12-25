from responses import matchers

from pbi_admin.client import API_URL
from pbi_admin.refresh import last_refresh_status, refresh_workspaces

WS = f'{API_URL}/groups'
TOP1 = [matchers.query_param_matcher({'$top': '1'})]


def datasets(api, workspace, *items, status=200):
    api.get(f'{WS}/{workspace}/datasets', status=status, json={'value': list(items)})


def ds(dataset_id, name, push=False):
    return {'id': dataset_id, 'name': name, 'addRowsAPIEnabled': push}


def last_refresh(api, workspace, dataset_id, *refreshes, status=200):
    api.get(f'{WS}/{workspace}/datasets/{dataset_id}/refreshes', match=TOP1, status=status,
            json={'value': list(refreshes)})


def refresh(api, workspace, dataset_id, status=202):
    api.post(f'{WS}/{workspace}/datasets/{dataset_id}/refreshes', status=status)


def posted(api):
    return [c.request.url for c in api.calls if c.request.method == 'POST']


def test_refreshes_every_dataset(api, client):
    datasets(api, 'ws1', ds('d1', 'Sales'), ds('d2', 'Live KPI', push=True))
    datasets(api, 'ws2', ds('d3', 'Finance'))
    refresh(api, 'ws1', 'd1')
    refresh(api, 'ws2', 'd3')
    summary = refresh_workspaces(client, ['ws1', 'ws2'])
    assert posted(api) == [f'{WS}/ws1/datasets/d1/refreshes', f'{WS}/ws2/datasets/d3/refreshes']
    assert (summary.triggered, summary.skipped, summary.failed) == (['Sales', 'Finance'], ['Live KPI'], [])


def test_continues_after_errors(api, client, capsys):
    datasets(api, 'ws1', status=403)
    datasets(api, 'ws2', ds('d1', 'Sales'), ds('d2', 'Finance'), ds('d3', 'HR'))
    refresh(api, 'ws2', 'd1', status=429)  # daily limit
    refresh(api, 'ws2', 'd2', status=400)
    refresh(api, 'ws2', 'd3')
    summary = refresh_workspaces(client, ['ws1', 'ws2'])
    assert summary.triggered == ['HR']
    assert summary.failed == ['workspace ws1', 'Sales', 'Finance']
    assert 'Dataset "Sales" refresh limit exceeded' in capsys.readouterr().out


def test_status_of_last_refresh(api, client):
    last_refresh(api, 'ws1', 'd1', {'status': 'Failed', 'endTime': '2026-11-27T03:00:00Z'})
    last_refresh(api, 'ws1', 'd2')
    assert last_refresh_status(client, 'ws1', 'd1') == ('Failed', '2026-11-27T03:00:00Z')
    assert last_refresh_status(client, 'ws1', 'd2') == ('Never', None)


def test_only_failed(api, client):
    datasets(api, 'ws1', ds('d1', 'Sales'), ds('d2', 'Finance'), ds('d3', 'Running'), ds('d4', 'New'),
             ds('d5', 'Live KPI', push=True))
    last_refresh(api, 'ws1', 'd1', {'status': 'Failed', 'endTime': '2026-11-27T03:00:00Z'})
    last_refresh(api, 'ws1', 'd2', {'status': 'Completed', 'endTime': '2026-11-27T03:05:00Z'})
    last_refresh(api, 'ws1', 'd3', {'status': 'Unknown'})  # in progress
    last_refresh(api, 'ws1', 'd4')
    refresh(api, 'ws1', 'd1')
    summary = refresh_workspaces(client, ['ws1'], only_failed=True)
    assert posted(api) == [f'{WS}/ws1/datasets/d1/refreshes']
    assert summary.triggered == ['Sales']
    assert summary.skipped == ['Finance', 'Running', 'New', 'Live KPI']


def test_only_failed_continues_after_history_error(api, client):
    datasets(api, 'ws1', ds('d1', 'Sales'), ds('d2', 'Finance'))
    last_refresh(api, 'ws1', 'd1', status=401)
    last_refresh(api, 'ws1', 'd2', {'status': 'Failed'})
    refresh(api, 'ws1', 'd2')
    summary = refresh_workspaces(client, ['ws1'], only_failed=True)
    assert (summary.triggered, summary.failed) == (['Finance'], ['Sales'])


def test_dry_run_sends_no_post(api, client, capsys):
    datasets(api, 'ws1', ds('d1', 'Sales'), ds('d2', 'Finance'))
    last_refresh(api, 'ws1', 'd1', {'status': 'Failed', 'endTime': '2026-11-27T03:00:00Z'})
    last_refresh(api, 'ws1', 'd2', {'status': 'Completed'})
    summary = refresh_workspaces(client, ['ws1'], only_failed=True, dry_run=True)
    assert posted(api) == []
    assert (summary.triggered, summary.skipped) == (['Sales'], ['Finance'])
    assert 'Dataset "Sales" would be refreshed. Failed refresh end time: 2026-11-27T03:00:00Z' \
        in capsys.readouterr().out


def test_unexpected_error_in_one_dataset(api, client, capsys):
    datasets(api, 'ws1', ds('d1', 'Sales'), ds('d2', 'Finance'))
    api.post(f'{WS}/ws1/datasets/d1/refreshes', body=ValueError('broken'))
    refresh(api, 'ws1', 'd2')
    summary = refresh_workspaces(client, ['ws1'])
    assert (summary.triggered, summary.failed) == (['Finance'], ['Sales'])
    assert 'ValueError: broken' in capsys.readouterr().err
