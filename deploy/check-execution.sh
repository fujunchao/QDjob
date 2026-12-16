#!/usr/bin/env bash
# 用已构建的执行镜像进行真实跨分钟验收。只操作新建的模拟目录和独立 Compose 项目。
set -euo pipefail
cd "$(dirname "$0")/.."
docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( $# != 0 )); then
    echo '用法：bash deploy/check-execution.sh [--sudo-docker]' >&2
    exit 1
fi

unset EXECUTION_DATA EXECUTION_CRON EXECUTION_UID EXECUTION_GID
work=$(mktemp -d /tmp/qdjob-execution-XXXXXXXX)
project="qdjob-check-${work##*-}"
project=${project,,}
mkdir -m 700 "$work/mock-plan" "$work/state"
uid=$(id -u)
gid=$(id -g)
if (( uid == 0 )); then
    uid=1000
    gid=1000
    chown "$uid:$gid" "$work/mock-plan" "$work/state"
fi
printf '%s\n' '* * * * *' > "$work/mock-plan/crontab.txt"
chmod 644 "$work/mock-plan/crontab.txt"
cat > "$work/check.env" <<EOF
EXECUTION_DATA=$work
EXECUTION_UID=$uid
EXECUTION_GID=$gid
EXECUTION_CRON='* * * * *'
EOF

compose_check() {
    "${docker_command[@]}" compose -p "$project" --env-file "$work/check.env" -f compose.execution.yml "$@"
}
cleanup_check() {
    if compose_check down; then
        rm -rf -- "$work"
    else
        echo "临时项目 $project 未能撤回，保留 $work 供核对" >&2
        exit 1
    fi
}
trap cleanup_check EXIT

start_check() {
    compose_check up -d --no-build --pull never --wait --wait-timeout 30
}
check_reply() {
    local reply code=0
    reply=$(compose_check exec -T executor python execution_service.py "$1" --workdir /state) || code=$?
    printf '%s %s\n' "$1" "$reply"
    [[ $code == "${3:-0}" && $reply == *"$2"* ]]
}
wait_for_run() {
    local deadline=$((SECONDS + 75))
    until [[ -f $work/state/.qdjob_run.json ]]; do
        if (( SECONDS >= deadline )); then
            echo '等待定时任务超时' >&2
            return 1
        fi
        sleep 0.2
    done
}

start_check
check_reply status '"mode": "simulation"'
check_reply activate '"reason": "legacy_enabled"' 2
touch "$work/mock-plan/.qdjob_schedule_disabled"
check_reply activate '"ok": true'
echo '等待下一分钟的模拟任务，验证正常停服。'
wait_for_run
check_reply status '"running": true'
compose_check stop executor
log="$work/state/logs/manual_run.log"
[[ $(grep -c '定时 执行 run=' "$log") == 1 && $(grep -c '退出码 0' "$log") == 1 ]]
start_check
check_reply status '"state": "paused"'
check_reply status '"exit_code": 0'
check_reply manual '"reason": "paused"' 2
check_reply activate '"ok": true'
printf '%s\n' '23 8 * * *' > "$work/mock-plan/crontab.txt"
sleep 3
check_reply status '"state": "paused"'
check_reply activate '"reason": "changed"' 2
printf '%s\n' '* * * * *' > "$work/mock-plan/crontab.txt"
check_reply activate '"ok": true'
echo '等待下一分钟的模拟任务，验证容器被强制中断后的保护。'
wait_for_run
compose_check kill -s SIGKILL executor
start_check
check_reply status '"state": "paused"'
check_reply status '"state": "unknown"'
check_reply activate '"reason": "unknown"' 2
check_reply manual '"reason": "paused"' 2
[[ $(grep -c '定时 执行 run=' "$log") == 2 && $(grep -c '退出码 0' "$log") == 1 ]]
echo '验收通过。两次定时触发，正常停服时写回结果，强制中断后拒绝重入。'
