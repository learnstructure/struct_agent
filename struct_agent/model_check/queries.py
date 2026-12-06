"""
Read-only model queries for imported SAP2000 and ETABS models (MODEL_CHECK_PLAN.md §5).

One query function per topic: sections, load_patterns, cases, combinations, mass_source,
materials, stories, seismic_criteria. Every answer names objects with their program labels and lists what
could not be included and why.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import ModelReadReport, Project
from struct_load.engine.geometry import detect_model_dimensionality, resolve_vertical_axis

from ._query_helpers import (
    STORY_ASSIGNMENT_RULE,
    _StoryResolver,
    _evaluate_imported_pattern,
    _format_dropped_entries,
    _note,
    _shell_geometry_maps,
)
from .common import _resolve_model_units, unit_label

VALID_TOPICS: Tuple[str, ...] = (
    "sections",
    "load_patterns",
    "cases",
    "combinations",
    "mass_source",
    "materials",
    "stories",
    "seismic_criteria",
)


def _section_properties(sec: Any, category: str) -> Dict[str, Any]:
    if category == "shell":
        return {
            "section_type": f"{sec.behavior} ({sec.plate_theory})",
            "thickness": float(sec.thickness),
            "bending_thickness": float(sec.effective_bending_thickness),
            "material_id": str(sec.material_id),
        }
    sec_type = str(getattr(sec, "type", "general"))
    props: Dict[str, Any] = {"section_type": sec_type, "material_id": str(sec.material_id)}
    if sec_type == "rectangular":
        props["b"], props["h"] = float(sec.b), float(sec.h)
    elif sec_type == "circular":
        props["d"] = float(sec.d)
    else:
        props["A"], props["I3"], props["I2"], props["J"] = float(sec.A), float(sec.I3), float(sec.I2), float(sec.J)
    if getattr(sec, "rebar_material_id", None) is not None:
        props["rebar_material_id"] = str(sec.rebar_material_id)
    if getattr(sec, "cover", None) is not None:
        props["cover"] = float(sec.cover)
    return props


def _collect_section_usage(
    elements: Sequence[Any],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    kind: str,
    known_ids: set[str],
) -> Tuple[Dict[str, Dict[str, List[str]]], List[str]]:
    by_sec_story: Dict[str, Dict[str, List[str]]] = {}
    missing_refs: List[str] = []
    for obj in elements:
        sid = str(getattr(obj, "section_id", ""))
        label = read_report.format_object(kind, obj.id)
        if sid not in known_ids:
            missing_refs.append(f"{kind} {label} -> missing section {sid!r}")
            continue
        st = resolver.story_of_frame(obj) if kind == "frame" else resolver.story_of_shell(obj)
        by_sec_story.setdefault(sid, {}).setdefault(st, []).append(label)
    return by_sec_story, missing_refs


def query_sections(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List every frame and shell section with its type, material, and objects counted by story."""
    model = project.model
    resolver = _StoryResolver.from_model(model, read_report)
    units = _resolve_model_units(project, read_report)
    mat_types = {str(m.id): str(getattr(m, "type", "unknown")) for m in model.materials}

    frame_usage, missing_f = _collect_section_usage(
        model.elements, resolver, read_report, "frame", {str(s.id) for s in model.sections}
    )
    shell_usage, missing_s = _collect_section_usage(
        model.shell_elements, resolver, read_report, "area", {str(s.id) for s in model.shell_sections}
    )

    entries: List[Dict[str, Any]] = []
    for category, secs, usage_map in (("frame", model.sections, frame_usage), ("shell", model.shell_sections, shell_usage)):
        for sec in secs:
            sid = str(sec.id)
            props = _section_properties(sec, category)
            mid = props["material_id"]
            story_objs = usage_map[sid] if sid in usage_map else {}
            ordered_stories = resolver.ordered_story_names(list(story_objs.keys()))
            entries.append(
                {
                    "id": sid,
                    "name": getattr(sec, "name", None) or sid,
                    "category": category,
                    **props,
                    "material_type": mat_types[mid] if mid in mat_types else None,
                    "object_count": sum(len(v) for v in story_objs.values()),
                    "count_by_story": {st: len(story_objs[st]) for st in ordered_stories},
                    "objects_by_story": {st: list(story_objs[st]) for st in ordered_stories},
                }
            )

    not_included = _format_dropped_entries(read_report, ("section", "frame", "area", "frame_property", "area_property"))
    for ref_msg in missing_f + missing_s:
        not_included.append(
            _note("Missing section reference", "section", [ref_msg], f"Object references a missing section ({ref_msg}).")
        )
    return {
        "topic": "sections",
        "length_unit": unit_label(units, "length") if units is not None else None,
        "story_assignment_rule": STORY_ASSIGNMENT_RULE,
        "section_count": len(entries),
        "sections": entries,
        "not_included": not_included,
    }


def _unimported_pattern_entry(lp: Any) -> Dict[str, Any]:
    return {
        "name": lp.name,
        "program_type": lp.program_type,
        "self_weight_multiplier": float(lp.self_weight_multiplier),
        "auto_load": lp.auto_load,
        "imported": False,
        "imported_load_type": None,
        "self_weight_included": False,
        "counts": None,
        "explicit_totals_global": None,
        "self_weight_totals_global": None,
        "totals_by_story": None,
        "totals_global": None,
    }


def query_load_patterns(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List each inventory load pattern with its program type, import status, and story/global load totals."""
    model = project.model
    units = _resolve_model_units(project, read_report)
    is_2d = detect_model_dimensionality(model) == "2d"
    v_axis = resolve_vertical_axis(model, is_3d=not is_2d)
    resolver = _StoryResolver.from_model(model, read_report)

    lc_by_upper = {str(lc.id).upper(): lc for lc in model.load_cases}
    elements_map = {str(el.id): el for el in model.elements}
    shells_map = {str(sh.id): sh for sh in model.shell_elements}
    shell_area_map, shell_axes_map = _shell_geometry_maps(model)

    notes: List[Dict[str, Any]] = []
    entries: List[Dict[str, Any]] = []
    seen_upper: set[str] = set()
    ctx = dict(
        model=model, units=units, elements_map=elements_map, shells_map=shells_map,
        shell_area_map=shell_area_map, shell_axes_map=shell_axes_map,
        resolver=resolver, read_report=read_report, is_2d=is_2d, v_axis=v_axis, notes=notes,
    )

    for lp in read_report.inventory.load_patterns:
        key = lp.name.upper()
        seen_upper.add(key)
        lc = lc_by_upper[key] if key in lc_by_upper else None
        if lc is None:
            entries.append(_unimported_pattern_entry(lp))
            notes.append(
                _note(
                    f"Load pattern '{lp.name}'",
                    "load_pattern",
                    [lp.name],
                    f"Load pattern '{lp.name}' is in the program inventory but was not imported into StructuralModel.",
                )
            )
            continue
        entries.append(_evaluate_imported_pattern(lp.name, lp.program_type, float(lp.self_weight_multiplier), lp.auto_load, lc, **ctx))

    for lc in model.load_cases:
        if str(lc.id).upper() not in seen_upper:
            entries.append(
                _evaluate_imported_pattern(
                    str(lc.id), None, 1.0 if lc.include_self_weight else 0.0, lc.auto_load, lc, **ctx
                )
            )

    not_included = _format_dropped_entries(
        read_report, ("load_pattern", "load", "frame", "area", "joint", "area_property")
    )
    not_included.extend(notes)
    return {
        "topic": "load_patterns",
        "force_unit": str(units.force) if units is not None else None,
        "directions": ["FX", "FY"] if is_2d else ["FX", "FY", "FZ"],
        "story_assignment_rule": STORY_ASSIGNMENT_RULE,
        "pattern_count": len(entries),
        "load_patterns": entries,
        "not_included": not_included,
    }


def query_cases(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List every analysis case from the program inventory and its imported representation if present."""
    model = project.model
    ac_by_upper = {str(ac.id).upper(): ac for ac in model.analysis_cases}
    entries: List[Dict[str, Any]] = []
    seen_upper: set[str] = set()

    for pc in read_report.inventory.analysis_cases:
        key = pc.name.upper()
        seen_upper.add(key)
        ac = ac_by_upper[key] if key in ac_by_upper else None
        item: Dict[str, Any] = {
            "name": pc.name,
            "case_type": pc.case_type,
            "rsa_function": pc.rsa_function,
            "rsa_function_type": pc.rsa_function_type,
            "sds": pc.sds,
            "imported": ac is not None,
        }
        if ac is not None:
            item["model_type"] = getattr(ac, "type", None)
            for attr, cast in (
                ("num_modes", int),
                ("direction", str),
                ("combination", str),
                ("damping_ratio", float),
                ("scale_factor", float),
                ("load_case_id", str),
                ("load_combination_id", str),
            ):
                val = getattr(ac, attr, None)
                if val is not None:
                    item[attr] = cast(val)
        entries.append(item)

    for ac in model.analysis_cases:
        if str(ac.id).upper() not in seen_upper:
            entries.append(
                {
                    "name": str(ac.id),
                    "case_type": str(getattr(ac, "type", "unknown")),
                    "rsa_function": getattr(ac, "function_name", None),
                    "rsa_function_type": None,
                    "sds": getattr(ac, "sds", None),
                    "imported": True,
                    "model_type": getattr(ac, "type", None),
                }
            )

    return {
        "topic": "cases",
        "case_count": len(entries),
        "cases": entries,
        "not_included": _format_dropped_entries(read_report, ("analysis_case",)),
    }


def query_combinations(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List every load combination exactly as the program states it. ``generated_by_design`` is True for a
    combination the program generates for design (ETABS IsAuto), False for one the engineer defined, and None where
    the program does not state it."""
    model = project.model
    imported_upper = {str(c.id).upper() for c in model.load_combinations}
    entries: List[Dict[str, Any]] = []
    seen_upper: set[str] = set()

    for combo in read_report.inventory.combinations:
        seen_upper.add(combo.name.upper())
        terms = [{"case_name": str(t.case_name), "scale_factor": float(t.scale_factor)} for t in combo.terms]
        entries.append(
            {
                "name": combo.name,
                "combo_type": combo.combo_type,
                "terms": terms,
                "expression": " + ".join(f"{t['scale_factor']:g}*{t['case_name']}" for t in terms),
                "imported": combo.name.upper() in imported_upper,
                "generated_by_design": combo.generated_by_design,
            }
        )

    for c in model.load_combinations:
        if str(c.id).upper() not in seen_upper:
            terms = [{"case_name": str(f.load_case_id), "scale_factor": float(f.factor)} for f in c.factors]
            entries.append(
                {
                    "name": str(c.id),
                    "combo_type": str(c.method),
                    "terms": terms,
                    "expression": " + ".join(f"{t['scale_factor']:g}*{t['case_name']}" for t in terms),
                    "imported": True,
                    "generated_by_design": None,
                }
            )

    prefs = read_report.inventory.design_preferences
    pref_info = None if prefs is None else {
        "concrete_code": prefs.concrete_code,
        "concrete_auto_combinations": prefs.concrete_auto_combinations,
        "steel_code": prefs.steel_code,
        "steel_auto_combinations": prefs.steel_auto_combinations,
    }
    return {
        "topic": "combinations",
        "combination_count": len(entries),
        "combinations": entries,
        "design_preferences": pref_info,
        "not_included": _format_dropped_entries(read_report, ("combination",)),
    }


def _serialize_core_mass_source(ms: Optional[Any]) -> Optional[Dict[str, Any]]:
    if ms is None:
        return None
    return {
        "id": str(ms.id),
        "name": getattr(ms, "name", None) or str(ms.id),
        "include_element_mass": bool(ms.include_element_mass),
        "include_added_mass": bool(ms.include_added_mass),
        "lateral_only": bool(ms.lateral_only),
        "factors": [{"load_case_id": str(f.load_case_id), "factor": float(f.factor)} for f in ms.factors],
    }


def query_mass_source(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """Return mass source definitions as the program states them and the mapped struct_core mass source."""
    model = project.model
    prog_sources = [
        {
            "name": ms.name,
            "is_default": bool(ms.is_default),
            "include_elements": bool(ms.include_elements),
            "include_added_mass": bool(ms.include_added_mass),
            "include_loads": bool(ms.include_loads),
            "loads": [{"load_pattern": str(item.load_pattern), "multiplier": float(item.multiplier)} for item in ms.loads],
        }
        for ms in read_report.inventory.mass_sources
    ]
    return {
        "topic": "mass_source",
        "program_mass_sources": prog_sources,
        "mapped_mass_source": _serialize_core_mass_source(getattr(model, "mass_source", None)),
        "mapped_mass_sources": [_serialize_core_mass_source(ms) for ms in (getattr(model, "mass_sources", None) or [])],
        "not_included": _format_dropped_entries(read_report, ("mass_source", "joint_mass", "load", "area_property")),
    }


def query_materials(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List every material in the model with its properties and the sections/objects using it."""
    model = project.model
    units = _resolve_model_units(project, read_report)

    frame_secs: Dict[str, List[str]] = {}
    for sec in model.sections:
        frame_secs.setdefault(str(sec.material_id), []).append(str(sec.id))
    shell_secs: Dict[str, List[str]] = {}
    for sec in model.shell_sections:
        shell_secs.setdefault(str(sec.material_id), []).append(str(sec.id))

    sec_counts: Dict[str, int] = {}
    for obj in list(model.elements) + list(model.shell_elements):
        sid = str(obj.section_id)
        sec_counts[sid] = (sec_counts[sid] + 1) if sid in sec_counts else 1

    entries: List[Dict[str, Any]] = []
    for mat in model.materials:
        mid = str(mat.id)
        f_list = frame_secs[mid] if mid in frame_secs else []
        s_list = shell_secs[mid] if mid in shell_secs else []
        item: Dict[str, Any] = {
            "id": mid,
            "name": getattr(mat, "name", None) or mid,
            "type": str(getattr(mat, "type", "unknown")),
            "E": float(mat.E) if getattr(mat, "E", None) is not None else None,
            "nu": float(mat.nu) if getattr(mat, "nu", None) is not None else None,
            "unit_weight": float(mat.unit_weight) if getattr(mat, "unit_weight", None) is not None else None,
            "rho": float(mat.rho) if getattr(mat, "rho", None) is not None else None,
            "used_by_frame_sections": f_list,
            "used_by_shell_sections": s_list,
            "object_count": sum(sec_counts[sid] for sid in f_list + s_list if sid in sec_counts),
        }
        for attr in ("fc", "fy", "fu", "Et"):
            val = getattr(mat, attr, None)
            if val is not None:
                item[attr] = float(val)
        entries.append(item)

    return {
        "topic": "materials",
        "units": {
            "stress": unit_label(units, "stress") if units is not None else None,
            "weight_density": unit_label(units, "weight_density") if units is not None else None,
            "mass": str(units.mass) if units is not None else None,
        },
        "material_count": len(entries),
        "materials": entries,
        "not_included": _format_dropped_entries(read_report, ("material",)),
    }


def _count_story_objects(
    objects: Sequence[Any],
    kind: str,
    story_fn: Any,
    read_report: ModelReadReport,
    unassigned_objs: List[str],
) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for obj in objects:
        st = story_fn(obj.id if kind == "joint" else obj)
        counts[st] = (counts[st] + 1) if st in counts else 1
        if st == "Unassigned":
            unassigned_objs.append(f"{kind} {read_report.format_object(kind, obj.id)}")
    return counts


def query_stories(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """List story levels, base elevation, heights, object counts per level, and diaphragms."""
    model = project.model
    units = _resolve_model_units(project, read_report)
    resolver = _StoryResolver.from_model(model, read_report)

    unassigned_objs: List[str] = []
    joint_counts = _count_story_objects(model.nodes, "joint", resolver.story_of_joint, read_report, unassigned_objs)
    frame_counts = _count_story_objects(model.elements, "frame", resolver.story_of_frame, read_report, unassigned_objs)
    area_counts = _count_story_objects(model.shell_elements, "area", resolver.story_of_shell, read_report, unassigned_objs)

    diaphs_by_story: Dict[str, List[str]] = {}
    for d in model.diaphragms:
        for st in {resolver.story_of_joint(nid) for nid in d.node_ids}:
            diaphs_by_story.setdefault(st, []).append(str(d.id))

    level_rows: List[Dict[str, Any]] = []
    prev_z: Optional[float] = None
    for name, elev in resolver.levels:
        height = None if prev_z is None or name == "Base" else round(float(elev - prev_z), 6)
        level_rows.append(
            {
                "name": name,
                "elevation": round(float(elev), 6),
                "height": height,
                "joint_count": joint_counts[name] if name in joint_counts else 0,
                "frame_count": frame_counts[name] if name in frame_counts else 0,
                "area_count": area_counts[name] if name in area_counts else 0,
                "diaphragms": sorted(set(diaphs_by_story[name])) if name in diaphs_by_story else [],
            }
        )
        prev_z = float(elev)

    not_included = _format_dropped_entries(read_report, ("joint", "frame", "area", "diaphragm"))
    if unassigned_objs:
        not_included.append(
            _note(
                "Objects outside named story levels",
                "joint",
                unassigned_objs,
                "Objects could not be matched to a story level or Base elevation.",
            )
        )
    return {
        "topic": "stories",
        "length_unit": unit_label(units, "length") if units is not None else None,
        "base_elevation": resolver.base_elevation,
        "base_elevation_source": resolver.base_elevation_source,
        "stories_source": resolver.stories_source,
        "story_assignment_rule": STORY_ASSIGNMENT_RULE,
        "story_count": len(resolver.stories),
        "levels": level_rows,
        "program_diaphragms": [
            {"name": d.name, "rigidity": d.rigidity, "assigned_to": d.assigned_to, "assignment_count": int(d.assignment_count)}
            for d in read_report.inventory.diaphragms
        ],
        "not_included": not_included,
    }


def _program_seismic_inventory_summary(read_report: ModelReadReport) -> Dict[str, Any]:
    """Program-stated seismic sources of ProgramInventory for describe_model('seismic_criteria')."""
    from struct_link.backends.csi.mapping import load_type_from_csi
    from struct_link.backends.csi.seismic_criteria_import import _collect_rs_functions

    inv = read_report.inventory
    pats: List[Dict[str, Any]] = []
    for lp in inv.load_patterns:
        if lp.auto_load is None:
            continue
        if lp.program_type:
            lt, recognized = load_type_from_csi(lp.program_type)
            if recognized and lt != "seismic":
                continue
        pats.append(
            {
                "name": lp.name,
                "program_type": lp.program_type,
                "auto_load": lp.auto_load,
                "directions": list(lp.seismic_directions) if lp.seismic_directions is not None else None,
                "r_factor": lp.r_factor,
                "omega_0": lp.omega_0,
                "cd": lp.cd,
                "importance_factor": lp.importance_factor,
                "sds": lp.sds,
                "sd1": lp.sd1,
                "s1": lp.s1,
                "ss": lp.ss,
                "tl": lp.tl,
                "site_class": lp.site_class,
                "rho": lp.rho,
                "seismic_design_category": lp.seismic_design_category,
            }
        )
    funcs = [fn.model_dump(exclude_none=True) for fn in _collect_rs_functions(inv)]
    prefs = inv.design_preferences
    return {
        "auto_seismic_patterns": pats,
        "response_spectrum_functions": funcs,
        "design_preferences": None if prefs is None else prefs.model_dump(exclude_none=True),
    }


def query_seismic_criteria(project: Project, read_report: ModelReadReport) -> Dict[str, Any]:
    """Summarize Project.seismic_criteria, sources, disagreements, and program seismic inventory (plan §6 M4)."""
    from ..tools.seismic_criteria import format_criteria_summary

    imp = read_report.seismic_criteria_import
    crit = getattr(project, "seismic_criteria", None)
    not_included = _format_dropped_entries(read_report, ("load", "load_pattern", "analysis_case", "other"))
    return {
        "topic": "seismic_criteria",
        "program": read_report.program,
        "model_file": read_report.model_file,
        "criteria_set": crit is not None,
        "criteria": format_criteria_summary(project) if crit is not None else None,
        "import_report": None if imp is None else {
            "criteria_built": imp.criteria_built,
            "agreed_values": dict(imp.agreed_values),
            "agreed_sources": {k: v.model_dump() for k, v in imp.agreed_sources.items()},
            "disagreements": [d.model_dump() for d in imp.disagreements],
            "invalid_values": [iv.model_dump() for iv in imp.invalid_values],
            "missing_required": [m.model_dump() for m in imp.missing_required],
            "not_checked": [nc.model_dump() for nc in imp.not_checked],
            "notes": list(imp.notes),
        },
        "program_inventory": _program_seismic_inventory_summary(read_report),
        "not_included": not_included,
    }


_QUERY_DISPATCH = {
    "sections": query_sections,
    "load_patterns": query_load_patterns,
    "cases": query_cases,
    "combinations": query_combinations,
    "mass_source": query_mass_source,
    "materials": query_materials,
    "stories": query_stories,
    "seismic_criteria": query_seismic_criteria,
}


def describe_model_topic(
    project: Project,
    read_report: ModelReadReport,
    topic: str,
) -> Dict[str, Any]:
    """Dispatch a read-only query for ``topic`` against ``project`` and ``read_report``."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError(f"topic must be one of {list(VALID_TOPICS)}, got {topic!r}.")
    key = topic.strip().lower()
    fn = _QUERY_DISPATCH.get(key)
    if fn is None:
        raise ValueError(f"Unknown describe_model topic {topic!r}; expected one of {list(VALID_TOPICS)}.")
    return fn(project, read_report)
