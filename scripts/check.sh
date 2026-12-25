#!/usr/bin/env bash
# The checks CI runs, on this computer: the tests (the real PDF and extension ones too, with Chrome)
# and the frontend build. CI covers Linux and Windows; macOS is checked here, by the pre-push hook
# in .githooks/ (enable once per clone: git config core.hooksPath .githooks).
#
#   scripts/check.sh            the working tree as it is
#   scripts/check.sh <commit>   that commit, in a temporary worktree (what the hook does)
#
# It never installs or touches the background jobs (launchd), data/ or a running UI; the installer
# and schedule checks are not run here.
set -euo pipefail

root=$(git rev-parse --show-toplevel)
if [ $# -gt 0 ]; then
  sha=$(git rev-parse --verify "$1^{commit}")
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/kiasume-check.XXXXXX")
  trap 'git -C "$root" worktree remove --force "$tmp" >/dev/null 2>&1 || rm -rf "$tmp"' EXIT
  git -C "$root" worktree add -q --detach "$tmp" "$sha"
  cd "$tmp"
  echo "check: ${sha:0:7} in a temporary worktree"
else
  cd "$root"
  echo "check: the working tree"
fi

uv sync -q
(cd frontend && { [ -d node_modules ] && [ $# -eq 0 ] || npm ci --no-audit --no-fund --silent; } && npm run build --silent >/dev/null)
echo "check: frontend builds"
PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -p no:cacheprovider
