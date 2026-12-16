"""游戏中心任务 URL 解析回归（全部离线模拟，不访问真实账号）。"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_QDJob_MODULE_DIR = str(Path(__file__).resolve().parents[1] / "QDjob")
sys.path.append(_QDJob_MODULE_DIR)
from QDjob.QDjob import (
    QidianClient,
    _game_request_url,
    _resolve_game_parameters,
)
sys.path.remove(_QDJob_MODULE_DIR)


class FakeResponse:
    def __init__(self, status_code=200, headers=None, payload=None, cookies=None, text=""):
        self.status_code = status_code
        self.headers = headers or {}
        self.payload = payload
        self.cookies = cookies or {}
        self.text = text

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, redirect="", region_games=None, region_status=200):
        self.redirect = redirect
        self.region_games = region_games if region_games is not None else ["201657", "201796"]
        self.region_status = region_status
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if "i-game.qidian.com" in url:
            return FakeResponse(302, {"Location": self.redirect})
        if "/home/game/getGameRegionGameList" in url:
            if self.region_status != 200:
                return FakeResponse(self.region_status)
            return FakeResponse(200, payload={
                "code": 0,
                "data": {"gameList": [{"gameId": item, "iType": "1"} for item in self.region_games]},
            })
        raise AssertionError("unexpected URL: " + url)


def make_client(session):
    client = object.__new__(QidianClient)
    client.session = session
    client.config = SimpleNamespace(user_agent="test-ua", cookies={"sample": "1"})
    return client


def test_deep_links_convert_to_https():
    assert _game_request_url("qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3") == (
        "https://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3"
    )
    assert _game_request_url("qdgame://qdgame.qidian.com/x?partnerid=1") == "https://qdgame.qidian.com/x?partnerid=1"
    direct = "https://qdgame.qidian.com/game/201796?partnerid=3233"
    assert _game_request_url(direct) == direct


def test_new_redirect_uses_partner_id_and_region_game_list():
    session = FakeSession(redirect="https://qdgame.qidian.com/game/region/6?partnerId=3235")
    client = make_client(session)
    resolved, error = client.resolve_game_center_target(
        "qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1
    )
    assert resolved == ("201796", "3235")
    assert error == ""
    assert session.calls[0][0].startswith("https://i-game.qidian.com/")
    assert session.calls[0][1]["allow_redirects"] is False
    assert "/home/game/getGameRegionGameList" in session.calls[1][0]
    assert session.calls[1][1]["params"]["type"] == "6"


def test_region_list_without_default_uses_first_listed_game():
    session = FakeSession(redirect="https://qdgame.qidian.com/game/region/6?partnerId=3235", region_games=["201657", "201852"])
    resolved, error = make_client(session).resolve_game_center_target(
        "qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1
    )
    assert (resolved, error) == (("201657", "3235"), "")


def test_region_list_failure_falls_back_only_for_confirmed_region_six():
    session = FakeSession(redirect="https://qdgame.qidian.com/game/region/6?partnerId=3235", region_status=500)
    resolved, error = make_client(session).resolve_game_center_target(
        "qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1
    )
    assert (resolved, error) == (("201796", "3235"), "")

    session = FakeSession(redirect="https://qdgame.qidian.com/game/region/7?partnerId=3235", region_status=500)
    resolved, error = make_client(session).resolve_game_center_target(
        "qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1
    )
    assert resolved is None and error == "游戏中心任务URL错误"


def test_legacy_direct_urls_still_work():
    assert _resolve_game_parameters("https://qdgame.qidian.com/game/201796?partnerid=3233", 1) == ("201796", "3233")
    assert _resolve_game_parameters("https://qdgame.qidian.com/game/201900?PartnerId=3233", 2) == ("201900", "3233")
    # 旧版“当日玩游戏10分钟”只要求 partnerid、没有 /game/<id> 时仍沿用固定游戏。
    assert _resolve_game_parameters("https://qdgame.qidian.com/game/region/6?partnerId=3235", 1) == ("201796", "3235")


def test_id_and_pt_are_not_mistaken_for_game_or_partner_id():
    assert _resolve_game_parameters("https://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1) is None
    assert _resolve_game_parameters("", 1) is None


def test_first_play_task_requires_direct_game_path():
    assert _resolve_game_parameters("https://qdgame.qidian.com/game/region/6?partnerId=3235", 2) is None
    assert _resolve_game_parameters("https://qdgame.qidian.com/game/201796?partnerId=3235", 2) == ("201796", "3235")


def test_missing_redirect_location_reports_conversion_failure():
    session = FakeSession(redirect="")
    resolved, error = make_client(session).resolve_game_center_target(
        "qdreader://i-game.qidian.com/Qidian/Location/AdProp?id=351192&pt=3", 1
    )
    assert resolved is None
    assert error == "游戏中心任务URL转换失败"


def test_failed_game_heartbeat_does_not_claim_reward(monkeypatch):
    class HeartbeatSession:
        def get(self, url, **kwargs):
            if url.endswith("/home/statistic/track"):
                return FakeResponse(
                    payload={"code": 0, "msg": "tracked"},
                    cookies={"PHESSID": "synthetic-session"},
                )
            if url.endswith("/home/log/heartbeat"):
                return FakeResponse(payload={"code": 1, "data": None})
            raise AssertionError(f"unexpected URL: {url}")

    client = make_client(HeartbeatSession())
    client.get_adv_job = lambda: {
        "Data": {
            "MoreRewardTab": {
                "TaskList": [{
                    "Title": "当日玩游戏10分钟",
                    "IsFinished": 0,
                    "IsReceived": 0,
                    "ActionUrl": "https://qdgame.qidian.com/game/201796?partnerid=3233",
                    "TaskId": "synthetic-task",
                    "Total": 60,
                    "Process": 0,
                }]
            }
        }
    }
    client.resolve_game_center_target = lambda *_args: (("201796", "3233"), "")
    claim_calls = []
    client.do_adv_job = lambda task_id: claim_calls.append(task_id) or {"status": "success"}
    monkeypatch.setattr("QDjob.QDjob.time.sleep", lambda _seconds: None)

    result = client.do_game()

    assert result["status"] == "failed"
    assert claim_calls == []
