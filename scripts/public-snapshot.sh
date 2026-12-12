#!/bin/sh
# Build the public tree from one commit: no private folders, one commit by the owner.
# Usage: scripts/public-snapshot.sh OUT_DIR [COMMIT]   (COMMIT defaults to main)
# Owner terms: $HAGE_PRIVATE_TERMS, else scripts/private-terms.local. Without terms it fails.
# Identity: $HAGE_PUBLIC_NAME and $HAGE_PUBLIC_EMAIL, else the first author in app/pyproject.toml.
set -eu

excluded='.scratch app/prototypes teaching'

out=${1:?usage: public-snapshot.sh OUT_DIR [COMMIT]}
commit=${2:-main}
root=$(git rev-parse --show-toplevel)
git -C "$root" rev-parse -q --verify "$commit^{commit}" >/dev/null ||
    { echo "snapshot: '$commit' is not a commit" >&2; exit 2; }
if [ -e "$out" ] && [ -n "$(ls -A "$out")" ]; then
    echo "snapshot: '$out' exists and is not empty" >&2
    exit 2
fi

terms=${HAGE_PRIVATE_TERMS:-}
if [ -z "$terms" ] && [ -f "$root/scripts/private-terms.local" ]; then
    terms=$(cat "$root/scripts/private-terms.local")
fi
if [ -z "$terms" ]; then
    echo "snapshot: no owner terms (\$HAGE_PRIVATE_TERMS or scripts/private-terms.local)" >&2
    exit 2
fi

mkdir -p "$out"
out=$(cd "$out" && pwd)

set --
for path in $excluded; do set -- "$@" ":(exclude)$path"; done
git -C "$root" archive "$commit" -- . "$@" | tar -x -C "$out"

for path in $excluded; do
    if [ -e "$out/$path" ]; then echo "snapshot: $path is in the tree" >&2; exit 1; fi
done

# An allow-list line for an excluded path would fail the guard as stale.
allow="$out/scripts/private-paths-allow.txt"
if [ -f "$allow" ]; then
    kept=$(mktemp)
    awk -v ex="$excluded" 'BEGIN { n = split(ex, e, " ") }
        { for (i = 1; i <= n; i++) if (index($0, e[i] "/") == 1) next; print }' \
        "$allow" >"$kept"
    cat "$kept" >"$allow"
    rm -f "$kept"
fi

# A link target (*.md, *.html) that points into an excluded folder is a dead link.
links=$(cd "$out" && grep -rn -I -E --include='*.md' --include='*.html' \
    -e '\]\(([^)]*/)?(\.scratch|prototypes|teaching)([/)#])' \
    -e '(href|src)="([^"]*/)?(\.scratch|prototypes|teaching)([/"#])' \
    . 2>/dev/null | cut -d: -f1,2 | sed 's|^\./||' || true)
if [ -n "$links" ]; then
    echo "snapshot: links into a private folder at:" >&2
    echo "$links" >&2
    exit 1
fi

name=${HAGE_PUBLIC_NAME:-}
email=${HAGE_PUBLIC_EMAIL:-}
if [ -z "$email" ] && [ -f "$out/app/pyproject.toml" ]; then
    author=$(grep -m1 -E '^[[:space:]]*\{[[:space:]]*name[[:space:]]*=' "$out/app/pyproject.toml" || true)
    name=${name:-$(printf '%s\n' "$author" | sed -n 's/.*name *= *"\([^"]*\)".*/\1/p')}
    email=$(printf '%s\n' "$author" | sed -n 's/.*email *= *"\([^"]*\)".*/\1/p')
fi
if [ -z "$name" ] || [ -z "$email" ]; then
    echo "snapshot: no author identity (\$HAGE_PUBLIC_NAME, \$HAGE_PUBLIC_EMAIL)" >&2
    exit 2
fi

git -C "$out" init -q -b main
git -C "$out" config user.name "$name"
git -C "$out" config user.email "$email"
git -C "$out" add -A

# HAGE_SCAN_BASE is empty: a fresh repo has no base for the allow-list growth check.
(cd "$out" && HAGE_PRIVATE_TERMS=$terms HAGE_SCAN_BASE= sh scripts/check-private-paths.sh)

git -C "$out" commit -q -m "Initial public snapshot of hage"
echo "snapshot: $out holds one commit by $email"
