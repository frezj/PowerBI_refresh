import pytest
import responses

from pbi_admin.client import PowerBIClient


@pytest.fixture
def api():
    # Fails the test if a registered call was not made
    with responses.RequestsMock() as rsps:
        yield rsps


@pytest.fixture
def client():
    # No real waits in tests
    return PowerBIClient(lambda: 'test-token', sleep=lambda seconds: None)
