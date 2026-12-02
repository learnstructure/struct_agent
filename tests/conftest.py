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
    if config.getoption("--csi"):
        return
    skip_live = pytest.mark.skip(reason="Live SAP2000/ETABS test; run pytest --csi to include it.")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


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
