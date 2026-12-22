"""
Deterministic model check MC06 (effective seismic weight W and mass source definition, ASCE 7-22 §12.7.2).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from struct_core import DroppedItem, ModelCheckFinding, ModelReadReport, NotChecked, Project
from struct_link.backends.csi.mapping import imported_element_mass, load_type_from_csi

from .codes import model_seismic_gate, with_note
from .common import _ZERO_TOL, _dropped_by_kinds, _format_dropped_sample

_MIN_STORAGE_LIVE_MASS_FACTOR = 0.25


def _has_explicit_loads(lc: Any) -> bool:
    return bool(
        lc.point_loads
        or any(not dl.is_self_weight for dl in lc.element_loads)
        or lc.element_point_loads
        or any(not sl.is_self_weight for sl in lc.shell_loads)
        or lc.area_loads
    )


def _select_active_mass_source(
    inv_ms: Sequence[Any],
    dropped_ms: Sequence[DroppedItem],
) -> Tuple[Optional[Any], List[NotChecked]]:
    """Select the program's default mass source, or return ``(None, not_checked)`` if missing/ambiguous/dropped."""
    if not inv_ms:
        if dropped_ms:
            sample = _format_dropped_sample(dropped_ms)
            return None, [
                NotChecked(
                    item="MC06",
                    reason=f"Mass source definition was dropped on import and was not checked ({sample}).",
                )
            ]
        return None, [NotChecked(item="MC06", reason="No mass source is recorded in the program inventory.")]

    not_checked: List[NotChecked] = []
    default_ms_list = [ms for ms in inv_ms if ms.is_default]
    if len(default_ms_list) == 1:
        active_ms = default_ms_list[0]
        for other in inv_ms:
            if other is not active_ms:
                not_checked.append(
                    NotChecked(
                        item=f"MC06 (mass source {other.name})",
                        reason=(
                            f"Mass source '{other.name}' is not the program's default mass source "
                            f"('{active_ms.name}') and was not checked."
                        ),
                    )
                )
    elif len(inv_ms) == 1:
        active_ms = inv_ms[0]
    else:
        return None, [
            NotChecked(
                item="MC06",
                reason="Multiple mass sources are defined and no unique default mass source is marked.",
            )
        ]

    active_ms_dropped = [
        item
        for item in dropped_ms
        if not item.object_ids or active_ms.name in item.object_ids or active_ms.name.lower() in item.label.lower()
    ]
    if active_ms_dropped:
        return None, [
            NotChecked(
                item="MC06",
                reason=(
                    f"Default mass source '{active_ms.name}' could not be imported cleanly "
                    f"({_format_dropped_sample(active_ms_dropped)}) and was not checked."
                ),
            )
        ]
    return active_ms, not_checked


def _self_mass_drop(item: DroppedItem, inventory: Any) -> bool:
    """Whether the reader dropped this mass source only because the ecosystem cannot count its element self-mass as
    the program does (``struct_link.backends.csi.mapping.imported_element_mass``, core step C15b). MC06 checks such a
    source in the program inventory, as the program states it."""
    if len(item.object_ids) != 1:
        return False
    source = next((ms for ms in inventory.mass_sources if ms.name == item.object_ids[0]), None)
    if source is None:
        return False
    sw_mult = {lp.name: float(lp.self_weight_multiplier) for lp in inventory.load_patterns}
    loads = [(x.load_pattern, float(x.multiplier)) for x in source.loads]
    if any(p not in sw_mult for p, _ in loads):  # a pattern the program inventory does not hold: not decided here
        return False
    return imported_element_mass(source.name, source.include_elements, loads, sw_mult, program="CSI")[0] is None


def _check_mc06_double_counted_self_mass(active_ms: Any, sw_upper: Set[str]) -> List[ModelCheckFinding]:
    """Flag error when element self-mass is enabled and a self-weight pattern is also included in ``loads``."""
    findings: List[ModelCheckFinding] = []
    if active_ms.include_elements and active_ms.include_loads:
        seen_double: Set[str] = set()
        for msl in active_ms.loads:
            key = msl.load_pattern.upper()
            if abs(float(msl.multiplier)) > _ZERO_TOL and key in sw_upper and key not in seen_double:
                seen_double.add(key)
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="error",
                        objects=[("mass_source", active_ms.name), ("load_pattern", msl.load_pattern)],
                        clause="ASCE 7-22 §12.7.2",
                        message=(
                            f"Mass source '{active_ms.name}' enables element self-mass and also includes self-weight "
                            f"load pattern '{msl.load_pattern}' (multiplier {float(msl.multiplier):g}); element mass "
                            "is counted twice."
                        ),
                    )
                )
    return findings


def _classify_mc06_load_patterns(
    inv_patterns: Sequence[Any],
    lc_by_upper: Dict[str, Any],
) -> Tuple[List[Tuple[Any, Optional[Any], Optional[str]]], bool]:
    classified_patterns: List[Tuple[Any, Optional[Any], Optional[str]]] = []
    has_storage_live = False
    for lp in inv_patterns:
        key = lp.name.upper()
        lc = lc_by_upper[key] if key in lc_by_upper else None
        load_type: Optional[str] = None
        if lp.program_type is not None and lp.program_type.strip():
            mapped, recognized = load_type_from_csi(lp.program_type)
            if recognized:
                load_type = mapped
                if load_type == "live" and (
                    "storage" in lp.name.lower()
                    or (lc is not None and getattr(lc, "load_type", None) == "storage_live")
                ):
                    load_type = "storage_live"
        if load_type is None and lc is not None and getattr(lc, "load_type", None):
            load_type = lc.load_type
        if load_type == "storage_live":
            has_storage_live = True
        classified_patterns.append((lp, lc, load_type))
    return classified_patterns, has_storage_live


def _check_mc06_dead_pattern(
    lp: Any,
    active_ms: Any,
    *,
    has_sw: bool,
    has_explicit: bool,
    mult: float,
    in_ms: bool,
    has_dropped_loads: bool,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    if not in_ms:
        if has_explicit:
            findings.append(
                ModelCheckFinding(
                    check_id="MC06",
                    severity="warning",
                    objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                    clause="ASCE 7-22 §12.7.2",
                    message=(
                        f"Dead/superimposed dead pattern '{lp.name}' carries loads but is not included in "
                        f"mass source '{active_ms.name}'."
                    ),
                )
            )
        elif has_sw and not active_ms.include_elements:
            findings.append(
                ModelCheckFinding(
                    check_id="MC06",
                    severity="warning",
                    objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                    clause="ASCE 7-22 §12.7.2",
                    message=(
                        f"Mass source '{active_ms.name}' disables element self-mass and omits self-weight "
                        f"dead pattern '{lp.name}', so structural self-weight is omitted from seismic weight."
                    ),
                )
            )
        elif not has_sw and has_dropped_loads:
            not_checked.append(
                NotChecked(
                    item=f"MC06 (load pattern {lp.name})",
                    reason=(
                        f"Dead/superimposed dead pattern '{lp.name}' has no imported explicit loads, and "
                        "load or element data were dropped on import; omission from mass source was not checked."
                    ),
                )
            )
    elif mult < 1.0 - _ZERO_TOL:
        findings.append(
            ModelCheckFinding(
                check_id="MC06",
                severity="warning",
                objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                clause="ASCE 7-22 §12.7.2",
                message=(
                    f"Dead/superimposed dead pattern '{lp.name}' has multiplier {mult:g} (< 1.0) in mass "
                    f"source '{active_ms.name}'; effective seismic weight W includes 100% of dead load."
                ),
            )
        )
    return findings, not_checked


def _check_mc06_storage_live_pattern(
    lp: Any,
    active_ms: Any,
    *,
    has_explicit: bool,
    mult: float,
    in_ms: bool,
    has_dropped_loads: bool,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    if not in_ms:
        if has_explicit:
            findings.append(
                ModelCheckFinding(
                    check_id="MC06",
                    severity="warning",
                    objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                    clause="ASCE 7-22 §12.7.2 Item 1",
                    message=(
                        f"Storage live load pattern '{lp.name}' carries loads but is not included in mass "
                        f"source '{active_ms.name}'; ASCE 7-22 §12.7.2 Item 1 requires at least 25% of "
                        "storage floor live load (unless Exception (a) <= 5% applies)."
                    ),
                )
            )
        elif has_dropped_loads:
            not_checked.append(
                NotChecked(
                    item=f"MC06 (load pattern {lp.name})",
                    reason=(
                        f"Storage live pattern '{lp.name}' has no imported loads, and load/element data were "
                        "dropped on import; omission from mass source was not checked."
                    ),
                )
            )
    elif mult < _MIN_STORAGE_LIVE_MASS_FACTOR - _ZERO_TOL:
        findings.append(
            ModelCheckFinding(
                check_id="MC06",
                severity="warning",
                objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                clause="ASCE 7-22 §12.7.2 Item 1",
                message=(
                    f"Storage live load pattern '{lp.name}' has multiplier {mult:g} (< 0.25) in mass source "
                    f"'{active_ms.name}'; ASCE 7-22 §12.7.2 Item 1 requires at least 25%."
                ),
            )
        )
    return findings, not_checked


def _check_mc06_live_pattern(
    lp: Any,
    load_type: str,
    active_ms: Any,
    *,
    has_explicit: bool,
    mult: float,
    in_ms: bool,
    has_dropped_loads: bool,
    has_storage_live: bool,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    if load_type == "storage_live":
        return _check_mc06_storage_live_pattern(
            lp, active_ms, has_explicit=has_explicit, mult=mult, in_ms=in_ms, has_dropped_loads=has_dropped_loads
        )
    findings: List[ModelCheckFinding] = []
    if load_type == "live" and in_ms:
        if has_storage_live:
            findings.append(
                ModelCheckFinding(
                    check_id="MC06",
                    severity="warning",
                    objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                    clause="ASCE 7-22 §12.7.2 Item 1",
                    message=(
                        f"Floor live load pattern '{lp.name}' is included in mass source '{active_ms.name}' "
                        f"(multiplier {mult:g}); ASCE 7-22 §12.7.2 includes floor live load (>= 25%) only for "
                        "storage areas, and Exception (b) excludes public garages and open parking structures."
                    ),
                )
            )
        else:
            findings.append(
                ModelCheckFinding(
                    check_id="MC06",
                    severity="info",
                    objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                    clause="ASCE 7-22 §12.7.2 Item 1",
                    message=(
                        f"Effective seismic weight W includes {mult:g} of floor live load pattern "
                        f"'{lp.name}' in mass source '{active_ms.name}'; §12.7.2 Item 1 requires floor live "
                        "load only in storage areas (at least 25%); including it raises W and the base shear; "
                        "confirm it is intended."
                    ),
                )
            )
    elif load_type == "roof_live" and in_ms:
        findings.append(
            ModelCheckFinding(
                check_id="MC06",
                severity="warning",
                objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                clause="ASCE 7-22 §12.7.2",
                message=(
                    f"Roof live load pattern '{lp.name}' is included in mass source '{active_ms.name}' "
                    f"(multiplier {mult:g}); ASCE 7-22 §12.7.2 does not include roof live load Lr in W."
                ),
            )
        )
    return findings, []


def check_mc06(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC06 — Mass source check from ``read_report.inventory.mass_sources`` (not the mapped ``struct_core.MassSource``).
    """
    # ASCE 7-22 §12.7.2 (p. 123; PDF p. 184): Effective seismic weight W includes dead load above the base plus
    # storage floor live load (>= 25%), partition weight, permanent equipment, snow (> 45 psf), roof gardens, fluids.
    gate = model_seismic_gate(read_report.inventory)
    if not gate.runs:
        return [], [NotChecked(item="MC06", reason=gate.reason[0].upper() + gate.reason[1:] + ".")]
    dropped = read_report.dropped_items
    dropped_ms = [d for d in _dropped_by_kinds(dropped, ("mass_source",))
                  if "INCLUDELATERALMASS" not in d.label and not _self_mass_drop(d, read_report.inventory)]
    active_ms, not_checked = _select_active_mass_source(read_report.inventory.mass_sources, dropped_ms)
    if active_ms is None:
        return [], not_checked

    dropped_lp = _dropped_by_kinds(dropped, ("load_pattern",))
    if dropped_lp:
        not_checked.append(
            NotChecked(
                item="MC06 (dropped load patterns)",
                reason=f"Dropped load pattern(s) were not checked against '{active_ms.name}' ({_format_dropped_sample(dropped_lp)}).",
            )
        )
    dropped_mw = [d for d in _dropped_by_kinds(dropped, ("area_property",)) if "mass/weight modifiers" in d.label.lower()]
    if dropped_mw:
        not_checked.append(
            NotChecked(
                item="MC06 (area mass/weight modifiers)",
                reason=(
                    "Area mass/weight modifiers were dropped on import, so element mass scaling on those areas was "
                    f"not checked ({_format_dropped_sample(dropped_mw)})."
                ),
            )
        )

    inv_patterns = read_report.inventory.load_patterns
    lc_by_upper = {str(lc.id).upper(): lc for lc in project.model.load_patterns}
    sw_upper = {lp.name.upper() for lp in inv_patterns if abs(float(lp.self_weight_multiplier)) > _ZERO_TOL}

    active_load_mult: Dict[str, float] = {}
    if active_ms.include_loads:
        for msl in active_ms.loads:
            key = msl.load_pattern.upper()
            prev = active_load_mult[key] if key in active_load_mult else 0.0
            active_load_mult[key] = prev + float(msl.multiplier)

    findings = _check_mc06_double_counted_self_mass(active_ms, sw_upper)
    has_dropped_loads = bool(_dropped_by_kinds(dropped, ("load", "frame", "area")))
    classified_patterns, has_storage_live = _classify_mc06_load_patterns(inv_patterns, lc_by_upper)

    for lp, lc, load_type in classified_patterns:
        key = lp.name.upper()
        has_sw = key in sw_upper
        has_explicit = _has_explicit_loads(lc) if lc is not None else False
        mult = active_load_mult[key] if key in active_load_mult else 0.0
        in_ms = abs(mult) > _ZERO_TOL
        if load_type in ("dead", "super_dead"):
            p_find, p_nc = _check_mc06_dead_pattern(
                lp, active_ms, has_sw=has_sw, has_explicit=has_explicit, mult=mult, in_ms=in_ms,
                has_dropped_loads=has_dropped_loads,
            )
        elif load_type in ("storage_live", "live", "roof_live"):
            p_find, p_nc = _check_mc06_live_pattern(
                lp, load_type, active_ms, has_explicit=has_explicit, mult=mult, in_ms=in_ms,
                has_dropped_loads=has_dropped_loads, has_storage_live=has_storage_live,
            )
        else:
            continue
        findings.extend(p_find)
        not_checked.extend(p_nc)

    return with_note(findings, gate.note), not_checked
