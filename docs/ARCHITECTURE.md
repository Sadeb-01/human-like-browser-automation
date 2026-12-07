# Architecture

## Module map

| Module | Responsibility |
|---|---|
| `hba/config.py` | Typed dataclasses; `HBA_*` environment parsing with validation |
| `hba/logging_setup.py` | Run-scoped logging, credential redaction |
| `hba/browser.py` | Browser lifecycle, Xvfb, proxy, snapshots, element-id actions, tabs, dialogs, downloads |
| `hba/humanize.py` | Bezier pointer paths, keystroke timing; CDP or OS-level backends |
| `hba/fingerprint.js` | Seeded, stable canvas/WebGL/text-metric patches |
| `hba/prompts.py` | Admin prompt composition (append/override) + runtime blocks |
| `hba/brain.py` | OpenAI-compatible client, tool calls, retries, model catalog, vision detection |
| `hba/tools.py` | 18 tool schemas + executor; every tool returns an `Observation` |
| `hba/memory.py` | SQLite: tasks, steps, facts (FTS5), skills |
| `hba/skills.py` | Skill model, Markdown parsing, registry, persistence |
| `hba/safety.py` | URL policy, private-network blocking, rate limiting, confirmation hooks |
| `hba/agent.py` | The loop: snapshot → decide → act → observe → recover → finish |
| `hba/cli.py` | `run`, `resume`, `tasks`, `skills`, `doctor` |

## Decisions worth knowing

**Element ids, not coordinates.** A vision model clicking `(812, 431)` breaks when a
cookie banner shifts the page. Each snapshot tags elements with `data-hba-id` and the
agent acts on ids. The pointer still travels along a Bezier curve to the element's
centre, so the input stream looks human while the action stays exact.

**The browser is re-snapshotted every turn.** The model always reasons about the
current page, and every action's effect is visible immediately. This is what lets the
agent notice a failed submit or a blocking modal without being told.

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
