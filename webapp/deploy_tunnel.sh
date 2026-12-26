#!/usr/bin/env bash
# Expose the local GPU inference server on a temporary public HTTPS URL.
set -euo pipefail

PORT="${SEETHROUGH_PORT:-8000}"

if ! command -v cloudflared >/dev/null 2>&1; then
  arch="$(uname -m)"
  case "$arch" in
    x86_64) cf_arch=amd64 ;;
    aarch64|arm64) cf_arch=arm64 ;;
    *) echo "Unsupported architecture: $arch; install cloudflared manually" >&2; exit 1 ;;
  esac
  echo "Installing cloudflared (${cf_arch})..."
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${cf_arch}" \
    -o /usr/local/bin/cloudflared
  chmod +x /usr/local/bin/cloudflared
fi

echo "Backend: http://127.0.0.1:${PORT}"
echo "Copy the https://<name>.trycloudflare.com URL below into the 'GPU backend' field on the website."
exec cloudflared tunnel --url "http://127.0.0.1:${PORT}"
