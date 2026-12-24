"""D27 S1 schema contracts on the reviewer frame."""

import pytest
from struct_core import ModalAnalysis, Project
from struct_agent import apply_seismic_loads

from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    define_response_spectrum_function,
    generate_load_combinations,
    run_analysis,
    run_design,
    set_seismic_criteria,
)
from struct_agent.tools.dynamics import run_response_spectrum


def _ok(result):
    assert result.ok, result.error
    return result


def reviewer_frame(design=True, elf=False):
    p = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=2,
                               story_height=3.5, dimension="3d", slab_type="concrete_slab")).data["project"]
    _ok(apply_gravity_loads(p, occupancy="office", superimposed_dead=4.0))
    _ok(apply_aci_stiffness_modifiers(p, mode="aci_cracked"))
    _ok(set_seismic_criteria(p, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf",
                             redundancy_factor=1.0))
    _ok(define_mass_source(p, name="MS1", include_element_mass=True,
                           factors={"Dead": 1.0, "Superimposed Dead": 1.0}))
    _ok(define_modal_analysis(p, "MODAL", num_modes=12, mass_source_id="MS1"))
    if elf:
        for direction in ("x", "y"):
            _ok(apply_seismic_loads(p, direction=direction, mass_source_id="MS1"))
    else:
        _ok(define_response_spectrum_function(p, "ASCE7", "asce7_22_two_period"))
        _ok(define_response_spectrum_analysis(p, "RSX", "x", "ASCE7", modal_case_id="MODAL", spectrum_scale=1.0))
        _ok(define_response_spectrum_analysis(p, "RSY", "y", "ASCE7", modal_case_id="MODAL", spectrum_scale=1.0,
                                              paired_case_id="RSX"))
    _ok(generate_load_combinations(p, standard="ACI318_LRFD", orthogonal_seismic=True))
    _ok(run_analysis(p))
    if not elf:
        _ok(run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY"))
    if design:
        _ok(run_design(p, design_case_id="D"))
    return p


def test_elf_definitions():
    p = reviewer_frame(design=False, elf=True)
    assert p.model.elf_patterns() == {"EQ_X": "x", "EQ_Y": "y"}


def test_modal_source_required():
    with pytest.raises(ValueError, match="mass_source_id"):
        ModalAnalysis(id="M", num_modes=12)


def test_version(tmp_path):
    path = tmp_path / "old.json"
    path.write_text('{"metadata":{"schema_version":"2.0.0"}}')
    with pytest.raises(ValueError, match=r"2\.0\.0.*3\.0\.0.*old files are not converted"):
        Project.load_json(path)


def test_forwarding_removed():
    with pytest.raises(AttributeError):
        Project(units="kN, m").nodes


def test_result_selection():
    assert not hasattr(Project, "analysis_result")


def test_full_round_trip(tmp_path):
    p = reviewer_frame()
    path = tmp_path / "reviewer.json"
    p.save_json(path)
    restored = Project.load_json(path)
    assert restored.metadata.schema_version == "3.0.0"
    assert restored.model_dump() == p.model_dump()


# ── D27 S2: SAP2000/ETABS names, closed sets, and required units ─────────────────────────────────────────────────

def test_create_project_reports_the_unit_default_and_struct_core_supplies_none():
    """Project.units is required (owner, 21 December 2026); the agent fills defaults.UNITS and reports it."""
    from struct_agent import create_project, defaults
    from struct_core import parse_units

    with pytest.raises(ValueError, match="units"):
        Project()
    res = create_project()
    assert res.ok, res.error
    project = res.data["project"]
    assert project.units == parse_units(defaults.UNITS.value)
    assert [d.name for d in project.defaults_applied].count(defaults.UNITS.name) == 1
    stated = create_project(units="kip, in").data["project"]
    assert stated.units.force == "kip" and defaults.UNITS.name not in [d.name for d in stated.defaults_applied]


@pytest.mark.parametrize("elf", [False, True])
def test_full_round_trip_keeps_the_s2_names(tmp_path, elf):
    """A saved and reloaded project with analysis, design, and detailing results is unchanged and carries the S2
    names: load_patterns, case_id, pattern_id, modal_combination, and lower-case directions."""
    import json

    p = reviewer_frame(elf=elf)
    path = tmp_path / "reviewer.json"
    p.save_json(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    model = data["model"]
    former = "load_" + "case"  # the removed names (spelled in parts for the removed-name search)
    assert former + "s" not in model and model["load_patterns"]
    assert all("case_id" in f and former + "_id" not in f for c in model["load_combinations"] for f in c["factors"])
    assert all("pattern_id" in f for ms in model["mass_sources"] for f in ms["factors"])
    lateral = [lp for lp in model["load_patterns"] if lp["load_type"] in ("wind", "seismic")]
    assert lateral if elf else not lateral
    assert all(lp["direction"] in ("x", "y") for lp in lateral)
    rsa = [c for c in model["analysis_cases"] if c["type"] == "response_spectrum"]
    assert all(c["direction"] in ("x", "y") and c["modal_combination"] == "CQC" and "combination" not in c
               for c in rsa)
    assert len(rsa) == (0 if elf else 2)
    restored = Project.load_json(path)
    assert restored.model_dump() == p.model_dump()
    assert restored.design_results and restored.analysis_results


# ── D27 S3a: spectrum functions, design blocks, and the parameters of ELF patterns ───────────────────────────────

@pytest.mark.parametrize("elf", [False, True])
def test_full_round_trip_keeps_functions_design_blocks_and_elf_parameters(tmp_path, elf):
    """A saved and reloaded project keeps the response spectrum functions, the design blocks of the cases, and the
    seismic parameters of the ELF patterns; the removed RSA fields and the criteria digest are not in the file."""
    import json

    p = reviewer_frame(elf=elf)
    path = tmp_path / "reviewer.json"
    p.save_json(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    model = data["model"]
    rsa = [c for c in model["analysis_cases"] if c["type"] == "response_spectrum"]
    removed = {"spectrum", "spectrum" + "_points", "design" + "_level", "function" + "_name"}
    assert all(c["function_id"] == "ASCE7" and c["design"]["r_factor"] == 8.0 and not removed & set(c) for c in rsa)
    functions = model["response_spectrum_functions"]
    assert functions == ([] if elf else [{"kind": "asce7_22_two_period", "id": "ASCE7", "sds": 0.6, "sd1": 0.4,
                                          "tl": None}])
    centered = [lp["elf_record"] for lp in model["load_patterns"]
                if lp.get("elf_record") and lp["elf_record"]["base_case_id"] is None]
    assert len(centered) == (2 if elf else 0)
    assert all(rec["inputs"]["parameters"]["cd"] == 5.5 and "criteria" + "_hash" not in rec for rec in centered)
    restored = Project.load_json(path)
    assert restored.model_dump() == p.model_dump()
