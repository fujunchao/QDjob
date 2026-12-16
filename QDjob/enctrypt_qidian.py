# coding: utf-8
"""起点读书协议签名实现（对应上游闭源模块 enctrypt_qidian）。

逆向依据：起点读书 7.9.420 APK（com.qidian.QDReader，versionCode 1656）
  · libc-lib.so  j_s   —— 注册为 a.c.sign，即 signParams（QDSign / SDKSign）
  · df.cihai          —— QDInfo 的 3DES/CBC/PKCS5
  · ye.d              —— QDInfo 字段顺序、userid 取值

算法：把 9 段用 '|' 拼起来做 3DES-EDE3-CBC，再做变体 base64（每 15 组插一个空格）。
明文 = 密钥前缀 | tstamp | userid | qid | "1" | 版本名 | 模拟器标记 | md5(参数串) | md5(APK签名)

getborgus 已用上游 v1.4.5 预言机复现（CRC32 + 两路模 3 选 MD2/MD4/MD5 三级链）；
getsignature 复现为 encode_signature(qid, qid, ts//1000)；
getibex_byibex 复现为 decode_ibex → 换第 2 段 ts → encode_ibex（AES/DES-CBC 双轮）。
仍未复现：从设备信息重建 ibex 的 getibex / Sora 设备指纹（任务路径用抓包 ibex，不依赖）。
"""

import base64
import hashlib
import os
import urllib.parse
import zlib

from Crypto.Cipher import AES, DES, DES3
from Crypto.Hash import MD2, MD4, MD5
from Crypto.Util.Padding import pad, unpad

# ---------- 与 APK 绑定的常量 ----------
# 官方 APK 签名证书 DER 的小写十六进制（android Signature.toCharsString()）
APK_SIGNATURE = (
    "308202253082018ea00302010202044e239460300d06092a864886f70d0101050500305731173015060355040a0c0ec386c3"
    "b0c2b5c3a3c396c390c38e311d301b060355040b0c14c386c3b0c2b5c3a3c396c390c38ec384c38dc3b8311d301b06035504"
    "030c14c386c3b0c2b5c3a3c396c390c38ec384c38dc3b8301e170d3131303731383032303331325a170d3431303731303032"
    "303331325a305731173015060355040a0c0ec386c3b0c2b5c3a3c396c390c38e311d301b060355040b0c14c386c3b0c2b5c3"
    "a3c396c390c38ec384c38dc3b8311d301b06035504030c14c386c3b0c2b5c3a3c396c390c38ec384c38dc3b830819f300d06"
    "092a864886f70d010101050003818d0030818902818100a3d47f8bfd8d54de1dfbc40a9caa88a43845e287e8f40da2056be1"
    "26b17233669806bfa60799b3d1364e79a78f355fd4f72278650b377e5acc317ff4b2b3821351bcc735543dab0796c716f769"
    "c3a28fedc3bca7780e5fff6c87779f3f3cdec6e888b4d21de27df9e7c21fc8a8d9164bfafac6df7d843e59b88ec740fc52a3"
    "c50203010001300d06092a864886f70d0101050500038181001f7946581b8812961a383b2d860b89c3f79002d46feb96f2a5"
    "05bdae57097a070f3533c42fc3e329846886281a2fbd5c87685f59ab6dd71cc98af24256d2fbf980ded749e2c35eb0151ffd"
    "e993193eace0b4681be4bcee5f663dd71dd06ab64958e02a60d6a69f21290cb496dd8784a4c31ebadb1b3cc5cb0feebdaa2f"
    "686ee2"
)
_APK_SIGNATURE = None

# 历史兼容：未复现时期用于失败关闭；当前已知签名算法均已复现，模块内不再调用。
ALLOW_UNVERIFIED_ENV = "QDJOB_ALLOW_UNVERIFIED_CRYPTO"


class UnverifiedCryptoError(NotImplementedError):
    """历史上的“未复现签名算法”错误类型（保留供旧调用方导入）。"""


def allow_unverified_fallbacks():
    value = os.environ.get(ALLOW_UNVERIFIED_ENV, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def _md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


# ---------- 变体 base64：每 15 组（60 字符）插入一个空格 ----------
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _b64(data):
    out, i, n, group = [], 0, len(data), 0
    while i <= n - 3:
        v = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
        out.append(_ALPHABET[(v >> 18) & 63])
        out.append(_ALPHABET[(v >> 12) & 63])
        out.append(_ALPHABET[(v >> 6) & 63])
        out.append(_ALPHABET[v & 63])
        i += 3
        group += 1
        if group == 15:
            out.append(" ")
            group = 0
    if i == n - 2:
        v = (data[i] << 16) | (data[i + 1] << 8)
        out.append(_ALPHABET[(v >> 18) & 63])
        out.append(_ALPHABET[(v >> 12) & 63])
        out.append(_ALPHABET[(v >> 6) & 63])
        out.append("=")
    elif i == n - 1:
        v = data[i] << 16
        out.append(_ALPHABET[(v >> 18) & 63])
        out.append(_ALPHABET[(v >> 12) & 63])
        out.append("==")
    return "".join(out)


def _b64decode(text):
    s = text.replace(" ", "")
    return base64.b64decode(s + "=" * (-len(s) % 4))


# ---------- i10 → (明文前缀 11 字节, 3DES 密钥 24 字节) ----------
# 由 libc-lib.so 的 .rodata 表按 (i10*8) 位右移逐字节取出，顺序与 j_s / sub_12ac 一致
_PREFIX_SLOTS = [(0x0aa0, 0), (0x0aa0, 1), (0x09c0, 0), (0x09c0, 1), (0x09d0, 0), (0x09d0, 1), (0x0a20, 0), (0x0a20, 1)]
_KEY_SLOTS = [
    (0x0a30, 0), (0x0a30, 1), (0x0ab0, 0), (0x0ab0, 1), (0x0a10, 0), (0x0a10, 1), (0x0a70, 0), (0x0a70, 1),
    (0x0a60, 0), (0x0a60, 1), (0x0a80, 0), (0x0a80, 1), (0x0a90, 0), (0x0a90, 1), (0x0a40, 0), (0x0a40, 1),
    (0x09e0, 0), (0x09e0, 1), (0x0a00, 0), (0x0a00, 1), (0x09f0, 0), (0x09f0, 1), (0x0a50, 0), (0x0a50, 1),
]
_TAIL_X11 = [0x5a, 0x7a, 0x68, 0x74, 0x41]
_TAIL_X10 = [0x78, 0x63, 0x71, 0x55, 0x5a]
_TAIL_X9 = [0x63, 0x65, 0x3f, 0x79, 0x6d]

# 直接内置计算好的结果，避免运行时依赖 .so
_KEY_MATERIAL = {
    0: (b"Qwe@Dsa#Zxc", b"chen!hu]ng@fo_#;sPZu%jsU"),
    1: (b"Rv1rPTnczce", b"{1dYgqE)h9,R)hKqEcv4]k[h"),
    2: (b"qYJ]Q9FYhq?", b"8YV#U2Butm,VutR2B_W[*}6t"),
    3: (b"a3,OH6{ztUy", b"FCMySRMg,UJ*g,&RM'TqWmJ,"),
    4: (b'AJ(,7\\1"AZm', b"2mkktUqeYysRS[}{f*XaYwl6"),
}
_DEFAULT = (b"\x84" * 11, b"\x84" * 24)


def _key_material(i10):
    return _KEY_MATERIAL.get(i10, _DEFAULT)


# ---------- 参数串：小写键、URL 解码值、按字典序、& 连接 ----------
def _params_string(data):
    if not data:
        return ""
    items = {}
    for key, value in dict(data).items():
        try:
            text = urllib.parse.unquote(str(value))
        except Exception:  # noqa: BLE001
            text = str(value)
        items[str(key).lower()] = text
    return "&".join("%s=%s" % (k, items[k]) for k in sorted(items))


def _sign(ts, data, version, qid, userid, i10):
    prefix, key = _key_material(i10)
    plain = b"|".join([
        prefix,
        str(ts).encode(),
        str(userid).encode(),
        str(qid).encode(),
        b"1",
        str(version).encode(),
        b"0",
        _md5(_params_string(data)).encode(),
        _md5(APK_SIGNATURE).encode(),
    ])
    cipher = DES3.new(key, DES3.MODE_CBC, b"01234567")
    return _b64(cipher.encrypt(pad(plain, 8)))


def getQDSign(ts, data, version, qid, userid=None):
    """qd 类接口的 QDSign 头。"""
    return _sign(ts, data, version, qid, userid, 1)


def getSDKSign(ts, data, version, qid, userid=None):
    """sdk 类接口的 SDKSign 头。"""
    return _sign(ts, data, version, qid, userid, 2)


# ---------- QDInfo ----------
_QDINFO_KEY = b"0821CAAD409B8402" + b"0821CAAD"
_QDINFO_IV = b"\x00" * 8
_TS_INDEX = 12
_USERID_INDEX = 11


def getQDInfo_byQDInfo(ts, QDInfo):
    """用新时间戳重算 QDInfo（解密 → 换第 12 段 → 重新加密）。"""
    if not QDInfo:
        return QDInfo
    raw = base64.b64decode(QDInfo)
    fields = unpad(DES3.new(_QDINFO_KEY, DES3.MODE_CBC, _QDINFO_IV).decrypt(raw), 8).decode("utf-8").split("|")
    fields[_TS_INDEX] = str(ts)
    plain = "|".join(fields).encode("utf-8")
    cipher = DES3.new(_QDINFO_KEY, DES3.MODE_CBC, _QDINFO_IV)
    return base64.b64encode(cipher.encrypt(pad(plain, 8))).decode()


def getuserid_from_QDInfo(QDInfo):
    """从 QDInfo 明文的第 12 段取 userid。"""
    raw = base64.b64decode(QDInfo)
    fields = unpad(DES3.new(_QDINFO_KEY, DES3.MODE_CBC, _QDINFO_IV).decrypt(raw), 8).decode("utf-8").split("|")
    return int(fields[_USERID_INDEX])


# ---------- getborgus：2026-12-15 用上游 v1.4.5 预言机复现 ----------
# 上游先把参数拼成 data_convert 的 URL 串，再传给 encrypt_borgus：
#   crc = zlib.crc32(bytes)；index_1 = crc % 3；index_2 = (crc >> 8) % 3
#   MD2/MD4/MD5[index_1](bytes).digest() → 同 index_2 算法 → 再同 index_2 算法
#   ASCII 用 quote（safe 见下），非 ASCII 原样保留；键小写后排序。
# 已用 8 条线上抓包与多组直接向量逐字节核对。
_BORGUS_HASHES = (MD2, MD4, MD5)
_BORGUS_QUOTE_SAFE = '@*[]\\{\\}":,'


def _borgus_quote(value, safe="", encoding=None, errors=None):
    """上游 _custom_quote：只转义 ASCII，中文等非 ASCII 原样保留。"""
    text = str(value)
    return "".join(
        ch if ord(ch) > 127 else urllib.parse.quote(ch, safe=safe)
        for ch in text
    )


def data_convert(json_data):
    """把参数 dict 变成上游 borgus payload：键小写、排序、URL 编码。"""
    lower = {str(k).lower(): v for k, v in (json_data or {}).items()}
    ordered = {k: lower[k] for k in sorted(lower)}
    return urllib.parse.urlencode(ordered, quote_via=_borgus_quote, safe=_BORGUS_QUOTE_SAFE)


def calc_crc(data):
    """zlib.crc32；入参为 bytes 时与上游 calc_crc 一致。"""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return zlib.crc32(data) & 0xFFFFFFFF


def calc_index(crc):
    """上游 calc_index：取 crc 右移 8 位后的模 3（0=MD2，1=MD4，2=MD5）。"""
    return (crc >> 8) % 3


def encrypt_borgus(data):
    """上游 encrypt_borgus：CRC32 选三级 MD2/MD4/MD5 摘要链，返回 32 位 hex。"""
    if isinstance(data, str):
        data = data.encode("utf-8")
    crc = calc_crc(data)
    first = _BORGUS_HASHES[crc % 3].new(data).digest()
    algo = _BORGUS_HASHES[calc_index(crc)]
    second = algo.new(first).digest()
    return algo.new(second).digest().hex()


def getborgus(ts, data, versioncode, qid):
    """上游 borgus 头：客户端字段 + payload 的 URL 串，再走 encrypt_borgus。"""
    json_data = dict(data or {})
    json_data.update({
        "clienttype": "1",
        "qimei": qid,
        "versioncode": str(versioncode),
        "tstamp": str(ts),
    })
    return encrypt_borgus(data_convert(json_data))


# ---------- ibex：2026-12-15 用上游 v1.4.5 预言机复现 ----------
# ibex = base64url(密文 + borgus)；borgus = encrypt_borgus(明文)。
# borgus 的 crc 选两轮 AES/DES：bit0 选第一轮、bit4 选第二轮（0=AES，1=DES）。
# 明文是 '|' 分隔的 58 段，ts 位于第 2 段（index 1）。


def encrypt_ibex_aes(data, borgus):
    key = borgus.encode("utf-8")
    return AES.new(key, AES.MODE_CBC, key[:16]).encrypt(pad(data, 16))


def encrypt_ibex_des(data, borgus):
    key = borgus.encode("utf-8")[:8]
    return DES.new(key, DES.MODE_CBC, key).encrypt(pad(data, 8))


def decrypt_ibex_aes(data, borgus):
    key = borgus.encode("utf-8")
    return unpad(AES.new(key, AES.MODE_CBC, key[:16]).decrypt(data), 16)


def decrypt_ibex_des(data, borgus):
    key = borgus.encode("utf-8")[:8]
    return unpad(DES.new(key, DES.MODE_CBC, key).decrypt(data), 8)


def encode_ibex(ibex_init):
    """上游 encode_ibex：明文 → 双轮 AES/DES-CBC → base64url(密文 + borgus)。"""
    borgus = encrypt_borgus(ibex_init)
    crc = calc_crc(borgus.encode("utf-8"))
    funcs = (encrypt_ibex_aes, encrypt_ibex_des)
    data = funcs[crc % 2](ibex_init.encode("utf-8"), borgus)
    data = funcs[(crc >> 4) % 2](data, borgus)
    return base64.urlsafe_b64encode(data + borgus.encode("utf-8")).decode("ascii")


def decode_ibex(ibex):
    """上游 decode_ibex：按相反轮次拆回明文。"""
    raw = base64.urlsafe_b64decode(ibex + "=" * (-len(ibex) % 4))
    encoded_data, borgus = raw[:-32], raw[-32:].decode("ascii")
    crc = calc_crc(borgus.encode("utf-8"))
    funcs = (decrypt_ibex_aes, decrypt_ibex_des)
    data = funcs[(crc >> 4) % 2](encoded_data, borgus)
    return funcs[crc % 2](data, borgus).decode("utf-8")


def getibex_byibex(ts, ibex):
    """上游 getibex_byibex：解码抓包 ibex，只把第 2 段换成新 ts 再编码。"""
    parts = decode_ibex(ibex).split("|")
    parts[1] = str(ts)
    return encode_ibex("|".join(parts))


def getsignature(ts, qid):
    """ptlogin checkstatus 的 signature 字段（旧版兼容路径）。

    上游明文是 qid|qid|ts//1000|（第二段本应 qidth，这个函数里用 qid）。
    3DES-CBC + 变体 base64，直接复用 encode_signature。
    """
    return encode_signature(qid, qid, str(int(ts) // 1000))

# ==================== ptlogin 登录签名（2026-12-14 新增，已与上游逐字节验证）====================
# 逆向来源：janiquiz/qdjob:v1.4.5 镜像内的 Nuitka 二进制常量表
#   encode_signature(qid, qidth, ts) → 3DES-CBC(key/iv 见下) 后做变体 base64
#   encrypt_password(password)       → RSA-1024 PKCS#1 v1.5，再 base64
_LOGIN_SIG_KEY = b"sewxf03hhz3ew9qcCXMHiDMk"
_LOGIN_SIG_IV = b"sh331nt1"

# 登录密码用的 RSA 公钥（SubjectPublicKeyInfo DER 的 base64，1024 位，e=65537）
_LOGIN_RSA_PUBLIC_KEY_B64 = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC+ca+tWW42rQyjC4r4iefGj+vNpZWe4frxl/u1CBYxjCwMT1E+v6PxEPf0CKya7o7SfAcN"
    "sKhiN6YIRYMXnEvvRsZRlrvA0UicWZMCLBAMI6TnCz2vlKfjolORmp112j4iOCH6S+v/UomGuMvyW1KuOM0ttpEDkW/NiKNke0rJQQIDAQAB"
)


def encode_signature(qid, qidth, ts):
    """ptlogin 系列接口的 signature 字段。

    明文：qid|qidth|ts|（注意结尾有一个竖线）
    加密：3DES-EDE3-CBC，PKCS5 填充，密钥与 IV 为闭源模块内置常量
    输出：变体 base64（每 60 个字符插入一个空格）
    """
    plain = "%s|%s|%s|" % (qid, qidth, ts)
    cipher = DES3.new(_LOGIN_SIG_KEY, DES3.MODE_CBC, _LOGIN_SIG_IV)
    return _b64(cipher.encrypt(pad(plain.encode("utf-8"), 8)))


def decode_signature(signature):
    """把 signature 还原成明文（排查用）。"""
    raw = _b64decode(signature)
    cipher = DES3.new(_LOGIN_SIG_KEY, DES3.MODE_CBC, _LOGIN_SIG_IV)
    return unpad(cipher.decrypt(raw), 8).decode("utf-8")


def encrypt_password(password):
    """账号密码登录的 password 字段：RSA-1024 PKCS#1 v1.5 加密后 base64。

    实测可加密最长 117 字节（1024 位 - 11 字节填充），超过则上游报 Plaintext is too long。
    """
    from Crypto.Cipher import PKCS1_v1_5
    from Crypto.PublicKey import RSA

    key = RSA.import_key(base64.b64decode(_LOGIN_RSA_PUBLIC_KEY_B64))
    return base64.b64encode(PKCS1_v1_5.new(key).encrypt(password.encode("utf-8"))).decode()
