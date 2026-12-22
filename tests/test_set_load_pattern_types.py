"""Tests for ``set_load_pattern_types`` (ROADMAP.md §2 P1): imported-style pattern recovery, validation
rules, atomicity, generated-pattern protection, reporting of remaining untyped/undirected patterns and
affected generated combinations/mass sources, and runner/schema integration."""

from __future__ import annotations

import pytest
from struct_core import (
    DistributedLoad, ElfRecord, LoadCase, LoadCaseFactor, LoadCombination, MassSource, MassSourceFactor,
    PATTERN_DIRECTIONS, PointLoad, VALID_LOAD_TYPES,
)

from struct_agent.llm import AgentRunner, BaseLLMProvider, get_tool_schemas
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.load_patterns import set_load_pattern_types
from struct_agent.tools.loads import apply_seismic_loads, define_mass_source, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria


class _NoModel(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="none")

    def generate(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")

    def generate_stream(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")


def _imported_style_project():
    """3D frame with an untyped dead pattern (self-weight) and an undirected seismic pattern (manual nodal load), and,
    as an imported model, no mass source (D17)."""
    proj = create_frame_model(
        num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, dimension="3d", fc=30000.0,
        slab_type="concrete_slab",
    ).data["project"]
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    proj.model.load_cases = [
        LoadCase(id="DEAD_IMP", name="Dead Import", load_type=None,
                 element_loads=[DistributedLoad(element_id=proj.model.elements[0].id, wz=-1.0, is_self_weight=True)]),
        LoadCase(
            id="EQ_IMP",
            name="Seismic Import",
            load_type="seismic",
            direction=None,
            point_loads=[PointLoad(node_id=proj.model.nodes[-1].id, fx=10.0, fy=5.0)],
        ),
    ]
    proj.model.mass_sources = []
    return proj


def test_imported_model_workflow_unblocked_by_set_load_pattern_types() -> None:
    """An untyped pattern and an undirected seismic pattern block combinations and the ASCE 7-22 §12.7.2 mass source
    (without which ELF and modal are refused, D17); set_load_pattern_types fixes both so all of them succeed."""
    proj = _imported_style_project()

    comb_before = generate_load_combinations(proj)
    assert not comb_before.ok
    assert "set_load_pattern_types" in comb_before.error.message
    assert "Loads → Load Patterns…" in comb_before.error.message
    assert "Model > Load Patterns" not in comb_before.error.message

    source_before = define_mass_source(proj, asce7_auto=True)
    assert not source_before.ok
    assert "set_load_pattern_types" in source_before.error.message
    assert "Model > Load Patterns" not in source_before.error.message

    elf_before = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", seismic_case_id="EQ_ELF_X")
    assert not elf_before.ok and "MS_ASCE7" in elf_before.error.message
    modal_before = run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="MODAL_1", analysis_type="modal", num_modes=3)
    assert not modal_before.ok and "MS_ASCE7" in modal_before.error.message

    # Match IDs without letter case
    res = set_load_pattern_types(proj, [
        {"pattern_id": "dead_imp", "load_type": "dead"},
        {"pattern_id": "eq_imp", "load_type": "seismic", "direction": "x"},
    ])
    assert res.ok, res.error
    assert res.data["changed"] == [
        {
            "pattern_id": "DEAD_IMP",
            "old_load_type": None,
            "new_load_type": "dead",
            "old_direction": None,
            "new_direction": None,
        },
        {
            "pattern_id": "EQ_IMP",
            "old_load_type": "seismic",
            "new_load_type": "seismic",
            "old_direction": None,
            "new_direction": "x",
        },
    ]
    assert res.data["untyped_patterns"] == []
    assert res.data["undirected_lateral_patterns"] == []

    comb_after = generate_load_combinations(proj)
    assert comb_after.ok, comb_after.error
    source_after = define_mass_source(proj, asce7_auto=True)
    assert source_after.ok, source_after.error
    assert source_after.data["factors"] == {}  # DEAD_IMP holds the self-weight alone: its mass is the element mass
    elf_after = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", seismic_case_id="EQ_ELF_X")
    assert elf_after.ok, elf_after.error
    modal_after = run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="MODAL_1", analysis_type="modal", num_modes=3)
    assert modal_after.ok, modal_after.error


def test_refusals_and_atomicity() -> None:
    """Refuse unknown IDs, case-only clashes, generated patterns, and invalid type/direction/self-weight;
    an invalid entry leaves every pattern unchanged."""
    proj = _imported_style_project()
    proj.model.load_cases.extend([
        LoadCase(id="Dead", load_type="dead"),
        LoadCase(id="DEAD", load_type="dead"),
        LoadCase(
            id="EQ_GEN",
            load_type="seismic",
            direction="x",
            point_loads=[PointLoad(node_id=proj.model.nodes[-1].id, fx=10.0, generated_by="seismic")],
        ),
        LoadCase(
            id="EQ_ELF_REC",
            load_type="seismic",
            direction="y",
            elf_record=ElfRecord(direction="y", source="struct_load"),
        ),
        LoadCase(
            id="SW_MAT",
            load_type="dead",
            element_loads=[DistributedLoad(element_id=proj.model.elements[0].id, wz=-1.0, is_self_weight=True)],
        ),
    ])
    snapshot = proj.model.model_dump()

    # Unknown ID (and name hint)
    missing = set_load_pattern_types(proj, [{"pattern_id": "NO_SUCH", "load_type": "live"}])
    assert not missing.ok and "NO_SUCH" in missing.error.message
    by_name = set_load_pattern_types(proj, [{"pattern_id": "Dead Import", "load_type": "dead"}])
    assert not by_name.ok and "DEAD_IMP" in by_name.error.message

    # Case-only clash names both patterns
    clash = set_load_pattern_types(proj, [{"pattern_id": "dead", "load_type": "super_dead"}])
    assert not clash.ok and "Dead" in clash.error.message and "DEAD" in clash.error.message

    # Generated pattern (generated_by or elf_record) refused
    gen_refusal = set_load_pattern_types(proj, [{"pattern_id": "EQ_GEN", "load_type": "wind", "direction": "x"}])
    assert not gen_refusal.ok and "seismic" in gen_refusal.error.message and "EQ_GEN" in gen_refusal.error.message
    rec_refusal = set_load_pattern_types(proj, [{"pattern_id": "EQ_ELF_REC", "load_type": "seismic", "direction": "x"}])
    assert not rec_refusal.ok and "elf_record" in rec_refusal.error.message and "EQ_ELF_REC" in rec_refusal.error.message

    # Invalid type / direction / self-weight combinations (including materialized self-weight)
    for bad in (
        [{"pattern_id": "EQ_IMP", "load_type": "unknown_type"}],
        [{"pattern_id": "EQ_IMP", "load_type": "seismic"}],
        [{"pattern_id": "EQ_IMP", "load_type": "wind", "direction": "z"}],
        [{"pattern_id": "DEAD_IMP", "load_type": "dead", "direction": "x"}],
        [{"pattern_id": "DEAD_IMP", "load_type": "live"}],  # stored self-weight
        [{"pattern_id": "SW_MAT", "load_type": "super_dead"}],  # is_self_weight=True
    ):
        res = set_load_pattern_types(proj, bad)
        assert not res.ok, bad
        assert proj.model.model_dump() == snapshot

    # Atomicity: valid first entry + invalid second entry leaves the first entry unchanged
    atomic = set_load_pattern_types(proj, [
        {"pattern_id": "DEAD_IMP", "load_type": "dead"},
        {"pattern_id": "EQ_IMP", "load_type": "seismic"},  # missing direction
    ])
    assert not atomic.ok
    assert proj.model.model_dump() == snapshot


def test_remaining_patterns_and_affected_generated_combinations_and_mass_sources() -> None:
    """Changing a manual pattern lists remaining untyped/undirected patterns and generated combinations and mass
    sources that reference a changed pattern without regenerating them."""
    proj = _imported_style_project()
    proj.model.load_cases.extend([
        LoadCase(id="EXTRA_UNTYPED", load_type=None),
        LoadCase(id="WIND_UNDIR", load_type="wind", direction=None),
        LoadCase(id="SDL", load_type="super_dead"),
    ])
    proj.model.load_combinations = [
        LoadCombination(
            id="COMB_GEN",
            generated_by="combinations",
            factors=[LoadCaseFactor(load_case_id="SDL", factor=1.2)],
        ),
        LoadCombination(
            id="COMB_MAN",
            generated_by=None,
            factors=[LoadCaseFactor(load_case_id="SDL", factor=1.0)],
        ),
    ]
    proj.model.mass_sources.append(MassSource(
        id="MS_CUSTOM",
        factors=[MassSourceFactor(load_case_id="SDL", factor=1.0)],
    ))

    res = set_load_pattern_types(proj, [
        {"pattern_id": "DEAD_IMP", "load_type": "dead"},
        {"pattern_id": "SDL", "load_type": "live"},  # typed manual pattern change allowed
    ])
    assert res.ok, res.error
    assert res.data["untyped_patterns"] == ["EXTRA_UNTYPED"]
    assert res.data["undirected_lateral_patterns"] == ["EQ_IMP", "WIND_UNDIR"]
    assert res.data["affected_generated_combinations"] == ["COMB_GEN"]
    assert res.data["affected_mass_sources"] == ["MS_CUSTOM"]
    assert any("generate_load_combinations" in m for m in res.data["messages"])
    assert any("define_mass_source" in m for m in res.data["messages"])
    # Did not regenerate combinations or mass source
    assert [c.id for c in proj.model.load_combinations] == ["COMB_GEN", "COMB_MAN"]
    assert proj.model.load_combinations[0].factors[0].factor == 1.2
    assert proj.model.mass_sources[0].factors[0].load_case_id == "SDL"


def test_runner_and_schema_expose_set_load_pattern_types() -> None:
    """Schema enums match struct_core, and AgentRunner executes set_load_pattern_types in place."""
    schema = next(t["function"] for t in get_tool_schemas() if t["function"]["name"] == "set_load_pattern_types")
    item_props = schema["parameters"]["properties"]["patterns"]["items"]["properties"]
    assert item_props["load_type"]["enum"] == list(VALID_LOAD_TYPES)
    assert item_props["direction"]["enum"] == list(PATTERN_DIRECTIONS)

    runner = AgentRunner(provider=_NoModel())
    runner.project = _imported_style_project()
    held = runner.project
    res = runner.apply_tool_call("set_load_pattern_types", {
        "patterns": [
            {"pattern_id": "DEAD_IMP", "load_type": "dead"},
            {"pattern_id": "EQ_IMP", "load_type": "seismic", "direction": "x"},
        ],
    })
    assert res.ok, res.error
    assert runner.project is held
    assert next(lc for lc in runner.project.model.load_cases if lc.id == "DEAD_IMP").load_type == "dead"
    assert next(lc for lc in runner.project.model.load_cases if lc.id == "EQ_IMP").direction == "x"
