# Deployment

## 1. Local machine

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m playwright install chromium
hba doctor
```

`hba doctor` checks Python, the Playwright package, the Chromium build, the model
key, the database and Xvfb, and prints one line per check.

## 2. Server (headless)

Any 2 vCPU / 4 GB Linux host runs headless Chromium comfortably. Install the
browser's system libraries:

```bash
sudo python3 -m playwright install-deps chromium
python3 -m playwright install chromium
```

Run under systemd:

```ini
# /etc/systemd/system/hba-task.service
[Unit]
Description=HBA task
After=network-online.target

[Service]
Type=oneshot
User=agent
WorkingDirectory=/opt/hba
EnvironmentFile=/opt/hba/.env
ExecStart=/opt/hba/.venv/bin/hba run "TASK GOAL" --url https://example.com --yes
TimeoutStartSec=1800
```

For a queue of tasks, drive `hba run` from cron, a job runner, or your own worker
that imports `hba.Agent`.

## 3. Headed runs on a server (Xvfb)

Some sites behave differently when `navigator.webdriver` and headless hints are
absent; a headed browser on a virtual display is the closest to a real user.

```bash
sudo apt-get install -y xvfb
export HBA_HEADLESS=false
export HBA_USE_XVFB=true
hba run "..." --url https://example.com --headed
```

`BrowserSession` starts Xvfb on `HBA_XVFB_DISPLAY` (default `:99`) and terminates
it on close. Config validation refuses `use_xvfb` with `headless=true`, because
that combination silently does nothing.

To watch the session, add `x11vnc` and `noVNC` against the same display.

## 4. Docker

```bash
docker compose build
docker compose run --rm agent run "Find the Pro plan price" --url https://example.com --yes
```

The image is `mcr.microsoft.com/playwright/python`, which already contains Chromium
and its libraries. Data lives in `./data` (memory database, runs, screenshots) and
`./skills` is mounted read-write so learned skills persist.

For headed runs inside the container, set `HBA_HEADLESS=false HBA_USE_XVFB=true`
and keep `shm_size: 1gb` (already set).

## 5. Proxies

Single proxy:

```bash
export HBA_PROXY=http://user:pass@host:8080
```

Pool (rotation is applied by the browser launcher per session):

```bash
export HBA_PROXY_POOL=http://a:1,http://b:2,http://c:3
```

Proxy credentials are redacted from logs. Residential or mobile proxies are a
procurement decision, not a technical one — check that the provider's terms and the
target site's terms permit your use case.

## 6. Monitoring

Every run writes `runs/<task_id>/trace.jsonl`: one line per step with the URL,
element count, tool calls, arguments, observations and token usage. Screenshots go
to the same directory when `--screenshot` is set.

Useful signals:

- `steps` near `HBA_MAX_STEPS` — the model is looping; raise the model quality or
  tighten the goal.
- `tokens` per step climbing — snapshots are too large; lower
  `HBA_SNAPSHOT_MAX_ELEMENTS` or `HBA_INCLUDE_PAGE_TEXT_CHARS`.
- Repeated identical tool calls — the page is not changing; check for a modal or a
  login wall.

## 7. Cost control

Snapshots dominate input tokens. Levers, in order of effect:

1. `HBA_SNAPSHOT_MAX_ELEMENTS` (default 150) — most pages need fewer.
2. `HBA_INCLUDE_PAGE_TEXT_CHARS` (default 1500) — set to 0 when element names
   already carry the information.
3. `HBA_HISTORY_MAX_CHARS` (default 24000) — old tool output is trimmed first.
4. A cheaper model for routine runs, a stronger one for hard tasks.

A typical login or extraction run costs 5–10k tokens.

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Executable doesn't exist ... chrome-headless-shell` | Playwright updated, browser not downloaded | `python -m playwright install chromium` in the same venv |
| `Refusing to navigate to private address` | Safety default | Add the host to `HBA_ALLOWED_DOMAINS`, or set `HBA_BLOCK_PRIVATE_NETWORKS=false` for local tests only |
| Click times out | Element covered by an overlay or dialog | The dialog policy auto-dismisses; otherwise scroll or re-snapshot |
| `Blocked by safety policy: Rate limit` | `HBA_MAX_ACTIONS_PER_MINUTE` | Raise it for fast internal sites |
| Agent repeats the same action | Model not noticing failure | Use a stronger model; check the trace for the observation it received |
| `ask_human` in unattended mode | No human hook configured | Answer in the task text, or wire a `human` callback |
