#!/usr/bin/env bash
# The checks CI runs, on this computer. CI covers Linux and Windows; macOS is checked here, by the
# pre-push hook in .githooks/ (enable once per clone: git config core.hooksPath .githooks).
#
#   scripts/check.sh            the working tree as it is: the tests and the frontend build only
#   scripts/check.sh <commit>   that commit, in a temporary worktree (what the hook does): the
#                               installer (./install.sh --yes --profile ci --no-start), the tests,
#                               then the background jobs, installed, restarted and removed
#
# The background-job check needs the UI's port (18780). If something of yours holds it, such as
# another app's always-on agent, name its launchd label(s) once per clone and the check stops them
# for that step and starts them again afterwards, whatever happens:
#   git config kiasume.check.pause "com.example.ui"
# It refuses to run if Kiasumé's own background jobs are already installed on this Mac, so a real
# install is never replaced. It never touches data/ in your clone or contacts job sites
# (LinkedIn is off in config.toml, so its job never contacts LinkedIn).
set -euo pipefail

PORT=18780
root=$(git rev-parse --show-toplevel)
agents="$HOME/Library/LaunchAgents"
uid=$(id -u)
tmp="" paused=()

say() { printf 'check: %s\n' "$*"; }
port_busy() { lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; }
ui_up() { for _ in $(seq 60); do curl -fs -o /dev/null "http://127.0.0.1:$PORT/" && return 0; sleep 1; done; return 1; }

ours() {  # is com.kiasume.<name> installed from this check's temporary worktree?
  [ -n "$tmp" ] && [ -f "$agents/com.kiasume.$1.plist" ] && grep -q "$tmp" "$agents/com.kiasume.$1.plist"
}

cleanup() {
  local status=$?
  set +e
  for name in ui linkedin; do
    if ours "$name"; then
      launchctl unload "$agents/com.kiasume.$name.plist" >/dev/null 2>&1
      rm -f "$agents/com.kiasume.$name.plist"
    fi
  done
  for label in ${paused[@]+"${paused[@]}"}; do
    say "starting $label again"
    launchctl bootstrap "gui/$uid" "$agents/$label.plist" 2>/dev/null || launchctl load "$agents/$label.plist"
  done
  if [ -n "$tmp" ]; then
    git -C "$root" worktree remove --force "$tmp" >/dev/null 2>&1 || rm -rf "$tmp"
    git -C "$root" worktree prune
  fi
  exit $status
}
trap cleanup EXIT
trap 'exit 130' INT TERM

if [ $# -eq 0 ]; then
  cd "$root"
  say "the working tree (tests and build; give a commit for the installer and background jobs too)"
  uv sync -q
  (cd frontend && { [ -d node_modules ] || npm ci --no-audit --no-fund --silent; } && npm run build --silent >/dev/null)
  say "frontend builds"
  PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -p no:cacheprovider
  exit 0
fi

sha=$(git rev-parse --verify "$1^{commit}")
[ "$(uname -s)" = Darwin ] || { echo "check: the installer and background-job steps are written for macOS" >&2; exit 1; }
for name in ui linkedin; do
  if [ -f "$agents/com.kiasume.$name.plist" ]; then
    echo "check: Kiasumé's $name background job is already installed on this Mac ($agents/com.kiasume.$name.plist);" >&2
    echo "check: not replacing a real install. Uninstall it, or push with --no-verify." >&2
    exit 1
  fi
done

# A real directory (not /var -> /private/var) so the plist's paths match what we look for.
tmp=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/kiasume-check.XXXXXX")" && pwd -P)
rmdir "$tmp"
git -C "$root" worktree add -q --detach "$tmp" "$sha"
cd "$tmp"
say "${sha:0:7} in a temporary worktree"

say "installer"
./install.sh --yes --profile ci --no-start > "$tmp/.install.log" 2>&1 || { tail -n 40 "$tmp/.install.log"; exit 1; }
say "installer finished (uv sync, frontend build, config.local.toml)"

say "tests"
PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -p no:cacheprovider

say "background jobs (launchd)"
for label in $(git -C "$root" config --get-all kiasume.check.pause 2>/dev/null | tr ', ' '\n\n'); do
  [ -n "$label" ] || continue
  if launchctl list "$label" >/dev/null 2>&1; then
    say "stopping $label for this step"
    launchctl bootout "gui/$uid/$label" 2>/dev/null || launchctl unload "$agents/$label.plist"
    paused+=("$label")
  fi
done
for _ in $(seq 20); do port_busy || break; sleep 1; done
if port_busy; then
  echo "check: port $PORT is in use, so the background-job check can't tell whose UI answers:" >&2
  lsof -nP -iTCP:$PORT -sTCP:LISTEN >&2
  echo "check: stop it, or name its launchd label in: git config kiasume.check.pause <label>" >&2
  exit 1
fi
(
  set -x
  uv run kiasume schedule install --only ui
  uv run kiasume schedule status
  ui_up
  uv run kiasume schedule restart --only ui
  sleep 3
  ui_up
  uv run kiasume schedule uninstall --only ui
  sleep 5
  if curl -fs -o /dev/null "http://127.0.0.1:$PORT/"; then echo "UI still up after uninstall"; exit 1; fi
  uv run kiasume schedule install --only linkedin
  uv run kiasume schedule status --only linkedin | grep installed
  uv run kiasume schedule uninstall --only linkedin
  uv run kiasume schedule status | grep -c "not installed" | grep -q 2
) > "$tmp/.jobs.log" 2>&1 || {
  tail -n 40 "$tmp/.jobs.log"; tail -n 30 "$tmp"/data/*.log 2>/dev/null; launchctl list | grep kiasume; exit 1
}
say "background jobs install, restart and uninstall"
say "${sha:0:7} passed on macOS"
