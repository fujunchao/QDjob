#!/usr/bin/env bash
# 由发行构建和回归入口加载。校验通过后才允许向当前 Docker 引擎导入缺少的镜像。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
docker_command=(docker)
if [[ ${1:-} == --sudo-docker ]]; then
    docker_command=(sudo -n docker)
    shift
fi
if (( EUID == 0 )); then
    echo '请以普通用户运行，需要时追加 --sudo-docker 作为首个参数' >&2
    exit 1
fi
umask 077
prepare_release_base() {
    base_id=$(python3 -IB deploy/release.py check)
    if ! "${docker_command[@]}" image inspect "$base_id" >/dev/null 2>&1; then
        python3 -IB deploy/release.py base-stream | "${docker_command[@]}" image load
    fi
    local identity
    identity=$("${docker_command[@]}" image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$base_id")
    [[ $identity == "$base_id linux/amd64" ]] || { echo '基础镜像与发行物料不匹配' >&2; exit 1; }
}
