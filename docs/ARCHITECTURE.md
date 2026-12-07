# Architecture

## Module map

| Module | Responsibility |
|---|---|
| `hba/config.py` | Typed dataclasses; `HBA_*` environment parsing with validation |
| `hba/logging_setup.py` | Run-scoped logging, credential redaction |
| `hba/browser.py` | Browser lifecycle, Xvfb, proxy, snapshots + diffs, set-of-marks screenshots, network capture, element-id actions, tabs, dialogs, downloads |
| `hba/humanize.py` | Bezier pointer paths, keystroke timing; CDP or OS-level backends |
| `hba/fingerprint.js` | Seeded, stable canvas/WebGL/text-metric patches |
| `hba/prompts.py` | Admin prompt composition (append/override) + runtime blocks |
| `hba/brain.py` | OpenAI-compatible client, tool calls, retries, model fallback chain, model catalog, vision detection |
| `hba/tools.py` | 22 tool schemas + executor (incl. `network_log`, `type_secret`); policy + schema checks; every tool returns an `Observation` |
| `hba/memory.py` | SQLite: tasks, steps, facts (FTS5), skills |
| `hba/skills.py` | Skill model, Markdown parsing, registry, persistence |
| `hba/safety.py` | URL policy, private-network blocking, rate limiting, confirmation hooks |
| `hba/policy.py` | Approval rules (tool / element / URL → allow, deny, approve) |
| `hba/secrets.py` | Secret providers (env, file, 1Password, Vault, AWS) + caching store |
| `hba/schema.py` | Dependency-free JSON Schema subset for structured results |
| `hba/agent.py` | The loop: snapshot → decide → act → observe → recover → finish; diffing, secrets, policy, structured results |
| `hba/fanout.py` | Bounded-concurrency parallel tasks, one browser per task |
| `hba/replay.py` | Trace loading, role+name element re-resolution, deterministic replay |
| `hba/scheduler.py` | 5-field cron parser, schedule store, daemon loop |
| `hba/runner.py` | Hardened `docker run` command construction for sandboxed tasks |
| `hba/api.py` | FastAPI server: tasks, SSE events, approvals, answers, webhooks, console |
| `hba/cli.py` | `run`, `resume`, `fanout`, `replay`, `schedule`, `scheduler`, `serve`, `sandbox-run`, `tasks`, `skills`, `models`, `doctor` |

## Decisions worth knowing

**Element ids, not coordinates.** A vision model clicking `(812, 431)` breaks when a
cookie banner shifts the page. Each snapshot tags elements with `data-hba-id` and the
agent acts on ids. The pointer still travels along a Bezier curve to the element's
centre, so the input stream looks human while the action stays exact.

**The browser is re-snapshotted every turn.** The model always reasons about the
current page, and every action's effect is visible immediately. This is what lets the
agent notice a failed submit or a blocking modal without being told. After the first
step the snapshot is sent as a diff (changed elements in full, unchanged ones as
`[id] name`); if more than 60% of the page changed, a full render is cheaper and wins.

**Secrets never enter the transcript.** `type_secret` looks up a value in the
configured provider and types it directly; the tool message says `***`. The model
decides *which* credential to use, not what it is.

**Policy is separate from tools.** The approval engine runs before every tool call,
matching on tool name, the target element's "role name" and the current URL. `deny`
short-circuits, `approve` forces the confirmation hook even for tools that are not
statically sensitive.

**Tools never raise.** A tool failure becomes an `Observation(ok=False, text=...)`
that the model can react to. The loop only stops on a budget, a finish call, or N
consecutive failures.

**Memory is a database, not a chat buffer.** Steps are recorded for trace and resume;
facts are extracted deliberately by the model via `remember`, and are full-text
indexed so `recall` works across sessions.

**Skills are data.** A skill is a name, a description, a "when to use" and ordered
steps. The agent can read one into context, follow it, and write a new one after
solving a novel task. No code execution, no prompt injection surface beyond text the
operator already reviewed.

**Admin instructions are data, not code.** A prompt file replaces or extends the
operating rules; the runtime blocks are always appended so a custom prompt cannot
accidentally break tool use.

**Vision is additive.** Screenshots attach as JPEG data URLs only when the model's
catalog says it accepts images, so a text-only model costs nothing extra.

**Stealth must be stable.** The previous implementation produced different canvas
pixels on every read, which is itself a fingerprint. The noise stream is seeded per
session and reset per read, so identical inputs yield identical outputs.

**Fail closed on the network.** Private addresses are blocked unless the operator
allow-lists them; confirmation-required tools are denied when no confirmation
handler exists, rather than silently allowed.

## The loop in detail

1. `snapshot()` — tag elements, read URL/title/scroll/text.
2. Build messages: system prompt (rules + plan + skills index), compacted history,
   current page state.
3. `brain.decide()` — one or two tool calls, or a final answer.
4. Execute each call, append the observation as a `tool` message, record the step.
5. On `finish`, write the task summary and return a `RunResult`.
6. On error, feed it back; after `max_consecutive_errors`, stop with a diagnostic.
7. On budget exhaustion, mark the task failed and leave the steps resumable.

## Extension points

- **New tool** — add a schema to `TOOL_SCHEMAS` and a handler to `ToolExecutor`.
- **New skill** — drop a Markdown file in `skills/`.
- **Different model** — set `HBA_LLM_BASE_URL` and `HBA_LLM_MODEL`.
- **Vision** — set `HBA_LLM_VISION=1` and a vision-capable model; screenshots are
  attached per step.
- **OS-level input** — install the `osinput` extra and set `HBA_USE_OS_INPUT=1`
  with a display or Xvfb.
