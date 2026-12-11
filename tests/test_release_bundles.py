"""
The build steps of milestone M5b (``MCP_PLAN.md`` §1.3 and §6), on fake folders and repositories: the output folder
(required, never inside OneDrive), the pruning list, the licence texts (a distribution without one is refused), and
the bundle manifest with its version rule. The bundles themselves are packed by ``build_release.py build`` and tested
by T16 (``test_release_t16.py``, ``pytest --release <bundle>.mcpb``).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"
sys.path.insert(0, str(PACKAGING))

import build_release  # noqa: E402
import release_bundles  # noqa: E402
import release_checks  # noqa: E402
import release_contents  # noqa: E402

GIT = shutil.which("git")


# The output folder (item 1) --------------------------------------------------------------------------------------

def _no_build(monkeypatch) -> list:
    called = []
    monkeypatch.setattr(build_release, "build", lambda *args: called.append(args))
    monkeypatch.setattr(build_release, "lock", lambda *args: called.append(args))
    return called


@pytest.mark.parametrize("command", ["build", "lock"])
def test_the_output_folder_is_required_and_has_no_default(monkeypatch, command) -> None:
    called = _no_build(monkeypatch)
    with pytest.raises(SystemExit) as stopped:
        build_release.main([command])
    assert stopped.value.code == 2 and called == []


def test_an_output_folder_inside_onedrive_is_refused(tmp_path) -> None:
    business, personal = tmp_path / "OneDrive - University", tmp_path / "OneDrive"
    environ = {"OneDrive": str(business), "OneDriveCommercial": str(business).upper(),
               "OneDriveConsumer": str(personal), "TEMP": str(tmp_path / "temp")}
    for inside in (business / "research" / "build", personal / "build", Path(str(business).lower()) / "x"):
        with pytest.raises(release_checks.BuildError, match="is inside the OneDrive folder"):
            release_checks.check_output_folder(inside, environ)
    checked = release_checks.check_output_folder(tmp_path / "builds" / "release", environ)
    assert checked == sorted({str(business), str(business).upper(), str(personal)})
    assert release_checks.check_output_folder(tmp_path / "builds", {"TEMP": "x"}) == []


def test_the_build_stops_before_any_step_when_the_output_folder_is_in_onedrive(monkeypatch, tmp_path, capsys) -> None:
    called = _no_build(monkeypatch)
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    assert build_release.main(["build", "--out", str(tmp_path / "OneDrive" / "build")]) == 1
    assert called == [] and "is inside the OneDrive folder" in capsys.readouterr().err


# The pruning (item 2) --------------------------------------------------------------------------------------------

def _site(tmp_path: Path, files) -> Path:
    site = tmp_path / "Lib" / "site-packages"
    for name in files:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_bytes(b"x" * 10)
    return site


def test_pruning_removes_what_each_pattern_matches_and_keeps_the_rest(tmp_path) -> None:
    site = _site(tmp_path, ["scipy/linalg/tests/test_a.py", "scipy/linalg/tests/data/b.npz", "scipy/tests/test_c.py",
                            "scipy/linalg/__init__.py", "numpy/testing/__init__.py", "numpy/_core/tests/test_d.py",
                            "pythonwin/Pythonwin.exe", "pythonwin/pywin/__init__.py"])
    removed = release_contents.prune(site, [("scipy/**/tests", "r1"), ("numpy/**/tests", "r2"),
                                            ("pythonwin/Pythonwin.exe", "r3")])
    assert removed == [
        {"pattern": "scipy/**/tests", "reason": "r1", "paths": ["scipy/linalg/tests", "scipy/tests"], "files": 3,
         "bytes": 30},
        {"pattern": "numpy/**/tests", "reason": "r2", "paths": ["numpy/_core/tests"], "files": 1, "bytes": 10},
        {"pattern": "pythonwin/Pythonwin.exe", "reason": "r3", "paths": ["pythonwin/Pythonwin.exe"], "files": 1,
         "bytes": 10},
    ]
    assert sorted(p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()) == [
        "numpy/testing/__init__.py", "pythonwin/pywin/__init__.py", "scipy/linalg/__init__.py"]


def test_a_pruning_pattern_that_matches_nothing_is_refused(tmp_path) -> None:
    site = _site(tmp_path, ["pandas/tests/test_a.py"])
    with pytest.raises(release_checks.BuildError, match=r"match nothing .*\['scipy/\*\*/tests'\]"):
        release_contents.prune(site, [("pandas/tests", "r1"), ("scipy/**/tests", "r2")])


def test_the_pruning_list_gives_a_reason_for_each_pattern_and_spares_our_packages() -> None:
    patterns = [p for p, _ in release_contents.PRUNE]
    assert {"scipy/**/tests", "pandas/tests", "pythonwin/Pythonwin.exe", "win32/pythonservice.exe"} <= set(patterns)
    assert len(set(patterns)) == len(patterns) and all(reason for _, reason in release_contents.PRUNE)
    assert not {p.split("/")[0] for p in patterns} & set(build_release.PACKAGES)


# The licence texts (item 3) --------------------------------------------------------------------------------------

def _dist(site: Path, name: str, version: str, metadata: str, files=()) -> None:
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n{metadata}",
                                   encoding="utf-8")
    for relative in files:
        (info / relative).parent.mkdir(parents=True, exist_ok=True)
        (info / relative).write_text(f"licence of {name}\n", encoding="utf-8")


def test_the_licences_of_python_and_every_distribution_are_gathered_with_an_index(tmp_path) -> None:
    release = tmp_path / "release"
    site = release / "Lib" / "site-packages"
    site.mkdir(parents=True)
    (release / "LICENSE.txt").write_text("PSF licence\n", encoding="utf-8")
    _dist(site, "alpha", "1.0", "License-Expression: MIT\nLicense-File: LICENSE\n", ["licenses/LICENSE"])
    _dist(site, "beta", "2.0", "Classifier: License :: OSI Approved :: BSD License\nLicense-File: COPYING.txt\n",
          ["COPYING.txt"])
    _dist(site, "gamma", "3.0", "License: Apache-2.0\n", ["licenses/sub/NOTICE", "LICENSE"])
    rows = release_contents.collect_licences(release, site, ("3.11.9", "PSF-2.0", "LICENSE.txt"))
    assert [(r["distribution"], r["version"], r["licence"], r["files"]) for r in rows] == [
        ("Python", "3.11.9", "PSF-2.0", ["Python-3.11.9/LICENSE.txt"]),
        ("alpha", "1.0", "MIT", ["alpha-1.0/licenses/LICENSE"]),
        ("beta", "2.0", "BSD License", ["beta-2.0/COPYING.txt"]),
        ("gamma", "3.0", "Apache-2.0", ["gamma-3.0/LICENSE", "gamma-3.0/licenses/sub/NOTICE"]),
    ]
    licences = release / "licenses"
    assert (licences / "Python-3.11.9" / "LICENSE.txt").read_text(encoding="utf-8") == "PSF licence\n"
    assert (licences / "beta-2.0" / "COPYING.txt").read_text(encoding="utf-8") == "licence of beta\n"
    index = (licences / "INDEX.md").read_text(encoding="utf-8").splitlines()
    assert "| alpha | 1.0 | MIT | alpha-1.0/licenses/LICENSE |" in index
    assert "| Python | 3.11.9 | PSF-2.0 | Python-3.11.9/LICENSE.txt |" in index


def test_a_distribution_without_a_licence_file_is_refused_by_name(tmp_path) -> None:
    release = tmp_path / "release"
    site = release / "Lib" / "site-packages"
    site.mkdir(parents=True)
    (release / "LICENSE.txt").write_text("PSF licence\n", encoding="utf-8")
    _dist(site, "alpha", "1.0", "License-Expression: MIT\n", ["licenses/LICENSE"])
    _dist(site, "unlicensed", "0.5", "License: MIT\nLicense-File: LICENSE\n")  # named, but the file is missing
    with pytest.raises(release_checks.BuildError, match=r"without a licence file.*\n  unlicensed 0\.5 "):
        release_contents.collect_licences(release, site, ("3.11.9", "PSF-2.0", "LICENSE.txt"))
    assert not (release / "licenses").exists()


# The manifest and its version (item 4) ---------------------------------------------------------------------------

@pytest.mark.parametrize("toolset", ["assistant", "design"])
def test_the_bundle_manifest_starts_the_release_python_with_the_toolset_and_the_chosen_work_folder(toolset) -> None:
    manifest = release_bundles.bundle_manifest(toolset, "1.2.3", "Structural Engineering Ecosystem", "MIT")
    assert manifest == {
        "manifest_version": "0.3",
        "name": f"struct-agent-{toolset}",
        "display_name": release_bundles.BUNDLES[toolset]["display_name"],
        "version": "1.2.3",
        "description": release_bundles.BUNDLES[toolset]["description"],
        "author": {"name": "Structural Engineering Ecosystem"},
        "license": "MIT",
        "server": {"type": "binary", "entry_point": "python.exe", "mcp_config": {
            "command": "${__dirname}/python.exe",
            "args": ["-m", "struct_agent.mcp_server", "--toolset", toolset, "--work-dir", "${user_config.work_dir}"]}},
        "user_config": {"work_dir": {
            "type": "directory", "title": "Work folder", "required": True,
            "description": "An existing folder for the files the server reads and writes (projects, exports, "
                           "reports, and results too large for the chat). There is no default folder."}},
        "compatibility": {"platforms": ["win32"]},
    }
    work_dir = manifest["user_config"]["work_dir"]
    assert "default" not in work_dir and "multiple" not in work_dir  # nothing preselected, one folder (Q7)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@localhost", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo: Path, text: str) -> str:
    (repo / "module.py").write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", text)
    return _git(repo, "rev-parse", "--short=7", "HEAD")


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_the_bundle_version_follows_the_release_tags_and_marks_development_builds(tmp_path) -> None:
    repo = tmp_path / "struct_agent"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, "X = 1\n")
    head = _commit(repo, "X = 2\n")
    _git(repo, "tag", "v2.1-paper")  # a paper tag is not a release tag
    assert release_bundles.bundle_version(repo) == f"0.0.0-dev.2+g{head}"
    _git(repo, "tag", "v1.2.3")
    assert release_bundles.bundle_version(repo) == "1.2.3"
    head = _commit(repo, "X = 3\n")
    assert release_bundles.bundle_version(repo) == f"1.2.4-dev.1+g{head}"
    _git(repo, "tag", "v1.10.0", "HEAD~1")  # the highest release tag counts, as numbers
    _git(repo, "tag", "v01.2.3")            # not semver (a leading zero): ignored
    head = _commit(repo, "X = 4\n")
    assert release_bundles.bundle_version(repo) == f"1.10.1-dev.2+g{head}"
    tags = _git(repo, "tag").split()
    release_bundles.bundle_version(repo)
    assert _git(repo, "tag").split() == tags == ["v01.2.3", "v1.10.0", "v1.2.3", "v2.1-paper"]  # no tag made or moved


# The release version check (M6, item 2) --------------------------------------------------------------------------

def _repo_with_version(tmp_path: Path, declared: str) -> Path:
    repo = tmp_path / "struct_agent"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "pyproject.toml").write_text(f'[project]\nname = "struct_agent"\nversion = "{declared}"\n'
                                         f'authors = [{{ name = "A" }}]\nlicense = {{ text = "MIT" }}\n',
                                         encoding="utf-8")
    _commit(repo, "X = 1\n")
    return repo


def _build_until_the_version(monkeypatch) -> None:
    """``build_release.build`` with the steps before the version check made inert, and the first step after it
    (Node.js) stopping the build, so a test sees whether the check refused."""
    monkeypatch.setattr(build_release, "check_base_interpreter", lambda: None)
    monkeypatch.setattr(build_release, "check_repositories", lambda root, packages: {})

    def past_the_check(node):
        raise AssertionError("the build went past the version check")
    monkeypatch.setattr(build_release, "find_node", past_the_check)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_the_build_refuses_a_release_tag_that_differs_from_the_pyproject_version(monkeypatch, tmp_path) -> None:
    repo = _repo_with_version(tmp_path, "0.1.0")
    _git(repo, "tag", "v0.2.0")
    _build_until_the_version(monkeypatch)
    with pytest.raises(release_checks.BuildError, match=r"release tag v0\.2\.0, but pyproject\.toml declares "
                                                        r"version '0\.1\.0'"):
        build_release.build(tmp_path, tmp_path / "out", None)
    assert _git(repo, "tag").split() == ["v0.2.0"]  # no tag made or moved


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.parametrize("tags, declared", [
    (["v0.1.0"], "0.1.0"),                    # a release build whose tag equals the declared version
    ([], "0.1.0"),                            # a development build: no release tag on HEAD
    (["v2.1-paper"], "0.1.0"),                # a paper tag is not a release tag
])
def test_the_version_check_passes_a_matching_release_tag_and_development_builds(monkeypatch, tmp_path, tags,
                                                                              declared) -> None:
    repo = _repo_with_version(tmp_path, declared)
    for tag in tags:
        _git(repo, "tag", tag)
    _build_until_the_version(monkeypatch)
    with pytest.raises(AssertionError, match="went past the version check"):
        build_release.build(tmp_path, tmp_path / "out", None)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_a_development_build_after_a_release_tag_is_not_checked(tmp_path) -> None:
    repo = _repo_with_version(tmp_path, "0.1.0")
    _git(repo, "tag", "v0.2.0")
    _commit(repo, "X = 2\n")  # HEAD moved past the tag
    release_bundles.check_release_version(repo, "0.1.0")
    assert release_bundles.bundle_version(repo).startswith("0.2.1-dev.1+g")


def test_the_build_prints_the_path_and_version_of_node(monkeypatch, tmp_path, capsys) -> None:
    node = tmp_path / "nodejs" / "node.exe"
    (node.parent / "node_modules" / "npm" / "bin").mkdir(parents=True)
    node.write_bytes(b"")
    release_bundles.npm_script(node).write_text("", encoding="utf-8")
    monkeypatch.setattr(release_bundles.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, stdout="v22.22.0\n", stderr=""))
    assert release_bundles.find_node(node) == node.resolve()
    assert f"Node.js v22.22.0 at {node.resolve()}" in capsys.readouterr().out
