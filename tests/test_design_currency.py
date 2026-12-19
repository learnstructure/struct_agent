"""C21. Currency follows the results read by the design, including the selected storage key."""
from pathlib import Path

import pytest
from struct_core import DesignResult, Project
from struct_agent import (define_modal_analysis, define_response_spectrum_analysis, generate_drawings,
                          run_analysis, run_design)
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.model_state import is_current, stale_reasons
from tests.test_model_state import _portal
from tests.test_rsa_case import _frame_3d


def _static():
    p = _portal()
    assert run_analysis(p, analysis_case_id="S").ok
    assert run_design(p, design_case_id="D", analysis_case_id="envelope").ok
    return p


@pytest.mark.parametrize("collection", ["design_results", "detailing_results"])
def test_rerun_and_restore(collection):
    p = _static()
    original = dict(p.analysis_results)
    result = getattr(p, collection)["D"]
    assert is_current(p, result)
    reopened = Project.model_validate_json(p.model_dump_json())
    assert is_current(reopened, getattr(reopened, collection)["D"])
    assert run_analysis(p, analysis_case_id="S", include_shear_deformation=True).ok
    assert is_current(p, p.analysis_results["envelope"])
    assert stale_reasons(p, result) == ["source_analysis_rerun"]
    restored = Project.model_validate_json(p.model_dump_json())
    assert not is_current(restored, getattr(restored, collection)["D"])
    p.analysis_results = original
    assert is_current(p, result)


@pytest.mark.parametrize("key", ["envelope", "Live"])
def test_removed_source(key):
    p = _static()
    del p.analysis_results[key]
    assert "S" in p.analysis_results
    for result in (p.design_results["D"], p.detailing_results["D"]):
        assert stale_reasons(p, result) == ["source_analysis_removed"]


def test_run_options_are_snapshots():
    p = _static()
    p.analysis_results["envelope"].moment_magnified = True
    assert not is_current(p, p.design_results["D"])


def test_pre_c21_design():
    p = _static()
    old = DesignResult.model_validate_json(Path(__file__).with_name("pre_c21_design.json").read_bytes())
    assert old.model_fingerprint == p.design_results["D"].model_fingerprint
    assert stale_reasons(p, old) == ["before_design_source"]
    p.design_results["D"] = old
    assert run_design(p, design_case_id="D", analysis_case_id="envelope").ok
    assert is_current(p, p.design_results["D"])


def test_static_refusal():
    p = _static()
    p.model.nodes[0].x += 0.2
    refused = run_design(p, design_case_id="D2", analysis_case_id="S")
    assert "the model changed" in refused.error.message
    assert "run_analysis(analysis_case_id='S')" in refused.error.message


def _edited_pair():
    p = _frame_3d()
    assert define_modal_analysis(p, "MOD", num_modes=6).ok
    for edited in (False, True):
        for direction in "XY":
            assert define_response_spectrum_analysis(p, "RS" + direction, direction, "design",
                                                     modal_case_id="MOD", damping_ratio=0.04 if edited else 0.05).ok
        if not edited:
            assert run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
            assert run_design(p, design_case_id="D", analysis_case_id="RSX_design").ok
    assert stale_reasons(p, p.analysis_results["RSX_design"]) == ["case_definition_changed"]
    return p


def test_pair_edit_then_rerun():
    p = _edited_pair()
    for result in (p.design_results["D"], p.detailing_results["D"]):
        assert stale_reasons(p, result) == ["source_analysis_stale"]
    assert run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert stale_reasons(p, p.design_results["D"]) == ["source_analysis_rerun"]


def test_pair_refusal():
    p = _edited_pair()
    refused = run_design(p, design_case_id="D2", analysis_case_id="RSX_design")
    assert "the case definition changed" in refused.error.message
    assert "run_response_spectrum(analysis_case_id='RSX', paired_case_id='RSY')" in refused.error.message


def test_drawing_refusal(tmp_path):
    p = _edited_pair()
    out = generate_drawings(p, design_case_id="D", output_path=str(tmp_path / "stale.dxf"))
    assert not out.ok and "the source analysis is stale (the case definition changed)" in out.error.message


def test_independently_stale_detailing(tmp_path):
    p = _static()
    assert run_analysis(p, analysis_case_id="S", include_shear_deformation=True).ok
    assert run_design(p, design_case_id="new", analysis_case_id="envelope").ok
    out = generate_drawings(p, design_case_id="new", detailing_case_id="D", output_path=str(tmp_path / "old.dxf"))
    assert not out.ok and "the source analysis was rerun with other options" in out.error.message
