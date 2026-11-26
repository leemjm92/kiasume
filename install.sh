#!/usr/bin/env bash
# Kiasumé installer for macOS and Linux (Windows: install.ps1).
#
#   curl -fsSL https://raw.githubusercontent.com/leemjm92/kiasume/main/install.sh | bash
#   ./install.sh                       # from a clone: set up (or update) that clone
#
# Installs what's missing (git, uv, Claude Code, Google Chrome), asking first; anything that needs
# admin rights goes through sudo, which asks for your password. Then gets the code (the latest
# release), the prebuilt web UI, your config, your password, and starts the UI. Safe to rerun: it
# skips what's done and offers to update to a newer release.
#
# Options: --dir PATH (where to clone, default ~/kiasume)  --profile ID (your profile id)
#          --yes (answer yes to every install question)    --no-start (install only: no password,
#          source check or UI start; used by CI)
set -euo pipefail

REPO_URL="https://github.com/leemjm92/kiasume"
UI_URL="http://127.0.0.1:18780"

# Everything is inside main, so `curl | bash` has read the whole script before anything runs.
main() {
  DIR="${KIASUME_DIR:-$HOME/kiasume}" PROFILE="" YES=0 START=1
  while [ $# -gt 0 ]; do
    case "$1" in
      --dir) DIR="$2"; shift 2 ;;
      --profile) PROFILE="$2"; shift 2 ;;
      -y|--yes) YES=1; shift ;;
      --no-start) START=0; shift ;;
      -h|--help) sed -n '2,16p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; exit 0 ;;
      *) die "unknown option $1 (see --help)" ;;
    esac
  done
  OS="$(uname -s)" ARCH="$(uname -m)"
  case "$OS" in Darwin|Linux) ;; *) die "this script is for macOS and Linux; on Windows use install.ps1" ;; esac
  # Prompts read the terminal, so they work when the script itself arrives on stdin.
  TTY=/dev/tty
  { : <"$TTY"; } 2>/dev/null || TTY=""
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

  need_curl
  need_git
  get_code
  cd "$DIR"
  need_uv
  need_claude
  need_chrome
  say "Python packages (uv sync)"
  uv sync
  [ "${CHROMIUM_FALLBACK:-0}" = 1 ] && install_chromium
  get_frontend
  write_config
  claude_login
  if [ "$START" = 1 ]; then
    set_password
    say "Checking every job source answers (kiasume health)"
    uv run kiasume health || note "some sources didn't answer; the rest still work"
    start_ui
  fi
  done_message
}

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

ask() {  # ask "Install X?" -> true for yes (the default)
  [ "$YES" = 1 ] && return 0
  [ -n "$TTY" ] || die "$1 - no terminal to ask on; rerun with --yes"
  local a
  printf '%s [Y/n] ' "$1"
  read -r a <"$TTY" || a=""
  case "$a" in [nN]*) return 1 ;; *) return 0 ;; esac
}

as_root() {
  if [ "$(id -u)" = 0 ]; then "$@"
  elif have sudo; then note "(sudo may ask for your password)"; sudo "$@"
  else die "needs admin rights and there is no sudo: $*"
  fi
}

pkg_install() {  # Linux: one package manager command for whatever this distro has
  if have apt-get; then as_root apt-get update -qq && as_root apt-get install -y "$@"
  elif have dnf; then as_root dnf install -y "$@"
  elif have yum; then as_root yum install -y "$@"
  elif have pacman; then as_root pacman -Sy --noconfirm "$@"
  elif have zypper; then as_root zypper install -y "$@"
  else die "install $* with your package manager, then rerun"
  fi
}

need_curl() {
  have curl && return
  [ "$OS" = Linux ] || die "curl is missing"
  ask "curl is missing. Install it (needs admin)?" || die "curl is required"
  pkg_install curl
}

need_git() {
  if [ "$OS" = Darwin ]; then
    # /usr/bin/git is a stub until the Command Line Tools are installed.
    xcode-select -p >/dev/null 2>&1 && return
    ask "git needs Apple's Command Line Tools. Install them (macOS shows a dialog)?" || die "git is required"
    xcode-select --install >/dev/null 2>&1 || true
    until xcode-select -p >/dev/null 2>&1; do
      [ -n "$TTY" ] || die "finish the Command Line Tools install, then rerun"
      printf 'Finish the install in the dialog, then press Enter... '
      read -r _ <"$TTY"
    done
  else
    have git && return
    ask "git is missing. Install it (needs admin)?" || die "git is required"
    pkg_install git
  fi
}

is_checkout() { [ -f "$1/pyproject.toml" ] && grep -q '^name = "kiasume"' "$1/pyproject.toml"; }

latest_tag() {
  git ls-remote --tags --refs --sort=-v:refname "$REPO_URL" 'v*' 2>/dev/null | head -1 | sed 's#.*refs/tags/##'
}

get_code() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  if [ -n "$here" ] && is_checkout "$here"; then DIR="$here"
  elif is_checkout "$PWD"; then DIR="$PWD"
  fi
  local tag
  tag="$(latest_tag)"
  if is_checkout "$DIR"; then
    say "Using the code in $DIR"
    local now
    now="$(git -C "$DIR" describe --tags --exact-match 2>/dev/null || true)"
    if [ -n "$now" ] && [ -n "$tag" ] && [ "$now" != "$tag" ]; then
      if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
        note "$tag is out, but this clone has local changes; leaving it on $now"
      elif ask "Update from $now to $tag?"; then
        git -C "$DIR" fetch -q --tags && git -C "$DIR" -c advice.detachedHead=false checkout -q "$tag"
      fi
    fi
    return
  fi
  [ -e "$DIR" ] && die "$DIR exists but isn't a kiasume clone; pass --dir somewhere else"
  say "Downloading kiasume ${tag:-(main)} into $DIR"
  if [ -n "$tag" ]; then git -c advice.detachedHead=false clone -q --branch "$tag" "$REPO_URL" "$DIR"
  else git clone -q "$REPO_URL" "$DIR"
  fi
}

need_uv() {
  have uv && return
  ask "uv (installs Python and the app's packages; no admin needed) is missing. Install it?" || die "uv is required"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  have uv || die "uv installed but isn't on PATH; open a new terminal and rerun"
}

need_claude() {
  have claude && return
  ask "Claude Code (ranking and drafting run on your Claude subscription) is missing. Install it?" \
    || die "Claude Code is required"
  curl -fsSL https://claude.ai/install.sh | bash
  have claude || die "Claude Code installed but isn't on PATH; open a new terminal and rerun"
}

chrome_path() {
  if [ "$OS" = Darwin ]; then echo "/Applications/Google Chrome.app"; else echo "/opt/google/chrome/chrome"; fi
}

need_chrome() {
  [ -e "$(chrome_path)" ] && return
  if [ "$OS" = Linux ] && { [ "$ARCH" != x86_64 ] || ! { have apt-get || have dnf || have yum; }; }; then
    note "no Google Chrome build for this Linux; PDFs will use Playwright's Chromium instead"
    CHROMIUM_FALLBACK=1
    return
  fi
  if ! ask "Google Chrome (prints resume and cover-letter PDFs) is missing. Install it (needs admin)?"; then
    note "skipped: PDFs won't work until Chrome is installed"
    return
  fi
  local tmp
  tmp="$(mktemp -d)"
  if [ "$OS" = Darwin ]; then
    curl -fL --progress-bar -o "$tmp/chrome.dmg" \
      https://dl.google.com/chrome/mac/universal/stable/GGRO/googlechrome.dmg
    hdiutil attach -nobrowse -quiet -mountpoint "$tmp/mnt" "$tmp/chrome.dmg"
    cp -R "$tmp/mnt/Google Chrome.app" /Applications/ 2>/dev/null \
      || as_root cp -R "$tmp/mnt/Google Chrome.app" /Applications/
    hdiutil detach -quiet "$tmp/mnt"
  elif have apt-get; then
    curl -fL --progress-bar -o "$tmp/chrome.deb" \
      https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    as_root apt-get update -qq
    as_root apt-get install -y "$tmp/chrome.deb"
  else
    pkg_install https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm
  fi
  rm -rf "$tmp"
}

install_chromium() {
  say "Playwright's Chromium, for PDFs"
  if have apt-get && ask "Also install Chromium's system libraries (needs admin)?"; then
    uv run playwright install --with-deps chromium
  else
    uv run playwright install chromium
  fi
}

get_frontend() {
  local tag tmp
  tag="$(git describe --tags --exact-match 2>/dev/null || true)"
  tmp="$(mktemp -d)"
  if [ -n "$tag" ] && curl -fsSL -o "$tmp/frontend.zip" "$REPO_URL/releases/download/$tag/kiasume-frontend.zip"; then
    say "Web UI: the prebuilt one from release $tag"
    rm -rf frontend/dist
    uv run python -m zipfile -e "$tmp/frontend.zip" frontend/dist
    rm -rf "$tmp"
    return
  fi
  rm -rf "$tmp"
  say "Web UI: building it (no prebuilt one for this version)"
  need_node
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
}

NODE_HOME="$HOME/.local/share/kiasume/node"

node_ok() { have npm && have node && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 20 ]; }

need_node() {
  [ -x "$NODE_HOME/bin/node" ] && export PATH="$NODE_HOME/bin:$PATH"
  node_ok && return
  ask "Building the web UI needs Node.js 20+. Download it into $NODE_HOME (no admin needed)?" \
    || die "Node.js 20+ is required to build the UI"
  local os arch file
  case "$OS" in Darwin) os=darwin ;; *) os=linux ;; esac
  case "$ARCH" in x86_64|amd64) arch=x64 ;; arm64|aarch64) arch=arm64 ;; *) die "no Node.js build for $ARCH" ;; esac
  file="$(curl -fsSL https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt | grep -o "node-v[0-9.]*-$os-$arch.tar.gz" | head -1)"
  [ -n "$file" ] || die "couldn't find Node.js for $os-$arch on nodejs.org"
  rm -rf "$NODE_HOME" && mkdir -p "$NODE_HOME"
  curl -fL --progress-bar "https://nodejs.org/dist/latest-v22.x/$file" | tar -xz -C "$NODE_HOME" --strip-components 1
  export PATH="$NODE_HOME/bin:$PATH"
  node_ok || die "Node.js didn't install"
}

write_config() {
  [ -f config.local.toml ] && return
  say "Your profile id"
  note "A short lowercase name for you, e.g. alex. It names your folder under data/users/ and"
  note "can't easily change later."
  while ! [[ "$PROFILE" =~ ^[a-z][a-z0-9-]{0,30}$ ]]; do
    [ -n "$PROFILE" ] && note "lowercase letters, digits and dashes only, starting with a letter"
    [ -n "$TTY" ] || die "no profile id; rerun with --profile ID"
    printf 'Profile id: '
    read -r PROFILE <"$TTY" || PROFILE=""
  done
  sed "s/^admin = \"yourname\"/admin = \"$PROFILE\"/" config.local.example.toml > config.local.toml
  note "wrote config.local.toml (admin = \"$PROFILE\")"
}

claude_login() {
  claude auth status 2>/dev/null | grep -q '"loggedIn": *true' && return
  if [ "$START" = 1 ] && [ -n "$TTY" ]; then
    say "Log in to Claude (ranking and drafting run on your subscription)"
    claude auth login <"$TTY" || note "not logged in; run: claude auth login"
  else
    note "Claude Code isn't logged in yet; run: claude auth login"
  fi
}

set_password() {
  local users
  users="$(uv run kiasume user list)"
  [ -n "$users" ] && ! grep -q "(no password)" <<<"$users" && return
  say "Choose a password for the web UI"
  [ -n "$TTY" ] || die "no terminal to set a password on; run: uv run kiasume user passwd"
  uv run kiasume user passwd <"$TTY"
}

start_ui() {
  say "Starting the web UI (always on, restarts at login)"
  if ! uv run kiasume schedule install --only ui; then
    note "couldn't install the background job; start it by hand with: uv run kiasume ui"
    return
  fi
  for _ in $(seq 30); do curl -fs -o /dev/null "$UI_URL" && break; sleep 1; done
  if [ "$OS" = Darwin ]; then open "$UI_URL"
  elif have xdg-open && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then xdg-open "$UI_URL" >/dev/null 2>&1 || true
  fi
}

done_message() {
  say "Done"
  note "Kiasumé is in $DIR"
  if [ "$START" = 1 ]; then
    note "Open $UI_URL, log in, and onboarding walks you through your resume and search setup."
  else
    note "Next: cd $DIR && uv run kiasume user passwd && uv run kiasume schedule install --only ui"
  fi
  [ "$OS" = Linux ] && note "To keep the UI up after you log out: loginctl enable-linger \$USER"
  note "LinkedIn is off; read README.md \"LinkedIn: use at your own risk\" before turning it on."
  note "To update later, run this installer again."
}

main "$@"
