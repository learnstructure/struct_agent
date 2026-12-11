"""
T16 (``MCP_PLAN.md`` §5, milestones M5a and M5b): the release folder that ``packaging/build_release.py build`` made,
run only with ``pytest --release <folder>`` (build time, not in the fast suite). With ``--release <name>.mcpb`` the
same tests run from the folder the bundle unpacks into (the ``release_folder`` fixture unpacks and validates it with
the official ``mcpb`` CLI), and the server also starts from the bundle manifest's command and arguments.

The release's ``python.exe`` is started over stdio by the SDK's client, as ``python.exe -m struct_agent.mcp_server``,
in an environment without a conda folder on ``PATH`` and without ``PYTHONHOME`` or ``PYTHONPATH``. It lists each
toolset's tools as the source does, and answers T3 (``create_frame_model``, then ``inspect_project``) and T4 (a tool
refusal and an unknown argument) as the source does. Its start-up time to the tool list is measured and must stay
under the shortest client start-up timeout of §1.1: Codex's ``startup_timeout_sec``, default 10 s [O5].

Run it on the user's managed computer, which refuses new unsigned executables (§1.3).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

pytest.importorskip("mcp", reason="the SDK's client and the source server need the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from struct_agent.mcp_server.server import ToolHost  # noqa: E402
from struct_agent.mcp_server.toolsets import TOOLSETS  # noqa: E402

from test_mcp_server import FRAME, run_client  # noqa: E402

pytestmark = pytest.mark.release
SHORTEST_STARTUP_TIMEOUT_S = 10.0  # MCP_PLAN.md §1.1 [O5]: Codex startup_timeout_sec, default 10 s
CALLS: List[Tuple[str, Dict[str, Any]]] = [
    ("create_frame_model", FRAME),                    # T3
    ("inspect_project", {}),                          # T3
    ("apply_lateral_loads", {}),                      # T4: no seismic criteria
    ("create_frame_model", {**FRAME, "num_bay": 2}),  # T4: an unknown argument
]

_spec = importlib.util.spec_from_file_location(
    "_release_checks", Path(__file__).resolve().parents[1] / "packaging" / "release_checks.py")
release_checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_checks)


def _environment() -> Dict[str, str]:
    env, removed = release_checks.clean_environment(dict(os.environ))
    assert not any(k.upper() in ("PYTHONHOME", "PYTHONPATH") for k in env)
    path = next(v for k, v in env.items() if k.upper() == "PATH")
    assert not any(release_checks.inside_conda(Path(f)) for f in path.split(os.pathsep) if f)
    print(f"PATH folders removed: {removed}")
    return env


def _params(release: Path, toolset: str, work: Path) -> StdioServerParameters:
    return StdioServerParameters(command=str(release / "python.exe"),
                                 args=["-m", "struct_agent.mcp_server", "--toolset", toolset, "--work-dir", str(work)],
                                 env=_environment(), cwd=str(work))


def _tool_record(tools) -> Dict[str, Any]:
    return {t.name: (t.description, t.input_schema, t.annotations.model_dump()) for t in tools}


def test_t16_the_release_interpreter_runs_from_the_release_folder(release_folder, tmp_path) -> None:
    probe = ("import json, sys, struct_agent, mcp; print(json.dumps({'executable': sys.executable, 'path': sys.path, "
             "'isolated': sys.flags.isolated, 'struct_agent': struct_agent.__file__, 'mcp': mcp.__file__}))")
    done = subprocess.run([str(release_folder / "python.exe"), "-c", probe], capture_output=True, text=True,
                          env=_environment(), cwd=tmp_path, timeout=120)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert Path(found["executable"]) == release_folder / "python.exe"
    assert all(Path(p).is_relative_to(release_folder) for p in found["path"]), found["path"]
    assert all(Path(found[m]).is_relative_to(release_folder / "Lib" / "site-packages") for m in ("struct_agent", "mcp"))
    assert found["isolated"] == 1  # the ._pth file: PYTHON* variables and the user's site-packages are ignored


@pytest.mark.parametrize("toolset", ["assistant", "design"])
def test_t16_the_release_lists_each_toolsets_tools_as_the_source_within_the_startup_timeout(
        release_folder, tmp_path, toolset) -> None:
    async def listed():
        started = time.perf_counter()
        with anyio.fail_after(120), open(tmp_path / "stderr.txt", "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(_params(release_folder, toolset, tmp_path), errlog=errlog)) as client:
                tools = (await client.list_tools()).tools
                return tools, time.perf_counter() - started

    tools, elapsed = anyio.run(listed)
    host = ToolHost(toolset, tmp_path)
    try:
        source = run_client(host, lambda client: client.list_tools()).tools
    finally:
        host.close()
    assert sorted(t.name for t in tools) == sorted(TOOLSETS[toolset])
    assert _tool_record(tools) == _tool_record(source)
    print(f"T16 {toolset}: {len(tools)} tools; start-up to the tool list {elapsed:.2f} s "
          f"(shortest client start-up timeout {SHORTEST_STARTUP_TIMEOUT_S:.0f} s)")
    assert elapsed < SHORTEST_STARTUP_TIMEOUT_S


def test_t16_the_bundle_starts_its_toolset_as_its_manifest_says(release_folder, tmp_path) -> None:
    """M5b: on an unpacked bundle (``--release <name>.mcpb``), the server starts from the manifest's command and
    arguments, with ``${__dirname}`` and ``${user_config.work_dir}`` replaced as the MCPB specification states, and
    lists its toolset's tools within the start-up timeout."""
    if not (release_folder / "manifest.json").is_file():
        pytest.skip("Not an unpacked bundle; run pytest --release <name>.mcpb")
    manifest = json.loads((release_folder / "manifest.json").read_text(encoding="utf-8"))
    built = json.loads((release_folder / "build_manifest.json").read_text(encoding="utf-8"))
    config = manifest["server"]["mcp_config"]
    toolset = config["args"][config["args"].index("--toolset") + 1]
    assert (manifest["name"], manifest["version"], manifest["server"]["type"], manifest["compatibility"]) == (
        f"struct-agent-{toolset}", built["version"], "binary", {"platforms": ["win32"]})
    work = tmp_path / "work"
    work.mkdir()
    values = {"${__dirname}": str(release_folder), "${user_config.work_dir}": str(work)}
    command, args = config["command"], list(config["args"])
    for variable, value in values.items():
        command, args = command.replace(variable, value), [a.replace(variable, value) for a in args]
    assert "${" not in command + "".join(args) and Path(command) == release_folder / "python.exe"

    async def listed():
        started = time.perf_counter()
        params = StdioServerParameters(command=command, args=args, env=_environment(), cwd=str(tmp_path))
        with anyio.fail_after(120), open(tmp_path / "stderr.txt", "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                return (await client.list_tools()).tools, time.perf_counter() - started

    tools, elapsed = anyio.run(listed)
    assert sorted(t.name for t in tools) == sorted(TOOLSETS[toolset])
    print(f"T16 bundle {manifest['name']} {manifest['version']}: {len(tools)} tools; start-up to the tool list "
          f"{elapsed:.2f} s (shortest client start-up timeout {SHORTEST_STARTUP_TIMEOUT_S:.0f} s)")
    assert elapsed < SHORTEST_STARTUP_TIMEOUT_S


def _replies(client_factory) -> List[Dict[str, Any]]:
    async def body(client):
        return [await client.call_tool(name, dict(arguments)) for name, arguments in CALLS]

    return [{"is_error": r.is_error, "text": [c.text for c in r.content], "structured": r.structured_content}
            for r in client_factory(body)]


def test_t16_the_release_answers_t3_and_t4_as_the_source(release_folder, tmp_path) -> None:
    def release(body):
        async def go():
            with anyio.fail_after(300), open(tmp_path / "stderr.txt", "w", encoding="utf-8") as errlog:
                async with Client(stdio_client(_params(release_folder, "design", tmp_path), errlog=errlog)) as client:
                    return await body(client)
        return anyio.run(go)

    host = ToolHost("design", tmp_path)
    try:
        source = _replies(lambda body: run_client(host, body))
    finally:
        host.close()
    released = _replies(release)
    assert [r["is_error"] for r in released] == [False, False, True, True]
    assert released == source
    assert released[0]["structured"]["data"]["defaults_applied"]
    assert released[3]["structured"]["error"]["error_type"] == "invalid_arguments"
    assert "'num_bay' (did you mean 'num_bays'?)" in released[3]["structured"]["error"]["message"]
