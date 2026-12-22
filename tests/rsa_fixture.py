"""Stored single-direction RSA with visible strength combinations for engineering tests."""
from struct_agent import define_modal_analysis, define_response_spectrum_analysis, generate_load_combinations
from rsa_helpers import asce7_function


def visible_rsa(project, case, *, modes=None, source="MS_ASCE7"):
    assert define_modal_analysis(project, "ModalVisible", mass_source_id=source, num_modes=modes).ok
    assert define_response_spectrum_analysis(project, case, "x", asce7_function(project), modal_case_id="ModalVisible").ok
    assert generate_load_combinations(project).ok
