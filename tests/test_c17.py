import pytest
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools import loads
from struct_core import DistributedLoad, LoadPattern
from test_loads_integration import _build_bare_frame


@pytest.mark.parametrize("name", ["apply_gravity_loads", "apply_roof_loads", "apply_seismic_loads",
                                  "apply_wind_loads", "distribute_area_loads"])
def test_schema(name):
    schema = next(s["function"] for s in get_tool_schemas() if s["function"]["name"] == name)
    prop = schema["parameters"]["properties"]["existing_loads"]
    assert prop["enum"] == ["replace", "add"]
    assert all(word in prop["description"] for word in ("deletes", "keeps", "double count"))


@pytest.mark.parametrize("choice", ["replace", "add"])
def test_tool(choice):
    project = _build_bare_frame()
    manual = DistributedLoad(element_id=2, wy=-4.)
    project.model.load_patterns.append(LoadPattern(id="Live", load_type="live", element_loads=[manual]))
    result = loads.apply_gravity_loads(project, occupancy="office", tributary_width=5., superimposed_dead=1.5,
                                       existing_loads=choice)
    assert result.ok, result.error
    assert (manual in next(c for c in project.model.load_patterns if c.id == "Live").element_loads) == (choice == "add")
    if choice == "replace":
        assert result.data["deleted_loads"] == {"Live": {"distributed loads": 1}}


def test_elf_refresh_keeps_manual_loads_in_their_own_patterns():
    from struct_core import PointLoad
    from struct_agent.tools.generated_loads import recompute_generated_loads
    from test_generated_loads import _3d_frame, _case

    project = _3d_frame(slab=True)
    assert loads.apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x").ok
    center = PointLoad(node_id=project.model.nodes[-1].id, fx=7.)
    eccentric = center.model_copy(update={"fx": 11.})
    _case(project, "EQ_X").point_loads.append(center)
    _case(project, "EQ_X_ECC_POSY").point_loads.append(eccentric)
    assert loads.apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x", existing_loads="add").ok
    recompute_generated_loads(project)
    for cid, manual in [("EQ_X", [center]), ("EQ_X_ECC_POSY", [eccentric]), ("EQ_X_ECC_NEGY", [])]:
        assert [p for p in _case(project, cid).point_loads if p.generated_by is None] == manual
