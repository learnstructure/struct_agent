"""
Dynamics tools.

Provides time-history and transient dynamic analysis operations using ``structdyn``
bridged with ``fem2d`` and ``fem3d`` structural models.

Features:
- Earthquake ground motion time-history analysis (Newmark-Beta / Central Difference)
- Dynamic force enveloping across all time steps into ElementResult
- Direct compatibility with downstream ACI 318 reinforced concrete design
- Dynamic result inspection and peak response summarization
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import numpy as np

from struct_core import (
    AnalysisResult,
    BeamSectionForce,
    ElementResult,
    ModalResult,
    ModeShape,
    NodeDisplacement,
    NodeReaction,
    NodeResult,
    TimeHistoryResult,
    TimeStepResult,
)
from ..validation.analysis import validate_analysis
from ..validation.model import check_model_for_analysis
from .analysis import _detect_solver, modal_participation, shear_deformation_use, shell_model_refusal
from .base import AgentError, ToolResult
from .model_state import CRITERIA_ALL, DYNAMIC, new_results, stamp_results
from .rsa_results import build_rsa_run_summary, rsa_drift_check_status


# Suffixes of the ground motion record files the tools read (PEER .AT2, two-column .csv); any other string is the
# name of a built-in event
RECORD_FILE_SUFFIXES = (".at2", ".csv")


def is_record_file(ground_motion: Any) -> bool:
    """Whether a ``ground_motion`` argument names a record file (a path with a suffix of
    :data:`RECORD_FILE_SUFFIXES`) rather than a built-in event, an array, or a ``GroundMotion``. The tools and the
    MCP server's path policy both decide with this rule."""
    return isinstance(ground_motion, (str, Path)) and Path(str(ground_motion)).suffix.lower() in RECORD_FILE_SUFFIXES


def _resolve_ground_motion(
    ground_motion: Any,
    *,
    component: Optional[str],
    direction: str,
    units: Any,
    scale_factor: float,
    dt: Optional[float],
):
    """Build a structdyn GroundMotion from any supported ``ground_motion`` input.

    Accepts a ``GroundMotion`` instance, an acceleration array in g (``dt`` required),
    a record file path (PEER ``.AT2`` or two-column ``.csv`` of time [s] / acceleration [g]),
    or a built-in event name such as ``"elcentro"`` or ``"loma_prieta:hor2"``.
    """
    from structdyn import GroundMotion

    if isinstance(ground_motion, GroundMotion):
        # Check the input conversion before applying amplitude or a directional design reduction.
        conversion = units.gravity_acceleration
        if not (
            math.isclose(ground_motion.scale_factor, 1.0, rel_tol=0.0, abs_tol=1e-12)
            or math.isclose(ground_motion.scale_factor, conversion, rel_tol=1e-3, abs_tol=0.0)
        ):
            raise ValueError(
                f"GroundMotion.scale_factor is {ground_motion.scale_factor}. The model requires "
                f"{conversion} {units.length}/{units.time}² per g. "
                "Build the record in g with scale_factor = 1 for automatic conversion or match the model's units."
            )
        return GroundMotion(ground_motion.acc_g.copy(), ground_motion.dt, name=ground_motion.name,
                            component=ground_motion.component, scale_factor=scale_factor)
    if isinstance(ground_motion, (list, np.ndarray)):
        if dt is None:
            raise ValueError("dt is required for array ground_motion input")
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("dt must be finite and positive for array ground_motion input")
        return GroundMotion.from_arrays(
            np.asarray(ground_motion, dtype=float), dt=dt, scale_factor=scale_factor
        )
    if isinstance(ground_motion, (str, Path)):
        text = str(ground_motion)
        if is_record_file(text):
            return GroundMotion.from_file(text, scale_factor=scale_factor)
        comp = component or {"x": "hor1", "y": "hor2", "z": "up"}.get(str(direction).lower(), "hor1")
        gm = GroundMotion.from_event(text, component=comp, scale_factor=scale_factor)
        if component is None and ":" not in text and "/" not in text:
            comp_aliases = {
                "hor1": "hor1", "h1": "hor1", "x": "hor1",
                "hor2": "hor2", "h2": "hor2", "y": "hor2",
                "up": "up", "v": "up", "z": "up",
            }
            req_key = str(comp).strip().lower()
            expected = comp_aliases[req_key] if req_key in comp_aliases else req_key
            act_key = None if gm.component is None else str(gm.component).strip().lower()
            actual = None if act_key is None else (comp_aliases[act_key] if act_key in comp_aliases else act_key)
            if actual != expected:
                raise ValueError(
                    f"Ground motion event {text!r} does not provide component {expected!r} "
                    f"for direction {str(direction).upper()!r} (got {gm.component!r})."
                )
        return gm
    raise TypeError(f"Unsupported ground_motion type: {type(ground_motion).__name__}")


# ASCE 7-22 §12.9.1.1: least combined modal mass participation of a response spectrum analysis
MIN_MASS_PARTICIPATION = 0.90
_STATION_COMPONENTS = {6: ("P", "V2", "M3"), 12: ("P", "V2", "V3", "T", "M2", "M3")}


def _envelope_element_result(eid: Any, f_local: np.ndarray, *, signed: bool) -> ElementResult:
    """Envelope of member internal forces at STANDARD_STATIONS from local end forces.

    Dynamic responses carry no member loads, so internal-force diagrams are linear between the
    ends: at station s the action is (1 - s)(-f_i) + s f_j. ``f_local`` has shape (n_dofs,) or
    (n_dofs, n_t). For signed time histories the diagram is evaluated per step and enveloped; for
    sign-less spectral magnitudes the end magnitudes are interpolated, which bounds the CQC/SRSS
    combination of linear modal diagrams from above.

    The envelope holds magnitudes, so the sense of the axial force is unknown: ``combination_forces``
    carries the peak profile once as compression and once as tension, and design checks both.
    """
    from struct_core.analysis_result import STANDARD_STATIONS

    f = np.asarray(f_local, dtype=float)
    f = f.reshape(f.shape[0], -1)
    n = f.shape[0] // 2
    names = _STATION_COMPONENTS[f.shape[0]]
    stations = []
    for s in STANDARD_STATIONS:
        if signed:
            values = np.max(np.abs((1.0 - s) * (-f[:n]) + s * f[n:]), axis=1)
        else:
            values = np.max((1.0 - s) * np.abs(f[:n]) + s * np.abs(f[n:]), axis=1)
        stations.append(BeamSectionForce(station=s, **{c: float(v) for c, v in zip(names, values)}))
    compression = [st.model_copy(update={"P": -st.P}) for st in stations]
    return ElementResult(
        element_id=eid,
        forces=stations,
        combination_forces={"peak_tension": stations, "peak_compression": compression},
        max_axial=max(st.P for st in stations),
        max_moment=max(max(st.M2, st.M3) for st in stations),
        max_shear=max(max(st.V2, st.V3) for st in stations),
    )


def _rsa_element_results(structure: Any, forces: Dict[Any, List[float]]) -> Dict[str, ElementResult]:
    """Convert sign-less CQC/SRSS element end forces into ElementResults at STANDARD_STATIONS."""
    element_results: Dict[str, ElementResult] = {}
    for eid in structure.elements:
        f_el = forces.get(eid)
        if f_el is None:
            f_el = forces.get(int(eid) if str(eid).isdigit() else eid)
        if f_el is None:
            continue
        element_results[str(eid)] = _envelope_element_result(eid, np.asarray(f_el, dtype=float), signed=False)
    return element_results


def _rsa_support_reactions(
    model: Any,
    structure: Any,
    rsa_out: Dict[str, Any],
    combination: str,
    factor: float = 1.0,
) -> Dict[Any, NodeResult]:
    """Sign-less CQC/SRSS support reactions from modal nodal equilibrium.

    For each mode m, the modal nodal force vector at each supported node is the sum of the modal global member
    end forces K_e,global u_e,m of all elements framing into that node (restricted to restrained or spring-supported
    DOFs), and the modal reaction components across modes are combined by CQC/SRSS/ABS using the modal frequencies
    and damping ratios.
    """
    supports_by_str = {str(s.node_id): s for s in model.supports}
    if not supports_by_str or not structure.nodes:
        return {}
    rsa = rsa_out["rsa"]
    modal_u = np.asarray(rsa_out["modal_displacements"], dtype=float)
    n_modes = modal_u.shape[1]
    if hasattr(structure, "expand_displacements"):
        full_u = np.asarray(structure.expand_displacements(modal_u), dtype=float)
    else:
        full_u = np.zeros((structure.neq, n_modes), dtype=float)
        full_u[structure.free_dofs, :] = modal_u

    sample_node = next(iter(structure.nodes.values()))
    n_dof = len(getattr(sample_node, "dofs", ()))
    dof_names = ("ux", "uy", "uz", "rx", "ry", "rz") if n_dof == 6 else ("ux", "uy", "rz")
    masks: Dict[Any, np.ndarray] = {}
    modal_reactions: Dict[Any, np.ndarray] = {}
    for s in model.supports:
        mask = np.array(
            [bool(getattr(s, d, False)) or float(getattr(s, f"k{d}", 0.0) or 0.0) > 0.0 for d in dof_names],
            dtype=bool,
        )
        masks[s.node_id] = mask
        modal_reactions[s.node_id] = np.zeros((n_dof, n_modes), dtype=float)

    for el in structure.elements.values():
        ni_str, nj_str = str(el.node_i.id), str(el.node_j.id)
        if ni_str not in supports_by_str and nj_str not in supports_by_str:
            continue
        dofs = list(el.node_i.dofs) + list(el.node_j.dofs)
        f_g = np.asarray(el.global_stiffness(), dtype=float) @ full_u[dofs, :]
        if ni_str in supports_by_str:
            nid = supports_by_str[ni_str].node_id
            modal_reactions[nid] += f_g[:n_dof, :]
        if nj_str in supports_by_str:
            nid = supports_by_str[nj_str].node_id
            modal_reactions[nid] += f_g[n_dof:, :]

    out: Dict[Any, NodeResult] = {}
    for nid, r_modal in modal_reactions.items():
        g = np.where(masks[nid], rsa.combine_modal_responses(r_modal, method=combination) * factor, 0.0)
        reaction = (NodeReaction(fx=float(g[0]), fy=float(g[1]), fz=float(g[2]),
                                 mx=float(g[3]), my=float(g[4]), mz=float(g[5]))
                    if n_dof == 6 else NodeReaction(fx=float(g[0]), fy=float(g[1]), mz=float(g[2])))
        out[nid] = NodeResult(node_id=nid, reaction=reaction)
    return out


def flexibility_to_dict(flexibility: Dict[Tuple[int, str], float]) -> Dict[str, Dict[int, float]]:
    """Convert ``{(story_idx, direction): val}`` to JSON-friendly ``{direction: {story_idx: val}}``."""
    out: Dict[str, Dict[int, float]] = {}
    for (s_idx, direction), val in sorted(flexibility.items()):
        out.setdefault(str(direction), {})[int(s_idx)] = float(val)
    return out


def expand_explicit_rsa_torsion_branches(
    combos: List[Any],
    rsa_case_id_by_dir: Dict[str, str],
    centered_by_dir: Dict[str, AnalysisResult],
    static_torsion_by_dir: Dict[str, AnalysisResult],
    reserved_ids: Optional[set] = None,
) -> Tuple[List[Any], Dict[str, List[str]], Dict[str, Dict[str, float]]]:
    """Expand explicit RSA combinations into centered spectral + signed static torsion branches.

    Matches the ASCE 7-22 §12.9.1.5 / D16 Item 6 rule (``struct_load.codes.asce7_combinations``):
    replaces each eccentric RSA case ID ``d`` (factor ``f_d``) with ``centered_by_dir[d]`` (factor
    ``f_d``), and emits one pair of signed static-torsion branches ``±|f_d| * static_torsion_by_dir[d]``
    for each eccentric direction ``d`` present in the combination (one torsion case per branch, never
    summing X and Y static torsion simultaneously). Internal branch IDs avoid collisions with
    ``reserved_ids`` and all IDs in ``combos``.
    """
    from struct_core import LoadCaseFactor, LoadCombination

    dir_of_rsa_id = {
        str(cid): d for d, cid in rsa_case_id_by_dir.items()
        if d in centered_by_dir and d in static_torsion_by_dir
    }
    used_ids = set(reserved_ids or ()) | {str(c.id) for c in combos}
    expanded: List[Any] = []
    branch_ids_by_orig: Dict[str, List[str]] = {}
    orig_factors_by_id: Dict[str, Dict[str, float]] = {}
    for comb in combos:
        cid = str(comb.id)
        orig_factors = {
            str(f.load_case_id): float(f.factor)
            for f in getattr(comb, "factors", [])
            if abs(float(f.factor)) > 1e-12
        }
        orig_factors_by_id[cid] = orig_factors
        ecc_terms = [(fid, fac, dir_of_rsa_id[fid]) for fid, fac in orig_factors.items() if fid in dir_of_rsa_id]
        if not ecc_terms:
            expanded.append(comb)
            branch_ids_by_orig[cid] = [cid]
            continue
        base_factors = [
            LoadCaseFactor(
                load_case_id=(
                    centered_by_dir[dir_of_rsa_id[fid]].analysis_case_id if fid in dir_of_rsa_id else fid
                ),
                factor=fac,
            )
            for fid, fac in orig_factors.items()
        ]
        branch_ids: List[str] = []
        b_idx = 0
        for _fid, fac, d in ecc_terms:
            for sgn in (1.0, -1.0):
                tors_factor = LoadCaseFactor(
                    load_case_id=static_torsion_by_dir[d].analysis_case_id,
                    factor=sgn * abs(fac),
                )
                bid = f"{cid}__t{b_idx}"
                while bid in used_ids:
                    b_idx += 1
                    bid = f"{cid}__t{b_idx}"
                b_idx += 1
                used_ids.add(bid)
                branch_ids.append(bid)
                expanded.append(
                    LoadCombination(
                        id=bid,
                        name=comb.name,
                        factors=base_factors + [tors_factor],
                        kind=comb.kind,
                        method=comb.method,
                    )
                )
        branch_ids_by_orig[cid] = branch_ids
    return expanded, branch_ids_by_orig, orig_factors_by_id


def _solve_static_case(
    project: Any, load_case: Any, solver: str,
    include_shear_deformation: Optional[bool],
) -> AnalysisResult:
    """Linear static analysis of an auxiliary load case on a copy of the project model."""
    trial = project.model_copy(deep=False)
    trial.model = project.model.model_copy(update={
        "load_cases": [load_case],
        "load_combinations": [],
        "mass_source": None,
        "mass_sources": [],
    })
    if solver == "fem2d":
        from fem2d.adapters import model_from_core, result_to_core

        struct = model_from_core(
            trial, load_case_id=load_case.id, include_self_weight=False, validate=False,  # checked by the tool (P11)
            include_shear_deformation=include_shear_deformation,
        )
        struct.solve()
        return result_to_core(struct, analysis_case_id=load_case.id)
    from fem3d.adapters import model_from_core, result_to_core

    struct = model_from_core(
        trial, load_case_id=load_case.id, include_self_weight=False,
        include_shear_deformation=include_shear_deformation,
    )
    struct.solve()
    res = result_to_core(struct)
    res.analysis_case_id = load_case.id
    return res


RSA_DISPLACEMENT_BASIS = (
    "Response spectrum displacements are elastic displacements delta_e under the spectrum divided by R/I_e "
    "(ASCE 7-22 §12.9.1.2), multiplied by C_s W/V_t where §12.9.1.4.2 applies. They do not include C_d/I_e "
    "(§12.8.6.3): the story drift check (§12.12.1) applies it."
)


def _elf_base_shear_scaling(
    project: Any,
    rsa_by_direction: Dict[str, Dict[str, Any]],
    base_shear_by_direction: Dict[str, float],
    *,
    mass_source: Any,
    mass_source_desc: str,
) -> Dict[str, Any]:
    """ASCE 7-22 §12.9.1.4 scale factors of each analysed horizontal direction.

    §12.9.1.4.1: V is the §12.8 base shear, computed by ``struct_load.calculate_elf_story_forces`` (the ELF code)
    with the period T of the mode that dominates the direction, limited to C_u T_a, h_n above the base
    (``resolve_base_elevation``), and W from ``mass_source``, the source of the modal mass (resolved by the caller).
    Where the modal base shear V_t < V, forces are multiplied by V/V_t. §12.9.1.4.2: where S_1 >= 0.6 (Eq. 12.8-7
    applies) and V_t < C_s W, displacements are multiplied by C_s W/V_t, with C_s of Eq. 12.8-7 and the same W.
    Where an ELF pattern of the model took W from another mass source (or W differs), a message names both.
    """
    criteria = getattr(project, "seismic_criteria", None)
    if criteria is None:
        raise ValueError(
            "Project.seismic_criteria is not set; call set_seismic_criteria before ASCE 7-22 §12.9.1.4 "
            "base shear scaling."
        )
    if criteria.site is None:
        raise ValueError(
            "Project.seismic_criteria.site (S_DS, S_D1) is required for ASCE 7-22 §12.9.1.4 base shear scaling."
        )
    raw_units = getattr(project, "units", None) or getattr(getattr(project, "metadata", None), "units", None)
    if raw_units is None:
        raise ValueError("Units are required for ASCE 7-22 §12.9.1.4 base shear scaling.")
    from struct_core import parse_units
    from struct_load import calculate_elf_story_forces, criteria_system, minimum_cs_eq_12_8_7, seismic_parameters

    units = parse_units(raw_units)
    per_direction: Dict[str, Any] = {}
    factors: Dict[str, float] = {}
    drift_factors: Dict[str, float] = {}
    weights_used: Dict[str, float] = {}
    tas_used: Dict[str, float] = {}
    messages: List[str] = []
    geometry: Dict[str, float] = {}
    for d_dir, res in rsa_by_direction.items():
        dir_key = d_dir.upper()
        sys_d = criteria_system(criteria, d_dir)
        if sys_d.system_type is None:
            raise ValueError(
                f"Direction '{d_dir}' on Project.seismic_criteria has no system_type; ASCE 7-22 §12.9.1.4.1 "
                "requires system_type to determine T_a (Table 12.8-2)."
            )
        params_d = seismic_parameters(criteria, d_dir)
        mmpr = np.asarray(res["mass_participation_ratio"], dtype=float)
        t_modal = float(np.asarray(res["periods"], dtype=float)[int(np.argmax(mmpr))])
        elf = calculate_elf_story_forces(
            project.model, {dir_key: params_d}, units=units, mass_source=mass_source, custom_period=t_modal,
            messages=messages,
        )
        story_forces = elf.by_direction[dir_key]
        w_dir = float(story_forces.total_weight)
        v_elf = float(story_forces.base_shear)
        hn = float(elf.stories[-1].elevation) - float(elf.base_elevation)
        geometry = {"base_elevation": float(elf.base_elevation), "hn": hn}
        weights_used[dir_key] = w_dir
        tas_used[d_dir] = float(story_forces.ta)
        vt = base_shear_by_direction[d_dir]
        factor = v_elf / vt if 0.0 < vt < v_elf else 1.0
        cs_min = minimum_cs_eq_12_8_7(params_d)
        cs_w = None if cs_min is None else cs_min * w_dir
        drift_factor = cs_w / vt if (cs_w is not None and 0.0 < vt < cs_w) else 1.0
        factors[d_dir] = factor
        drift_factors[d_dir] = drift_factor
        # §12.8.2: the ELF code uses min(T, C_u T_a) (struct_load.calculate_elf_story_forces)
        period_basis = "cu_ta" if t_modal > float(story_forces.cu) * float(story_forces.ta) else "modal"
        per_direction[d_dir] = {
            "system_type": sys_d.system_type, "r_factor": float(sys_d.r_factor), "ta": float(story_forces.ta),
            "cu": float(story_forces.cu), "modal_period": t_modal, "period_used": float(story_forces.t_used),
            "period_basis": period_basis, "cs": float(story_forces.cs),
            "seismic_weight": w_dir, "elf_base_shear": v_elf, "modal_base_shear": vt, "scale_factor": factor,
            "cs_eq_12_8_7": cs_min, "cs_w_eq_12_8_7": cs_w, "drift_scale_factor": drift_factor,
        }
        if drift_factor > 1.0:
            messages.append(
                f"ASCE 7-22 §12.9.1.4.2: V_t = {vt:.6g} < C_s W = {cs_min:.6g} × {w_dir:.6g} = {cs_w:.6g} in "
                f"{dir_key} (C_s of Eq. 12.8-7, S_1 >= 0.6), so the {dir_key} displacements and drifts are "
                f"multiplied by {drift_factor:.4f}."
            )
    distinct_ta = {round(v, 12) for v in tas_used.values()}
    ta_out: Any = next(iter(tas_used.values())) if len(distinct_ta) == 1 else tas_used
    elf_patterns = _elf_pattern_weights(project, per_direction, mass_source_desc, units)
    for rec in elf_patterns:
        if rec.get("message"):
            messages.append(rec["message"])
    return {
        "applied": True,
        "reason": (
            "ASCE 7-22 §12.9.1.4.1: forces scaled by V/V_t where V_t < V. §12.9.1.4.2: displacements scaled by "
            "C_s W/V_t where V_t < C_s W, with C_s of Eq. 12.8-7 (S_1 >= 0.6)."
        ),
        "mass_source": mass_source_desc,
        "seismic_weight": weights_used, "ta": ta_out, "cu": float(story_forces.cu),
        "base_elevation": geometry["base_elevation"], "hn": geometry["hn"],
        "directions": per_direction, "factors": factors, "drift_factors": drift_factors,
        "displacement_basis": RSA_DISPLACEMENT_BASIS,
        "elf_patterns": [{k: v for k, v in rec.items() if k != "message"} for rec in elf_patterns],
        "messages": messages,
    }


def _elf_pattern_weights(
    project: Any, per_direction: Dict[str, Any], mass_source_desc: str, units: Any
) -> List[Dict[str, Any]]:
    """The W of each centered ELF pattern of the analysed directions, beside the W of the §12.9.1.4 V.

    A pattern generated by ``apply_seismic_loads`` gets its W again from its ``ElfInputs`` and the current model
    (as an analysis run recomputes it); an imported pattern reports the W its program stated. A record carries a
    ``message`` where the mass source or W differs from those of the response spectrum.
    """
    from struct_core import get_unit_labels
    from struct_load import calculate_elf_story_forces, seismic_parameters

    from .generated_loads import GENERATOR_SOURCE, elf_mass_source

    force = get_unit_labels(units).force
    criteria = project.seismic_criteria
    out: List[Dict[str, Any]] = []
    for lc in project.model.load_cases:
        rec = lc.elf_record
        if rec is None or rec.base_case_id is not None or rec.direction not in per_direction:
            continue
        w_rsa = float(per_direction[rec.direction]["seismic_weight"])
        entry: Dict[str, Any] = {"case_id": str(lc.id), "direction": rec.direction, "source": rec.source}
        if rec.inputs is not None and rec.source == GENERATOR_SOURCE:
            inputs = rec.inputs
            try:
                elf_source, entry["mass_source"] = elf_mass_source(project, inputs)
            except ValueError as exc:  # no active source: refused by GeneratedLoadsRefused
                entry.update(mass_source="none", seismic_weight=None, message=(
                    f"ELF pattern {str(lc.id)!r}: its W could not be computed for comparison with the ASCE 7-22 "
                    f"§12.9.1.4 W of this response spectrum: {exc}"))
                out.append(entry)
                continue
            try:
                elf = calculate_elf_story_forces(
                    project.model, {rec.direction.upper(): seismic_parameters(criteria, rec.direction)},
                    units=units, mass_source=elf_source, storage_live_cases=inputs.storage_live_cases,
                    partition_cases=inputs.partition_cases, snow_cases=inputs.snow_cases,
                    flat_roof_snow_pressure=inputs.flat_roof_snow_pressure,
                )
            except ValueError as exc:
                entry["seismic_weight"] = None
                entry["message"] = (
                    f"ELF pattern {str(lc.id)!r}: its W (mass source {entry['mass_source']!r}) could not be computed "
                    f"for comparison with the ASCE 7-22 §12.9.1.4 W of this response spectrum: {exc}"
                )
                out.append(entry)
                continue
            entry["seismic_weight"] = float(elf.by_direction[rec.direction.upper()].total_weight)
        else:
            entry["mass_source"] = f"stated by {rec.source}"
            entry["seismic_weight"] = None if rec.seismic_weight is None else float(rec.seismic_weight)
        w_elf = entry["seismic_weight"]
        same_source = entry["mass_source"] == mass_source_desc
        same_weight = w_elf is not None and abs(w_elf - w_rsa) <= 1e-9 * max(abs(w_rsa), 1.0)
        entry["same_seismic_weight"] = same_weight
        if not (same_source and same_weight):
            w_text = "an unstated W" if w_elf is None else f"W = {w_elf:.6g} {force}"
            entry["message"] = (
                f"ELF pattern {str(lc.id)!r} ({rec.direction.upper()}) used {w_text} from mass source "
                f"{entry['mass_source']!r}; the ASCE 7-22 §12.9.1.4 base shear V of this response spectrum uses "
                f"W = {w_rsa:.6g} {force} from its own mass source {mass_source_desc!r}, the source of the modal mass."
            )
        out.append(entry)
    return out


def _scale_rsa_result_displacements(result: AnalysisResult, factor: float) -> AnalysisResult:
    """Multiply the node displacements of ``result`` by ``factor`` (ASCE 7-22 §12.9.1.4.2); forces stay."""
    scaled_nodes = {}
    for nid, nr in result.node_results.items():
        d = nr.displacement
        if d is not None:
            d = d.model_copy(update={k: getattr(d, k) * factor for k in ("ux", "uy", "uz", "rx", "ry", "rz")})
        scaled_nodes[nid] = nr.model_copy(update={"displacement": d})
    return result.model_copy(update={"node_results": scaled_nodes})


def _scale_rsa_result(result: Optional[AnalysisResult], force_factor: float, drift_factor: float) -> Optional[AnalysisResult]:
    """Forces by the §12.9.1.4.1 factor, displacements by the §12.9.1.4.2 factor (each skipped when 1.0).
    Scales embedded torsion parts recursively when present."""
    if result is None:
        return None
    if abs(force_factor - 1.0) > 1e-12:
        result = _scale_rsa_result_forces(result, force_factor)
    if abs(drift_factor - 1.0) > 1e-12:
        result = _scale_rsa_result_displacements(result, drift_factor)
    if result.rsa_centered_result is not None or result.rsa_static_torsion_result is not None:
        result = result.model_copy(
            update={
                "rsa_centered_result": _scale_rsa_result(result.rsa_centered_result, force_factor, drift_factor),
                "rsa_static_torsion_result": _scale_rsa_result(result.rsa_static_torsion_result, force_factor, drift_factor),
            }
        )
    return result


def _ground_motion_failure(tool_name: str, ground_motion: Any, exc: Exception) -> ToolResult:
    from structdyn import GroundMotion

    if isinstance(ground_motion, GroundMotion) and isinstance(exc, ValueError):
        return ToolResult.failure(tool_name, AgentError(error_type="invalid_input", message=str(exc)))
    return ToolResult.failure(
        tool_name,
        AgentError(
            error_type="unsupported_ground_motion",
            message=f"Failed to load ground motion {ground_motion!r}: {exc}",
            possible_causes=[
                f"Built-in events: {list(GroundMotion.available_events().keys())}",
                "Or pass a record file path (.AT2 / .csv), a GroundMotion instance, or an acceleration array in g.",
            ],
        ),
    )


def run_time_history(
    project: Any,
    *,
    analysis_case_id: str,
    ground_motion: Any,
    component: Optional[str] = None,
    direction: str = "x",
    dt: Optional[float] = None,
    record_scale: float = 1.0,
    damping_ratio: float = 0.05,
    n_modes_damping: Optional[int] = None,
    method: str = "newmark_beta",
    solver: str = "auto",
    mass_source: Optional[Any] = None,
    include_shear_deformation: Optional[bool] = None,
    envelope_member_forces: bool = True,
) -> ToolResult:
    """
    Run dynamic earthquake time-history analysis using structdyn on a 2D or 3D model.

    Parameters
    ----------
    project
        A ``struct_core.Project`` containing the structural model.
    analysis_case_id
        A unique identifier to store the dynamic results on ``project.analysis_results``.
    ground_motion
        Ground motion to analyze (required). Can be:
        - Record file path: PEER NGA ``.AT2`` or two-column ``.csv`` (time [s], acceleration [g])
        - Preset string name (e.g. ``"elcentro"``, ``"loma_prieta"``, ``"san_fernando"``)
        - Composite string with component (e.g. ``"loma_prieta:hor2"``)
        - A ``GroundMotion`` with scale_factor 1 (g) or the model's exact gravity acceleration
        - A 1D list or numpy array of acceleration values in g (requires ``dt``)
    component
        Component to load when ``ground_motion`` is a string (``"hor1"``, ``"hor2"``, ``"up"``).
        If None, automatically inferred from ``direction``:
        - direction="x" -> "hor1"
        - direction="y" -> "hor2"
        - direction="z" -> "up"
    direction
        Excitation direction (``"x"``, ``"y"``, or ``"z"``).
    dt
        Time step in seconds for array input. Records carry their own dt.
    record_scale
        Dimensionless amplitude multiplier for every record (default 1.0). The result reports
        unit_conversion times record_scale as acceleration_scale_factor.
    damping_ratio
        Modal damping ratio zeta (default: 0.05 for 5% damping).
    n_modes_damping
        Number of lowest modes that receive ``damping_ratio``; the remaining modes are left undamped. ``None``
        (default) damps every mode, which is what a stated modal damping ratio means.
    method
        Integration method: ``"newmark_beta"`` (default) or ``"central_difference"``.
    solver
        ``"auto"`` (detect 2D vs 3D), ``"fem2d"``, or ``"fem3d"``.
    mass_source
        A ``MassSource`` or the ID of one in the model. When omitted, the active ``model.mass_source``; a model
        without one is refused (decision D17, ``resolve_dynamic_mass_source``). The source used is reported in
        ``data["mass_source"]``; ``model.mass_source`` is not changed.
    include_shear_deformation
        None (default) uses each frame element's own ``include_shear_deformation`` flag, as ``run_analysis``;
        True or False overrides every element. ``data["shear_deformation"]`` states which elements had it (all,
        none, or mixed); the result's ``stiffness_basis`` records an override, and no qualifier for the element flags.
    envelope_member_forces
        If True, calculates peak dynamic force envelopes (axial P, shear V, moment M)
        across all time steps for member inspection. These peaks cannot be designed.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="missing_input",
                message="No Project supplied to run_time_history.",
                possible_causes=["Project was never created/loaded"],
            ),
        )
    refusal = shell_model_refusal("run_time_history", project)
    if refusal is not None:
        return refusal

    applied_defaults = []
    try:
        eff_damping = float(damping_ratio)
    except (TypeError, ValueError):
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="invalid_input",
                message=f"damping_ratio must be a finite number in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}.",
            ),
        )
    if not math.isfinite(eff_damping) or not (0.0 <= eff_damping < 1.0):
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="invalid_input",
                message=f"damping_ratio must be finite and in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}.",
            ),
        )

    # 1. Resolve Scale Factor
    u = getattr(project, "units", None) or getattr(getattr(project, "metadata", None), "units", None)
    if u is None:
        raise ValueError("Units unknown: pass units= or use a Project")
    from struct_core.units import parse_units
    parsed_u = parse_units(u) if isinstance(u, (str, dict)) else u
    conversion = parsed_u.gravity_acceleration
    sf = conversion * float(record_scale)

    try:
        gm = _resolve_ground_motion(
            ground_motion, component=component, direction=direction, units=parsed_u, scale_factor=sf, dt=dt
        )
    except Exception as exc:
        return _ground_motion_failure("run_time_history", ground_motion, exc)

    # P11 (MCP_PLAN.md §3.3): validate_model's issues in what this analysis reads refuse it; the others are warnings
    warnings = check_model_for_analysis(project, "time_history", "run_time_history")
    if isinstance(warnings, ToolResult):
        return warnings

    # 2. Resolve the mass source (passed to the solver; model.mass_source is never assigned) & build the structure
    from .analysis_cases import resolve_dynamic_mass_source

    try:
        resolved_ms, mass_source_desc, mass_messages = resolve_dynamic_mass_source(
            project, subject=f"time history {analysis_case_id}", stored_case=None, explicit_mass_source=mass_source
        )
    except ValueError as exc:
        return ToolResult.failure("run_time_history", AgentError(error_type="invalid_input", message=str(exc)))

    resolved_solver = solver.lower().strip()
    if resolved_solver == "auto":
        resolved_solver = _detect_solver(project)

    try:
        if resolved_solver == "fem2d":
            from fem2d.adapters import model_from_core as fem2d_model_from_core
            structure = fem2d_model_from_core(
                project,
                validate=False,  # validated above (P11)
                include_shear_deformation=include_shear_deformation,
                mass_source=resolved_ms,
            )
        else:
            from fem3d.adapters import model_from_core as fem3d_model_from_core
            structure = fem3d_model_from_core(
                project,
                include_shear_deformation=include_shear_deformation,
                mass_source=resolved_ms,
            )
    except Exception as exc:
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="adapter_failure",
                message=f"Failed to build {resolved_solver} model from project: {exc}",
            ),
        )

    structure.number_dofs()
    structure.apply_boundary_conditions()

    from structdyn import MDF
    # Lumped mass, consistent with run_analysis (modal) and run_response_spectrum
    mdf = MDF.from_fem(structure, zeta=damping_ratio, n_modes=n_modes_damping, lumped=True)

    if np.max(np.abs(mdf.M)) < 1e-12:
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="zero_mass",
                message=f"{resolved_solver} model has zero mass matrix. Assign material density (rho) or nodal lumped mass.",
                possible_causes=[
                    "Material schema lacks rho",
                    "Node schemas lack lumped mass",
                ],
            ),
        )

    # 3. Time-History Integration
    try:
        resp = mdf.find_response_ground_motion(
            gm,
            direction=direction,
            method=method,
        )
    except Exception as exc:
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="solver_failure",
                message=f"Time-history integration failed: {exc}",
            ),
        )

    # 4. Extract Dynamic Response Histories
    time_series = resp["time"].values if "time" in resp else np.arange(len(resp)) * gm.dt
    n_t = len(time_series)
    ndof = mdf.ndof

    # u_free shape: (n_t, ndof)
    u_free = np.column_stack([resp[f"u{i+1}"].values for i in range(ndof)])

    # Map back to full global DOF space: (n_t, neq)
    if hasattr(structure, "expand_displacements"):
        u_global_all = np.asarray(structure.expand_displacements(u_free.T), dtype=float).T
    else:
        u_global_all = np.zeros((n_t, structure.neq))
        u_global_all[:, structure.free_dofs] = u_free

    # Base shear history from global equilibrium of elastic restoring forces: Vb(t) = -iota^T K_r q(t)
    if hasattr(structure, "influence_vector"):
        iota = np.asarray(structure.influence_vector(direction), dtype=float).ravel()
    else:
        comp_idx = {"x": 0, "y": 1, "z": 2}.get(str(direction).lower(), 0)
        free_index = {int(g): i for i, g in enumerate(structure.free_dofs)}
        iota = np.zeros(ndof)
        for node in structure.nodes.values():
            dofs = getattr(node, "dofs", [])
            if comp_idx < len(dofs) and int(dofs[comp_idx]) in free_index:
                iota[free_index[int(dofs[comp_idx])]] = 1.0
    base_shear_history = u_free @ (np.asarray(mdf.K) @ iota)
    peak_base_shear = float(np.max(np.abs(base_shear_history)))

    # 5. Extract Peak Nodal Displacements & Roof Response
    node_results: Dict[Any, NodeResult] = {}
    max_lateral_disp = 0.0
    roof_node_id = None
    max_height = -float("inf")

    for nid, node in structure.nodes.items():
        dofs = getattr(node, "dofs", [])
        u_node = u_global_all[:, dofs]
        peak_u = np.max(np.abs(u_node), axis=0)

        # Height tracking
        h_coord = float(getattr(node, "z", getattr(node, "y", 0.0)))
        if h_coord > max_height:
            max_height = h_coord
            roof_node_id = nid

        if len(dofs) == 6:
            nd = NodeDisplacement(
                ux=float(peak_u[0]),
                uy=float(peak_u[1]),
                uz=float(peak_u[2]),
                rx=float(peak_u[3]),
                ry=float(peak_u[4]),
                rz=float(peak_u[5]),
            )
            lat_disp = float(peak_u[0]) if direction.lower() == "x" else float(peak_u[1])
        elif len(dofs) == 3:
            nd = NodeDisplacement(
                ux=float(peak_u[0]),
                uy=float(peak_u[1]),
                rz=float(peak_u[2]),
            )
            lat_disp = float(peak_u[0]) if direction.lower() == "x" else float(peak_u[1])
        else:
            nd = NodeDisplacement()
            lat_disp = 0.0

        max_lateral_disp = max(max_lateral_disp, lat_disp)
        node_results[nid] = NodeResult(node_id=nid, displacement=nd)

    # 6. Element Force Envelopes for Downstream Code Design
    element_results: Dict[Any, ElementResult] = {}
    max_structure_moment = 0.0
    max_structure_shear = 0.0
    max_structure_axial = 0.0

    if envelope_member_forces:
        for eid, el in structure.elements.items():
            dofs = el.node_i.dofs + el.node_j.dofs
            u_elem_g = u_global_all[:, dofs].T  # (n_elem_dofs, n_t)
            T = el.transformation_matrix()
            k = el.local_stiffness()
            u_elem_local = T @ u_elem_g
            f_local = k @ u_elem_local  # (n_elem_dofs, n_t)
            er = _envelope_element_result(eid, f_local, signed=True)
            max_structure_moment = max(max_structure_moment, er.max_moment)
            max_structure_shear = max(max_structure_shear, er.max_shear)
            max_structure_axial = max(max_structure_axial, er.max_axial)
            element_results[str(eid)] = er

    # 7. Modal Eigenvalues & TimeHistoryResult schema
    from .. import defaults
    from .analysis_cases import cap_modal_modes

    req_modes = int(defaults.MODAL_NUM_MODES.value)
    applied_defaults.append(defaults.MODAL_NUM_MODES.record(analysis_case_id))
    n_th_modes, mode_cap_note = cap_modal_modes(mdf, req_modes)
    if mode_cap_note:
        mass_messages.append(mode_cap_note)
    omega, phi = mdf.modal.modal_analysis(n_modes=n_th_modes)
    freqs = omega / (2.0 * np.pi)
    periods = np.where(freqs > 1e-10, 1.0 / freqs, 0.0)
    modes = [
        ModeShape(
            mode_number=i + 1,
            period=max(float(periods[i]), 1e-6),
            frequency=max(float(freqs[i]), 1e-6),
            circular_frequency=max(float(omega[i]), 1e-6),
        )
        for i in range(len(omega))
    ]
    modal_result = ModalResult(modes=modes)

    # Subsample response series for schema storage (up to 100 snapshots)
    sample_indices = np.linspace(0, n_t - 1, min(100, n_t), dtype=int)
    th_steps: List[TimeStepResult] = []
    for idx in sample_indices:
        t_val = float(time_series[idx])
        step_disps = {}
        for nid, node in structure.nodes.items():
            dofs = getattr(node, "dofs", [])
            u_t = u_global_all[idx, dofs]
            if len(dofs) == 6:
                step_disps[nid] = NodeDisplacement(
                    ux=float(u_t[0]), uy=float(u_t[1]), uz=float(u_t[2]),
                    rx=float(u_t[3]), ry=float(u_t[4]), rz=float(u_t[5]),
                )
            elif len(dofs) == 3:
                step_disps[nid] = NodeDisplacement(
                    ux=float(u_t[0]), uy=float(u_t[1]), rz=float(u_t[2]),
                )
        th_steps.append(TimeStepResult(time=t_val, displacements=step_disps))

    th_result = TimeHistoryResult(dt=float(gm.dt), time_steps=th_steps)

    # 8. Assemble AnalysisResult
    from struct_core import cracked_flexural_status
    from struct_core.analysis_result import format_stiffness_basis

    analysis_result = AnalysisResult(
        analysis_case_id=analysis_case_id,
        element_results=element_results,
        node_results=node_results,
        modal_result=modal_result,
        time_history_result=th_result,
        result_type="time_history",
        carries_factored_actions=False,
        stiffness_basis=format_stiffness_basis(
            cracked=cracked_flexural_status(project.model).status == "cracked",
            include_shear_deformation=include_shear_deformation,
        ),
    )

    project.analysis_results[analysis_case_id] = analysis_result
    project.active_analysis_case = analysis_case_id

    validation = validate_analysis(analysis_result)
    if not validation.ok:
        return ToolResult.failure(
            "run_time_history",
            AgentError(
                error_type="empty_result",
                message="Time-history completed but produced invalid results.",
                possible_causes=validation.error.possible_causes if validation.error else [],
            ),
        )

    out_data = {
        "analysis_case_id": analysis_case_id,
        "solver_used": resolved_solver,
        "ground_motion": getattr(gm, "name", str(ground_motion)),
        "unit_conversion": conversion,
        "record_scale": float(record_scale),
        "acceleration_scale_factor": gm.scale_factor,
        "direction": direction,
        "damping_ratio": eff_damping,
        "mass_source": mass_source_desc,
        "stiffness_basis": analysis_result.stiffness_basis,
        "shear_deformation": shear_deformation_use(project.model, include_shear_deformation),
        "duration": float(time_series[-1]),
        "n_steps": n_t,
        "pga": float(np.max(np.abs(gm.acceleration))),
        "peak_lateral_displacement": max_lateral_disp,
        "peak_base_shear": peak_base_shear,
        "roof_node": roof_node_id,
        "fundamental_period": float(periods[0]) if len(periods) > 0 else 0.0,
        "max_axial_envelope": max_structure_axial,
        "max_shear_envelope": max_structure_shear,
        "max_moment_envelope": max_structure_moment,
        "n_element_results": len(element_results),
        **({"defaults_applied": [d.model_dump() for d in applied_defaults]} if applied_defaults else {}),
        **({"warnings": warnings} if warnings else {}),
        **({"messages": mass_messages} if mass_messages else {}),
    }

    stamp_results(project, [analysis_result], DYNAMIC, criteria_read=None, mass_source=mass_source,
                  solver=resolved_solver, ground_motion=gm, direction=direction, damping_ratio=eff_damping,
                  n_modes_damping=n_modes_damping, method=method, envelope_member_forces=envelope_member_forces)
    return ToolResult.success(
        "run_time_history",
        data=out_data,
        next_suggested_stage="ANALYSIS_COMPLETE",
    )


def _scale_rsa_result_forces(result: AnalysisResult, factor: float) -> AnalysisResult:
    """Scale internal forces, reactions, and RSA accidental torsion moments by ``factor`` (displacements stay unscaled)."""
    scaled_elems = {}
    for eid, er in result.element_results.items():
        scaled_forces = [
            st.model_copy(
                update={
                    "P": st.P * factor,
                    "V2": st.V2 * factor,
                    "V3": st.V3 * factor,
                    "T": st.T * factor,
                    "M2": st.M2 * factor,
                    "M3": st.M3 * factor,
                }
            )
            for st in er.forces
        ]
        scaled_cf: Dict[str, List[BeamSectionForce]] = {}  # model_copy skips validation: never None (M3 bug fix)
        if er.combination_forces:
            scaled_cf = {
                k: [
                    st.model_copy(
                        update={
                            "P": st.P * factor,
                            "V2": st.V2 * factor,
                            "V3": st.V3 * factor,
                            "T": st.T * factor,
                            "M2": st.M2 * factor,
                            "M3": st.M3 * factor,
                        }
                    )
                    for st in sts
                ]
                for k, sts in er.combination_forces.items()
            }
        scaled_elems[eid] = er.model_copy(
            update={
                "forces": scaled_forces,
                "combination_forces": scaled_cf,
                "max_axial": er.max_axial * factor if er.max_axial is not None else None,
                "max_shear": er.max_shear * factor if er.max_shear is not None else None,
                "max_moment": er.max_moment * factor if er.max_moment is not None else None,
            }
        )

    scaled_nodes = {}
    for nid, nr in result.node_results.items():
        r = nr.reaction
        if r is not None:
            r = r.model_copy(
                update={
                    "fx": r.fx * factor,
                    "fy": r.fy * factor,
                    "fz": r.fz * factor,
                    "mx": r.mx * factor,
                    "my": r.my * factor,
                    "mz": r.mz * factor,
                }
            )
        scaled_nodes[nid] = nr.model_copy(update={"reaction": r})

    scaled_torsion = result.rsa_torsion
    if scaled_torsion is not None:
        scaled_recs = [
            rec.model_copy(
                update={
                    "rsa_story_shear": rec.rsa_story_shear * factor,
                    "rsa_story_force": rec.rsa_story_force * factor,
                    "accidental_moment": rec.accidental_moment * factor,
                }
            )
            for rec in scaled_torsion.diaphragm_records
        ]
        scaled_torsion = scaled_torsion.model_copy(update={"diaphragm_records": scaled_recs})

    return result.model_copy(
        update={
            "element_results": scaled_elems,
            "node_results": scaled_nodes,
            "rsa_torsion": scaled_torsion,
        }
    )


def _combine_bidirectional_node_results(
    res_list: List[AnalysisResult],
) -> Dict[Any, NodeResult]:
    """SRSS-combine nodal displacements across orthogonal RSA directions (reactions omitted on multi-direction envelope)."""
    combined: Dict[Any, NodeResult] = {}
    for res in res_list:
        for nid, nr in res.node_results.items():
            d = nr.displacement
            if d is None:
                continue
            if nid not in combined or combined[nid].displacement is None:
                combined[nid] = NodeResult(node_id=nid, displacement=d.model_copy())
            else:
                prev = combined[nid].displacement
                combined[nid] = NodeResult(
                    node_id=nid,
                    displacement=NodeDisplacement(
                        ux=float(math.hypot(prev.ux, d.ux)),
                        uy=float(math.hypot(prev.uy, d.uy)),
                        uz=float(math.hypot(prev.uz, d.uz)),
                        rx=float(math.hypot(prev.rx, d.rx)),
                        ry=float(math.hypot(prev.ry, d.ry)),
                        rz=float(math.hypot(prev.rz, d.rz)),
                    ),
                )
    return combined


def _build_3d_spectrum_points(
    project: Any,
    *,
    resolved_gm: Any,
    spectrum_curve: Any,
    effective_damping: float,
    gm_scale_factor: float,
    n_modes: Optional[int],
    mass_source: Any,
    include_shear_deformation: Optional[bool],
) -> List[Tuple[float, float]]:
    """Build strictly increasing ``(T, Sa_in_g)`` points for ``ResponseSpectrumAnalysis.spectrum_points``."""
    if isinstance(spectrum_curve, dict) and "T" in spectrum_curve and "Sa" in spectrum_curve:
        pairs = sorted(
            zip([float(t) for t in spectrum_curve["T"]], [float(s) for s in spectrum_curve["Sa"]]),
            key=lambda p: p[0],
        )
    elif (
        isinstance(spectrum_curve, (list, tuple))
        and len(spectrum_curve) > 0
        and isinstance(spectrum_curve[0], (list, tuple))
        and len(spectrum_curve[0]) == 2
        and (len(spectrum_curve) != 2 or all(isinstance(row, (list, tuple)) and len(row) == 2 for row in spectrum_curve))
    ):
        pairs = sorted([(float(t), float(s)) for t, s in spectrum_curve], key=lambda p: p[0])
    elif isinstance(spectrum_curve, tuple) and len(spectrum_curve) == 2:
        ts_raw, sas_raw = spectrum_curve
        pairs = sorted(zip([float(t) for t in ts_raw], [float(s) for s in sas_raw]), key=lambda p: p[0])
    else:
        from fem3d.adapters import model_from_core as fem3d_model_from_core
        from structdyn import MDF

        probe = fem3d_model_from_core(
            project,
            load_case_id=None,
            mass_source=mass_source,
            include_self_weight=False,
            include_shear_deformation=include_shear_deformation,
        )
        mdf = MDF.from_fem3d(probe, zeta=effective_damping, n_modes=n_modes, lumped=True, include_rotational_inertia=False)
        if np.max(np.abs(mdf.M)) < 1e-12:
            raise ValueError("fem3d model has zero mass matrix. Assign material density (rho) or nodal lumped mass.")
        omega, _ = mdf.modal.modal_analysis(n_modes=n_modes)
        periods = np.unique(np.asarray(2.0 * np.pi / omega, dtype=float))
        if len(periods) == 0:
            raise ValueError("Modal analysis returned no periods for spectrum_points evaluation.")
        if resolved_gm is not None:
            from structdyn.sdf.response_spectrum import ResponseSpectrum

            df = ResponseSpectrum(periods, effective_damping, resolved_gm).compute()
            t_col = [float(v) for v in df["T"].tolist()]
            sa_col = [float(v) / gm_scale_factor for v in df["pSa"].tolist()]
            pairs = sorted(zip(t_col, sa_col), key=lambda p: p[0])
        elif callable(spectrum_curve):
            pairs = [(float(t), float(spectrum_curve(float(t)))) for t in periods]
        else:
            raise ValueError("Unsupported spectrum specification for 3D ResponseSpectrumAnalysis.")

    dedup: List[Tuple[float, float]] = []
    for t_val, sa_val in pairs:
        if not dedup or t_val > dedup[-1][0] + 1e-12:
            dedup.append((t_val, sa_val))
    if len(dedup) == 1:
        t0, sa0 = dedup[0]
        dedup = [(0.0, sa0), (t0, sa0)] if t0 > 0.0 else [(t0, sa0), (t0 + 1.0, sa0)]
    return dedup


def _validate_rsa_damping_and_modal_case(
    project: Any,
    *,
    damping_ratio: Optional[float],
    modal_case_id: Optional[str],
    n_modes: Optional[int],
    applied_defaults: List[Any],
) -> Tuple[float, Optional[int]]:
    """Validate RSA modal damping and optional modal_case_id / n_modes consistency."""
    from .. import defaults
    from struct_core import ModalAnalysis as ScModalAnalysis
    from structdyn.mdf.analytical_methods.response_spectrum_analysis import validate_modal_damping

    if damping_ratio is None:
        damping_val = float(defaults.MODAL_DAMPING_RATIO.value)
        applied_defaults.append(defaults.MODAL_DAMPING_RATIO.record())
    else:
        try:
            damping_val = float(damping_ratio)
        except (TypeError, ValueError):
            raise ValueError(
                f"damping_ratio must be a finite number in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}."
            ) from None
        if not math.isfinite(damping_val) or not (0.0 <= damping_val < 1.0):
            raise ValueError(
                f"damping_ratio must be finite and in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}."
            )
    effective_damping = float(validate_modal_damping(damping_val, None))
    effective_n_modes = n_modes
    if modal_case_id is not None:
        ac_by_id = {str(ac.id): ac for ac in (getattr(project.model, "analysis_cases", None) or [])}
        if modal_case_id not in ac_by_id:
            raise ValueError(f"modal_case_id {modal_case_id!r} references unknown analysis case.")
        target_mc = ac_by_id[modal_case_id]
        if not isinstance(target_mc, ScModalAnalysis):
            raise ValueError(
                f"modal_case_id {modal_case_id!r} references {type(target_mc).__name__}, not a ModalAnalysis case."
            )
        if n_modes is not None and int(n_modes) != int(target_mc.num_modes):
            raise ValueError(
                f"Conflicting mode counts: modal_case_id={modal_case_id!r} has num_modes={target_mc.num_modes} "
                f"vs n_modes={n_modes}."
            )
        effective_n_modes = int(target_mc.num_modes)
    return effective_damping, effective_n_modes


def _resolve_rsa_spectrum_and_scale(
    project: Any,
    *,
    spectrum: Optional[str],
    design_level: bool,
    spectrum_curve: Any,
    ground_motion: Any,
    Sa: Any,
    Sd: Any,
    dirs_to_run: List[str],
    spectrum_scale: float,
) -> Tuple[str, bool, Optional[Any], Dict[str, float], Any]:
    """Resolve spectrum ('design' vs 'user'), criteria requirements, and per-direction scale factors."""
    has_user_input = spectrum_curve is not None or ground_motion is not None or Sa is not None or Sd is not None
    if spectrum is None:
        spec_mode = "user" if has_user_input else "design"
    else:
        spec_mode = str(spectrum).strip().lower()
        if spec_mode not in ("design", "user"):
            raise ValueError(f"spectrum must be 'design' or 'user', got {spectrum!r}.")
    if spec_mode == "design" and has_user_input:
        raise ValueError(
            "Both spectrum='design' and a user spectrum / ground_motion / Sa / Sd were given; an analysis uses one spectrum."
        )
    if spec_mode == "user" and not has_user_input:
        raise ValueError(
            "spectrum='user' requires spectrum_curve, ground_motion, or Sa/Sd (or pass spectrum='design' for the site design spectrum)."
        )
    is_design_spectrum = spec_mode == "design"
    is_design_level = is_design_spectrum or bool(design_level)
    criteria = getattr(project, "seismic_criteria", None)
    if is_design_level and criteria is None:
        raise ValueError(
            "Project.seismic_criteria is not set; call set_seismic_criteria before running a design-spectrum "
            "or design-level response spectrum analysis (ASCE 7-22 §11.4, §12.2.1)."
        )
    if is_design_spectrum and criteria.site is None:
        raise ValueError(
            "An ASCE 7 design spectrum requires site accelerations sds and sd1 (ASCE 7-22 §11.4.4); "
            "Project.seismic_criteria has no site values, so call set_seismic_criteria with sds and sd1."
        )
    u = getattr(project, "units", None) or getattr(getattr(project, "metadata", None), "units", None)
    if u is None:
        raise ValueError("Units unknown: pass units= or use a Project")
    from struct_core.units import parse_units
    from struct_load import check_rsa_design_scale_factor, criteria_system

    parsed_u = parse_units(u) if isinstance(u, (str, dict)) else u
    g = float(parsed_u.gravity_acceleration)
    sf_by_dir: Dict[str, float] = {}
    if is_design_level:
        ie = float(criteria.importance_factor)
        for d in dirs_to_run:
            sys_d = criteria_system(criteria, d)
            if not sys_d.has_system or sys_d.r_factor is None:
                raise ValueError(
                    f"Direction '{d}' on Project.seismic_criteria has no seismic force-resisting system; "
                    "design-level RSA requires R (ASCE 7-22 §12.2.1, Table 12.2-1)."
                )
            sf_d = g * float(spectrum_scale) * ie / float(sys_d.r_factor)
            check_rsa_design_scale_factor(criteria, d, sf_d, parsed_u)
            sf_by_dir[d] = sf_d
    else:
        for d in dirs_to_run:
            sf_by_dir[d] = g * float(spectrum_scale)
    return spec_mode, is_design_level, criteria, sf_by_dir, parsed_u


def _resolve_rsa_eccentricity(
    project: Any,
    *,
    eccentricity_ratio: Optional[float],
    resolved_solver: str,
    dirs_to_run: List[str],
    applied_defaults: List[Any],
    rsa_messages: List[str],
) -> Tuple[float, List[Any]]:
    """Resolve accidental eccentricity ratio and diaphragm list (validated)."""
    from .. import defaults
    from .generated_loads import rigid_z_diaphragms
    from .loads import _NO_RIGID_DIAPHRAGM_TORSION_MESSAGE

    is_horizontal = all(d in ("x", "y") for d in dirs_to_run)
    z_diaphs = rigid_z_diaphragms(project.model)
    if eccentricity_ratio is None:
        if resolved_solver != "fem2d" and is_horizontal and z_diaphs:
            applied_defaults.append(defaults.ECCENTRICITY_RATIO.record())
            return float(defaults.ECCENTRICITY_RATIO.value), z_diaphs
        if not z_diaphs:
            rsa_messages.append(_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE)
        else:
            rsa_messages.append(
                "Accidental torsion (ASCE 7-22 §12.8.4.2 / §12.9.1.5) was not applied because vertical excitation has no horizontal accidental torsion."
            )
        return 0.0, z_diaphs
    try:
        eff_ecc = float(eccentricity_ratio)
    except (TypeError, ValueError):
        raise ValueError(
            f"eccentricity_ratio must be a finite number in [0.0, 0.15] (ASCE 7-22 §12.8.4.2), got {eccentricity_ratio!r}."
        ) from None
    if not math.isfinite(eff_ecc) or eff_ecc < 0.0 or eff_ecc > 0.15:
        raise ValueError(
            f"eccentricity_ratio must be finite and in [0.0, 0.15] (ASCE 7-22 §12.8.4.2 / §12.8.4.3), got {eccentricity_ratio!r}."
        )
    if eff_ecc > 0.0 and not z_diaphs:
        raise ValueError(
            f"eccentricity_ratio={eff_ecc:g} cannot be applied because the model has no horizontal rigid diaphragm "
            "(ASCE 7-22 §12.8.4.2 / §12.9.1.5 require a 3D model with rigid axis='Z' diaphragms; "
            "define_rigid_diaphragms defines them on named stories)."
        )
    return eff_ecc, z_diaphs


def _make_2d_spectrum_curve(spectrum_curve: Any, criteria: Optional[Any], is_design_spectrum: bool) -> Any:
    """Convert design criteria or user spectrum points/dicts/tuples to a callable Sa(T) for fem2d/structdyn."""
    if is_design_spectrum:
        from struct_load import evaluate_asce7_design_spectrum

        sds_v = float(criteria.site.sds)
        sd1_v = float(criteria.site.sd1)
        tl_v = None if criteria.site.tl is None else float(criteria.site.tl)
        return lambda t: evaluate_asce7_design_spectrum(float(t), sds=sds_v, sd1=sd1_v, tl=tl_v)
    if isinstance(spectrum_curve, dict) and "T" in spectrum_curve and "Sa" in spectrum_curve:
        pairs = sorted(zip([float(t) for t in spectrum_curve["T"]], [float(s) for s in spectrum_curve["Sa"]]))
        ts_a, sas_a = np.asarray([p[0] for p in pairs]), np.asarray([p[1] for p in pairs])
        return lambda t: float(np.interp(float(t), ts_a, sas_a))
    if isinstance(spectrum_curve, (list, tuple)) and len(spectrum_curve) > 0:
        if isinstance(spectrum_curve[0], (list, tuple)) and len(spectrum_curve[0]) == 2 and (
            len(spectrum_curve) != 2 or all(isinstance(row, (list, tuple)) and len(row) == 2 for row in spectrum_curve)
        ):
            pairs = sorted([(float(t), float(s)) for t, s in spectrum_curve])
            ts_a, sas_a = np.asarray([p[0] for p in pairs]), np.asarray([p[1] for p in pairs])
            return lambda t: float(np.interp(float(t), ts_a, sas_a))
        if isinstance(spectrum_curve, tuple) and len(spectrum_curve) == 2:
            pairs = sorted(zip([float(t) for t in spectrum_curve[0]], [float(s) for s in spectrum_curve[1]]))
            ts_a, sas_a = np.asarray([p[0] for p in pairs]), np.asarray([p[1] for p in pairs])
            return lambda t: float(np.interp(float(t), ts_a, sas_a))
    return spectrum_curve


def run_response_spectrum(
    project: Any,
    *,
    analysis_case_id: str,
    paired_case_id: Optional[str] = None,
    spectrum: Optional[str] = None,
    design_level: Optional[bool] = None,
    modal_case_id: Optional[str] = None,
    spectrum_curve: Optional[Any] = None,
    ground_motion: Any = None,
    component: Optional[str] = None,
    dt: Optional[float] = None,
    Sa: Optional[Union[List[float], np.ndarray]] = None,
    Sd: Optional[Union[List[float], np.ndarray]] = None,
    direction: Optional[str] = None,
    combination: Optional[str] = None,
    n_modes: Optional[int] = None,
    damping_ratio: Optional[float] = None,
    eccentricity_ratio: Optional[float] = None,
    diaphragm_ax: Optional[Dict[str, float]] = None,
    spectrum_scale: Optional[float] = None,
    scale_factor: Optional[float] = None,
    solver: str = "auto",
    mass_source: Optional[Any] = None,
    include_shear_deformation: Optional[bool] = None,
) -> ToolResult:
    """
    Run linear dynamic Response Spectrum Analysis (RSA) using ``fem3d.solve_response_spectrum_from_core``
    (3D) or ``structdyn`` bridged with ``fem2d`` (2D), reading design spectrum values, ``R``, ``I_e``,
    and system types from ``Project.seismic_criteria``.

    - Only visible strength combinations referencing stored cases are superposed for design.
    - Stored case(s): when ``analysis_case_id`` matches a stored ``ResponseSpectrumAnalysis`` case, runs it with
      its stored settings (refusing conflicting explicit arguments). Pass ``paired_case_id`` for an orthogonal X+Y
      pair of stored cases to run through ``direction='both'`` (100%-30% combinations).
    - ``spectrum='design'``: ASCE 7-22 §11.4.5.2 two-period design spectrum from ``criteria.site``
      (always design-level, divided by ``R/I_e`` per §12.9.1.2, scaled per §12.9.1.4; every output states
      ``two-period design spectrum, ASCE 7-22 §11.4.5 Exception 2``).
    - ``spectrum='user'``: user curve / ``ground_motion`` / ``Sa`` / ``Sd``; ``design_level=False`` (default,
      approved Q8) runs elastic (no criteria required), while ``design_level=True`` divides by ``R/I_e``
      from ``Project.seismic_criteria``.
    - Recorded spectra use samples in g times model gravity and ``spectrum_scale`` before any design
      reduction. Arrays require ``dt`` in seconds. Objects follow the time-history unit check.
    - Mass source (``resolve_dynamic_mass_source``, reported in ``data["mass_source"]``): with ``modal_case_id``
      (or a stored case's modal case), that modal case's source (CSI Analysis Reference Manual §17.21.3; a
      ``mass_source`` other than the case's source is refused; a case without ``mass_source_id`` uses the active
      source); otherwise ``mass_source`` if given, else the active ``model.mass_source``. A run without a source is
      refused (decision D17: none is built at run time). The same source gives the modal mass and W of §12.9.1.4 and
      §12.12; ``model.mass_source`` is not changed.
    - ASCE 7-22 §12.9.1.4 (design-level runs with site criteria, ``data["elf_scaling"]``): V of §12.8 from the ELF
      code (``struct_load.calculate_elf_story_forces``) with that W, h_n above the base, and the modal period limited
      to C_u T_a. Forces are multiplied by V/V_t where V_t < V (§12.9.1.4.1). Where S_1 >= 0.6 and V_t < C_s W
      (C_s of Eq. 12.8-7), every displacement (the directional results, the summary result, the ``<id>_design``
      envelope, and the story drifts) is multiplied by C_s W/V_t once (§12.9.1.4.2). Displacements are elastic
      (no C_d/I_e); the story drift check applies C_d/I_e. A message names an ELF pattern whose W differs.
    - ``data["story_results"]`` (horizontal directions of design-level or cracked-section runs on a frame with
      columns): per story the elevation, story force and shear (after §12.9.1.4.1), drift, and, where the drift checks
      run (effective cracked flexural modifiers on all concrete frames), C_d δ/I_e, the drift ratio, the §12.12.1 limit, pass/fail, and θ (§12.8.7);
      with the cumulative modal mass participation of the direction.
    - ``include_shear_deformation``: None (default) uses each frame element's own flag, as ``run_analysis``; True or
      False overrides every element. ``data["shear_deformation"]`` states which elements had it (all, none, or
      mixed); ``stiffness_basis`` records an override, and no qualifier where the element flags applied.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "run_response_spectrum",
            AgentError(
                error_type="missing_input",
                message="No Project supplied to run_response_spectrum.",
                possible_causes=["Project was never created/loaded"],
            ),
        )
    refusal = shell_model_refusal("run_response_spectrum", project)
    if refusal is not None:
        return refusal
    if scale_factor is not None:
        return ToolResult.failure(
            "run_response_spectrum",
            AgentError(
                error_type="invalid_input",
                message="scale_factor was replaced by spectrum_scale (dimensionless); the g to model-unit conversion is automatic.",
                possible_causes=["Pass spectrum_scale instead of scale_factor"],
            ),
        )

    from .. import defaults
    from .model_state import stamp_stored_rsa_results
    from .rsa_cases import normalize_spectrum_points, resolve_stored_rsa_run, validate_diaphragm_ax_input

    before = dict(project.analysis_results)
    applied_defaults: List[Any] = []
    rsa_messages: List[str] = []
    resolved_solver = solver.lower().strip()
    if resolved_solver == "auto":
        resolved_solver = _detect_solver(project)

    try:
        if dt is not None and not isinstance(ground_motion, (list, np.ndarray)):
            raise ValueError("dt applies only to array ground_motion input.")
        stored_run = resolve_stored_rsa_run(
            project,
            analysis_case_id=analysis_case_id,
            paired_case_id=paired_case_id,
            explicit={
                "direction": direction, "spectrum": spectrum, "design_level": design_level,
                "modal_case_id": modal_case_id, "n_modes": n_modes, "combination": combination,
                "damping_ratio": damping_ratio, "eccentricity_ratio": eccentricity_ratio,
                "diaphragm_ax": diaphragm_ax,
                "spectrum_scale": spectrum_scale, "spectrum_curve": spectrum_curve,
                "ground_motion": ground_motion, "component": component, "Sa": Sa, "Sd": Sd,
            },
            rsa_messages=rsa_messages,
        )
        if stored_run is not None:
            dirs_to_run = stored_run["dirs_to_run"]
            eff_direction = stored_run["eff_direction"]
            eff_combination = stored_run["eff_combination"]
            effective_damping = stored_run["eff_damping"]
            effective_n_modes = stored_run["eff_n_modes"]
            eff_modal_id = stored_run["eff_modal_id"]
            modal_case = stored_run["modal_case"]
            eff_ecc = stored_run["eff_ecc"]
            eff_diaph_ax = stored_run["eff_diaph_ax"]
            z_diaphs = stored_run["z_diaphs"]
            spec_mode = stored_run["spec_mode"]
            is_design_level = stored_run["is_design_level"]
            criteria = stored_run["criteria"]
            eff_spectrum_scale = stored_run["spectrum_scale"]
            sf_by_dir = stored_run["sf_by_dir"]
            r_by_dir = stored_run["r_by_dir"]
            importance_factor = stored_run["importance_factor"]
            eff_spectrum_curve = stored_run["spectrum_points"]
            eff_function_name = stored_run["function_name"]
        else:
            eff_direction = "x" if direction is None else str(direction)
            dir_clean = eff_direction.lower().strip()
            dirs_to_run = ["x", "y"] if dir_clean in ("both", "xy", "bidirectional") else [dir_clean]
            if combination is None:
                eff_combination = str(defaults.MODAL_COMBINATION.value)
                applied_defaults.append(defaults.MODAL_COMBINATION.record())
            else:
                eff_combination = str(combination).strip().upper()
                if eff_combination not in ("CQC", "SRSS", "ABS"):
                    raise ValueError(f"combination must be 'CQC', 'SRSS', or 'ABS', got {combination!r}.")
            eff_design_level = False if design_level is None else bool(design_level)
            eff_spectrum_scale = 1.0 if spectrum_scale is None else float(spectrum_scale)
            if isinstance(spectrum_curve, (list, dict)) and not callable(spectrum_curve):
                eff_spectrum_curve: Any = normalize_spectrum_points(spectrum_curve)
            else:
                eff_spectrum_curve = spectrum_curve
            eff_function_name = None
            eff_modal_id = modal_case_id
            effective_damping, effective_n_modes = _validate_rsa_damping_and_modal_case(
                project, damping_ratio=damping_ratio, modal_case_id=modal_case_id, n_modes=n_modes,
                applied_defaults=applied_defaults,
            )
            spec_mode, is_design_level, criteria, sf_by_dir, record_units = _resolve_rsa_spectrum_and_scale(
                project, spectrum=spectrum, design_level=eff_design_level, spectrum_curve=eff_spectrum_curve,
                ground_motion=ground_motion, Sa=Sa, Sd=Sd, dirs_to_run=dirs_to_run, spectrum_scale=eff_spectrum_scale,
            )
            r_by_dir: Dict[str, float] = {}
            importance_factor: Optional[float] = None
            if is_design_level and criteria is not None:
                from struct_load import criteria_system

                importance_factor = float(criteria.importance_factor)
                r_by_dir = {d: float(criteria_system(criteria, d).r_factor) for d in dirs_to_run}
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("Unknown "):
            err_kind = "unknown_case"
        elif "is not set" in msg or "has no site values" in msg or "requires spectrum_curve" in msg or "requires spectrum_points" in msg:
            err_kind = "missing_input"
        else:
            err_kind = "invalid_input"
        return ToolResult.failure("run_response_spectrum", AgentError(error_type=err_kind, message=msg))

    from struct_core import cracked_flexural_status
    from .modifiers import stiffness_refusal, unchecked_stiffness

    status = cracked_flexural_status(project.model)
    eff_cracked = status.status == "cracked"

    # D9: recompute generated loads for the current model. The
    # spectral cases read no load pattern, and the §12.9.1.4 base shear is computed here from the current mass
    from .analysis import _dead_and_live_ids, _fluid_ids
    from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result

    try:
        if stored_run is not None and project.seismic_criteria is not None:
            from struct_load import check_generated_combination_types
            check_generated_combination_types(project.model)
        dead_ids, live_ids = _dead_and_live_ids(project.model)
    except ValueError as exc:
        return ToolResult.failure(
            "run_response_spectrum", AgentError(error_type="design_envelope_failed", message=str(exc))
        )
    try:
        generated = recompute_generated_loads(project, solved_case_ids=[*dead_ids, *live_ids, *_fluid_ids(project.model)])
    except GeneratedLoadsRefused as exc:
        return refused_result("run_response_spectrum", exc)
    # P11 (MCP_PLAN.md §3.3): validate_model's issues in what this analysis reads refuse it; the others are warnings
    warnings = check_model_for_analysis(project, "response_spectrum", "run_response_spectrum")
    if isinstance(warnings, ToolResult):
        return warnings

    samples = []
    if callable(eff_spectrum_curve):
        # Observe the actual solver evaluations, including closures, without invoking the function twice.
        function = eff_spectrum_curve

        def sampled_curve(period):
            ordinate = float(function(period))
            samples.append((float(period), ordinate))
            return ordinate

        eff_spectrum_curve = sampled_curve

    is_design_spectrum = spec_mode == "design"
    # The mass source is resolved here and passed to every solver call and to W (§12.9.1.4, §12.12); model.mass_source
    # is never assigned. With modal_case_id, the modal case's source applies (CSI Analysis Reference Manual §17.21.3).
    from .analysis_cases import resolve_dynamic_mass_source

    if stored_run is None:
        modal_case = (
            next(ac for ac in project.model.analysis_cases if str(ac.id) == str(eff_modal_id))
            if eff_modal_id is not None else None
        )
    mass_messages: List[str] = []
    try:
        resolved_ms, mass_source_desc, mass_messages = resolve_dynamic_mass_source(
            project, subject=f"response spectrum {analysis_case_id}", stored_case=modal_case,
            explicit_mass_source=mass_source,
        )
    except ValueError as exc:
        return ToolResult.failure("run_response_spectrum", AgentError(error_type="invalid_input", message=str(exc)))
    rsa_messages.extend(mass_messages)
    if modal_case is not None:
        rsa_messages.insert(0, (
            f"response spectrum {analysis_case_id} uses the mass source of modal case {eff_modal_id}: "
            f"{mass_source_desc} (CSI Analysis Reference Manual §17.21.3)"
        ))

    if stored_run is None:
        try:
            eff_ecc, z_diaphs = _resolve_rsa_eccentricity(
                project, eccentricity_ratio=eccentricity_ratio, resolved_solver=resolved_solver,
                dirs_to_run=dirs_to_run, applied_defaults=applied_defaults, rsa_messages=rsa_messages,
            )
            eff_diaph_ax = validate_diaphragm_ax_input(
                project.model, diaphragm_ax, eccentricity_ratio=eff_ecc, z_diaphs=z_diaphs,
                rsa_messages=rsa_messages, context=f"RSA run {analysis_case_id!r}",
            )
        except ValueError as exc:
            return ToolResult.failure("run_response_spectrum", AgentError(error_type="invalid_input", message=str(exc)))

    resolved_gm_by_dir: Dict[str, Any] = {}
    if ground_motion is not None:
        if len(dirs_to_run) > 1:
            is_event = isinstance(ground_motion, (str, Path)) and not is_record_file(ground_motion)
            if not is_event:
                return ToolResult.failure(
                    "run_response_spectrum",
                    AgentError(
                        error_type="invalid_input",
                        message=(
                            f"Bidirectional recorded-motion RSA (direction={eff_direction!r}) requires separate "
                            "components for X and Y. A single record file, array, or GroundMotion provides only one "
                            "component; pass a multi-component event (e.g. 'elcentro') or run 'x' and 'y' separately."
                        ),
                    ),
                )
            text = str(ground_motion)
            if component is not None or ":" in text or "/" in text:
                return ToolResult.failure(
                    "run_response_spectrum",
                    AgentError(
                        error_type="invalid_input",
                        message=(
                            f"Bidirectional recorded-motion RSA (direction={eff_direction!r}) cannot use a single "
                            "explicit component for both X and Y. Omit component and any ':component' / '/component' "
                            "suffix for a multi-component event, or run 'x' and 'y' separately."
                        ),
                    ),
                )
        for d_dir in dirs_to_run:
            try:
                resolved_gm_by_dir[d_dir] = _resolve_ground_motion(
                    ground_motion, component=component, direction=d_dir, units=record_units,
                    scale_factor=sf_by_dir[d_dir], dt=dt,
                )
            except Exception as exc:
                return _ground_motion_failure("run_response_spectrum", ground_motion, exc)

    from struct_core import TWO_PERIOD_DESIGN_SPECTRUM_NOTE, parse_units
    from struct_core.analysis_result import envelope_results, format_stiffness_basis

    rsa_stiffness_basis = format_stiffness_basis(cracked=eff_cracked, include_shear_deformation=include_shear_deformation)

    rsa_res = None
    rsa_res_by_dir: Dict[str, Dict[str, Any]] = {}
    story_response: Dict[str, Dict[int, Tuple[float, float, float]]] = {}
    base_shear_by_direction: Dict[str, float] = {}
    core_runs: Dict[str, Any] = {}
    directional: Dict[str, AnalysisResult] = {}
    structure = None
    dir_forces_2d: Dict[str, Dict[Any, List[float]]] = {}
    dir_disps_2d: Dict[str, Dict[Any, List[float]]] = {}

    if resolved_solver == "fem2d":
        try:
            from fem2d.adapters import model_from_core as fem2d_model_from_core
            from structdyn import MDF

            structure = fem2d_model_from_core(
                project,
                validate=False,  # validated above (P11)
                include_shear_deformation=include_shear_deformation,
                mass_source=resolved_ms,
            )
            structure.number_dofs()
            structure.apply_boundary_conditions()
            mdf = MDF.from_fem(structure, zeta=effective_damping, lumped=True)
            if np.max(np.abs(mdf.M)) < 1e-12:
                return ToolResult.failure(
                    "run_response_spectrum",
                    AgentError(
                        error_type="zero_mass",
                        message="fem2d model has zero mass matrix. Assign material density (rho) or nodal lumped mass.",
                        possible_causes=["rho was left at 0.0 on materials", "No story or nodal masses were assigned"],
                    ),
                )
        except Exception as exc:
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(
                    error_type="adapter_failure",
                    message=f"Failed to build fem2d model from project: {exc}",
                ),
            )

        try:
            eff_curve_2d = _make_2d_spectrum_curve(eff_spectrum_curve, criteria, is_design_spectrum)
            for d_dir in dirs_to_run:
                sub_res = structure.response_spectrum_analysis(
                    params=None,
                    spectrum_curve=eff_curve_2d,
                    gm=resolved_gm_by_dir[d_dir] if d_dir in resolved_gm_by_dir else None,
                    Sa=Sa,
                    Sd=Sd,
                    n_modes=effective_n_modes,
                    ji=effective_damping,
                    direction=d_dir,
                    scale_factor=sf_by_dir[d_dir],
                    combination=eff_combination,
                )
                participation = float(np.sum(np.asarray(sub_res["mass_participation_ratio"], dtype=float)))
                if effective_n_modes is not None and participation < MIN_MASS_PARTICIPATION - 1e-9:
                    return ToolResult.failure(
                        "run_response_spectrum",
                        AgentError(
                            error_type="insufficient_modes",
                            message=(f"n_modes={effective_n_modes} gives {participation:.1%} of the mass in the {d_dir.upper()} "
                                     f"direction; ASCE 7-22 §12.9.1.1 requires at least {MIN_MASS_PARTICIPATION:.0%}."),
                            possible_causes=["Too few modes: increase n_modes, or omit it to include every mode"],
                        ),
                    )
                rsa_res = sub_res
                rsa_res_by_dir[d_dir] = sub_res
                base_shear_by_direction[d_dir] = float(sub_res["combined_base_shear"][0])
                if (eff_cracked or is_design_level) and d_dir in ("x", "y"):
                    story_response[d_dir] = _rsa_story_response(project, structure, sub_res, eff_combination, d_dir)
                dir_forces_2d[d_dir] = {
                    eid: [float(abs(val)) for val in f_el]
                    for eid, f_el in sub_res["combined_element_forces"].items()
                }
                dir_disps_2d[d_dir] = {
                    nid: [float(v) for v in structure.disp[getattr(node, "dofs", [])]]
                    for nid, node in structure.nodes.items()
                    if len(getattr(node, "dofs", [])) in (3, 6)
                }
        except Exception as exc:
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(
                    error_type="rsa_execution_failed",
                    message=f"Response spectrum analysis failed: {exc}",
                ),
            )
    else:
        try:
            from fem3d import rsa_result_to_core, solve_response_spectrum_from_core
            from fem3d.adapters import model_from_core as fem3d_model_from_core
            from struct_core import ModalAnalysis as ScModalAnalysis, ResponseSpectrumAnalysis as ScResponseSpectrumAnalysis

            diaph_ax = dict(eff_diaph_ax)
            existing_modal = any(
                isinstance(ac, ScModalAnalysis) for ac in (getattr(project.model, "analysis_cases", None) or [])
            )
            if stored_run is None and eff_modal_id is None and n_modes is None and existing_modal:
                solve_target = project.model_copy(deep=False)
                solve_target.model = project.model.model_copy(
                    update={
                        "analysis_cases": [
                            ac for ac in project.model.analysis_cases if not isinstance(ac, ScModalAnalysis)
                        ]
                    }
                )
            else:
                solve_target = project

            shared_spectrum_points: Optional[List[Tuple[float, float]]] = None
            if Sa is None and Sd is None and not is_design_spectrum and not resolved_gm_by_dir:
                if stored_run is not None:
                    shared_spectrum_points = list(eff_spectrum_curve)
                else:
                    shared_spectrum_points = _build_3d_spectrum_points(
                        project,
                        resolved_gm=None,
                        spectrum_curve=eff_spectrum_curve,
                        effective_damping=effective_damping,
                        gm_scale_factor=sf_by_dir[dirs_to_run[0]],
                        n_modes=effective_n_modes,
                        mass_source=resolved_ms,
                        include_shear_deformation=include_shear_deformation,
                    )

            case_id_for_dir: Dict[str, str] = {}
            if stored_run is not None:
                case_id_for_dir[str(stored_run["primary"].direction).lower()] = str(stored_run["primary"].id)
                if stored_run["paired"] is not None:
                    case_id_for_dir[str(stored_run["paired"].direction).lower()] = str(stored_run["paired"].id)
            elif len(dirs_to_run) == 1:
                case_id_for_dir[dirs_to_run[0]] = analysis_case_id

            for d_dir in dirs_to_run:
                dir_case_id = case_id_for_dir.get(d_dir, f"{analysis_case_id}_E{d_dir.upper()}")
                if Sa is not None or Sd is not None:
                    if structure is None:
                        structure = fem3d_model_from_core(
                            project,
                            load_case_id=None,
                            mass_source=resolved_ms,
                            include_self_weight=False,
                            include_shear_deformation=include_shear_deformation,
                        )
                    sub_res = structure.response_spectrum_analysis(
                        Sa=Sa,
                        Sd=Sd,
                        n_modes=effective_n_modes,
                        ji=effective_damping,
                        direction=d_dir,
                        scale_factor=sf_by_dir[d_dir],
                        combination=eff_combination,
                        lumped=True,
                        include_rotational_inertia=False,
                        eccentricity_ratio=eff_ecc,
                        diaphragm_ax=diaph_ax if eff_ecc > 0.0 else None,
                    )
                    core_run = rsa_result_to_core(
                        structure,
                        sub_res,
                        analysis_case_id=dir_case_id,
                        direction=d_dir,
                        eccentricity_ratio=eff_ecc,
                        stiffness_basis=rsa_stiffness_basis,
                    )
                else:
                    if Sa is None and Sd is None and not is_design_spectrum:
                        if resolved_gm_by_dir:
                            dir_spectrum_points = _build_3d_spectrum_points(
                                project,
                                resolved_gm=resolved_gm_by_dir[d_dir],
                                spectrum_curve=eff_spectrum_curve,
                                effective_damping=effective_damping,
                                gm_scale_factor=sf_by_dir[d_dir],
                                n_modes=effective_n_modes,
                                mass_source=resolved_ms,
                                include_shear_deformation=include_shear_deformation,
                            )
                        else:
                            dir_spectrum_points = shared_spectrum_points
                    else:
                        dir_spectrum_points = None
                    rsa_case = ScResponseSpectrumAnalysis(
                        id=dir_case_id,
                        direction=d_dir.upper(),
                        combination=eff_combination,
                        damping_ratio=effective_damping,
                        modal_case_id=eff_modal_id,

                        spectrum="design" if is_design_spectrum else "user",
                        design_level=is_design_level,
                        function_name=eff_function_name,
                        spectrum_points=dir_spectrum_points,
                        spectrum_scale=eff_spectrum_scale,
                        eccentricity_ratio=eff_ecc,
                        diaphragm_ax=diaph_ax,
                    )
                    core_run = solve_response_spectrum_from_core(
                        solve_target,
                        rsa_case,
                        num_modes=effective_n_modes,
                        mass_source=resolved_ms,
                        include_shear_deformation=include_shear_deformation,
                        design_level=is_design_level,
                    )
                    sub_res = core_run.rsa_output
                    structure = core_run.structure

                participation = float(np.sum(np.asarray(sub_res["mass_participation_ratio"], dtype=float)))
                if effective_n_modes is not None and participation < MIN_MASS_PARTICIPATION - 1e-9:
                    return ToolResult.failure(
                        "run_response_spectrum",
                        AgentError(
                            error_type="insufficient_modes",
                            message=(f"n_modes={effective_n_modes} gives {participation:.1%} of the mass in the {d_dir.upper()} "
                                     f"direction; ASCE 7-22 §12.9.1.1 requires at least {MIN_MASS_PARTICIPATION:.0%}."),
                            possible_causes=["Too few modes: increase n_modes, or omit it to include every mode"],
                        ),
                    )
                rsa_res = sub_res
                rsa_res_by_dir[d_dir] = sub_res
                core_runs[d_dir] = core_run
                base_shear_by_direction[d_dir] = float(sub_res["combined_base_shear"][0])
                if (eff_cracked or is_design_level) and d_dir in ("x", "y"):
                    story_response[d_dir] = _rsa_story_response(project, structure, sub_res, eff_combination, d_dir)
        except Exception as exc:
            err_msg = str(exc)
            err_type = "zero_mass" if "zero mass" in err_msg.lower() else "rsa_execution_failed"
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(
                    error_type=err_type,
                    message=f"Response spectrum analysis failed: {err_msg}",
                ),
            )

    # 4b. ASCE 7-22 §12.9.1.4.1: scale design-level spectrum forces up to the ELF base shear (when criteria.site is set)
    elf_scaling: Dict[str, Any] = {
        "applied": False,
        "reason": "Not a design-level spectrum RSA with site criteria (Section 12.9.1.4 does not apply).",
    }
    if is_design_level and ground_motion is None and criteria.site is not None and Sa is None and Sd is None:
        try:
            elf_scaling = _elf_base_shear_scaling(
                project,
                rsa_res_by_dir,
                base_shear_by_direction,
                mass_source=resolved_ms,
                mass_source_desc=mass_source_desc,
            )
        except Exception as exc:
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(error_type="elf_scaling_failed", message=f"Section 12.9.1.4 scaling failed: {exc}"),
            )
        for m in elf_scaling["messages"]:
            if m not in rsa_messages:
                rsa_messages.append(m)
        # Each factor is applied once: forces (§12.9.1.4.1) and displacements (§12.9.1.4.2) of the directional
        # results used in the summary and subsequent combination evaluation.
        for d_dir, factor in elf_scaling["factors"].items():
            drift_factor = elf_scaling["drift_factors"][d_dir]
            base_shear_by_direction[d_dir] *= factor
            if resolved_solver == "fem2d":
                dir_forces_2d[d_dir] = {eid: [v * factor for v in f_el] for eid, f_el in dir_forces_2d[d_dir].items()}
                dir_disps_2d[d_dir] = {nid: [v * drift_factor for v in u] for nid, u in dir_disps_2d[d_dir].items()}
            elif abs(factor - 1.0) > 1e-12 or abs(drift_factor - 1.0) > 1e-12:
                cr = core_runs[d_dir]
                core_runs[d_dir] = type(cr)(
                    combined_result=_scale_rsa_result(cr.combined_result, factor, drift_factor),
                    centered_result=_scale_rsa_result(cr.centered_result, factor, drift_factor),
                    static_torsion=_scale_rsa_result(cr.static_torsion, factor, drift_factor),
                    rsa_output=cr.rsa_output,
                    structure=cr.structure,
                    spectrum_note=cr.spectrum_note,
                )

    from .seismic_criteria import build_rsa_analysis_record

    seismic_analysis_summary = build_rsa_analysis_record(
        project,
        criteria,
        analysis_case_id=analysis_case_id,
        dirs_to_run=dirs_to_run,
        design_level=is_design_level,
        is_design_spectrum=is_design_spectrum,
    )

    if is_design_level and criteria.site is not None and criteria.site.s1 is not None:
        from struct_load import seismic_design_category
        from .seismic_criteria import _building_height_model_units, _evaluate_limitations

        hn_val = _building_height_model_units(project.model)
        u_lim = parse_units(project.metadata.units)
        sdc_lim = seismic_design_category(criteria)
        _, lim_warnings = _evaluate_limitations(criteria, sdc_lim, hn_val, u_lim)
        rsa_messages.extend(lim_warnings)

    if is_design_spectrum:
        rsa_messages.append(TWO_PERIOD_DESIGN_SPECTRUM_NOTE)

    # 5-8. Modal Eigenvalues, Auxiliary Flexibility & Assemble Case Result(s) (C32: case IDs only)
    omega = rsa_res["omega"]
    periods = rsa_res["periods"]
    freqs = omega / (2.0 * np.pi)
    participation_by_dir = {
        d: np.asarray(res["mass_participation_ratio"], dtype=float) for d, res in rsa_res_by_dir.items()
    }
    modes = [
        ModeShape(
            mode_number=i + 1,
            period=max(float(periods[i]), 1e-6),
            frequency=max(float(freqs[i]), 1e-6),
            circular_frequency=max(float(omega[i]), 1e-6),
            **{f"mass_participation_{d}": min(1.0, max(0.0, float(r[i]))) for d, r in participation_by_dir.items()},
        )
        for i in range(len(omega))
    ]
    modal_result = ModalResult(modes=modes)
    spec_notes = [TWO_PERIOD_DESIGN_SPECTRUM_NOTE] if is_design_spectrum else []

    # ALWAYS compute and attach auxiliary pattern flexibility so switching second_order_method never needs a rerun
    from struct_core import frame_stories
    from .frame_stability import pattern_flexibility

    horiz_dirs = sorted(d for d in dirs_to_run if d in ("x", "y"))
    flex_dict: Dict[str, Dict[int, float]] = {}
    flexibility_solves = 0
    if horiz_dirs and frame_stories(project.model):
        flex_count = [0]

        def _solve_flex(case: Any) -> AnalysisResult:
            flex_count[0] += 1
            return _solve_static_case(project, case, resolved_solver, include_shear_deformation)

        flexibility = pattern_flexibility(project, _solve_flex, horiz_dirs)
        flex_dict = flexibility_to_dict(flexibility)
        flexibility_solves = flex_count[0]

    if resolved_solver == "fem2d":
        node_disps_2d: Dict[Any, List[float]] = {}
        for disps in dir_disps_2d.values():
            for nid, u in disps.items():
                prev = node_disps_2d.get(nid)
                node_disps_2d[nid] = list(u) if prev is None else [float(np.hypot(a, b)) for a, b in zip(prev, u)]
        node_results: Dict[Any, NodeResult] = {}
        for nid, node in structure.nodes.items():
            dofs = getattr(node, "dofs", [])
            d = node_disps_2d.get(nid)
            nd = NodeDisplacement(ux=float(d[0]), uy=float(d[1]), rz=float(d[2])) if (d is not None and len(dofs) == 3) else NodeDisplacement()
            node_results[str(nid)] = NodeResult(node_id=nid, displacement=nd)
        if len(dirs_to_run) == 1:
            d0 = dirs_to_run[0]
            reac_map = _rsa_support_reactions(
                project.model,
                structure,
                rsa_res_by_dir[d0],
                eff_combination,
                factor=float(elf_scaling["factors"][d0]) if "factors" in elf_scaling else 1.0,
            )
            for nid, r_nr in reac_map.items():
                key = str(nid)
                if key in node_results:
                    node_results[key] = node_results[key].model_copy(update={"reaction": r_nr.reaction})
                else:
                    node_results[key] = r_nr

        comb_forces: Dict[Any, List[float]] = {}
        for forces in dir_forces_2d.values():
            for eid, f_el in forces.items():
                prev = comb_forces.get(eid)
                comb_forces[eid] = f_el if prev is None else [max(a, b) for a, b in zip(prev, f_el)]
        element_results = _rsa_element_results(structure, comb_forces)
        analysis_result = AnalysisResult(
            analysis_case_id=analysis_case_id,
            result_type="rsa",
            element_results=element_results,
            node_results=node_results,
            modal_result=modal_result,
            stiffness_basis=rsa_stiffness_basis,
            rsa_pattern_flexibility={d: dict(flex_dict[d]) for d in dirs_to_run if d in flex_dict} or None,
            notes=list(spec_notes),
        )
        stored_dir_results: Dict[str, AnalysisResult] = {d: analysis_result for d in dirs_to_run if len(dirs_to_run) == 1}
    else:
        stored_dir_results = {}
        for d_dir, cr in core_runs.items():
            if d_dir in case_id_for_dir:
                cid_d = case_id_for_dir[d_dir]
                dir_res = cr.combined_result.model_copy(
                    update={
                        "analysis_case_id": cid_d,
                        "modal_result": modal_result,
                        "rsa_pattern_flexibility": {d_dir: dict(flex_dict[d_dir])} if d_dir in flex_dict else None,
                        "notes": list(spec_notes),
                    }
                )
                stored_dir_results[d_dir] = dir_res
        if len(dirs_to_run) == 1:
            analysis_result = stored_dir_results[dirs_to_run[0]]
        else:
            env = envelope_results(
                [core_runs[d].combined_result for d in dirs_to_run],
                output_case_id=analysis_case_id,
            )
            analysis_result = AnalysisResult(
                analysis_case_id=analysis_case_id,
                result_type="rsa",
                element_results=env.element_results,
                node_results=_combine_bidirectional_node_results([core_runs[d].combined_result for d in dirs_to_run]),
                shell_results=env.shell_results,
                shell_node_results=env.shell_node_results,
                modal_result=modal_result,
                stiffness_basis=rsa_stiffness_basis,
                rsa_pattern_flexibility=flex_dict or None,
                notes=list(spec_notes),
            )
        element_results = analysis_result.element_results

    max_lateral_disp = max(
        (
            float(math.hypot(nr.displacement.ux, nr.displacement.uy))
            if resolved_solver != "fem2d"
            else float(abs(nr.displacement.ux))
            for nr in analysis_result.node_results.values()
            if nr.displacement is not None
        ),
        default=0.0,
    )
    max_structure_axial = max((er.max_axial for er in element_results.values()), default=0.0)
    max_structure_shear = max((er.max_shear for er in element_results.values()), default=0.0)
    max_structure_moment = max((er.max_moment for er in element_results.values()), default=0.0)

    # 9. ASCE 7-22 story drift and stability: ensure current static gravity results for Px (§12.8.7)
    from struct_interpret.asce7_22.drift_stability import unchecked_report
    static_defaults = []
    from .analysis import run_analysis as _run_static_analysis
    from .model_state import is_current as _is_current, model_fingerprints as _model_fps

    drift_status = rsa_drift_check_status(
        recorded=seismic_analysis_summary["recorded"], design_level=is_design_level,
        flexure=status, criteria=criteria, story_response=story_response,
    )

    def _collect_gravity_results(fps_cur: Any) -> Dict[str, AnalysisResult]:
        found: Dict[str, AnalysisResult] = {}
        for gid in list(dead_ids) + list(live_ids):
            r_g = project.analysis_results.get(gid)
            if r_g is None and str(gid) != gid:
                r_g = project.analysis_results.get(str(gid))
            if (
                r_g is not None
                and r_g.result_type == "case"
                and r_g.run_kind == "static"
                and _is_current(project, r_g, fps_cur)
            ):
                found[gid] = r_g
        return found

    static_analysis_run_first: List[str] = []
    gravity_results: Dict[str, AnalysisResult] = {}
    if drift_status == "checked":
        if not dead_ids:
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(
                    error_type="missing_input",
                    message="Story drift / stability checks need the dead (and live) load cases for Px (ASCE 7-22 §12.8.7).",
                ),
            )
        fps = _model_fps(project)
        gravity_results = _collect_gravity_results(fps)
        required_gravity = list(dead_ids) + list(live_ids)
        if not all(gid in gravity_results for gid in required_gravity):
            static_res = _run_static_analysis(
                project,
                analysis_type="static",
                solver=resolved_solver,
                load_case_id=None,
                include_self_weight=True,
                include_shear_deformation=include_shear_deformation,
            )
            if not static_res.ok:
                return static_res
            warnings.extend(static_res.data.get("warnings", []))
            static_defaults = static_res.data.get("defaults_applied", [])
            static_analysis_run_first = [str(lc.id) for lc in project.model.load_cases]
            rsa_messages.append(
                "Static analysis ran first for all load patterns "
                f"({', '.join(static_analysis_run_first)}) to supply current gravity results for Px "
                "(ASCE 7-22 §12.8.7)."
            )
            fps = _model_fps(project)
            gravity_results = _collect_gravity_results(fps)

    # Commit RSA case results now (after any prerequisite static run) so stamps and active case match
    before = dict(project.analysis_results)
    if resolved_solver == "fem2d":
        project.analysis_results[analysis_case_id] = analysis_result
    else:
        for dir_res in stored_dir_results.values():
            project.analysis_results[str(dir_res.analysis_case_id)] = dir_res
        if len(dirs_to_run) > 1 and stored_run is None:
            project.analysis_results[analysis_case_id] = analysis_result
    project.active_analysis_case = analysis_case_id

    # 10. ASCE 7-22 story drift and stability attached per direction to each stored RSA case result

    drift_rows: Dict[Tuple[int, str], Dict[str, Any]] = {}
    all_frame_checks: List[Any] = []
    if stored_dir_results:
        for d_dir, dir_res in stored_dir_results.items():
            if drift_status == "checked":
                try:
                    d_report, d_checks = _rsa_drift_checks(
                        project, {d_dir: story_response[d_dir]}, gravity_results,
                        elf_scaling.get("drift_factors", {}), defaults_applied=applied_defaults,
                    )
                except Exception as exc:
                    return ToolResult.failure(
                        "run_response_spectrum",
                        AgentError(error_type="drift_check_failure", message=f"Story drift / stability evaluation failed: {exc}"),
                    )
                dir_res.code_checks = d_checks
                all_frame_checks.extend(d_checks)
            else:
                d_report = (
                    unchecked_stiffness("rsa", status)
                    if is_design_level and not eff_cracked
                    else unchecked_report("rsa", drift_status)
                )
            dir_res.drift_stability = d_report
            for row in d_report.rows:
                drift_rows[(row.story - 1, row.direction)] = row.model_dump()
    else:
        if drift_status == "checked":
            try:
                drift_report, drift_checks = _rsa_drift_checks(
                    project, story_response, gravity_results, elf_scaling.get("drift_factors", {}),
                    defaults_applied=applied_defaults,
                )
            except Exception as exc:
                return ToolResult.failure(
                    "run_response_spectrum",
                    AgentError(error_type="drift_check_failure", message=f"Story drift / stability evaluation failed: {exc}"),
                )
            analysis_result.code_checks = drift_checks
            all_frame_checks.extend(drift_checks)
        else:
            drift_report = (
                unchecked_stiffness("rsa", status)
                if is_design_level and not eff_cracked
                else unchecked_report("rsa", drift_status)
            )
        analysis_result.drift_stability = drift_report
        for row in drift_report.rows:
            drift_rows[(row.story - 1, row.direction)] = row.model_dump()

    for res_check in (list(stored_dir_results.values()) if stored_dir_results else [analysis_result]):
        validation = validate_analysis(res_check)
        if not validation.ok:
            return ToolResult.failure(
                "run_response_spectrum",
                AgentError(
                    error_type="empty_result",
                    message="Response spectrum completed but produced invalid results.",
                    possible_causes=validation.error.possible_causes if validation.error else [],
                ),
            )

    read = CRITERIA_ALL if is_design_level else None
    if stored_run is not None:
        stamp_stored_rsa_results(project, before=before, stored_run=stored_run, mass_source=mass_source,
                                 criteria_read=read)
    else:
        stamp_results(
            project, [analysis_result], DYNAMIC, modal_case_id=eff_modal_id, mass_source=mass_source,
            criteria_read=read, solver=resolved_solver, spectrum=spec_mode, design_level=is_design_level,
            spectrum_curve=samples if callable(eff_spectrum_curve) else eff_spectrum_curve, Sa=Sa, Sd=Sd,
            ground_motion=resolved_gm_by_dir, spectrum_scale=eff_spectrum_scale, directions=dirs_to_run,
            combination=eff_combination, damping_ratio=effective_damping,
            n_modes=effective_n_modes if eff_modal_id is None else None,
            eccentricity_ratio=eff_ecc, diaphragm_ax=eff_diaph_ax,
        )

    combined_base_shear = max(base_shear_by_direction.values())
    mmpr = rsa_res["mass_participation_ratio"]
    story_results = _rsa_story_results(project, story_response, elf_scaling, drift_rows, modes)
    shear_use = shear_deformation_use(project.model, include_shear_deformation)
    if stored_dir_results:
        for d_dir, dir_res in stored_dir_results.items():
            dir_res.rsa_summary = build_rsa_run_summary(
                project,
                spectrum=spec_mode, design_level=is_design_level, spectrum_scale=eff_spectrum_scale,
                importance_factor=importance_factor if is_design_level else None, combination=eff_combination,
                mass_source_desc=mass_source_desc, elf_scaling=elf_scaling,
                story_results={d_dir: story_results[d_dir]} if d_dir in story_results else {},
                base_shear_by_direction={d_dir: base_shear_by_direction[d_dir]},
                acceleration_factors={d_dir: float(sf_by_dir[d_dir])},
                r_by_direction={d_dir: r_by_dir[d_dir]} if (is_design_level and d_dir in r_by_dir) else {},
                modes=modes, drift_check=drift_status, displacement_basis=RSA_DISPLACEMENT_BASIS,
            )
    else:
        _store_rsa_summary(
            project, analysis_case_id, None,
            spectrum=spec_mode, design_level=is_design_level, spectrum_scale=eff_spectrum_scale,
            importance_factor=importance_factor if is_design_level else None, combination=eff_combination,
            mass_source_desc=mass_source_desc, elf_scaling=elf_scaling, story_results=story_results,
            base_shear_by_direction=base_shear_by_direction,
            acceleration_factors={d: float(sf_by_dir[d]) for d in dirs_to_run},
            r_by_direction=dict(r_by_dir) if is_design_level else {}, modes=modes,
            drift_check=drift_status,
            displacement_basis=RSA_DISPLACEMENT_BASIS,
        )

    out_data = {
        "analysis_case_id": analysis_case_id,
        "solver_used": resolved_solver,
        "spectrum": spec_mode,
        "design_level": is_design_level,
        "spectrum_scale": eff_spectrum_scale,
        **({"unit_conversion": record_units.gravity_acceleration} if resolved_gm_by_dir else {}),
        "acceleration_scale_factor": {d: float(sf_by_dir[d]) for d in dirs_to_run},
        "direction": eff_direction,
        "combination_method": eff_combination,
        "damping_ratio": effective_damping,
        "mass_source": mass_source_desc,
        "eccentricity_ratio": eff_ecc,
        "diaphragm_ax": eff_diaph_ax,
        "combined_base_shear": combined_base_shear,
        "base_shear_by_direction": base_shear_by_direction,
        "elf_scaling": elf_scaling,
        "seismic_analysis": seismic_analysis_summary,
        "stiffness_basis": rsa_stiffness_basis,
        "shear_deformation": shear_use,
        "displacement_basis": RSA_DISPLACEMENT_BASIS,
        "story_results": story_results,
        "fundamental_period": float(periods[0]) if len(periods) > 0 else 0.0,
        "cumulative_mass_participation": float(np.sum(mmpr)),
        "peak_lateral_displacement": max_lateral_disp,
        "max_axial_envelope": max_structure_axial,
        "max_shear_envelope": max_structure_shear,
        "max_moment_envelope": max_structure_moment,
        "n_element_results": len(element_results),
        "flexibility_solves": flexibility_solves,
        "static_analysis_run_first": static_analysis_run_first,
        "defaults_applied": static_defaults + [d.model_dump() for d in applied_defaults],
        "generated_loads": generated,
    }
    if is_design_level:
        if r_by_dir:
            out_data["r_factor_by_direction"] = dict(r_by_dir)
        if importance_factor is not None:
            out_data["importance_factor"] = float(importance_factor)
    if stored_run is not None:
        out_data["stored_case_id"] = str(stored_run["primary"].id)
        if stored_run["paired"] is not None:
            out_data["paired_case_id"] = str(stored_run["paired"].id)
            out_data["stored_case_ids"] = [str(stored_run["primary"].id), str(stored_run["paired"].id)]
    if is_design_spectrum:
        out_data["spectrum_note"] = TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    if rsa_messages:
        out_data["messages"] = rsa_messages
    if warnings:
        out_data["warnings"] = warnings
    if all_frame_checks:
        dcr_checks = [c for c in all_frame_checks if c.dcr is not None]
        worst = max(dcr_checks, key=lambda c: float(c.dcr)) if dcr_checks else None
        out_data["frame_checks"] = {
            "n_checks": len(all_frame_checks),
            "all_passed": all(c.passed for c in all_frame_checks),
            "governing": (
                {"clause": worst.clause, "description": worst.description, "dcr": round(float(worst.dcr), 4)}
                if worst is not None else None
            ),
        }

    return ToolResult.success(
        "run_response_spectrum",
        data=out_data,
        next_suggested_stage="ANALYSIS_COMPLETE",
    )


def _store_rsa_summary(project: Any, analysis_case_id: str, paired_case_id: Optional[str], **values: Any) -> None:
    """Store the run's ``RsaRunSummary`` (``build_rsa_run_summary`` of ``values``) on its result and, for a paired
    run, on the result of the paired case: the record a reopened project shows without a run (studio Phase 3 M3)."""
    summary = build_rsa_run_summary(project, **values)
    for key in (analysis_case_id, paired_case_id):
        if key is not None:
            project.analysis_results[key].rsa_summary = summary


def _rsa_story_response(
    project: Any, structure: Any, rsa_out: Dict[str, Any], combination: str, direction: str
) -> Dict[int, Tuple[float, float, float]]:
    """
    Per story: (largest combined column-line drift, combined mean story drift, combined story shear)
    of one spectral direction. Modal story drifts and modal story shears (from the modal
    equivalent static forces) are combined with the modal combination rule of the analysis.
    When ``rsa_out`` includes ``accidental_torsion``, drifts add ``|u_stat,top - u_stat,bot|`` via
    ``fem3d.rsa_story_drift_envelope``.
    """
    from struct_core import frame_stories, node_elevation

    from .frame_stability import column_ends

    rsa = rsa_out["rsa"]
    modal_u = np.asarray(rsa_out["modal_displacements"], dtype=float)  # (n_red, n_modes)
    comp = 0 if direction == "x" else 1
    model = project.model
    nodes = {n.id: n for n in model.nodes}
    acc = rsa_out.get("accidental_torsion")

    if hasattr(structure, "expand_displacements"):
        full_u = np.asarray(structure.expand_displacements(modal_u), dtype=float)
        omega = np.asarray(rsa_out["omega"], dtype=float)
        full_f = np.asarray(structure.M @ full_u, dtype=float) * (omega[None, :] ** 2)

        def modal_u_comp(nid: Any) -> np.ndarray:
            node = structure.nodes.get(nid)
            if node is None:
                node = structure.nodes[str(nid)]
            return full_u[int(node.dofs[comp]), :]

        def modal_f_comp(nid: Any) -> np.ndarray:
            node = structure.nodes.get(nid)
            if node is None:
                node = structure.nodes[str(nid)]
            return full_f[int(node.dofs[comp]), :]
    else:
        modal_f = np.asarray(rsa.modal_equivalent_forces(), dtype=float)
        free_index = {int(g): k for k, g in enumerate(structure.free_dofs)}

        def _from_free(values: np.ndarray, nid: Any) -> np.ndarray:
            node = structure.nodes.get(nid)
            if node is None:
                node = structure.nodes[str(nid)]
            k = free_index.get(int(node.dofs[comp]))
            return np.zeros(values.shape[1]) if k is None else values[k, :]

        def modal_u_comp(nid: Any) -> np.ndarray:
            return _from_free(modal_u, nid)

        def modal_f_comp(nid: Any) -> np.ndarray:
            return _from_free(modal_f, nid)

    rsa_drift_fn = None
    u_stat = None
    if acc is not None:
        from fem3d import rsa_story_drift_envelope

        rsa_drift_fn = rsa_story_drift_envelope
        u_stat = np.asarray(acc["static"]["displacements"], dtype=float)

    out: Dict[int, Tuple[float, float, float]] = {}
    for story in frame_stories(model):
        col_ends = [column_ends(model, eid) for eid in story.column_ids]
        line_drifts = [modal_u_comp(top) - modal_u_comp(bottom) for bottom, top in col_ends]
        if rsa_drift_fn is not None:
            combined = [float(rsa_drift_fn(structure, rsa_out, top, bottom, direction)) for bottom, top in col_ends]
            stat_lines = []
            for bottom, top in col_ends:
                top_nd = structure.nodes[top if top in structure.nodes else str(top)]
                bot_nd = structure.nodes[bottom if bottom in structure.nodes else str(bottom)]
                stat_lines.append(float(u_stat[int(top_nd.dofs[comp])] - u_stat[int(bot_nd.dofs[comp])]))
            stat_mean = abs(float(np.mean(stat_lines)))
        else:
            combined = [float(rsa.combine_modal_responses(d, method=combination)) for d in line_drifts]
            stat_mean = 0.0
        mean_modal = np.mean(line_drifts, axis=0)
        cut = 0.5 * (story.bottom + story.top)
        shear_modal = np.zeros(modal_u.shape[1])
        for nid, node in nodes.items():
            if node_elevation(model, node) >= cut - 1e-9:
                shear_modal += modal_f_comp(nid)
        out[story.index] = (
            max(combined),
            float(rsa.combine_modal_responses(mean_modal, method=combination)) + stat_mean,
            float(rsa.combine_modal_responses(shear_modal, method=combination)),
        )
    return out


def _rsa_drift_checks(
    project: Any,
    story_response: Dict[str, Dict[int, Tuple[float, float, float]]],
    gravity_results: Dict[str, AnalysisResult],
    drift_factors: Dict[str, float],
    *,
    defaults_applied: List[Any],
) -> tuple:
    """
    ASCE 7-22 drift (§12.12.1) and stability (§12.8.7) checks from the modal story response, reading R, I_e,
    and C_d from Project.seismic_criteria per direction (``drift_and_stability_checks``).

    ``drift_factors`` are the §12.9.1.4.2 factors C_s W/V_t of ``_elf_base_shear_scaling`` (1.0 where it does not
    apply or did not run). The largest and the mean story drift are multiplied by them. The story shear of θ is
    multiplied by the same factor: θ uses the story stiffness V_x/Δ_xe of one response (Eq. 12.8-18), which the
    scaling does not change. ``rows`` receives the structured values of each check.
    """
    from .analysis import _dead_and_live_ids
    from .frame_stability import drift_and_stability_checks, gravity_story_load

    drifts, shears = {}, {}
    for direction, stories in story_response.items():
        factor = float(drift_factors.get(direction, 1.0))
        for s_idx, (drift_max, drift_mean, shear) in stories.items():
            drifts[(s_idx, direction)] = (drift_max * factor, drift_mean * factor)
            shears[(s_idx, direction)] = shear * factor
    dead_ids, live_ids = _dead_and_live_ids(project.model)
    px = gravity_story_load(project, gravity_results, dead_ids, live_ids)
    return drift_and_stability_checks(project, drifts, shears, px, defaults_applied, procedure="rsa")


def _rsa_story_results(
    project: Any,
    story_response: Dict[str, Dict[int, Tuple[float, float, float]]],
    elf_scaling: Dict[str, Any],
    drift_rows: Dict[Tuple[int, str], Dict[str, Any]],
    modes: List[Any],
) -> Dict[str, Any]:
    """Story results of each horizontal direction for a story table (studio Phase 3 M3).

    Per story (``frame_stories``, bottom to top): the story shear V_x, the combined modal shear across the story
    times the §12.9.1.4.1 factor; the story force F_x = V_x - V_(x+1), so the forces sum to the base shear; the
    largest elastic column-line drift times the §12.9.1.4.2 factor; and, where the drift checks ran, their values
    (``drift_and_stability_checks``): the design drift C_d δ/I_e (with 1/(1 - θ) where 0.10 < θ), the drift ratio,
    the §12.12.1 allowable drift, pass/fail, and θ (§12.8.7). Also the cumulative modal mass participation of the
    direction (``modal_participation``) and its ASCE 7-22 §12.9.1.1 check.
    """
    from struct_core import frame_stories

    if not story_response:
        return {}
    stories = {st.index: st for st in frame_stories(project.model)}
    participation = modal_participation(project, modes)
    force_factors = elf_scaling.get("factors", {})
    drift_factors = elf_scaling.get("drift_factors", {})
    out: Dict[str, Any] = {}
    for direction, response in story_response.items():
        f_force = float(force_factors.get(direction, 1.0))
        f_drift = float(drift_factors.get(direction, 1.0))
        order = sorted(response)
        shear = {i: response[i][2] * f_force for i in order}
        rows: List[Dict[str, Any]] = []
        for pos, i in enumerate(order):
            above = shear[order[pos + 1]] if pos + 1 < len(order) else 0.0
            st = stories[i]
            check = drift_rows.get((i, direction), {})
            rows.append({
                "story": i + 1,
                "bottom_elevation": float(st.bottom),
                "elevation": float(st.top),
                "height": float(st.height),
                "story_force": shear[i] - above,
                "story_shear": shear[i],
                "elastic_drift": response[i][0] * f_drift,
                "design_drift": check.get("design_drift"),
                "drift_ratio": check.get("drift_ratio"),
                "allowable_drift": check.get("allowable_drift"),
                "allowable_drift_ratio": check.get("allowable_drift_ratio"),
                "drift_passed": check.get("drift_passed"),
                "stability_coefficient": check.get("stability_coefficient"),
                "stability_coefficient_max": check.get("stability_coefficient_max"),
                "stability_passed": check.get("stability_passed"),
            })
        entry: Dict[str, Any] = {
            "force_scale_factor": f_force,
            "drift_scale_factor": f_drift,
            "drift_checks": bool(drift_rows) and all((i, direction) in drift_rows for i in order),
            "stories": rows,
        }
        key = f"mass_participation_{direction}"
        if key in participation:
            entry["modal_participation"] = {
                "mass_participation": participation[key],
                "cumulative_mass_participation": participation[f"cumulative_{key}"],
                "asce7_12_9_1_1": participation["asce7_12_9_1_1"]["directions"].get(direction.upper()),
            }
        out[direction] = entry
    return out


def inspect_dynamic_results(project: Any, analysis_case_id: str) -> ToolResult:
    """Return a structured summary of dynamic time-history results."""
    if project is None or not getattr(project, "analysis_results", None):
        return ToolResult.failure(
            "inspect_dynamic_results",
            AgentError(
                error_type="missing_result",
                message="No analysis results attached to the project.",
                possible_causes=["run_time_history was never called"],
            ),
        )

    result = project.analysis_results.get(analysis_case_id)
    if result is None:
        return ToolResult.failure(
            "inspect_dynamic_results",
            AgentError(
                error_type="unknown_case",
                message=f"Analysis case {analysis_case_id!r} not found.",
                possible_causes=[f"Available cases: {list(project.analysis_results.keys())}"],
            ),
        )

    th = getattr(result, "time_history_result", None)
    summary: Dict[str, Any] = {
        "analysis_case_id": analysis_case_id,
        "has_time_history": th is not None,
    }
    if th is not None:
        summary["dt"] = float(th.dt)
        summary["n_recorded_steps"] = len(th.time_steps)
        if th.time_steps:
            summary["duration"] = float(th.time_steps[-1].time)

    if getattr(result, "modal_result", None) and getattr(result.modal_result, "modes", None):
        summary["fundamental_period"] = float(result.modal_result.modes[0].period)
        summary["periods"] = [float(m.period) for m in result.modal_result.modes]
        summary.update(modal_participation(project, result.modal_result.modes))

    # Peak displacements
    peak_ux = {nid: float(getattr(nr.displacement, "ux", 0.0)) for nid, nr in result.node_results.items()}
    peak_uy = {nid: float(getattr(nr.displacement, "uy", 0.0)) for nid, nr in result.node_results.items()}
    summary["max_displacement_x"] = max(peak_ux.values(), default=0.0)
    summary["max_displacement_y"] = max(peak_uy.values(), default=0.0)

    # Element force envelopes
    elements_summary = {}
    for eid, er in result.element_results.items():
        elements_summary[str(eid)] = {
            "max_axial": float(getattr(er, "max_axial", 0.0) or 0.0),
            "max_shear": float(getattr(er, "max_shear", 0.0) or 0.0),
            "max_moment": float(getattr(er, "max_moment", 0.0) or 0.0),
        }
    summary["elements"] = elements_summary

    return ToolResult.success("inspect_dynamic_results", data=summary)
