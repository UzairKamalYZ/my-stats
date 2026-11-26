#!/usr/bin/env bash
#
# deployment/deploy.sh — run my-stats and keep it on the latest main.
#
# Starts the app (uvicorn, via uv), then every DEPLOY_POLL_SECONDS:
#   - restarts the app if it has died;
#   - asks GitHub whether main has moved; if it has: pulls it, syncs (uv sync), runs
#     the tests, restarts the app on the new code and checks /healthz.
# A commit that fails to sync or fails its tests is rolled back and skipped; the app
# keeps running the last good version. A commit that starts but does not answer
# /healthz is rolled back, and the previous version is started again.
#
# Runs in the foreground until stopped (Ctrl-C / SIGTERM stops the app too).
# See deployment/README.md.

# Everything lives in main() so bash has read the whole file before running any of
# it — the script may be replaced on disk by the very pull it performs.
main() {
    set -uo pipefail
    # Nothing here reads the keyboard (keeps `nohup … &` from being suspended).
    exec </dev/null

    REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    SELF="$REPO_DIR/deployment/deploy.sh"
    REMOTE="${DEPLOY_REMOTE:-origin}"
    BRANCH="${DEPLOY_BRANCH:-main}"
    POLL_SECONDS="${DEPLOY_POLL_SECONDS:-60}"
    RUN_TESTS="${DEPLOY_RUN_TESTS:-true}"
    STOP_TIMEOUT="${DEPLOY_STOP_TIMEOUT:-20}"
    HEALTH_TIMEOUT="${DEPLOY_HEALTH_TIMEOUT:-30}"
    # docker0: Caddy (in Docker) reaches it as host.docker.internal; not exposed on the LAN
    HOST="${MY_STATS_HOST:-172.17.0.1}"
    PORT="${MY_STATS_PORT:-8093}"
    RUN_DIR="$REPO_DIR/deployment/.run"
    LOG_DIR="$REPO_DIR/deployment/.logs"
    PID_FILE="$RUN_DIR/app.pid"

    export PATH="$HOME/.local/bin:$PATH"       # where the uv installer puts uv

    cd "$REPO_DIR" || exit 1
    mkdir -p "$RUN_DIR" "$LOG_DIR"

    preflight
    trap 'log "stopping"; stop; exit 0' INT TERM

    if checkout_ok >/dev/null && fetch && behind; then
        log "checkout is behind $REMOTE/$BRANCH — updating before the first start"
        pull || die "could not fast-forward to $REMOTE/$BRANCH (see above)"
    fi
    sync || die "uv sync failed"
    # After a deploy this script exec's itself with the new version already running.
    is_running || start
    healthy || log "WARNING: app does not answer http://$HOST:$PORT/healthz — see deployment/.logs/app.log"
    local deployed   # the commit the app is running
    deployed="$(git rev-parse HEAD)"
    log "running $(git rev-parse --short HEAD) on $HOST:$PORT; checking $REMOTE/$BRANCH every ${POLL_SECONDS}s"

    local skipped=""   # a commit that could not be deployed — not retried until main moves again
    local paused=""    # why the checkout can't be updated right now (logged once)
    while true; do
        sleep "$POLL_SECONDS" &
        wait $!        # an interruptible sleep: the trap runs at once
        if ! is_running; then
            log "app is not running — restarting (its last output: deployment/.logs/app.log)"
            start
        fi
        fetch || continue
        local target previous why
        target="$(git rev-parse "$REMOTE/$BRANCH")"
        [ "$target" = "$deployed" ] && continue
        [ "$target" = "$skipped" ] && continue
        if ! why="$(checkout_ok)"; then
            [ "$why" != "$paused" ] && log "NOT deploying yet — $why"
            paused="$why"
            continue
        fi
        paused=""
        previous="$(git rev-parse HEAD)"
        log "new commit on $BRANCH: $(git log -1 --format='%h %s' "$target")"
        if [ "$previous" != "$target" ] && ! behind; then
            log "NOT deployed — this checkout has commits that $REMOTE/$BRANCH doesn't"
            skipped="$target"
            continue
        fi
        if pull && sync && run_tests; then
            log "deploying $(git rev-parse --short HEAD)"
            stop
            start
            if healthy; then
                log "deployed $(git rev-parse --short HEAD)"
                exec "$SELF"   # carry on as the new version of this script
            fi
            log "new version does not answer /healthz — rolling back (see deployment/.logs/app.log)"
            git reset --quiet --keep "$previous"
            sync
            stop
            start
            healthy || log "WARNING: the previous version does not answer /healthz either"
        else
            git reset --quiet --keep "$previous" && sync
        fi
        log "NOT deployed — staying on $(git rev-parse --short "$previous")"
        skipped="$target"
    done
}

log() { printf '%s [deploy] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

preflight() {
    command -v git >/dev/null || die "git is not installed"
    command -v uv >/dev/null || die "uv is not installed (https://docs.astral.sh/uv/)"
    command -v curl >/dev/null || die "curl is not installed"
}

# This folder is also where the app is worked on, so only update it when it is on the
# branch and has no uncommitted changes to tracked files. Prints the reason otherwise.
checkout_ok() {
    local current
    current="$(git rev-parse --abbrev-ref HEAD)"
    [ "$current" = "$BRANCH" ] || { echo "checkout is on '$current', not '$BRANCH'"; return 1; }
    [ -z "$(git status --porcelain --untracked-files=no)" ] ||
        { echo "checkout has uncommitted changes"; return 1; }
}

# A failed fetch (GitHub or the network is down) just means "nothing new right now".
fetch() {
    git fetch --quiet "$REMOTE" "+refs/heads/$BRANCH:refs/remotes/$REMOTE/$BRANCH" 2>/dev/null ||
        { log "fetch failed — will retry"; return 1; }
}

# True when the remote branch has commits this checkout doesn't, and nothing the other way.
behind() {
    [ "$(git rev-parse HEAD)" != "$(git rev-parse "$REMOTE/$BRANCH")" ] &&
        git merge-base --is-ancestor HEAD "$REMOTE/$BRANCH"
}

pull() { git merge --quiet --ff-only "$REMOTE/$BRANCH"; }

sync() { uv sync --locked --quiet || { log "uv sync failed"; return 1; }; }

run_tests() {
    [ "$RUN_TESTS" = "true" ] || return 0
    log "running tests"
    uv run --no-sync pytest -q >"$LOG_DIR/tests.log" 2>&1 && return 0
    log "tests failed — see deployment/.logs/tests.log"
    return 1
}

is_running() {
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

start() {
    : >"$LOG_DIR/app.log"   # output of the current run only
    set -m   # its own process group, so stopping it stops uv's child too
    uv run --no-sync uvicorn app.main:app --host "$HOST" --port "$PORT" >>"$LOG_DIR/app.log" 2>&1 &
    set +m
    echo $! >"$PID_FILE"
    log "started app (pid $!)"
}

stop() {
    local pid waited=0
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    rm -f "$PID_FILE"
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 0
    kill -TERM -- "-$pid" 2>/dev/null
    while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$STOP_TIMEOUT" ]; do
        sleep 1
        waited=$((waited + 1))
    done
    kill -KILL -- "-$pid" 2>/dev/null
    log "stopped app"
}

# Waits up to HEALTH_TIMEOUT seconds for the app to answer /healthz.
healthy() {
    local waited=0
    while [ "$waited" -lt "$HEALTH_TIMEOUT" ]; do
        curl -fsS -o /dev/null --max-time 2 "http://$HOST:$PORT/healthz" 2>/dev/null && return 0
        is_running || return 1
        sleep 1
        waited=$((waited + 1))
    done
    return 1
}

main "$@"
exit
