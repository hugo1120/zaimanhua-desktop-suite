import hashlib

import requests

from zaimanhua.services.api import ZaimanhuaAPI


class DummyResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.text = text
        self.status_code = status_code
        self.encoding = "utf-8"


class JsonResponse:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, handler):
        self.headers = {}
        self.calls = []
        self._handler = handler

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self._handler(url, **kwargs)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self._handler(url, **kwargs)


def test_search_web_scrape_extracts_author_from_html(monkeypatch):
    html = """
    <html>
      <body>
        <ul>
          <li>
            <a href="/details/60131"><img src="https://example.com/cover.jpg" /></a>
            <p class="title"><a href="/details/60131" title="平屋小品">平屋小品</a></p>
            <p class="auth">真造圭伍</p>
            <p class="newPage">最新：第82话</p>
          </li>
        </ul>
      </body>
    </html>
    """

    api = ZaimanhuaAPI()
    monkeypatch.setattr(api.session, "get", lambda *args, **kwargs: DummyResponse(html))

    results = api.search_web_scrape("平屋小品")

    assert results == [
        {
            "title": "平屋小品",
            "id": "60131",
            "author": "真造圭伍",
            "source": "web",
        }
    ]


def test_search_api_uses_current_search_index_endpoint():
    api = ZaimanhuaAPI()

    def handler(url, **kwargs):
        assert "search/index" in url
        return JsonResponse(
            {
                "errno": 0,
                "data": {
                    "list": [
                        {
                            "id": 43395,
                            "comic_id": 0,
                            "title": "下垂眼小剧场",
                            "authors": "王小立",
                            "cover": "https://example.com/cover.jpg",
                            "status": "连载中",
                        }
                    ]
                },
            }
        )

    api.session = FakeSession(handler)

    results = api.search_api("下垂眼")

    assert results == [
        {
            "title": "下垂眼小剧场",
            "id": "43395",
            "author": "王小立",
            "source": "api",
            "status": "连载中",
            "cover_url": "https://example.com/cover.jpg",
        }
    ]
    assert "source=0" in api.session.calls[0][1]


def test_search_api_falls_back_to_mobile_same_origin_path():
    api = ZaimanhuaAPI()

    def handler(url, **kwargs):
        if "v4api.zaimanhua.com" in url:
            raise requests.exceptions.RequestException("blocked")
        if "m.zaimanhua.com/api/app/v1/search/index" in url:
            return JsonResponse(
                {
                    "errno": 0,
                    "data": {
                        "list": [
                            {
                                "id": 89684,
                                "comic_id": 0,
                                "title": "下垂眼小剧场",
                                "authors": "王小立",
                                "cover": "https://example.com/cover.jpg",
                                "status": "已完结",
                            }
                        ]
                    },
                }
            )
        raise AssertionError(f"unexpected url: {url}")

    api.session = FakeSession(handler)

    results = api.search_api("下垂眼")

    assert [item["id"] for item in results] == ["89684"]
    assert any("m.zaimanhua.com/api/app/v1/search/index" in call[1] for call in api.session.calls)


def test_search_dynamic_no_longer_calls_dead_web_scraper(monkeypatch):
    api = ZaimanhuaAPI()
    monkeypatch.setattr(api, "search_api", lambda keyword: [])
    called = []
    monkeypatch.setattr(api, "search_web_scrape", lambda keyword: called.append(keyword) or [])

    assert api.search_dynamic("不存在的作品") == []
    assert called == []


def test_login_falls_back_to_mobile_same_origin_path():
    api = ZaimanhuaAPI()

    def handler(url, **kwargs):
        if "account-api.zaimanhua.com" in url:
            raise requests.exceptions.SSLError("handshake failed")
        assert "m.zaimanhua.com/lpi/v1/login/passwd" in url
        return JsonResponse({"errno": 0, "data": {"user": {"token": "token-from-mobile"}}})

    api.session = FakeSession(handler)

    assert api.login("hugo", "secret") is True
    assert api.token == "token-from-mobile"
    post_calls = [call for call in api.session.calls if call[0] == "POST"]
    assert post_calls[0][2]["data"]["passwd"] == hashlib.md5(b"secret").hexdigest()


def test_login_tries_mobile_when_primary_endpoint_rejects_request():
    api = ZaimanhuaAPI()

    def handler(url, **kwargs):
        if "account-api.zaimanhua.com" in url:
            return JsonResponse({"errno": 1, "errmsg": "参数错误", "data": {}})
        return JsonResponse({"errno": 0, "data": {"user": {"token": "token-from-mobile"}}})

    api.session = FakeSession(handler)

    assert api.login("hugo", "secret") is True
    assert api.token == "token-from-mobile"
    assert sum(1 for call in api.session.calls if call[0] == "POST") == 2
