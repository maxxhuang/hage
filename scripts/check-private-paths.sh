#!/bin/sh
# The leak guard: fail when a tracked file holds private data, outside the allow-list.
# Prints file:line and the rule that hit, never the matched text.
set -u

root=$(git rev-parse --show-toplevel) || exit 2
cd "$root" || exit 2

allow_file=scripts/private-paths-allow.txt
allow=$(mktemp) || exit 2
terms=$(mktemp) || exit 2
base_allow=$(mktemp) || exit 2
granted=$(mktemp) || exit 2
new_entries=$(mktemp) || exit 2
trap 'rm -f "$allow" "$terms" "$base_allow" "$granted" "$new_entries"' EXIT
# Drop comments, blank lines, and trailing whitespace (a CRLF line too).
list_lines() {
    sed -e 's/[[:space:]]*$//' | grep -v -e '^#' -e '^$'
}
if [ -f "$allow_file" ]; then
    list_lines <"$allow_file" >"$allow"
fi

found=0

# The allow-list may only shrink: an entry that the base does not have fails, unless a
# commit since the base names its path in an "Allow-private-path:" trailer.
base_ref=${HAGE_SCAN_BASE:-}
if [ -z "$base_ref" ] && git rev-parse -q --verify origin/main >/dev/null; then
    base_ref=origin/main
fi
case $base_ref in
*[!0]*) ;;
*) base_ref= ;; # unset, or the all-zero sha of a new branch push
esac
if [ -n "$base_ref" ]; then
    base=$(git merge-base "$base_ref" HEAD 2>/dev/null) ||
        base=$(git rev-parse -q --verify "$base_ref^{commit}") || {
        echo "scan: base '$base_ref' is not a commit in this clone. Causes: a shallow" \
            "clone (fetch more history), a force push that removed the commit from main," \
            "or a wrong \$HAGE_SCAN_BASE." >&2
        exit 2
    }
    if git cat-file -e "$base:$allow_file" 2>/dev/null; then
        git show "$base:$allow_file" | list_lines >"$base_allow"
    else
        echo "scan: base $base has no $allow_file; each entry counts as new"
    fi
    git log --format='%(trailers:key=Allow-private-path,valueonly)' "$base..HEAD" |
        list_lines >"$granted"
    grep -v -x -F -f "$base_allow" "$allow" | grep -v -x -F -f "$granted" >"$new_entries"
    while IFS= read -r path; do
        echo "$path: new allow-list entry; scrub the file," \
            "or add the trailer 'Allow-private-path: $path' to the commit"
        found=1
    done <"$new_entries"
else
    echo "scan: no base (\$HAGE_SCAN_BASE or origin/main); skipped the allow-list growth check"
fi

# Usage: scan RULE ERE [git grep flags...]
scan() {
    rule=$1
    re=$2
    shift 2
    hits=$(git grep -n -I "$@" -E -e "$re" -- . |
        awk -F: -v r="$rule" -v a="$allow" 'FILENAME == a { skip[$0] = 1; next }
            !($1 in skip) { print $1 ":" $2 ": " r }' "$allow" -)
    if [ -n "$hits" ]; then
        printf '%s\n' "$hits"
        found=1
    fi
}

home_re='(/Users|/home)/[A-Za-z0-9_][A-Za-z0-9._-]*/'
scan home-path "$home_re"

# Owner terms (work email, employer name): one ERE per line, matched case-insensitively.
# They stay out of tracked files: from $HAGE_PRIVATE_TERMS (CI fills it from the
# PRIVATE_TERMS secret) and from the gitignored scripts/private-terms.local.
terms_file=scripts/private-terms.local
{
    printf '%s\n' "${HAGE_PRIVATE_TERMS:-}"
    if [ -f "$terms_file" ]; then cat "$terms_file"; fi
} | list_lines >"$terms"

if [ -s "$terms" ]; then
    n=0
    while IFS= read -r term; do
        n=$((n + 1))
        scan "term $n" "$term" -i
    done <"$terms"

    # Without the terms, a file allow-listed for a term only would look stale.
    while IFS= read -r path; do
        if ! git grep -q -I -E -e "$home_re" -- "$path" 2>/dev/null &&
            ! git grep -q -I -i -E -f "$terms" -- "$path" 2>/dev/null; then
            echo "$path: stale allow-list entry; remove it from $allow_file"
            found=1
        fi
    done <"$allow"
else
    echo "scan: no owner terms (\$HAGE_PRIVATE_TERMS or $terms_file);" \
        "skipped the term check and the stale allow-list check"
fi

if [ "$found" -ne 0 ]; then
    echo "scan: private data in tracked files (above). Use ~/ or <user>, or scrub the file." >&2
    exit 1
fi
echo "scan: no private data in tracked files"
