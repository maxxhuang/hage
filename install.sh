#!/bin/sh
# Installs hage from a release with uv. Run it from the release page or the README one-liner.
set -eu

STAMPED_VERSION=""
PYTHON_VERSION="3.14"
XCODE_STUBS="/usr/bin"
UV_MINIMUM="0.9.13"
UV_VERSION="0.13.9"
UV_INSTALLER_SHA256="ccc888115ac831bd9c30855c1d4abeae32fce679701d2aac8e72eb0beffb41c2"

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

HAGE_BIN="$(command -v hage)" || {
    tool_bin="$("$UV" tool dir --bin 2>/dev/null)" && HAGE_BIN="$tool_bin/hage" || HAGE_BIN=
}
echo "hage $version is installed."
# Setup runs by path, since a new uv's bin folder is not on PATH until a new shell. Its stdin is
# /dev/null: under `curl | sh` stdin holds the rest of this script. It asks on /dev/tty.
if [ "${HAGE_NO_SETUP:-}" = 1 ]; then
    echo "Setup skipped (HAGE_NO_SETUP=1). To set it up, run: hage setup"
elif [ -z "$HAGE_BIN" ]; then
    echo "The installer could not find hage. When hage is on PATH, run: hage setup"
elif [ ! -x "$HAGE_BIN" ]; then
    echo "hage is not at $HAGE_BIN. When hage is on PATH, run: hage setup"
elif ! "$HAGE_BIN" setup </dev/null; then
    echo "Setup did not finish; see above, then run: hage setup"
fi
command -v hage >/dev/null 2>&1 ||
    echo "hage is not on PATH. Run: uv tool update-shell, then open a new shell."
