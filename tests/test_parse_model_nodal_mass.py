"""Node dictionaries give Node.added_mass (struct_core/DIRECTIONAL_MASS_PLAN.md, M1)."""

import pytest

from struct_agent.tools.model import ModelInputError, parse_model_dict


def _data(node2: dict) -> dict:
    return {
        "units": "kN, m",
        "nodes": [{"id": "1", "x": 0.0, "y": 0.0, "z": 0.0}, {"id": "2", "x": 0.0, "y": 0.0, "z": 3.0, **node2}],
        "materials": [{"id": "C30", "type": "concrete", "fc": 30.0e3}],
        "sections": [{"id": "C40", "type": "rectangular", "b": 0.4, "h": 0.4, "material_id": "C30"}],
        "elements": [{"id": "C1", "type": "beam", "start_node": "1", "end_node": "2", "section_id": "C40"}],
        "supports": [{"node_id": "1", "ux": True, "uy": True, "uz": True, "rx": True, "ry": True, "rz": True}],
    }


def test_added_mass_components_are_read():
    model, _ = parse_model_dict(_data({"added_mass": {"ux": 5.0, "uy": 4.0, "rz": 2.0}}))
    node = next(n for n in model.nodes if n.id == "2")
    assert node.added_mass.components() == (5.0, 4.0, 0.0, 0.0, 0.0, 2.0)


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
