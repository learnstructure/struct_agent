"""
The checks of the release build (``packaging/release_checks.py`` and ``build_release.py``, ``MCP_PLAN.md`` §6, M5a),
on fake folders: a repository with uncommitted changes is refused; a release folder with a CSI model file, a
``references`` folder, or a copy of a reference file is refused; the release's environment has no conda folder on
``PATH`` and no ``PYTHON*`` variable; the lock file keeps PyPI wheels with their hashes and refuses a package without
a wheel. The build itself runs with ``build_release.py build``, and its result is tested by T16
(``test_release_t16.py``, ``pytest --release``).
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_release_{name}", PACKAGING / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checks = _load("release_checks")
GIT = shutil.which("git")


# The repositories ------------------------------------------------------------------------------------------------

def _repo(folder: Path) -> Path:
    folder.mkdir(parents=True)
    g = ["git", "-C", str(folder), "-c", "user.name=test", "-c", "user.email=test@localhost"]
    subprocess.run([*g, "init", "-q"], check=True)
    (folder / "module.py").write_text("X = 1\n", encoding="utf-8")
    (folder / ".gitignore").write_text("build/\n", encoding="utf-8")
    subprocess.run([*g, "add", "-A"], check=True)
    subprocess.run([*g, "commit", "-q", "-m", "first"], check=True)
    return folder


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_clean_repositories_give_their_commits(tmp_path) -> None:
    for name in ("pkg_a", "pkg_b"):
        _repo(tmp_path / name)
    (tmp_path / "pkg_a" / "build").mkdir()
    (tmp_path / "pkg_a" / "build" / "ignored.txt").write_text("x", encoding="utf-8")  # ignored: still clean
    commits = checks.check_repositories(tmp_path, ("pkg_a", "pkg_b"))
    assert sorted(commits) == ["pkg_a", "pkg_b"]
    assert all(len(c) == 40 for c in commits.values())


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.parametrize("change, shown", [
    (lambda repo: (repo / "module.py").write_text("X = 2\n", encoding="utf-8"), " M module.py"),
    (lambda repo: (repo / "new.py").write_text("Y = 1\n", encoding="utf-8"), "?? new.py"),
    (lambda repo: (repo / "sub").mkdir() or (repo / "sub" / "deep.py").write_text("", encoding="utf-8"),
     "?? sub/deep.py"),
], ids=["modified", "untracked", "untracked-in-folder"])
def test_a_repository_with_uncommitted_changes_is_refused(tmp_path, change, shown) -> None:
    _repo(tmp_path / "pkg_a")
    change(_repo(tmp_path / "pkg_b"))
    with pytest.raises(checks.BuildError) as refused:
        checks.check_repositories(tmp_path, ("pkg_a", "pkg_b"))
    message = str(refused.value)
    assert "pkg_b has 1 uncommitted change(s): " + shown in message and "pkg_a" not in message


def test_a_folder_that_is_not_a_repository_is_refused(tmp_path) -> None:
    (tmp_path / "pkg_a").mkdir()
    with pytest.raises(checks.BuildError, match="is not a git repository"):
        checks.check_repositories(tmp_path, ("pkg_a",))


# The release folder ------------------------------------------------------------------------------------------------

def _release(tmp_path: Path) -> Path:
    site = tmp_path / "release" / "Lib" / "site-packages" / "pkg"
    site.mkdir(parents=True)
    (site / "__init__.py").write_text("# a package of the release\n" * 4, encoding="utf-8")
    (site.parent / "pkg-1.0.dist-info").mkdir()
    (site.parent / "pkg-1.0.dist-info" / "zip-safe").write_text("\n", encoding="utf-8")
    return tmp_path / "release"


def _references(tmp_path: Path) -> Path:
    folder = tmp_path / "references" / "standards"
    folder.mkdir(parents=True)
    (folder / "clause.txt").write_text("Paraphrase of a clause of a standard, long enough to compare. " * 3,
                                       encoding="utf-8")
    (folder / "one_newline.brs").write_text("\n", encoding="utf-8")
    return tmp_path / "references"


def test_a_clean_release_folder_passes(tmp_path) -> None:
    checks.check_release_folder(_release(tmp_path), [_references(tmp_path)])  # the equal one-byte files pass


@pytest.mark.parametrize("suffix", [".sdb", ".EDB", ".$2k", ".e2k", ".S2K", ".$et"])
def test_a_csi_model_file_in_the_release_folder_is_refused(tmp_path, suffix) -> None:
    release = _release(tmp_path)
    (release / "Lib" / "site-packages" / "pkg" / f"frame{suffix}").write_bytes(b"model")
    with pytest.raises(checks.BuildError) as refused:
        checks.check_release_folder(release, [_references(tmp_path)])
    assert f"CSI model file: Lib\\site-packages\\pkg\\frame{suffix}" in str(refused.value).replace("/", "\\")


def test_a_references_folder_in_the_release_folder_is_refused(tmp_path) -> None:
    release = _release(tmp_path)
    (release / "Lib" / "site-packages" / "pkg" / "References").mkdir()
    (release / "Lib" / "site-packages" / "pkg" / "References" / "notes.md").write_text("notes", encoding="utf-8")
    with pytest.raises(checks.BuildError, match="inside a folder named references"):
        checks.check_release_folder(release, [_references(tmp_path)])


def test_a_copy_of_a_reference_file_under_another_name_is_refused(tmp_path) -> None:
    release, references = _release(tmp_path), _references(tmp_path)
    shutil.copy(references / "standards" / "clause.txt", release / "Lib" / "site-packages" / "pkg" / "data.bin")
    with pytest.raises(checks.BuildError) as refused:
        checks.check_release_folder(release, [references])
    assert "clause.txt" in str(refused.value) and "data.bin" in str(refused.value)


def test_the_workspace_references_folder_is_required(tmp_path) -> None:
    with pytest.raises(checks.BuildError, match="cannot be checked against it"):
        checks.reference_folders(tmp_path, ("pkg_a",))
    _references(tmp_path)
    (tmp_path / "pkg_a" / "references").mkdir(parents=True)
    assert checks.reference_folders(tmp_path, ("pkg_a", "pkg_b")) == [
        tmp_path / "references", tmp_path / "pkg_a" / "references"]


# The release's environment ---------------------------------------------------------------------------------------

def test_the_release_environment_has_no_conda_folder_and_no_python_variable(tmp_path) -> None:
    env_folder = tmp_path / "anaconda3" / "envs" / "structeng"
    (env_folder / "conda-meta").mkdir(parents=True)
    (tmp_path / "anaconda3" / "condabin").mkdir()
    system = tmp_path / "Windows" / "System32"
    system.mkdir(parents=True)
    conda_folders = [str(env_folder), str(env_folder / "Library" / "bin"), str(tmp_path / "anaconda3" / "condabin")]
    environ = {"Path": ";".join([conda_folders[0], str(system), *conda_folders[1:]]), "PYTHONPATH": "x",
               "PYTHONHOME": "y", "PYTHONIOENCODING": "utf-8", "CONDA_PREFIX": str(env_folder), "TEMP": "t"}
    env, removed = checks.clean_environment(environ)
    assert env == {"Path": str(system), "TEMP": "t"}
    assert removed == conda_folders


# The lock file ---------------------------------------------------------------------------------------------------

def test_the_lock_file_keeps_the_wheels_with_their_hashes_and_leaves_out_the_local_packages() -> None:
    build = _load("build_release")
    pylock = {"packages": [
        {"name": "Zeta", "version": "1.0", "wheels": [{"name": "zeta.whl", "hashes": {"sha256": "b" * 64}},
                                                       {"name": "zeta2.whl", "hashes": {"sha256": "a" * 64}}]},
        {"name": "struct_core", "directory": {"path": "struct_core"}},
        {"name": "alpha", "version": "2.0", "wheels": [{"name": "alpha.whl", "hashes": {"sha256": "c" * 64}}]},
    ]}
    assert build.lock_requirements(pylock, "# header") == (
        "# header\n"
        f"alpha==2.0 \\\n    --hash=sha256:{'c' * 64}\n"
        f"Zeta==1.0 \\\n    --hash=sha256:{'a' * 64} \\\n    --hash=sha256:{'b' * 64}\n")
    with pytest.raises(build.BuildError, match="sdist_only 3.0 has no wheel"):
        build.lock_requirements({"packages": [{"name": "sdist_only", "version": "3.0", "sdist": {}}]}, "#")

