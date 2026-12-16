#!/usr/bin/env bash
# 仅用临时目录、随机端口、一次性口令和虚构日志验收统一部署。
set -euo pipefail
cd "$(dirname "$0")/.."
docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( $# || EUID == 0 )); then
    echo '请以普通用户运行 bash deploy/check-observer.sh [--sudo-docker]' >&2
    exit 1
fi
umask 077
unset REPORT_DATA REPORT_UID REPORT_GID REPORT_LOG_DIR REPORT_BIND REPORT_PORT REPORT_NETWORKS
unset EXECUTION_DATA EXECUTION_UID EXECUTION_GID EXECUTION_CRON STATUS_DATA
work=$(mktemp -d /tmp/qdjob-observer-XXXXXXXX)
project="qdjob-test-${work##*-}"
project=${project,,}
mkdir -p "$work"/{report-data/{history,state},execution-data/{mock-plan,state},status,logs}
printf '%s\n' '23 8 * * *' > "$work/execution-data/mock-plan/crontab.txt"
cat > "$work/logs/manual_run.log" <<'EOF'
===== [2026-12-13 09:46:59] 手动执行: demo =====
2026-12-13 09:47:05 - INFO - 开始处理用户: 验收
2026-12-13 09:47:10 - INFO - 开始执行任务: 每日抽奖任务
2026-12-13 09:47:12 - WARNING - 任务[每日抽奖任务]因验证码中断: 验收
EOF
cat > "$work/check.env" <<EOF
REPORT_UID=$(id -u)
REPORT_GID=$(id -g)
EXECUTION_UID=$(id -u)
EXECUTION_GID=$(id -g)
REPORT_DATA=$work/report-data
REPORT_LOG_DIR=$work/logs
REPORT_BIND=127.0.0.1
REPORT_PORT=0
REPORT_NETWORKS=127.0.0.1/32
EXECUTION_DATA=$work/execution-data
STATUS_DATA=$work/status
EOF
observer_check() {
    "${docker_command[@]}" compose -p "$project" --env-file "$work/check.env" -f compose.observer.yml "$@"
}
cleanup_observer() {
    if observer_check down --timeout 3; then
        rm -rf -- "$work"
    else
        echo "未撤回 $project，保留 $work 供核对" >&2
        exit 1
    fi
}
trap cleanup_observer EXIT
password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
printf '%s\n' "$password" | observer_check run --rm --no-deps --pull never -T web python -c '
import sys
from core import web_config
from webapp import web_auth
web_config.set_workdir("/state")
web_auth.set_password(sys.stdin.readline().strip(), create_only=True)'

start_observer() {
    observer_check up -d --no-build --pull never --wait --wait-timeout 45
}
check_web() {
    printf '%s\n' "$password" | observer_check exec -T web python -c '
import http.cookiejar, json, os, sys, urllib.error, urllib.request
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def query(path, body=None):
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request("http://127.0.0.1:33990/api/" + path, data,
                                     headers={"Content-Type": "application/json"})
    with client.open(request, timeout=4) as response:
        return json.load(response)["data"]
assert not os.access("/history", os.W_OK) and not os.access("/status", os.W_OK)
assert not os.path.exists("/input") and not os.path.exists("/state/.qdjob-control.sqlite3")
for route in ("runs", "execution-status"):
    try:
        query(route)
    except urllib.error.HTTPError as exc:
        assert exc.code == 401
    else:
        raise RuntimeError("未登录时意外读取了报告")
query("auth/login", {"password": sys.stdin.readline().strip()})
history = query("runs")
assert history["total"] == 1 and history["totals"]["attention"] == 1 and not history["warning"]
status = query("execution-status")
assert status["availability"] == sys.argv[1]
if sys.argv[1] == "fresh":
    assert (status["mode"], status["state"], status["batch"]) == ("simulation", "paused", "idle")
print("报告查询正常，执行器快照", status["availability"])' "$1"
}
start_observer
check_web fresh
observer_check stop executor
check_web unavailable
observer_check stop --timeout 3 web collector
python3 -B deploy/observer_data.py backup --reports "$work/report-data" --execution "$work/execution-data" --output "$work/backup"
python3 -B deploy/observer_data.py restore "$work/backup" --output "$work/restored"
export REPORT_DATA="$work/restored/report-data" EXECUTION_DATA="$work/restored/execution-data" STATUS_DATA="$work/restored/status"
printf 'REPORT_DATA=%s\nEXECUTION_DATA=%s\nSTATUS_DATA=%s\n' "$REPORT_DATA" "$EXECUTION_DATA" "$STATUS_DATA" >> "$work/check.env"
start_observer
check_web fresh
echo '统一部署验收通过。停用模拟服务期间仍可登录查询，恢复到新目录后批次未重复。'
