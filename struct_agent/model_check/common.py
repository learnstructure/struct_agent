"""
Shared constants, Rule 8 dropped-item helpers, unit/default helpers, and geometry/material predicates
for deterministic model checks MC01–MC10.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from struct_core import (
    AppliedDefault,
    DroppedItem,
    DroppedItemKind,
    ModelCheckFinding,
    ModelReadReport,
    NotChecked,
    Project,
    parse_units,
)

from ..tools.units_input import unit_label  # noqa: F401 - re-exported for check modules
from .names import OBJECT_LIST_LIMIT

_ZERO_TOL = 1e-12
_GEOM_REL_TOL = 1e-6

CheckFn = Callable[[Project, ModelReadReport], Tuple[List[ModelCheckFinding], List[NotChecked]]]


@dataclass(frozen=True)
class CheckSpec:
    """Registry metadata and entry point for one deterministic model check."""

    check_id: str
    title: str
    basis: str
    func: CheckFn


# ── Rule 8 dropped-item classifiers (by DroppedItem.kind) ──────────────────────

def _dropped_by_kinds(
    dropped_items: Sequence[DroppedItem],
    kinds: Sequence[DroppedItemKind],
) -> List[DroppedItem]:
    """Return dropped items whose structured ``kind`` is in ``kinds``."""
    wanted = set(kinds)
    return [item for item in dropped_items if item.kind in wanted]


def _format_dropped_sample(items: Sequence[DroppedItem]) -> str:
    """The labels of dropped items for NotChecked explanations: at most ``OBJECT_LIST_LIMIT``, then 'and N more'."""
    labels = list(dict.fromkeys(item.label for item in items))
    head = "; ".join(labels[:OBJECT_LIST_LIMIT])
    rest = len(labels) - OBJECT_LIST_LIMIT
    return head + (f"; and {rest} more" if rest > 0 else "")


# ── Shared unit, default, geometry, support, material, and case helpers ────────

def _resolve_model_units(project: Project, read_report: ModelReadReport) -> Any:
    if project.metadata is not None and project.metadata.units is not None:
        return project.metadata.units
    if project.model is not None and project.model.units is not None:
        return project.model.units
    if read_report.units:
        return parse_units(read_report.units)
    return None


def _record_applied_default(
    project: Project,
    rec: AppliedDefault,
    defaults_applied: Optional[List[AppliedDefault]],
) -> None:
    if defaults_applied is not None:
        defaults_applied.append(rec)
    existing_keys = {
        (d.name, d.applies_to, d.value, d.unit)
        for d in project.defaults_applied
    }
    if (rec.name, rec.applies_to, rec.value, rec.unit) not in existing_keys:
        project.defaults_applied.append(rec)


def _node_coords_map(model: Any) -> Dict[str, Tuple[float, float, float]]:
    return {
        str(n.id): (float(n.x), float(n.y), float(getattr(n, "z", 0.0)))
        for n in model.nodes
    }


def _is_active_support(sup: Any) -> bool:
    return (
        bool(sup.ux)
        or bool(sup.uy)
        or bool(sup.uz)
        or bool(sup.rx)
        or bool(sup.ry)
        or bool(sup.rz)
        or float(sup.kx) > 0.0
        or float(sup.ky) > 0.0
        or float(sup.kz) > 0.0
        or float(sup.krx) > 0.0
        or float(sup.kry) > 0.0
        or float(sup.krz) > 0.0
    )


def _active_support_nodes(model: Any) -> Set[str]:
    return {str(sup.node_id) for sup in model.supports if _is_active_support(sup)}


def _element_is_concrete(model: Any, elem: Any) -> bool:
    mat = model.material_of(elem)
    if mat is None:
        return False
    if getattr(mat, "type", None) == "concrete":
        return True
    name_val = getattr(mat, "name", None)
    return isinstance(name_val, str) and name_val.strip().lower() == "concrete"


def _element_is_steel(model: Any, elem: Any) -> bool:
    mat = model.material_of(elem)
    if mat is None:
        return False
    if getattr(mat, "type", None) == "steel":
        return True
    name_val = getattr(mat, "name", None)
    return isinstance(name_val, str) and "steel" in name_val.strip().lower()


def _is_rsa_analysis_case(ac: Any) -> bool:
    ct = str(getattr(ac, "case_type", "") or "").upper()
    return (
        getattr(ac, "rsa_function", None) is not None
        or "RESPONSE SPECTRUM" in ct
        or "RESPSPEC" in ct
    )


def _is_lateral_analysis_case(ac: Any) -> bool:
    ct = str(getattr(ac, "case_type", "") or "").upper()
    return _is_rsa_analysis_case(ac) or "TIME HISTORY" in ct or "HIST" in ct
