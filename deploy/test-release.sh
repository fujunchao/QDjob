#!/usr/bin/env bash
# 从核验过的解包目录断网运行全部测试。代码只读，安装和临时数据留在内存盘。
source "$(dirname "$0")/release-base.sh"
prepare_release_base
"${docker_command[@]}" run --rm --pull never --network none --read-only --user "$(id -u):$(id -g)" \
    --cap-drop ALL --security-opt no-new-privileges --pids-limit 96 \
    --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
    -e TZ=Asia/Shanghai -v "$PWD:/src:ro" -w /src "$base_id" sh -ec '
python -m pip install --no-cache-dir --disable-pip-version-check --no-index --only-binary=:all: --require-hashes \
  --find-links=/src/wheels --find-links=/src/test-wheels -r requirements-linux.lock -r requirements-test-linux.lock \
  --target=/tmp/deps >/dev/null
PYTHONPATH=/tmp/deps python -B -X utf8 -m pytest -q -p no:cacheprovider --tb=short "$@"' sh "$@"
