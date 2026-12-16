#!/usr/bin/env bash
# 生成 captcha_sidecar 用的自签 CA 与服务器证书（SAN 同时覆盖 127.0.0.1 与旧域名）。
set -euo pipefail

DIR="${1:-certs}"
mkdir -p "$DIR"
umask 077

openssl genrsa -out "$DIR/ca.key" 2048
openssl req -x509 -new -nodes -key "$DIR/ca.key" -sha256 -days 3650 \
  -subj "/CN=QDjob Local Shim CA" -out "$DIR/ca.pem"

openssl genrsa -out "$DIR/server.key" 2048
openssl req -new -key "$DIR/server.key" -subj "/CN=janiquiz.dpdns.org" -out "$DIR/server.csr"

cat > "$DIR/server.ext" <<'EOF'
subjectAltName=DNS:janiquiz.dpdns.org,DNS:localhost,IP:127.0.0.1
EOF

openssl x509 -req -in "$DIR/server.csr" -CA "$DIR/ca.pem" -CAkey "$DIR/ca.key" \
  -CAcreateserial -out "$DIR/server.pem" -days 3650 -sha256 -extfile "$DIR/server.ext"

SYS=""
for candidate in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem; do
  if [ -f "$candidate" ]; then SYS="$candidate"; break; fi
done
if [ -z "$SYS" ]; then
  echo "找不到系统 CA bundle；请手工生成 $DIR/ca-bundle.pem = 系统 CA + $DIR/ca.pem" >&2
  exit 1
fi
cat "$SYS" "$DIR/ca.pem" > "$DIR/ca-bundle.pem"
rm -f "$DIR/server.csr" "$DIR/server.ext"
chmod 600 "$DIR"/*.key
echo "证书已生成: $DIR/{ca.pem,ca-bundle.pem,server.pem,server.key}"
