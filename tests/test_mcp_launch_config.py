"""
T15 (``MCP_PLAN.md`` §5, milestone M5a): ``--print-config --work-dir <folder> --toolset <name>`` prints the
interpreter's absolute path and the ``-m`` arguments; in a conda environment (``conda-meta`` in ``sys.prefix``), also
``PATH`` with the environment's folders; for an interpreter outside conda, no environment variable. The printed
configuration of the running interpreter starts the server.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from struct_agent.mcp_server import server
from struct_agent.mcp_server.toolsets import TOOLSETS


def _printed(capsys, *argv: str) -> dict:
    assert server.main(list(argv)) == 0
    out = capsys.readouterr().out
    return json.loads(out)


@pytest.mark.skipif(sys.platform != "win32", reason="the conda folders are those of a Windows environment")
def test_a_conda_interpreter_gets_path_with_the_environment_folders(tmp_path, monkeypatch, capsys) -> None:
    prefix = tmp_path / "envs" / "structeng"
    (prefix / "conda-meta").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "executable", str(prefix / "python.exe"))
    config = _printed(capsys, "--print-config", "--work-dir", str(work), "--toolset", "assistant")
    e = str(prefix)
    assert config == {
        "command": e + "\\python.exe",
        "args": ["-m", "struct_agent.mcp_server", "--toolset", "assistant", "--work-dir", str(work.resolve())],
        "env": {"PATH": f"{e};{e}\\Library\\mingw-w64\\bin;{e}\\Library\\usr\\bin;{e}\\Library\\bin;{e}\\Scripts"},
    }


def test_an_interpreter_outside_conda_gets_no_environment_variable(tmp_path, monkeypatch, capsys) -> None:
    release = tmp_path / "struct-agent-release"
    release.mkdir()
    monkeypatch.setattr(sys, "prefix", str(release))
    monkeypatch.setattr(sys, "executable", str(release / "python.exe"))
    config = _printed(capsys, "--toolset", "design", "--work-dir", str(tmp_path), "--print-config")
    assert config == {
        "command": str(release / "python.exe"),
        "args": ["-m", "struct_agent.mcp_server", "--toolset", "design", "--work-dir", str(tmp_path.resolve())],
        "env": {},
    }


@pytest.mark.parametrize("argv, missing", [
    (["--print-config", "--toolset", "design"], "--work-dir is required"),
    (["--print-config", "--work-dir", "."], "--toolset is required"),
])
def test_print_config_needs_both_arguments(argv, missing, capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        server.main(argv)
    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and missing in captured.err


def test_print_config_writes_only_the_json_to_stdout_and_starts_nothing(tmp_path) -> None:
    done = subprocess.run([sys.executable, "-m", "struct_agent.mcp_server", "--print-config", "--toolset", "design",
                           "--work-dir", str(tmp_path)], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    config = json.loads(done.stdout)
    assert config["command"] == str(Path(sys.executable).absolute())
    assert not (tmp_path / "mcp_started_processes").exists() and list(tmp_path.iterdir()) == []


def test_the_printed_configuration_starts_the_server(tmp_path) -> None:
    """The client starts the printed command with the printed environment on top of its own, which replaces
    ``PATH``: in ``structeng``, the five folders are enough to import every package."""
    pytest.importorskip("mcp", reason="the optional extra struct_agent[mcp] is not installed")
    import anyio
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters, stdio_client

    done = subprocess.run([sys.executable, "-m", "struct_agent.mcp_server", "--print-config", "--toolset",
                           "assistant", "--work-dir", str(tmp_path)], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)
    config = json.loads(done.stdout)
    params = StdioServerParameters(command=config["command"], args=config["args"], env=config["env"] or None)

    async def names() -> list:
        with anyio.fail_after(120), open(tmp_path / "stderr.txt", "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                return [tool.name for tool in (await client.list_tools()).tools]

    assert sorted(anyio.run(names)) == sorted(TOOLSETS["assistant"])
