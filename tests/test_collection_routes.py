from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.server import error_codes as errors
from app.server.deps import get_current_user, get_services
from app.server.routers import douyin


class FakeCollections:
    def __init__(self, result):
        self.calls = []
        self.result = result
        self.set_schedule = AsyncMock()
        self.uploads = SimpleNamespace(action=AsyncMock(return_value=result))

    async def status(self, offset, limit):
        return {'offset': offset, 'limit': limit, 'history': []}

    def action(self, action, services, cookie, proxy):
        self.calls.append((action, cookie))
        return self.result


class FakeSettings:
    user_config = {}

    def __init__(self, cookie=''):
        self.cookie = cookie

    def get_cookies_value(self, key):
        return self.cookie


def make_client(cookie='', result=True):
    app = FastAPI()
    app.include_router(douyin.router)
    services = SimpleNamespace(settings_config=FakeSettings(cookie), collections=FakeCollections(result))
    app.dependency_overrides[get_current_user] = lambda: 'admin'
    app.dependency_overrides[get_services] = lambda: services
    return TestClient(app), services.collections


def test_115_controls_do_not_require_douyin_login():
    client, collections = make_client()
    for action in ('enable', 'pause', 'resume'):
        assert client.post(f'/api/douyin/collections/upload/{action}').status_code == 200
        collections.uploads.action.assert_awaited_with(action)
    assert client.post('/api/douyin/collections/upload/delete').status_code == 422
    client, _ = make_client(result=False)
    assert client.post('/api/douyin/collections/upload/enable').status_code == 409


def test_collection_schedule_validation_and_disabling_without_cookie():
    url = '/api/douyin/collections/schedule'
    body = {'enabled': True, 'interval_minutes': 60}
    client, collections = make_client()
    assert client.put(url, json=body).status_code == 400
    assert client.put(url, json=dict(body, enabled=False)).status_code == 200
    collections.set_schedule.assert_awaited_once_with(False, 60)
    client, collections = make_client(cookie='sessionid=test')
    for invalid in (4, 10081, 5.5, '10'):
        assert client.put(url, json=dict(body, interval_minutes=invalid)).status_code == 422
    assert client.put(url, json=body).status_code == 200
    collections.set_schedule.assert_awaited_once_with(True, 60)


def test_collection_status_and_actions_forward_arguments():
    client, collections = make_client(cookie='sessionid=test')
    response = client.get('/api/douyin/collections?offset=20&limit=10')
    assert response.status_code == 200
    assert response.json()['offset'] == 20
    assert collections.calls == []
    for action in ('full', 'incremental', 'pause', 'resume'):
        response = client.post(f'/api/douyin/collections/{action}')
        assert response.status_code == 200
        assert collections.calls[-1] == (action, 'sessionid=test')


def test_collection_actions_reject_missing_cookie_except_pause():
    client, collections = make_client(cookie='')
    for action in ('full', 'incremental', 'resume'):
        response = client.post(f'/api/douyin/collections/{action}')
        assert response.status_code == 400
        assert response.json()['detail'] == errors.DOUYIN_COOKIE_MISSING
    response = client.post('/api/douyin/collections/pause')
    assert response.status_code == 200
    assert collections.calls == [('pause', '')]


def test_collection_action_conflict_and_invalid_action():
    client, _ = make_client(cookie='sessionid=test', result=False)
    response = client.post('/api/douyin/collections/resume')
    assert response.status_code == 409
    assert response.json()['detail'] == 'err.collectionConflict'
    response = client.post('/api/douyin/collections/delete')
    assert response.status_code == 422
