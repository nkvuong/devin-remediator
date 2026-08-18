#!/usr/bin/env bash
# Restart the cloudflared tunnel, extract its public URL, and patch the GitHub
# webhook on the Superset fork so issues events point at the new URL.
#
# Usage:
#   ./scripts/tunnel-and-webhook.sh                # auto-detects hook id for SUPerset_FORK
#   HOOK_ID=667267921 ./scripts/tunnel-and-webhook.sh   # skip the lookup
#
# Requires: cloudflared, gh (authed with repo scope), .env with
# GITHUB_WEBHOOK_SECRET and SUPERSET_FORK.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -f .env ]]; then
  echo "error: .env not found. Copy .env.example and fill it in first." >&2
  exit 1
fi

# shellcheck disable=SC1091
set -a; source .env; set +a

: "${SUPERSET_FORK:?SUPERSET_FORK must be set in .env}"
: "${GITHUB_WEBHOOK_SECRET:?GITHUB_WEBHOOK_SECRET must be set in .env}"

LOG=/tmp/cloudflared.log
PIDFILE=/tmp/cloudflared.pid

# Stop any existing tunnel from this script.
if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "stopping existing tunnel (pid $(cat "$PIDFILE"))"
  kill "$(cat "$PIDFILE")" 2>/dev/null || true
  rm -f "$PIDFILE"
fi
# Also free any stale cloudflared not tracked by our pidfile.
pkill -f "cloudflared tunnel --url http://localhost:8000" 2>/dev/null || true
sleep 1

echo "starting cloudflared tunnel → http://localhost:8000"
cloudflared tunnel --url http://localhost:8000 > "$LOG" 2>&1 &
echo $! > "$PIDFILE"

# Wait for the URL to appear in the log (up to 15s).
URL=""
for _ in $(seq 1 30); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | head -1 || true)"
  [[ -n "$URL" ]] && break
  sleep 0.5
done

if [[ -z "$URL" ]]; then
  echo "error: tunnel URL not found in $LOG within 15s. Last lines:" >&2
  tail -5 "$LOG" >&2
  exit 1
fi

WEBHOOK_URL="${URL}/webhook/github"
echo "tunnel up: $URL"
echo "webhook target: $WEBHOOK_URL"

# Wait for the tunnel to actually proxy (cloudflared prints the URL before the
# connection is registered, and the random subdomain's DNS can lag locally).
# Use Cloudflare DoH so we bypass a stale system resolver; fall back to default.
echo "waiting for tunnel to proxy…"
healthy=false
for _ in $(seq 1 60); do
  if curl -fsS --doh-url https://cloudflare-dns.com/dns-query -m 5 "$URL/healthz" >/dev/null 2>&1; then
    healthy=true
    break
  fi
  sleep 0.5
done

if [[ "$healthy" != true ]]; then
  echo "error: app not reachable via tunnel after 30s. Is uvicorn running on :8000?" >&2
  echo "local check: $(curl -fsS http://localhost:8000/healthz 2>&1 || echo 'FAILED')" >&2
  tail -5 "$LOG" >&2
  exit 1
fi
echo "app reachable through tunnel ✅"

# Resolve the webhook id if not provided.
HOOK_ID="${HOOK_ID:-}"
if [[ -z "$HOOK_ID" ]]; then
  HOOK_ID="$(gh api "repos/${SUPERSET_FORK}/hooks" --jq '.[] | select(.config.url | test("/webhook/github$")) | .id' | head -1 || true)"
fi

if [[ -z "$HOOK_ID" ]]; then
  echo "no existing /webhook/github hook found on ${SUPERSET_FORK}; creating one"
  gh api "repos/${SUPERSET_FORK}/hooks" \
    --method POST \
    -F active=true \
    -f name=web \
    -f 'events[]=issues' \
    -f "config[url]=${WEBHOOK_URL}" \
    -f 'config[content_type]=json' \
    -f "config[secret]=${GITHUB_WEBHOOK_SECRET}" \
    -f 'config[insecure_ssl]=0' \
    --jq ".id" | xargs -I{} echo "created hook id {} pointing at ${WEBHOOK_URL}"
else
  echo "patching hook ${HOOK_ID} on ${SUPERSET_FORK} → ${WEBHOOK_URL}"
  gh api "repos/${SUPERSET_FORK}/hooks/${HOOK_ID}" \
    --method PATCH \
    -f "config[url]=${WEBHOOK_URL}" \
    -f "config[content_type]=json" \
    -f "config[secret]=${GITHUB_WEBHOOK_SECRET}" \
    -f 'config[insecure_ssl]=0' \
    --jq '.config.url' | xargs -I{} echo "hook now points at {}"
fi

echo
echo "done. Issues events on ${SUPERSET_FORK} now fire ${WEBHOOK_URL}"
echo "tail tunnel logs: tail -f $LOG"
