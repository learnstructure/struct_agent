"""Core step C15a, decision D17 of struct_gui/IMPLEMENTATION_PLAN.md: the seismic mass source is defined while
modeling and is visible; nothing is built at run time.

- The gravity generator puts the superimposed dead load in its own pattern ``Superimposed Dead`` (load type
  super_dead, ``defaults.SUPER_DEAD_CASE_ID``), reported as a default; ``Dead`` keeps the member self-weight.
- ``MS_ASCE7`` (``MassSource.generated_by``) is the active source from model creation and follows the load patterns
  (ASCE 7-22 §12.7.2 by load type); a dead pattern with the self-weight alone is not listed (its mass is the element
  mass, CSI Analysis Reference Manual §17.21.1). An edit by the engineer, or another active source, ends that.
- A run without an active source is refused; a project saved before D17 gets ``MS_ASCE7`` on open.
- The numbers do not change: the M6 chain frame (struct_gui/tests/test_phase3_chain.py) gives the values recorded with
  the code before C15a (git HEAD of 15 December 2026, run from a ``git archive`` copy).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from struct_core import DistributedLoad, LoadCase, PointLoad, Project

from struct_agent import defaults
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.analysis_cases import define_modal_analysis
from struct_agent.tools.load_patterns import set_load_pattern_types
from struct_agent.tools.loads import (
    apply_gravity_loads,
    apply_seismic_loads,
    define_mass_source,
    generate_load_combinations,
)
from struct_agent.tools.model import create_frame_model, create_model_from_plan_draft, load_project

FIXTURE = Path(__file__).parent / "fixtures" / "project_saved_before_d17.json"
SDL = "Superimposed Dead"


def _frame(**kwargs):
    args = dict(fc=28000.0, dimension="3d", bays_x=1, bay_width_x=6.0, bays_y=1, bay_width_y=5.0, num_stories=2,
                story_height=3.5, units="kN, m")
    args.update(kwargs)
    res = create_frame_model(**args)
    assert res.ok, res.error
    return res


def refresh_generated_mass_source(project):
    """The rebuild the studio runs at each committed step (imported here, so each test reports its own failure on
    code without it)."""
    from struct_agent.tools.mass_sources import refresh_generated_mass_source as refresh

    return refresh(project)


def _factors(project):
    return {f.load_case_id: f.factor for f in project.model.mass_source.factors}


# ── Item 1: the superimposed dead load in its own pattern ─────────────────────────────────────────────────────────

def test_the_superimposed_dead_load_goes_into_its_own_pattern_reported_as_a_default():
    project = _frame().data["project"]
    res = apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5)
    assert res.ok, res.error
    assert defaults.SUPER_DEAD_CASE_ID.value == SDL
    assert (res.data["dead_case_id"], res.data["super_dead_case_id"], res.data["self_weight_case_id"]) == (
        "Dead", SDL, "Dead")
    assert res.data["defaults_applied"] == [defaults.SUPER_DEAD_CASE_ID.record().model_dump()]
    assert any(d.name == "super_dead_case_id" for d in project.defaults_applied)
    cases = {lc.id: lc for lc in project.model.load_cases}
    assert cases[SDL].load_type == "super_dead" and cases["Dead"].load_type == "dead"
    # Dead holds the member self-weight alone; every superimposed dead load is in its own pattern
    assert cases["Dead"].element_loads and all(dl.is_self_weight for dl in cases["Dead"].element_loads)
    assert cases[SDL].element_loads and not any(dl.is_self_weight for dl in cases[SDL].element_loads)
    assert all(dl.generated_by == "gravity" for dl in cases[SDL].element_loads)
    # The floor: 1.5 kPa x 6 m x 5 m x 2 floors = 90 kN; total_dead_load keeps its meaning (self-weight + SDL)
    assert res.data["total_super_dead_load"] == pytest.approx(90.0, rel=1e-9)
    assert res.data["total_dead_load"] > res.data["total_super_dead_load"]


def test_another_target_for_the_superimposed_dead_load_and_the_dead_pattern_itself():
    project = _frame().data["project"]
    res = apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5, super_dead_case_id="SDL")
    assert res.ok and res.data["super_dead_case_id"] == "SDL" and "defaults_applied" not in res.data
    assert not any(d.name == "super_dead_case_id" for d in project.defaults_applied)
    # Naming the dead pattern puts the superimposed dead load with the self-weight; the mass source names it
    mixed = _frame().data["project"]
    res = apply_gravity_loads(mixed, occupancy="office", superimposed_dead=1.5, super_dead_case_id="dead")
    assert res.ok, res.error
    assert res.data["super_dead_case_id"] == "Dead" and SDL not in {lc.id for lc in mixed.model.load_cases}
    assert any("with the member self-weight" in m for m in res.data["messages"])
    assert _factors(mixed) == {"Dead": 1.0, "PartitionWeight": 1.0}
    assert ("Dead carries self-weight and other loads; move the other loads to a super-dead pattern so the mass "
            "source exchanges 1:1 with SAP2000 and ETABS") in res.data["messages"]


def test_the_combinations_factor_the_superimposed_dead_pattern_as_dead_load():
    """ASCE 7-22 §2.3.1 (1.4D, 1.2D + 1.6L) and §2.4.1 (D, D + L): super_dead is dead load D, at the same factor."""
    project = _frame().data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    assert generate_load_combinations(project).ok
    lrfd = [{f.load_case_id: f.factor for f in c.factors} for c in project.model.load_combinations]
    assert {"Dead": 1.4, SDL: 1.4} in lrfd and {"Dead": 1.2, SDL: 1.2, "Live": 1.6} in lrfd
    asd = _frame().data["project"]
    assert apply_gravity_loads(asd, occupancy="office", superimposed_dead=1.5).ok
    assert generate_load_combinations(asd, standard="ASCE7_ASD").ok
    sets = [{f.load_case_id: f.factor for f in c.factors} for c in asd.model.load_combinations]
    assert {"Dead": 1.0, SDL: 1.0} in sets and {"Dead": 1.0, SDL: 1.0, "Live": 1.0} in sets
    for factors in lrfd + sets:  # never one without the other, never at another factor
        assert ("Dead" in factors) == (SDL in factors) and factors.get("Dead") == factors.get(SDL)


# ── Item 2: MS_ASCE7 from model creation, rebuilt with the patterns ───────────────────────────────────────────────

def test_ms_asce7_is_the_active_generated_source_from_model_creation():
    res = _frame()
    project = res.data["project"]
    ms = project.model.mass_source
    assert ms.id == "MS_ASCE7" and ms.generated_by == "asce7_mass_source"
    assert (ms.include_element_mass, ms.include_added_mass, ms.lateral_only, ms.factors) == (True, True, False, [])
    assert project.model.mass_sources == [ms]
    assert res.data["messages"][0].startswith("Mass source MS_ASCE7 created as the active source")
    draft = create_model_from_plan_draft(dict(
        title="Plan", units="kN, m", fc=28000.0, grids_x=[{"label": "A", "spacing_to_next": 6.0}, {"label": "B"}],
        grids_y=[{"label": "1", "spacing_to_next": 5.0}, {"label": "2"}], stories=[{"name": "S1", "height": 3.5}],
        dead_load=10.0, live_load=5.0))
    assert draft.ok, draft.error
    plan = draft.data["project"]
    assert plan.model.mass_source.generated_by == "asce7_mass_source"
    assert {f.load_case_id for f in plan.model.mass_source.factors} == {"DEAD"}  # a dead pattern without self-weight


def test_every_pattern_change_rebuilds_ms_asce7_and_logs_it():
    project = _frame().data["project"]
    res = apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5)
    assert "Mass source MS_ASCE7 updated: Superimposed Dead added ×1.0; PartitionWeight added ×1.0." in (
        res.data["messages"])
    assert res.data["mass_source_updates"][0] == res.data["messages"][-len(res.data["mass_source_updates"])]
    assert _factors(project) == {SDL: 1.0, "PartitionWeight": 1.0}  # Dead (self-weight only) is not listed

    # Retyped: a live pattern of the engineer's, typed as storage live (§12.7.2 item 1: 25%); live is not part of W
    beam = next(e for e in project.model.elements if e.section_id == "BEAM")
    project.model.load_cases.append(LoadCase(id="Archive", load_type="live",
                                             element_loads=[DistributedLoad(element_id=beam.id, wz=-4.0)]))
    assert not refresh_generated_mass_source(project).changed
    retyped = set_load_pattern_types(project, [{"pattern_id": "Archive", "load_type": "storage_live"}])
    assert retyped.ok, retyped.error
    assert "Mass source MS_ASCE7 updated: Archive added ×0.25." in retyped.data["messages"]
    assert _factors(project) == {SDL: 1.0, "PartitionWeight": 1.0, "Archive": 0.25}

    # Added and removed (the studio's commands do this directly; the studio rebuilds at each committed step)
    project.model.load_cases.append(LoadCase(id="Tank", load_type="fluid"))
    out = refresh_generated_mass_source(project)
    assert out.changed and out.lines[0] == "Mass source MS_ASCE7 updated: Tank added ×1.0."
    project.model.load_cases = [lc for lc in project.model.load_cases if lc.id != "Tank"]
    out = refresh_generated_mass_source(project)
    assert out.changed and out.lines[0] == "Mass source MS_ASCE7 updated: Tank removed."
    again = refresh_generated_mass_source(project)
    assert not again.changed and not any("updated" in line for line in again.lines)  # nothing changed, no change line


def test_a_dead_pattern_with_self_weight_only_is_not_listed_and_one_with_other_loads_is_listed_and_logged():
    project = _frame().data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    assert "Dead" not in _factors(project)
    dead = next(lc for lc in project.model.load_cases if lc.id == "Dead")
    top = max(project.model.nodes, key=lambda n: n.z)
    dead.point_loads.append(PointLoad(node_id=top.id, fz=-20.0))  # a load added to Dead by hand
    out = refresh_generated_mass_source(project)
    assert out.lines[0] == "Mass source MS_ASCE7 updated: Dead added ×1.0."
    assert out.lines[-1] == ("Dead carries self-weight and other loads; move the other loads to a super-dead pattern "
                             "so the mass source exchanges 1:1 with SAP2000 and ETABS")
    # every rebuild logs it while it holds, change or not
    assert refresh_generated_mass_source(project).lines[-1] == out.lines[-1]
    # its self-weight still counts once: the mass grows by the 20 kN point load only
    from struct_load import calculate_mass_source

    with_load = calculate_mass_source(project, mass_source=project.model.mass_source).total_mass["X"]
    dead.point_loads.clear()
    refresh_generated_mass_source(project)
    without = calculate_mass_source(project, mass_source=project.model.mass_source).total_mass["X"]
    assert with_load - without == pytest.approx(20.0 / 9.80665, rel=1e-9)


def test_an_edit_by_the_engineer_stops_the_rebuild_and_asce7_auto_restores_it():
    project = _frame().data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    edited = define_mass_source(project, name="MS_ASCE7", factors={SDL: 1.0})
    assert edited.ok and edited.data["generated"] is False
    assert sum("MS_ASCE7 is no longer generated" in m for m in edited.data["messages"]) == 1
    assert project.model.mass_source.generated_by is None
    res = apply_gravity_loads(project, occupancy="office", superimposed_dead=2.0)  # rerun: no rebuild, no line
    assert not any("MS_ASCE7" in m for m in res.data.get("messages", []))
    assert _factors(project) == {SDL: 1.0}  # PartitionWeight is not added back: the source is the engineer's

    restored = define_mass_source(project, asce7_auto=True)
    assert restored.ok and restored.data["mass_source_id"] == "MS_ASCE7" and restored.data["generated"] is True
    assert _factors(project) == {SDL: 1.0, "PartitionWeight": 1.0}

    # Another source made active: the generated one is the engineer's, kept as it is (logged once)
    other = define_mass_source(project, name="MS_OTHER", factors={SDL: 1.0})
    assert sum("MS_ASCE7 is no longer generated" in m for m in other.data["messages"]) == 1
    kept = next(ms for ms in project.model.mass_sources if ms.id == "MS_ASCE7")
    assert kept.generated_by is None and {f.load_case_id for f in kept.factors} == {SDL, "PartitionWeight"}
    assert refresh_generated_mass_source(project).lines == []


# ── Item 3: no run-time source ────────────────────────────────────────────────────────────────────────────────────

def test_a_run_without_an_active_source_is_refused_and_names_the_remedy():
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    project = _frame().data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    project.model.mass_source, project.model.mass_sources = None, []  # as an imported or hand-made model
    for res in (run_analysis(project, analysis_case_id="M", analysis_type="modal"),
                apply_seismic_loads(project, direction="x")):
        assert not res.ok
        assert "no active mass source" in res.error.message
        assert "define_mass_source(asce7_auto=True)" in res.error.message
    assert project.model.mass_source is None  # nothing was built
    assert define_mass_source(project, asce7_auto=True).ok
    assert run_analysis(project, analysis_case_id="M", analysis_type="modal").ok


def test_a_generated_source_that_no_longer_matches_the_patterns_is_refused_not_used():
    project = _frame().data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    project.model.load_cases.append(LoadCase(id="Tank", load_type="fluid", element_loads=[
        DistributedLoad(element_id=project.model.elements[-1].id, wz=-5.0)]))  # no rebuild: a direct edit
    res = run_analysis(project, analysis_case_id="M", analysis_type="modal")
    assert not res.ok and "does not match the load patterns" in res.error.message and "Tank added ×1.0" in (
        res.error.message)
    refresh_generated_mass_source(project)
    assert run_analysis(project, analysis_case_id="M", analysis_type="modal").ok


# ── Item 4: a project saved before D17 ────────────────────────────────────────────────────────────────────────────

# The fixture was saved with the code before C15a: MODAL (no mass_source_id), RSX on MODAL, and ELF patterns EQ_X and
# EQ_Y relied on the automatic source; the superimposed dead load is in Dead with the self-weight. Its MODAL periods
# with that code (first three, s):
PRE_D17_PERIODS = [0.1894346318501793, 0.18231143730530588, 0.1717810807861429]


def test_a_project_saved_before_d17_gets_ms_asce7_and_keeps_its_numbers():
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert raw["model"]["mass_source"] is None and raw["model"]["mass_sources"] == []
    res = load_project(str(FIXTURE))
    assert res.ok, res.error
    project = res.data["project"]
    (head, mixed) = res.data["messages"]
    assert head.startswith("The project was saved before December 2026 (decision D17): modal case MODAL, response "
                           "spectrum case RSX, ELF pattern EQ_X, ELF pattern EQ_Y used the automatic ASCE 7-22")
    assert "Mass source MS_ASCE7 created as the active source" in head
    assert mixed.startswith("Dead carries self-weight and other loads")  # not moved, only named
    assert project.model.mass_source.generated_by == "asce7_mass_source"
    assert _factors(project) == {"Dead": 1.0, "PartitionWeight": 1.0}
    modal = run_analysis(project, analysis_case_id="MODAL", analysis_type="modal")
    assert modal.ok, modal.error
    periods = [m.period for m in project.analysis_results["MODAL"].modal_result.modes][:3]
    assert periods == pytest.approx(PRE_D17_PERIODS, rel=1e-9)
    # A project without anything that relied on the automatic source is not changed
    plain = Project.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    plain.model.analysis_cases = []
    plain.model.load_cases = [lc for lc in plain.model.load_cases if lc.elf_record is None]
    from struct_agent.tools.mass_sources import migrate_mass_source

    assert migrate_mass_source(plain) == [] and plain.model.mass_source is None


# ── Item 6: the numbers of the M6 chain frame are those of the code before C15a ───────────────────────────────────

# Recorded from the pre-change copy (git archive of HEAD, 15 December 2026) with the agent side of the Phase 3 chain
M6_PERIODS = [0.3365297778632268, 0.3365297778631359, 0.29984559144681516, 0.10487551022933302, 0.10487551022933235,
              0.09461130655741162, 0.060429747140362006, 0.0604297471403618, 0.05535532162832026, 0.03924750915421491,
              0.03207966713982418, 0.03207966713982414]
M6_RSA_VT = {"x": 257.7282174734158, "y": 257.728217473417}
M6_ELF = {"EQ_X": (298.509, 2388.07), "EQ_Y": (298.509, 2388.07)}  # (V, W), kN


def test_the_m6_chain_frame_gives_the_numbers_of_the_code_before_c15a():
    from struct_agent import define_response_spectrum_analysis
    from struct_agent.tools.diaphragms import define_rigid_diaphragms
    from struct_agent.tools.dynamics import run_response_spectrum
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    p = create_frame_model(bays_x=2, bay_width_x=6.0, bays_y=2, bay_width_y=6.0, num_stories=3, story_height=3.5,
                           col_b=0.5, col_h=0.5, beam_b=0.35, beam_h=0.6, fc=28000.0, units="kN, m", dimension="3d",
                           support_type="fixed").data["project"]
    assert define_rigid_diaphragms(p, "all", slab_type="concrete_slab", diaphragm_opening_ratio=None).ok
    assert define_modal_analysis(p, case_id="MODAL").ok
    assert apply_gravity_loads(p, occupancy="office", superimposed_dead=1.5, include_self_weight=True,
                               allow_partial_floor=False).ok
    assert set_seismic_criteria(p, sds=1.0, sd1=0.6, s1=0.6, ss=1.5, tl=8.0, site_class="D", system_type_x="rc_smf",
                                system_type_y="rc_smf", redundancy_factor_x=1.0, redundancy_factor_y=1.0).ok
    assert apply_seismic_loads(p, direction="both", distribution="face").ok
    assert define_response_spectrum_analysis(p, "RSX", "X", "design", modal_case_id="MODAL").ok
    assert define_response_spectrum_analysis(p, "RSY", "Y", "design", modal_case_id="MODAL", paired_case_id="RSX").ok
    static = run_analysis(p, analysis_case_id="envelope", solver="fem3d", analysis_type="static")
    assert static.ok, static.error
    assert run_analysis(p, analysis_case_id="MODAL", solver="fem3d", analysis_type="modal").ok
    rsa = run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY", solver="fem3d")
    assert rsa.ok, rsa.error

    periods = [m.period for m in p.analysis_results["MODAL"].modal_result.modes]
    assert periods == pytest.approx(M6_PERIODS, rel=1e-9)
    for d, vt in M6_RSA_VT.items():
        assert rsa.data["elf_scaling"]["directions"][d]["modal_base_shear"] == pytest.approx(vt, rel=1e-9)
    for cid, (v, w) in M6_ELF.items():
        entry = static.data["generated_loads"]["elf"][cid]
        assert (entry["base_shear"], entry["seismic_weight"]) == pytest.approx((v, w), rel=1e-9)
        assert entry["mass_source"] == "MS_ASCE7"
    assert rsa.data["mass_source"] == "MS_ASCE7"
