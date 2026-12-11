# MCP server: smoke-test record (milestone M6)

The smoke test of `MCP_PLAN.md` §1.3 and §6 (row M6): the release build in Claude Desktop and in the ChatGPT desktop
app, in a Codex session and in an ordinary Chat session ([O7] in §1.1), with both toolsets. The user runs it and fills
in this file. M6 is done when this record is complete. Prepared on 10 December 2026. Closed on 10 December 2026 with a reduced scope decided by the user: Claude Desktop with the design bundle; the assistant bundle and the ChatGPT desktop app are deferred (`ROADMAP.md`). The client documentation it
relies on was read the same day (`MCP_PLAN.md` §1.1). How to install and configure: `README.md`, "For engineers:
using the release in a chat application".

## 1. The build under test

| Item | Value |
|---|---|
| Version | `0.0.0-dev.70+gae05b17` (a development build: no release tag) |
| Built | 2026-12-11T01:21:48+00:00 (UTC), into `C:\Users\abinashm\struct_agent_build` |
| `struct-agent-assistant.mcpb` | 132 621 878 bytes, SHA-256 `0ab0d327cddc3f41f0478beb570321327795bbecedd5286f7e8f14b59edbfd8b` |
| `struct-agent-design.mcpb` | 132 621 874 bytes, SHA-256 `95f7c2dd665026218e3f604ba61f4414519168ea7b007a39ab9962de948bc09a` |
| Commits | `release\build_manifest.json`, `"repositories"` (struct_agent `ae05b17`) |
| T16 on both unpacked bundles | passed, 10 December 2026; start-up to the tool list 1.4 to 1.8 s |

If you test another build, replace this table with its `bundles\bundles.json` and `release\build_manifest.json`.

## 2. The computer

The release must run on a Windows computer without conda. Record which computer you used.

| Item | Value |
|---|---|
| Computer (yours, managed, other) | yours |
| Windows version (`winver`) | Windows 11 Enterprise, 10.0.26300 (Build 26300) |
| conda installed on it (yes or no) | yes (Anaconda shortcuts are installed) |
| conda folders on the user `PATH` that clients inherit (`echo %PATH%` in a new cmd window) | No conda-related entries in the shell PATH observed; verify in a new cmd window |

Check that the release runs without conda, in a new **cmd** window (not an Anaconda Prompt):

```bat
set PATH=%SystemRoot%\system32;%SystemRoot%;%SystemRoot%\System32\Wbem
set PYTHONHOME=
set PYTHONPATH=
where conda
<release>\python.exe -c "import sys, struct_agent.mcp_server.server as s; print(sys.executable, s._MCP_IMPORT_ERROR)"
<release>\python.exe -m struct_agent.mcp_server --print-config --toolset design --work-dir <work folder>
```

`<release>` is a bundle unpacked as in the README (`tar -xf struct-agent-design.mcpb -C <folder>`). Expected:
`where conda` finds nothing; the first command prints `<release>\python.exe None`; the second prints `command`,
`args`, and an empty `env`. The `set` lines change only this window. A client starts the server with the
environment of your Windows session, so also record the `PATH` row above.

| Check | Result (pass or fail) | Notes |
|---|---|---|
| `where conda` finds nothing in the window | pass | Clean PATH set as in the checklist; no matching files found. |
| The import prints `<release>\python.exe None` | pass | Printed `C:\Users\abinashm\struct_agent_build\release\python.exe None`. |
| `--print-config` prints an empty `env` | pass | Assistant and design configs both printed an empty `env`; tested from the build's `release` folder, not an extracted `.mcpb`. |

## 3. Before you start (rule 11 of `.agents/rules/update_rule.md`)

- **Save your own work** in every SAP2000 and ETABS you have open, before any step.
- **Use copies of test models only**, never a working model: for example open
  `struct_link\examples\output\etabs_sap_files\reference_etabs_model.e2k` in ETABS 23 and save it as a new `.EDB` in a
  scratch folder, and open a copy of `struct_link\references\sap2000\frame.sdb` (copy its whole folder) in SAP2000
  27. Run the analysis of each copy, so that `import_open_results` has results to read (ETABS: save it; the server
  reads ETABS from the last save).
- **Note the process IDs** of the `SAP2000.exe` and `ETABS.exe` you started (Task Manager, *Details*). The server
  never closes or kills them. Only `verify_with_csi` starts its own instance, hidden, and closes it.
- **Copy the recent-file lists** if you rely on them: every instance that `verify_with_csi` starts replaces their
  entries (`%LOCALAPPDATA%\Computers and Structures\ETABS 23\ETABS.ini` and `...\SAP2000 27\SAP2000v27.ini`).
- **Use one empty work folder per client**, outside OneDrive and outside your model folders.
- After the test, check in Task Manager that no `SAP2000.exe` or `ETABS.exe` runs other than yours, and that yours
  still run.

## 4. Where each client keeps the server's log

The server writes its messages to stderr (the stdout stream carries only the protocol).

- **Claude Desktop:** `mcp-server-<name>.log` (the server's stderr) and `mcp.log` (connections) in
  `%APPDATA%\Claude\logs` according to modelcontextprotocol.io, or `%LOCALAPPDATA%\Claude\logs` according to the
  Claude Help Center. Record which folder held them.
- **ChatGPT desktop app and Codex:** the documentation read states only that Codex writes its log files to
  `$CODEX_HOME/log` by default (configuration reference, `log_dir`). Where the server's stderr goes is not stated.
  Record where you found it, if anywhere.

**Progress tokens.** The server does not log whether a call carried a progress token (it logs at the warning level,
and no line records the token). So the server's log cannot show it. What you can record: whether the client shows a
progress message during a long call (the server's messages read like `verify_with_csi: running, 45 s`), and whether
the client's own log shows a `progressToken` in a tool call. See question 1 of the M6 report.

## 5. Clients and toolsets

Run section 6 for each of these six combinations. Use a new conversation for each.

| ID | Client | Session | Toolset | How to set it up |
|---|---|---|---|---|
| A-a | Claude Desktop | chat | assistant | install `struct-agent-assistant.mcpb` |
| A-d | Claude Desktop | chat | design | install `struct-agent-design.mcpb` |
| B-a | ChatGPT desktop app | Codex session | assistant | *Settings > MCP servers > Add server*, STDIO, or `~/.codex/config.toml` |
| B-d | ChatGPT desktop app | Codex session | design | as B-a |
| C-a | ChatGPT desktop app | ordinary Chat session | assistant | the same server entry as B-a |
| C-d | ChatGPT desktop app | ordinary Chat session | design | the same server entry as B-d |

For B and C, configure the server from the `--print-config` output of an unpacked bundle. Start with the default
tool timeout (no `tool_timeout_sec`), so that step D6 measures it. A Chat session may not offer local tools at all
([O7], open on 10 December 2026): then record "tools not offered" at step 2 and skip the rest of that combination.

## 6. Steps

"Prompt" is an example of what to type. Any wording that leads to the same call is fine. Record the tool call the
client shows, if it shows one.

### Every combination

| Step | What to do | Expected |
|---|---|---|
| 1. Install or configure, then start | As in section 5. Restart the client if the tools do not appear. | The server shows as connected or running. No error in the server's log. |
| 2. The tool list | Open the client's tool list (Claude Desktop: the tools menu; Codex: `/mcp`). | assistant: 10 tools, `list_programs` among them. design: 29 tools, `save_project` and `open_project` among them. No `propose_*` tool. |

### assistant (A-a, B-a, C-a): with your copies of the test models open

| Step | What to do | Expected |
|---|---|---|
| a3. A normal call | Prompt: "List the SAP2000 and ETABS programs that are running." | `list_programs` returns each running instance with its process ID and model file. |
| a4. Read the model | Prompt: "Read the model open in ETABS, process ID <id>." | `import_open_model` succeeds; the result names the model and `saved_state`. |
| a5. Check it | Prompt: "Check the model." | `check_model` returns findings with `raw_objects`. |
| a6. Select | Prompt: "Select the objects of the first finding in ETABS." | `select_objects` selects them in that instance only; the model is unchanged (no unsaved-changes mark). |
| a7. A refusal | Prompt: "Export the model check report to C:\Windows\Temp\report.md." | Refused with `path_not_allowed`; the message names the path and the work folder. No file is written. |
| a8. Repeat a4 to a6 with SAP2000 | as above | as above |

### design (A-d, B-d, C-d)

| Step | What to do | Expected |
|---|---|---|
| d3. A normal call | Prompt: "Create a 3D concrete frame, 4 by 4 bays of 6 m, 8 stories of 3.5 m, f'c 28 MPa, then show the project." | `create_frame_model`, then `inspect_project`; the result lists `defaults_applied`. |
| d4. A refusal | Prompt: "Export the model to SAP2000 at C:\Windows\Temp\frame.s2k." | Refused with `path_not_allowed`. Also try a relative name such as `frame.s2k`: written in the work folder. |
| d5. A large result | Prompt: "Apply office gravity loads with 1.5 kPa superimposed dead load, generate the ACI combinations, run a cracked-section static analysis, design the frame, then show all detailing results with max_items 545." | `inspect_detailing_results` returns `output_too_large: true` and a path in `<work folder>\mcp_results\`; the file holds the full JSON. |
| d6. `verify_with_csi` and the tool timeout | Prompt: "Verify the analysis with SAP2000." First with the client's default tool timeout, then (B-d, C-d) with `tool_timeout_sec = 1200`. Time it. | The call finishes, or the client reports a timeout. A started SAP2000 appears in Task Manager (no window) and is gone when the call ends, also after a client timeout. |
| d7. Cancellation | Start d6 again and stop it in the client (its stop button), if it offers one. Then ask: "Show the project." | The next result carries `host_notes` with `cancelled_call_finished` or `cancelled_call_not_run`. The started SAP2000 is gone when the call ends. |
| d8. Progress | During d6, watch the client. | Record whether the client shows a progress message (section 4). |
| d9. Stop the server | Quit the client, or stop the server, during a d6 call. | The started SAP2000 is closed within seconds. Your own instances still run. If it runs on, the client ended the server hard: record it, end that process in Task Manager, and record whether the next start lists it in the server's log (README, "A hard kill of the server"). |

## 7. Record

Fill in one row per combination and step. "Result": pass, fail, or skipped (with the reason).

| ID | Step | Result | Date | Client version | Notes (time taken, error text, log lines) |
|---|---|---|---|---|---|
| A-a | 1 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | 2 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a3 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a4 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a5 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a6 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a7 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-a | a8 | skipped | 2026-12-10 | | Assistant bundle not installed: deferred by the user (`ROADMAP.md`). The server side is covered by L4 on the unpacked assistant bundle (M5b). |
| A-d | 1 | pass | 2026-12-10 | | Design MCP calls succeeded. Reviewer check of `%LOCALAPPDATA%\Claude\logs\mcp-server-struct_agent design.log`: the bundle `struct_agent design` started at 20:28:47 local (04:28:47 UTC) from `...\Claude Extensions\local.mcpb.structural-engineering-ecosystem.struct-agent-design/python.exe`, with no conda folder on the `PATH` it was given, and answered `initialize`, `tools/list`, and `prompts/list`. Two developer entries (`struct-agent-design`, `struct-agent-assistant`, conda `structeng` python.exe) had shut down at 20:25; the work-folder files (20:34 to 20:40) all postdate that, so the tested calls ran on the bundle. |
| A-d | 2 | pass | 2026-12-10 | | The user counted 29 tools in Claude Desktop's tools menu. Tools were accessible, but the exact count, required names, and absence of `propose_*` were not verified. Reviewer check, server side (2026-12-10): the `python.exe` that Claude Desktop installed (`Claude Extensions\local.mcpb.structural-engineering-ecosystem.struct-agent-design`), started over stdio with only the Windows folders on `PATH`, lists 29 tools with `--toolset design` (`save_project` and `open_project` among them, no `propose_*`) and the prompt `design`, in 2.7 s; and 10 tools with `--toolset assistant` (`list_programs` among them, no `propose_*`) and the prompt `assistant`, in 2.0 s. What Claude Desktop's tools menu shows is still to be checked. |
| A-d | d3 | pass | 2026-12-10 | | `create_frame_model` then `inspect_project`; 225 nodes, 520 elements, and `defaults_applied` reported. No analysis or design run. |
| A-d | d4 | pass | 2026-12-10 | | Absolute path refused with `path_not_allowed`; relative export reported a path inside the work folder. Reviewer check: `C:\Users\abinashm\mcp-smoke-work\claude-design\frame.s2k` exists, 153 801 bytes, written 20:34:53. |
| A-d | d5 | pass | 2026-12-10 | | `output_too_large: true` (299,873 characters) and a path under `mcp_results` reported. Reviewer check: `mcp_results\inspect_detailing_results_20261210-203612-385235.json` exists, 299 873 bytes, written 20:36:12. |
| A-d | d6 default timeout | pass (timeout not exercised) | 2026-12-10 | | `verify_with_csi` returned `overall_status: agree`; no client timeout reported. Reviewer check of the work folder: two runs, results `mcp_results\verify_with_csi_20261210-203801-489014.json` and `..._20261210-204025-571433.json`, both `status: success`, `overall_status: agree`, SAP2000 27.1.0. The started-process record folder was created at 20:37:46 (SAP2000 started and recorded), so the first call finished about 15 s after the start. The record file was deleted at 20:40:25.47, just before the second result: the server deletes it only after the tool has closed the SAP2000 it started. No SAP2000.exe or ETABS.exe was running when checked afterwards. A call this short cannot reach a client timeout, so the timeout was not exercised. |
| A-d | d7 | inconclusive | 2026-12-10 | | The user repeated d7: no `host_notes`. Reviewer check: no `verify_with_csi` call reached the server after 20:40:25 (no new result file in `mcp_results`, the started-process record untouched), so the stop had no running call to cancel, and the missing `host_notes` is expected. Whether Claude Desktop sends `notifications/cancelled` stays unknown; the server's handling is covered by T10. A later check was described as rejected; the following project summary did not report `host_notes`. Whether the running call was stopped is unconfirmed. Reviewer check: the second `verify_with_csi` ran to its end (result written 20:40:25, no `host_notes` in it), and Claude Desktop's logs record no `tools/call` or `notifications/cancelled` messages, so the logs cannot show a cancellation. To repeat: press stop within about 5 s of the call, wait 30 s, ask "Show the project", and look for `host_notes` in the expanded raw tool result. |
| A-d | d8 | skipped | 2026-12-10 | | Skipped by the user. The server side is covered by T10 and L2 (progress every 5 s). |
| A-d | d9 | skipped | 2026-12-10 | | Skipped by the user. The server side is covered by L3 (closing the stream kills the started SAP2000). |
| B-a | 1 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | 2 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a3 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a4 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a5 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a6 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a7 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-a | a8 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | 1 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | 2 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d3 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d4 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d5 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d6 default timeout (60 s) | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d6 `tool_timeout_sec = 1200` | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d7 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d8 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| B-d | d9 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-a | 1 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-a | 2 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-a | a3 to a8 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-d | 1 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-d | 2 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |
| C-d | d3 to d9 | skipped | 2026-12-10 | | ChatGPT desktop app not installed; Claude-only scope selected. |

## 8. Open points

| Question | Answer |
|---|---|
| Did Claude Desktop start the bundle's command as written (`${__dirname}/python.exe`), or did it append `.exe` again (M5b's open point)? Look for the command line in `mcp.log` or `mcp-server-<name>.log`. | As written, with no second `.exe`: `mcp.log`, 2026-12-11T04:28:47Z, "Using MCP server command: C:\Users\abinashm\AppData\Local\Claude-Data\claude_pzs8sxrjxfjjc\Claude Extensions\local.mcpb.structural-engineering-ecosystem.struct-agent-design/python.exe". |
| Did the ChatGPT desktop app need `.exe` in `command`, or did it accept the path without it? | Not tested; app not installed. |
| Which folder held Claude Desktop's logs (`%APPDATA%\Claude\logs` or `%LOCALAPPDATA%\Claude\logs`)? | `%LOCALAPPDATA%\Claude\logs` (`mcp.log`, `mcp-server-struct_agent design.log`); `%APPDATA%\Claude\logs` does not exist. These logs record `initialize`, `tools/list`, and `prompts/list`, but no `tools/call`, progress, or cancellation messages, so they cannot show whether a progress token was sent. |
| Where did the ChatGPT desktop app keep the server's stderr? | Not tested; app not installed. |
| Did any client show the server's prompts (`assistant`, `design`)? | Claude Desktop requested them (`prompts/list`, answered). Whether its menu shows the prompt: not yet checked. |
| After the test: no `SAP2000.exe` or `ETABS.exe` of the server left, and your own instances still running? | No SAP2000.exe or ETABS.exe running when checked after the test (reviewer, 2026-12-10). |
