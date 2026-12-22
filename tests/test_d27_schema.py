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
    _ok(set_seismic_criteria(p, sds=0.6, sd1=0.4, risk_category="II", system_type="rc_smf",
                             redundancy_factor=1.0))
    _ok(define_mass_source(p, name="MS1", include_element_mass=True,
                           factors={"Dead": 1.0, "Superimposed Dead": 1.0}))
    _ok(define_modal_analysis(p, "MODAL", num_modes=12, mass_source_id="MS1"))
    if elf:
        for direction in ("x", "y"):
            _ok(apply_seismic_loads(p, direction=direction, mass_source_id="MS1"))
    else:
        _ok(define_response_spectrum_analysis(p, "RSX", "x", "design", modal_case_id="MODAL", spectrum_scale=1.0))
        _ok(define_response_spectrum_analysis(p, "RSY", "y", "design", modal_case_id="MODAL", spectrum_scale=1.0,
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
        Project().nodes


def test_result_selection():
    assert not hasattr(Project, "analysis_result")


def test_full_round_trip(tmp_path):
    p = reviewer_frame()
    path = tmp_path / "reviewer.json"
    p.save_json(path)
    restored = Project.load_json(path)
    assert restored.metadata.schema_version == "3.0.0"
    assert restored.model_dump() == p.model_dump()
