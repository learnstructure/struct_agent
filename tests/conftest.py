"""Pytest configuration for the struct_agent test suite.

Tests that start or attach to SAP2000 or ETABS run only with ``pytest --csi``. Without the option, tests marked
``live`` are skipped, and any other call that would reach a program (``CsiLiveSession.start`` and ``attach``, through
``_helper``) skips its test.
"""

from __future__ import annotations

import pytest


def pytest_addoption(parser) -> None:
    parser.addoption(
        "--csi",
        action="store_true",
        default=False,
        help="Also run the tests that start or attach to SAP2000 or ETABS (slow; needs the programs installed).",
    )
    parser.addoption(
        "--release",
        default=None,
        metavar="FOLDER_OR_MCPB",
        help="Also run the build-time tests of the Windows release folder, or of a .mcpb bundle unpacked as a client "
             "installs it (packaging/build_release.py build): T16, and with --csi also L4.",
    )


def pytest_configure(config) -> None:
    if config.getoption("--csi"):
        return
    from struct_link.backends.csi.live_session import CsiLiveSession

    original_helper = CsiLiveSession._helper

    def _skip_live_program(self):
        if not self.program_path.is_file():
            return original_helper(self)  # offline tests of the missing-executable error still run
        pytest.skip(f"Starts {self.PROGRAM}; run pytest --csi to include the live SAP2000 and ETABS tests.")

    CsiLiveSession._helper = _skip_live_program


def pytest_collection_modifyitems(config, items) -> None:
    if config.getoption("--release") is None:
        skip_release = pytest.mark.skip(reason="Test of the release folder; run pytest --release <folder> to include it.")
        for item in items:
            if "release" in item.keywords:
                item.add_marker(skip_release)
    if config.getoption("--csi"):
        return
    skip_live = pytest.mark.skip(reason="Live SAP2000/ETABS test; run pytest --csi to include it.")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(scope="session")
def release_folder(request, tmp_path_factory):
    """The release folder of ``pytest --release <folder>``: one that ``build_release.py build`` finished (it holds
    ``build_manifest.json``). With ``--release <name>.mcpb``, the folder the bundle unpacks into (T16, M5b): the
    official ``mcpb`` CLI that packed it (``bundles.json`` next to it) unpacks it into a temporary folder, as a client
    installs it, and validates its ``manifest.json``."""
    import json
    import subprocess
    from pathlib import Path

    folder = Path(request.config.getoption("--release")).resolve()
    if folder.suffix.lower() == ".mcpb":
        cli = json.loads((folder.parent / "bundles.json").read_text(encoding="utf-8"))["mcpb_cli"]
        unpacked = tmp_path_factory.mktemp(folder.stem)
        for args in (("unpack", folder, unpacked), ("validate", unpacked / "manifest.json")):
            done = subprocess.run([cli["node"], cli["script"], *map(str, args)], capture_output=True, text=True,
                                  encoding="utf-8", check=False)
            print(f"mcpb {args[0]}: exit {done.returncode}; {done.stdout.strip()[-300:]}")
            assert done.returncode == 0, done.stdout + done.stderr
        folder = unpacked
    if not (folder / "python.exe").is_file() or not (folder / "build_manifest.json").is_file():
        raise pytest.UsageError(f"--release {folder}: not a finished release folder (python.exe and "
                                f"build_manifest.json are needed); run packaging/build_release.py build.")
    return folder


@pytest.fixture(scope="session", autouse=True)
def _csi_settings_files(request):
    """With ``--csi``, restore the engineer's ``ETABS.ini`` and ``SAP2000v27.ini`` after the live tests, whose program
    instances rewrite their recent-file lists (ROADMAP.md §1c, P3 item)."""
    if not request.config.getoption("--csi"):
        yield
        return
    from struct_link.backends.csi.settings_files import preserved_settings_files

    with preserved_settings_files():
        yield
