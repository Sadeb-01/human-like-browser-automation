# Human-Like Browser Automation

An autonomous browser agent: give it a goal in plain language and it drives a real
Chromium browser — clicking, typing, scrolling, reading tables, handling tabs and
downloads — until the task is done. It keeps persistent memory across sessions,
learns reusable skills, recovers from its own errors, and can be interrupted and
resumed.

Works with any OpenAI-compatible model (OpenAI, DeepSeek, vLLM, Ollama, LM Studio,
the Manus proxy). No screenshots required: the agent reasons over a compact,
structured snapshot of the page.

```
$ hba run "Log in with buyer@example.com and report the welcome message" --url http://localhost:8000

SUCCESS
Welcome, buyer@example.com

4 steps · 19.7s · 8164 tokens
```

---

## What it actually does

| Capability | How it works |
|---|---|
| **Perception** | Every turn, each interactive element gets a stable `[id]`, and the agent receives URL, title, scroll position, element list and page text. No pixel guessing, so clicks survive scrolling and responsive layout. |
| **Actions** | 22 tools: click, type, type a secret, press, scroll, select, hover, upload, run JS, read network responses, extract text, screenshot, wait, back, tabs, remember, recall, plan, use/create skill, ask a human, finish. |
| **Memory** | SQLite store of tasks, every step, durable facts (full-text search) and learned skills. A new session can recall what an earlier one found. |
| **Skills** | Named procedures in plain Markdown (login, fill-form, extract-table, download-file). Relevant ones are offered in the prompt; the agent can write new ones it learns. |
| **Recovery** | Tool errors are fed back to the model instead of killing the run; repeated failures trigger a strategy change or a clean stop. Every step is traced to `runs/<task>/trace.jsonl`. |
| **Resume** | `hba resume <task_id>` rebuilds context from the recorded steps and continues where it stopped. |
| **Human-in-the-loop** | `ask_human` pauses for a CAPTCHA, 2FA code or decision; sensitive tools require explicit confirmation. |
| **Safety** | Scheme blocking, domain allow/block lists, private-network blocking, per-minute rate limiting, password redaction in logs and traces. |
| **Stealth** | `navigator.webdriver` hidden, seeded and *stable* canvas/WebGL noise, WebGL vendor spoofing, text-metric jitter, proxy support, human-like pointer curves and keystroke timing. |
| **Docker** | Playwright-based image, Xvfb for headed runs on a server, compose file with persistent data. |
| **Set-of-marks vision** | With a vision model, the screenshot is annotated with numbered boxes that match the snapshot ids, so the model can point at what it sees instead of guessing coordinates. |
| **DOM diffing** | After the first step the agent receives only changed elements plus a one-line-per-element list of what stayed put — typically 60–80% fewer tokens per step. |
| **Network capture** | XHR/fetch responses are recorded, so the agent can read the JSON an app renders instead of scraping the DOM for it (`network_log` tool). |
| **Structured output** | Give the task a JSON Schema and `finish` must return `data` that validates against it; invalid payloads are bounced back to the model with the exact errors. |
| **Model fallback chain** | `HBA_LLM_FALLBACK_MODELS=gpt-5-mini,deepseek-chat` — if the primary model errors out, the next one is tried before the run fails. |
| **Approval policy engine** | Ordered rules on tool, element text and URL: `allow`, `deny` or `approve`. "Never click Delete", "ask before anything on bank.example.com". |
| **Secrets vault** | `type_secret` types a named secret from env, JSON file, 1Password, HashiCorp Vault or AWS Secrets Manager — the model never sees the value. |
| **Parallel fan-out** | `hba fanout` runs independent goals in separate browsers with bounded concurrency, one isolated context per task. |
| **Record & replay** | Every run is a trace; `hba replay runs/<task>/trace.jsonl` re-executes it, re-finding elements by role and name so it survives layout shifts. |
| **Scheduling & triggers** | `hba schedule add --cron "0 7 * * *"`, `hba scheduler` daemon, and `POST /hooks/<name>` webhooks for event-driven runs. |
| **HTTP API + console** | `hba serve` exposes tasks, SSE event streaming, approvals and human answers, plus a browser console that shows the agent working live. |
| **Sandboxed execution** | `hba sandbox-run` starts a container with a read-only root, no capabilities, memory/CPU/PID limits and an explicit environment and domain allow-list. |

---

## Install

```bash
git clone https://github.com/Sadeb-01/human-like-browser-automation.git
cd human-like-browser-automation

python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m playwright install chromium
```

Configure a model:

```bash
cp .env.example .env
# set HBA_LLM_API_KEY, HBA_LLM_BASE_URL, HBA_LLM_MODEL
hba doctor          # verifies python, playwright, chromium, key, database
```

## Run

```bash
hba run "Find the price of the Pro plan on the pricing page" --url https://example.com
hba run "Download the latest invoice PDF" --url https://example.com/account --yes
hba run "..." --url ... --headed          # watch the browser work
hba run "..." --url ... --screenshot      # save a PNG per step
hba tasks                                  # list recorded runs
hba resume 4f2a9c1b7d3e                    # continue an interrupted run
hba skills                                 # list skills
hba skills --show extract-table
```

As a library:

```python
import asyncio
from hba import Agent, AgentConfig

async def main():
    agent = Agent(AgentConfig.from_env())
    result = await agent.run("Find the CEO's name on the About page", "https://example.com")
    print(result.success, result.summary)
    await agent.aclose()

asyncio.run(main())
```

## How it works

```
goal ──► Agent loop ──────────────────────────────────────────────┐
           │                                                     │
           ├─ BrowserSession.snapshot()  →  URL, elements [id], text
           ├─ Brain.decide(messages, tools)  →  tool calls
           ├─ ToolExecutor.execute(...)      →  observation
           ├─ Memory.add_step / remember     →  trace + facts
           └─ repeat until finish / budget / unrecoverable error
```

The model is not trusted to be right the first time: it sees the *result* of every
action in the next snapshot, so it can notice that a form did not submit, a modal
blocked the click, or a login failed. That feedback loop, not the prompt, is what
makes it autonomous.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the module map and design
decisions, and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for running it on a server.

## Admin prompts

An operator can set the agent's instructions globally, without touching code:

```bash
export HBA_SYSTEM_PROMPT_FILE=./prompts/admin.md
export HBA_PROMPT_MODE=append     # or "override" to replace the built-in rules
```

A file wins over `HBA_SYSTEM_PROMPT`, so ops can edit policy and restart rather
than redeploy. In `append` mode your text is prepended to the agent's operating
rules; in `override` mode it replaces them. Either way the runtime blocks (current
plan, skills index, vision note) are still appended, so a custom prompt never has
to re-explain the mechanics.

```bash
hba run "..." --system-prompt-file prompts/admin.md --prompt-mode override
```

## Vision

Point the agent at a vision-capable model and it reasons over the DOM **and** a
JPEG screenshot of the viewport each turn:

```bash
export HBA_LLM_MODEL=gpt-4.1            # or any vision-capable model
export HBA_LLM_VISION=auto              # ask the endpoint's catalog
hba models                              # shows which models accept images
```

`auto` reads `capabilities.supports_vision` from the endpoint's `/models` catalog;
`true` forces attachment, `false` keeps it text-only. Screenshots are JPEG at
`HBA_SCREENSHOT_QUALITY` (70 by default) to keep token cost near 1k per step.

## Using any OpenAI model or gateway

The brain speaks plain Chat Completions with tool calling, so anything
OpenAI-compatible works:

```bash
# OpenAI
HBA_LLM_BASE_URL=https://api.openai.com/v1 HBA_LLM_MODEL=gpt-5

# Azure OpenAI (deployment name as the model)
HBA_LLM_BASE_URL=https://<resource>.openai.azure.com/openai/v1 HBA_LLM_MODEL=<deployment>

# OpenRouter / Groq / Together / Fireworks
HBA_LLM_BASE_URL=https://openrouter.ai/api/v1 HBA_LLM_MODEL=anthropic/claude-sonnet-4

# Local
HBA_LLM_BASE_URL=http://localhost:11434/v1 HBA_LLM_MODEL=qwen2.5:32b
```

`HBA_LLM_ORGANIZATION` and `HBA_LLM_PROJECT` are forwarded for OpenAI billing
scoping. `hba models` lists what the endpoint actually serves, including the vision
flag, so you can pick without guessing.

## Memory and skills

Memory lives in `.hba/memory.db` (tasks, steps, facts, skills). Facts are
full-text indexed, so `recall("pricing")` finds what a previous run stored.

Skills are Markdown files with YAML frontmatter:

```markdown
---
name: checkout
description: Complete a checkout with a saved card.
when_to_use: Cart page with a payment form is visible.
steps:
  - Click "Checkout" and confirm the cart summary matches the task.
  - Choose the saved card; never enter card numbers from memory.
  - Submit and wait for the confirmation number.
---

# Checkout
```

Drop it in `skills/`, or let the agent call `create_skill` — learned skills are
written to `skills/learned/` and persisted in memory.

## Structured output

```bash
hba run "List the products and prices" --url https://example.com/shop \
        --schema schemas/products.json --json
```

`schemas/products.json` is a normal JSON Schema (type, required, properties,
items, enum, min/max, pattern). When it is set, `finish` must include `data`; the
agent validates it before ending and gets the validation errors back if it is
wrong, so it retries instead of returning garbage.

## Approval policy

```json
{
  "default": "allow",
  "rules": [
    {"action": "deny",    "element": "(?i)delete|remove account", "reason": "destructive"},
    {"action": "approve", "url": "bank\\.example\\.com", "reason": "money"},
    {"action": "approve", "tool": "click", "element": "(?i)pay|checkout|transfer"}
  ]
}
```

Rules are checked top to bottom, first match wins; `tool`, `element` (regex on
"role name") and `url` (regex) are optional conditions. `deny` stops the call,
`approve` routes it through the confirmation hook (terminal, API or console).
Pass it with `--approval-policy policy.json` or `HBA_APPROVAL_POLICY`.

## Secrets

```bash
HBA_SECRETS_PROVIDER=file HBA_SECRETS_FILE=~/.hba/secrets.json hba run "Sign in to the dashboard"
```

```json
{"SHOP_PASSWORD": "hunter2", "API_TOKEN": "..."}
```

Providers: `env` (default; `SHOP_PASSWORD` or with `HBA_SECRETS_PREFIX`),
`file` (JSON, chmod 600), `1password` (`op read`), `vault` (KV v2,
`HBA_SECRETS_*` addr/token via `build_store`), `aws` (Secrets Manager, `[aws]`
extra). The agent calls `type_secret` with a name; only `***` is logged.

## Parallel fan-out

```bash
hba fanout --goals-file goals.txt --url https://example.com --concurrency 4 --json
```

Each goal gets its own browser, context and memory task; one failing branch does
not cancel the others, and results come back in input order.

## Record and replay

```bash
hba replay runs/<task_id>/trace.jsonl --start-url https://example.com
```

Replay re-executes the recorded tool calls against a fresh browser. Element ids
are positional, so they are re-resolved by role and accessible name (exact match,
then fuzzy ≥0.6, then the only candidate of that role).

## Scheduling and triggers

```bash
hba schedule add --name nightly --cron "0 3 * * *" \
    --goal "Download yesterday's invoice" --url https://example.com/account
hba schedule list
hba scheduler --file schedules.json          # daemon, 30s poll
hba schedule run --name nightly               # run once now
```

Cron is the standard 5-field form (`*`, lists, ranges, steps; day-of-month and
day-of-week use cron's OR rule). A schedule never fires twice in the same minute,
and state is persisted in the JSON file. With `hba serve`, `POST /hooks/nightly`
fires it on demand — point your CI, cron or Zapier at it.

## HTTP API and live console

```bash
pip install -e ".[api]"
hba serve --port 8000        # open http://localhost:8000
```

| Endpoint | Purpose |
|---|---|
| `POST /tasks` | Start a task: `{"goal": "...", "start_url": "...", "schema": {...}}` |
| `GET /tasks`, `GET /tasks/{id}` | List / inspect tasks, steps, result, pending ask |
| `GET /tasks/{id}/events` | Server-Sent Events: trace lines, approvals, status |
| `POST /tasks/{id}/approve` | `{"allow": true}` for a confirmation request |
| `POST /tasks/{id}/answer` | `{"text": "..."}` for an `ask_human` question |
| `DELETE /tasks/{id}` | Cancel |
| `POST /hooks/{name}` | Fire a named schedule |
| `GET /health` | Liveness |

Set `HBA_API_TOKEN` to require `Authorization: Bearer <token>` on write
endpoints. The console page streams the agent's steps and puts Allow/Deny
buttons next to each confirmation.

## Sandboxed execution

```bash
docker build -t hba-agent:latest .
hba sandbox-run "Summarise the pricing page" --url https://example.com \
    --network none --allow-domain example.com --run-dir ./runs --dry-run
```

The container runs read-only with `--cap-drop ALL`,
`--security-opt no-new-privileges`, memory/CPU/PID ceilings, a 256 MB `/tmp`
tmpfs, and only the environment variables on the allow-list (`OPENAI_*`, `MODEL`)
plus anything passed in `env`. Network egress is controlled outside the process:
`--network none` for offline work, a docker network whose firewall only permits
the allow-listed hosts, or an egress proxy. `--dry-run` prints the exact command.

## Configuration

Everything is settable via `HBA_*` environment variables (see `.env.example`) or
the dataclasses in `hba/config.py`. The ones that matter most:

| Variable | Default | Meaning |
|---|---|---|
| `HBA_LLM_MODEL` | `gpt-5-nano` | Any model your endpoint serves |
| `HBA_MAX_STEPS` | `30` | Hard step budget per task |
| `HBA_MAX_RUNTIME_S` | `900` | Wall-clock budget |
| `HBA_HEADLESS` | `true` | Set `false` + `HBA_USE_XVFB=true` on a server |
| `HBA_HUMANIZE` | `true` | Curved pointer paths, keystroke jitter |
| `HBA_STEALTH` | `true` | Fingerprint patches |
| `HBA_PROXY` | — | Single proxy, or `HBA_PROXY_POOL` |
| `HBA_ALLOWED_DOMAINS` | — | Empty = any public site |
| `HBA_BLOCK_PRIVATE_NETWORKS` | `true` | Blocks localhost/10.x/192.168.x |
| `HBA_LLM_FALLBACK_MODELS` | — | Comma-separated models tried after the primary fails |
| `HBA_DIFF_SNAPSHOTS` | `true` | Send only changed elements after step one |
| `HBA_SET_OF_MARKS` | `true` | Numbered boxes on vision screenshots |
| `HBA_CAPTURE_NETWORK` | `true` | Record XHR/fetch JSON responses |
| `HBA_APPROVAL_POLICY` | — | Inline JSON policy or a path to one |
| `HBA_SECRETS_PROVIDER` | `env` | `env`, `file`, `1password`, `vault`, `aws` |
| `HBA_API_TOKEN` | — | Bearer token required by `hba serve` write endpoints |

## Safety and legal use

This is automation tooling, not an evasion product. Stealth features reduce false
positives from naive bot checks; they do not make abuse acceptable, and no
implementation can guarantee bypassing commercial bot defences. Use it where you
have authorisation: your own sites, your own accounts, sites whose terms permit
automation, and public data you are entitled to collect. Respect `robots.txt`,
rate limits and privacy law. Credentials belong in the environment or a secret
manager, never in task text that gets logged.

## Tests

```bash
pytest                      # 163 tests: unit, browser, API and end-to-end agent runs
pytest -m llm               # optional live-model smoke test (needs a key)
ruff check hba tests
```

The suite runs a real Chromium against a local multi-page site: form submission,
navigation, scrolling, tabs, dialogs, downloads, stealth verification, error
recovery, memory recall, skill injection, resume, DOM diffing, network capture,
set-of-marks screenshots, structured output, approval policies, secrets, cron
math, replay, fan-out and the HTTP API.

## Requirements

Python 3.10+, Playwright, an OpenAI-compatible endpoint. Optional extras: `[api]`
for the HTTP server, `[aws]` for the Secrets Manager provider, `[ocr]` for image
text fallback, `[osinput]` for true OS-level input via pyautogui.

## License

MIT — see [LICENSE](LICENSE).
