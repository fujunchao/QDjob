#!/usr/bin/env bash
# 仅在新建目录运行三个合成场景。镜像名称随临时项目变化，验收后一起撤回。
set -euo pipefail
cd "$(dirname "$0")/.."
docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( $# )); then
    echo '用法为 bash deploy/check-source.sh [--sudo-docker]' >&2
    exit 1
fi
"${docker_command[@]}" image inspect python:3.13-slim >/dev/null
if ! compgen -G 'wheels/*.whl' >/dev/null; then
    echo '请先按 SOURCE.md 准备报告端离线依赖包' >&2
    exit 1
fi
work=$(mktemp -d /tmp/qdjob-source-XXXXXXXX)
project=${work##*/}
project=${project,,}
compose_check() {
    "${docker_command[@]}" compose --env-file /dev/null -p "$project" -f compose.source.yml --profile check "$@"
}
cleanup_check() {
    if compose_check down --rmi local; then
        rm -rf -- "$work"
    else
        echo "临时项目 $project 未能撤回，保留 $work 供核对" >&2
        exit 1
    fi
}
trap cleanup_check EXIT
uid=$(id -u)
gid=$(id -g)
mkdir -m 700 "$work/input" "$work/output"
printf '%s\n' '{"simulation":true,"date":"2026-12-14","users":[]}' > "$work/input/empty.json"
if (( uid == 0 )); then
    uid=1000
    gid=1000
    chown "$uid:$gid" "$work/input" "$work/input/empty.json" "$work/output"
fi
compose_check config --quiet
compose_check build --no-cache source report-check
run_case() {
    local name=$1 sample=$2 expected=$3 trigger=$4 receipt code=0
    receipt=$(compose_check run --rm --no-deps -T --pull never --user "$uid:$gid" \
        -v "$work/input:/input:ro" -v "$work/output:/output" source \
        --simulate "$sample" --output "/output/$name" --trigger "$trigger") || code=$?
    if [[ $code != "$expected" || -z $receipt ]]; then
        echo "场景 $name 执行异常，退出码 $code" >&2
        exit 1
    fi
    compose_check run --rm --no-deps -T --pull never --user "$uid:$gid" \
        -v "$work/output/$name/history:/history:ro" report-check \
        python - "$name" "$receipt" < deploy/check_source_report.py
}
run_case missing /input/missing.json 2 manual
run_case empty /input/empty.json 0 manual
run_case sunday /opt/source/deploy/source-demo.json 0 scheduled
