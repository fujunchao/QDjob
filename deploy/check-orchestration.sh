#!/usr/bin/env bash
# 在随机项目和全新目录中演练新装、备份、升级和回滚。只使用生成的虚构档案。
set -euo pipefail
cd "$(dirname "$0")/.."
current=$PWD
sudo_flag=()
if [[ ${1:-} == --sudo-docker ]]; then sudo_flag=(--sudo-docker); fi
source deploy/release-base.sh
previous=$current
if [[ $# == 2 && $1 == --previous && $2 == /* && -f $2/compose.orchestration.yml ]]; then
    previous=$(realpath "$2")
    shift 2
fi
if (( $# )); then
    echo '用法为 bash deploy/check-orchestration.sh [--sudo-docker] [--previous 可信的8D源码目录绝对路径]' >&2
    exit 1
fi
if [[ -f RELEASE.json ]]; then
    prepare_release_base
else
    compgen -G 'wheels/*.whl' >/dev/null || { echo '请先准备离线安装包' >&2; exit 1; }
fi
if [[ $previous != "$current" || ! -f RELEASE.json ]]; then
    # 8D 的构建文件固定使用公共标签，仅在它已存在且与发行锁一致时演练旧版。
    id=$(python3 -I -c 'import json; print(json.load(open("deploy/python-image.json"))["id"])')
    [[ $("${docker_command[@]}" image inspect python:3.13-slim --format '{{.Id}}') == "$id" ]]
fi
work=$(mktemp -d /tmp/qdjob-orchestration-XXXXXXXX)
project=${work##*/}
project=${project,,}
mkdir -p "$work"/initial/{manager,switches,status,executor/{mock-plan,state/logs},report/{history,state}}
printf '%s\n' '*/2 * * * *' > "$work/initial/executor/mock-plan/crontab.txt"
unset MANAGE_UID MANAGE_GID MANAGE_PASSWORD MANAGE_IMAGE MANAGE_PACKAGES MANAGE_DATA MANAGE_PORT MANAGE_BIND
unset REPORT_UID REPORT_GID REPORT_IMAGE REPORT_PACKAGES REPORT_DATA REPORT_LOG_DIR REPORT_PORT REPORT_BIND REPORT_NETWORKS
unset EXECUTION_UID EXECUTION_GID EXECUTION_IMAGE EXECUTION_DATA EXECUTION_CRON STATUS_DATA
unset ORCHESTRATION_PREFIX ORCHESTRATION_DATA ORCHESTRATION_UID ORCHESTRATION_GID
cat > "$work/isolated.yml" <<EOF
services:
  manager:
    build: {network: none}
    restart: "no"
    ports: !reset []
    network_mode: none
    volumes: ["$work/manager-password:/check-password:ro"]
  executor:
    restart: "no"
  collector:
    build: {network: none}
    restart: "no"
  web:
    restart: "no"
    ports: !reset []
    network_mode: none
    volumes: ["$work/web-password:/check-password:ro"]
EOF
orchestration_check() {
    "${docker_command[@]}" compose -p "$project" --env-file "$work/check.env" \
        -f "$stack_dir/compose.orchestration.yml" -f "$work/isolated.yml" "$@"
}
select_stack() {
    stack_dir=$1
    data=$work/$2
    local version=0.2.0
    if [[ $stack_dir != "$current" ]]; then version=0.1.0; fi
    sed -e "s|^ORCHESTRATION_DATA=.*|ORCHESTRATION_DATA=$data|" \
        -e "s/^ORCHESTRATION_UID=.*/ORCHESTRATION_UID=$(id -u)/" \
        -e "s/^ORCHESTRATION_GID=.*/ORCHESTRATION_GID=$(id -g)/" \
        -e "s|^EXECUTION_CRON=.*|EXECUTION_CRON='*/2 * * * *'|" .env.orchestration.example > "$work/check.env"
    cat >> "$work/check.env" <<EOF
ORCHESTRATION_PREFIX=$project
MANAGE_PACKAGES=offline
REPORT_PACKAGES=offline
EOF
    orchestration_check config --format json | python3 -I -c '
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
services = json.load(sys.stdin)["services"]
images = {"manager": "manage", "executor": "execution", "collector": "reports", "web": "reports"}
assert services.keys() == images.keys()
for name, service in services.items():
    assert service["image"] == sys.argv[2] + "-" + images[name] + ":" + sys.argv[3] and service["read_only"]
    assert not service["user"].startswith("0:") and service["network_mode"] == "none" and not service.get("ports")
    assert all(root in Path(v["source"]).resolve().parents for v in service["volumes"])
assert "--simulate-profiles" in services["executor"]["command"]
' "$work" "$project" "$version"
    echo "模拟项目 $project 使用 $version，数据副本 $2"
}
cleanup_orchestration() {
    if ! orchestration_check down --timeout 10; then
        echo "请核对临时项目 $project 和目录 $work" >&2
        exit 1
    fi
    local image
    for image in "$project"-{manage,execution,reports}:{0.1.0,0.2.0}; do
        if "${docker_command[@]}" image inspect "$image" >/dev/null 2>&1; then
            "${docker_command[@]}" image rm "$image" >/dev/null
        fi
    done
    [[ $work == /tmp/qdjob-orchestration-???????? && $(realpath "$work") == "$work" ]]
    rm -rf -- "$work"
}
select_stack "$current" initial
trap cleanup_orchestration EXIT
if [[ -f RELEASE.json ]]; then
    bash deploy/build-release.sh "${sudo_flag[@]}" "$work/check.env" "$project"
else
    orchestration_check build --pull=false manager executor collector
fi
if [[ $previous != "$current" ]]; then
    select_stack "$previous" initial
    orchestration_check build --pull=false manager executor collector
fi
for service in manager web; do
    mode=manage
    if [[ $service == web ]]; then mode=reports; fi
    python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))' > "$work/$service-password"
    cat "$work/$service-password" "$work/$service-password" | orchestration_check run --rm --no-deps \
        -T --pull never "$service" python webui.py --mode "$mode" --workdir /state --init-password
done
start_check() {
    orchestration_check up -d --no-build --pull never --wait --wait-timeout 90 "$@"
}
check_step() {
    local service=$1
    shift
    orchestration_check exec -T "$service" python - "$@" < deploy/check_orchestration.py
}
control_check() {
    orchestration_check exec -T executor python execution_service.py "$1" --workdir /state
}
check_history() {
    control_check status | grep -q '"state": "paused"'
    check_step manager restored
    check_step web reports "$scheduled" "$manual"
}
start_check
check_step manager create
if control_check activate > "$work/denied"; then exit 1; fi
grep -q 'legacy_enabled' "$work/denied"
touch "$data/executor/mock-plan/.qdjob_schedule_disabled"
echo '等待下一次偶数分钟，核对定时任务及同分钟重复提交保护。'
scheduled=$(check_step executor scheduled)
check_step manager edit
echo '等待奇数分钟，通过同一个执行服务提交手动批次。'
manual=$(check_step executor manual)
[[ $scheduled != "$manual" ]]
control_check pause
check_step web reports "$scheduled" "$manual"
start_check --force-recreate executor manager collector
check_history
orchestration_check down
backup_tool=(python3 -IB deploy/observer_data.py)
"${backup_tool[@]}" backup-stack --data "$data" --output "$work/backup"
"${backup_tool[@]}" verify "$work/backup"
for phase in upgrade rollback; do
    "${backup_tool[@]}" restore "$work/backup" --output "$work/$phase"
    if [[ $phase == upgrade ]]; then
        select_stack "$current" "$phase"
    else
        select_stack "$previous" "$phase"
    fi
    [[ ! -e $data/switches/tasks.json && ! -e $data/status/execution.json ]]
    start_check
    check_history
    cmp "$data/switches/tasks.json" "$work/initial/switches/tasks.json"
    cmp "$data/executor/state/logs/manual_run.log" "$work/initial/executor/state/logs/manual_run.log"
    if [[ $phase == upgrade ]]; then
        check_step manager change
        if cmp -s "$data/switches/tasks.json" "$work/initial/switches/tasks.json"; then exit 1; fi
    fi
    if [[ $phase == upgrade ]]; then orchestration_check down; fi
done
echo '演练通过。两份档案、版本覆盖、开关、两批历史和退出码一致。重建和恢复后保持暂停，升级副本的改动没有进入回滚数据。'
