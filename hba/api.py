"""HTTP API and live console.

Optional extra: ``pip install "human-browser-agent[api]"``. It turns the agent
into a service other programs can drive:

    POST /tasks                 start a task (goal, optional start_url/schema)
    GET  /tasks/{id}            status, steps, result
    GET  /tasks/{id}/events     Server-Sent Events: trace lines + pending asks
    POST /tasks/{id}/approve    allow/deny a confirmation request
    POST /tasks/{id}/answer     answer an ask_human question
    DELETE /tasks/{id}          cancel a running task
    POST /hooks/{name}          fire a named schedule (webhook trigger)
    GET  /                      browser console

Run with: hba serve --port 8000
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hba.agent import Agent, RunResult
from hba.config import AgentConfig
from hba.errors import HBAError
from hba.logging_setup import system_logger
from hba.memory import Memory
from hba.scheduler import ScheduleStore, run_schedule

try:  # the api extras are optional; annotations must resolve at module level
    from fastapi import Request as _FastAPIRequest
except ImportError:  # pragma: no cover
    _FastAPIRequest = Any  # type: ignore[assignment,misc]


@dataclass
class PendingAsk:
    kind: str  # "approval" | "question"
    payload: dict[str, Any]
    future: asyncio.Future
    created: float = field(default_factory=time.time)


@dataclass
class Job:
    task_id: str
    goal: str
    agent: Agent
    runner: asyncio.Task | None = None
    result: RunResult | None = None
    pending: PendingAsk | None = None
    trace_path: Path | None = None


CONSOLE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>HBA console</title>
<style>
 body{font:14px/1.5 ui-monospace,monospace;margin:0;background:#111;color:#ddd}
 header{padding:12px 16px;background:#1b1b1b;display:flex;gap:8px;align-items:center}
 input,button{font:inherit;background:#222;color:#eee;border:1px solid #444;padding:6px}
 input#goal{flex:1}
 main{display:grid;grid-template-columns:260px 1fr;height:calc(100vh - 56px)}
 #tasks{overflow:auto;border-right:1px solid #333}
 .task{padding:8px 12px;border-bottom:1px solid #222;cursor:pointer}
 .task:hover{background:#1a1a1a}
 #log{overflow:auto;padding:12px;white-space:pre-wrap}
 .ok{color:#7bd88f}.err{color:#ff7b72}.ask{background:#3a2a00;padding:8px;border:1px solid #aa7}
</style></head><body>
<header><input id="goal" placeholder="Goal for the agent...">
<input id="url" placeholder="Start URL (optional)" style="width:220px">
<button onclick="start()">Run</button></header>
<main><div id="tasks"></div><div id="log">Select or start a task.</div></main>
<script>
let current=null, source=null;
async function refresh(){
  const r=await fetch('/tasks'); const data=await r.json();
  document.getElementById('tasks').innerHTML=data.tasks.map(t=>
    `<div class="task" onclick="watch('${t.id}')"><b>${t.id.slice(0,8)}</b> [${t.status}]<br>${t.goal.slice(0,60)}</div>`).join('');
}
async function start(){
  const goal=document.getElementById('goal').value.trim(); if(!goal)return;
  const r=await fetch('/tasks',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({goal,start_url:document.getElementById('url').value.trim()||null})});
  const t=await r.json(); watch(t.task_id); refresh();
}
function watch(id){
  current=id; if(source)source.close(); document.getElementById('log').textContent='';
  source=new EventSource(`/tasks/${id}/events`);
  source.onmessage=e=>{
    const ev=JSON.parse(e.data);
    if(ev.type==='trace'){ const line=document.createElement('div');
      line.className=ev.ok?'ok':'err';
      line.textContent=`step ${ev.step} ${ev.tool_calls.map(c=>c.name).join(',')} ${ev.observations.map(o=>o.text).join(' | ')}`;
      document.getElementById('log').appendChild(line);
    } else if(ev.type==='ask'){
      const box=document.createElement('div'); box.className='ask';
      box.innerHTML=`<b>${ev.kind}: ${ev.tool||'question'}</b> ${ev.question||JSON.stringify(ev.args)}<br>`;
      const yes=document.createElement('button'); yes.textContent='Allow';
      const no=document.createElement('button'); no.textContent='Deny';
      yes.onclick=()=>respond(ev,'true'); no.onclick=()=>respond(ev,'false');
      box.append(yes,no); document.getElementById('log').appendChild(box);
    } else if(ev.type==='status'){ document.getElementById('log').appendChild(
      Object.assign(document.createElement('div'),{textContent:`[${ev.status}] ${ev.summary||''}`})); refresh(); }
  };
}
async function respond(ev,allow){
  if(ev.kind==='approval') await fetch(`/tasks/${current}/approve`,{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({allow:allow==='true'})});
  else { const text=prompt('Answer:')||''; await fetch(`/tasks/${current}/answer`,{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({text})}); }
}
refresh(); setInterval(refresh,5000);
</script></body></html>"""


def _check_token(request: _FastAPIRequest) -> None:
    token = os.getenv("HBA_API_TOKEN")
    if not token:
        return
    header = request.headers.get("authorization", "")
    if header != f"Bearer {token}":
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="Missing or invalid bearer token")


def create_app(config: AgentConfig | None = None, schedules_file: str | None = None):
    try:
        from fastapi import FastAPI, HTTPException
        from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
    except ImportError as exc:  # pragma: no cover - depends on extras
        raise HBAError('The API needs extras: pip install "human-browser-agent[api]"') from exc

    config = config or AgentConfig.from_env()
    memory = Memory(config.memory)
    jobs: dict[str, Job] = {}
    store = ScheduleStore(schedules_file or os.getenv("SCHEDULES_FILE", "schedules.json"))
    app = FastAPI(title="Human-like Browser Agent", version="1.0")

    def _job(task_id: str) -> Job:
        job = jobs.get(task_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"No running job {task_id}")
        return job

    def _make_hooks(job_ref: list[Job]):
        """Approval and question hooks that park on a future until the console answers."""

        async def _park(kind: str, payload: dict[str, Any], timeout: float) -> Any:
            job = job_ref[0]
            future: asyncio.Future = asyncio.get_running_loop().create_future()
            job.pending = PendingAsk(kind, payload, future)
            try:
                return await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError:
                return None
            finally:
                job.pending = None

        async def confirm(tool: str, args: dict) -> bool:
            return bool(await _park("approval", {"tool": tool, "args": args}, 600))

        async def human(question: str) -> str:
            answer = await _park("question", {"question": question}, 900)
            return str(answer) if answer is not None else "No answer received; continue without it."

        return confirm, human

    @app.get("/", response_class=HTMLResponse)
    async def console() -> str:
        return CONSOLE_HTML

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "running": sum(1 for j in jobs.values() if j.runner and not j.runner.done())}

    @app.get("/tasks")
    async def list_tasks(limit: int = 25) -> dict[str, Any]:
        return {"tasks": memory.list_tasks(limit=limit)}

    @app.post("/tasks")
    async def start_task(request: _FastAPIRequest) -> dict[str, Any]:
        _check_token(request)
        body = await request.json()
        goal = str(body.get("goal", "")).strip()
        if not goal:
            raise HTTPException(status_code=400, detail="goal is required")
        task_config = config.with_overrides()
        if isinstance(body.get("schema"), dict):
            task_config.result_schema = body["schema"]
        task_id = memory.create_task(goal, body.get("start_url"))
        job_ref: list[Job] = []
        confirm, human = _make_hooks(job_ref)
        agent = Agent(task_config, human=human, confirm=confirm)
        job = Job(task_id=task_id, goal=goal, agent=agent)
        job.trace_path = Path(task_config.memory.runs_dir) / task_id / "trace.jsonl"
        jobs[task_id] = job
        job_ref.append(job)

        async def runner() -> None:
            try:
                job.result = await agent.run(goal, body.get("start_url"), task_id=task_id)
            except Exception as exc:  # noqa: BLE001 - surface, never crash the server
                system_logger.exception("Task %s crashed", task_id)
                job.result = RunResult(task_id=task_id, success=False, summary=str(exc), steps=0,
                                       duration_s=0.0, error=str(exc))
            finally:
                memory.update_task(
                    task_id,
                    status="completed" if job.result and job.result.success else "failed",
                    summary=job.result.summary if job.result else "cancelled",
                )
                await agent.aclose()

        job.runner = asyncio.create_task(runner())
        return {"task_id": task_id, "status": "running"}

    @app.get("/tasks/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        task = memory.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="unknown task")
        job = jobs.get(task_id)
        return {
            "task": task,
            "steps": memory.get_steps(task_id, limit=100),
            "result": job.result.to_dict() if job and job.result else None,
            "pending": (
                {"kind": job.pending.kind, **job.pending.payload} if job and job.pending else None
            ),
        }

    @app.get("/tasks/{task_id}/events")
    async def events(task_id: str):
        _job(task_id)

        async def stream():
            offset = 0
            last_status = None
            deadline = time.monotonic() + 3600
            while time.monotonic() < deadline:
                job = jobs.get(task_id)
                if job is None:
                    break
                path = job.trace_path
                if path and path.exists():
                    with path.open(encoding="utf-8") as handle:
                        handle.seek(offset)
                        for line in handle:
                            offset += len(line.encode("utf-8"))
                            if line.strip():
                                try:
                                    entry = json.loads(line)
                                except json.JSONDecodeError:
                                    continue
                                entry["type"] = "trace"
                                entry["ok"] = all(o.get("ok") for o in entry.get("observations", []))
                                yield f"data: {json.dumps(entry)}\n\n"
                if job.pending is not None:
                    payload = {"type": "ask", "kind": job.pending.kind, **job.pending.payload}
                    yield f"data: {json.dumps(payload)}\n\n"
                task = memory.get_task(task_id)
                status = task["status"] if task else "gone"
                if status != last_status:
                    last_status = status
                    summary = task.get("summary") if task else ""
                    yield f"data: {json.dumps({'type': 'status', 'status': status, 'summary': summary})}\n\n"
                if job.runner and job.runner.done():
                    break
                await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/tasks/{task_id}/approve")
    async def approve(task_id: str, request: _FastAPIRequest) -> dict[str, Any]:
        _check_token(request)
        job = _job(task_id)
        body = await request.json()
        if job.pending is None or job.pending.kind != "approval":
            raise HTTPException(status_code=409, detail="No approval is pending")
        if not job.pending.future.done():
            job.pending.future.set_result(bool(body.get("allow", False)))
        return {"ok": True}

    @app.post("/tasks/{task_id}/answer")
    async def answer(task_id: str, request: _FastAPIRequest) -> dict[str, Any]:
        _check_token(request)
        job = _job(task_id)
        body = await request.json()
        if job.pending is None or job.pending.kind != "question":
            raise HTTPException(status_code=409, detail="No question is pending")
        if not job.pending.future.done():
            job.pending.future.set_result(str(body.get("text", "")))
        return {"ok": True}

    @app.delete("/tasks/{task_id}")
    async def cancel(task_id: str) -> dict[str, Any]:
        job = _job(task_id)
        if job.runner and not job.runner.done():
            job.runner.cancel()
        return {"ok": True}

    @app.post("/hooks/{name}")
    async def webhook(name: str, request: _FastAPIRequest) -> JSONResponse:
        _check_token(request)
        schedule = store.get(name)
        if schedule is None:
            raise HTTPException(status_code=404, detail=f"No schedule named {name}")
        asyncio.create_task(run_schedule(schedule, config))
        return JSONResponse({"ok": True, "fired": name})

    return app


def serve(config: AgentConfig | None = None, host: str = "127.0.0.1", port: int = 8000) -> None:
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover
        raise HBAError('The API needs extras: pip install "human-browser-agent[api]"') from exc
    uvicorn.run(create_app(config), host=host, port=port)
