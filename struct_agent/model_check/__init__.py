"""
Deterministic model checks (MC01–MC10) and check registry for imported CSI models.
"""

from .combinations import check_mc08
from .common import CheckFn, CheckSpec
from .joints import check_mc01, check_mc02, check_mc03, check_mc04
from .loads import check_mc05, check_mc07
from .mass import check_mc06
from .registry import CHECK_REGISTRY, run_checks
from .stiffness import check_mc09, check_mc10

__all__ = [
    "CHECK_REGISTRY",
    "CheckFn",
    "CheckSpec",
    "check_mc01",
    "check_mc02",
    "check_mc03",
    "check_mc04",
    "check_mc05",
    "check_mc06",
    "check_mc07",
    "check_mc08",
    "check_mc09",
    "check_mc10",
    "run_checks",
]
