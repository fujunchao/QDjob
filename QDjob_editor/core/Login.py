# coding: utf-8
"""起点账号登录实现（对应上游闭源模块 core/Login.py）。

逆向来源：janiquiz/qdjob:v1.4.5 镜像内的 Nuitka 二进制常量表（2026-12-14）。
已与上游逐字节验证的部分：
  · signature = encode_signature(qid, qidth, ts)     —— 5/5 与上游完全一致
  · password  = encrypt_password(明文)                —— RSA-1024 / PKCS#1 v1.5，上限 117 字节

ibex 说明：上游由闭源 Sora 设备指纹 / libnib 生成。2026-12-15 已复现编码层（encode_ibex / decode_ibex / getibex_byibex：双轮 AES/DES-CBC + borgus），可用抓包 ibex 在每次请求时更新 ts 后重编码；从设备信息从零生成 getibex 仍未复现。
按上游产品设计，ibex 是「一次抓取、长期复用」的设备指纹，因此这里支持三种来源：
  1) device["ibex"] 直接给
  2) device["ibex_template"] 模板，含 {TS}/{VER} 占位符，运行时替换
  3) 都缺省时留空（上游服务端对部分接口校验较松，真机验收时再补）
"""

import json
import os
import random
import time

import requests

try:  # 包内相对导入
    from . import enctrypt_qidian as _eq
except ImportError:  # 直接以脚本方式运行
    import enctrypt_qidian as _eq

# ==================== 常量（来自上游二进制）====================
AREAID = "30"
APPID = "12"
SOURCE = "1000009"
RETURNURL = "http://www.qidian.com"
REFERER = "http://android.qidian.com"
AUTOTIME = "30"
UA_OKHTTP = "okhttp/3.12.6"

URL_SEND_PHONECODE = "https://ptlogin.yuewen.com/sdk/sendphonecode"
URL_PHONECODE_LOGIN = "https://ptlogin.yuewen.com/sdk/phonecodelogin"
URL_CHECK_STATUS = "https://ptlogin.yuewen.com/sdk/checkstatus"
URL_LOGOUT = "https://ptlogin.yuewen.com/sdk/logout"
URL_STATIC_LOGIN = "https://ptlogin6.qidian.com/sdk/staticlogin"
URL_CHECKCODELOGIN = "https://ptlogin6.qidian.com/sdk/checkcodelogin"
URL_DRUIDV6_LOGIN = "https://druidv6.if.qidian.com/argus/api/v2/user/login"

_DEFAULT_IBEX = ""

# ptlogin 的 nextAction：11 = 需要腾讯图形验证码（TCaptcha）
NEXT_ACTION_CAPTCHA = 11
API_RESULT_OK = "ok"
API_RESULT_CAPTCHA = "captcha"


def _is_exact_zero(value):
    """只接受整数 0 或字符串 "0"，拒绝 False、0.0、"false" 等松散真值。"""
    return (type(value) is int and value == 0) or (type(value) is str and value == "0")


def _http_ok(resp):
    status = getattr(resp, "status_code", None)
    return type(status) is int and 200 <= status < 300


def _zero_fields_match(body, keys):
    """响应中出现的所有指定字段都必须严格为 0；缺失或冲突均不算成功。"""
    present = [key for key in keys if key in body]
    return bool(present) and all(_is_exact_zero(body[key]) for key in present)


# ==================== 资源与设备数据 ====================
def _resource_path(name):
    """在包目录及其上一级查找资源文件。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (here, os.path.dirname(here)):
        path = os.path.join(base, name)
        if os.path.exists(path):
            return path
    return os.path.join(here, name)


_LOGIN_DATA = None


def load_login_data():
    """读取内置设备数据（login_data.json）。"""
    global _LOGIN_DATA
    if _LOGIN_DATA is None:
        with open(_resource_path("login_data.json"), "r", encoding="utf-8") as f:
            _LOGIN_DATA = json.load(f)
    return _LOGIN_DATA


def get_random_phone():
    """随机生成一份设备信息（对应上游 get_random_phone）。"""
    data = load_login_data()
    phone = dict(random.choice(data["phone_data"]))
    resolution = dict(random.choice(data["resolution"]))
    security = data["phone_security"]
    qidnum = int(security.get("qidnum") or 36)
    template = security.get("qid_%d" % qidnum) or security.get("qid_36") or ""
    if isinstance(template, list):
        template = random.choice(template)
    qid = "%032x%04x" % (random.getrandbits(128), random.getrandbits(16))
    return {
        "android_id": "%016x" % random.getrandbits(64),
        "android_version": random.choice([11, 12, 13, 14]),
        "app_data": dict(random.choice(data["app_data"])),
        "build_id": "%s.%s" % ("TKQ1", "%06d.%03d" % (random.getrandbits(20), random.getrandbits(10))),
        "jpush_id": "%016x" % random.getrandbits(64),
        "phone_data": phone,
        "phone_security": {"qidnum": qidnum, "qid_%d" % qidnum: template,
                           "qid_36_over": security.get("qid_36_over")},
        "qid": qid,
        "qidth": qid,
        "resolution": resolution,
    }


def _version_triplet(device):
    app = device.get("app_data") or {}
    return (str(app.get("version") or ""), str(app.get("versioncode") or ""),
            str(app.get("sdkversion") or ""))


def _osversion(device):
    version, versioncode, _ = _version_triplet(device)
    return "Android%s_%s_%s" % (device.get("android_version"), version, versioncode)


# ==================== 登录基类 ====================
class QDLoginBase:
    """上游 QDLoginBase 的等价实现。"""

    def __init__(self):
        self.session = requests.Session()
        self.device = {}
        self.cookies = {}
        self.user_agent = ""
        self.ibex = _DEFAULT_IBEX
        self.qid = ""
        self.qidth = ""
        self.ts = int(time.time())
        # 仅在登录接口严格确认成功、且会话同时拿到 ywkey/ywguid 后置真。
        self._login_confirmed = False

    # ---------- 设备 ----------
    def init_device_info(self, device):
        """装载设备信息；缺少必需字段时返回 False。"""
        if not isinstance(device, dict) or not device:
            return False
        for key in ("qid", "qidth", "phone_data", "app_data"):
            if not device.get(key):
                return False
        self.device = json.loads(json.dumps(device))
        self.qid = str(self.device.get("qid") or "")
        self.qidth = str(self.device.get("qidth") or self.qid)
        self.ibex = self._resolve_ibex()
        self._login_confirmed = False
        return True

    def _resolve_ibex(self):
        """取 ibex：直接给值 / 模板替换 / 留空。"""
        device = self.device or {}
        raw = device.get("ibex")
        if raw:
            return self._render_ibex_template(raw, int(time.time() * 1000))
        template = device.get("ibex_template")
        if template:
            return self._render_ibex_template(template, int(time.time() * 1000))
        # 兜底：环境变量 QDJOB_IBEX，或包目录下的 ibex.txt（放一次真机抓到的 ibex 即可长期复用）
        env = os.environ.get("QDJOB_IBEX")
        if env:
            return env.strip()
        path = _resource_path("ibex.txt")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except OSError:
                pass
        return _DEFAULT_IBEX

    def _render_ibex_template(self, tmpl, ts):
        """把模板里的 {TS}/{VER} 换成真实时间戳与版本名。"""
        if not tmpl:
            return tmpl
        version, versioncode, _ = _version_triplet(self.device)
        return (tmpl.replace("{TS}", str(ts))
                    .replace("{VER}", version)
                    .replace("{VERSION}", version)
                    .replace("{VERSIONCODE}", versioncode))

    def gener_ibex_over(self, ts):
        """用新的时间戳重新渲染 ibex（对应上游 gener_ibex_over）。"""
        self.ibex = self._resolve_ibex() if not self.device.get("ibex_template") else \
            self._render_ibex_template(self.device["ibex_template"], int(ts))
        return self.ibex

    # ---------- UA ----------
    def gener_user_agent(self):
        """按设备信息拼出 QDReader 的 UA（对应上游 gener_user_agent）。"""
        version, versioncode, _ = _version_triplet(self.device)
        phone = self.device.get("phone_data") or {}
        brand = str(phone.get("brand") or "OnePlus")
        chrome = "109.0.5414.86"
        self.user_agent = (
            "Mozilla/5.0 (Linux; Android %s; %s Build/%s; wv) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Version/4.0 Chrome/%s Mobile Safari/537.36 "
            "QDJSSDK/1.0  QDNightStyle_1  QDReaderAndroid/%s/%s/%s/%s/QDShowNativeLoading"
            % (self.device.get("android_version"), phone.get("model") or "SO-04J",
               self.device.get("build_id") or "", chrome, version, versioncode, SOURCE, brand)
        )
        return self.user_agent

    # ---------- 签名 ----------
    def gener_signature(self, ts=None):
        """ptlogin 的 signature 字段。"""
        return _eq.encode_signature(self.qid, self.qidth, int(ts or time.time()))

    def gener_QDInfo(self, ts=None):
        """druidv6 等接口用的 QDInfo 头。"""
        return _eq.getQDInfo_byQDInfo(int(ts or time.time()), self.device.get("QDInfo") or "")

    # ---------- 请求 ----------
    def _headers(self, extra=None):
        headers = {
            "User-Agent": UA_OKHTTP,
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": REFERER,
        }
        if extra:
            headers.update(extra)
        return headers

    def _common_params(self, device_name=None):
        version, versioncode, sdkversion = _version_triplet(self.device)
        phone = self.device.get("phone_data") or {}
        return {
            "osversion": _osversion(self.device),
            "version": versioncode,
            "sdkversion": sdkversion,
            "devicename": device_name or phone.get("device_name") or "",
            # 上游把品牌大写后与型号拼接：realme + RMX3706 → REALME_RMX3706
            "devicetype": "%s_%s" % (str(phone.get("brand") or "").upper(),
                                     phone.get("model") or ""),
        }

    def post(self, url, data, api_name="", extra_headers=None):
        """统一 POST：拼表单、带 signature/ibex、解析 JSON。"""
        payload = dict(data)
        payload.update(self._common_params())
        payload.setdefault("signature", self.gener_signature())
        if self.ibex:
            payload.setdefault("ibex", self.ibex)
        resp = self.session.post(url, data=payload, headers=self._headers(extra_headers), timeout=30)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        self._sync_cookies()
        return resp, body

    def _sync_cookies(self):
        try:
            self.cookies = {c.name: c.value for c in self.session.cookies}
        except Exception:  # noqa: BLE001
            self.cookies = {}

    def _has_session_cookies(self):
        """登录态所需的两个会话 cookie 必须同时存在且非空。"""
        for name in ("ywkey", "ywguid"):
            value = self.cookies.get(name)
            if not isinstance(value, str) or not value.strip():
                return False
        return True

    def _mark_login_confirmed(self):
        """登录接口已返回明确成功；只有同时拿到会话 cookie 才记为已确认。"""
        self._login_confirmed = bool(self._has_session_cookies())
        return self._login_confirmed

    # ---------- 账号态 ----------
    def login_druidv6(self):
        """登录后换取 druidv6 会话（对应上游 login_druidv6）。

        说明：上游这一步的请求体尚未完全复现（2026-12-14 实测：手机验证码登录拿到的
        ywguid/ywkey 已经可以直接调用 druidv6 接口，返回 200 + 真实昵称）。
        成功判据分两种：
          1) 本接口返回 HTTP 2xx，且 r/code 严格为 0（不接受 False、非零或冲突字段）；
          2) 本接口复现受限而失败时，仅接受此前由手机验证码/密码登录接口严格确认、
             并且当前会话仍有非空 ywkey 与 ywguid 的状态。
        仅凭 cookie 存在、HTTP 200 或非零/布尔标志都不算成功。
        """
        ok = False
        try:
            resp = self.session.post(
                URL_DRUIDV6_LOGIN,
                data={"appId": APPID, "areaId": AREAID, "lang": "cn"},
                headers={"User-Agent": self.user_agent or UA_OKHTTP,
                         "Content-Type": "application/x-www-form-urlencoded"},
                timeout=30,
            )
            if _http_ok(resp):
                body = resp.json()
                ok = isinstance(body, dict) and _zero_fields_match(body, ("r", "code"))
        except Exception:  # noqa: BLE001
            ok = False
        self._sync_cookies()
        if ok:
            self._login_confirmed = True
            return True
        return bool(self._login_confirmed and self._has_session_cookies())

    def ptlogin_checkstatus(self):
        """查询 ptlogin 登录态。"""
        try:
            resp, body = self.post(URL_CHECK_STATUS, {"appid": APPID, "areaid": AREAID,
                                                      "format": "json", "source": SOURCE,
                                                      "ticket": "0", "auto": "1"}, "ptlogin_checkstatus")
        except Exception:  # noqa: BLE001
            return False
        return _http_ok(resp) and isinstance(body, dict) and _is_exact_zero(body.get("returnCode"))

    def logout_ptlogin(self):
        """退出 ptlogin 会话。"""
        try:
            self.post(URL_LOGOUT, {"appid": APPID, "areaid": AREAID, "format": "json"}, "logout_ptlogin")
        except Exception:  # noqa: BLE001
            return False
        return True


def _parse_api_response(body):
    """解析 ptlogin 返回：返回 (result, sessionKey, message)。

    实测线上返回两种形状：
      {"code":0,"data":{"sessionKey":"…","nextAction":11,"imgSrc":"…"},"message":""}
      {"returnCode":"0","returnMessage":"…","nextAction":"…","sessionKey":"…"}

    result 仅三种：
      "ok"      明确成功（nextAction 仅是缺失/None/空串/数字 0/字符串 "0"）
      "captcha" 需要图形验证码（nextAction 是 11/"11"/"captcha"）
      None      失败、格式异常或出现未识别的 nextAction；上层不得当作成功
    """
    if not isinstance(body, dict):
        return None, "", "返回不是 JSON"
    inner = body.get("data") if isinstance(body.get("data"), dict) else {}
    message = body.get("returnMessage") or body.get("message") or ""
    if not isinstance(message, str):
        message = ""
    action = None
    for source in (inner, body):
        for key in ("nextAction", "next_action"):
            if source.get(key) is not None:
                action = source[key]
                break
        if action is not None:
            break
    session_key = inner.get("sessionKey") or body.get("sessionKey") or body.get("sessionkey") or ""
    if not _zero_fields_match(body, ("returnCode", "code")):
        return None, session_key, message
    if action is None or (type(action) is str and action == "") or _is_exact_zero(action):
        return API_RESULT_OK, session_key, message
    if ((type(action) is int and action == NEXT_ACTION_CAPTCHA)
            or (type(action) is str and action in (str(NEXT_ACTION_CAPTCHA), "captcha"))):
        return API_RESULT_CAPTCHA, session_key, message
    return None, session_key, message or "登录返回了未识别的 nextAction"


# ==================== 手机验证码登录 ====================
class QDLogin_PhoneCode(QDLoginBase):
    """上游 QDLogin_PhoneCode 的等价实现。"""

    def __init__(self, phonenum=None):
        super().__init__()
        self.phonenum = phonenum or ""
        self.session_key = ""
        self.captcha_html = ""

    def send_phonecode(self, session_key="", randstr="", ticket=""):
        """发送手机验证码。

        返回 (status, data)：
          status == "captcha" → data 为 sessionKey，需要先过图形验证码
          status == True      → data 为 sessionKey，短信已发出
          status == False     → data 为失败原因
        """
        self._login_confirmed = False
        data = {
            "areaid": AREAID,
            "format": "json",
            "returnurl": RETURNURL,
            "source": SOURCE,
            # ticket 字段始终是 "0"；验证码结果放在 sig / code 里（见下方）
            "ticket": "0",
            "auto": "1",
            "type": "1",
            "appid": APPID,
            "phone": self.phonenum,
            "needRegister": "1",
            "referer": REFERER,
            "autotime": AUTOTIME,
        }
        # 图形验证码结果：sig = TCaptcha ticket，code = randstr（字段名由闭源模块实测得出）
        if session_key:
            data["sessionKey"] = session_key
        if randstr:
            data["code"] = randstr
        if ticket:
            data["sig"] = ticket
        try:
            resp, body = self.post(URL_SEND_PHONECODE, data, "send_phonecode",
                                   {"Cookie": "ywguid=;ywkey=;"})
        except requests.RequestException:
            return False, "网络连接失败，请检查网络"
        if not _http_ok(resp):
            return False, "登录请求失败或返回格式异常"
        action, sk, message = _parse_api_response(body)
        if action == API_RESULT_CAPTCHA:
            self.session_key = sk
            return "captcha", sk
        if action == API_RESULT_OK:
            self.session_key = sk or self.session_key
            return True, self.session_key
        return False, message or "登录请求失败或返回格式异常"

    def check_phonecode(self, session_key, code):
        """校验手机验证码并完成登录。"""
        self._login_confirmed = False
        data = {
            "areaid": AREAID,
            "phonekey": session_key or self.session_key,
            "format": "json",
            "phonecode": code,
            "returnurl": RETURNURL,
            "source": SOURCE,
            "ticket": "0",
            "auto": "1",
            "appid": APPID,
            "phone": self.phonenum,
            "autotime": AUTOTIME,
            "referer": REFERER,
        }
        try:
            resp, body = self.post(URL_PHONECODE_LOGIN, data, "check_phonecode")
        except requests.RequestException:
            return False
        if not _http_ok(resp):
            return False
        action, _, _ = _parse_api_response(body)
        if action != API_RESULT_OK:
            return False
        self._mark_login_confirmed()
        return True

    def main_phonecode(self, code):
        """一步到位：发码 + 校验（无图形验证码时可用）。"""
        status, data = self.send_phonecode()
        if status != True:  # noqa: E712
            return status, data
        return self.check_phonecode(data, code), ""


# ==================== 账号密码登录 ====================
class QDLogin_Password(QDLoginBase):
    """上游 QDLogin_Password 的等价实现。"""

    def __init__(self, account=None, password=None):
        super().__init__()
        self.account = account or ""
        self.password = password or ""

    def static_login(self):
        """账号密码登录。

        返回 (status, data)：status 为 "captcha" 时需要图形验证码，data 为 sessionKey。
        """
        self._login_confirmed = False
        data = {
            "areaid": AREAID,
            "format": "json",
            "returnurl": RETURNURL,
            "source": SOURCE,
            "ticket": "0",
            "username": self.account,
            "auto": "1",
            "appid": APPID,
            "autotime": AUTOTIME,
            "password": _eq.encrypt_password(self.password),
            "referer": REFERER,
        }
        try:
            resp, body = self.post(URL_STATIC_LOGIN, data, "static_login")
        except requests.RequestException:
            return False, "网络连接失败，请检查网络"
        if not _http_ok(resp):
            return False, "登录请求失败或返回格式异常"
        action, sk, message = _parse_api_response(body)
        if action == API_RESULT_CAPTCHA:
            return "captcha", sk
        if action == API_RESULT_OK:
            self._mark_login_confirmed()
            return True, message
        return False, message or "登录失败"

    def login_with_captcha(self, session_key, randstr, ticket):
        """带图形验证码完成登录。"""
        self._login_confirmed = False
        data = {
            "areaid": AREAID,
            "format": "json",
            "returnurl": RETURNURL,
            "source": SOURCE,
            "ticket": "0",
            "loginType": "23",
            "sessionkey": session_key,
            "randstr": randstr,
            "appid": APPID,
            "autotime": AUTOTIME,
            "referer": REFERER,
        }
        try:
            resp, body = self.post(URL_CHECKCODELOGIN, data, "login_with_captcha")
        except requests.RequestException:
            return False
        if not _http_ok(resp):
            return False
        action, _, _ = _parse_api_response(body)
        if action != API_RESULT_OK:
            return False
        self._mark_login_confirmed()
        return True

    def main(self):
        """一步到位：密码登录（无图形验证码时可用）。"""
        return self.static_login()
