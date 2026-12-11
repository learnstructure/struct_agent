"""
The checks of the release build (``MCP_PLAN.md`` §6, M5a), kept apart from ``build_release.py`` so that tests can run
them on a fake folder:

- :func:`check_repositories`: every package repository is clean, and its commit is recorded;
- :func:`check_release_folder`: the release holds no CSI model file and nothing from a ``references`` folder;
- :func:`clean_environment`: the environment in which the release's ``python.exe`` runs (no conda folder on
  ``PATH``, no ``PYTHONHOME`` or ``PYTHONPATH``), also used by the build-time test T16;
- :func:`check_output_folder` (M5b): the build output is not inside a OneDrive folder.

Standard library only: the build's base interpreter runs this module.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

# CSI model and text files (MCP_PLAN.md §6, M5): never shipped. ".$et" and ".ebk"/".sbk" (ETABS text, backups) too.
CSI_SUFFIXES = (".sdb", ".edb", ".$2k", ".e2k", ".s2k", ".$et", ".ebk", ".sbk")
REFERENCES = "references"
# Files below this size are not compared by content: marker files such as a wheel's "zip-safe" (one newline) or
# "INSTALLER" equal unrelated files by chance (found in the first build: pillow's zip-safe and a one-byte .brs file
# of the CSI API documentation)
MIN_COMPARED_BYTES = 64


class BuildError(RuntimeError):
    """A check of the build failed; the message says what and where."""


def git(repo: Path, *args: str) -> str:
    """The output of ``git -C repo args``; a failure is a :class:`BuildError`."""
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise BuildError(f"git {' '.join(args)} failed in {repo}: {done.stderr.strip()}")
    return done.stdout


def check_repositories(root: Path, packages: Sequence[str]) -> Dict[str, str]:
    """The commit of each package repository ``root/<package>``. Refuses (:class:`BuildError`, naming every
    repository and its changed files) a folder that is not a repository's top level or a repository with uncommitted
    changes or untracked files that are not ignored."""
    commits: Dict[str, str] = {}
    problems: List[str] = []
    for package in packages:
        repo = root / package
        if not (repo / ".git").exists():
            problems.append(f"{repo} is not a git repository")
            continue
        changes = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
        if changes:
            shown = "; ".join(changes[:10]) + ("; ..." if len(changes) > 10 else "")
            problems.append(f"{package} has {len(changes)} uncommitted change(s): {shown}")
            continue
        commits[package] = git(repo, "rev-parse", "HEAD").strip()
    if problems:
        raise BuildError("The release is built only from committed code. Commit or remove the changes, then build "
                         "again:\n  " + "\n  ".join(problems))
    return commits


def reference_folders(root: Path, packages: Sequence[str]) -> List[Path]:
    """The ``references`` folders of the source: the workspace's (required) and each package's (if any)."""
    folders = [root / REFERENCES]
    if not folders[0].is_dir():
        raise BuildError(f"The folder {folders[0]} does not exist, so the release cannot be checked against it. "
                         f"Build inside the workspace that holds it.")
    return folders + [root / p / REFERENCES for p in packages if (root / p / REFERENCES).is_dir()]


def _files(folder: Path) -> Iterable[Path]:
    return (p for p in folder.rglob("*") if p.is_file())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_release_folder(release: Path, references: Sequence[Path]) -> None:
    """Refuse (:class:`BuildError`, listing each finding) a release folder that holds a CSI model file
    (:data:`CSI_SUFFIXES`), a folder named ``references``, or a file whose bytes equal a file of one of the
    ``references`` folders. Files are compared by size first, so only files of equal size are read; files below
    :data:`MIN_COMPARED_BYTES` are not compared."""
    findings: List[str] = []
    by_size: Dict[int, List[Path]] = {}
    for path in _files(release):
        relative = path.relative_to(release)
        if path.suffix.lower() in CSI_SUFFIXES:
            findings.append(f"CSI model file: {relative}")
        if any(part.lower() == REFERENCES for part in relative.parts[:-1]):
            findings.append(f"inside a folder named {REFERENCES}: {relative}")
        size = path.stat().st_size
        if size >= MIN_COMPARED_BYTES:
            by_size.setdefault(size, []).append(path)
    hashes: Dict[Path, str] = {}
    for folder in references:
        for source in _files(folder):
            same_size = by_size.get(source.stat().st_size)
            if not same_size:
                continue
            digest = _sha256(source)
            for path in same_size:
                if hashes.setdefault(path, _sha256(path)) == digest:
                    findings.append(f"copy of {source}: {path.relative_to(release)}")
    if findings:
        raise BuildError(f"The release folder {release} must hold no CSI model file and nothing from a "
                         f"{REFERENCES} folder:\n  " + "\n  ".join(sorted(findings)))


def clean_environment(environ: Dict[str, str]) -> Tuple[Dict[str, str], List[str]]:
    """The environment for the release's ``python.exe``: ``environ`` without ``PYTHONHOME``, ``PYTHONPATH``, any other
    ``PYTHON*`` or ``CONDA*`` variable, and with ``PATH`` stripped of every folder inside a conda installation (a
    folder that holds ``conda-meta``, or one of its subfolders). Returns it and the removed ``PATH`` folders."""
    env = {k: v for k, v in environ.items() if not k.upper().startswith(("PYTHON", "CONDA"))}
    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    kept, removed = [], []
    for folder in env.get(path_key, "").split(os.pathsep):  # an environment without PATH keeps none
        if folder and inside_conda(Path(folder)):
            removed.append(folder)
        elif folder:
            kept.append(folder)
    env[path_key] = os.pathsep.join(kept)
    return env, removed


def inside_conda(folder: Path) -> bool:
    return any((p / "conda-meta").is_dir() or (p / "condabin").is_dir() for p in (folder, *folder.parents))


def check_output_folder(folder: Path, environ: Dict[str, str]) -> List[str]:
    """Refuse (:class:`BuildError`) a build output folder inside a OneDrive folder: the build writes about 15 000
    files, which a synced folder uploads and may lock while the build runs. The OneDrive folders are the values of
    the environment variables whose name starts with ``OneDrive`` (``OneDrive``, ``OneDriveCommercial``,
    ``OneDriveConsumer``), compared without regard to case. Returns those folders, for the build record."""
    onedrive = sorted({v for k, v in environ.items() if k.upper().startswith("ONEDRIVE") and v})
    target = Path(os.path.normcase(os.path.abspath(folder)))
    inside = [f for f in onedrive if target.is_relative_to(Path(os.path.normcase(os.path.abspath(f))))]
    if inside:
        raise BuildError(f"The output folder {folder} is inside the OneDrive folder {inside[0]}. Choose a folder "
                         f"outside OneDrive, for example on a local drive that is not synced.")
    return onedrive
