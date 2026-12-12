#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${REPO_ROOT}/app"
UID_NUM="$(id -u)"
DOMAIN="gui/${UID_NUM}"
DAEMON_LABEL="com.hage.daemon"
WEB_LABEL="com.hage.web"
DAEMON_PLIST="${HOME}/Library/LaunchAgents/${DAEMON_LABEL}.plist"
WEB_PLIST="${HOME}/Library/LaunchAgents/${WEB_LABEL}.plist"
HAGE_HOME_DIR="${HAGE_HOME:-${HOME}/.hage}"
DAEMON_WAIT_SECONDS="${RESTART_HAGE_DAEMON_WAIT:-10}"
DAEMON_STOP_WAIT_SECONDS="${RESTART_HAGE_STOP_WAIT:-5}"

MODE=""
RELOAD_PLIST=0
SYNC_GIT=1
RESUME_MODE="ask" # ask | yes | no

usage() {
    cat <<'EOF'
Usage: scripts/restart-hage.sh [options]

Sync origin/main and restart hage LaunchAgents on macOS with the latest code in app/.
If neither --web nor --both is passed, prompts interactively.

Options:
  -w, --web            Restart hage web only (com.hage.web)
  -b, --both, --all    Restart both hage daemon and hage web
  -p, --reload-plist   Reload LaunchAgent plist(s) via bootout + bootstrap
      --no-pull        Skip fetching/merging origin/main before restart
      --resume         Automatically run `hage resume --interrupted` after daemon restart
      --no-resume      Skip `hage resume --interrupted` after daemon restart
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -w|--web)
            MODE="web"
            shift
            ;;
        -b|--both|--all)
            MODE="both"
            shift
            ;;
        -p|--reload-plist)
            RELOAD_PLIST=1
            shift
            ;;
        --no-pull)
            SYNC_GIT=0
            shift
            ;;
        --resume)
            RESUME_MODE="yes"
            shift
            ;;
        --no-resume)
            RESUME_MODE="no"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

# Ensure the terminal translates Carriage Return (\r / ^M) to Newline (\n)
if [[ -t 0 ]]; then
    stty icrnl icanon echo 2>/dev/null || true
fi

prompt_choice() {
    local prompt="$1"
    local default="$2"
    local ch=""
    if [[ -t 0 ]]; then
        stty icrnl 2>/dev/null || true
    fi
    IFS= read -r -n 1 -p "${prompt}" ch || true
    ch="${ch//$'\r'/}"
    ch="${ch//$'\n'/}"
    echo "" >&2
    REPLY="${ch:-${default}}"
}

if [[ -z "${MODE}" ]]; then
    echo "What would you like to restart?"
    echo "  1) hage web only       (safe anytime; keeps driven sessions running)"
    echo "  2) hage daemon + web   (stops driven sessions and marks them interrupted)"
    echo "  q) cancel"
    prompt_choice "Select [1/2/q] (default: 1): " "1"
    case "${REPLY}" in
        1|w|W)
            MODE="web"
            ;;
        2|b|B|a|A)
            MODE="both"
            ;;
        q|Q)
            echo "Cancelled."
            exit 0
            ;;
        *)
            echo "Invalid selection: ${REPLY}" >&2
            exit 2
            ;;
    esac
fi

restart_service() {
    local label="$1"
    local plist="$2"

    if [[ "${RELOAD_PLIST}" -eq 1 ]]; then
        if [[ ! -f "${plist}" ]]; then
            echo "Error: plist not found at ${plist}" >&2
            exit 1
        fi
        echo "-> Reloading ${label} from ${plist}..."
        launchctl bootout "${DOMAIN}/${label}" 2>/dev/null || launchctl bootout "${DOMAIN}" "${plist}" 2>/dev/null || true
        launchctl bootstrap "${DOMAIN}" "${plist}"
    else
        echo "-> Restarting ${DOMAIN}/${label}..."
        launchctl kickstart -k "${DOMAIN}/${label}"
    fi
}

service_pid() {
    local label="$1"
    launchctl print "${DOMAIN}/${label}" 2>/dev/null | awk '/^[[:space:]]*pid = / { print $3; exit }' || true
}

print_service_status() {
    local label="$1"
    local pid
    pid="$(service_pid "${label}")"
    if [[ -n "${pid}" ]]; then
        echo "   ${label}: running (pid ${pid})"
    else
        echo "   ${label}: not running (check ~/.hage/launchd-*.log)"
    fi
}

is_descendant_of() {
    local pid="$1"
    local ancestor="$2"
    [[ -n "${pid}" && -n "${ancestor}" ]] || return 1
    local cur="${pid}"
    local depth=0
    while [[ -n "${cur}" && "${cur}" != "0" && "${depth}" -lt 12 ]]; do
        if [[ "${cur}" == "${ancestor}" ]]; then
            return 0
        fi
        [[ "${cur}" == "1" ]] && return 1
        cur="$(ps -o ppid= -p "${cur}" 2>/dev/null | tr -d '[:space:]' || true)"
        depth=$((depth + 1))
    done
    return 1
}

lock_holder_pids() {
    local lock="${HAGE_HOME_DIR}/daemon.lock"
    [[ -f "${lock}" ]] || return 0
    lsof -t "${lock}" 2>/dev/null | sort -u || true
}

process_alive() {
    local pid="$1"
    kill -0 "${pid}" 2>/dev/null || return 1
    local stat
    stat="$(ps -o stat= -p "${pid}" 2>/dev/null | tr -d '[:space:]' || true)"
    [[ -n "${stat}" && "${stat}" != Z* ]]
}

stop_non_launchd_daemon() {
    local launchd_pid
    launchd_pid="$(service_pid "${DAEMON_LABEL}")"
    local pids
    pids="$(lock_holder_pids)"
    [[ -n "${pids}" ]] || return 0

    local pid
    local max_ticks=$((DAEMON_STOP_WAIT_SECONDS * 5))
    for pid in ${pids}; do
        if [[ -n "${launchd_pid}" ]] && is_descendant_of "${pid}" "${launchd_pid}"; then
            continue
        fi
        echo "-> Stopping non-launchd daemon holding ${HAGE_HOME_DIR}/daemon.lock (pid ${pid})..."
        kill -TERM "${pid}" 2>/dev/null || true
        local i=0
        while [[ "${i}" -lt "${max_ticks}" ]]; do
            process_alive "${pid}" || break
            sleep 0.2
            i=$((i + 1))
        done
        if process_alive "${pid}"; then
            echo "Error: non-launchd daemon (pid ${pid}) did not stop within ${DAEMON_STOP_WAIT_SECONDS}s." >&2
            echo "Stop it manually (kill ${pid}) before running this script again." >&2
            exit 1
        fi
    done
}

socket_accepts() {
    local sock="$1"
    [[ -S "${sock}" ]] || return 1
    local py="python3"
    if [[ -x "${APP_DIR}/.venv/bin/python" ]]; then
        py="${APP_DIR}/.venv/bin/python"
    fi
    "${py}" -c '
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    s.connect(sys.argv[1])
except OSError:
    sys.exit(1)
finally:
    s.close()
' "${sock}" 2>/dev/null
}

wait_for_launchd_daemon() {
    local old_pid="$1"
    local sock="${HAGE_HOME_DIR}/daemon.sock"
    local max_ticks=$((DAEMON_WAIT_SECONDS * 5))
    local i=0
    while [[ "${i}" -lt "${max_ticks}" ]]; do
        local cur_pid
        cur_pid="$(service_pid "${DAEMON_LABEL}")"
        if [[ -n "${cur_pid}" && "${cur_pid}" != "${old_pid}" ]] && socket_accepts "${sock}"; then
            local holders
            holders="$(lock_holder_pids)"
            if [[ -z "${holders}" ]]; then
                return 0
            fi
            local h
            for h in ${holders}; do
                if is_descendant_of "${h}" "${cur_pid}"; then
                    return 0
                fi
            done
        fi
        sleep 0.2
        i=$((i + 1))
    done

    echo "Error: ${DAEMON_LABEL} did not become ready under launchd within ${DAEMON_WAIT_SECONDS}s." >&2
    echo "Check ${HAGE_HOME_DIR}/launchd-daemon.log before starting ${WEB_LABEL}." >&2
    exit 1
}

sync_repo() {
    if [[ "${SYNC_GIT}" -eq 0 ]]; then
        return 0
    fi
    echo "-> Checking git status in ${REPO_ROOT}..."
    git -C "${REPO_ROOT}" fetch origin main --quiet || {
        echo "Warning: git fetch origin main failed; continuing with local checkout." >&2
        return 0
    }
    local behind
    behind="$(git -C "${REPO_ROOT}" rev-list --count HEAD..origin/main 2>/dev/null || echo 0)"
    if [[ "${behind}" -gt 0 ]]; then
        echo "-> Local branch is ${behind} commit(s) behind origin/main; merging origin/main..."
        if ! git -C "${REPO_ROOT}" merge origin/main --no-edit; then
            echo "Error: could not merge origin/main cleanly into ${REPO_ROOT}." >&2
            echo "Resolve or stash uncommitted changes in ${REPO_ROOT}, or pass --no-pull." >&2
            exit 1
        fi
    fi
    local head_info
    head_info="$(git -C "${REPO_ROOT}" log -1 --date=short --pretty=format:'%h (%ad) %s' HEAD)"
    echo "   HEAD: ${head_info}"
}

sync_repo
echo "-> Syncing uv environment in ${APP_DIR}..."
uv sync --directory "${APP_DIR}" --quiet

if [[ "${MODE}" == "both" ]]; then
    stop_non_launchd_daemon
    old_daemon_pid="$(service_pid "${DAEMON_LABEL}")"
    restart_service "${DAEMON_LABEL}" "${DAEMON_PLIST}"
    wait_for_launchd_daemon "${old_daemon_pid}"
    restart_service "${WEB_LABEL}" "${WEB_PLIST}"

    echo ""
    echo "Status:"
    print_service_status "${DAEMON_LABEL}"
    print_service_status "${WEB_LABEL}"

    if [[ "${RESUME_MODE}" == "ask" && -t 0 ]]; then
        echo ""
        prompt_choice "Resume sessions interrupted by the daemon stop? [Y/n]: " "Y"
        case "${REPLY}" in
            y|Y) RESUME_MODE="yes" ;;
            *) RESUME_MODE="no" ;;
        esac
    fi

    if [[ "${RESUME_MODE}" == "yes" ]]; then
        echo "-> Resuming interrupted sessions..."
        uv run --directory "${APP_DIR}" hage resume --interrupted
    fi
else
    restart_service "${WEB_LABEL}" "${WEB_PLIST}"
    echo ""
    echo "Status:"
    print_service_status "${WEB_LABEL}"
fi
