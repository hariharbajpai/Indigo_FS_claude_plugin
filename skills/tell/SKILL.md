---
name: tell
description: Send an instruction from the Owner mid-way, to the Chief of Flight Safety or to one department, then let the team act on it (the Chief re-plans). Also use it to answer a question the Chief asked.
argument-hint: [@<department id>] <instruction or answer>
allowed-tools: Agent, mcp__plugin_flight-safety-agents_fsc__status, mcp__plugin_flight-safety-agents_fsc__models, mcp__plugin_flight-safety-agents_fsc__set_models, mcp__plugin_flight-safety-agents_fsc__open_dashboard, mcp__plugin_flight-safety-agents_fsc__stop_dashboard, mcp__plugin_flight-safety-agents_fsc__add_department, mcp__plugin_flight-safety-agents_fsc__update_department_docs, mcp__plugin_flight-safety-agents_fsc__submit_work, mcp__plugin_flight-safety-agents_fsc__owner_instruction, mcp__plugin_flight-safety-agents_fsc__next_work, mcp__plugin_flight-safety-agents_fsc__activation_done, mcp__plugin_flight-safety-agents_fsc__get_briefing, mcp__plugin_flight-safety-agents_fsc__send_message, mcp__plugin_flight-safety-agents_fsc__submit_brief, mcp__plugin_flight-safety-agents_fsc__report_to_owner, mcp__plugin_flight-safety-agents_fsc__update_task, mcp__plugin_flight-safety-agents_fsc__hire_agent, mcp__plugin_flight-safety-agents_fsc__assign_task, mcp__plugin_flight-safety-agents_fsc__search_manuals, mcp__plugin_flight-safety-agents_fsc__read_section, mcp__plugin_flight-safety-agents_fsc__submit_source_pack, mcp__plugin_flight-safety-agents_fsc__related_departments, mcp__plugin_flight-safety-agents_fsc__save_output, mcp__plugin_flight-safety-agents_fsc__build_file, mcp__plugin_flight-safety-agents_fsc__record_web_source, Read, WebSearch, WebFetch
---

# Instruct the team

The Owner's message: $ARGUMENTS

1. If the message is empty, ask the Owner what to tell the team and stop.
2. If it starts with `@<department id>` (or names a department, as in "to engine maintenance: ..."), the target is
   that department; otherwise the target is `chief`. Call `status` if you need the department ids.
3. Call `owner_instruction` with the message (without the @ part) as `text` and the `target`. Images the Owner
   attached go in `images` (absolute paths); a pasted image with no visible path is described in `text` instead.
4. Run the work loop below.

## Run the work loop

You are the office manager of Flight Safety Command in this session. The Chief, the File Checker, the Vertical Heads and their
specialists are plugin subagents; you run them when the work loop asks and you never do their work yourself.

1. Call `next_work` (Flight Safety Command `fsc` MCP server) with `session_model` set to the exact model id you
   are running as (it is in your system prompt, for example `claude-opus-5-5`), so the Owner can see which Claude
   is in use.
2. Status `work`: start one Agent call per activation, all in the same message so they run in parallel. Use
   `subagent_type` = the activation's `agent`, `description` = its `description` and `prompt` = its `prompt`,
   copied exactly. If the activation has a `model`, pass it as the Agent call's `model` (the Owner chose which
   Claude that kind of agent uses).
3. Each time an agent finishes (its result, or its completion notification if it ran in the background), call
   `activation_done` with its `activation_id` and the agent's final report. When agents run in the background,
   don't poll or wait in a loop: end your turn and carry on when the notifications arrive.
4. After reporting, call `next_work` again. Status `busy` means agents are still running: wait for them. If it says
   `busy` but no agent of this session is still running (for example after Claude Code restarted), call `next_work`
   with `reset_running: true` once.
5. Stop when the status is `finished` or `no_run`. Then tell the Owner, in a few short lines, what the Chief
   reported (`ownerMessages`) and whether the team is waiting for them (`waitingFor`). If the Chief asked a question,
   say they can answer with `/flight-safety-agents:tell <answer>`. List the full path of every file the team built
   (PPT, Word, Excel: they are in the Chief's report) and give the dashboard link if there is one.

The agent tools (get_briefing, send_message, submit_brief, report_to_owner, update_task, hire_agent, assign_task,
search_manuals, read_section, submit_source_pack, related_departments, save_output, build_file, record_web_source) belong to the subagents and need their activation id. Don't call them
yourself.
