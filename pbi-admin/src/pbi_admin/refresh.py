"""Trigger dataset refreshes. Same logic as Refresh_All.py and Check_Not_Refreshed.py."""
import traceback
from dataclasses import dataclass, field

from .client import PowerBIError


@dataclass
class Summary:
    triggered: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    failed: list = field(default_factory=list)


def get_datasets(client, workspace_id):
    return list(client.get_all(f'groups/{workspace_id}/datasets',
                               action=f'Failed to retrieve datasets in workspace {workspace_id}'))


def is_push_dataset(dataset):
    # Push (streaming) datasets get data via the API and cannot be refreshed
    return bool(dataset.get('addRowsAPIEnabled'))


def last_refresh_status(client, workspace_id, dataset_id):
    data = client.get(f'groups/{workspace_id}/datasets/{dataset_id}/refreshes?$top=1',
                      action='Failed to retrieve refresh history')
    refreshes = data.get('value', [])
    if not refreshes:
        return 'Never', None
    # Status 'Unknown' means in progress, endTime is missing then
    return refreshes[0].get('status'), refreshes[0].get('endTime')


def trigger_refresh(client, workspace_id, dataset_id, dataset_name):
    try:
        client.post(f'groups/{workspace_id}/datasets/{dataset_id}/refreshes',
                    action=f'Failed to trigger refresh for dataset "{dataset_name}"')
    except PowerBIError as e:
        if e.status_code == 429:
            # Shared capacity allows 8 refreshes per day, scheduled ones included
            print(f'Dataset "{dataset_name}" refresh limit exceeded. Try again later.')
            return False
        raise
    return True


def refresh_workspaces(client, workspace_ids, only_failed=False, dry_run=False):
    """Refresh datasets in the workspaces. An error in one workspace or dataset does not stop the run.

    only_failed: refresh only datasets whose last refresh has status Failed.
    dry_run: read datasets and history, but do not start refreshes.
    """
    summary = Summary()
    for workspace_id in workspace_ids:
        try:
            datasets = get_datasets(client, workspace_id)
        except PowerBIError as e:
            print(f'Error: {e}')
            summary.failed.append(f'workspace {workspace_id}')
            continue
        for dataset in datasets:
            _refresh_dataset(client, workspace_id, dataset, only_failed, dry_run, summary)
    return summary


def _refresh_dataset(client, workspace_id, dataset, only_failed, dry_run, summary):
    name = dataset['name']
    if is_push_dataset(dataset):
        print(f'Skipping dataset "{name}" as it is a push dataset')
        summary.skipped.append(name)
        return
    try:
        note = ''
        if only_failed:
            status, end_time = last_refresh_status(client, workspace_id, dataset['id'])
            if status != 'Failed':
                print(f'Dataset "{name}" status: {status}. Last refresh end time: {end_time}')
                summary.skipped.append(name)
                return
            note = f' Failed refresh end time: {end_time}'
        if dry_run:
            print(f'Dataset "{name}" would be refreshed.{note}')
            summary.triggered.append(name)
        elif trigger_refresh(client, workspace_id, dataset['id'], name):
            print(f'Dataset "{name}" refresh triggered.{note}')
            summary.triggered.append(name)
        else:
            summary.failed.append(name)
    except PowerBIError as e:
        print(f'Error processing dataset "{name}": {e}')
        summary.failed.append(name)
    except Exception:
        print(f'Error processing dataset "{name}":')
        traceback.print_exc()
        summary.failed.append(name)
