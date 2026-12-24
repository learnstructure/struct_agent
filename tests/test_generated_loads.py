"""
Generated loads follow the model at analysis time (decision D9; ROADMAP §2, C2 and C3).

Every static analysis, response spectrum analysis, CSI verification, and export recomputes the member self-weight
loads and the ELF story forces of each centered ``apply_seismic_loads`` pattern from its stored inputs
(``ElfRecord.inputs``), the current model, and the current ``Project.seismic_criteria``.

Hand values (ASCE 7-22; concrete 150 pcf = 23.5631 kN/m³, the default of ``create_frame_model``):

- One-bay, one-story portal: bay 5.0 m, story 3.5 m, beam 0.30 × 0.50 m, columns 0.40 × 0.40 m, no gravity
  patterns. The automatic §12.7.2 source holds the element mass only; the base keeps the lower column halves, so
  W = γ (A_beam L + 2 A_col h/2) = 23.5631 × (0.15 × 5.0 + 0.16 × 3.5) = 23.5631 × 1.31 = 30.868 kN.
  Columns 0.60 × 0.60 m: W = 23.5631 × (0.75 + 0.36 × 3.5) = 23.5631 × 2.01 = 47.362 kN.
  S_DS = 1.0, S_D1 = 0.6, R = 8, I_e = 1.0: T_a = 0.016 × (3.5/0.3048)^0.9 = 0.144 s (Eq. 12.8-8, Table 12.8-2,
  concrete moment frame, h_n in ft), C_s = S_DS / (R / I_e) = 0.125 (Eq. 12.8-2), not above S_D1 / (T R / I_e) = 0.52 (Eq. 12.8-3) and not
  below 0.044 S_DS I_e = 0.044 (Eq. 12.8-5). V = C_s W = 3.8585 kN, then 5.9202 kN; with one story, F_1 = V.
- Four stories of 3.5 m (h_n = 14 m): T_a = 0.016 × (14/0.3048)^0.9 = 0.501212 s; C_u = 1.4 (Table 12.8-1,
  S_D1 = 0.6 ≥ 0.4); C_u T_a = 0.701697 s (§12.8.2). A stated T = 1.0 s gives T = 0.701697 s and
  C_s = 0.6 / (0.701697 × 8) = 0.106884; a stated T = 0.65 s is used as given, C_s = 0.6 / (0.65 × 8) = 0.1154; T_a gives
  C_s = 0.125 (T < T_s = S_D1 / S_DS = 0.6 s).
"""

from __future__ import annotations

import re

import pytest
from struct_core import ElfRecord, LoadPattern, ModalAnalysis, PointLoad, ProgramElfValues, Project

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.loads import (
    apply_gravity_loads,
    apply_seismic_loads,
    apply_wind_loads,
    define_mass_source,
    generate_load_combinations,
)
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.model_state import is_current
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from rsa_helpers import run_design_rsa

GAMMA = 0.150 * 157.087464  # kN/m3 (150 pcf)
CRITERIA = dict(sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.0)


def _portal(col: float = 0.40) -> Project:
    proj = create_frame_model(fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.5, dimension="2d",
                              col_b=col, col_h=col, beam_b=0.30, beam_h=0.50).data["project"]
    assert set_seismic_criteria(proj, **CRITERIA).ok
    return proj


def _case(proj: Project, cid: str) -> LoadPattern:
    return next(lc for lc in proj.model.load_patterns if lc.id == cid)


def _fx(proj: Project, cid: str) -> float:
    return sum(pl.fx for pl in _case(proj, cid).point_loads)


def _3d_frame(*, slab: bool, num_stories: int = 2) -> Project:
    res = create_frame_model(fc=30000.0, bays_x=2, bays_y=1, bay_width_x=5.0, bay_width_y=4.0, num_stories=num_stories,
                             story_height=3.5, dimension="3d", **({"slab_type": "concrete_slab"} if slab else {}))
    assert res.ok, res.error
    proj = res.data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    return proj


# 1 -------------------------------------------------------------------------------------------------------------------
def test_resize_changes_w_v_and_the_story_force_at_the_next_analysis_by_hand():
    proj = _portal()
    gen = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x")
    assert gen.ok, gen.error
    assert gen.data["seismic_weight"]["x"] == pytest.approx(GAMMA * 1.31, abs=0.01)  # 30.868 kN
    assert gen.data["seismic_base_shear"]["x"] == pytest.approx(0.125 * GAMMA * 1.31, abs=0.002)  # 3.8585 kN
    first = run_analysis(proj, pattern_id="EQ_X")  # stores the V the next run reports as the previous V (D27 S3b)
    assert first.ok and first.data["generated_loads"]["elf"]["EQ_X"]["previous_base_shear"] is None

    assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    assert _fx(proj, "EQ_X") == pytest.approx(0.125 * GAMMA * 1.31, abs=0.002)  # unchanged until the analysis

    run = run_analysis(proj, pattern_id="EQ_X")
    assert run.ok, run.error
    elf = run.data["generated_loads"]["elf"]["EQ_X"]
    assert elf["seismic_weight"] == pytest.approx(GAMMA * 2.01, abs=0.01)  # 47.362 kN
    assert elf["cs"] == pytest.approx(0.125)
    assert elf["base_shear"] == pytest.approx(0.125 * GAMMA * 2.01, abs=0.002)  # 5.9202 kN
    assert elf["previous_base_shear"] == pytest.approx(0.125 * GAMMA * 1.31, abs=0.002)
    assert elf["changed"] is True
    assert _fx(proj, "EQ_X") == pytest.approx(0.125 * GAMMA * 2.01, abs=0.002)  # F_1 = V (one story)
    # D27 S3b: what the run computed is on the pattern's result; the pattern keeps its definition only
    summary = proj.analysis_results["EQ_X"].elf_summary
    assert summary.seismic_weight == pytest.approx(GAMMA * 2.01, abs=0.01) and summary.cs == pytest.approx(0.125)
    assert (summary.elf_pattern_id, summary.direction, summary.period_source) == ("EQ_X", "x", "approximate")
    assert _case(proj, "EQ_X").elf_record.inputs is not None
    # The analysis solved the new forces: the base reaction balances V
    reaction = sum(r.fx for r in proj.analysis_results["EQ_X"].node_reactions)
    assert reaction == pytest.approx(-0.125 * GAMMA * 2.01, abs=0.002)


# 2 -------------------------------------------------------------------------------------------------------------------
def test_separate_x_and_y_calls_with_different_inputs_both_follow_a_resize():
    proj = _3d_frame(slab=False)
    gen_x = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform", seismic_case_id="EX")
    gen_y = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="y", distribution="face", seismic_case_id="EY")
    assert gen_x.ok and gen_y.ok
    before = {"EX": gen_x.data["seismic_base_shear"]["x"], "EY": gen_y.data["seismic_base_shear"]["y"]}
    assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    run = run_analysis(proj)
    assert run.ok, run.error
    elf = run.data["generated_loads"]["elf"]
    assert sorted(elf) == ["EX", "EY"]
    for cid in ("EX", "EY"):
        assert elf[cid]["changed"] is True and elf[cid]["base_shear"] > before[cid]
    assert (_case(proj, "EX").elf_record.inputs.distribution, _case(proj, "EY").elf_record.inputs.distribution) == (
        "uniform", "face")
    # Same as a model built with the new columns from the start
    ref = _3d_frame(slab=False)
    assert modify_project(ref, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    v_x = apply_seismic_loads(ref, mass_source_id="MS_ASCE7", direction="x", distribution="uniform").data["seismic_base_shear"]["x"]
    v_y = apply_seismic_loads(ref, mass_source_id="MS_ASCE7", direction="y", distribution="face").data["seismic_base_shear"]["y"]
    assert elf["EX"]["base_shear"] == pytest.approx(v_x) and elf["EY"]["base_shear"] == pytest.approx(v_y)


# 3 -------------------------------------------------------------------------------------------------------------------
def test_a_mass_source_by_id_follows_its_redefinition_and_its_removal_refuses_by_hand():
    proj = _portal()
    top = [n.id for n in proj.model.nodes if n.y > 3.4]
    # 10 kN of superimposed dead load at each of the two roof joints
    proj.model.load_patterns.append(LoadPattern(id="SDL", load_type="super_dead",
                                          point_loads=[PointLoad(node_id=n, fy=-10.0) for n in top]))
    ms = define_mass_source(proj, name="MS1", factors={"SDL": 1.0})
    assert ms.ok, ms.error
    ms_id = ms.data["mass_source_id"]
    gen = apply_seismic_loads(proj, direction="x", mass_source_id=ms_id)
    assert gen.ok, gen.error
    # W = 30.868 (members) + 1.0 x 20 kN = 50.868 kN; V = 0.125 W = 6.3585 kN
    assert gen.data["seismic_weight"]["x"] == pytest.approx(GAMMA * 1.31 + 20.0, abs=0.01)
    assert gen.data["mass_source"] == ms_id

    assert define_mass_source(proj, name="MS1", factors={"SDL": 0.5}).ok  # redefined under the same ID
    run = run_analysis(proj, pattern_id="EQ_X")
    assert run.ok, run.error
    elf = run.data["generated_loads"]["elf"]["EQ_X"]
    # W = 30.868 + 0.5 x 20 kN = 40.868 kN; V = 5.1085 kN
    assert elf["seismic_weight"] == pytest.approx(GAMMA * 1.31 + 10.0, abs=0.01)
    assert elf["base_shear"] == pytest.approx(0.125 * (GAMMA * 1.31 + 10.0), abs=0.002)
    assert elf["mass_source"] == ms_id

    proj.model.mass_sources = []
    proj.model.mass_sources = []
    eq_before = _case(proj, "EQ_X").model_dump()
    refused = run_analysis(proj, pattern_id="EQ_X")
    assert not refused.ok and refused.error.error_type == "generated_loads_refused"
    assert f"uses mass source {ms_id!r}, which the model no longer defines" in refused.error.message
    assert _case(proj, "EQ_X").model_dump() == eq_before and "B" not in proj.analysis_results


# 4 -------------------------------------------------------------------------------------------------------------------
def test_imported_elf_patterns_are_not_recomputed_and_are_listed():
    proj = _portal()
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    top = next(n.id for n in proj.model.nodes if n.y > 3.4)
    proj.model.load_patterns += [
        LoadPattern(id="EQX", load_type="seismic", direction="x", point_loads=[PointLoad(node_id=top, fx=5.0)],
                 auto_load="ASCE 7-22", elf_record=ElfRecord(direction="x", source="ETABS", program_values=ProgramElfValues(base_shear=5.0))),
        LoadPattern(id="EQX_ECC", load_type="seismic", direction="x", point_loads=[PointLoad(node_id=top, fx=5.0)],
                 elf_record=ElfRecord(direction="x", source="ETABS", base_case_id="EQX")),
    ]
    imported = {cid: _case(proj, cid).model_dump() for cid in ("EQX", "EQX_ECC")}
    assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    run = run_analysis(proj)
    assert run.ok, run.error
    report = run.data["generated_loads"]
    assert sorted(report["elf"]) == ["EQ_X"] and report["elf"]["EQ_X"]["changed"] is True
    assert {cid: _case(proj, cid).model_dump() for cid in ("EQX", "EQX_ECC")} == imported
    for cid in ("EQX", "EQX_ECC"):
        assert report["not_recomputed"][cid].startswith("Imported from ETABS")


def test_imported_e2k_eccentric_elf_not_recomputed_and_keeps_final_base_case_id(tmp_path):
    from struct_link import EtabsFileReader, EtabsFileWriter
    from struct_agent.tools.diaphragms import define_rigid_diaphragms
    from struct_agent.tools.generated_loads import recompute_generated_loads

    proj = create_frame_model(fc=30000.0, bays_x=2, bays_y=1, bay_width_x=5.0, bay_width_y=4.0, num_stories=1,
                              story_height=3.5, dimension="3d").data["project"]
    assert define_rigid_diaphragms(proj, "all").ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True).ok
    proj.model.analysis_cases.append(ModalAnalysis(id="MODAL", num_modes=3, mass_source_id="MS1"))
    proj.model.load_patterns.append(LoadPattern(id="Dead", load_type="dead", self_weight_multiplier=1.0))
    path = tmp_path / "ecc.e2k"
    EtabsFileWriter().write_model(proj, path)
    top_story = proj.model.stories[-1].name
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        "$ LOAD PATTERNS\n",
        "$ LOAD PATTERNS\n"
        '  LOADPATTERN "EQX"  TYPE  "Seismic"  SELFWEIGHT  0\n'
        f'  SEISMIC "EQX"  "ASCE 7-22"  DIR "X X+ECC X-ECC"  ECC 0.05  PERIODTYPE "APPROXIMATE"  CTTYPE 1  '
        f'TOPSTORY "{top_story}"  BOTTOMSTORY "Base"  METHODTYPE "2"  SITECLASS "D"  Sds 1  Sd1 0.4  TL 8  '
        f'S1 0.35  R 8  I 1  OMEGA 3  CD 5.5\n',
        1,
    )
    text = text.replace(
        "$ LOAD CASES\n",
        "$ LOAD CASES\n"
        '  LOADCASE "EQX"  TYPE  "Linear Static"  INITCOND  "PRESET"  \n'
        '  LOADCASE "EQX"  LOADPAT  "EQX"  SF  1 \n',
        1,
    )
    path.write_text(text, encoding="utf-8")
    imported_proj = EtabsFileReader().read_project(path)
    assert "__struct_link_auto_" not in imported_proj.model_dump_json()
    assert _case(imported_proj, "EQX").elf_record.base_case_id is None
    assert _case(imported_proj, "EQX_ECC_POSY").elf_record.base_case_id == "EQX"
    assert _case(imported_proj, "EQX_ECC_NEGY").elf_record.base_case_id == "EQX"

    snapshot = {cid: _case(imported_proj, cid).model_dump() for cid in ("EQX", "EQX_ECC_POSY", "EQX_ECC_NEGY")}
    report = recompute_generated_loads(imported_proj)
    assert report["elf"] == {}
    assert {cid: _case(imported_proj, cid).model_dump() for cid in snapshot} == snapshot
    for cid in snapshot:
        assert report["not_recomputed"][cid].startswith("Imported from ETABS")


# 5 -------------------------------------------------------------------------------------------------------------------
def test_an_unchanged_model_keeps_results_current_and_adds_no_default_twice():
    from struct_agent import defaults

    proj = _3d_frame(slab=True)
    for _ in range(2):
        assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both").ok  # the 5% eccentricity default each time
    assert generate_load_combinations(proj).ok
    first = run_analysis(proj)
    assert first.ok, first.error
    second = run_analysis(proj)
    assert second.ok, second.error
    assert is_current(proj, proj.analysis_results["Dead"])
    assert not any(entry["changed"] for entry in second.data["generated_loads"]["elf"].values())
    assert second.data["generated_loads"]["self_weight"]["changed"] == []
    names = [d.name for d in proj.defaults_applied]
    assert names.count(defaults.ECCENTRICITY_RATIO.name) == 1


# 6 -------------------------------------------------------------------------------------------------------------------
def test_a_wind_call_leaves_the_seismic_patterns_untouched():
    from struct_agent.llm.schemas import get_tool_schemas

    proj = _3d_frame(slab=False)
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both").ok
    seismic = {lc.id: lc.model_dump() for lc in proj.model.load_patterns if lc.load_type == "seismic"}
    assert set_seismic_criteria(proj, sds=0.6).ok  # a wind call regenerated ELF against these criteria before C2
    wind = apply_wind_loads(proj, wind_speed=40.0, tributary_width=4.0)
    assert wind.ok, wind.error
    assert {lc.id: lc.model_dump() for lc in proj.model.load_patterns if lc.load_type == "seismic"} == seismic
    props = {t["function"]["name"]: set(t["function"]["parameters"]["properties"]) for t in get_tool_schemas()}
    assert not props["apply_wind_loads"] & {"eccentricity_ratio", "seismic_case_id", "mass_source_id"}
    assert not props["apply_seismic_loads"] & {"wind_speed", "tributary_width", "wind_case_id"}


# 7 -------------------------------------------------------------------------------------------------------------------
def test_stated_period_is_limited_to_cu_ta_by_hand_and_the_modal_period_follows_the_model():
    proj = create_frame_model(fc=27580.0, num_bays=1, bay_width=5.0, num_stories=4, story_height=3.5,
                              dimension="2d").data["project"]
    assert set_seismic_criteria(proj, **CRITERIA).ok

    ta = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x")
    t_a = 0.016 * (14.0 / 0.3048) ** 0.9  # 0.501212 s; the tool data shows six digits
    assert ta.data["period"]["x"]["period_used"] == pytest.approx(t_a, rel=5e-6)
    assert ta.data["elf_summaries"]["EQ_X"]["cs"] == pytest.approx(0.125)

    capped = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", custom_period=1.0)
    period = capped.data["period"]["x"]
    assert (period["cu"], period["cu_ta"], period["period_used"]) == (
        1.4, pytest.approx(1.4 * t_a, rel=5e-6), pytest.approx(1.4 * t_a, rel=5e-6))
    assert period["limited_to_cu_ta"] is True
    assert capped.data["elf_summaries"]["EQ_X"]["cs"] == pytest.approx(0.6 / (1.4 * t_a * 8), rel=5e-6)  # 0.106884
    assert any("exceeds C_u T_a = 1.4 × 0.501212 = 0.701697 s" in m for m in capped.data["messages"])

    below = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", custom_period=0.65)
    assert below.data["period"]["x"]["period_used"] == pytest.approx(0.65)
    assert below.data["period"]["x"]["limited_to_cu_ta"] is False
    assert below.data["elf_summaries"]["EQ_X"]["cs"] == pytest.approx(0.6 / (0.65 * 8), rel=5e-6)  # 0.115385

    both = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", custom_period=0.65, period_modal_case_id="MODAL")
    assert not both.ok and "not both" in both.error.message

    # The modal case is run first; T_mode is the period of the mode with the largest X participation, then limited
    proj.model.analysis_cases.append(ModalAnalysis(mass_source_id="MS_ASCE7", id="MODAL", num_modes=3))

    def modal_reference(project):
        assert run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="REF", analysis_type="modal", num_modes=3).ok
        modes = project.analysis_results["REF"].modal_result.modes
        return max(modes, key=lambda m: m.mass_participation_x).period

    t_ref = modal_reference(proj)
    modal = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", period_modal_case_id="MODAL")
    assert modal.ok, modal.error
    assert modal.data["period"]["x"]["source"] == "modal"
    assert modal.data["period"]["x"]["period_input"] == pytest.approx(t_ref, rel=5e-6)
    assert modal.data["period"]["x"]["period_used"] == pytest.approx(min(t_ref, 1.4 * t_a), rel=5e-6)

    assert modify_project(proj, sections=[{"id": "COL", "b": 0.70, "h": 0.70}]).ok
    run = run_analysis(proj, pattern_id="EQ_X")
    assert run.ok, run.error
    t_new = modal_reference(proj)
    assert t_new < t_ref  # stiffer columns
    assert run.data["generated_loads"]["elf"]["EQ_X"]["period"]["period_input"] == pytest.approx(t_new, rel=5e-6)


# 8 -------------------------------------------------------------------------------------------------------------------
def test_diaphragm_changes_that_the_eccentric_patterns_do_not_fit_are_refused():
    proj = _3d_frame(slab=True)
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both").ok
    eccentric = [lc.id for lc in proj.model.load_patterns if lc.elf_record and lc.elf_record.base_case_id]
    assert sorted(eccentric) == ["EQ_X_ECC_NEGY", "EQ_X_ECC_POSY", "EQ_Y_ECC_NEGX", "EQ_Y_ECC_POSX"]
    assert all(_case(proj, cid).elf_record.inputs is None for cid in eccentric)
    all_ids = sorted(d.id for d in proj.model.diaphragms)
    assert len(all_ids) == 2 and _case(proj, "EQ_X_ECC_POSY").ax_by_diaphragm.keys() == set(all_ids)

    removed = all_ids[-1]
    proj.model.diaphragms = [d for d in proj.model.diaphragms if d.id != removed]
    before = [lc.model_dump() for lc in proj.model.load_patterns]
    refused = run_analysis(proj)  # A_x of each diaphragm is part of the definition of an eccentric pattern (§12.8.4.3)
    assert not refused.ok and refused.error.error_type == "generated_loads_refused"
    assert "'EQ_X_ECC_POSY'" in refused.error.message and f"diaphragm(s) {removed}," in refused.error.message
    assert [lc.model_dump() for lc in proj.model.load_patterns] == before
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both").ok  # generated again: they fit
    assert run_analysis(proj).ok
    assert all(set(_case(proj, cid).ax_by_diaphragm) == set(all_ids[:-1]) for cid in eccentric)

    proj.model.diaphragms = []
    refused = run_analysis(proj)
    assert not refused.ok and "need a horizontal rigid diaphragm (ASCE 7-22 §12.8.4.2)" in refused.error.message

    from struct_agent.tools.diaphragms import define_rigid_diaphragms

    plain = _3d_frame(slab=False)
    assert apply_seismic_loads(plain, mass_source_id="MS_ASCE7", direction="both").ok  # no rigid diaphragm: no accidental torsion
    assert define_rigid_diaphragms(plain, "all").ok
    refused = run_analysis(plain)
    assert not refused.ok and "accidental torsion is required (ASCE 7-22 §12.8.4.2)" in refused.error.message
    declined = _3d_frame(slab=True)
    assert apply_seismic_loads(declined, mass_source_id="MS_ASCE7", direction="both", eccentricity_ratio=0.0).ok  # the engineer's 0.0
    assert run_analysis(declined).ok


def test_a_run_keeps_a_x_above_1_and_rewrites_no_definition():
    """§12.8.4.3: M_ta at a level is A_x times F_x (0.05 B). A_x = 1.6 at D1 and 2.25 at D2, stated on the pattern: the
    torsional moments of a run are F_x (0.05 x 4 m) A_x, also after a resize, and the definition stays as stated."""
    proj = _3d_frame(slab=True)
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    ax = {"D1": 1.6, "D2": 2.25}
    ecc = _case(proj, "EQ_X_ECC_POSY")
    assert ecc.ax_by_diaphragm == {"D1": 1.0, "D2": 1.0}
    ecc.ax_by_diaphragm = dict(ax)
    definition = {"element_loads", "point_loads"}
    stated = {lc.id: lc.model_dump(exclude=definition) for lc in proj.model.load_patterns}
    level = {n.id: round(n.z / 3.5) for n in proj.model.nodes}

    def by_level(pattern_id, component):
        out = {1: 0.0, 2: 0.0}
        for pl in _case(proj, pattern_id).point_loads:
            out[level[pl.node_id]] += getattr(pl, component)
        return out

    for column in (None, 0.60):
        if column is not None:
            assert modify_project(proj, sections=[{"id": "COL", "b": column, "h": column}]).ok
        assert run_analysis(proj).ok
        force, torsion = by_level("EQ_X", "fx"), by_level("EQ_X_ECC_POSY", "mz")
        for i, a_x in ((1, 1.6), (2, 2.25)):
            assert abs(torsion[i]) == pytest.approx(force[i] * 0.05 * 4.0 * a_x, rel=1e-12)
        assert by_level("EQ_X_ECC_POSY", "fx") == pytest.approx(force, rel=1e-12)
        assert abs(by_level("EQ_X_ECC_NEGY", "mz")[2]) == pytest.approx(force[2] * 0.05 * 4.0, rel=1e-12)
        assert {lc.id: lc.model_dump(exclude=definition) for lc in proj.model.load_patterns} == stated


# 9 -------------------------------------------------------------------------------------------------------------------
def test_the_elf_inputs_survive_a_response_spectrum_run():
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = _portal()
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    rsa = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA", direction="x")
    assert rsa.ok, rsa.error
    assert _case(proj, "EQ_X").elf_record.inputs is not None
    assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    run = run_analysis(proj, pattern_id="EQ_X")
    assert run.ok, run.error
    assert _fx(proj, "EQ_X") == pytest.approx(0.125 * GAMMA * 2.01, abs=0.002)


# 10 ------------------------------------------------------------------------------------------------------------------
def test_unit_conversion_keeps_the_elf_inputs_and_the_base_shear():
    from struct_agent.tools.model import set_project_units

    proj = _portal()
    gen = apply_seismic_loads(proj, direction="x", flat_roof_snow_pressure=2.5)  # 2.5 kPa
    assert gen.ok, gen.error
    v_kn = gen.data["seismic_base_shear"]["x"]
    assert set_project_units(proj, "kip, ft").ok
    assert _case(proj, "EQ_X").elf_record.inputs.flat_roof_snow_pressure == pytest.approx(2.5 / 47.880259, rel=1e-6)
    run = run_analysis(proj, pattern_id="EQ_X")
    assert run.ok, run.error
    assert run.data["generated_loads"]["elf"]["EQ_X"]["base_shear"] == pytest.approx(v_kn / 4.4482216, rel=2e-3)


# 12 ------------------------------------------------------------------------------------------------------------------
def test_an_export_writes_the_recomputed_story_forces(tmp_path):
    from struct_agent.tools.link import export_to_sap2000

    proj = _portal()
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    res = export_to_sap2000(proj, output_path=tmp_path / "portal.s2k")
    assert res.ok, res.error
    assert res.data["generated_loads"]["elf"]["EQ_X"]["changed"] is True
    text = (tmp_path / "portal.s2k").read_text(encoding="utf-8", errors="replace")
    f1 = [float(m.group(1)) for line in text.splitlines() if re.search(r"LoadPat=\"?EQ_X\"?\s", line)
          for m in [re.search(r"F1=([-0-9.eE+]+)", line)] if m]
    assert f1 and sum(f1) == pytest.approx(0.125 * GAMMA * 2.01, abs=0.002)  # V = 5.9202 kN
