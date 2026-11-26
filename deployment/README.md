# Deployment

my-stats runs natively with `uv`; no Docker. `deploy.sh` runs it and keeps it on the
latest `main`, the same way uk-agents' `deployment/deploy.sh` does for uk-agents. It needs
`git`, `uv` and `curl`.

It starts the app (`uv run uvicorn app.main:app --host 172.17.0.1 --port 8093`), then every
minute it:

1. restarts the app if it has died;
2. asks GitHub whether `main` has moved. If it has, it fast-forwards the checkout, runs
   `uv sync --locked` and the tests, restarts the app on the new code and waits for
   `/healthz` to answer.

If the sync or the tests fail, the checkout is rolled back and the app keeps running the
last good version. If the new version doesn't answer `/healthz` within
`DEPLOY_HEALTH_TIMEOUT` seconds, the checkout is rolled back and the previous version is
started again. Either way, that commit is skipped until `main` moves again.

`~/apps/my-stats` is also where the app is worked on, so the script only updates it while
it is on `main` with no uncommitted changes to tracked files; otherwise it logs why and
waits. It never touches local changes.

## Where it listens

`172.17.0.1:8093`: the docker0 address, so Caddy (`~/apps/proxy`, in Docker) reaches it as
`host.docker.internal:8093`, and it is not reachable from the LAN. The public entry point
stays Caddy on `:8081`. The app reads its data from the host paths directly (see the main
README for `EXPENSES_DB` and `PROPERTIES_DB`).

## Install (systemd user service)

```bash
cp deployment/my-stats.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now my-stats
sudo loginctl enable-linger "$USER"     # once per machine; already done for uk-agents
```

| To | Run |
|---|---|
| See whether it is running | `systemctl --user status my-stats` |
| Follow the deploy log | `journalctl --user -u my-stats -f` |
| Restart (e.g. after changing the unit's environment) | `systemctl --user restart my-stats` |
| Stop the app | `systemctl --user stop my-stats` |

Or run it in the foreground: `./deployment/deploy.sh` (Ctrl-C stops it and the app).

## Logs

| File | What is in it |
|---|---|
| `deployment/.logs/app.log` | uvicorn's output since the app last started |
| `deployment/.logs/tests.log` | The last test run — look here when a commit was not deployed |

## Settings

Environment variables, all optional (in the unit: `Environment=DEPLOY_POLL_SECONDS=30`).

| Variable | Default | Meaning |
|---|---|---|
| `MY_STATS_HOST` | `172.17.0.1` | Address uvicorn binds to |
| `MY_STATS_PORT` | `8093` | Port uvicorn listens on (the Caddyfile must match) |
| `EXPENSES_DB`, `PROPERTIES_DB` | see main README | Data sources, passed through to the app |
| `DEPLOY_BRANCH` | `main` | Branch to follow |
| `DEPLOY_REMOTE` | `origin` | Git remote to fetch from |
| `DEPLOY_POLL_SECONDS` | `60` | How often to check GitHub and the app |
| `DEPLOY_RUN_TESTS` | `true` | `false` deploys without running the tests |
| `DEPLOY_HEALTH_TIMEOUT` | `30` | Seconds a new version gets to answer `/healthz` |
| `DEPLOY_STOP_TIMEOUT` | `20` | Seconds the app gets to shut down before it is killed |
