#!/bin/sh
# Installs hage from a release with uv. Run it from the release page or the README one-liner.
set -eu

STAMPED_VERSION=""
PYTHON_VERSION="3.14"
XCODE_STUBS="/usr/bin"
UV_MINIMUM="0.9.13"
UV_VERSION="0.13.9"
UV_INSTALLER_SHA256="ccc888115ac831bd9c30855c1d4abeae32fce679701d2aac8e72eb0beffb41c2"
TOAD_PIN="batrachian-toad==0.6.20"
CLAUDE_ADAPTER="@agentclientprotocol/claude-agent-acp"
HOMEBREW_INSTALLER="https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"

die() {
    printf 'install.sh: %s\n' "$*" >&2
    exit 1
}

# version_at_least FOUND MINIMUM: true when FOUND is MINIMUM or later (dotted numbers).
version_at_least() {
    _have=$1
    _want=$2
    while [ -n "$_have" ] || [ -n "$_want" ]; do
        _h=${_have%%.*}
        _w=${_want%%.*}
        [ "${_h:-0}" -gt "${_w:-0}" ] && return 0
        [ "${_h:-0}" -lt "${_w:-0}" ] && return 1
        case $_have in *.*) _have=${_have#*.} ;; *) _have= ;; esac
        case $_want in *.*) _want=${_want#*.} ;; *) _want= ;; esac
    done
    return 0
}

# has_tool NAME: NAME is on PATH and is not a macOS stub, which only opens the install dialog.
has_tool() {
    _path="$(command -v "$1")" || return 1
    if [ "$(uname -s)" = Darwin ] && [ "$_path" = "$XCODE_STUBS/$1" ]; then
        _dev="$(xcode-select -p 2>/dev/null)" && [ -x "$_dev/usr/bin/$1" ]
        return
    fi
}

warn_missing_prerequisites() {
    missing=
    for tool in git python3; do
        has_tool "$tool" || missing="${missing:+$missing }$tool"
    done
    [ -n "$missing" ] || return 0
    printf 'install.sh: warning: missing %s; hook shims run with python3, and hage update of a checkout needs git\n' \
        "$missing" >&2
    if [ "$(uname -s)" = Darwin ]; then
        printf 'install.sh: to install them, run: xcode-select --install\n' >&2
    elif command -v apt-get >/dev/null 2>&1; then
        printf 'install.sh: to install them, run: sudo apt install %s\n' "$missing" >&2
    else
        printf 'install.sh: install them with the package manager of your system\n' >&2
    fi
}

TTY="${HAGE_TTY:-/dev/tty}"
DONE=""
LEFT=""

done_step() { DONE="$DONE
  - $1"; }
left_step() { LEFT="$LEFT
  - $1"; }

# ask QUESTION: yes with HAGE_YES=1; else the answer read from the terminal; no terminal is a no.
ask() {
    [ "${HAGE_YES:-}" = 1 ] && return 0
    { printf '%s [Y/n] ' "$1" >>"$TTY"; } 2>/dev/null || return 1
    read -r _answer <"$TTY" 2>/dev/null || return 1
    case "$_answer" in "" | [Yy]*) return 0 ;; *) return 1 ;; esac
}

# offer WHAT COMMAND...: asks, then runs the command; a no or a failure leaves it for the user.
offer() {
    _what="$1"
    shift
    if ask "Install $_what now with: $*?"; then
        if "$@" </dev/null; then
            done_step "$_what"
            return 0
        fi
        left_step "$_what failed; run: $*"
    else
        left_step "install $_what: $*"
    fi
    return 1
}

find_brew() {
    command -v brew >/dev/null 2>&1 && return 0
    for _brew in ${HAGE_BREW_PATHS:-/opt/homebrew/bin/brew /usr/local/bin/brew}; do
        if [ -x "$_brew" ]; then
            eval "$("$_brew" shellenv)"
            return 0
        fi
    done
    return 1
}

install_homebrew() {
    _script="$(curl -fsSL "$HOMEBREW_INSTALLER")" || return 1
    /bin/bash -c "$_script" <"$TTY"
}

setup_command_line_tools() {
    [ "$(uname -s)" = Darwin ] || return 0
    has_tool git && has_tool python3 && return 0
    if ask "Install the Xcode Command Line Tools (git, python3) now with: xcode-select --install?"; then
        if xcode-select --install </dev/null; then
            left_step "finish the Command Line Tools dialog that opened"
        else
            left_step "install git and python3: xcode-select --install"
        fi
    else
        left_step "install git and python3: xcode-select --install"
    fi
}

setup_node() {
    command -v npm >/dev/null 2>&1 && return 0
    if [ "$(uname -s)" != Darwin ]; then
        left_step "install Node.js (npm), then rerun this installer: sudo apt install nodejs npm"
        return 1
    fi
    if ! find_brew; then
        if ask "The Claude adapter needs Node.js, and Node.js needs Homebrew. Install Homebrew now (it asks for your password)?"; then
            if install_homebrew && find_brew; then
                done_step "Homebrew"
            else
                left_step "install Homebrew (https://brew.sh), then rerun this installer"
                return 1
            fi
        else
            left_step "install Homebrew (https://brew.sh) and Node.js (brew install node), then rerun this installer"
            return 1
        fi
    fi
    offer "Node.js (for the Claude adapter)" brew install node
}

setup_claude_adapter() {
    command -v claude >/dev/null 2>&1 || return 0
    command -v claude-agent-acp >/dev/null 2>&1 && return 0
    setup_node || return 0
    offer "the Claude adapter (claude-agent-acp)" npm install -g "$CLAUDE_ADAPTER"
}

setup_hage() {
    agents=""
    for agent in claude codex; do
        command -v "$agent" >/dev/null 2>&1 && agents="${agents:+$agents }$agent"
    done
    plan="${agents:+the hage hooks and skills for $agents, }Toad (the terminal chat)"
    [ "$(uname -s)" = Darwin ] && plan="$plan, the hage daemon and web page at login"
    if ! ask "Set up $plan?"; then
        left_step "set up hage: run this installer again and answer yes, or see: hage doctor"
        return 0
    fi
    for agent in $agents; do
        if "$HAGE_BIN" hook install --agent "$agent" </dev/null; then
            done_step "hage hooks and skills for $agent"
        else
            left_step "hage hooks for $agent failed; run: hage hook install --agent $agent"
        fi
    done
    if command -v toad >/dev/null 2>&1 || "$UV" tool install --python "$PYTHON_VERSION" "$TOAD_PIN" </dev/null; then
        done_step "Toad"
    else
        left_step "Toad failed; run: uv tool install --python $PYTHON_VERSION $TOAD_PIN"
    fi
    [ "$(uname -s)" = Darwin ] || return 0
    for service in daemon web; do
        if "$HAGE_BIN" "$service" install </dev/null; then
            done_step "hage $service at login"
        else
            left_step "hage $service at login failed; run: hage $service install"
        fi
    done
}

run_setup() {
    setup_command_line_tools || true
    setup_claude_adapter || true
    setup_hage || true
    echo
    echo "hage $version is installed."
    [ -z "$DONE" ] || printf 'Set up:%s\n' "$DONE"
    [ -z "$LEFT" ] || printf 'Left for you:%s\n' "$LEFT"
    echo "To check everything, run: hage doctor"
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

# Sets UV to the uv that the pinned installer put in its default folder.
install_pinned_uv() {
    command -v curl >/dev/null 2>&1 || die "uv is not on PATH, and installing it needs curl"
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    url="https://astral.sh/uv/$UV_VERSION/install.sh"
    curl --proto '=https' --tlsv1.2 -fsSL -o "$work/install.sh" "$url" ||
        die "could not download $url"
    got="$(sha256_of "$work/install.sh")"
    [ "$got" = "$UV_INSTALLER_SHA256" ] ||
        die "the uv installer at $url has SHA-256 $got, not $UV_INSTALLER_SHA256; stopped"
    sh "$work/install.sh" || die "the uv installer failed"
    UV=""
    for dir in "${UV_INSTALL_DIR:-${XDG_BIN_HOME:-}}" "$HOME/.local/bin"; do
        if [ -n "$dir" ] && [ -x "$dir/uv" ]; then
            UV="$dir/uv"
            break
        fi
    done
    [ -n "$UV" ] || die "uv was not found after its installer ran"
}

warn_missing_prerequisites

if UV="$(command -v uv)"; then
    found="$("$UV" --version | sed -n 's/^uv \([0-9][0-9.]*\).*/\1/p')"
    if [ -z "$found" ] || ! version_at_least "$found" "$UV_MINIMUM"; then
        die "uv ${found:-unknown} is older than $UV_MINIMUM;" \
            "run: brew upgrade uv, or uv self update"
    fi
else
    install_pinned_uv
fi

version="${HAGE_VERSION:-$STAMPED_VERSION}"
[ -n "$version" ] ||
    die "this install.sh has no version; use a release copy, or set HAGE_VERSION"

reinstall=
receipt="$("$UV" tool dir)/hage/uv-receipt.toml"
if [ -f "$receipt" ]; then
    if grep -q 'editable' "$receipt"; then
        die "hage is a source install (a checkout); run: hage update"
    fi
    reinstall=1
fi

"$UV" tool install ${reinstall:+--force} --python "$PYTHON_VERSION" "hage==$version"

HAGE_BIN="$(command -v hage)" || HAGE_BIN="$("$UV" tool dir --bin 2>/dev/null)/hage"
[ -x "$HAGE_BIN" ] || HAGE_BIN=""
if [ -z "$HAGE_BIN" ] || [ "${HAGE_NO_SETUP:-}" = 1 ]; then
    [ -n "$HAGE_BIN" ] || echo "hage is not on PATH. Run: uv tool update-shell, then open a new shell."
    exit 0
fi
command -v hage >/dev/null 2>&1 ||
    echo "hage is not on PATH yet. Run: uv tool update-shell, then open a new shell."
run_setup
