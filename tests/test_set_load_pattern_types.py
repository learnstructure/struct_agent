"""Tests for ``set_load_pattern_types`` (ROADMAP.md §2 P1): imported-style pattern recovery, validation
rules, atomicity, generated-pattern protection, reporting of affected generated combinations/mass sources, and
runner/schema integration. D27 S3b: a wind or seismic pattern always has a direction (schema rule), so the tool
corrects a direction and no pattern is left undirected."""

from __future__ import annotations

import pytest
from struct_core import (
    DistributedLoad, ElfRecord, LoadPattern, CombinationFactor, LoadCombination, MassSource, MassSourceFactor,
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
    """3D frame with a dead pattern imported as 'other' (self-weight) and a seismic pattern with the wrong direction
    'y' (manual nodal load along X), and, as an imported model, no mass source (D17)."""
    proj = create_frame_model(
        num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, dimension="3d", fc=30000.0,
        slab_type="concrete_slab",
    ).data["project"]
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    proj.model.load_patterns = [
        LoadPattern(id="DEAD_IMP", name="Dead Import", load_type="other",
                 element_loads=[DistributedLoad(element_id=proj.model.elements[0].id, wz=-1.0, is_self_weight=True)]),
        LoadPattern(
            id="EQ_IMP",
            name="Seismic Import",
            load_type="seismic",
            direction="y",
            point_loads=[PointLoad(node_id=proj.model.nodes[-1].id, fx=10.0)],
        ),
    ]
    proj.model.mass_sources = []
    return proj


def test_imported_model_workflow_unblocked_by_set_load_pattern_types() -> None:
    """A dead pattern imported as 'other' blocks the combinations and gives no ASCE 7-22 §12.7.2 mass, and a seismic
    pattern has the wrong direction; set_load_pattern_types fixes both so the combinations, the mass source, ELF, and
    modal analysis succeed."""
    proj = _imported_style_project()

    comb_before = generate_load_combinations(proj)
    assert not comb_before.ok
    assert "DEAD_IMP" in comb_before.error.message  # an 'other' pattern with loads has no automatic factor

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
            "old_load_type": "other",
            "new_load_type": "dead",
            "old_direction": None,
            "new_direction": None,
        },
        {
            "pattern_id": "EQ_IMP",
            "old_load_type": "seismic",
            "new_load_type": "seismic",
            "old_direction": "y",
            "new_direction": "x",
        },
    ]
    assert "untyped_patterns" not in res.data  # D27 S2: no pattern is untyped
    # D27 S3b: no wind or seismic pattern is left without a direction, so the report lists none
    assert set(res.data) <= {"changed", "unchanged", "affected_generated_combinations", "affected_mass_sources", "messages"}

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
    proj.model.load_patterns.extend([
        LoadPattern(id="Dead", load_type="dead"),
        LoadPattern(id="DEAD", load_type="dead"),
        LoadPattern(
            id="EQ_GEN",
            load_type="seismic",
            direction="x",
            point_loads=[PointLoad(node_id=proj.model.nodes[-1].id, fx=10.0, generated_by="seismic")],
        ),
        LoadPattern(
            id="EQ_ELF_REC",
            load_type="seismic",
            direction="y",
            elf_record=ElfRecord(direction="y", source="struct_load"),
        ),
        LoadPattern(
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
    """Changing a manual pattern lists the generated combinations and mass sources that reference a changed pattern
    without regenerating them."""
    proj = _imported_style_project()
    proj.model.load_patterns.extend([
        LoadPattern(id="EXTRA_OTHER", load_type="other"),
        LoadPattern(id="SDL", load_type="super_dead"),
    ])
    proj.model.load_combinations = [
        LoadCombination(
            id="COMB_GEN",
            generated_by="combinations",
            factors=[CombinationFactor(case_id="SDL", factor=1.2)],
        ),
        LoadCombination(
            id="COMB_MAN",
            generated_by=None,
            factors=[CombinationFactor(case_id="SDL", factor=1.0)],
        ),
    ]
    proj.model.mass_sources.append(MassSource(
        id="MS_CUSTOM",
        factors=[MassSourceFactor(pattern_id="SDL", factor=1.0)],
    ))

    res = set_load_pattern_types(proj, [
        {"pattern_id": "DEAD_IMP", "load_type": "dead"},
        {"pattern_id": "SDL", "load_type": "live"},  # typed manual pattern change allowed
    ])
    assert res.ok, res.error
    assert set(res.data) <= {"changed", "unchanged", "affected_generated_combinations", "affected_mass_sources", "messages"}
    assert res.data["affected_generated_combinations"] == ["COMB_GEN"]
    assert res.data["affected_mass_sources"] == ["MS_CUSTOM"]
    assert any("generate_load_combinations" in m for m in res.data["messages"])
    assert any("define_mass_source" in m for m in res.data["messages"])
    # Did not regenerate combinations or mass source
    assert [c.id for c in proj.model.load_combinations] == ["COMB_GEN", "COMB_MAN"]
    assert proj.model.load_combinations[0].factors[0].factor == 1.2
    assert proj.model.mass_sources[0].factors[0].pattern_id == "SDL"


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
    assert next(lc for lc in runner.project.model.load_patterns if lc.id == "DEAD_IMP").load_type == "dead"
    assert next(lc for lc in runner.project.model.load_patterns if lc.id == "EQ_IMP").direction == "x"
