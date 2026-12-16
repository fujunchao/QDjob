#!/usr/bin/env bash
# 真实执行器管理端隔离验收：临时项目、临时镜像、临时目录与一次性口令，不接真实数据。
# 覆盖：镜像构建与单容器健康、鉴权与 CSRF、只读概览不泄密、验证码设置写回（保留其它字段与旧 key、
#       清空）、无手动执行/调度接口、state/runtime 文件隔离、重启后健康且设置保持。
set -euo pipefail
cd "$(dirname "$0")/.."

docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( $# )); then
    echo "用法：bash deploy/check-real-admin.sh [--sudo-docker]" >&2
    exit 1
fi

# 临时端口默认 34992，可在执行前 export REALADMIN_PORT=<端口> 覆盖；被占用时自动向后找空闲端口。
port_requested=${REALADMIN_PORT:-34992}
if [[ ! $port_requested =~ ^[0-9]+$ ]]; then
    echo "REALADMIN_PORT 必须是 1024-65535 的整数：$port_requested" >&2
    exit 1
fi
if (( 10#$port_requested < 1024 || 10#$port_requested > 65535 )); then
    echo "REALADMIN_PORT 必须是 1024-65535 的整数：$port_requested" >&2
    exit 1
fi
# 先取端口，再清理全部 REALADMIN_* / EXECUTION_CRON，避免宿主机上的既有变量泄漏进临时 Compose。
for name in $(compgen -e); do
    if [[ $name == REALADMIN_* ]]; then
        unset "$name"
    fi
done
unset EXECUTION_CRON

umask 077
work=$(mktemp -d /tmp/qdjob-real-admin-check-XXXXXXXX)
suffix=${work##*-}
suffix=${suffix,,}
project="qdjob-real-admin-check-$suffix"
image="qdjob-real-admin:check-$suffix"
admin_password='check-admin-password-123456'
cron_expression='23 8 * * *'

port=$(python3 - "$port_requested" <<'PY'
import socket
import sys

start = int(sys.argv[1])
for candidate in range(start, min(start + 100, 65536)):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", candidate))
        except OSError:
            continue
    print(candidate)
    break
else:
    raise SystemExit(f"从 {start} 起找不到可用的本机端口，请设置 REALADMIN_PORT")
PY
)
echo "临时项目 $project，镜像 $image，宿主端口 127.0.0.1:$port -> 容器 33992"

host_uid=$(id -u)
host_gid=$(id -g)
run_uid=$host_uid
run_gid=$host_gid
if (( host_uid == 0 )); then
    run_uid=1000
    run_gid=1000
fi

mkdir -p "$work/runtime/cookies" "$work/state" "$work/status"

# 虚构运行目录：2 个用户、10 个任务的开关（均为布尔值）、敏感 tokenid、验证码旧设置、额外顶层键。
cat > "$work/runtime/config.json" <<'JSON'
{
  "default_user_agent": "QDjob-Check-UA-SECRET-MARKER",
  "log_level": "INFO",
  "log_retention_days": 7,
  "retry_attempts": 3,
  "users": [
    {
      "username": "check_user_a",
      "tokenid": "tokenid-secret-marker",
      "ibex": "IBEX-CHECK-MARKER-A",
      "user_agent": "check-agent-a",
      "usertype": "captcha",
      "tasks": {
        "签到任务": true,
        "激励碎片任务": true,
        "章节卡任务": false,
        "广告加点任务": true,
        "天降福利任务": false,
        "游戏中心任务": false,
        "每日抽奖任务": true,
        "每周自动兑换章节卡": false,
        "章节卡信息推送": false,
        "阅读时长上报": true
      },
      "push_services": [],
      "cookies_refresh_interval_days": 20,
      "last_cookies_refresh_time": ""
    },
    {
      "username": "check_user_b",
      "tokenid": "tokenid-secret-marker-b",
      "ibex": "IBEX-CHECK-MARKER-B",
      "user_agent": "check-agent-b",
      "usertype": "captcha",
      "tasks": {
        "签到任务": false,
        "激励碎片任务": false,
        "章节卡任务": false,
        "广告加点任务": false,
        "天降福利任务": false,
        "游戏中心任务": true,
        "每日抽奖任务": false,
        "每周自动兑换章节卡": false,
        "章节卡信息推送": false,
        "阅读时长上报": false
      },
      "push_services": [],
      "cookies_refresh_interval_days": 20,
      "last_cookies_refresh_time": ""
    }
  ],
  "captcha_service": {
    "vision_base": "https://vision.invalid/v1",
    "vision_model": "model-old",
    "vision_timeout": 150,
    "vision_key": "KEEP-OLD-KEY-MARKER"
  },
  "check_extra_top_level": {
    "marker": "EXTRA-TOP-LEVEL-MARKER",
    "nested": [1, 2, 3]
  }
}
JSON
cat > "$work/runtime/cookies/check_user_a.json" <<'JSON'
{"appId": "1", "areaId": "1", "lang": "zh", "mode": "1", "bar": "1", "qidth": "COOKIE-SECRET-MARKER", "qid": "COOKIE-SECRET-MARKER", "ywkey": "COOKIE-SECRET-MARKER", "ywguid": "COOKIE-SECRET-MARKER", "cmfuToken": "COOKIE-SECRET-MARKER", "QDInfo": "COOKIE-SECRET-MARKER"}
JSON
printf '%s\n' '23 8 * * *' > "$work/runtime/crontab.txt"
chmod 600 "$work/runtime/config.json" "$work/runtime/cookies/check_user_a.json" "$work/runtime/crontab.txt"

# 执行状态快照：observed 用宿主 python3 的当前时间；overview 前会再次重写以避开 30 秒 MAX_AGE。
write_status() {
    python3 - "$work/status/execution.json" <<'PY'
import json
import sys
import time

snapshot = {
    "observed": time.time(),
    "mode": "executable",
    "state": "active",
    "batch": "closed",
    "exit_code": 0,
    "runner": {"kind": "candidate", "version": "v1.4.5-secondary-check", "artifact_sha256": "a" * 64},
}
with open(sys.argv[1], "w", encoding="utf-8") as stream:
    json.dump(snapshot, stream, ensure_ascii=False)
PY
    chmod 600 "$work/status/execution.json"
}
write_status

if (( host_uid == 0 )); then
    # 容器内固定以 uid/gid 1000 运行（与 Dockerfile USER 1000:1000 一致）。
    chown -R "$run_uid:$run_gid" "$work/runtime" "$work/state" "$work/status"
fi

cat > "$work/check.env" <<EOF
REALADMIN_IMAGE=$image
REALADMIN_UID=$run_uid
REALADMIN_GID=$run_gid
REALADMIN_DATA=$work/state
REALADMIN_RUNTIME=$work/runtime
REALADMIN_STATUS=$work/status
REALADMIN_BIND=127.0.0.1
REALADMIN_PORT=$port
REALADMIN_NETWORKS=''
REALADMIN_PASSWORD='$admin_password'
EXECUTION_CRON='$cron_expression'
EOF
chmod 600 "$work/check.env"

compose_check() {
    "${docker_command[@]}" compose -p "$project" --env-file "$work/check.env" -f compose.real-admin.yml "$@"
}
cleanup_check() {
    local state=0
    compose_check down --remove-orphans >/dev/null 2>&1 || state=1
    "${docker_command[@]}" image rm "$image" >/dev/null 2>&1 || true
    if (( state == 0 )); then
        rm -rf -- "$work"
    else
        echo "临时项目 $project 未能撤回，保留 $work 供核对" >&2
        exit 1
    fi
}
trap cleanup_check EXIT

echo "校验 compose 配置"
if ! compose_check config --quiet >"$work/config.log" 2>&1; then
    tail -60 "$work/config.log" >&2
    exit 1
fi
echo "构建真实执行器管理端镜像 $image"
if ! "${docker_command[@]}" build --pull=false -t "$image" -f Dockerfile.real-admin . >"$work/build.log" 2>&1; then
    tail -80 "$work/build.log" >&2
    exit 1
fi
echo "启动临时项目 $project"
if ! compose_check up -d --no-build --pull never --wait --wait-timeout 90 >"$work/up.log" 2>&1; then
    tail -80 "$work/up.log" >&2
    compose_check logs --tail 80 web >&2 || true
    exit 1
fi

web_container=""
ensure_single_web() {
    local -a all=() webs=()
    mapfile -t all < <("${docker_command[@]}" ps -aq --filter "label=com.docker.compose.project=$project")
    mapfile -t webs < <("${docker_command[@]}" ps -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=web")
    if (( ${#all[@]} != 1 || ${#webs[@]} != 1 )); then
        echo "临时项目 $project 应恰好有 1 个 web 容器（实际全部 ${#all[@]} 个、web ${#webs[@]} 个）" >&2
        return 1
    fi
    web_container=${webs[0]}
}
wait_healthy() {
    local deadline=$((SECONDS + 90)) current=""
    while (( SECONDS < deadline )); do
        current=$("${docker_command[@]}" inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$web_container" 2>/dev/null || true)
        case $current in
            healthy) return 0 ;;
            unhealthy) break ;;
        esac
        sleep 1
    done
    echo "web 容器未在期限内 healthy（当前：${current:-unknown}）" >&2
    "${docker_command[@]}" logs --tail 80 "$web_container" >&2 || true
    return 1
}
wait_http_health() {
    local deadline=$((SECONDS + 45))
    while (( SECONDS < deadline )); do
        if python3 -c 'import sys, urllib.request; opener = urllib.request.build_opener(urllib.request.ProxyHandler({})); sys.exit(0 if opener.open("http://127.0.0.1:" + sys.argv[1] + "/api/health", timeout=2).getcode() == 200 else 1)' "$port" 2>/dev/null; then
            return 0
        fi
        sleep 1
    done
    echo "宿主端口 http://127.0.0.1:$port/api/health 未在期限内就绪" >&2
    return 1
}
verify_layout() {
    "${docker_command[@]}" inspect "$web_container" \
        | CHECK_PORT="$port" CHECK_RUNTIME="$work/runtime" CHECK_STATUS="$work/status" \
          CHECK_STATE="$work/state" CHECK_RUN_UID="$run_uid" CHECK_RUN_GID="$run_gid" \
          python3 -c '
import json
import os
import sys

info = json.load(sys.stdin)[0]
host_config = info.get("HostConfig") or {}
config = info.get("Config") or {}
assert host_config.get("ReadonlyRootfs") is True, "根文件系统不是只读"
user = config.get("User")
assert user == os.environ["CHECK_RUN_UID"] + ":" + os.environ["CHECK_RUN_GID"], "容器用户异常: " + repr(user)
mounts = {}
for mount in info.get("Mounts") or []:
    mounts[mount.get("Destination")] = mount
for dest, env_name in (("/runtime", "CHECK_RUNTIME"), ("/status", "CHECK_STATUS"), ("/state", "CHECK_STATE")):
    mount = mounts.get(dest)
    assert mount is not None, "缺少挂载 " + dest
    assert os.path.realpath(mount.get("Source")) == os.path.realpath(os.environ[env_name]), "挂载源不符 " + dest
    assert mount.get("RW") is (dest != "/status"), "挂载读写模式不符 " + dest
ports = (info.get("NetworkSettings") or {}).get("Ports") or {}
bound = {key: value for key, value in ports.items() if value}
assert set(bound) == {"33992/tcp"}, "额外发布了端口: " + repr(bound)
binds = bound["33992/tcp"]
assert len(binds) == 1 and binds[0].get("HostIp") == "127.0.0.1" and binds[0].get("HostPort") == os.environ["CHECK_PORT"], "端口发布不符: " + repr(binds)
print("容器布局通过：只读根文件系统、预期用户、三处挂载、仅 127.0.0.1 发布 33992")
'
}

ensure_single_web
wait_healthy
wait_http_health
verify_layout

http_check() {
    CHECK_BASE_URL="http://127.0.0.1:$port" \
    CHECK_ADMIN_PASSWORD="$admin_password" \
    CHECK_RUNTIME_CONFIG="$work/runtime/config.json" \
    CHECK_STATE_DIR="$work/state" \
    CHECK_STATUS_FILE="$work/status/execution.json" \
    python3 - "$1" <<'PY'
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PHASE = sys.argv[1]
BASE = os.environ["CHECK_BASE_URL"].rstrip("/")
PASSWORD = os.environ["CHECK_ADMIN_PASSWORD"]
CONFIG_PATH = Path(os.environ["CHECK_RUNTIME_CONFIG"])
RUNTIME_DIR = CONFIG_PATH.parent
STATE_DIR = Path(os.environ["CHECK_STATE_DIR"])
STATUS_PATH = Path(os.environ["CHECK_STATUS_FILE"])

OLD_KEY = "KEEP-OLD-KEY-MARKER"
NEW_KEY = "NEW-SECRET-KEY-MARKER"
COOKIE_MARKER = "COOKIE-SECRET-MARKER"
TOKEN_MARKER = "tokenid-secret-marker"
UA_MARKER = "QDjob-Check-UA-SECRET-MARKER"
EXTRA_MARKER = "EXTRA-TOP-LEVEL-MARKER"
SENSITIVE = (OLD_KEY, COOKIE_MARKER, TOKEN_MARKER, UA_MARKER, EXTRA_MARKER)
CRON_EXPRESSION = "23 8 * * *"
EXPECTED_RUNTIME_FILES = ["config.json", "cookies/check_user_a.json", "crontab.txt"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def new_client():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar), NoRedirect())
    return jar, opener


def request(opener, method, path, body=None, headers=None):
    request_headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(BASE + path, data=data, headers=request_headers, method=method)
    try:
        with opener.open(req, timeout=20) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def as_json(body, label):
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AssertionError(label + " 响应不是 JSON：" + repr(body[:200])) from exc
    check(isinstance(payload, dict) and payload.get("ok") is True, label + " 响应 ok 不为 true")
    check(isinstance(payload.get("data"), dict), label + " 响应缺少 data 对象")
    return payload["data"]


def text_of(body):
    return body.decode("utf-8", "replace")


def check_no_sensitive(text, label):
    for marker in SENSITIVE:
        check(marker not in text, label + " 泄漏敏感标记 " + marker)


def refresh_status():
    # 30 秒有效期（runtime.execution_status.MAX_AGE）在构建、重启后必然过期；
    # 每次读 overview 前用宿主 python3 重写 observed=now，确保快照为 fresh。
    snapshot = {
        "observed": time.time(),
        "mode": "executable",
        "state": "active",
        "batch": "closed",
        "exit_code": 0,
        "runner": {"kind": "candidate", "version": "v1.4.5-secondary-check", "artifact_sha256": "a" * 64},
    }
    with open(STATUS_PATH, "w", encoding="utf-8") as stream:
        json.dump(snapshot, stream, ensure_ascii=False)


def login(opener, password):
    code, body = request(opener, "POST", "/api/auth/login", {"password": password})
    check(code == 200, "POST /api/auth/login 应为 200，实际 " + str(code))
    data = as_json(body, "POST /api/auth/login")
    token = data.get("csrf_token")
    check(isinstance(token, str) and len(token) >= 16, "登录响应缺少 csrf_token")
    return token


def check_overview(data):
    cfg_now = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    names = [user.get("username") for user in cfg_now.get("users", [])]
    check(len(names) == 2 and all(names), "fixture 用户数不为 2")
    expected_enabled = sum(1 for user in cfg_now["users"] for value in user.get("tasks", {}).values() if value is True)
    expected_tasks = sum(len(user.get("tasks", {})) for user in cfg_now["users"])

    execution = data.get("execution")
    check(isinstance(execution, dict), "overview 缺少 execution 对象")
    check(execution.get("availability") == "fresh", "execution.availability 应为 fresh：" + repr(execution))
    check(execution.get("mode") == "executable", "execution.mode 应为 executable：" + repr(execution))
    check(execution.get("state") == "active", "execution.state 应为 active：" + repr(execution))
    check(execution.get("batch") == "closed", "execution.batch 应为 closed：" + repr(execution))
    check(execution.get("exit_code") == 0, "execution.exit_code 应为 0：" + repr(execution))
    runner = execution.get("runner") or {}
    check(runner.get("kind") == "candidate", "runner.kind 异常：" + repr(runner))
    check(runner.get("version") == "v1.4.5-secondary-check", "runner.version 异常：" + repr(runner))
    check(runner.get("artifact_sha256") == "a" * 64, "runner.artifact_sha256 异常：" + repr(runner))

    config = data.get("config")
    check(isinstance(config, dict), "overview 缺少 config 对象")
    check(config.get("valid") is True, "config.valid 应为 true：" + repr(config))
    check(config.get("exists") is True, "config.exists 应为 true")
    check(config.get("error") is None, "config.error 应为 null：" + repr(config.get("error")))
    check(config.get("writable") is True, "config.writable 应为 true（检查运行目录与 config.json 权限）")
    check(config.get("user_count") == 2, "config.user_count 应为 2：" + repr(config.get("user_count")))
    check(config.get("enabled_task_count") == expected_enabled,
          "config.enabled_task_count 应为 " + str(expected_enabled) + "：" + repr(config.get("enabled_task_count")))
    check(config.get("task_count") == expected_tasks,
          "config.task_count 应为 " + str(expected_tasks) + "：" + repr(config.get("task_count")))
    users = config.get("users")
    check(isinstance(users, list) and len(users) == 2, "config.users 应为 2 项：" + repr(users))
    check([item.get("username") for item in users] == names, "config.users 用户名或顺序异常：" + repr(users))
    for item, source in zip(users, cfg_now["users"]):
        name = source["username"]
        enabled = sum(1 for value in source.get("tasks", {}).values() if value is True)
        cookies_expected = (RUNTIME_DIR / "cookies" / (name + ".json")).is_file()
        check(item.get("enabled_tasks") == enabled, name + " enabled_tasks 应为 " + str(enabled) + "：" + repr(item))
        check(item.get("total_tasks") == len(source.get("tasks", {})),
              name + " total_tasks 应为 " + str(len(source.get("tasks", {}))) + "：" + repr(item))
        check(item.get("cookies") is cookies_expected, name + " cookies 应为 " + str(cookies_expected) + "：" + repr(item))

    cron = data.get("cron")
    check(isinstance(cron, dict), "overview 缺少 cron 对象")
    check(cron.get("available") is True, "cron.available 应为 true：" + repr(cron))
    check(cron.get("expression") == CRON_EXPRESSION, "cron.expression 应为 " + CRON_EXPRESSION + "：" + repr(cron))
    check(cron.get("expected") == CRON_EXPRESSION, "cron.expected 应为 " + CRON_EXPRESSION + "：" + repr(cron))
    check(cron.get("matches") is True, "cron.matches 应为 true：" + repr(cron))

    check(data.get("scheduler") is False, "overview.scheduler 应为 false")
    check(data.get("manual_execution") is False, "overview.manual_execution 应为 false")


def fetch_overview(opener):
    refresh_status()
    code, body = request(opener, "GET", "/api/overview")
    check(code == 200, "GET /api/overview 应为 200，实际 " + str(code))
    text = text_of(body)
    check_no_sensitive(text, "GET /api/overview")
    data = as_json(body, "GET /api/overview")
    check_overview(data)
    return data


def check_runtime_files():
    for name in ("config.json", "crontab.txt"):
        check(not (STATE_DIR / name).exists(), "state 目录不应出现 " + name)
    files = sorted(path.relative_to(RUNTIME_DIR).as_posix() for path in RUNTIME_DIR.rglob("*") if path.is_file())
    check(files == EXPECTED_RUNTIME_FILES, "runtime 出现意外文件：" + repr(files))


def non_captcha(cfg):
    return {key: value for key, value in cfg.items() if key != "captcha_service"}


if PHASE == "initial":
    original = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    _anon_jar, anon = new_client()
    code, body = request(anon, "GET", "/api/health")
    check(code == 200, "GET /api/health 应为 200，实际 " + str(code))
    health = as_json(body, "GET /api/health")
    check(health.get("app") == "qdjob-real-admin", "health.app 应为 qdjob-real-admin：" + repr(health))
    check(health.get("scheduler") is False, "health.scheduler 应为 false")
    check(health.get("manual_execution") is False, "health.manual_execution 应为 false")

    code, _body = request(anon, "GET", "/api/overview")
    check(code == 401, "未登录 GET /api/overview 应为 401，实际 " + str(code))
    code, _body = request(anon, "GET", "/")
    check(code == 302, "未登录 GET / 应为 302，实际 " + str(code))
    code, _body = request(anon, "GET", "/api/captcha-settings")
    check(code in (401, 302), "未登录 GET /api/captcha-settings 应为 401 或 302，实际 " + str(code))

    _bad_jar, bad = new_client()
    code, _body = request(bad, "POST", "/api/auth/login", {"password": PASSWORD + "-wrong"})
    check(code == 401, "错误密码登录应为 401，实际 " + str(code))

    jar, client = new_client()
    csrf = login(client, PASSWORD)
    check(len(list(jar)) >= 1, "正确登录后未收到会话 cookie")

    code, body = request(client, "GET", "/")
    check(code == 200, "登录后 GET / 应为 200，实际 " + str(code))
    html = text_of(body)
    check("真实执行器管理" in html, "登录后首页未包含「真实执行器管理」")
    check_no_sensitive(html, "管理首页 HTML")

    fetch_overview(client)

    code, body = request(client, "GET", "/api/captcha-settings")
    check(code == 200, "GET /api/captcha-settings 应为 200，实际 " + str(code))
    check_no_sensitive(text_of(body), "GET /api/captcha-settings")
    settings = as_json(body, "GET /api/captcha-settings")
    check(settings == {"vision_base": "https://vision.invalid/v1", "vision_model": "model-old",
                       "vision_timeout": 150, "vision_key_set": True}, "初始验证码设置异常：" + repr(settings))

    before = CONFIG_PATH.read_bytes()
    code, _body = request(client, "PUT", "/api/captcha-settings",
                          {"vision_base": "https://no-csrf.invalid/v1", "vision_model": "model-no-csrf",
                           "vision_timeout": 60})
    check(code == 403, "无 CSRF 的 PUT 应为 403，实际 " + str(code))
    check(CONFIG_PATH.read_bytes() == before, "无 CSRF 的 PUT 改动了 config.json")

    code, _body = request(client, "PUT", "/api/captcha-settings",
                          {"vision_base": "ftp://bad", "vision_model": "model-new", "vision_timeout": 90},
                          {"X-CSRF-Token": csrf})
    check(code == 400, "非法 vision_base 的 PUT 应为 400，实际 " + str(code))
    check(CONFIG_PATH.read_bytes() == before, "非法 vision_base 的 PUT 改动了 config.json")

    code, body = request(client, "PUT", "/api/captcha-settings",
                         {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                          "vision_timeout": 90},
                         {"X-CSRF-Token": csrf})
    check(code == 200, "合法 PUT 应为 200，实际 " + str(code))
    check(OLD_KEY not in text_of(body), "PUT 成功响应泄漏旧 vision_key")
    saved_view = as_json(body, "PUT /api/captcha-settings")
    check(saved_view == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                         "vision_timeout": 90, "vision_key_set": True}, "PUT 成功返回的设置异常：" + repr(saved_view))
    kept = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    check(kept.get("captcha_service") == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                                          "vision_timeout": 90, "vision_key": OLD_KEY},
          "PUT 后 captcha_service 四字段异常：" + repr(kept.get("captcha_service")))
    check(non_captcha(kept) == non_captcha(original), "PUT 未原样保留 captcha_service 之外的字段（users/额外顶层键等）")

    code, body = request(client, "PUT", "/api/captcha-settings",
                         {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                          "vision_timeout": 90, "vision_key": NEW_KEY},
                         {"X-CSRF-Token": csrf})
    check(code == 200, "PUT 新 vision_key 应为 200，实际 " + str(code))
    check(NEW_KEY not in text_of(body) and OLD_KEY not in text_of(body), "PUT 新 vision_key 的响应回显了明文密钥")
    keyed_view = as_json(body, "PUT /api/captcha-settings (新 key)")
    check(keyed_view.get("vision_key_set") is True, "PUT 新 key 后 vision_key_set 应为 true")
    keyed = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    check(keyed.get("captcha_service") == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                                           "vision_timeout": 90, "vision_key": NEW_KEY},
          "PUT 新 key 后 captcha_service 异常：" + repr(keyed.get("captcha_service")))
    check(non_captcha(keyed) == non_captcha(original), "PUT 新 key 未原样保留 captcha_service 之外的字段")

    code, body = request(client, "PUT", "/api/captcha-settings",
                         {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                          "vision_timeout": 90, "clear_vision_key": True},
                         {"X-CSRF-Token": csrf})
    check(code == 200, "clear_vision_key PUT 应为 200，实际 " + str(code))
    check(NEW_KEY not in text_of(body) and OLD_KEY not in text_of(body), "clear_vision_key 响应回显了明文密钥")
    cleared_view = as_json(body, "PUT /api/captcha-settings (clear)")
    check(cleared_view == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                           "vision_timeout": 90, "vision_key_set": False},
          "clear_vision_key 返回的设置异常：" + repr(cleared_view))
    cleared = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    check(cleared.get("captcha_service") == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                                             "vision_timeout": 90, "vision_key": ""},
          "clear 后 captcha_service 异常：" + repr(cleared.get("captcha_service")))
    check(non_captcha(cleared) == non_captcha(original), "clear 未原样保留 captcha_service 之外的字段")

    code, body = request(client, "GET", "/api/captcha-settings")
    check(code == 200, "clear 后 GET /api/captcha-settings 应为 200，实际 " + str(code))
    check(OLD_KEY not in text_of(body) and NEW_KEY not in text_of(body), "clear 后设置响应泄漏了明文密钥")
    final_view = as_json(body, "GET /api/captcha-settings (clear 后)")
    check(final_view == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                         "vision_timeout": 90, "vision_key_set": False},
          "clear 后读取的设置异常：" + repr(final_view))

    cleared_bytes = CONFIG_PATH.read_bytes()
    for method, path, payload in (
        ("POST", "/api/run/manual", {"mock": True}),
        ("PUT", "/api/run/schedule", {"expression": "* * * * *"}),
        ("PUT", "/api/config", {"users": []}),
        ("GET", "/api/logs", None),
    ):
        code, _body = request(client, method, path, payload, {"X-CSRF-Token": csrf})
        check(code in (403, 404, 405), method + " " + path + " 不应开放，状态码 " + str(code))
    check(CONFIG_PATH.read_bytes() == cleared_bytes, "被拒绝的执行/调度接口改动了 config.json")

    check_runtime_files()
    print("首次检查通过：健康、鉴权、CSRF、只读概览、验证码设置写回/保留/清空、无执行调度接口、目录隔离。")
else:
    jar, client = new_client()
    csrf = login(client, PASSWORD)
    check(len(list(jar)) >= 1, "重启后登录未收到会话 cookie")
    check(isinstance(csrf, str) and csrf, "重启后登录未返回 csrf_token")

    code, body = request(client, "GET", "/")
    check(code == 200, "重启后 GET / 应为 200，实际 " + str(code))
    html = text_of(body)
    check("真实执行器管理" in html, "重启后首页未包含「真实执行器管理」")
    check_no_sensitive(html, "重启后管理首页 HTML")

    code, body = request(client, "GET", "/api/captcha-settings")
    check(code == 200, "重启后 GET /api/captcha-settings 应为 200，实际 " + str(code))
    check(OLD_KEY not in text_of(body) and NEW_KEY not in text_of(body), "重启后设置响应泄漏了明文密钥")
    check_no_sensitive(text_of(body), "重启后 GET /api/captcha-settings")
    view = as_json(body, "重启后 GET /api/captcha-settings")
    check(view == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                   "vision_timeout": 90, "vision_key_set": False},
          "重启后验证码设置未保持（应为已清空 key 的新设置）：" + repr(view))

    fetch_overview(client)
    cleared = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    check(cleared.get("captcha_service") == {"vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
                                             "vision_timeout": 90, "vision_key": ""},
          "重启后 config.json 的 captcha_service 异常：" + repr(cleared.get("captcha_service")))
    check(cleared.get("default_user_agent") == UA_MARKER, "重启后 default_user_agent 丢失")
    check((cleared.get("check_extra_top_level") or {}).get("marker") == EXTRA_MARKER, "重启后额外顶层键丢失")
    check_runtime_files()
    print("重启后检查通过：新容器健康且仍单容器；登录、已清空密钥的设置与执行快照仍可读。")
PY
}

echo "执行管理端 HTTP 与文件隔离断言（http://127.0.0.1:$port）"
http_check initial

echo "重启 web 容器，核对仍单容器、healthy 与重启后设置/状态"
if ! compose_check restart web >"$work/restart.log" 2>&1; then
    tail -60 "$work/restart.log" >&2
    exit 1
fi
ensure_single_web
wait_healthy
wait_http_health
http_check restart

echo "验收通过：真实执行器管理端隔离验收全部通过（镜像、单容器、鉴权与 CSRF、只读概览、验证码设置写回/保留/清空、无执行调度接口、目录隔离、重启保持）。临时项目与镜像已清理。"
