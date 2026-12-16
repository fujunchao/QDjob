#!/usr/bin/env bash
# 仅构建离线模拟栈的三个镜像，不启动服务或修改数据目录。
source "$(dirname "$0")/release-base.sh"
if (( $# != 2 )) || [[ $1 != /* || ! -f $1 || ! $2 =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
    echo '用法为 bash deploy/build-release.sh [--sudo-docker] 环境文件绝对路径 独立项目名' >&2
    exit 1
fi
prepare_release_base
project=$2
compose=("${docker_command[@]}" compose --env-file "$1" -p "$project" -f compose.orchestration.yml)
"${compose[@]}" config --images | sort -u | python3 -I -c '
import sys
if set(sys.stdin.read().splitlines()) != {sys.argv[1] + "-" + kind + ":0.2.0" for kind in ("manage", "execution", "reports")}:
    sys.exit("请使用独立的 ORCHESTRATION_PREFIX 并与项目名保持一致")
' "$project"
# 离线导入不保证保留仓库摘要。按配置 ID 建临时标签，让本机 BuildKit 从本地解析。
tag=qdjob-release-base:$(python3 -I -c 'import secrets; print(secrets.token_hex(12))')
"${docker_command[@]}" image tag "$base_id" "$tag"
trap '"${docker_command[@]}" image rm "$tag" >/dev/null' EXIT
"${compose[@]}" -f - build --pull=false manager executor collector <<EOF
services:
  manager:
    build:
      network: none
      args: {PYTHON_BASE: "$tag", MANAGE_PACKAGES: locked}
  executor:
    build:
      network: none
      args: {PYTHON_BASE: "$tag"}
  collector:
    build:
      network: none
      args: {PYTHON_BASE: "$tag", REPORT_PACKAGES: locked}
EOF
