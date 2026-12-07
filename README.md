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
| **Actions** | 18 tools: click, type, press, scroll, select, hover, extract text, screenshot, wait, back, tabs, remember, recall, plan, use/create skill, ask a human, finish. |
| **Memory** | SQLite store of tasks, every step, durable facts (full-text search) and learned skills. A new session can recall what an earlier one found. |
| **Skills** | Named procedures in plain Markdown (login, fill-form, extract-table, download-file). Relevant ones are offered in the prompt; the agent can write new ones it learns. |
| **Recovery** | Tool errors are fed back to the model instead of killing the run; repeated failures trigger a strategy change or a clean stop. Every step is traced to `runs/<task>/trace.jsonl`. |
| **Resume** | `hba resume <task_id>` rebuilds context from the recorded steps and continues where it stopped. |
| **Human-in-the-loop** | `ask_human` pauses for a CAPTCHA, 2FA code or decision; sensitive tools require explicit confirmation. |
| **Safety** | Scheme blocking, domain allow/block lists, private-network blocking, per-minute rate limiting, password redaction in logs and traces. |
| **Stealth** | `navigator.webdriver` hidden, seeded and *stable* canvas/WebGL noise, WebGL vendor spoofing, text-metric jitter, proxy support, human-like pointer curves and keystroke timing. |
| **Docker** | Playwright-based image, Xvfb for headed runs on a server, compose file with persistent data. |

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
pytest                      # 98 tests: unit, browser, and end-to-end agent runs
pytest -m llm               # optional live-model smoke test (needs a key)
ruff check hba tests
```

The suite runs a real Chromium against a local multi-page site: form submission,
navigation, scrolling, tabs, dialogs, downloads, stealth verification, error
recovery, memory recall, skill injection and resume.

## Requirements

Python 3.10+, Playwright, an OpenAI-compatible endpoint. Optional extras: `[ocr]`
for image text fallback, `[osinput]` for true OS-level input via pyautogui.

## License

MIT — see [LICENSE](LICENSE).
