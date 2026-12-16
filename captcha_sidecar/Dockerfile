FROM python:3.13-slim AS sandbox-build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY tdc_sandbox.c /tmp/tdc_sandbox.c
RUN gcc -O2 -Wall -Wextra -Werror /tmp/tdc_sandbox.c -o /tdc_sandbox \
    && gcc -O2 -Wall -Wextra -Werror -Wno-unused-function -DTDC_SANDBOX_LIBRARY -fPIC -shared \
        -Wl,-z,now /tmp/tdc_sandbox.c -o /tdc_sandbox.so

FROM python:3.13-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=60 \
    NODE_PATH=/usr/lib/node_modules

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        nodejs npm ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && node --version && npm --version

COPY requirements.txt ./
RUN pip install --no-cache-dir --retries 5 --index-url https://pypi.org/simple -r requirements.txt

# QDjob 的 TDC.js 来自响应体文件，不是 URL；用本地执行器替换包内默认执行器。
COPY tdc_executor_local.js /tmp/tdc_executor_local.js
RUN JS_DIR="$(python -c 'import crack_tcaptcha, pathlib; print(pathlib.Path(crack_tcaptcha.__file__).parent / "tdc" / "js")')" \
    && cp /tmp/tdc_executor_local.js "$JS_DIR/" \
    && cd "$JS_DIR" \
    && npm install --no-audit --no-fund \
    && echo "js dir: $JS_DIR" && ls "$JS_DIR" | head -20

COPY pairing.py server.py /app/
COPY --from=sandbox-build /tdc_sandbox /usr/local/bin/tdc_sandbox
COPY --from=sandbox-build /tdc_sandbox.so /usr/local/lib/tdc_sandbox.so
RUN chmod 0555 /usr/local/bin/tdc_sandbox \
    && chmod 0444 /usr/local/lib/tdc_sandbox.so \
    && mkdir -p /usr/share/qdjob /qdjob-data

# Build-time sandbox probe. It verifies that TDC runs as nobody, cannot read the
# mounted-secret locations, and cannot open a network socket. Fail closed when
# the build host kernel does not provide the required Landlock support.
RUN set -eu; \
    mkdir -p /qdjob-data /certs; \
    printf 'secret' > /qdjob-data/config.json; \
    printf 'secret' > /certs/server.key; \
    printf '%s\n' "const fs=require('fs'),net=require('net'),cp=require('child_process'); if(process.getuid()!==65534)process.exit(10); for(const p of ['/qdjob-data/config.json','/certs/server.key']){try{fs.readFileSync(p);process.exit(11)}catch(e){if(e.code!=='EACCES')process.exit(12)}} try{fs.writeFileSync('/tmp/tdc-write-test','x');process.exit(13)}catch(e){if(e.code!=='EACCES'&&e.code!=='EROFS')process.exit(14)} const s=new net.Socket(); s.on('error',e=>{if(e.code==='EPERM')process.exit(0);process.exit(16)}); s.connect(9,'127.0.0.1'); setTimeout(()=>process.exit(17),1000); const child=cp.spawnSync('/usr/bin/id'); if(!child.error||child.error.code!=='EPERM')process.exit(18); console.log('sandbox-probe-ok')" > /usr/share/qdjob/sandbox_probe.js; \
    /usr/local/bin/tdc_sandbox /usr/bin/node /usr/share/qdjob/sandbox_probe.js; \
    rm -rf /qdjob-data /certs /usr/share/qdjob/sandbox_probe.js; \
    mkdir -p /qdjob-data

EXPOSE 443
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsk https://127.0.0.1:443/healthz || exit 1

CMD ["python", "/app/server.py", "--port", "443", "--cert", "/certs/server.pem", "--key", "/certs/server.key"]
