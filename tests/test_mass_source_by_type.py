"""C6: the agent's automatic ASCE 7-22 §12.7.2 mass sources select patterns by load type, never by ID or name.

Paths: the ELF seismic weight of apply_seismic_loads without a mass source, define_mass_source(asce7_auto=True), and
the default mass source of a modal analysis (resolve_dynamic_mass_source). ASCE 7-22 §12.7.2, p. 123.
"""

import pytest
from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DistributedLoad,
    LoadCase,
    Metadata,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import apply_seismic_loads, define_mass_source, run_analysis, set_seismic_criteria

# Factors of struct_load/tests/test_asce7_mass_source_by_type.py: dead and super_dead 1.0, storage_live 0.25 (item 1),
# partition 1.0 (item 2), fluid 1.0 (item 6); the live pattern Apartment is not part of W.
EXPECTED = {"DL": 1.0, "WALL": 1.0, "Dead": 1.0, "SDL_X": 1.0, "STOR": 0.25, "P": 1.0, "TANK": 1.0}

# W above the base: beam self-weight 23.56 x 0.09 x 6 = 12.7224 kN, upper column halves 2 x 23.56 x 0.09 x 1.75 =
# 7.4214 kN, DL 20 x 6 + 10 = 130 kN, WALL 15 kN (the other patterns hold no loads; Apartment is not included)
W_HAND = 23.56 * 0.09 * 6.0 + 2 * 23.56 * 0.09 * 1.75 + 20.0 * 6.0 + 10.0 + 15.0


def _project() -> Project:
    """2D portal (6 m bay, 3.5 m story, 0.3 m x 0.3 m members of 23.56 kN/m^3) with typed patterns whose IDs carry
    no type word that the old name detection read correctly."""
    rc = dict(material_id="CONC", rebar_material_id="CONC", transverse_rebar_material_id="CONC", cover=0.04)
    model = StructuralModel(
        nodes=[Node(id=1, x=0.0, y=0.0), Node(id=2, x=0.0, y=3.5), Node(id=3, x=6.0, y=3.5), Node(id=4, x=6.0, y=0.0)],
        elements=[
            BeamElement(id=1, start_node=1, end_node=2, section_id="S"),
            BeamElement(id=2, start_node=2, end_node=3, section_id="S"),
            BeamElement(id=3, start_node=4, end_node=3, section_id="S"),
        ],
        materials=[ConcreteMaterial(id="CONC", fc=27580.0, E=2.5e7, nu=0.2, unit_weight=23.56)],
        sections=[RectangularSection(id="S", b=0.3, h=0.3, **rc)],
        supports=[Support.fixed(node_id=1), Support.fixed(node_id=4)],
        load_cases=[
            LoadCase(id="DL", load_type="dead", element_loads=[DistributedLoad(element_id=2, wy=-20.0)],
                     point_loads=[PointLoad(node_id=2, fy=-10.0)]),
            LoadCase(id="WALL", load_type="dead", point_loads=[PointLoad(node_id=3, fy=-15.0)]),
            LoadCase(id="Dead", load_type="dead"),
            LoadCase(id="SDL_X", load_type="super_dead"),
            LoadCase(id="Apartment", load_type="live", element_loads=[DistributedLoad(element_id=2, wy=-10.0)]),
            LoadCase(id="STOR", load_type="storage_live"),
            LoadCase(id="P", load_type="partition"),
            LoadCase(id="TANK", load_type="fluid"),
        ],
    )
    return Project(units=parse_units("kN, m"), model=model, metadata=Metadata(title="C6", ))


def test_elf_weight_of_the_generated_source_counts_the_dead_pattern_named_dl():
    """Before C6 W held the self-weight only (20.14 kN): DL and WALL have no 'dead' in their IDs. Since D17 the ELF W
    comes from an explicit source. MS_ASCE7 selects by load type."""
    project = _project()
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    refused = apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x")
    assert not refused.ok and "MS_ASCE7" in refused.error.message
    defined = define_mass_source(project, asce7_auto=True)
    assert defined.data["generated"] is True
    assert any("['Apartment'] (general floor live load is not part of W" in m for m in defined.data["messages"])
    res = apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x")
    assert res.ok, res.error
    (record,) = res.data["elf_records"].values()
    assert record["seismic_weight"] == pytest.approx(W_HAND, abs=0.005)  # story weights kept to 0.01 kN
    assert res.data["mass_source"] == "MS_ASCE7"


def test_define_mass_source_asce7_auto_selects_by_load_type_and_reports_the_live_pattern():
    project = _project()
    res = define_mass_source(project, asce7_auto=True)
    assert res.ok, res.error
    assert res.data["factors"] == EXPECTED
    assert res.data["seismic_weight"]["X"] == pytest.approx(W_HAND, rel=1e-9)
    assert any("['Apartment'] (general floor live load" in m for m in res.data["messages"])


def test_define_mass_source_refuses_a_factor_for_a_pattern_that_does_not_exist():
    """Before C6 the factor was stored and calculate_mass_source skipped it without a message."""
    res = define_mass_source(_project(), factors={"DL": 1.0, "STORAGE": 0.25})
    assert not res.ok
    assert "['STORAGE']" in res.error.message


def test_modal_on_the_generated_source_selects_by_load_type():
    """D17: no source is built at run time; MS_ASCE7 defined with asce7_auto selects by load type."""
    project = _project()
    refused = run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="M", analysis_type="modal", num_modes=2)
    assert not refused.ok and "MS_ASCE7" in refused.error.message
    assert define_mass_source(project, asce7_auto=True).data["factors"] == EXPECTED
    res = run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="M", analysis_type="modal", num_modes=2)
    assert res.ok, res.error
    assert res.data["mass_source"] == "MS_ASCE7"
    # Matches an explicit mass source with the exact §12.7.2 factors
    ref = _project()
    assert define_mass_source(ref, factors=EXPECTED).ok
    ref_res = run_analysis(ref, mass_source="Default", analysis_case_id="M", analysis_type="modal", num_modes=2)
    assert res.data["fundamental_period"] == pytest.approx(ref_res.data["fundamental_period"], rel=1e-9)


def test_the_generated_source_refuses_an_untyped_pattern():
    project = _project()
    project.model.load_cases.append(LoadCase(id="EXTRA"))
    res = define_mass_source(project, asce7_auto=True)
    assert not res.ok
    assert "without a load_type: ['EXTRA']" in res.error.message
    assert not project.model.mass_sources
    refused = run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="M", analysis_type="modal", num_modes=2)
    assert not refused.ok and "MS_ASCE7" in refused.error.message
