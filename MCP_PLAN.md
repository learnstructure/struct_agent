# MCP server: design plan

Plan for `ROADMAP.md` §1c, item "P1 MCP server". Written 9 December 2026; the decisions of the review of the same
day are recorded in §1.3, the sections they change, and §7 (Q1 to Q14, all answered). Milestones M0 and M1 are
done (§6).

The server offers the `struct_agent` tools to MCP clients, so that an engineer can use them from a chat application
and subscription the engineer already has. The tools stay deterministic. The client's language model plans the
calls and reports, as the agent's model does today.

Sources read for this plan: `CLAUDE.md`; `ROADMAP.md` §0 and §1c; `struct_agent/README.md`;
`struct_agent/llm/runner.py`, `llm/schemas.py`, `llm/prompts.py`; `struct_agent/tools/`; `struct_agent/edits/`;
`struct_gui/IMPLEMENTATION_PLAN.md` D5 and D6; `struct_gui/core/live_link.py`; `.agents/rules/update_rule.md`
rule 11. Client and SDK pages are listed in §1 and §2.4 with the date they were read.

## 1. Clients

### 1.1 Client record (dated)

This table records what each client's documentation stated when it was read. It is a dated record, not a list of
supported clients: the server follows the MCP specification and has no client-specific code, and any client that
starts a local stdio server can use it (§1.3). All pages were read on 9 December 2026. "Not stated" means the pages
read do not say. It does not mean the feature is missing.

| Client | Local server over stdio | Remote server (HTTP) | Prompts | Resources | Progress | Elicitation | Plans |
|---|---|---|---|---|---|---|---|
| Claude Desktop (Windows, macOS) | Yes [C1] | Yes, connected from Anthropic's cloud [C2] | Not stated | Not stated | Not stated | Not stated | Local servers: no plan restriction stated [C1]. Remote connectors: Free (one connector), Pro, Max, Ultra, Team, Enterprise [C2] |
| ChatGPT desktop app | Yes, from `~/.codex/config.toml`, shared with the Codex CLI and IDE extension [O5] | Yes [O5] | Not stated | Not stated | Not stated | Not stated | Sign-in with the ChatGPT account; Codex is included in all ChatGPT plans, Free and Go included [O6]. Local tools in Chat sessions: see [O7] |
| ChatGPT web chat | No [O2] | Yes: SSE and streaming HTTP [O1] | Not stated | Not stated | Not stated | Not stated | Custom MCP servers: Business, Enterprise, Edu [O2] |
| Gemini CLI | Yes [G1] | Yes: SSE and streaming HTTP [G1] | Yes, as slash commands [G1] | Yes [G1] | Not stated | Not stated | Personal Google account sign-in, no API key [G2]; see the note in [G2] |
| VS Code (GitHub Copilot) | Yes [V1] | Yes: streaming HTTP and SSE [V1] | Not in Copilot sessions [V2] | Only for MCP Apps [V2] | Not stated | Yes [V2] | Business and Enterprise include MCP [V3]. Copilot Free: not confirmed (its "Agents" cell reads "Limited") [V3] |

Pages:

- [C1] Model Context Protocol, "Connect to local MCP servers",
  https://modelcontextprotocol.io/docs/develop/connect-local-servers, and Claude Help Center, "Getting started with
  local MCP servers on Claude Desktop",
  https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop. Claude
  Desktop runs on macOS, Windows, and Linux. The Windows configuration file is
  `%APPDATA%\Claude\claude_desktop_config.json`, with a `command` and `args` for each server. Desktop extensions
  (`.mcpb`, formerly `.dxt`) support Node.js, Python, and binary servers
  (https://github.com/modelcontextprotocol/mcpb). A bundle of type `python` "cannot portably bundle compiled
  dependencies"; a bundle of type `binary` carries an executable that contains its own runtime, so this limit does
  not apply to it (§1.3).
- [B1] BentleySystems, "openstaad-mcp", https://github.com/BentleySystems/openstaad-mcp and its
  `mcpb/manifest.json` (read 9 December 2026): a local STAAD.Pro server distributed as a `.mcpb` of type `binary`
  (`"entry_point": "openstaad-mcp.exe"`, platform `win32`), built with PyInstaller so that the executable contains
  Python and every dependency, including compiled ones (pywin32, comtypes). The engineer installs it in Claude Desktop
  through *Settings → Extensions → Advanced → Install Extensions*; a `user_config` entry of type directory asks for
  the folders the server may use. The same server is offered through `uvx` for other clients.
- [C2] Claude Help Center, "Getting started with custom connectors using remote MCP",
  https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp: "Claude
  connects to your remote MCP server from Anthropic's cloud infrastructure, rather than from your local device."
- [O1] OpenAI, "Developer mode", https://developers.openai.com/api/docs/guides/developer-mode: "Supported MCP
  protocols: SSE and streaming HTTP." Authentication: OAuth or none. "Write actions by default require confirmation."
- [O2] OpenAI Help Center, "Connecting custom MCP servers in ChatGPT", https://help.openai.com/articles/12584461:
  "ChatGPT connects to remote MCP servers"; a local server is reached through a Secure MCP Tunnel [O3]. "Custom MCP
  server connections and full MCP support are available for ChatGPT Business and Enterprise/Edu customers on ChatGPT
  web." This applies to the web chat.
- [O3] OpenAI, "Secure MCP Tunnels", https://developers.openai.com/api/docs/guides/secure-mcp-tunnels: the user runs
  `tunnel-client` next to the server and connects it to an "OpenAI-hosted MCP tunnel endpoint", with a runtime API
  key.
- [O4] OpenAI Help Center, "Plugins in ChatGPT", https://help.openai.com/articles/20001256: a plugin "can include
  local MCP apps that run on your computer, and you can run the plugin on ChatGPT Desktop."
- [O5] ChatGPT Learn, "Model Context Protocol", https://learn.chatgpt.com/docs/extend/mcp?surface=app: the desktop
  app supports STDIO and Streamable HTTP servers. The default configuration is `~/.codex/config.toml` (a trusted
  project may use `.codex/config.toml`). "The ChatGPT desktop app, Codex CLI, and IDE extension share this
  configuration." A stdio server has `command`, `args`, `env`, `env_vars`, `cwd`, `startup_timeout_sec` (default
  10 s), `tool_timeout_sec` (default 60 s), `enabled`, and `required`; tool approval is set by
  `default_tools_approval_mode` and per tool. "ChatGPT web doesn't read local Codex configuration files." The part of
  this page that lists the keys and their defaults was read through an extracted summary, not verbatim; M6 confirms
  the keys on the page.
- [O6] OpenAI Help Center, "Using Codex with your ChatGPT plan", https://help.openai.com/en/articles/11369540:
  "Sign in with your ChatGPT account." "Codex is included across ChatGPT plans, including Free and Go."
- [O7] GitHub issue openai/codex#38162, "ChatGPT Desktop: local MCP tools are discovered successfully but not exposed
  to Chat sessions", https://github.com/openai/codex/issues/38162, opened 12 August 2026, open when read, labels
  `app`, `bug`, `mcp`, `windows-os`. The desktop app starts the stdio server and lists its tools, but a Chat session
  does not offer them; a Codex session (and the Codex CLI) does. No maintainer reply was seen.
- [G1] Gemini CLI, "MCP servers",
  https://raw.githubusercontent.com/google-gemini/gemini-cli/main/docs/tools/mcp-server.md: stdio, SSE, and
  streaming HTTP; prompts "executed as slash commands"; resources. Elicitation, progress, and cancellation are not
  mentioned.
- [G2] Gemini CLI, "Authentication", https://geminicli.com/docs/get-started/authentication/ (last updated
  1 December 2026): "Sign in with Google" with a personal account is recommended. Both Gemini CLI pages carry the
  banner "Unpaid tier and Google One users: Gemini CLI was replaced by Antigravity CLI on June 18th, 2026."
- [V1] VS Code, "Add and use MCP servers in VS Code",
  https://code.visualstudio.com/docs/copilot/customization/mcp-servers: "choose Command (stdio)" for a local
  process; "HTTP (HTTP or Server-Sent Events)" for a remote one.
- [V2] VS Code, MCP configuration reference, https://code.visualstudio.com/docs/agents/reference/mcp-configuration:
  the prompt completion flow "isn't exposed in Copilot sessions"; resources appear only for MCP Apps; elicitation
  "presents form and URL requests through host-rendered input during an active turn".
- [V3] GitHub, "Plans for GitHub Copilot", https://docs.github.com/en/copilot/get-started/plans.

**Read again for M6 (10 December 2026)**, for the README and `MCP_SMOKE_TEST.md`. No page showed a date of last
update, except the Help Center's "Updated this week".

- [C1] both pages, and https://github.com/modelcontextprotocol/mcpb (README). Installing a `.mcpb`: "Navigate to
  Settings > Desktop app and select "Manage" next to Extensions (or Settings > Extensions in the older Settings
  layout)", then "Advanced settings", the "Extension Developer" section, and "Install Extension…"; a required setting
  is entered at install and can be changed later on the same page. This replaces the path that [B1] gives
  (*Settings → Extensions → Advanced → Install Extensions*), which is the older layout. `claude_desktop_config.json`
  opens from *Settings > Developer > Edit Config*; after saving, quit Claude Desktop completely and start it again.
  Logs: "Files named `mcp-server-SERVERNAME.log` will contain the stderr output from the named server", in
  `%APPDATA%\Claude\logs` (modelcontextprotocol.io) but `%LOCALAPPDATA%\Claude\logs` (Help Center): the two pages
  differ, and the smoke test records which holds them. No page states a tool timeout setting, progress, or
  cancellation. The mcpb README says the extension is opened "with Claude for macOS and Windows to show an
  installation dialog".
- [O5] https://learn.chatgpt.com/docs/extend/mcp?surface=app and the configuration reference
  https://learn.chatgpt.com/docs/config-file/config-reference (https://developers.openai.com/codex/mcp and
  `/codex/config-reference` now redirect to learn.chatgpt.com). The keys, read verbatim this time (§1.1 had them
  from a summary): "`startup_timeout_sec` (optional): Timeout (seconds) for the server to start. Default: `10`." and
  "`tool_timeout_sec` (optional): Timeout (seconds) for the server to run a tool. Default: `60`." Also
  `startup_timeout_ms` ("Alias for `startup_timeout_sec` in milliseconds"), and `default_tools_approval_mode` and
  per-tool `approval_mode` with the values `auto`, `prompt`, `writes`, and `approve`. New since 9 December: the desktop
  app adds a server from its UI ("Open Settings, then select MCP servers", "Add server", STDIO or Streamable HTTP,
  then "Restart"). Codex writes its log files to `$CODEX_HOME/log` by default (`log_dir`); where a server's stderr
  goes is not stated, nor whether progress resets the timeout. The Windows path of `config.toml` is not stated. "ChatGPT
  web doesn't read local Codex configuration files" is still there.
- [O7] still open, labels unchanged (`app`, `bug`, `mcp`, `windows-os`), no maintainer reply seen and no linked fix;
  further reports from Windows, macOS, and Linux users. Its later comments were read through an extracted summary
  (latest comment 28 November 2026, not checked verbatim).

The MCP specification in force is version 2026-07-28. It deprecates sampling and roots
(https://modelcontextprotocol.io/docs/learn/client-concepts), and it sets no maximum size for a tool result
(https://modelcontextprotocol.io/specification/latest/server/tools).

### 1.2 Local and remote servers

The server runs on the engineer's computer and is started by the client over stdio, because it must reach SAP2000
or ETABS through COM and the engineer's model files. Every client in §1.1 except the ChatGPT web chat can start such
a server: Claude Desktop, the ChatGPT desktop app (with the Codex CLI and IDE extension, which share its
configuration), Gemini CLI, and VS Code.

The ChatGPT web chat reaches only remote servers [O2]. A remote server is a later option. Its costs:

- **Hosting.** A hosted server cannot reach the engineer's SAP2000 or ETABS session or files, so it could offer only
  the `design` toolset. It needs a host, storage of each engineer's projects, and a cost that grows with users. The
  alternative, a tunnel to the server on the engineer's computer [O3], needs an OpenAI Platform account and a
  runtime API key, and custom servers in the web chat are stated only for Business, Enterprise, and Edu [O2].
- **Authentication.** Anyone who can call a remote endpoint can drive the tools, and through a tunnel the engineer's
  SAP2000 or ETABS. The server would need OAuth of its own.
- **The engineer's data.** The engineer's model files and results would leave the computer as files, in addition to
  the tool results that every client already sends to its model provider.

### 1.3 v1 (decided 9 December 2026)

- **A local stdio server for any MCP client** that starts one. The server follows the MCP specification and has no
  client-specific code. The engineer connects it to the client of their choice.
- **No optional MCP feature carries safety.** Prompts, elicitation, and progress are used where a client offers
  them. Every rule the server needs is enforced inside the server and the tools (§3.3).
- **Smoke tests in two clients** (M6, with the release build of M5): Claude Desktop, and the ChatGPT desktop app
  in both a Codex session and an ordinary Chat session, because of [O7].
- **The ChatGPT web chat is a later option** (§1.2).
- **Packaging (corrected 9 December 2026):** two ways to run the same server.
  - *For engineers:* a Windows release (M5) that needs no Python, conda, or package installed. The release folder
    holds the official Python embeddable distribution for Windows (python.org), whose `python.exe` is signed by the
    Python Software Foundation, and every dependency installed into the folder from PyPI wheels, compiled ones
    included. The server starts as `python.exe -m struct_agent.mcp_server`. The folder is packed as two `.mcpb`
    bundles of type `binary` [C1, B1], one per toolset (`struct-agent-assistant.mcpb`, `struct-agent-design.mcpb`),
    because a Claude Desktop extension is installed once and a server process has one toolset (Q3). Each bundle
    asks for the work folder at install time (`user_config` of type directory, required, nothing preselected; Q7).
    Other clients start the same `python.exe` with the same arguments; `--print-config` prints them. PyPI is not
    needed for this route.
  - *For developers:* the `struct-agent-mcp` command in the `structeng` environment (M1), or `python -m
    struct_agent.mcp_server`, which `--print-config` describes with the environment's library folders on `PATH`
    (§2.1).
  - *Why a signed interpreter and not a PyInstaller executable* (decided 9 December 2026, from M1). On the user's
    managed Windows computer, new unsigned executables are refused ("Access is denied": the `struct-agent-mcp.exe`
    and `uvicorn.exe` launchers that pip wrote in M1), while the environment's existing `python.exe` runs. Engineering
    offices use managed computers too. A PyInstaller executable is unsigned until a certificate is bought, and even
    signed it is a new program that such a policy may refuse. The embeddable `python.exe` is signed by the Python
    Software Foundation. The route also avoids the quirks of frozen programs (hidden imports, and comtypes generating
    its COM wrappers at run time). A onedir PyInstaller build stays the fallback if the embeddable route fails T16 or
    L4; a onefile build is not used, because it unpacks itself to a temporary folder at every start.
- **The engineer's data:** the server runs locally, but every tool result goes to the client's model provider. This
  is stated in `ROADMAP.md` §0. The README states it again where the server is introduced.

## 2. Architecture

### 2.1 Location and entry point

- Subpackage `struct_agent/struct_agent/mcp_server/`. It is not named `mcp`, so that it is never confused with the SDK
  package of that name.
  - `toolsets.py`: the toolsets (§4) and the safety classes (§3.2) as data (done in M0).
  - `server.py`: the MCP server, the stdio transport, and `main()`.
  - `worker.py`: the single worker thread (§2.4).
  - `output.py`: serialization and the size limit (§2.6).
  - `host_tools.py`: the few tools that belong to the server, not to the registry (§2.5).
  - `work_folder.py`: the work folder and the policy for path arguments (§2.5; added in M2b, so that the path policy
    and the output size limit stay in separate modules).
  - `launch_config.py`: the configuration that `--print-config` prints.
- Console entry point in `struct_agent/pyproject.toml`:

  ```toml
  [project.scripts]
  struct-agent-mcp = "struct_agent.mcp_server.server:main"
  ```

  Also `python -m struct_agent.mcp_server`. Arguments: `--toolset {assistant,design}` (required, §4) and
  `--work-dir PATH` (required, §2.5).
- **`struct-agent-mcp --print-config --work-dir <folder> --toolset <name>`** prints one generic configuration: the
  command is the absolute path of the running interpreter (`sys.executable`), and the arguments are `-m
  struct_agent.mcp_server --toolset ... --work-dir ...`. When the interpreter belongs to a conda environment
  (`conda-meta` in `sys.prefix`), it adds the environment variables, including `PATH` with the environment's library
  folders, without which `python.exe` crashes on import (`CLAUDE.md`); a client starts the command directly, without
  activating the environment. The release's embedded interpreter needs no environment variables.
- **The code must run from the release folder** (M5): package data is read through `importlib.resources`, no code
  starts a second Python interpreter, and no code relies on installed-package metadata or entry points to find
  tools. These rules also keep the PyInstaller fallback possible.
- **The README** shows how this configuration maps to two client files, Claude Desktop's
  `claude_desktop_config.json` (`command`, `args`, `env`) [C1] and Codex's `~/.codex/config.toml`
  (`[mcp_servers.<name>]` with `command`, `args`, and `[mcp_servers.<name>.env]`) [O5], and says that other clients
  take the same command. It also says to raise the client's tool timeout for `verify_with_csi`, which runs for
  minutes (Codex: `tool_timeout_sec`, default 60 s [O5]).
- **stdout belongs to the protocol** (§2.4): the server sends every other output to stderr.

### 2.2 The `mcp` package as an optional dependency

- `struct_agent/pyproject.toml` gets `[project.optional-dependencies] mcp = ["mcp>=2.3,<3"]`. The core of
  `struct_agent` never imports `mcp`. Only `mcp_server` does, and `main()` exits with a clear message when it is
  missing.
- **`mcp` was not installed in `structeng`** before M1 (checked 9 December 2026). The environment has Python 3.11.15
  and pydantic 2.13.4. It lacked anyio, starlette, uvicorn, sse-starlette, jsonschema, and pywin32. Installed in M1
  (9 December 2026): mcp 2.3.0, whose wheel requires exactly the packages listed below; no installed package
  changed version.
- The SDK (https://pypi.org/project/mcp/, version 2.3.0 of 2 October 2026; read 9 December 2026) needs Python 3.10
  or newer according to PyPI, and 3.11 or newer according to the main branch's `pyproject.toml`. `structeng`
  satisfies both. Its runtime dependencies on the main branch are anyio, httpx2, mcp-types, pydantic (2.12 or
  newer), starlette, python-multipart, sse-starlette, uvicorn, jsonschema, `pyjwt[crypto]`, typing-extensions,
  typing-inspection, opentelemetry-api, and pywin32 on Windows. A stdio server still installs the HTTP packages,
  because they are not optional in the SDK.
- Decided (Q2): at the start of M1, `mcp` is pinned as the optional extra `struct_agent[mcp]` and installed in
  `structeng` with `pip install -e "struct_agent[mcp]"`, which also creates the `struct-agent-mcp` script. The core
  install does not change. Check the wheel's dependency list against the list above first.
- The SDK's v2 renamed FastMCP to `MCPServer`. The decorator API derives each schema from type hints. The server
  instead uses the **low-level `Server`** with list-tools and call-tool handlers, because the schemas already exist
  as JSON. The SDK states that the low-level API does not check arguments against the schema
  (https://py.sdk.modelcontextprotocol.io/whats-new/). The registry path below already checks them.

### 2.3 Tools from the existing registry

- **Tool list.** `get_tool_schemas()` gives 53 schemas with C28 and C29. For each tool of the chosen toolset, the server lists
  `name = function.name`, `description = function.description`, and `inputSchema = function.parameters`, unchanged.
  It adds MCP annotations from the classification of §3.2.
- **Calls.** The server holds one `AgentRunner`, built with a provider that never generates (the pattern of
  `struct_gui`'s `_ProviderSetPerPrompt`). It sets `runner.tools` to the toolset's schemas. Every call goes through
  `AgentRunner.apply_tool_call(name, arguments)`. This applies the same checks as the agent:
  `normalize_tool_arguments`, the refusal of unknown parameters with a "did you mean" hint, `tool_not_available` for
  a tool outside the toolset (also when a client calls it by name), the conversion of exceptions to
  `tool_execution_error`, the registration of change lists, and the replacement of the project by a tool that
  returns one.
- **A new tool needs no server code.** It needs its schema and its `_tool_map` entry, as today, plus one line in
  `toolsets.py`. A test fails when a registry tool belongs to no toolset and is not on the list of tools not offered
  (§5).
- **Result.** A success returns the serialized `ToolResult` as text content and as `structuredContent`. A failure
  returns `isError: true` with the same JSON (`error_type`, `message`, `possible_causes`). The serialization is the
  runner's `_serialize_for_llm`, made public as `serialize_tool_result` (one canonical name, renamed at its call
  site), so that the agent and the server serialize the same way.
- **What does not fit MCP as it is:**
  - `propose_fix`, `propose_frame_edit`, `propose_load_edit`, `propose_combination_edit`, `propose_undo`: their
    descriptions say "Only the engineer applies or rejects it, in the program window". An MCP host has no such
    window, and the server cannot apply a change list. They are not offered in v1 (§3.1).
  - `create_model_from_plan_draft`: the agent reads drawings through its own vision input (`run_stream`
    attachments). Under MCP, the client's model reads the drawing and calls the tool with grids and stories. The
    schema fits. The rule on story heights (§3.3, P7) is not enforced by the tool.
  - Tools that write files (`export_to_sap2000`, `export_to_etabs`, `generate_drawings`, `export_model_check_report`)
    take paths that today resolve against the process's working folder. A client starts the server in an unknown
    folder, so relative paths resolve against `--work-dir` instead, and writing is restricted (§2.5).
  - Tools that read files (`import_from_sap2000`, `import_from_etabs`, and `ground_motion` record paths of
    `run_time_history` and `run_response_spectrum`) need absolute paths or paths relative to `--work-dir`.
  - Non-finite numbers: `json.dumps` writes `NaN` and `Infinity`, which are not valid JSON. The server encodes with
    `allow_nan=False` and writes such a value as the string `"NaN"`, `"Infinity"`, or `"-Infinity"`.
  - The repeated-call notice of `run_stream` is not part of `apply_tool_call`. The server does not add it. A client
    that loops on one call sees the same result each time.
- **Tools that exist without a schema** (`apply_roof_loads`, `distribute_area_loads`, `define_mass_source`,
  `generate_framing_drawings`, `save_project`, `load_project`) are not in the registry and not offered.
  `save_project` and `load_project` are needed by the design toolset; see §2.5 and Q5.

### 2.4 One worker thread

- All tool calls run on **one dedicated thread**: in M1, `worker.py`'s `ToolWorker`, a thread that runs a queue of
  calls inside `com_apartment` (below), which initializes COM as a single-threaded apartment and uninitializes it
  when the server stops. (An executor initializer, planned first, has no matching hook to uninitialize COM.) The
  asynchronous MCP handler awaits the call's future.
  Calls run one at a time, in arrival order. No COM object crosses threads, as in `struct_gui`.
- The COM helper `com_apartment` and the instance listing (`ProgramInstance`, `list_instances`) were in
  `struct_gui/core/live_link.py`, which `struct_agent` must not import. M0 moved them unchanged into
  `struct_link.backends.csi.instances`, and `struct_gui` imports them from there.
- **stdout belongs to the protocol.** The core packages call `print` in 18 places (fem2d 5, fem3d 1, structdyn 8,
  aci318 2, struct_agent 2). One `print` during a call would corrupt the stdio stream. At start, the server keeps a
  duplicate of file descriptor 1 for the transport and points descriptor 1 and `sys.stdout` to stderr, so that
  Python and native output both go to stderr. Logging goes to stderr.

### 2.5 The server's state

- **Project.** One `AgentRunner` per server process holds the project, the read report, the workflow state, and
  the edit session, as for one chat in the agent. The project lives in memory and is lost when the client stops the
  server.
- **Saving and opening.** The design toolset offers two server tools, `save_project(path)` and `open_project(path)`,
  built on the existing `tools/model.py` functions `save_project` and `load_project`. They are tools of the server
  only. The agent's tool list does not change (Q5).
- **Work folder.** `--work-dir` is required. There is no default folder: without it, the server refuses to start
  and its message says how to set the argument in the client's configuration (Q7). Relative paths resolve against
  the work folder. Tools that write may write only inside it. They never overwrite a file that this server process
  did not write. This protects the engineer's `.s2k`, `.e2k`, and drawings from a wrong path the model invents.
  Details (decided 10 December 2026, for M2b):
  - The path arguments are a closed mapping in the server, tool by tool, split into written paths
    (`export_to_sap2000.output_path`, `export_to_etabs.output_path`, `generate_drawings.output_path`,
    `export_model_check_report.path`, `save_project.path`) and read paths (`import_from_sap2000.s2k_path`,
    `import_from_etabs.e2k_path`, `open_project.path`, and `ground_motion` of `run_time_history` and
    `run_response_spectrum` when it names a record file). A test fails when a mapped parameter is missing from its
    tool's schema, or when a tool of class F has no written path in the mapping.
  - Whether `ground_motion` names a file or a built-in event is decided by the tools' own rule (the record suffixes
    `.at2` and `.csv` of `_resolve_ground_motion`), made public and called by the server. The server does not guess.
  - Read paths may lie outside the work folder (the engineer's models are elsewhere); a relative one resolves
    against the work folder. Written paths are resolved (`..`, links, and junctions included) and refused outside the
    work folder. A written path that exists and is not in the set of files this process wrote is refused. Both
    refusals are structured errors that name the path, the work folder, and what to do.
  - The server passes the resolved absolute path to the tool. The set of written files lives only in the process: a
    new server process does not overwrite the files of an earlier one.
- **The engineer's SAP2000 or ETABS.** The server holds no COM object between calls. Each open-model tool attaches,
  reads, and releases, as `struct_gui` does. The server keeps a **binding**: the program and process ID of the last
  successful `import_open_model` or `import_open_results`.
  - A server tool `list_programs` lists the running instances (program, version, process ID, model file), from
    `struct_link.backends.csi.instances.list_instances` (moved there in M0).
  - When `process_id` is omitted and more than one instance of the program runs, the server refuses the call and
    returns the list. The tool alone would attach to whichever instance COM calls active.
  - Later calls that omit `process_id` (`select_objects`, and later the `propose_*` tools) get the bound process ID
    filled in by the server. A call that names another process is refused until the engineer reads that model with
    `import_open_model`.
  - Details (decided 10 December 2026, for M3):
    - The server fills `process_id` before every `import_open_model` or `import_open_results` that omits it, so that
      no tool attaches to "the active instance". It counts the instances of the named program by process ID
      (`struct_link`'s `program_pids`, which attaches to nothing). Exactly one: its ID is filled in. None: refused
      ("no running SAP2000"). Several: refused with each counted process read (`read_instance`, so the listing
      equals the count and the other program is not attached to) as structured data, and the message asks for
      `process_id`.
    - The binding is the program key and the process ID that the server passed to a successful read. It is set
      only after success, from the call's own arguments (rule 13), and replaced by the next successful read.
    - `select_objects` without `process_id` gets the bound ID; without a binding it is refused ("read the model
      first with import_open_model"); with another ID it is refused until that model is read.
    - `list_programs` is class R (it attaches to each instance, reads, and releases; it changes nothing).
    - The binding logic lives in its own module (`mcp_server/binding.py`), like the path policy.
- **What a client should not assume:** `confirm_edit`, `reject_edit`, and `queue_host_note` stay host methods.
  The server never calls `confirm_edit` in v1.

### 2.6 Output size

Measured on 9 December 2026 (`structeng`, characters of the serialized result; about 4 characters per token):

| Call | Model | Characters |
|---|---|---|
| `create_frame_model` | 3D, 4 × 4 bays, 8 stories (225 joints, 520 members) | 4 109 |
| `run_design` | same | 1 691 |
| `inspect_analysis_results` | same | 64 120 |
| `inspect_design_results` | same | 49 902 |
| `inspect_detailing_results` | same | 419 555 |
| `check_model` | `struct_link/examples/output/etabs_sap_files/reference_etabs_model.e2k` | 8 880 |
| `describe_model`, each of 8 topics | same | 698 to 7 592 |

After M2a (9 December 2026, the frame built with `create_frame_model`, office gravity loads, the ACI 318 LRFD
combinations, a cracked-section static analysis, and `run_design`), with the default filters (50 members, governing
first): `inspect_analysis_results` 64 081 → 8 950, `inspect_design_results` 49 900 → 7 774,
`inspect_detailing_results` 419 570 → 28 746, `inspect_project` 959 → 1 780 (now with its lists). The whole detailing
result (`max_items=545`) is 299 883, because the project schedule is no longer repeated beside the members' schedules.

Claude Code's documentation (https://code.claude.com/docs/en/mcp, read 9 December 2026) warns above 10 000 tokens,
limits a result to 25 000 tokens by default, and saves a text result longer than 50 000 characters to a file. The
other clients' pages state no limit.

Rule (decided 9 December 2026):

- **The inspectors return results that fit.** M2a adds filter arguments to `inspect_analysis_results`,
  `inspect_design_results`, and `inspect_detailing_results` (for example members, stories, and the N governing
  items), with a default that fits the limit on the model of the table above. These are agent tool schemas: M2a runs
  the oracle (`research_paper/tests/test_benchmark_suite.py`) and logs the change in
  `research_paper/experiment_run.md`.
- **A limit of 40 000 characters** of serialized JSON per result (about 10 000 tokens), used only as a last resort.
- **Above it, the server never truncates silently.** It writes the full JSON to the work folder and returns:
  - `"output_too_large": true`, the size, and the path of the full file;
  - a summary: every scalar field of `data` (for example `governing_dcr`, `passed`, `saved_state`), every list of a
    closed set of names that the engineer must see, whole (`defaults_applied`, `not_checked`, `not_read`,
    `messages`, `warnings`, `notes`; rule 13: a closed list of key names, not text matching), and for every other
    list or object its key, its item count, and its size;
  - the filter argument that would narrow the result, where the tool has one.
- If even that summary exceeds the limit, the server returns only the path, the counts, the filter, and `error`, if
  any.
- Details (decided 10 December 2026, for M2b): the limit is measured on the JSON text the server sends. The full
  result goes to `<work-dir>/mcp_results/<tool>_<YYYYMMDD-HHMMSS-ffffff>.json`, a new file each time, recorded as
  written by the server. The top-level fields of the result other than `data` (status, tool, error) are kept whole.
  The filter arguments are a closed mapping in the server (the three inspectors: `element_ids`, `stories`,
  `member_types`, `max_items`); a test fails when a mapped argument is missing from its tool's schema.

### 2.7 Progress and cancellation

Sources (read 10 December 2026, for M4): the MCP specification, version 2026-07-28, "Cancellation"
(https://modelcontextprotocol.io/specification/2026-07-28/basic/utilities/cancellation) and "Progress"
(https://modelcontextprotocol.io/specification/2026-07-28/basic/utilities/progress); the SDK mcp 2.3.0 in `structeng`:
`mcp/server/session.py` (`ServerSession.report_progress`), `mcp/shared/context.py`, `mcp/server/context.py`,
`mcp/server/runner.py` (`_make_context`: one `ServerSession` per request), `mcp/shared/jsonrpc_dispatcher.py`
(`_dispatch_notification`, `_handle_request`, `run`), `mcp/shared/direct_dispatcher.py`, and `mcp/client/client.py`,
`mcp/client/stdio.py`, `mcp/os/win32/utilities.py`.

- **Progress.** The tools have no progress callbacks today. When the client sends a progress token, the server
  sends a progress notification every 5 seconds while a call runs ("verify_with_csi: running, 45 s"), with the
  elapsed seconds as `progress` and no total; a call waiting behind another reports "waiting for <running tool>".
  Calls that take long: `verify_with_csi` (it starts SAP2000 or ETABS, minutes), `import_open_results` on large
  models, `run_time_history`, `run_response_spectrum`, `run_design` on large models. Stage-wise progress needs
  callbacks in the tools and is left for later. Confirmed in M4: the low-level handler's context carries a
  `ServerSession` per request, whose `report_progress(progress, total, message)` sends `notifications/progress`
  against the request's token and is a no-op without one (in-process, it calls the client's callback). The
  specification: the client puts `progressToken` in the request's `_meta`; `progress` MUST increase with each
  notification; `total` may be omitted; notifications MUST stop after completion.
- **Timeouts.** The specification asks senders to time out requests; a sender MAY reset the timeout clock on a
  progress notification and SHOULD still enforce a maximum timeout. Whether progress resets the timeout differs by
  client. The Codex configuration has `tool_timeout_sec`, default 60 s [O5]. M6 measures it with `verify_with_csi`
  in both smoke-test clients.
- **Cancellation.** A running call cannot be interrupted safely: COM calls and numerical code do not stop midway,
  and the COM objects belong to the worker thread. On stdio the client sends `notifications/cancelled` with the
  request ID; over streamable HTTP, closing the request's stream is the cancellation. On cancellation, the server:
  - sends no response for the cancelled request (corrected in M4; the plan first said "answers the client at
    once"). The specification: a server receiving a cancellation SHOULD not send a response for it, SHOULD stop
    processing it, and MAY ignore a cancellation of a request that has completed or cannot be cancelled. The SDK's
    dispatcher (default `peer_cancel_mode="interrupt"`) cancels the handler's scope and never answers a cancelled
    request;
  - removes a call that still waits in the queue, so that it never runs;
  - lets a running call finish on the worker thread. Everything after the call runs as for any call (the binding,
    the work folder's record, the overflow file), and its result is discarded;
  - adds a host note to the next result the client receives, from any tool, once: a top-level `host_notes` entry
    with the tool, whether it ran, when it finished, its status and `error_type`, the binding after a successful
    read, and a sentence ("The cancelled call run_analysis could not be stopped; it finished at 10:42:05 and
    succeeded. Its changes took effect as for any call ..."), because tools change the project in place, so a
    cancelled call that finishes still changes it.
  A started SAP2000 or ETABS of `verify_with_csi` is closed by the tool itself when it finishes.
- **A closed stream.** When stdin closes, the SDK's dispatcher cancels every handler in flight. Before M4 the
  handler awaited the call in a thread that ignored cancellation, so the server stayed until the call ended; the
  handler now gives up its wait at once, and the shutdown of §3.4 follows.
- **Known limit (accepted in the M4 review, 10 December 2026).** A cancellation that arrives after the handler has
  returned but before the SDK writes the reply drops that reply and the host notes it carried. The server cannot see
  it, because the SDK drops the reply after the handler. The window is a few milliseconds.

## 3. Safety (decision D6)

### 3.1 No edit of the engineer's model in v1

- v1 applies no edit to the engineer's SAP2000 or ETABS model. `confirm_edit` stays a host action of `struct_gui`
  and of a command-line host (`edits/session.py`: `HOSTS = ("gui", "cli")`). It is never a tool.
- The `propose_*` tools are not offered in v1. Offered alone, they would leave change lists pending in the
  server's `EditSession` with no person able to apply or reject them. Their text also names a window that the
  client does not have.
- Later (v2): edits through MCP elicitation, for clients that support it (VS Code does [V2]). The server would show
  the change list in a form, and `apply` would run only on the person's answer, with a new host `"mcp"` in `HOSTS`.
  Protocol 2026-07-28 changed how a server elicits: the SDK keeps `ctx.elicit()` only for older connections and
  replaces it with a `Resolve(...)` dependency (SDK "What's new" page). v2 needs its own plan.

### 3.2 Classification of the 44 tools

Classes (in `mcp_server/toolsets.py` since M0, as `TOOL_CLASSES`):

- **R**: reads only (the server's project, or the engineer's program without any change).
- **P**: changes only the server's own project. Nothing outside the server process changes.
- **F**: writes a file on the engineer's computer (inside the work folder, §2.5).
- **S**: changes the program's selection, never the model, its lock, or its results.
- **C**: starts its own SAP2000 or ETABS instance, uses it, and closes it.
- **M**: would change the engineer's model (a change list that a host applies).

| Tool | Class | v1 |
|---|---|---|
| `inspect_project`, `validate_model`, `inspect_analysis_results`, `inspect_dynamic_results`, `analysis_case_statuses`, `inspect_design_results`, `inspect_detailing_results`, `describe_model`, `describe_results`, `describe_edits` | R | yes |
| `import_open_model`, `import_open_results` | P (they read the engineer's program without a change, and replace the server's project) | yes |
| `check_model`, `check_results` | P (they store their report on the project) | yes |
| `create_frame_model`, `create_model_from_plan_draft`, `create_project`, `set_project_units`, `modify_project`, `define_rigid_diaphragms`, `preliminary_sizing`, `apply_gravity_loads`, `apply_aci_stiffness_modifiers`, `apply_self_weight`, `set_seismic_criteria`, `apply_seismic_loads`, `apply_wind_loads`, `apply_roof_loads`, `distribute_area_loads`, `define_mass_source`, `define_modal_analysis`, `define_response_spectrum_analysis`, `delete_analysis_case`, `set_load_pattern_types`, `generate_load_combinations`, `select_design_combinations`, `run_analysis`, `run_time_history`, `run_response_spectrum`, `run_design` | P | yes |
| `import_from_sap2000`, `import_from_etabs` | P (they read a file) | yes |
| `export_to_sap2000`, `export_to_etabs` | F, and P (since C3, 12 December 2026, they recompute the generated loads of the server's project before they write; `TOOL_CLASSES` keeps F, which ties them to the work-folder path rule) | yes |
| `generate_drawings`, `export_model_check_report` | F | yes |
| `select_objects` | S | yes |
| `verify_with_csi` | C, and P (it may run and store an analysis) | yes |
| `propose_fix`, `propose_frame_edit`, `propose_load_edit`, `propose_combination_edit`, `propose_undo` | M | no |

v1 offers classes R, P, F, S, and C. It does not offer M.

MCP annotations (decided 9 December 2026; the specification treats them as untrusted hints):

- `readOnlyHint: true` only for class R. Classes P, F, S, and C get `false`.
- `destructiveHint: true` for the tools that replace the server's project (`REPLACES_PROJECT` in `toolsets.py`):
  `create_project`, `create_frame_model`, `create_model_from_plan_draft`, `import_open_model`,
  `import_open_results`, `import_from_sap2000`, `import_from_etabs`, and the server tool `open_project`.
  `import_open_results` and `open_project` are not in the decision's list, but the runner replaces the project with
  the one their result carries, as for the others (checked in M0: `tests/test_mcp_toolsets.py`). `modify_project`
  changes the project in place and is not one of them.
- `destructiveHint: false` for every other v1 tool; F never overwrites a file the server did not write.
- `openWorldHint: false`.

### 3.3 Rules the client's model does not see

The client's model never sees the agent's system prompt (`llm/prompts.py`), and a client may show no MCP prompt
(VS Code's Copilot sessions do not [V2]). Each rule of the prompt is listed with where it is enforced. "Tool" means
the tool already refuses, and the server adds nothing. "Server" means the server enforces it. "Guidance" means no
code enforces it today: it is engineering practice for the model, given in the server's `instructions` (sent at
initialization) and in the MCP prompt where the client shows one. No safety rule (the engineer's model, the
engineer's files, the program instances) depends on guidance or on an optional MCP feature.

| # | Rule of the system prompt | Where it is enforced |
|---|---|---|
| P1 | Never invent forces, capacities, drifts, or code values | Guidance. Every number comes from a tool result. |
| P2 | On an open model, never run an analysis or a design; read the program's results | Server: the assistant toolset has no `run_*`, `modify_project`, or `create_*` tool (§4), and a server process has one toolset (test in M0). |
| P3 | The model can never apply or confirm an edit; a chat reply is not a confirmation | Server: no `propose_*` and no confirm tool in v1 (test in M0). |
| P4 | `select_objects` takes a finding's `raw_objects` | Tool: it lists unknown objects as not selectable. |
| P5 | Ask for `slab_type` or report the diaphragm assumption as undetermined | Guidance. The tool result carries `diaphragm_assumption`. |
| P6 | Materials and loads in the project units; f'c required | Tool: `units_input` refuses values outside realistic ranges; `fc` is required by the schema and the tool. |
| P7 | From a floor plan alone, never invent story heights | Guidance. `stories` is required by the schema but cannot be checked for truth. |
| P8 | Do not call `preliminary_sizing` when sizes were given | Guidance. |
| P9 | `apply_gravity_loads` needs occupancy, superimposed dead load, and a 2D tributary width | Tool. |
| P10 | `set_seismic_criteria` before ELF, design RSA, and seismic combinations | Tool: measured 9 December 2026, `apply_lateral_loads` (`apply_seismic_loads` since 12 December 2026) and `run_response_spectrum` refuse without criteria. |
| P11 | Validate the model before analysis | Tool, since M2a (Q13): every analysis path runs one check, `validation.model.check_model_for_analysis`, once before it solves (M2a review follow-ups, 9 and 10 December 2026). `run_analysis` takes static and modal analyses; `run_response_spectrum` and `run_time_history` check themselves; `verify_with_csi` checks before it reruns the ecosystem analysis and before SAP2000 or ETABS starts. It refuses on the errors the requested analysis reads and reports the others as warnings (decisions of 9 December 2026: a closed mapping by issue kind and object kind, `validation.model.ANALYSIS_READS`, with the types `static`, `modal`, `response_spectrum`, and `time_history`; added mass on a degree of freedom without stiffness is a warning for every analysis). The gravity cases of the response spectrum design envelope run under that tool's check. |
| P12 | Cracked sections and second-order effects for concrete design | Tool, since M2a (Q13): `run_design` states the stiffness basis and whether moment magnification was applied for the results it designs from, and warns for gross sections, citing ACI 318-25 §6.6.3.1.1. It does not refuse. |
| P13 | Never design stale or unsuitable results | `run_design` uses `check_selected_design` to require current cases for the entire strength selection. |
| P14 | Report the defaults applied | Server: the size limit always keeps `defaults_applied` (§2.6). |
| P15 | ETABS is read from the last save; say so | Tool returns `saved_state`. Server: kept as a scalar above the size limit. |
| P16 | Refuse an ETABS read with unsaved edits; read results only from a locked model | Tool. |
| P17 | Use the connected instance's process ID (`struct_gui` custom instructions) | Server: the binding of §2.5. |
| P18 | Malformed arguments, unknown parameters, tools not available | Server: `apply_tool_call` (§2.3). Found in the M2b review (10 December 2026): it checked arguments against the tool function's signature, not its schema, so a caller could pass parameters the schema does not offer (13 tools; for example `verify_with_csi(program_path=...)`, which starts that executable) and `project` itself. Decided: every top-level argument must be a property of the tool's offered schema, for the agent and the server alike. Done 10 December 2026 (M2b review follow-up): `apply_tool_call` refuses any other name, `project` included, with `invalid_arguments`, after `tool_not_available`; the hint and the parameter list come from the schema; no schema changed (`tests/test_schema_arguments.py`). |

**The prompt as an MCP prompt.** The server offers one prompt per toolset, for the clients that show prompts:

- `design`: the text of `build_system_prompt()`, unchanged.
- `assistant`: a short text built in `prompts.py` from the open-model lines of the system prompt (the lines on
  `import_open_model`, `import_open_results`, the checks, and `select_objects`), without the edit line, plus the
  binding rule.

`DEFAULT_SYSTEM_PROMPT` stays byte for byte the same, so the benchmark is unaffected. A test pins its hash.

**The server's `instructions`** (decided 10 December 2026, for M3). The system prompt has 16 055 characters, too
long to send at every initialization. `instructions` is a short text per toolset:
- `design`: the guidance rows of the table above (P1, P5, P7, P8), and that the full workflow is the prompt `design`;
- `assistant`: P1, the binding rule, and that the model is read from SAP2000 or ETABS without being changed.

The lines that the system prompt, the assistant prompt, and `instructions` share are constants in `prompts.py`,
used by all three, never copied (the system prompt stays byte for byte the same).

### 3.4 Rule 11 in a long-running server

Rule 11 of `.agents/rules/update_rule.md` is written for tests. A server that runs for hours on the engineer's
computer applies it as follows.

- **Instances the engineer runs are never closed or killed.** The server only attaches to them and releases them
  (`CsiLiveSession.close` exits only a program the session started). They are never changed in v1 apart from the
  selection (S).
- **Instances the server starts** (only `verify_with_csi`) are recorded by process ID when they start
  (`_started_pid`) and closed by the tool when it finishes, killed with their process tree only if they do not exit.
  Two gaps for a long-running process:
  - `_started_pid` returns `None` when another SAP2000 or ETABS starts at the same moment, for example one the
    engineer opens. Then the server knows no process ID. It must never fall back to killing by image name.
  - If the client stops the server during a verification, the hidden instance is left running. The server keeps the
    process IDs it started and, on shutdown (stdin closed, or a console control event), closes those and only
    those. A hard kill of the server cannot be covered. The README tells the engineer how to recognise such an
    instance, and the server lists it at the next start.
  - Done in M4 (10 December 2026): `struct_link` records, per process, the processes its sessions started and have
    not closed (`started_processes`), with each one's executable name and creation time (`process_identity`, Win32
    through `ctypes`). The server writes them to `<work-dir>/mcp_started_processes/server_<pid>.json` while one runs.
    At shutdown (stdin closed, Ctrl+C, or a console control event) it kills, with `kill_process_tree` and without
    COM, each recorded process that still runs with the recorded name and creation time, and nothing else; the
    check guards against a process ID that Windows gave to a later process. At the next start it lists on stderr
    the recorded processes of ended servers that still run, and does not kill them.
  - Found in M4: the SDK's stdio client (`mcp/os/win32/utilities.py`) puts the server in a Windows Job Object with
    kill-on-close and, 2 s after closing stdin, terminates the job, which also ends a program the server started.
    Other clients may not do so, and the server does not rely on it: it kills the recorded instances first, as soon
    as stdin closes. The tests of the shutdown (`tests/test_mcp_started.py`, L3) remove the job, so that only the
    server's own shutdown can end the instance.
  - Known limit (accepted in the M4 review, 10 December 2026): a program between `CreateObject` and
    `_started_pid` (up to 10 s) is not yet recorded. If the server stops in that window, the first kill misses it.
    The second kill, after the bounded worker wait (`SHUTDOWN_WAIT_S`), catches it once `start()` has recorded it.
    Otherwise it is left running, as after a hard kill, but without a record to list at the next start.
- **The engineer's settings files.** Every instance the server starts writes its temporary model paths into the
  recent-file lists of `ETABS.ini` and `SAP2000v27.ini`, replacing the engineer's entries (`ROADMAP.md` §1b, item of
  1 December 2026). `preserved_settings_files` protects them only in tests. The same happens today when the agent
  or the studio runs `verify_with_csi`. It is the `ROADMAP.md` §1b P2 item "The recent-file lists in normal use"
  (Q9), not part of the MCP work.
- **Attaching without a process ID** attaches to the active instance. The binding of §2.5 refuses this when several
  instances run.

## 4. Toolsets

The engineer chooses one toolset per server process with `--toolset`. A client can list two server entries, one
per toolset. Toolsets are exclusive, so that the open-model tools and the solvers never act on the same project in
one conversation (P2). Each toolset is a tuple of tool names in `toolsets.py`.

| Toolset | Registry tools | Server tools |
|---|---|---|
| `assistant`: the open-model assistant (9 tools) | `import_open_model`, `import_open_results`, `check_model`, `describe_model`, `check_results`, `describe_results`, `export_model_check_report`, `describe_edits`, `select_objects` | `list_programs` |
| `design`: modeling, analysis, design, and exchange (39 tools) | `create_frame_model`, `create_model_from_plan_draft`, `create_project`, `inspect_project`, `set_project_units`, `modify_project`, `define_rigid_diaphragms`, `preliminary_sizing`, `apply_gravity_loads`, `apply_aci_stiffness_modifiers`, `apply_self_weight`, `set_seismic_criteria`, `apply_seismic_loads`, `apply_wind_loads`, `apply_roof_loads`, `distribute_area_loads`, `define_mass_source`, `define_modal_analysis`, `define_response_spectrum_analysis`, `delete_analysis_case`, `analysis_case_statuses`, `set_load_pattern_types`, `generate_load_combinations`, `select_design_combinations`, `validate_model`, `run_analysis`, `inspect_analysis_results`, `run_time_history`, `run_response_spectrum`, `inspect_dynamic_results`, `run_design`, `inspect_design_results`, `inspect_detailing_results`, `generate_drawings`, `import_from_sap2000`, `export_to_sap2000`, `import_from_etabs`, `export_to_etabs`, `verify_with_csi` | `save_project`, `open_project` |
| Not offered in v1 (5 tools) | `propose_fix`, `propose_frame_edit`, `propose_load_edit`, `propose_combination_edit`, `propose_undo` | |

9 + 39 + 5 = 53 registry tools. The three server tools bring `TOOL_CLASSES` to 56 entries. In v2 the five `propose_*` tools join `assistant`.

## 5. Tests

All tests of milestones M1 to M4 run in process: the SDK's in-memory client on the server object (SDK 2.x:
`Client(server)`, which replaces `create_connected_server_and_client_session` of SDK 1.x), with no network and no CSI
program. The CSI program is replaced by the existing fakes (`struct_agent.testing.edit_fakes`) or by a project read
from a CSI text file with its read report (`EtabsFileReader.read_project` and `read_report`, as used for the
measurements in §2.6). The tests are skipped with a stated reason when `mcp` is not installed.

| Test | What it checks |
|---|---|
| T1 tool list | Each toolset lists exactly the tools of §4. Each `inputSchema` equals the registry's `parameters`. The annotations follow §3.2. |
| T2 registry coverage (done in M0, `tests/test_mcp_toolsets.py`) | Every name of `get_tool_schemas()` is in exactly one toolset or on the not-offered list, and has a safety class. A new registry tool fails this test until it is placed. |
| T3 a call | `design`: `create_frame_model` and then `inspect_project` return the same JSON as `AgentRunner.apply_tool_call` with `serialize_tool_result`, including `defaults_applied`. |
| T4 a refusal | `apply_seismic_loads` without seismic criteria returns `isError: true` with the tool's `error_type` and message. An unknown argument gets the "did you mean" refusal. |
| T5 toolset enforcement | Calling `run_analysis` by name on an `assistant` server returns `tool_not_available`. |
| T6 size limit | `inspect_detailing_results` on the 4 × 4 × 8 frame of §2.6 returns `output_too_large`, the scalars, the kept lists, the omitted keys with counts, and a file in the work folder whose JSON equals the full result. A result under the limit is returned whole. |
| T7 stdout guard | A tool that calls `print` (monkeypatched) does not break the stream; the text appears on stderr. |
| T8 encoding | A result with `inf` and `nan` gives valid JSON. |
| T9 one thread | Every call runs on the same thread, which has COM initialized. Two concurrent calls run in order. |
| T10 progress and cancellation | A slow fake tool sends progress notifications with a token. A cancelled call's result is discarded, and the next result carries the host note. |
| T11 assistant on a read model | `check_model` and `describe_model` on the ETABS reference file through the server give the registry's results. `import_open_model` through a fake session sets the binding. |
| T12 binding | With two fake instances and no `process_id`, `import_open_model` is refused with the list. A later `select_objects` gets the bound process ID. Another process ID is refused. |
| T13 file policy | The server refuses to start without `--work-dir`, with a message on how to set it. An export outside the work folder, or onto a file the server did not write, is refused. A relative path resolves against `--work-dir`. |
| T14 prompts | Each toolset lists its prompt. `DEFAULT_SYSTEM_PROMPT` is unchanged (pinned hash). |
| T15 config | `--print-config --work-dir <folder> --toolset <name>` prints the interpreter's absolute path and the `-m` arguments; in a conda environment (`conda-meta` in `sys.prefix`), also the environment variables with the library folders on `PATH`; for an interpreter outside conda (monkeypatched `sys.prefix`), no environment variables. |
| T16 release build (build time, not in the fast suite) | The release's `python.exe`, started over stdio by the SDK's client in a subprocess, lists each toolset's tools and answers T3 and T4 as the source does. Its start-up time to the tool list is measured and stays under the shortest client start-up timeout recorded in §1.1. Each `.mcpb` passes the official `mcpb validate`, and the same tests run from the bundle unpacked as a client installs it, with the server started from the manifest's command (M5b). It is run on the user's managed computer, where new unsigned executables are refused (§1.3). |

Live tests, only with `pytest --csi` (rule 11: record the engineer's process IDs first, and touch none of them):

- L1: `assistant` on a SAP2000 27 and an ETABS 23 instance started by the test with a copy of a test model:
  `list_programs`, `import_open_model`, `check_model`, `import_open_results`, `check_results`, `select_objects`.
  The model file, the lock state, and the read-back are unchanged.
- L2: `verify_with_csi` through the server. No started instance is left. The engineer's instances still run.
- L3: shutdown of the server during `verify_with_csi` closes the started instance.
- L4 (M5): L1 and L2 repeated with the release, because comtypes generates its COM wrappers at run time and must be
  able to do so from the release folder.

## 6. Milestones

Each milestone ends with the fast suites of the packages it touches and of `struct_agent`. Only M2a changes agent tool
schemas and tool behaviour (the filters, P11, P12), so only M2a runs the oracle.

| Milestone | Content | Files | Tests |
|---|---|---|---|
| M0 Preparation (done 9 December 2026) | `_serialize_for_llm` made public as `serialize_tool_result`; `com_apartment`, `ProgramInstance`, `list_instances`, and `saved_model_file` moved from `struct_gui` to `struct_link.backends.csi.instances`; `toolsets.py` | `struct_agent/llm/runner.py`, `llm/__init__.py`, `mcp_server/toolsets.py`; `struct_link/backends/csi/instances.py`; `struct_gui/core/live_link.py`, `workers/task_runner.py`, `bridge/agent_worker.py`, `ui/assistant_window.py`; tests; changelogs; READMEs | `struct_agent/tests/test_mcp_toolsets.py`, `struct_link/tests/test_instances.py`; the `struct_agent`, `struct_link`, and `struct_gui` fast suites |
| M1 Server core (done 9 December 2026) | `mcp` pinned as the optional extra `struct_agent[mcp]`, installed in `structeng`; entry point; `--toolset` and `--work-dir` required; stdio; worker thread; tool list and calls from the registry; errors; serialization and encoding; stdout to stderr; annotations | `pyproject.toml`, `mcp_server/server.py`, `worker.py`, `output.py`, `__main__.py`, README, CHANGELOG | T1, T3, T4, T5, T7, T8, T9 (`tests/test_mcp_server.py`) |
| M2a Agent tools (done 9 December 2026; review follow-ups done 10 December 2026) | Filter arguments of the three inspectors, with defaults that fit the limit of §2.6; P11 (`run_analysis` validates the model) and P12 (`run_design` states the stiffness basis and warns for gross sections, §3.3); the agent, the studio, and the server get them alike; one oracle run and one entry in `research_paper/experiment_run.md` for all three | `tools/analysis.py`, `tools/design.py`, `llm/schemas.py`, `research_paper/experiment_run.md`; `struct_gui` only if it must show the new warnings | tests of the filters, P11, and P12; the `struct_agent` and `struct_gui` fast suites; the oracle |
| M2b Server output and files (done 10 December 2026) | Size limit and overflow file (§2.6); work folder and write policy (§2.5); `save_project`, `open_project`; the public record-file rule `tools.dynamics.is_record_file`; the runner hook `AgentRunner.add_host_tools` | `output.py`, `host_tools.py`, `work_folder.py`, `server.py`, `toolsets.py`; `tools/dynamics.py`, `llm/runner.py` | T6, T13 (`tests/test_mcp_server.py`), the mappings (`tests/test_mcp_toolsets.py`) |
| M3 Assistant toolset (done 10 December 2026) | `list_programs` and the binding; assistant prompt and `instructions`; `select_objects` | `host_tools.py`, `binding.py` (new), `server.py`, `toolsets.py`, `llm/prompts.py` (the shared lines as constants, and the new function) | T11, T12, T14 (`tests/test_mcp_assistant.py`); L1 (`tests/test_mcp_assistant_live.py`) |
| M4 Long calls (done 10 December 2026) | Progress notifications; cancellation (no response, queued calls removed, running calls finish, host notes); tracking and shutdown cleanup of started instances, the record file, and the listing at the next start | `worker.py`, `server.py`, `output.py`, `long_calls.py` (new), `started.py` (new); `struct_link/backends/csi/live_session.py`, `com.py` | T10 (`tests/test_mcp_long_calls.py`), `tests/test_mcp_started.py`, `struct_link/tests/test_started_processes.py`; L2, L3 (`tests/test_mcp_long_calls_live.py`) |
| M5 Windows release build (done 10 December 2026; split in the M4 review, 10 December 2026: **M5a** the dependency declarations, the build environment with its lock file, the release folder with the embeddable Python, `--print-config`, T15, T16 without the bundles, and L4, done 10 December 2026; **M5b** the two `.mcpb` bundles, their `user_config`, the licence texts, the version from the tag, and `mcpb validate`, done 10 December 2026, with the build output outside OneDrive and the third-party test suites pruned; T16 and L4 run from the unpacked bundles) | Complete dependency declarations in every package's `pyproject.toml` (today `struct_agent` declares only `struct_core`, `aci318`, `struct_draw`, and `fem2d`), so that a clean environment installs the server; a build environment (Python 3.11 venv, packages from PyPI wheels, not conda; the ten packages installed from their repositories, not editable) with a committed lock file; the release folder: the Python 3.11 embeddable distribution, its `._pth` file set to find the installed packages, and every package installed into it from the lock file (PyInstaller only as the fallback of §1.3); two `.mcpb` bundles of type `binary` (§1.3) that start the release's `python.exe -m struct_agent.mcp_server`, whose `user_config` asks for the work folder and passes it as `--work-dir`, packed and validated with the official `mcpb` tool (build time only); `--print-config` in both cases; the third-party licence texts in the bundle; no CSI file and nothing from `references/` in it; a version taken from the `struct_agent` release tag | `struct_agent/packaging/` (build script in Python, manifest template, lock file), `launch_config.py`, every package's `pyproject.toml`, READMEs, CHANGELOGs | T15, T16; L4 |
| M6 Smoke test in two clients (prepared 10 December 2026: the final build `0.0.0-dev.70+gae05b17` with T16 on both bundles, the README for engineers, the release version check, and the checklist `MCP_SMOKE_TEST.md`. Done 10 December 2026 with a reduced scope decided by the user: Claude Desktop with the design bundle (install, tool list, a normal call, refusals, a large result, `verify_with_csi`); the bundle's command ran as written, with no conda on its `PATH`. Deferred to `ROADMAP.md`: the assistant bundle in Claude Desktop, the ChatGPT desktop app, and the client-side checks of cancellation, progress, and a stop during a call) | README: installing the `.mcpb` in Claude Desktop, pointing other clients at the executable (Codex `config.toml`), the developer route, and the data note; smoke test by the user with the release build in Claude Desktop and in the ChatGPT desktop app, in a Codex session and an ordinary Chat session [O7] (both toolsets, a refusal, a large result, and `verify_with_csi` against the client's tool timeout), on a Windows computer without conda; ROADMAP mark | README, CHANGELOG, `ROADMAP.md` | the user's smoke-test record |

**Before a public release** (after M6, not part of v1's milestones): publish the bundles on the `struct_agent`
GitHub Releases page, then list the server in Claude's connector directory and the MCP registry, as [B1] is. The
release starts only the PSF-signed `python.exe` and our Python source, so no executable needs a certificate of
ours. Signing the bundles themselves (`mcpb sign`) is optional; it, and the certificate the PyInstaller fallback
would need, are the user's decision.

## 7. Decisions (answered 9 December 2026)

- **Q1. Scope and clients.** A local stdio server for any MCP client that starts one, with no client-specific code
  and no optional MCP feature carrying safety. Smoke tests in Claude Desktop and the ChatGPT desktop app (Codex and
  Chat sessions). The ChatGPT web chat, which reaches only remote servers, is a later option, with the costs of §1.2.
- **Q2.** `mcp` is installed at the start of M1, pinned, as the optional extra `struct_agent[mcp]`. The core install
  does not change.
- **Q3.** One toolset per server process. A user who wants two runs two servers.
- **Q4.** `select_objects` is offered in v1.
- **Q5.** `save_project` and `open_project` are server-only tools. The agent's tool list does not change.
- **Q6.** A 40 000-character limit, used only as a last resort; the inspectors return results that fit (Q10). Above
  the limit, the reply gives a summary, the path of the full result in the work folder, and the filter that would
  narrow it (§2.6).
- **Q7.** No default work folder. `--work-dir` is required; without it, the server refuses to start with a message
  that says how to set it. It never overwrites a file it did not write.
- **Q8.** `readOnlyHint: true` only for class R; class P gets `false`. The tools that replace the server's project
  get `destructiveHint: true` (§3.2, which adds `import_open_results` and `open_project` to the decision's list).
- **Q9.** Not part of MCP: `ROADMAP.md` §1b P2 item "The recent-file lists in normal use".
- **Q10.** The filter arguments of the three inspectors go into M2a, with the oracle and an entry in
  `research_paper/experiment_run.md`.
- **Q11.** No separate check of Antigravity CLI. It is one more stdio client.
- **Q12.** The command is `struct-agent-mcp`.
- **Q13.** P11 and P12 become tool behaviour in M2a, because the client's model never sees the system prompt and a
  changed agent result is not a reason to keep a rule as guidance. P11: `run_analysis` runs `validate_model` itself,
  refuses on errors, and reports the warnings. P12: `run_design` states the stiffness basis and whether moment
  magnification was applied, and warns for gross sections. ACI 318-25 §6.6.3.1.1 requires the section properties
  of Table 6.6.3.1.1(a) or (b) for factored-load analysis "unless a more rigorous analysis is used"; because such an
  analysis is allowed, the tool warns and does not refuse. The message is checked against the code text in M2a.
- **Q14. Distribution (9 December 2026).** Engineers get a Windows release: the PSF-signed Python embeddable
  distribution with every package installed into the release folder, packed as two `.mcpb` bundles of type
  `binary`, one per toolset, each asking for the work folder at install time (§1.3, M5). A PyInstaller executable
  was set aside because the user's managed computer refuses new unsigned executables (found in M1); it stays the
  fallback. Developers use the `structeng` command. PyPI is not needed; `ROADMAP.md` §8 keeps PyPI releases at P2.
- **M1 questions (answered 9 December 2026).** A missing `--work-dir` folder is refused, not created (no hidden
  action). The worker is a dedicated thread inside `com_apartment`, not a `ThreadPoolExecutor`, because an
  initializer cannot uninitialize COM (§2.4). The README's client configuration uses `python.exe -m`, which runs on
  computers that refuse new unsigned executables.
