"""
The two ``.mcpb`` bundles of the release (``MCP_PLAN.md`` §1.3 and §6, milestone M5b): ``struct-agent-assistant.mcpb``
and ``struct-agent-design.mcpb``, of server type ``binary``, each the release folder with a ``manifest.json`` that
starts the release's ``python.exe -m struct_agent.mcp_server`` with one toolset and the work folder the engineer
chooses at install time.

The manifest follows the MCPB manifest specification, version 0.3 ("Current version: 0.3", last updated 2 December
2025), https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md, read 10 December 2026. The bundles are
validated, packed, and unpacked with the official CLI, ``@anthropic-ai/mcpb`` (CLI.md of the same repository), pinned
with its whole dependency tree in ``mcpb-cli/package-lock.json`` and installed by ``npm ci`` into the build output
folder (build time only; never shipped). It needs Node.js 18 or later.

Standard library only: the build's base interpreter runs this module.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from release_checks import BuildError, check_release_folder, git

HERE = Path(__file__).resolve().parent
MCPB_CLI = HERE / "mcpb-cli"  # package.json and package-lock.json of the pinned CLI
MCPB_SCRIPT = Path("node_modules") / "@anthropic-ai" / "mcpb" / "dist" / "cli" / "cli.js"
# mcpb 2.1.2 depends on commander 13 and @inquirer/prompts 6, which declare "node": ">=18" (npm view, 10 December 2026)
MIN_NODE_MAJOR = 18
MANIFEST_VERSION = "0.3"
WORK_FOLDER_KEY = "work_dir"
# A release tag of struct_agent: v<MAJOR>.<MINOR>.<PATCH>, as semver writes the numbers (no leading zeros). The paper
# tags (v2.1-paper and the others) are not release tags.
RELEASE_TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
# The two bundles (§1.3: one per toolset, because a server process has one toolset, Q3)
BUNDLES: Dict[str, Dict[str, str]] = {
    "assistant": {
        "display_name": "struct_agent assistant (SAP2000 and ETABS)",
        "description": "Reads and checks the model that the engineer has open in SAP2000 or ETABS, without changing "
                       "it.",
    },
    "design": {
        "display_name": "struct_agent design",
        "description": "Modeling, analysis, ACI 318 design, drawings, and SAP2000 or ETABS exchange on the server's "
                       "own project.",
    },
}


def bundle_name(toolset: str) -> str:
    return f"struct-agent-{toolset}"


# The version ---------------------------------------------------------------------------------------------------

def bundle_version(repo: Path) -> str:
    """The bundles' semver version, from the release tags of the git repository ``repo`` (struct_agent):

    - HEAD carries a release tag ``vX.Y.Z``: ``X.Y.Z``;
    - otherwise a development build after the highest release tag ``vX.Y.Z`` that HEAD contains, ``N`` commits
      later: ``X.Y.(Z+1)-dev.N+g<commit>``, which semver orders after ``X.Y.Z`` and before ``X.Y.(Z+1)``;
    - no release tag at all: ``0.0.0-dev.N+g<commit>``, with ``N`` the number of commits of HEAD.

    ``<commit>`` is the abbreviated commit of HEAD. The build never creates, moves, or deletes a tag."""
    tag = release_tag_at_head(repo)
    if tag is not None:
        return ".".join(str(n) for n in _release_numbers(tag))
    commit = git(repo, "rev-parse", "--short=7", "HEAD").strip()
    reachable = [t for t in git(repo, "tag", "--merged", "HEAD").split() if RELEASE_TAG.fullmatch(t)]
    if not reachable:
        count = git(repo, "rev-list", "--count", "HEAD").strip()
        return f"0.0.0-dev.{count}+g{commit}"
    latest = max(reachable, key=_release_numbers)
    major, minor, patch = (int(n) for n in _release_numbers(latest))
    count = git(repo, "rev-list", "--count", f"{latest}..HEAD").strip()
    return f"{major}.{minor}.{patch + 1}-dev.{count}+g{commit}"


def release_tag_at_head(repo: Path) -> Optional[str]:
    """The highest release tag ``vX.Y.Z`` on HEAD of ``repo``, or ``None`` for a development build."""
    at_head = [t for t in git(repo, "tag", "--points-at", "HEAD").split() if RELEASE_TAG.fullmatch(t)]
    return max(at_head, key=_release_numbers) if at_head else None


def check_release_version(repo: Path, declared: str) -> None:
    """At a release tag ``vX.Y.Z`` on HEAD of ``repo``, refuse a tag whose ``X.Y.Z`` is not ``declared``, the
    ``project.version`` of the repository's ``pyproject.toml``, written exactly so. A development build (no release
    tag on HEAD) is not checked."""
    tag = release_tag_at_head(repo)
    if tag is not None and tag[1:] != declared:
        raise BuildError(f"HEAD of {repo} carries the release tag {tag}, but pyproject.toml declares version "
                         f"{declared!r}. Set project.version to {tag[1:]!r} and commit it before tagging; the build "
                         f"never moves a tag.")


def _release_numbers(tag: str):
    return tuple(int(n) for n in RELEASE_TAG.fullmatch(tag).groups())


# The manifest --------------------------------------------------------------------------------------------------

def bundle_manifest(toolset: str, version: str, author: str, licence: str) -> Dict[str, Any]:
    """The ``manifest.json`` of the bundle of ``toolset``. The command is the release's ``python.exe`` at the bundle's
    root (``${__dirname}``, the folder the client unpacked the bundle into); the work folder is the ``user_config``
    entry ``work_dir``, a directory the engineer must choose at install time, with nothing preselected (Q7)."""
    return {
        "manifest_version": MANIFEST_VERSION,
        "name": bundle_name(toolset),
        "display_name": BUNDLES[toolset]["display_name"],
        "version": version,
        "description": BUNDLES[toolset]["description"],
        "author": {"name": author},
        "license": licence,
        "server": {
            "type": "binary",
            "entry_point": "python.exe",
            "mcp_config": {
                "command": "${__dirname}/python.exe",
                "args": ["-m", "struct_agent.mcp_server", "--toolset", toolset,
                         "--work-dir", "${user_config." + WORK_FOLDER_KEY + "}"],
            },
        },
        "user_config": {
            WORK_FOLDER_KEY: {
                "type": "directory",
                "title": "Work folder",
                "description": "An existing folder for the files the server reads and writes (projects, exports, "
                               "reports, and results too large for the chat). There is no default folder.",
                "required": True,
            },
        },
        "compatibility": {"platforms": ["win32"]},
    }


# The official CLI ----------------------------------------------------------------------------------------------

class McpbCli:
    """The pinned ``mcpb`` CLI, run by ``node``."""

    def __init__(self, node: Path, script: Path) -> None:
        self.node, self.script = node, script

    def __call__(self, *args: Any) -> str:
        command = [str(self.node), str(self.script), *(str(a) for a in args)]
        print("+ mcpb", " ".join(command[2:]), flush=True)
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
        if done.returncode != 0:
            raise BuildError(f"mcpb {args[0]} failed ({done.returncode}):\n{done.stdout[-4000:]}\n"
                             f"{done.stderr[-4000:]}")
        return done.stdout


def find_node(node: Optional[Path]) -> Path:
    """``node`` (the ``--node`` argument) or the ``node`` on ``PATH``; refuses one older than
    :data:`MIN_NODE_MAJOR` or without its ``npm`` (``node_modules/npm/bin/npm-cli.js`` next to it)."""
    found = node if node is not None else shutil.which("node")
    if found is None:
        raise BuildError(f"Node.js was not found on PATH. The mcpb CLI needs Node.js {MIN_NODE_MAJOR} or later; "
                         f"pass --node <path of node.exe>.")
    found = Path(found).resolve()
    done = subprocess.run([str(found), "--version"], capture_output=True, text=True, check=False)
    major = re.fullmatch(r"v(\d+)\.\d+\.\d+", done.stdout.strip())
    if done.returncode != 0 or major is None or int(major.group(1)) < MIN_NODE_MAJOR:
        raise BuildError(f"{found} is Node.js {done.stdout.strip() or '(no version)'}; the mcpb CLI needs Node.js "
                         f"{MIN_NODE_MAJOR} or later. Pass --node <path of node.exe>.")
    if not npm_script(found).is_file():
        raise BuildError(f"npm was not found next to {found} ({npm_script(found)}).")
    print(f"Node.js {done.stdout.strip()} at {found}", flush=True)
    return found


def npm_script(node: Path) -> Path:
    return node.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"


def npm(node: Path, cwd: Path, *args: str) -> None:
    command = [str(node), str(npm_script(node)), *args, "--ignore-scripts", "--no-audit", "--no-fund"]
    print("+ npm", " ".join(command[2:]), flush=True)
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False)
    if done.returncode != 0:
        raise BuildError(f"npm {args[0]} failed ({done.returncode}):\n{done.stdout[-4000:]}\n{done.stderr[-4000:]}")


def install_cli(node: Path, build: Path) -> McpbCli:
    """Install the pinned CLI into ``build/mcpb-cli`` with ``npm ci`` (exact versions and integrity hashes of
    ``package-lock.json``; no install scripts run)."""
    folder = build / "mcpb-cli"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(MCPB_CLI / name, folder / name)
    npm(node, folder, "ci")
    cli = McpbCli(node, folder / MCPB_SCRIPT)
    print(f"mcpb {cli('--version').strip()} with Node.js at {node}", flush=True)
    return cli


def lock_cli(node: Path) -> None:
    """Refresh ``mcpb-cli/package-lock.json`` from ``package.json`` (the version is pinned there)."""
    npm(node, MCPB_CLI, "install", "--package-lock-only")


# Packing -------------------------------------------------------------------------------------------------------

def _files(folder: Path) -> List[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def pack_bundles(cli: McpbCli, release: Path, build: Path, version: str, author: str, licence: str,
                 references: Sequence[Path]) -> Dict[str, Any]:
    """Write each bundle's manifest into the release folder, validate it, and pack the folder into
    ``build/bundles/<name>.mcpb``; then unpack each bundle with the CLI and refuse one whose files are not exactly the
    release's and its manifest (the CLI's default exclusions), or that fails :func:`check_release_folder`."""
    out = build / "bundles"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    expected = _files(release) + ["manifest.json"]
    record: Dict[str, Any] = {"version": version, "manifest_version": MANIFEST_VERSION,
                              "mcpb_cli": {"node": str(cli.node), "script": str(cli.script)}, "bundles": {}}
    for toolset in BUNDLES:
        manifest = bundle_manifest(toolset, version, author, licence)
        bundle = out / f"{bundle_name(toolset)}.mcpb"
        manifest_path = release / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        try:
            cli("validate", manifest_path)
            cli("pack", release, bundle)
        finally:
            manifest_path.unlink()
        unpacked = build / "bundle-check" / toolset
        if unpacked.exists():
            shutil.rmtree(unpacked)
        cli("unpack", bundle, unpacked)
        found = _files(unpacked)
        if found != sorted(expected):
            missing, extra = sorted(set(expected) - set(found)), sorted(set(found) - set(expected))
            raise BuildError(f"{bundle.name} does not hold exactly the release and its manifest: missing "
                             f"{missing[:20]}, extra {extra[:20]}")
        check_release_folder(unpacked, references)
        shutil.rmtree(unpacked)
        data = bundle.read_bytes()
        record["bundles"][toolset] = {"file": bundle.name, "bytes": len(data), "files": len(found),
                                      "sha256": hashlib.sha256(data).hexdigest(), "manifest": manifest}
    (build / "bundle-check").rmdir()  # empty: each bundle's folder was removed after its check
    (out / "bundles.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record
