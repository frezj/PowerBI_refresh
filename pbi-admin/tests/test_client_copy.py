from pathlib import Path

import pytest

import pbi_admin.client

ROOT_CLIENT = Path(__file__).resolve().parents[2] / 'pbi_client.py'


def code_without_docstring(path):
    # Module docstring is the first """...""" block
    return Path(path).read_text(encoding='utf-8').split('"""', 2)[2]


def test_client_is_same_as_root_copy():
    if not ROOT_CLIENT.exists():
        pytest.skip('pbi_client.py from the repo root is not available')
    assert code_without_docstring(pbi_admin.client.__file__) == code_without_docstring(ROOT_CLIENT), \
        'pbi_admin/client.py and pbi_client.py differ, apply the same change to both'
