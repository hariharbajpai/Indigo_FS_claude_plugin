# Flight Safety Command API (v0.13.0)

Served by `backend/fsa/server.py` (Python standard library) together with the dashboard UI. `/flight-safety-agents:start` starts it on `http://127.0.0.1:4810` (or the next free port) and gives the Owner a link with `?token=...`.
JSON everywhere except `POST /api/departments` (multipart) and `GET /api/events` (SSE). One local Owner.

**Access.** The server binds to 127.0.0.1 and answers only local `Host` headers (403 otherwise). Every `/api/*` call except `/api/health` needs the dashboard token as header `X-FSA-Token: <token>` or query `?token=<token>` (401 otherwise). No CORS: the UI is served from the same origin.

**Agent mode.** In the plugin the Chief, the File Checker, Vertical Heads and specialists are Claude Code subagents run by the MCP server's work loop (`next_work`). Work and instructions posted here are queued for them; they act when the Owner runs `/flight-safety-agents:run` (responses carry a `hint` saying so).
Timestamps are ISO-8601 UTC strings (`2026-10-27T04:17:16Z`). IDs are strings: `WR-1` work request, `TK-1` task, `ag-1` agent (Chief is `chief`), `dept-slug` for departments (e.g. `engine-maintenance`), messages and events use integers.

Errors: `{"detail": "clear message"}` with 400 (bad input), 401 (token), 403 (non-local host), 404 (unknown id), 405 (method), 409 (refused: Chief retire, hire cap, duplicate, bad state), 422 (missing field / bad JSON).

## Shapes

```jsonc
Agent      { "id":"ag-3","name":"Asha Verma","role":"Vertical Head","kind":"chief|checker|head|hired","dept":"engine-maintenance"|null,"status":"active|retired","created_at":"..." }
Department { "id":"engine-maintenance","name":"Engine Maintenance","head_id":"ag-2","head_name":"Asha Verma","status":"active|retired","created_at":"..." }
WorkRequest{ "id":"WR-1","text":"...","status":"Received|Briefed|In progress|Done","created_at":"...","updated_at":"...",
             "brief_version":2|null,
             "progress":{"total":4,"done":1,"percent":25} }
Brief      { "work_request_id":"WR-1","version":2,"summary":"...","goals":["..."],
             "departments":["engine-maintenance"],"needs_department":false,"question":null|"Which department should handle this? ...",
             "change_note":null|"Owner instruction: ...",
             "deliverables":[{"format":"pptx|docx|xlsx","title":"Q3 Hazard Review"}],"created_at":"..." }
File       { "id":3,"work_request_id":"WR-1","task_id":"TK-2"|null,"format":"pptx|docx|xlsx","title":"Q3 Hazard Review",
             "path":"/project/safety-kb/_outputs/WR-1/Q3-Hazard-Review.pptx","name":"Q3-Hazard-Review.pptx","size":11349,
             "created_by":"chief","created_by_name":"Dhruv Rebbapragada","created_at":"..." }
Task       { "id":"TK-1","title":"...","description":"...","acceptance":"...","dept":"engine-maintenance",
             "agent_id":"ag-5"|null,"agent_name":"..."|null,"status":"todo|in_progress|review|blocked|done",
             "work_request_id":"WR-1","created_at":"...","updated_at":"...",
             "notes":[{"id":1,"task_id":"TK-1","author":"ag-2","status":"in_progress","note":"...","ts":"..."}],  // only in detail/list responses (always included)
             "message_count":3,
             "needs":["TK-1"],  // tasks whose result this one builds on; it starts when they are done (or stopped by the Chief)
             "source_pack":null|{"coverage":"full|partial|none","sources":4,"issues":1,"version":1} }  // the File Checker's pack for the task; null = not checked yet, the department waits
SourcePack { "task_id":"TK-1","work_request_id":"WR-1","agent_id":"checker","summary":"...","coverage":"full|partial|none",
             "issues":["Engine Manual rev ? is a superseded or withdrawn revision"],"version":1,"updated_at":"...",
             "sources":[{"file":"engine-maintenance/engine-manual/01-borescope.md","line":12,"to_line":19,"doc":"Engine Manual","revision":"Rev 5",
                         "section":"1.1 Borescope intervals","page":9,"dept":"engine-maintenance","why":"...","extract":"text read once","truncated":false}] }
Models     { "session_model":"claude-sonnet-5-5"|null,"session_reported_at":"..."|null,
             "roles":{"chief|checker|head|hired":{"setting":"inherit|haiku|sonnet|opus","effective":"opus"}},
             "preset":"recommended|best|economy|inherit"|null,"hint":"...",
             "options":[{"id":"opus","note":"..."}],"presets":[{"id":"recommended","label":"Recommended","note":"...","roles":{}}] }
Link       { "term":"unstable approach","dept":"fdm","weight":2.4,"seen":5,"last":"2026-11-01","src":["manuals","task"] }
Message    { "id":10,"sender":"owner|chief|ag-2","sender_name":"Owner","recipient":"chief|ag-2|owner","recipient_name":"...",
             "dept":"engine-maintenance"|null,"task_id":"TK-1"|null,"work_request_id":"WR-1"|null,
             "kind":"request|brief|assign|check|status|blocked|hire|instruction|question|review|board|report|refusal|chat|note","body":"...","ts":"..." }
Event      { "id":55,"type":"work_request.created|work_request.updated|brief.created|task.created|task.updated|message.created|agent.created|agent.hired|agent.hire_refused|agent.retired|department.created|department.updated|department.retired|report.posted|activation.started|activation.done|activation.cancelled|output.saved|file.created|agent.renamed|department.renamed|source_pack.saved|models.changed","ts":"...","data":{...} }
Activity   { "running":[{"activation_id":"act-1a2b3c4d","agent_id":"ag-2","agent_name":"Asha Verma","started_at":"..."}],
             "waiting":[{"agent_id":"chief","agent_name":"Dhruv Rebbapragada","messages":1}],
             "recent":[{"id":"act-...","agent_id":"chief","agent_name":"...","status":"done|cancelled","started_at":"...","ended_at":"...","report":"...","model":"opus"|null}] }
             // running[].model and recent[].model: the model the run was asked to use (null = the session's)
```

## Endpoints

### GET /api/overview
```json
{ "chief": Agent,
  "counts": {"departments":2,"agents":6,"work_requests":3,"tasks":{"todo":1,"in_progress":2,"review":0,"blocked":0,"done":4},"messages":42},
  "work_requests": [WorkRequest],
  "last_event_id": 55,
  "activity": Activity,
  "kb_root": "/path/to/project/safety-kb" }
```

### GET /api/activity  ->  `Activity`
Which subagents are running now in Claude Code, which have work waiting (run `/flight-safety-agents:run`), and the last runs with their reports.

### GET /api/org
Org chart, Chief at the top, then the File Checker (every task passes through it before its department starts).
```json
{ "chief": Agent, "checker": Agent,
  "departments": [ { "department": Department, "head": Agent, "agents": [Agent /* active hired agents */], "active_count": 3, "hire_cap": 5 } ] }
```
Add `?include_retired=true` to include retired departments.

### GET /api/work-requests  ->  `[WorkRequest]` (newest first)
### GET /api/work-requests/{id}
```json
{ "request": WorkRequest, "briefs": [Brief /* all versions, oldest first */], "brief": Brief /* latest */|null,
  "tasks": [Task], "report": Message|null, "files": [File] }
```
### POST /api/work-requests
Body `{ "text": "Inspect hydraulic leaks on fleet B, English or Hinglish" }` -> 201 `WorkRequest` (status Received) plus `hint`. The Chief subagent writes the brief and tasks when the work loop runs. (Offline mode without agents, used in tests: the keyword planner briefs immediately; `?wait=true` returns `{request, brief, tasks}`.)
Missing `text` -> 422; blank text -> 400.

### POST /api/instructions
Body `{ "target": "chief" | "<dept id>", "text": "...", "work_request_id": "WR-1" /* optional, defaults to latest open request */ }` -> 201 `{ "message": Message, "brief": null, "blocked_tasks": [], "hint": "..." }`.
Delivered as a message from `owner` (to a department: to its Vertical Head, with a copy to the Chief). The Chief re-plans when the work loop runs: new brief version, conflicting in-flight tasks become `blocked` with a note, new tasks added. Unknown dept -> 404; blank text -> 400; missing field -> 422.

### GET /api/models  ->  `Models`
Which Claude each kind of agent uses, and the Claude Code session's own model as last reported by the work loop (`next_work` with `session_model`). `inherit` = the agent uses the session's model.
### POST /api/models  ->  `Models`
Body `{ "preset": "recommended|best|economy|inherit" }` or `{ "roles": { "chief|checker|head|hired|all": "inherit|haiku|sonnet|opus" } }`. Applies from the next run: each activation then carries `model` and the work loop passes it to the Agent call. Neither field -> 422; unknown preset/role/model -> 400. `models.changed` event.
### GET /api/links?limit=60  ->  `{ "links":[Link], "ignored":["term"] }`
The keyword links the team has learned between departments (`kb.py links`): a word -> the department it belongs to. Tasks and questions teach it, the manuals confirm it.
### GET /api/source-packs?work_request_id=  ->  `[SourcePack]`
The File Checker's packs: the manual sections each task needs, read once, with exact document, revision, section and page, plus the issues it flagged.

### GET /api/files?work_request_id=  ->  `[File]`
PowerPoint, Word and Excel files the agents built (oldest first).
### GET /api/files/{id}/download
The file itself (`Content-Disposition: attachment`), for a File recorded above only. Token as header or `?token=`, so it works as a plain link. Unknown id or file gone from disk -> 404.

### GET /api/tasks?status=&dept=&work_request_id=  ->  `[Task]`
### GET /api/tasks/{id}  ->  `Task`
### POST /api/tasks/{id}/status
Body `{ "status": "in_progress|review|blocked|done", "note": "required, non-empty", "author": "ag-2" /* optional, defaults to the dept head */ }` -> `Task`. Missing note -> 422.
### POST /api/tasks/{id}/assign
Body `{ "agent_id": "ag-5" }` -> `Task`. Agent must be active and belong to the task's department.
### POST /api/departments/{id}/hire
Body `{ "name":"Ravi", "role":"Hydraulics analyst", "reason":"Task TK-1 needs...", "task_id":"TK-1" /* optional: also assigns */ }` -> 201 `Agent`. At 5 active agents (head + hired) in the department -> 409 and a `refusal` message + `agent.hire_refused` event are logged.

### GET /api/messages?dept=&agent=&task=&work_request_id=&since_id=&limit=
Oldest first, default limit 500. Without `since_id` you get the newest `limit` messages; with `since_id`, the next `limit` after it. `dept` matches messages tied to the department or sent/received by its agents; `agent` matches sender or recipient; `task` matches task id. -> `[Message]`.

### GET /api/departments?include_retired=  ->  `[Department]`
### POST /api/departments   (multipart/form-data)
Fields: `files` (one or more PDFs, repeated field), `name` (string), `head_name` (string), optional `decision` (`""|"new"|"replace"` used after a match decision, with `target` = existing dept id).
- Missing PDF -> 400 `"Upload at least one PDF"`. Missing/blank `head_name` -> 400 `"Vertical Head name is required"`. Missing `name` -> 400.
- The PDFs are checked with the real `skills/safety-kb/scripts/kb.py match` first (duplicate = same SHA-256, new_version = similar document name; each result may carry `doc_id`); new departments are ingested with `kb.py ingest` (KB root `FSA_KB_ROOT`). A PDF with no extractable text (scanned) -> 400. Response 200/201:
```json
{ "status": "created", "department": Department, "head": Agent, "matches": [] }
```
or, nothing is written and the Owner must decide:
```json
{ "status": "needs_decision", "matches": [ { "file":"a.pdf","result":"duplicate|new_version|new","existing_dept":"engine-maintenance"|null,"detail":"..." } ] }
```
(HTTP 409 for `needs_decision`.) To proceed, resend with `decision=replace&target=<dept id>` (updates the matching document via `kb.py ingest --replace`, old revision archived; keeps head) or `decision=new` (force create).
### GET /api/departments/{id}/documents
The department's current manuals in the knowledge base (superseded and withdrawn revisions are left out). Unknown department -> 404.
```json
{ "department": "engine-maintenance",
  "documents": [ { "id":"engine-manual","title":"Engine Manual","revision":"Rev 5"|null,"effective":"2026-03-01"|null,
                   "pages":42|null,"source_file":"engine-manual.pdf"|null } ] }
```
### POST /api/departments/{id}/replace  (multipart: `files`) -> `{ "status":"replaced","department":Department }`
### POST /api/departments/{id}/retire  -> `{ "department": Department, "retired_agents": ["ag-2","ag-5"] }`. Retires head and hired agents. Open tasks of the dept become `blocked` with a note.
Chief cannot be retired: `POST /api/agents/chief/retire` -> 409.
### POST /api/agents/{id}/rename
Body `{ "name": "Arjun Mehta" }` -> `Agent`. Any active agent, the Chief included (`/api/agents/chief/rename`). Display name only. Blank, reserved (Owner, system) or over 80 characters -> 400; another active agent already has that name (case-insensitive) or the agent is retired -> 409. The agent gets a `note` message and an `agent.renamed` event is sent.
### POST /api/departments/{id}/rename
Body `{ "name": "Flight Operations" }` -> `Department`. Display name only: the id and knowledge-base folder stay; the Vertical Head's role text follows. Same errors as above; `department.renamed` event.

### GET /api/events  (Server-Sent Events)
`Content-Type: text/event-stream`. Each frame:
```
id: 55
event: message.created
data: {"id":55,"type":"message.created","ts":"...","data":{...}}

```
Send `Last-Event-ID` (or `?since_id=55`) to replay missed events. A `: keepalive` comment is sent every 15s. The server also polls the DB every 0.5s so every change is pushed within 3s. UI pattern: on any event refetch the affected resource (`task.*` -> /api/tasks, `message.created` -> /api/messages, `brief.created`/`work_request.*` -> /api/work-requests, `agent.*`/`department.*` -> /api/org).

### GET /api/health  ->  `{ "ok": true, "version": "0.13.0" }`  (no token needed)

### Other paths
Anything outside `/api/` serves the dashboard UI (`backend/fsa/web`); unknown paths return `index.html` so the UI can route itself.
