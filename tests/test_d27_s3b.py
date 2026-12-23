"""D27 S3b on the reviewer frame: the ELF numbers of a run are stored on its results, not on the patterns; the floor
gravity outputs are reported, not stored; design preferences; the run_design refusal names the values; the stamp of a
response spectrum case ignores the order of diaphragm_ax; an imported ELF pattern's drift uses the C_d and I_e its
program states; and generate_load_combinations uses the model's one pattern/case ID rule.

The names are imported inside each test, so that every test runs (and fails) on its own against an archive without
them."""

import pytest

from test_d27_s3a import _frame, _ok


def test_the_elf_run_numbers_are_on_the_results_and_not_on_the_patterns():
    from struct_agent import run_analysis

    p = _frame(elf=True)
    centered = {"EQ_X": ["EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"], "EQ_Y": ["EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"]}
    for root, eccentric in centered.items():
        summary = p.analysis_results[root].elf_summary
        assert (summary.elf_pattern_id, summary.direction, summary.period_source) == (root, root[-1].lower(), "approximate")
        assert summary.base_shear == pytest.approx(summary.cs * summary.seismic_weight, rel=1e-12)
        assert summary.period_used <= summary.cu_ta + 1e-12 and summary.mass_source == "MS1"
        for cid in eccentric:  # the eccentric patterns carry the numbers of their centered pattern
            assert p.analysis_results[cid].elf_summary == summary
    assert all(p.analysis_results[c].elf_summary is None for c in ("Dead", "Live", "PartitionWeight"))
    for lp in p.model.load_patterns:
        if lp.elf_record is not None:
            assert set(lp.elf_record.model_dump()) == {"direction", "source", "base_case_id", "inputs", "program_values"}
    # The next run reports the stored V, to six digits, as the previous V
    again = _ok(run_analysis(p)).data["generated_loads"]["elf"]["EQ_X"]
    stored = p.analysis_results["EQ_X"].elf_summary.base_shear
    assert again["previous_base_shear"] == again["base_shear"] == float(f"{stored:.6g}")


def test_apply_seismic_loads_reports_the_numbers_and_stores_none_on_the_pattern():
    from struct_agent import apply_seismic_loads

    p = _frame(elf=True, run=False)
    data = _ok(apply_seismic_loads(p, direction="x", mass_source_id="MS1")).data
    summary = data["elf_summaries"]["EQ_X"]
    assert summary["base_shear"] == data["seismic_base_shear"]["x"]
    assert summary["seismic_weight"] == data["seismic_weight"]["x"]
    assert summary["period_used"] == data["period"]["x"]["period_used"]
    assert not any(key.startswith("elf_record") for key in data)  # the numbers are summaries, not records
    record = next(lp for lp in p.model.load_patterns if lp.id == "EQ_X").elf_record
    assert record.inputs is not None and record.program_values is None


def test_floor_gravity_outputs_are_reported_and_not_stored():
    from struct_agent import apply_gravity_loads, create_frame_model

    p = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=1,
                               story_height=3.5, dimension="3d", slab_type="concrete_slab")).data["project"]
    data = _ok(apply_gravity_loads(p, occupancy="office", superimposed_dead=4.0)).data
    assert data["loaded_floor_area"] == {3.5: pytest.approx(60.0)}  # 12 m x 5 m, two-way panels
    assert data["unloaded_beams"] == []
    for lp in p.model.load_patterns:
        assert "loaded_floor_area" not in lp.model_dump() and "unloaded_beams" not in lp.model_dump()


def test_design_preferences_hold_the_selection_and_the_second_order_method():
    from struct_agent import select_design_combinations, set_second_order_method
    from struct_agent.tools.model_state import design_fingerprint, model_fingerprint

    p = _frame(elf=True, run=False)
    model_fp, design_fp = model_fingerprint(p), design_fingerprint(p)
    combo = next(c.id for c in p.model.load_combinations if c.kind == "strength" and c.method == "LRFD")
    res = _ok(select_design_combinations(p, combination_ids=[combo]))
    assert res.data["combination_ids"] == [combo] and p.design_preferences.combination_ids == [combo]
    second = _ok(set_second_order_method(p, "aci_moment_magnification"))
    assert second.data["second_order_method"] == p.design_preferences.second_order_method == "aci_moment_magnification"
    assert model_fingerprint(p) == model_fp and design_fingerprint(p) != design_fp
    _ok(select_design_combinations(p, combination_ids=None))
    assert p.design_preferences.combination_ids is None


def test_run_design_refusal_names_each_case_parameter_and_both_values():
    from struct_agent import run_design

    p = _frame(elf=True)
    lp = next(lp for lp in p.model.load_patterns if lp.id == "EQ_X")
    inputs = lp.elf_record.inputs
    lp.elf_record = lp.elf_record.model_copy(update={"inputs": inputs.model_copy(
        update={"parameters": inputs.parameters.model_copy(update={"cd": 4.5})})})
    refused = run_design(p, design_case_id="D")
    assert not refused.ok and refused.error.error_type == "seismic_definition_differs"
    assert "EQ_X: C_d = 4.5 (criteria 5.5)" in refused.error.message
    assert refused.error.suggested_tool == "fill_seismic_definition_from_criteria"


def test_the_response_spectrum_stamp_ignores_the_order_of_diaphragm_ax():
    from struct_agent.tools.model_state import is_current

    p = _frame(elf=False)
    rsx = next(ac for ac in p.model.analysis_cases if ac.id == "RSX")
    assert list(rsx.diaphragm_ax) == ["D1", "D2"]
    rsx.diaphragm_ax = {"D2": 1.0, "D1": 1.0}  # the same factors in another order
    assert is_current(p, p.analysis_results["RSX"])
    rsx.diaphragm_ax = {"D2": 1.2, "D1": 1.0}  # another factor
    assert not is_current(p, p.analysis_results["RSX"])


def test_the_drift_of_an_imported_elf_pattern_uses_its_program_c_d_and_i_e():
    from struct_agent import run_analysis
    from struct_core import ElfRecord, ProgramElfValues

    p = _frame(elf=True)
    generated = [r.design_drift for r in p.analysis_results["EQ_X"].drift_stability.rows]

    def imported(cd, ie):
        for lp in p.model.load_patterns:
            if lp.elf_record is not None and lp.elf_record.direction == "x":
                lp.elf_record = ElfRecord(direction="x", source="SAP2000", base_case_id=lp.elf_record.base_case_id,
                                          program_values=ProgramElfValues(cd=cd, importance_factor=ie))
        run = _ok(run_analysis(p))
        assert run.data["generated_loads"]["not_recomputed"]["EQ_X"].startswith("Imported from SAP2000")
        return p.analysis_results["EQ_X"].drift_stability

    same = imported(5.5, 1.0)  # the values the struct_load definition held: the same design drifts
    assert same.status == "checked"
    assert [r.design_drift for r in same.rows] == pytest.approx(generated, rel=1e-12)
    half = imported(2.75, 1.0)
    assert [r.design_drift for r in half.rows] == pytest.approx([d / 2 for d in generated], rel=1e-9)
    unstated = imported(None, 1.0)
    assert (unstated.status, unstated.unchecked_code) == ("not_checked", "no_case_parameters")


def test_generate_load_combinations_uses_the_model_id_rule():
    from struct_agent import generate_load_combinations
    from struct_core import ResponseSpectrumAnalysis

    p = _frame(elf=False, run=False)
    rsx = next(ac for ac in p.model.analysis_cases if ac.id == "RSX")
    p.model.analysis_cases.append(rsx.model_copy(update={"id": "Dead", "paired_case_id": None}))  # in place
    refused = generate_load_combinations(p, standard="ACI318_LRFD")
    assert not refused.ok
    assert "ID 'Dead' is used by both a load pattern and an analysis case" in refused.error.message
    assert isinstance(rsx, ResponseSpectrumAnalysis)
