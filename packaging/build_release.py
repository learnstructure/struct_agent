"""
Build the Windows release folder of the MCP server (``MCP_PLAN.md`` §1.3 and §6, milestone M5a): the Python
embeddable distribution from python.org, whose ``python.exe`` is signed by the Python Software Foundation, with every
package installed into it, so that a client starts ``python.exe -m struct_agent.mcp_server`` without conda.

    python struct_agent/packaging/build_release.py lock --out <folder>    # refresh the lock files (PyPI, npm)
    python struct_agent/packaging/build_release.py build --out <folder>   # build <folder>/release and the bundles

Run it with a CPython 3.11 for Windows x64 (the ``structeng`` interpreter, with its library folders on ``PATH``).
That interpreter only creates the build environment, ``<folder>/venv``: a venv whose build tools (pip, setuptools,
wheel) come from PyPI wheels pinned with hashes in ``build-tools.lock.txt``. Nothing is taken from conda. The output
folder is required, has no default, and must not be inside a OneDrive folder (M5b). The bundles need Node.js 18 or
later (``node`` on ``PATH``, or ``--node``) for the pinned ``mcpb`` CLI (``release_bundles.py``).

``build``:
1. refuses an output folder inside OneDrive and a package repository with uncommitted changes, records each commit,
   refuses a release tag on struct_agent's HEAD that differs from its ``pyproject.toml`` version
   (``release_bundles.check_release_version``), and takes the bundles' version from struct_agent's release tags
   (``release_bundles.bundle_version``); it prints the path and version of the Node.js it uses;
2. downloads the embeddable distribution (or reuses the download), checks its size and the MD5 that python.org
   publishes and the SHA-256 recorded here, and checks the Authenticode signature of its executables;
3. installs every third-party wheel from ``release.lock.txt`` with ``--require-hashes``, and the nine packages as
   wheels built from their folders (not editable), into ``release/Lib/site-packages``, and sets the ``._pth`` file;
4. checks that the installed distributions satisfy every declared requirement, removes the paths of
   ``release_contents.PRUNE`` and the console launchers that pip writes (new unsigned executables), gathers the
   licence texts into ``release/licenses`` (``release_contents.collect_licences``), compiles the bytecode (unchecked
   hash-based ``.pyc`` files, PEP 552, because a client unpacks the bundle with new file times), and imports the
   server and pywin32 with the release's ``python.exe`` in a clean environment;
5. refuses a release folder with a CSI model file or anything from a ``references`` folder, and writes
   ``build_manifest.json``;
6. packs the two ``.mcpb`` bundles into ``<folder>/bundles`` with the official CLI, unpacks each, and refuses one that
   does not hold exactly the release and its manifest or that fails the checks of step 5 (``bundles.json`` records
   them).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))  # release_checks.py, next to this file
from release_bundles import (  # noqa: E402
    bundle_version,
    check_release_version,
    find_node,
    install_cli,
    lock_cli,
    pack_bundles,
)
from release_checks import (  # noqa: E402
    BuildError,
    check_output_folder,
    check_release_folder,
    check_repositories,
    clean_environment,
    reference_folders,
)
from release_contents import collect_licences, prune  # noqa: E402

HERE = Path(__file__).resolve().parent
SOURCE_ROOT = HERE.parent.parent  # the workspace that holds the package repositories
PACKAGES = ("struct_core", "struct_load", "fem2d", "fem3d", "structdyn", "aci318", "struct_draw", "struct_link",
            "struct_agent")
ROOT_REQUIREMENT = "struct_agent[mcp]"  # what the release must satisfy
BUILD_TOOLS = ("pip", "setuptools", "wheel")
BUILD_TOOLS_LOCK = HERE / "build-tools.lock.txt"
RELEASE_LOCK = HERE / "release.lock.txt"

# Python 3.11.9 is the last 3.11 release with Windows binaries (python.org, "Python 3.11.18": "Regular bugfix updates
# and binary installers ended with Python 3.11.9"). python.org publishes its size and MD5 (release page and the
# release_file API, read 10 December 2026) but no SHA-256 (the API's sha256_sum is empty). The SHA-256 below was
# computed from the download of 10 December 2026 after its size and MD5 matched python.org and python.exe,
# pythonw.exe, and python311.dll were validly signed by the PSF; it pins that file from now on.
EMBED_URL = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
EMBED_SIZE = 11_249_023
EMBED_MD5 = "6d9aa08531d48fcc261ba667e2df17c4"
EMBED_SHA256 = "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"
EMBED_VERSION = "3.11.9"
# Python's licence for the release's licence index: the PSF licence (SPDX PSF-2.0) in the distribution's LICENSE.txt
PYTHON_LICENCE = (EMBED_VERSION, "PSF-2.0", "LICENSE.txt")
SIGNED = ("python.exe", "pythonw.exe", "python311.dll")
SIGNER = "Python Software Foundation"
# The ._pth file: the standard library zip, the folder of python.exe, the installed packages, and site, which also
# processes the .pth files of site-packages (pywin32's adds its folders and DLL directory)
PTH_NAME = "python311._pth"
PTH_TEXT = "python311.zip\n.\nLib\\site-packages\nimport site\n"
# Executables the release may hold besides those of the distribution: none of them is ever started by the server
KEEP_EXECUTABLES = {"python.exe", "pythonw.exe"}


def run(command: Sequence[str], **kwargs: Any) -> str:
    """Run ``command``; a failure is a :class:`BuildError` with its output. Returns stdout."""
    print("+", " ".join(str(c) for c in command), flush=True)
    done = subprocess.run([str(c) for c in command], capture_output=True, text=True, check=False, **kwargs)
    if done.returncode != 0:
        raise BuildError(f"{command[0]} exited with {done.returncode}:\n{done.stdout[-4000:]}\n{done.stderr[-4000:]}")
    return done.stdout


def check_base_interpreter() -> None:
    if sys.version_info[:2] != (3, 11) or sys.platform != "win32" or platform.machine().lower() not in ("amd64",
                                                                                                         "x86_64"):
        raise BuildError(f"Run the build with CPython 3.11 for Windows x64; this is {sys.version} on "
                         f"{sys.platform} {platform.machine()}.")


def venv_python(build: Path, fresh: bool) -> Path:
    """The build environment's interpreter, created if missing (or recreated with ``fresh``), with the build tools
    of ``build-tools.lock.txt`` when that file exists."""
    venv = build / "venv"
    if fresh and venv.exists():
        shutil.rmtree(venv)
    if not venv.exists():
        run([sys.executable, "-m", "venv", venv])
        if BUILD_TOOLS_LOCK.exists():
            run([venv / "Scripts" / "python.exe", "-m", "pip", "install", "--require-hashes", "--no-deps",
                 "--only-binary=:all:", "-r", BUILD_TOOLS_LOCK])
    return venv / "Scripts" / "python.exe"


# Lock -----------------------------------------------------------------------------------------------------------

def pip_lock(python: Path, cwd: Path, *args: str) -> Dict[str, Any]:
    """``pip lock`` (PEP 751) of ``args``, read from stdout. pip records a local package folder relative to the lock
    file's folder, or to the working folder for stdout, so ``cwd`` must hold every local folder of ``args``."""
    return tomllib.loads(run([python, "-m", "pip", "lock", "--quiet", "--only-binary=:all:", "-o", "-", *args],
                             cwd=cwd))


def lock_requirements(data: Dict[str, Any], header: str) -> str:
    """A requirements file (``name==version --hash=sha256:...``) from a ``pip lock`` result, for the PyPI wheels
    only; a local package folder of the lock is left out (it is built by the build). A package without a wheel is
    refused: the release installs wheels only."""
    lines = [header]
    for package in sorted(data["packages"], key=lambda p: p["name"].lower()):
        if "directory" in package:
            continue
        if "wheels" not in package:
            raise BuildError(f"{package['name']} {package.get('version')} has no wheel in the lock; the release "
                             f"installs wheels only.")
        hashes = sorted(w["hashes"]["sha256"] for w in package["wheels"])
        lines.append(f"{package['name']}=={package['version']} \\\n" +
                     " \\\n".join(f"    --hash=sha256:{h}" for h in hashes))
    return "\n".join(lines) + "\n"


def base_constraints(build: Path) -> Path:
    """A constraints file with the version of every distribution installed in the base interpreter (``structeng``),
    the nine packages and the build tools excepted, so that the release runs the library versions that the packages'
    test suites run. A distribution the release does not need is ignored by pip."""
    skip = {p.replace("_", "-") for p in PACKAGES} | {"pip", "setuptools", "wheel"}
    pins = sorted({f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()
                   if d.metadata["Name"].lower().replace("_", "-") not in skip}, key=str.lower)
    path = build / "base-constraints.txt"
    path.write_text("\n".join(pins) + "\n", encoding="utf-8")
    return path


def lock(root: Path, build: Path, node: Optional[Path]) -> None:
    """Refresh both lock files with ``pip lock`` (PEP 751) in the build environment; the release's versions follow
    the base interpreter's (:func:`base_constraints`). Then refresh the mcpb CLI's ``package-lock.json``."""
    node = find_node(node)
    python = venv_python(build, fresh=True)
    # The pip that venv bundles may predate pip lock (pip 25.1); the lock's own pip is pinned below
    run([python, "-m", "pip", "install", "--upgrade", "--only-binary=:all:", "pip"])
    pip_version = run([python, "-m", "pip", "--version"]).split()[1]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    note = f"# Generated by build_release.py lock with pip {pip_version} ({stamp}). Do not edit by hand."
    tools = pip_lock(python, build, *BUILD_TOOLS)
    BUILD_TOOLS_LOCK.write_text(lock_requirements(tools, note), encoding="utf-8")
    python = venv_python(build, fresh=True)  # now with the locked build tools
    release = pip_lock(python, root, "--no-build-isolation", "-c", str(base_constraints(build)),
                       *[f"./{p}" for p in PACKAGES if p != "struct_agent"], "./struct_agent[mcp]")
    RELEASE_LOCK.write_text(lock_requirements(release, note + f"\n# The third-party wheels of {ROOT_REQUIREMENT} "
                                                          f"for CPython 3.11 on Windows x64, at the versions of the "
                                                          f"base interpreter (the environment "
                                                          f"{Path(sys.prefix).name!r}) where it has them."),
                            encoding="utf-8")
    lock_cli(node)
    print(f"Wrote {BUILD_TOOLS_LOCK.name}, {RELEASE_LOCK.name}, and mcpb-cli/package-lock.json.")


# Embeddable Python ------------------------------------------------------------------------------------------------

def embeddable_zip(build: Path) -> Path:
    """The embeddable distribution, downloaded once into ``build/downloads``, checked every time."""
    path = build / "downloads" / EMBED_URL.rsplit("/", 1)[1]
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {EMBED_URL}", flush=True)
        with urllib.request.urlopen(EMBED_URL, timeout=120) as response:
            partial = path.with_suffix(".partial")
            partial.write_bytes(response.read())
            partial.replace(path)
    data = path.read_bytes()
    found = (len(data), hashlib.md5(data).hexdigest(), hashlib.sha256(data).hexdigest())
    if found != (EMBED_SIZE, EMBED_MD5, EMBED_SHA256):
        raise BuildError(f"{path} does not match python.org: size, MD5, SHA-256 are {found}, expected "
                         f"{(EMBED_SIZE, EMBED_MD5, EMBED_SHA256)}. Delete it and build again.")
    return path


def check_signatures(folder: Path) -> Dict[str, str]:
    """The Authenticode status and signer of each file of :data:`SIGNED` (PowerShell ``Get-AuthenticodeSignature``);
    refuses any that is not validly signed by the Python Software Foundation."""
    found: Dict[str, str] = {}
    for name in SIGNED:
        script = (f"$s = Get-AuthenticodeSignature -LiteralPath '{folder / name}'; "
                  "@{status = $s.Status.ToString(); subject = $s.SignerCertificate.Subject} | ConvertTo-Json")
        signature = json.loads(run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script]))
        if signature["status"] != "Valid" or f"O={SIGNER}" not in (signature["subject"] or ""):
            raise BuildError(f"{name} of the embeddable distribution is not validly signed by {SIGNER}: {signature}")
        found[name] = signature["subject"]
    return found


def unpack_embeddable(build: Path, release: Path) -> Dict[str, str]:
    if release.exists():
        shutil.rmtree(release)
    with zipfile.ZipFile(embeddable_zip(build)) as archive:
        archive.extractall(release)
    signers = check_signatures(release)
    (release / PTH_NAME).write_text(PTH_TEXT, encoding="ascii")
    return signers


# Packages -------------------------------------------------------------------------------------------------------

def install_packages(build: Path, python: Path, root: Path, site_packages: Path) -> None:
    """Build the nine packages as wheels and install them with every locked wheel, all hash-checked, in one pip run."""
    wheels = build / "wheels"
    if wheels.exists():
        shutil.rmtree(wheels)
    run([python, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", wheels,
         *[root / p for p in PACKAGES]])
    local = build / "local-wheels.txt"
    local.write_text("".join(f"{w.as_posix()} --hash=sha256:{hashlib.sha256(w.read_bytes()).hexdigest()}\n"
                             for w in sorted(wheels.glob("*.whl"))), encoding="utf-8")
    run([python, "-m", "pip", "install", "--require-hashes", "--no-deps", "--only-binary=:all:", "--no-compile",
         "--target", site_packages, "-r", RELEASE_LOCK, "-r", local])


_CHECK_REQUIREMENTS = r"""
import sys
from importlib.metadata import distributions
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name

site, root = sys.argv[1], Requirement(sys.argv[2])
dists = {canonicalize_name(d.metadata["Name"]): d for d in distributions(path=[site])}
missing, todo, seen = [], [(root, "")], set()
while todo:
    req, extra = todo.pop()
    if req.marker is not None and not req.marker.evaluate({"extra": extra}):
        continue
    name = canonicalize_name(req.name)
    dist = dists.get(name)
    if dist is None or not req.specifier.contains(dist.version, prereleases=True):
        missing.append(f"{req} (installed: {dist.version if dist else 'none'})")
        continue
    for extra_name in ("", *sorted(req.extras)):
        if (name, extra_name) not in seen:
            seen.add((name, extra_name))
            todo.extend((Requirement(r), extra_name) for r in dist.requires or ())
print("\n".join(missing))
"""


def check_requirements(python: Path, site_packages: Path) -> None:
    """Refuse a release whose installed distributions do not satisfy the declared requirements of
    :data:`ROOT_REQUIREMENT`, followed through every dependency (pip's own ``packaging``)."""
    missing = run([python, "-c", _CHECK_REQUIREMENTS, site_packages, ROOT_REQUIREMENT]).strip()
    if missing:
        raise BuildError(f"The release lacks declared requirements; run build_release.py lock:\n{missing}")


def remove_launchers(release: Path) -> List[str]:
    """Remove the console launchers that pip wrote (``Lib/site-packages/bin``); returns the executables that remain
    besides those of :data:`KEEP_EXECUTABLES`, for the manifest."""
    launchers = release / "Lib" / "site-packages" / "bin"
    if launchers.exists():
        shutil.rmtree(launchers)
    return sorted(str(p.relative_to(release)) for p in release.rglob("*.exe") if p.name not in KEEP_EXECUTABLES
                  or p.parent != release)


# The release's own interpreter ------------------------------------------------------------------------------------

# Run by the release's python.exe in a clean environment: the server and its packages import, pywin32's .pth file
# was processed and its DLLs load, comtypes imports, structdyn finds its records, and the interpreter is the release's
_SMOKE = r"""
import json, sys
import pythoncom, pywintypes, win32api
import comtypes, comtypes.client
import struct_agent.mcp_server.server as server
from structdyn import GroundMotion
from structdyn.utils.helpers import elcentro_chopra

assert server._MCP_IMPORT_ERROR is None, server._MCP_IMPORT_ERROR
print(json.dumps({
    "executable": sys.executable, "prefix": sys.prefix, "version": sys.version, "path": sys.path,
    "isolated": sys.flags.isolated, "no_user_site": sys.flags.no_user_site,
    "pywin32_dll": pywintypes.__file__, "pythoncom": pythoncom.__file__, "win32api": win32api.__file__,
    "comtypes": comtypes.__version__, "comtypes_gen": list(comtypes.gen.__path__),
    "ground_motion_events": sorted(GroundMotion.available_events()), "elcentro_rows": len(elcentro_chopra()),
}))
"""


def release_python(release: Path, *args: Any) -> str:
    """Run the release's ``python.exe`` with ``args`` in :func:`clean_environment` and from a neutral folder."""
    env, _ = clean_environment(dict(os.environ))
    return run([release / "python.exe", *args], env=env, cwd=release)


def smoke_check(release: Path) -> Dict[str, Any]:
    found = json.loads(release_python(release, "-c", _SMOKE))
    site_packages = str(release / "Lib" / "site-packages")
    if Path(found["executable"]) != release / "python.exe" or site_packages not in found["path"]:
        raise BuildError(f"The release's python.exe does not run from the release folder: {found}")
    if not {"win32", "lib", "pythonwin"} <= {Path(p).name.lower() for p in found["path"]}:
        raise BuildError(f"pywin32's .pth file was not processed: sys.path is {found['path']}")
    return found


def folder_size(folder: Path) -> Dict[str, int]:
    files = [p for p in folder.rglob("*") if p.is_file()]
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def build(root: Path, out: Path, node: Optional[Path]) -> Path:
    check_base_interpreter()
    commits = check_repositories(root, PACKAGES)
    project = tomllib.loads((root / "struct_agent" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    check_release_version(root / "struct_agent", project["version"])
    version = bundle_version(root / "struct_agent")
    cli = install_cli(find_node(node), out)  # before the long steps, so that a missing Node.js stops the build early
    python = venv_python(out, fresh=False)
    release = out / "release"
    signers = unpack_embeddable(out, release)
    site_packages = release / "Lib" / "site-packages"
    install_packages(out, python, root, site_packages)
    check_requirements(python, site_packages)
    installed = folder_size(release)
    pruned = prune(site_packages)
    executables = remove_launchers(release)
    size_pruned = folder_size(release)
    licences = collect_licences(release, site_packages, PYTHON_LICENCE)
    release_python(release, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                   site_packages)
    smoke = smoke_check(release)
    references = reference_folders(root, PACKAGES)
    check_release_folder(release, references)
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": version,
        "python": {"version": EMBED_VERSION, "url": EMBED_URL, "size": EMBED_SIZE, "md5": EMBED_MD5,
                   "sha256": EMBED_SHA256, "signers": signers, "pth": PTH_TEXT.splitlines()},
        "repositories": commits,
        "lock_files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (BUILD_TOOLS_LOCK, RELEASE_LOCK)},
        "other_executables": executables,
        "pruned": pruned,
        "licences": len(licences),
        "smoke_check": smoke,
        "size_installed": installed,
        "size_pruned": size_pruned,
        "size": folder_size(release),
        "start": {"command": "python.exe", "args": ["-m", "struct_agent.mcp_server", "--toolset", "<assistant|design>",
                                                     "--work-dir", "<folder>"]},
    }
    (release / "build_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Built {release}: {manifest['size']['files']} files, {manifest['size']['bytes'] / 2**20:.1f} MiB "
          f"(installed {installed['bytes'] / 2**20:.1f} MiB, pruned {size_pruned['bytes'] / 2**20:.1f} MiB before "
          f"the bytecode); {len(licences)} licence entries.")
    bundles = pack_bundles(cli, release, out, version, project["authors"][0]["name"], project["license"]["text"],
                           references)
    for toolset, bundle in bundles["bundles"].items():
        print(f"Packed {bundle['file']} ({toolset}, version {version}): {bundle['bytes'] / 2**20:.1f} MiB, "
              f"{bundle['files']} files.")
    return release


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Windows release folder and bundles of the MCP server.")
    parser.add_argument("command", choices=("lock", "build"))
    parser.add_argument("--out", type=Path, required=True,
                        help="the build output folder (the build environment, downloads, release, and bundles); "
                             "required, and outside OneDrive")
    parser.add_argument("--node", type=Path,
                        help="node.exe of Node.js 18 or later, for the mcpb CLI (if not given: node on PATH)")
    parser.add_argument("--source-root", type=Path, default=SOURCE_ROOT,
                        help="the workspace that holds the nine package repositories and references/ "
                             f"(default: {SOURCE_ROOT})")
    args = parser.parse_args(argv)
    try:
        out = args.out.resolve()
        print(f"Output folder {out}; checked outside the OneDrive folders "
              f"{check_output_folder(out, dict(os.environ))}", flush=True)
        (lock if args.command == "lock" else build)(args.source_root.resolve(), out, args.node)
    except BuildError as exc:
        print(f"build_release.py {args.command} failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
