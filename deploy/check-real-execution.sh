#!/usr/bin/env bash
# 二开真实执行器隔离验收：临时项目、空用户配置、自签测试证书，不接真实账号，不改生产。
# 覆盖：镜像构建、真实 runner 启动、交接激活、跨分钟定时真实批次、日志/只读报告解析、重启保持暂停。
set -euo pipefail
cd "$(dirname "$0")/.."
docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( $# != 0 )); then
    echo "用法：bash deploy/check-real-execution.sh [--sudo-docker]" >&2
    exit 1
fi

for name in REAL_EXECUTION_IMAGE REAL_EXECUTION_DATA REAL_EXECUTION_RUNTIME REAL_EXECUTION_STATE \
            REAL_EXECUTION_STATUS REAL_EXECUTION_CERTS REAL_EXECUTION_UID REAL_EXECUTION_GID \
            REAL_EXECUTION_STOP_GRACE CAPTCHA_IMAGE; do
    unset "$name"
done
work=$(mktemp -d /tmp/qdjob-real-check-XXXXXXXX)
suffix=${work##*-}
suffix=${suffix,,}
project="qdjob-real-check-${suffix}"
image="qdjob-execution-real:check-${suffix}"
cap=${CAPTCHA_IMAGE:-qdjob-tcap-shim:0.2.0}
run_uid=$(id -u)
run_gid=$(id -g)
if (( run_uid == 0 )); then
    run_uid=1000
    run_gid=1000
fi
mkdir -p "$work/runtime" "$work/state" "$work/status" "$work/reports" "$work/certs"
printf '%s\n' '{"users":[]}' > "$work/runtime/config.json"
printf '%s\n' '* * * * *' > "$work/runtime/crontab.txt"

compose_check() {
    "${docker_command[@]}" compose -p "$project" --env-file "$work/check.env" -f compose.execution-real.yml "$@"
}
cleanup_check() {
    local state=0
    compose_check down --remove-orphans >/dev/null 2>&1 || state=1
    "${docker_command[@]}" image rm "$image" >/dev/null 2>&1 || true
    if (( state == 0 )); then
        rm -rf -- "$work"
    else
        echo "临时项目 $project 未能撤回，保留 $work 供核对" >&2
    fi
}
trap cleanup_check EXIT

if ! "${docker_command[@]}" image inspect "$cap" >/dev/null 2>&1; then
    echo "缺少本地验证码镜像 $cap；请先构建 captcha_sidecar 或设置 CAPTCHA_IMAGE" >&2
    exit 1
fi
if ! bash captcha_sidecar/make-certs.sh "$work/certs" >"$work/certs.log" 2>&1; then
    cat "$work/certs.log" >&2
    exit 1
fi
if (( $(id -u) == 0 )); then
    chown -R "$run_uid:$run_gid" "$work"
fi
chmod 600 "$work/certs"/*.key
cat > "$work/check.env" <<EOF
REAL_EXECUTION_IMAGE=$image
CAPTCHA_IMAGE=$cap
REAL_EXECUTION_DATA=$work
REAL_EXECUTION_UID=$run_uid
REAL_EXECUTION_GID=$run_gid
REAL_EXECUTION_RUNTIME=$work/runtime
REAL_EXECUTION_STATE=$work/state
REAL_EXECUTION_STATUS=$work/status
REAL_EXECUTION_CERTS=$work/certs
EXECUTION_CRON='* * * * *'
REAL_EXECUTION_STOP_GRACE=2h
EOF
chmod 600 "$work/check.env"

check_reply() {
    local reply code=0
    reply=$(compose_check exec -T executor python execution_service.py "$1" --workdir /state) || code=$?
    printf '%s %s\n' "$1" "$reply"
    [[ $code == "${3:-0}" && $reply == *"$2"* ]]
}
wait_for() {
    local needle=$1 deadline=$((SECONDS + 100)) reply
    while (( SECONDS < deadline )); do
        if reply=$(compose_check exec -T executor python execution_service.py status --workdir /state 2>/dev/null); then
            if [[ $reply == *"$needle"* ]]; then
                printf '%s\n' "$reply"
                return 0
            fi
        fi
        sleep 1
    done
    echo "等待真实执行器状态超时" >&2
    return 1
}

echo "构建二开真实执行镜像 $image"
if ! "${docker_command[@]}" build --pull=false -t "$image" -f Dockerfile.execution-real . >"$work/build.log" 2>&1; then
    tail -60 "$work/build.log" >&2
    exit 1
fi
if ! compose_check up -d --no-build --pull never --wait --wait-timeout 90 >"$work/up.log" 2>&1; then
    tail -60 "$work/up.log" >&2
    exit 1
fi
check_reply status '"mode": "executable"'
check_reply status '"state": "paused"'
check_reply status '"version": "v1.4.5-secondary"'
check_reply activate '"reason": "legacy_enabled"' 2

touch "$work/runtime/.qdjob_schedule_disabled"
if (( $(id -u) == 0 )); then
    chown "$run_uid:$run_gid" "$work/runtime/.qdjob_schedule_disabled"
fi
check_reply status '"issues": []'
check_reply activate '"ok": true'
echo "等待下一分钟的二开真实定时批次"
closed=$(wait_for '"state": "closed"' )
[[ $closed == *'"exit_code": 0'* ]]
log="$work/runtime/logs/manual_run.log"
[[ $(grep -c '定时 执行 run=' "$log") == 1 ]]
[[ $(grep -c '批次结束' "$log") == 1 ]]
[[ $(grep -c '退出码 0' "$log") == 1 ]]
if grep -q '执行 模拟' "$log"; then
    echo '真实批次日志意外带模拟标记' >&2
    exit 1
fi

run_id=$(PYTHONPATH="$PWD/QDjob_editor" PYTHONDONTWRITEBYTECODE=1 python3 - "$work/reports/reports.sqlite3" "$work/runtime/logs" <<'PY'
import sys
from pathlib import Path
from runtime.run_history import RunHistory
db = Path(sys.argv[1])
page = RunHistory(db, Path(sys.argv[2])).query()
assert page["total"] == 1 and len(page["items"]) == 1
item = page["items"][0]
assert item.get("simulation") is not True
assert item["trigger"] == "scheduled" and item["process"] == "normal"
assert item["exit_code"] == 0 and item["finished_at"]
print(item["id"])
PY
)
grep -q "run=$run_id" "$log"
echo "报告解析：run=$run_id，进程正常、退出码 0、非模拟批次"

echo "重启真实执行器，核对保持暂停"
compose_check restart executor >/dev/null 2>&1
for _ in $(seq 1 30); do
    if compose_check exec -T executor python execution_service.py status --workdir /state >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
restarted=$(wait_for '"state": "paused"')
[[ $restarted == *'"state": "closed"'* && $restarted == *'"exit_code": 0'* ]]
check_reply manual '"reason": "paused"' 2
[[ $(grep -c '定时 执行 run=' "$log") == 1 ]]
echo "验收通过：二开真实镜像构建、跨分钟定时真实批次、非模拟日志与报告、重启暂停。临时项目已清理。"