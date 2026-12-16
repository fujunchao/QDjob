"""真实 core.Login 的响应判定与 getborgus/getsignature/getibex_byibex 预言机回归（全部模拟网络）。

依赖源码树里的闭源登录组件，不属于离线发行白名单。
"""

from pathlib import Path

import pytest

from core import Login, enctrypt_qidian as crypto
# ==================== 真实 core.Login 的响应判定回归（全部模拟网络）====================

class FakeResponse:
    def __init__(self, body=None, status_code=200, invalid_json=False):
        self.body = body
        self.status_code = status_code
        self.invalid_json = invalid_json

    def json(self):
        if self.invalid_json:
            raise ValueError("not json")
        return self.body


def phone_with(body=None, status_code=200, invalid_json=False):
    inst = Login.QDLogin_PhoneCode("13800138000")
    inst.session.post = lambda *args, **kwargs: FakeResponse(body, status_code, invalid_json)
    return inst


def password_with(body=None, status_code=200):
    inst = Login.QDLogin_Password("demo-account", "demo-password")
    inst.session.post = lambda *args, **kwargs: FakeResponse(body, status_code)
    return inst


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"code": 0, "data": {"nextAction": 0, "sessionKey": "sk"}}, "ok"),
        ({"code": "0", "data": {"nextAction": "0", "sessionKey": "sk"}}, "ok"),
        ({"returnCode": "0", "returnMessage": "ok", "sessionKey": "sk"}, "ok"),
        ({"code": 0, "data": {"nextAction": 11, "sessionKey": "sk"}}, "captcha"),
        ({"code": 0, "data": {"nextAction": "11", "sessionKey": "sk"}}, "captcha"),
        ({"code": 0, "data": {"nextAction": "captcha", "sessionKey": "sk"}}, "captcha"),
        ({"code": 0, "data": {"nextAction": 3, "sessionKey": "sk"}}, None),
        ({"code": 0, "data": {"nextAction": "NEW_STEP", "sessionKey": "sk"}}, None),
        ({"code": 0, "data": {"nextAction": False, "sessionKey": "sk"}}, None),
        ({"code": 0, "data": {"nextAction": True, "sessionKey": "sk"}}, None),
        ({"code": False, "data": {"nextAction": 0}}, None),
        ({"code": True, "data": {"nextAction": 0}}, None),
        ({"code": 1, "data": {"nextAction": 0}}, None),
        ({"code": 0, "returnCode": 1, "data": {"nextAction": 0}}, None),
        ({"returnCode": "True", "nextAction": 0}, None),
        ([], None),
    ],
)
def test_ptlogin_response_requires_exact_zero_code_and_known_action(body, expected):
    action, _, _ = Login._parse_api_response(body)
    assert action == expected


@pytest.mark.parametrize("action", [1, 3, 42, "NEW_STEP", "sendphonecode", False, True, {"x": 1}, [1]])
def test_unknown_next_action_is_failure_at_every_consumer(action):
    body = {"code": 0, "data": {"nextAction": action, "sessionKey": "sk"}}
    assert phone_with(body).send_phonecode()[0] is False
    assert phone_with(body).check_phonecode("sk", "123456") is False
    assert password_with(body).static_login()[0] is False
    assert password_with(body).login_with_captcha("sk", "human", "ticket") is False


@pytest.mark.parametrize("action", [0, "0", None, ""])
def test_explicit_success_action_is_accepted(action):
    body = {"code": 0, "data": {"nextAction": action, "sessionKey": "sk"}}
    assert phone_with(body).send_phonecode() == (True, "sk")
    assert phone_with(body).check_phonecode("sk", "123456") is True
    assert password_with(body).static_login() == (True, "")
    assert password_with(body).login_with_captcha("sk", "human", "ticket") is True


def test_captcha_action_is_not_treated_as_verified_login():
    body = {"code": 0, "data": {"nextAction": 11, "sessionKey": "sk"}}
    assert phone_with(body).send_phonecode() == ("captcha", "sk")
    assert phone_with(body).check_phonecode("sk", "123456") is False
    assert password_with(body).static_login() == ("captcha", "sk")
    assert password_with(body).login_with_captcha("sk", "human", "ticket") is False


@pytest.mark.parametrize("status_code", [400, 500])
def test_login_consumers_reject_non_success_http_status(status_code):
    body = {"code": 0, "data": {"nextAction": 0, "sessionKey": "sk"}}
    assert phone_with(body, status_code).send_phonecode()[0] is False
    assert phone_with(body, status_code).check_phonecode("sk", "123456") is False
    assert password_with(body, status_code).static_login()[0] is False
    assert password_with(body, status_code).login_with_captcha("sk", "human", "ticket") is False


@pytest.mark.parametrize(
    ("body", "status_code", "invalid_json", "cookies", "expected"),
    [
        ({"r": False}, 200, False, (), False),
        ({"code": False}, 200, False, (), False),
        ({"r": True}, 200, False, (), False),
        ({"r": 0, "code": 1}, 200, False, (), False),
        ({"r": 1, "code": 1}, 200, False, (("ywkey", "k"),), False),
        ({"r": 1, "code": 1}, 200, False, (("ywguid", "g"),), False),
        ({"r": 1, "code": 1}, 200, False, (("ywkey", "k"), ("ywguid", "g")), False),
        ({"message": "ok"}, 200, False, (("ywkey", "k"), ("ywguid", "g")), False),
        ({"r": 0}, 200, False, (), True),
        ({"code": "0"}, 200, False, (), True),
        ({"r": 0}, 500, False, (), False),
        ({"r": 0}, 500, False, (("ywkey", "k"), ("ywguid", "g")), False),
        ({}, 200, True, (("ywkey", "k"), ("ywguid", "g")), False),
    ],
)
def test_druidv6_success_needs_strict_response_not_bare_cookies(
    body, status_code, invalid_json, cookies, expected
):
    inst = Login.QDLogin_PhoneCode("13800138000")
    for name, value in cookies:
        inst.session.cookies.set(name, value)
    inst.session.post = lambda *args, **kwargs: FakeResponse(body, status_code, invalid_json)
    assert inst.login_druidv6() is expected


def test_druidv6_fallback_requires_prior_confirmed_login_and_both_cookies():
    inst = Login.QDLogin_PhoneCode("13800138000")

    def verified_post(*args, **kwargs):
        inst.session.cookies.set("ywkey", "private-key")
        inst.session.cookies.set("ywguid", "private-guid")
        return FakeResponse({"code": 0, "data": {"nextAction": 0, "sessionKey": "sk"}})

    inst.session.post = verified_post
    assert inst.check_phonecode("sk", "123456") is True

    # 已知 druidv6 请求体未复现，接口失败时只能复用刚才严格确认的登录态。
    inst.session.post = lambda *args, **kwargs: FakeResponse({"r": 1, "code": 1})
    assert inst.login_druidv6() is True
    inst.session.cookies.clear()
    assert inst.login_druidv6() is False


def test_unconfirmed_or_unknown_action_never_enables_cookie_fallback():
    # 仅响应成功但没拿到会话 cookie：不算确认。
    inst = phone_with({"code": 0, "data": {"nextAction": 0, "sessionKey": "sk"}})
    assert inst.check_phonecode("sk", "123456") is True
    inst.session.post = lambda *args, **kwargs: FakeResponse({"r": 1})
    assert inst.login_druidv6() is False


def test_ptlogin_checkstatus_requires_http_ok_and_exact_zero_code():
    assert phone_with({"returnCode": "0"}).ptlogin_checkstatus() is True
    assert phone_with({"returnCode": 0}).ptlogin_checkstatus() is True
    assert phone_with({"returnCode": "0"}, 500).ptlogin_checkstatus() is False
    for value in (True, False, "True", "true", 1, "1", None):
        assert phone_with({"returnCode": value}).ptlogin_checkstatus() is False

    # 未知 nextAction 即使响应里带了 cookie，也不能记为已确认。
    inst = Login.QDLogin_PhoneCode("13800138000")

    def uncertain_post(*args, **kwargs):
        inst.session.cookies.set("ywkey", "k")
        inst.session.cookies.set("ywguid", "g")
        return FakeResponse({"code": 0, "data": {"nextAction": 99, "sessionKey": "sk"}})

    inst.session.post = uncertain_post
    assert inst.check_phonecode("sk", "123456") is False
    inst.session.post = lambda *args, **kwargs: FakeResponse({"r": 1})
    assert inst.login_druidv6() is False


# ==================== 已复现加密能力：上游 v1.4.5 预言机回归 ====================

# ==================== getborgus：上游 v1.4.5 预言机回归 ====================

def test_getborgus_matches_upstream_v1_4_5_oracle_vectors():
    # 隔离的 QDjob v1.4.5 预言机返回；qid 用测试值，不含真实账号信息。
    vectors = [
        ("111", {}, "1656", "qidX", "b2a7232bde4567a6b624c57572ac7130"),
        ("222", {"Foo": "Bar Baz", "b": 2, "a": None, "num": 123, "uni": "中文", "sym": "a b&c=d/%"}, "1656", "qidX", "76025c25e83cca3828e93c89da3dc9ce"),
        ("333", {"tstamp": "999", "versioncode": "888", "qimei": "X", "clienttype": "9"}, "1656", "qidX", "d572cf6e4077876b4349630a42f622c2"),
        ("444", {"APPID": "AbC", "Xy": "Z"}, "1656", "qidX", "4a7ca3985282094825242828a1dc4729"),
        ("555", {"ids": [1, 2], "ok": True}, "1656", "qidX", "0fc752ebea8af82c55be95b3543f0b20"),
        ("555", {"Foo": "Bar Baz", "a": None, "sym": "a b&c=d/%"}, "1656", "qidX", "5bd84ae54d04f79408d6d489a7b31136"),
    ]
    for ts, data, versioncode, qid, expected in vectors:
        assert crypto.getborgus(ts, data, versioncode, qid) == expected


def test_encrypt_borgus_reproduces_upstream_hash_chain():
    vectors = {
        "": "9efa63c861315d4b21433245d81c2ec1",
        "abc": "88b38d03cda9eae9bbe0b69071d49979",
        "hello": "49fbf1a34c52a6929621d7547f2ca1ae",
        "0123456789": "c0ef919973e24af87f8c8824385ba293",
    }
    for text, expected in vectors.items():
        assert crypto.encrypt_borgus(text) == expected

    assert crypto.calc_crc(b"abc") == 891568578
    assert crypto.calc_index(940956560) == 2


def test_getsignature_matches_upstream_v1_4_5_oracle_vectors():
    # 隔离的 QDjob v1.4.5 预言机返回；qid 用测试值，不含真实账号信息。
    vectors = {
        "0": "d6euRSCPrKtoKYqLpE18qQ==",
        "1": "d6euRSCPrKtoKYqLpE18qQ==",
        "999": "d6euRSCPrKtoKYqLpE18qQ==",
        "1000": "d6euRSCPrKtXNzxizecJrg==",
        "1001": "d6euRSCPrKtXNzxizecJrg==",
        "1999": "d6euRSCPrKtXNzxizecJrg==",
        "2000": "d6euRSCPrKvSFCIOZuoy1Q==",
        "1797329212000": "d6euRSCPrKtOz5ZMI5J6gjVzAookKZqL",
        "1797329212999": "d6euRSCPrKtOz5ZMI5J6gjVzAookKZqL",
        "1797329212424": "d6euRSCPrKtOz5ZMI5J6gjVzAookKZqL",
    }
    for ts, expected in vectors.items():
        assert crypto.getsignature(ts, "qidX") == expected
    assert crypto.getsignature(1797329212424, "qidX") == vectors["1797329212424"]
    assert crypto.decode_signature(vectors["1797329212424"]) == "qidX|qidX|1797329212|"


def test_ibex_encode_decode_matches_upstream_v1_4_5_oracle_vectors():
    # 隔离的 QDjob v1.4.5 预言机返回；纯测试明文，不含真实设备信息。
    # 覆盖 AD / DA / AA / DD 四种 AES/DES 双轮组合。
    vectors = {
        "": "y7I2MvselQStoRVCShmbKAiCKYQaksIOOWVmYTYzYzg2MTMxNWQ0YjIxNDMzMjQ1ZDgxYzJlYzE=",
        "test": "eWdO_2mM21pX30QIa1zFjGJhM2U5MjAwNjE2M2RkMDE5NWViMjA5NmNjNzMxZTkx",
        "12345678": "Jh0RTEa3Uc4YIOWy9Hm5ZFfAT1QPRydqM4Y8mXbkDd43MjFmNGI2ZWZkZTVmZTJmNGQyYTQyNTQ0YTc1NWJjMQ==",
        "hello": "V4c5l3adR53Y0OcDrwvDQTQ5ZmJmMWEzNGM1MmE2OTI5NjIxZDc1NDdmMmNhMWFl",
        "A" * 20: "2E3bng4wkFxuiWyFjlKtMDbjpxmHZ5yi2UWLNnNt4g0wMjY5MGQwMjhmNDE4YzE4OTAyY2FhOThhNjFjZDNkMg==",
        "d": "16Vgtijf8TTFdYlnYjGvQDEzYzYyMTViMjVkN2E2MzhlMDNkYjNlMDZkMmQxZmU1",
    }
    for plain, expected in vectors.items():
        assert crypto.encode_ibex(plain) == expected
        assert crypto.decode_ibex(expected) == plain

    synthetic = "3Dn2GFPBt28aI3JJxuOhetz4OaZoAYJhMTMyOWU1NTdiZWM3MGJmMjcwYzU0Nzk2NDY5YjA5M2Y="
    assert crypto.decode_ibex(synthetic) == "1|123|foo|bar"


def test_getibex_byibex_refreshes_second_field_like_upstream_oracle():
    synthetic = "3Dn2GFPBt28aI3JJxuOhetz4OaZoAYJhMTMyOWU1NTdiZWM3MGJmMjcwYzU0Nzk2NDY5YjA5M2Y="
    vectors = {
        "0": "sVRjevSbwZ0cVjSJiSl1kdu68M4We-SbM2Y5MGFiNmQ2YTM0YTRmZmQyZmUyYmIzMzRhZWE4MGM=",
        "999": "hdRvMgrkkrE2q82MePYx_pHTK_qGqK7PMDE5OGU5ODk2MDViOGRkZmNmZDllY2JmNjJhMzNmNzE=",
        "1797329600000": "sYWC1qCzQFTDGRWSlCNpsYYSMZKVdb-BfmN9I36VFK5T-gg43lhw2TQyYWIxNzI2MzdmMmVlZWZlOWE2MjMwZmFjNTgzYzgx",
    }
    for ts, expected in vectors.items():
        assert crypto.getibex_byibex(ts, synthetic) == expected
    assert crypto.decode_ibex(vectors["1797329600000"]) == "1|1797329600000|foo|bar"


def test_repository_crypto_module_copies_stay_identical():
    root = Path(__file__).resolve().parents[1]
    main = (root / "QDjob" / "enctrypt_qidian.py").read_bytes()
    editor = (root / "QDjob_editor" / "core" / "enctrypt_qidian.py").read_bytes()
    assert main == editor
