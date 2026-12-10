"""
Internal story-resolution and load-integration helpers for read-only model queries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import DroppedItemKind, ModelReadReport, node_elevation
from struct_core.geometry import model_shell_axes, model_shell_coordinates, shell_areas
from struct_core.structural_model.elements import BeamElement
from struct_load.engine.geometry import detect_stories, get_beam_length, resolve_base_elevation, resolve_vertical_axis
from struct_load.engine.mass_source import _member_local_axes
from struct_load.engine.self_weight import element_weight_per_length, shell_weight_per_area

from .common import _ZERO_TOL, _dropped_by_kinds

STORY_ASSIGNMENT_RULE: str = (
    "Objects with an ETABS program story label in read_report.object_labels keep that story. "
    "Otherwise, joints use node_elevation and frames/shells use the maximum elevation among their "
    "end or corner nodes, matched to named stories and the base elevation; elevations strictly "
    "between consecutive levels are assigned to the upper bounding story, and objects outside the "
    "level range (or without stories) are marked 'Unassigned'."
)


def _round_val(val: float) -> float:
    return 0.0 if abs(val) <= 1e-12 else round(float(val), 6)


def _note(item: str, kind: DroppedItemKind, objects: Sequence[str], reason: str) -> Dict[str, Any]:
    return {"item": item, "kind": kind, "objects": list(objects), "reason": reason}


def _format_dropped_entries(
    read_report: ModelReadReport,
    kinds: Sequence[DroppedItemKind],
) -> List[Dict[str, Any]]:
    return [
        _note(
            item.label,
            item.kind,
            [read_report.format_object(item.kind, oid) for oid in item.object_ids],
            item.reason,
        )
        for item in _dropped_by_kinds(read_report.dropped_items, kinds)
    ]


def _level_match_tol(levels: Sequence[Tuple[str, float]]) -> float:
    elevs = sorted({float(ev) for _nm, ev in levels})
    gaps = [elevs[i + 1] - elevs[i] for i in range(len(elevs) - 1) if elevs[i + 1] - elevs[i] > 1e-9]
    return min(0.05, 1e-3 * min(gaps)) if gaps else 1e-4


def _resolve_levels(model: Any) -> Tuple[Optional[float], str, List[Tuple[str, float]], str, List[Tuple[str, float]]]:
    resolve_vertical_axis(model)
    base_elev: Optional[float] = None
    base_source = "unknown"
    if getattr(model, "base_elevation", None) is not None:
        base_elev, base_source = float(model.base_elevation), "model"
    elif getattr(model, "supports", None):
        base_elev, base_source = float(resolve_base_elevation(model)), "inferred_from_supports"
    elif getattr(model, "nodes", None):
        base_elev = min(float(node_elevation(model, nd)) for nd in model.nodes)
        base_source = "inferred_from_nodes"

    explicit = list(getattr(model, "stories", None) or [])
    if explicit:
        stories_sorted = sorted(explicit, key=lambda s: float(s.elevation))
        stories_source = "model"
    else:
        stories_sorted = detect_stories(model)
        stories_source = "detected" if stories_sorted else "none"

    story_pairs = [(str(s.name), float(s.elevation)) for s in stories_sorted]
    levels: List[Tuple[str, float]] = []
    tol_base = _level_match_tol(story_pairs) if len(story_pairs) >= 2 else 1e-4
    if base_elev is not None and not any(abs(ev - base_elev) <= tol_base for _nm, ev in story_pairs):
        levels.append(("Base", base_elev))
    levels.extend(story_pairs)
    levels.sort(key=lambda pair: pair[1])
    return base_elev, base_source, story_pairs, stories_source, levels


@dataclass
class _StoryResolver:
    model: Any
    read_report: Optional[ModelReadReport]  # None for a model the agent built (no program story labels)
    nodes_map: Dict[str, Any]
    base_elevation: Optional[float]
    base_elevation_source: str
    stories: List[Tuple[str, float]]
    stories_source: str
    levels: List[Tuple[str, float]]
    match_tol: float

    @classmethod
    def from_model(cls, model: Any, read_report: Optional[ModelReadReport]) -> "_StoryResolver":
        nodes_map = {str(n.id): n for n in model.nodes}
        base_elev, base_src, stories, stories_src, levels = _resolve_levels(model)
        return cls(
            model=model,
            read_report=read_report,
            nodes_map=nodes_map,
            base_elevation=base_elev,
            base_elevation_source=base_src,
            stories=stories,
            stories_source=stories_src,
            levels=levels,
            match_tol=_level_match_tol(levels),
        )

    def _program_story(self, kind: str, obj_id: Any) -> Optional[str]:
        if self.read_report is None:
            return None
        by_id = self.read_report.object_labels[kind] if kind in self.read_report.object_labels else None
        lbl = by_id.get(str(obj_id)) if by_id is not None else None
        return str(lbl.story) if lbl is not None and lbl.story else None

    def _story_from_elevation(self, elev: float) -> str:
        if not self.levels:
            return "Unassigned"
        for name, level_z in self.levels:
            if abs(elev - level_z) <= self.match_tol:
                return name
        for i in range(len(self.levels) - 1):
            low_z = self.levels[i][1]
            high_name, high_z = self.levels[i + 1]
            if low_z + self.match_tol < elev < high_z - self.match_tol:
                return high_name
        return "Unassigned"

    def story_of_joint(self, node_id: Any) -> str:
        prog_story = self._program_story("joint", node_id)
        if prog_story is not None:
            return prog_story
        nd = self.nodes_map.get(str(node_id))
        return self._story_from_elevation(float(node_elevation(self.model, nd))) if nd is not None else "Unassigned"

    def story_of_frame(self, elem: Any) -> str:
        prog_story = self._program_story("frame", elem.id)
        if prog_story is not None:
            return prog_story
        elevs = [
            float(node_elevation(self.model, self.nodes_map[str(nid)]))
            for nid in (elem.start_node, elem.end_node)
            if str(nid) in self.nodes_map
        ]
        return self._story_from_elevation(max(elevs)) if elevs else "Unassigned"

    def story_of_shell(self, shell: Any) -> str:
        prog_story = self._program_story("area", shell.id)
        if prog_story is not None:
            return prog_story
        elevs = [
            float(node_elevation(self.model, self.nodes_map[str(nid)]))
            for nid in shell.node_ids
            if str(nid) in self.nodes_map
        ]
        return self._story_from_elevation(max(elevs)) if elevs else "Unassigned"

    def ordered_story_names(self, present: Sequence[str]) -> List[str]:
        order = {name: idx for idx, (name, _z) in enumerate(self.levels)}
        unique = list(dict.fromkeys(present))
        return sorted(unique, key=lambda s: (0, order[s]) if s in order else (1, 0 if s != "Unassigned" else 1, s))


def _zero_force_vec(is_2d: bool) -> Dict[str, float]:
    return {"FX": 0.0, "FY": 0.0} if is_2d else {"FX": 0.0, "FY": 0.0, "FZ": 0.0}


def _add_story_force(
    story_totals: Dict[str, Dict[str, float]],
    story: str,
    fx: float,
    fy: float,
    fz: float,
    is_2d: bool,
) -> None:
    if story not in story_totals:
        story_totals[story] = _zero_force_vec(is_2d)
    story_totals[story]["FX"] += float(fx)
    story_totals[story]["FY"] += float(fy)
    if not is_2d:
        story_totals[story]["FZ"] += float(fz)


def _local_to_global_force(
    vec: Tuple[float, float, float],
    ni: Any,
    nj: Any,
    *,
    is_2d: bool,
    roll_angle_deg: float,
) -> Tuple[float, float, float]:
    _L, e1, e2, e3 = _member_local_axes(ni, nj, is_2d=is_2d, roll_angle_deg=roll_angle_deg)
    f1, f2, f3 = vec
    return (
        f1 * e1[0] + f2 * e2[0] + f3 * e3[0],
        f1 * e1[1] + f2 * e2[1] + f3 * e3[1],
        f1 * e1[2] + f2 * e2[2] + f3 * e3[2],
    )


def _accumulate_point_loads(
    lc: Any,
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> int:
    has_moments = False
    for pl in lc.point_loads:
        nid = str(pl.node_id)
        if nid not in resolver.nodes_map:
            lbl = read_report.format_object("joint", nid)
            notes.append(_note(f"Joint load in pattern '{lc.id}'", "load", [lbl], f"Joint {lbl} is missing from imported nodes."))
            continue
        fz = 0.0 if is_2d else float(pl.fz)
        _add_story_force(story_totals, resolver.story_of_joint(nid), float(pl.fx), float(pl.fy), fz, is_2d)
        if any(abs(float(m)) > _ZERO_TOL for m in (pl.mx, pl.my, pl.mz)):
            has_moments = True
    if has_moments:
        notes.append(
            _note(
                f"Joint moments in pattern '{lc.id}'",
                "load",
                [str(lc.id)],
                "Nodal moments (Mx, My, Mz) are not summed in directional force totals (FX, FY, FZ).",
            )
        )
    return len(lc.point_loads)


def _accumulate_distributed_loads(
    lc: Any,
    elements_map: Dict[str, Any],
    nodes_raw: Dict[Any, Any],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> int:
    for dl in lc.element_loads:
        el = elements_map.get(str(dl.element_id))
        if el is None:
            notes.append(
                _note(
                    f"Distributed frame load in pattern '{lc.id}'",
                    "load",
                    [read_report.format_object("frame", dl.element_id)],
                    "Target frame element is missing from imported elements.",
                )
            )
            continue
        ni, nj = resolver.nodes_map.get(str(el.start_node)), resolver.nodes_map.get(str(el.end_node))
        if ni is None or nj is None:
            notes.append(
                _note(
                    f"Distributed frame load in pattern '{lc.id}'",
                    "load",
                    [read_report.format_object("frame", el.id)],
                    "Frame end joint is missing from imported nodes.",
                )
            )
            continue
        loaded_len = (float(dl.end) - float(dl.start)) * get_beam_length(el, nodes_raw)
        if loaded_len <= _ZERO_TOL:
            continue
        if bool(dl.is_local):
            w1 = 0.5 * (float(dl.w1) + (float(dl.w1_end) if dl.w1_end is not None else float(dl.w1)))
            w2 = 0.5 * (float(dl.w2) + (float(dl.w2_end) if dl.w2_end is not None else float(dl.w2)))
            w3 = 0.5 * (float(dl.w3) + (float(dl.w3_end) if dl.w3_end is not None else float(dl.w3)))
            fx, fy, fz = _local_to_global_force(
                (w1 * loaded_len, w2 * loaded_len, w3 * loaded_len),
                ni, nj, is_2d=is_2d, roll_angle_deg=float(el.roll_angle) if isinstance(el, BeamElement) else 0.0,
            )
        else:
            wx = 0.5 * (float(dl.wx) + (float(dl.wx_end) if dl.wx_end is not None else float(dl.wx)))
            wy = 0.5 * (float(dl.wy) + (float(dl.wy_end) if dl.wy_end is not None else float(dl.wy)))
            wz = 0.0 if is_2d else 0.5 * (float(dl.wz) + (float(dl.wz_end) if dl.wz_end is not None else float(dl.wz)))
            fx, fy, fz = wx * loaded_len, wy * loaded_len, wz * loaded_len
        _add_story_force(story_totals, resolver.story_of_frame(el), fx, fy, fz, is_2d)
    return len(lc.element_loads)


def _accumulate_element_point_loads(
    lc: Any,
    elements_map: Dict[str, Any],
    resolver: _StoryResolver,
    is_2d: bool,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> int:
    has_moments = False
    for epl in lc.element_point_loads:
        el = elements_map.get(str(epl.element_id))
        if el is None:
            continue
        ni, nj = resolver.nodes_map.get(str(el.start_node)), resolver.nodes_map.get(str(el.end_node))
        if ni is None or nj is None:
            continue
        if bool(epl.is_local):
            fx, fy, fz = _local_to_global_force(
                (float(epl.fx), float(epl.fy), float(epl.fz)),
                ni, nj, is_2d=is_2d, roll_angle_deg=float(el.roll_angle) if isinstance(el, BeamElement) else 0.0,
            )
        else:
            fx, fy, fz = float(epl.fx), float(epl.fy), (0.0 if is_2d else float(epl.fz))
        _add_story_force(story_totals, resolver.story_of_frame(el), fx, fy, fz, is_2d)
        if any(abs(float(m)) > _ZERO_TOL for m in (epl.mx, epl.my, epl.mz)):
            has_moments = True
    if has_moments:
        notes.append(
            _note(
                f"Frame concentrated moments in pattern '{lc.id}'",
                "load",
                [str(lc.id)],
                "Frame concentrated moments are not summed in directional force totals (FX, FY, FZ).",
            )
        )
    return len(lc.element_point_loads)


def _accumulate_shell_loads(
    lc: Any,
    shells_map: Dict[str, Any],
    shell_area_map: Dict[str, float],
    shell_axes_map: Dict[str, Any],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> int:
    count = 0
    for sl in lc.shell_loads:
        press, sdir = float(sl.pressure), str(sl.direction)
        for eid in sl.element_ids:
            count += 1
            seid = str(eid)
            sh, area = shells_map.get(seid), shell_area_map.get(seid)
            if sh is None or area is None:
                notes.append(
                    _note(
                        f"Shell load in pattern '{lc.id}'",
                        "load",
                        [read_report.format_object("area", eid)],
                        "Target area/shell element or its area geometry is missing from imported model.",
                    )
                )
                continue
            mag = press * area
            if sdir == "x":
                fx, fy, fz = mag, 0.0, 0.0
            elif sdir == "y":
                fx, fy, fz = 0.0, mag, 0.0
            elif sdir == "z":
                fx, fy, fz = 0.0, 0.0, mag
            else:
                axes = shell_axes_map.get(seid)
                if axes is None:
                    notes.append(
                        _note(
                            f"Shell local_3 load in pattern '{lc.id}'",
                            "load",
                            [read_report.format_object("area", eid)],
                            "Shell local axes could not be resolved.",
                        )
                    )
                    continue
                e3 = axes[2]
                fx, fy, fz = mag * float(e3[0]), mag * float(e3[1]), mag * float(e3[2])
            _add_story_force(story_totals, resolver.story_of_shell(sh), fx, fy, fz, is_2d)
    return count


def _accumulate_frame_self_weight(
    lc: Any,
    sw_mult: float,
    model: Any,
    units: Any,
    nodes_raw: Dict[Any, Any],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    v_axis: str,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> None:
    done = {str(dl.element_id) for dl in lc.element_loads if getattr(dl, "is_self_weight", False)}
    for el in model.elements:
        if str(el.id) in done or str(getattr(el, "type", "")).lower() not in ("beam", "truss", "column", "frame"):
            continue
        sec, mat = model.section_of(el), model.material_of(el)
        if sec is None or mat is None or el.start_node not in nodes_raw or el.end_node not in nodes_raw:
            notes.append(
                _note(
                    f"Self-weight in pattern '{lc.id}'",
                    "frame",
                    [read_report.format_object("frame", el.id)],
                    "Frame section, material, or endpoint node is missing.",
                )
            )
            continue
        try:
            w_len = float(element_weight_per_length(el, sec, mat, units))
        except ValueError as exc:
            notes.append(
                _note(f"Self-weight in pattern '{lc.id}'", "frame", [read_report.format_object("frame", el.id)], str(exc))
            )
            continue
        wt = -sw_mult * w_len * get_beam_length(el, nodes_raw)
        fy, fz = (wt, 0.0) if v_axis == "y" else (0.0, wt)
        _add_story_force(story_totals, resolver.story_of_frame(el), 0.0, fy, fz, is_2d)


def _accumulate_shell_self_weight(
    lc: Any,
    sw_mult: float,
    model: Any,
    units: Any,
    shell_area_map: Dict[str, float],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    v_axis: str,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> None:
    done = {str(eid) for sl in lc.shell_loads if getattr(sl, "is_self_weight", False) for eid in sl.element_ids}
    for sh in model.shell_elements:
        if str(sh.id) in done:
            continue
        sec, mat, area = model.section_of(sh), model.material_of(sh), shell_area_map.get(str(sh.id))
        if sec is None or mat is None or area is None:
            notes.append(
                _note(
                    f"Shell self-weight in pattern '{lc.id}'",
                    "area",
                    [read_report.format_object("area", sh.id)],
                    "Shell section, material, or corner geometry is missing.",
                )
            )
            continue
        try:
            w_area = float(shell_weight_per_area(sec, mat, units))
        except ValueError as exc:
            notes.append(
                _note(f"Shell self-weight in pattern '{lc.id}'", "area", [read_report.format_object("area", sh.id)], str(exc))
            )
            continue
        wt = -sw_mult * w_area * area
        fy, fz = (wt, 0.0) if v_axis == "y" else (0.0, wt)
        _add_story_force(story_totals, resolver.story_of_shell(sh), 0.0, fy, fz, is_2d)


def _accumulate_self_weight(
    lc: Any,
    sw_mult: float,
    model: Any,
    units: Any,
    shell_area_map: Dict[str, float],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    v_axis: str,
    story_totals: Dict[str, Dict[str, float]],
    notes: List[Dict[str, Any]],
) -> None:
    if abs(sw_mult) <= _ZERO_TOL:
        return
    if units is None:
        notes.append(
            _note(f"Self-weight of pattern '{lc.id}'", "load", [str(lc.id)], "Model units are missing, so element self-weight cannot be computed.")
        )
        return
    nodes_raw = {nd.id: nd for nd in model.nodes}
    _accumulate_frame_self_weight(lc, sw_mult, model, units, nodes_raw, resolver, read_report, is_2d, v_axis, story_totals, notes)
    _accumulate_shell_self_weight(lc, sw_mult, model, units, shell_area_map, resolver, read_report, is_2d, v_axis, story_totals, notes)


def _sum_story_totals(story_totals: Dict[str, Dict[str, float]], is_2d: bool) -> Dict[str, float]:
    out = _zero_force_vec(is_2d)
    for vec in story_totals.values():
        for axis in out:
            out[axis] += vec[axis]
    return {axis: _round_val(val) for axis, val in out.items()}


def _shell_geometry_maps(model: Any) -> Tuple[Dict[str, float], Dict[str, Any]]:
    shell_area_map: Dict[str, float] = {}
    shell_axes_map: Dict[str, Any] = {}
    if not model.shell_elements:
        return shell_area_map, shell_axes_map
    for _k, (ids, coords) in model_shell_coordinates(model).items():
        for eid, area_val in zip(ids, shell_areas(coords)):
            shell_area_map[str(eid)] = float(area_val)
    for eid, axes in model_shell_axes(model).items():
        shell_axes_map[str(eid)] = axes
    return shell_area_map, shell_axes_map


def _evaluate_imported_pattern(
    lp_name: str,
    program_type: Optional[str],
    sw_mult: float,
    auto_load: Optional[str],
    lc: Any,
    *,
    model: Any,
    units: Any,
    elements_map: Dict[str, Any],
    shells_map: Dict[str, Any],
    shell_area_map: Dict[str, float],
    shell_axes_map: Dict[str, Any],
    resolver: _StoryResolver,
    read_report: ModelReadReport,
    is_2d: bool,
    v_axis: str,
    notes: List[Dict[str, Any]],
) -> Dict[str, Any]:
    explicit_stories: Dict[str, Dict[str, float]] = {}
    sw_stories: Dict[str, Dict[str, float]] = {}
    nodes_raw = {nd.id: nd for nd in model.nodes}
    n_pt = _accumulate_point_loads(lc, resolver, read_report, is_2d, explicit_stories, notes)
    n_el = _accumulate_distributed_loads(lc, elements_map, nodes_raw, resolver, read_report, is_2d, explicit_stories, notes)
    n_epl = _accumulate_element_point_loads(lc, elements_map, resolver, is_2d, explicit_stories, notes)
    n_sh = _accumulate_shell_loads(
        lc, shells_map, shell_area_map, shell_axes_map, resolver, read_report, is_2d, explicit_stories, notes
    )
    _accumulate_self_weight(
        lc, sw_mult, model, units, shell_area_map, resolver, read_report, is_2d, v_axis, sw_stories, notes
    )
    if lc.area_loads:
        notes.append(
            _note(
                f"Undistributed AreaLoad items in pattern '{lc.id}'",
                "load",
                [str(lc.id)],
                f"{len(lc.area_loads)} undistributed panel AreaLoad item(s) are not summed directly.",
            )
        )

    combined: Dict[str, Dict[str, float]] = {}
    for src in (explicit_stories, sw_stories):
        for st, vec in src.items():
            _add_story_force(combined, st, vec["FX"], vec["FY"], vec["FZ"] if "FZ" in vec else 0.0, is_2d)
    ordered = resolver.ordered_story_names(list(combined.keys()))
    rounded_by_story = {st: {axis: _round_val(val) for axis, val in combined[st].items()} for st in ordered}
    return {
        "name": lp_name,
        "program_type": program_type,
        "self_weight_multiplier": float(sw_mult),
        "auto_load": auto_load,
        "imported": True,
        "imported_load_type": getattr(lc, "load_type", None),
        "self_weight_included": abs(sw_mult) > _ZERO_TOL,
        "counts": {
            "joint_loads": n_pt,
            "frame_distributed_loads": n_el,
            "frame_point_loads": n_epl,
            "shell_loads": n_sh,
            "area_loads": len(lc.area_loads),
        },
        "explicit_totals_global": _sum_story_totals(explicit_stories, is_2d),
        "self_weight_totals_global": _sum_story_totals(sw_stories, is_2d),
        "totals_by_story": rounded_by_story,
        "totals_global": _sum_story_totals(combined, is_2d),
    }
