"""Node dictionaries give Node.added_mass (struct_core/DIRECTIONAL_MASS_PLAN.md, M1)."""

import pytest

from struct_agent.tools.model import ModelInputError, parse_model_dict


def _data(node2: dict, *, dimension: str = "3D") -> dict:
    return {
        "units": "kN, m",
        "dimension": dimension,
        "nodes": [{"id": "1", "x": 0.0, "y": 0.0, "z": 0.0}, {"id": "2", "x": 0.0, "y": 3.0 if dimension == "2D" else 0.0, "z": 0.0 if dimension == "2D" else 3.0, **node2}],
        "materials": [{"id": "C30", "type": "concrete", "fc": 30.0e3}],
        "sections": [{"id": "C40", "type": "rectangular", "b": 0.4, "h": 0.4, "material_id": "C30"}],
        "elements": [{"id": "C1", "type": "beam", "start_node": "1", "end_node": "2", "section_id": "C40"}],
        "supports": [{"node_id": "1", "ux": True, "uy": True, "uz": dimension == "3D", "rx": dimension == "3D", "ry": dimension == "3D", "rz": True}],
    }


def test_added_mass_all_six_components_are_read():
    model, _ = parse_model_dict(_data({"added_mass": {"ux": 5.0, "uy": 4.0, "uz": 3.0, "rx": 1.0, "ry": 1.5, "rz": 2.0}}))
    node = next(n for n in model.nodes if n.id == "2")
    assert node.added_mass.components() == (5.0, 4.0, 3.0, 1.0, 1.5, 2.0)


@pytest.mark.parametrize("comp", ["uz", "rx", "ry"])
def test_2d_model_refuses_out_of_plane_added_mass(comp):
    with pytest.raises(ModelInputError, match=f"2D model.*{comp}"):
        parse_model_dict(_data({"added_mass": {"ux": 5.0, comp: 1.0}}, dimension="2D"))


def test_node_without_added_mass_has_none():
    model, _ = parse_model_dict(_data({}))
    assert all(n.added_mass.is_zero() for n in model.nodes)


@pytest.mark.parametrize("key", ["mass", "inertia"])
def test_replaced_mass_keys_are_refused_with_the_replacement_named(key):
    with pytest.raises(ModelInputError, match="replaced by 'added_mass'"):
        parse_model_dict(_data({key: 100.0}))


def test_invalid_added_mass_component_is_reported():
    with pytest.raises(ModelInputError, match="Node '2'"):
        parse_model_dict(_data({"added_mass": {"ux": -1.0}}))
