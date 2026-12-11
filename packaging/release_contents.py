"""
What the release folder holds besides the installed packages (``MCP_PLAN.md`` §6, milestone M5b):

- :func:`prune`: the files of third-party distributions that the server never uses, removed by the patterns of
  :data:`PRUNE`, each with its reason;
- :func:`collect_licences`: the licence files of every installed distribution and of Python, gathered into the
  release's ``licenses`` folder with an index; a distribution without a licence file is refused.

Standard library only: the build's base interpreter runs this module.
"""

from __future__ import annotations

import shutil
from importlib.metadata import PathDistribution
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from release_checks import BuildError

# Paths relative to Lib/site-packages, removed after the install. Every pattern must match: one that matches nothing
# is refused, so that the list stays exact when a locked version changes. The test suites were checked on the
# installed wheels of release.lock.txt (10 December 2026): no module outside a test folder imports one, except other
# test folders and developer scripts (jsonschema/benchmarks, scipy/special/_precompute). T16 and L4 on the pruned build
# show that the server needs none of them.
_SUITE = "test suite of the package, run by its developers; no module of the package imports it at run time"
PRUNE: Tuple[Tuple[str, str], ...] = (
    ("scipy/**/tests", f"scipy's {_SUITE}"),
    ("pandas/tests", f"pandas' {_SUITE}"),
    ("numpy/**/tests", f"numpy's {_SUITE} (numpy.testing, a module of numpy, stays)"),
    ("matplotlib/tests", f"matplotlib's {_SUITE} (matplotlib.testing, a module of matplotlib, stays)"),
    ("mpl_toolkits/*/tests", f"the {_SUITE} of matplotlib's toolkits"),
    ("comtypes/test", f"comtypes' {_SUITE}"),
    ("win32/test", f"pywin32's {_SUITE}"),
    ("win32com/test", f"pywin32's {_SUITE}"),
    ("win32comext/*/test", f"pywin32's {_SUITE}"),
    ("adodbapi/test", f"pywin32's {_SUITE} (adodbapi)"),
    ("isapi/test", f"pywin32's {_SUITE} (isapi)"),
    ("jsonschema/tests", f"jsonschema's {_SUITE}"),
    ("jsonschema_specifications/tests", f"jsonschema-specifications' {_SUITE}"),
    ("referencing/tests", f"referencing's {_SUITE}"),
    ("pythonwin/Pythonwin.exe", "pywin32's IDE (an unsigned executable); the server never starts it"),
    ("win32/pythonservice.exe", "pywin32's Windows service host (an unsigned executable); the server never starts "
                                "it"),
)
LICENCES = "licenses"  # the release's folder of licence texts
# Licence files a wheel may put at the top of its .dist-info folder (core metadata before 2.4, and some build tools)
_LICENCE_GLOBS = ("LICEN[CS]E*", "COPYING*", "NOTICE*")


def prune(site_packages: Path, patterns: Sequence[Tuple[str, str]] = PRUNE) -> List[Dict[str, Any]]:
    """Remove every path that a pattern of ``patterns`` matches under ``site_packages``; returns, per pattern, its
    reason, the paths removed, and their files and bytes. Refuses (:class:`BuildError`) a pattern that matches
    nothing."""
    removed: List[Dict[str, Any]] = []
    unmatched: List[str] = []
    for pattern, reason in patterns:
        paths = sorted(site_packages.glob(pattern))
        if not paths:
            unmatched.append(pattern)
            continue
        files = [f for p in paths for f in ([p] if p.is_file() else p.rglob("*")) if f.is_file()]
        removed.append({"pattern": pattern, "reason": reason,
                        "paths": [p.relative_to(site_packages).as_posix() for p in paths],
                        "files": len(files), "bytes": sum(f.stat().st_size for f in files)})
        for path in paths:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    if unmatched:
        raise BuildError(f"Pruning patterns that match nothing in {site_packages}: {unmatched}. A locked version "
                         f"changed; update PRUNE in release_contents.py.")
    return removed


def _licence_files(info: Path, dist: PathDistribution) -> List[Path]:
    """The licence files of the distribution whose ``.dist-info`` folder is ``info``: the files its core metadata
    names (``License-File``, in ``licenses/`` from metadata 2.4, at the top before), every file of ``licenses/``,
    and the top-level files of :data:`_LICENCE_GLOBS`."""
    named = [info / "licenses" / n for n in dist.metadata.get_all("License-File") or ()]
    named += [info / n for n in dist.metadata.get_all("License-File") or ()]
    found = {p for p in named if p.is_file()}
    found |= {p for p in (info / "licenses").rglob("*") if p.is_file()} if (info / "licenses").is_dir() else set()
    found |= {p for g in _LICENCE_GLOBS for p in info.glob(g) if p.is_file()}
    return sorted(found)


def _licence_label(dist: PathDistribution) -> str:
    """The licence as the distribution's metadata states it: ``License-Expression`` (metadata 2.4), else its
    ``License ::`` classifiers, else a one-line ``License`` field; otherwise the index points to the files."""
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or () if c.startswith("License ::")]
    if classifiers:
        return "; ".join(classifiers)
    text = (meta.get("License") or "").strip()
    return text if text and "\n" not in text and len(text) <= 80 else "see the files"


def collect_licences(release: Path, site_packages: Path, python: Tuple[str, str, str]) -> List[Dict[str, Any]]:
    """Copy the licence files of every distribution in ``site_packages`` and of Python (``python``: the version, the
    licence, and the file of the release folder) into ``release/licenses/<name>-<version>/``, and write
    ``licenses/INDEX.md`` (distribution, version, licence, files). Refuses (:class:`BuildError`, naming each) a
    distribution without a licence file. Returns the index rows."""
    target = release / LICENCES
    if target.exists():
        shutil.rmtree(target)
    rows: List[Dict[str, Any]] = []
    missing: List[str] = []
    version, label, python_file = python
    sources = [("Python", version, label, [(release / python_file, Path(python_file))])]
    for info in sorted(site_packages.glob("*.dist-info"), key=lambda p: p.name.lower()):
        dist = PathDistribution(info)
        files = _licence_files(info, dist)
        if not files:
            missing.append(f"{dist.metadata['Name']} {dist.version} ({info.name})")
            continue
        sources.append((dist.metadata["Name"], dist.version, _licence_label(dist),
                        [(f, f.relative_to(info)) for f in files]))
    if missing:
        raise BuildError("Distributions without a licence file (the release must carry the licence of every "
                         "distribution it holds):\n  " + "\n  ".join(missing))
    for name, version, label, files in sources:
        folder = target / f"{name}-{version}"
        for source, relative in files:
            (folder / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, folder / relative)
        rows.append({"distribution": name, "version": version, "licence": label,
                     "files": [f"{folder.name}/{r.as_posix()}" for _, r in files]})
    lines = ["# Licences of the release", "",
             "The licence texts of Python and of every distribution installed in `Lib\\site-packages`, as each "
             "distribution ships them.", "", "| Distribution | Version | Licence | Files |", "|---|---|---|---|"]
    lines += [f"| {r['distribution']} | {r['version']} | {r['licence']} | {', '.join(r['files'])} |" for r in rows]
    (target / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows
