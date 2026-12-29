#!/usr/bin/env bash
# Black-box check of the Docker image as a hosting platform runs it: a random $PORT, a volume on
# /data and no token set. Also tries .dockerignore on planted files.
# Usage: bash scripts/ci/check_image.sh IMAGE
set -euo pipefail

image="$1"
name="openosint-check-$$"
port=$((20000 + RANDOM % 20000))
base="http://127.0.0.1:$port"
root="$(cd "$(dirname "$0")/../.." && pwd)"
planted="$(mktemp -d)"

cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$name" >/dev/null 2>&1 || true
  rm -rf "$planted"
}
trap cleanup EXIT

fail() { echo "FAIL: $*"; exit 1; }  # no container log here: it holds the generated password

# What .dockerignore lets through, tried on a throwaway folder: the checkout is not touched.
mkdir -p "$planted/context" "$planted/out"
cp "$root/.dockerignore" "$planted/context/"
for folder in . openosint openosint/web docs docs/docs; do
  mkdir -p "$planted/context/$folder/.private" "$planted/context/$folder/.claude"
  for file in .env .env.local config.env graph.db graph.db-wal CLAUDE.md debug.log .private/note .claude/note; do
    echo planted > "$planted/context/$folder/$file"
  done
done
echo allowed | tee "$planted/context/openosint/web/page.html" > "$planted/context/docs/docs/index.html"
printf 'FROM scratch\nCOPY . /\n' \
  | docker build -q -f - --output "type=local,dest=$planted/out" "$planted/context" >/dev/null
passed="$(cd "$planted/out" && find . -type f | sort | tr '\n' ' ')"
[ "$passed" = "./docs/docs/index.html ./openosint/web/page.html " ] || fail "wrong files pass .dockerignore: $passed"
echo "ok  .dockerignore keeps planted private files out, also inside openosint/ and docs/"

start() {
  docker run -d --name "$name" -e PORT="$port" -p "127.0.0.1:$port:$port" -v "$name:/data" "$image" >/dev/null
  for _ in $(seq 1 60); do
    [ "$(curl -s "$base/api/health" || true)" = '{"status":"ok"}' ] && return
    sleep 1
  done
  fail "no healthy answer on port $port"
}

page_header='X-OpenOSINT-Request: 1'  # API requests need it besides the password
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

start
token="$(docker logs "$name" 2>&1 | sed -n 's/.*password of this instance (any user name): //p')"
[ "${#token}" -ge 32 ] || fail "no generated password in the log"
echo "ok  healthy on PORT=$port, password generated"

for path in / /graph /docs/ /static/config.js /api/tools; do
  [ "$(code "$base$path")" = 401 ] || fail "$path is served without a login"
done
[ "$(code -u "me:wrong" "$base/")" = 401 ] || fail "a wrong password is accepted"
curl -fsS -u "me:$token" "$base/" | grep OpenOSINT >/dev/null || fail "the page does not load after the login"
[ "$(code -u "me:$token" "$base/api/tools")" = 403 ] || fail "the API answers without the page's header"
echo "ok  nothing is served without the password"

curl -fsS -u "me:$token" -H "$page_header" -H 'Content-Type: application/json' -d '{"input":"example.com"}' \
  "$base/api/run/generate_dorks" | grep '"status":"ok"' >/dev/null || fail "a keyless tool does not run"
curl -fsS -u "me:$token" -H "$page_header" -H 'Content-Type: application/json' -d '{"SHODAN_API_KEY":"ci-test-key"}' \
  "$base/api/setup" | grep '"applied":\["SHODAN_API_KEY"\]' >/dev/null || fail "a key cannot be saved"
echo "ok  a keyless tool runs and a key is saved"

# The allowlist of .dockerignore, plus what the build and the start command add.
extra="$(docker exec "$name" ls -A /app | grep -vxE 'pyproject\.toml|README\.md|LICENSE|openosint|docs|openosint\.egg-info|reports|\.env' || true)"
[ -z "$extra" ] || fail "unexpected files in the image: $extra"
[ "$(docker exec "$name" readlink /app/.env)" = /data/.env ] || fail "/app/.env is not the link to the volume"
private="$(docker exec "$name" find /app \( -name '.env*' -o -name .private -o -name .claude -o -name CLAUDE.md \
  -o -name config.env -o -name '*.db' -o -name '*.db-*' \) ! -path /app/.env)"
[ -z "$private" ] || fail "private files in the image: $private"
echo "ok  only the allowed files are in the image"

docker rm -f "$name" >/dev/null
start  # a new container on the same volume, as after a redeploy
if docker logs "$name" 2>&1 | grep -F "$token" >/dev/null; then fail "the password is printed again"; fi
curl -fsS -u "me:$token" -H "$page_header" "$base/api/setup/status" | python3 -c '
import json, sys
key = next(k for k in json.load(sys.stdin)["keys"] if k["key"] == "SHODAN_API_KEY")
assert key["configured"] and key["source"] == "config", key' || fail "the saved key is gone"
echo "ok  the password and the key survive a new container; the password is not printed again"
