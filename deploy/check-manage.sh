#!/usr/bin/env bash
# 用两个独立的断网镜像和一次性工作目录验证管理端及只读报告。只在容器内访问回环地址。
set -euo pipefail
cd "$(dirname "$0")/.."
docker_command=(docker)
with_phone=0
for arg in "$@"; do
    case "$arg" in
        --sudo-docker) docker_command=(sudo -n docker) ;;
        --with-phone) with_phone=1 ;;
        *) echo '用法为 bash deploy/check-manage.sh [--sudo-docker] [--with-phone]' >&2; exit 1 ;;
    esac
done
if (( EUID == 0 )); then
    echo '请以普通用户运行验收脚本' >&2
    exit 1
fi
"${docker_command[@]}" image inspect python:3.13-slim >/dev/null
if ! compgen -G 'wheels/*.whl' >/dev/null; then
    echo '请先按 MANAGE.md 准备离线依赖包' >&2
    exit 1
fi
umask 077
work=$(mktemp -d /tmp/qdjob-manage-XXXXXXXX)
project=${work##*/}
project=${project,,}
mkdir -m 700 "$work/state"
unset MANAGE_PHONE_DIR MANAGE_PHONE_IMAGE
unset MANAGE_PASSWORD MANAGE_DATA MANAGE_UID MANAGE_GID MANAGE_IMAGE MANAGE_PACKAGES MANAGE_BIND MANAGE_PORT
cat > "$work/check.env" <<EOF
MANAGE_IMAGE=$project-web:check
MANAGE_PHONE_IMAGE=$project-phone:check
MANAGE_PHONE_DIR=$work/demo
MANAGE_DATA=$work/state
MANAGE_UID=$(id -u)
MANAGE_GID=$(id -g)
MANAGE_PACKAGES=offline
EOF
python3 -c 'import secrets; print(secrets.token_urlsafe(24))' > "$work/access"
cat > "$work/isolated.yml" <<EOF
services:
  web:
    build:
      network: none
    network_mode: none
    restart: "no"
    ports: !reset []
    volumes:
      - "$work/access:/check-password:ro"
  report:
    build:
      context: .
      dockerfile: Dockerfile.reports
      network: none
      args: {REPORT_PACKAGES: offline}
    network_mode: none
    user: "$(id -u):$(id -g)"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    tmpfs: ["/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777"]
    command: [python, "-"]
EOF
extra_files=()
compose_check() {
    "${docker_command[@]}" compose --env-file "$work/check.env" -p "$project" \
        -f compose.manage.yml "${extra_files[@]}" -f "$work/isolated.yml" "$@"
}
cleanup_check() {
    if compose_check down --rmi all; then
        rm -rf -- "$work"
    else
        echo "请核对临时项目 $project 和目录 $work" >&2
        exit 1
    fi
}
trap cleanup_check EXIT
compose_check config --quiet
compose_check build --pull=false web report
# 用真实命令初始化文件口令。一次性口令不写入命令行、镜像和输出。
cat "$work/access" "$work/access" | compose_check run --rm --no-deps -T --pull never web \
    python webui.py --mode manage --workdir /state --init-password
compose_check up --no-build --pull never -d --wait --wait-timeout 45 web
compose_check exec -T web python - create < deploy/check_manage.py
compose_check up --force-recreate --no-build --pull never -d --wait --wait-timeout 45 web
compose_check exec -T web python - readback < deploy/check_manage.py
compose_check run --rm --no-deps -T --pull never report python - report < deploy/check_manage.py
if (( with_phone )); then
    # 切换到同一服务的可选配置。沿用演练口令和空档案表，不读取主机已有的组件目录。
    compose_check down --rmi all
    mkdir -m 700 "$work/demo"
    printf '{}\n' > "$work/demo/login_data.json"
    printf '# 仅用于挂载检查\n' > "$work/demo/enctrypt_qidian.py"
    cat > "$work/demo/Login.py" <<'PY'
# qdjob-offline-fixture
from pathlib import Path


def _resource_path(name):
    return Path(__file__).with_name(name)


def get_random_phone():
    return {"app_data": {}}


class QDLogin_PhoneCode:
    def __init__(self, phonenum):
        assert phonenum == "13800138000"

    def init_device_info(self, device):
        return device["app_data"]["versioncode"] == "1656"

    def send_phonecode(self, *args):
        return True, "demo-only"

    def check_phonecode(self, marker, code):
        return marker == "demo-only" and code == "123456"

    def login_druidv6(self):
        return True
PY
    extra_files=(-f compose.manage.phone.yml)
    compose_check config --quiet
    compose_check build --pull=false web
    # 不带挂载启动镜像时，依赖可用，私有组件仍不存在。
    "${docker_command[@]}" run --rm --pull never --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges "$project-phone:check" python -c '
from pathlib import Path
import requests, Crypto.Cipher.DES3
assert not any((Path("core") / name).exists() for name in ("Login.py", "enctrypt_qidian.py", "login_data.json"))'
    compose_check up --no-build --pull never -d --wait --wait-timeout 45 web
    compose_check exec -T web python - phone < deploy/check_manage.py
fi
