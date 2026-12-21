"""Stored single-direction RSA with visible strength combinations for engineering tests."""
from struct_agent import define_modal_analysis, define_response_spectrum_analysis, generate_load_combinations


def visible_rsa(project, case, *, modes=None):
    assert define_modal_analysis(project, "ModalVisible", num_modes=modes).ok
    assert define_response_spectrum_analysis(project, case, "X", "design", modal_case_id="ModalVisible").ok
    assert generate_load_combinations(project).ok
