"""
Engineering defaults the tools apply when the user gives no value.

Each default is defined once, here, in its reference unit and with its source. A tool converts it to the model units
(``in_units``) and reports it (``record``) in its result's ``defaults_applied``, and design results keep the record, so
the agent, the user, and the drawings see every value that was not given. Values with no meaningful default (geometry,
f'c, SDS, SD1, occupancy, superimposed dead load) have no entry: the tools require them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Union

from struct_core import AppliedDefault, conversion_factor


@dataclass(frozen=True)
class EngineeringDefault:
    """A default value in its reference unit system (``reference_units``, for ``quantity``), with its source."""

    name: str
    value: Union[int, float, str]
    unit: Optional[str]                 # label of the reference unit, e.g. 'ksi', 'kPa'
    source: str
    quantity: Optional[str] = None      # struct_core dimension key: 'stress', 'pressure', 'length', 'weight_density'
    reference_units: Optional[str] = None  # unit pair the value is expressed in, e.g. 'kip, in'

    def in_units(self, units: Any) -> Union[float, str]:
        """The value converted to ``units`` (the model's), or the value itself when it has no unit."""
        if self.quantity is None:
            return self.value
        return float(self.value) * conversion_factor(self.reference_units, units, self.quantity)

    def record(self, applies_to: Optional[str] = None, model_units: Any = None) -> AppliedDefault:
        """The struct_core record of this default having been applied (to a section or material, if given), in
        ``model_units`` when given."""
        if model_units is not None and self.quantity is not None:
            from .unit_text import unit_label

            value: Union[float, str] = round(float(self.in_units(model_units)), 6)
            unit: Optional[str] = unit_label(model_units, self.quantity)
        else:
            value, unit = self.value, self.unit
        return AppliedDefault(name=self.name, value=value, unit=unit, source=self.source,
                              applies_to=None if applies_to is None else str(applies_to))


# Units
UNITS = EngineeringDefault("units", "kN, m", None, "SI default unit system")

# Concrete design code edition of run_design (the current edition; ACI 318-19 is also supported)
DESIGN_CODE = "ACI 318-25"

# Result inspectors (MCP_PLAN.md §2.6, M2a): the number of members a result lists, governing first, and the force
# quantity that orders the members of inspect_analysis_results. Display choices, not engineering values: every
# result states them in its filter record, with the count of the members it left out. Approved by the user on
# 9 December 2026.
INSPECTOR_MAX_ITEMS = 50
ANALYSIS_SORT_BY = "moment"

# Trial section sizes for preliminary frame sizing and vision compilation
TRIAL_COLUMN_SIZE = EngineeringDefault("column_size", 0.45, "m", "preliminary trial column dimension", "length", "kN, m")
TRIAL_BEAM_WIDTH = EngineeringDefault("beam_width", 0.30, "m", "preliminary trial beam width", "length", "kN, m")
TRIAL_BEAM_DEPTH = EngineeringDefault("beam_depth", 0.50, "m", "preliminary trial beam depth", "length", "kN, m")

# Preliminary member sizing (tools/sizing.py preliminary_sizing): its rule-of-thumb sizes are rounded up to the step
# and are at least these dimensions, in a metric and in a US customary set (the set of the model's length unit).
SIZING_STEP_METRIC = EngineeringDefault(
    "sizing_step", 0.05, "m", "conventional sizing value: member dimensions rounded up to 50 mm", "length", "kN, m")
SIZING_STEP_US = EngineeringDefault(
    "sizing_step", 2.0, "in", "conventional sizing value: member dimensions rounded up to 2 in", "length", "kip, in")
MIN_BEAM_WIDTH_METRIC = EngineeringDefault(
    "min_beam_width", 0.25, "m", "ACI 318M-25 §18.6.2.1(b): beam width of special moment frames at least 250 mm",
    "length", "kN, m")
MIN_BEAM_WIDTH_US = EngineeringDefault(
    "min_beam_width", 10.0, "in", "ACI 318-25 §18.6.2.1(b): beam width of special moment frames at least 10 in",
    "length", "kip, in")
MIN_BEAM_DEPTH_METRIC = EngineeringDefault(
    "min_beam_depth", 0.30, "m", "conventional sizing value: least beam depth", "length", "kN, m")
MIN_BEAM_DEPTH_US = EngineeringDefault(
    "min_beam_depth", 12.0, "in", "conventional sizing value: least beam depth", "length", "kip, in")
MIN_COLUMN_SIZE_METRIC = EngineeringDefault(
    "min_col_dim", 0.35, "m", "conventional sizing value: least column dimension", "length", "kN, m")
MIN_COLUMN_SIZE_US = EngineeringDefault(
    "min_col_dim", 14.0, "in", "conventional sizing value: least column dimension", "length", "kip, in")

# Reinforcement: ASTM A615 / A706 Grade 60, the common grade for ACI 318 design
REBAR_FY = EngineeringDefault("fy", 60.0, "ksi", "ASTM A615 Grade 60", "stress", "kip, in")
REBAR_FU = EngineeringDefault(  # struct_link sends fy to SAP2000 and ETABS only with fu
    "fu", 90.0, "ksi", "ASTM A615 Grade 60 minimum tensile strength (ASTM table not in references/)", "stress",
    "kip, in")
REBAR_E = EngineeringDefault("Es", 29000.0, "ksi", "ACI 318-25 §20.2.2.2", "stress", "kip, in")
REBAR_UNIT_WEIGHT = EngineeringDefault(
    "rebar unit_weight", 490.0, "pcf",
    "conventional unit weight of steel; the ASTM A615 nominal bar weights equal 3.40 lb/ft per in² of nominal area "
    "(489.6 pcf)", "weight_density", "lbf, ft")

# Concrete (f'c is required; E follows from it, see concrete_modulus)
CONCRETE_UNIT_WEIGHT = EngineeringDefault(
    "concrete unit_weight", 150.0, "pcf",
    "reinforced normal-weight concrete (stone aggregate), ASCE 7-22 Table C3.1-2", "weight_density", "lbf, ft")
CONCRETE_NU = EngineeringDefault("concrete nu", 0.2, None, "common practice for concrete")
CONCRETE_E_SOURCE = "ACI 318-25 §19.2.2.1: Ec = 57,000 sqrt(f'c) psi (normal-weight concrete)"

# Clear cover to the transverse reinforcement (ACI 318-25 Table 20.5.1.3.1)
COVER = EngineeringDefault(
    "cover", 1.5, "in", "ACI 318-25 Table 20.5.1.3.1 (beams and columns not exposed to weather or in contact with "
                        "ground)", "length", "kip, in")
FOOTING_COVER = EngineeringDefault(
    "footing_cover", 3.0, "in", "ACI 318-25 Table 20.5.1.3.1 (cast against and permanently in contact with ground)",
    "length", "kip, in")

# Foundations: a preliminary value; the drawings mark footings designed with it as preliminary
ALLOWABLE_BEARING_PRESSURE = EngineeringDefault(
    "allowable_bearing_pressure", 150.0, "kPa", "assumed for preliminary footing sizing; confirm by geotechnical "
                                                "investigation", "pressure", "kN, m")
# Soil above the footings: it loads the soil and resists uplift and overturning with the footing's own weight
SOIL_DEPTH = EngineeringDefault(
    "soil_depth", 0.5, "m", "assumed depth of soil above the top of the footings; confirm with the foundation "
                            "drawings", "length", "kN, m")
SOIL_UNIT_WEIGHT = EngineeringDefault(
    "soil_unit_weight", 18.0, "kN/m^3", "assumed unit weight of backfill; confirm by geotechnical investigation",
    "weight_density", "kN, m")

# Moments of beams at their supports (run_design; owner decision, 22 December 2026). Project.design_preferences overrides it
BEAM_SUPPORT_MOMENT = EngineeringDefault(
    "beam_support_moment", "joint_center", None,
    "the moment at the joint center, the conservative option; ACI 318-25 §9.4.2.1 permits the moment at the face of the "
    "support for beams built integrally with it")

# Coating of the bars (run_design; owner decision, 23 December 2026). Project.design_preferences overrides it
BAR_COATING = EngineeringDefault(
    "bar_coating", "uncoated", None,
    "uncoated bars, the usual product; ACI 318-25 Tables 25.4.2.5 and 25.4.3.2 ask for longer development and splice lengths "
    "of epoxy-coated bars")

# Beam deflections (run_design; ACI 318-25 §24.2; decision D26, stage C37). Project.design_preferences overrides them
DEFLECTION_CATEGORY = EngineeringDefault(
    "deflection_category", "attached_likely_damaged", None,
    "ACI 318-25 Table 24.2.2, roof or floors supporting or attached to nonstructural elements likely to be damaged by "
    "large deflections (l/480), the strictest row; confirm what the beams support")
SUSTAINED_LIVE_FRACTION = EngineeringDefault(
    "sustained_live_fraction", 1.0, None,
    "the whole live load, with the partitions in it, acts permanently: the largest time-dependent deflection (ACI 318-25 "
    "§24.2.4.1.1); ASCE 7-22 Eq. CC.2-2 suggests 0.5")

# Gravity (apply_gravity_loads, the studio's Floor Gravity dialog and frame wizards; decisions D17 and D18):
# the dead pattern holds the member self-weight, live holds the live load, and the superimposed dead load goes into
# its own pattern of load type super_dead, so that the seismic mass source exchanges 1:1 with SAP2000 and ETABS
DEAD_CASE_ID = EngineeringDefault(
    "dead_case_id", "Dead", None,
    "standard self-weight dead load pattern ID (struct_load LoadGenerator.apply_gravity_loads; decision D18)")
LIVE_CASE_ID = EngineeringDefault(
    "live_case_id", "Live", None,
    "standard live load pattern ID (struct_load LoadGenerator.apply_gravity_loads; decision D18)")
SUPER_DEAD_CASE_ID = EngineeringDefault(
    "super_dead_case_id", "Superimposed Dead", None,
    "decision D17: the superimposed dead load in its own pattern (load type super_dead); the dead pattern keeps the "
    "member self-weight")

# Seismic
RISK_CATEGORY = EngineeringDefault("risk_category", "II", None, "ASCE 7-22 Table 1.5-1 (ordinary buildings)")
EXPOSURE_CATEGORY = EngineeringDefault("exposure_category", "B", None, "ASCE 7-22 §26.7.3 (urban and suburban areas)")
# Wind (apply_wind_loads; user decision, 12 December 2026): reported and overridable. K_d and G are code values of
# the MWFRS of a rigid building, defined with their sources in struct_load (codes/asce7_wind.py), not defaults.
TOPOGRAPHIC_FACTOR_KZT = EngineeringDefault(
    "topographic_factor_kzt", 1.0, None,
    "ASCE 7-22 §26.8.2: K_zt = 1.0 where the site does not meet all the conditions of §26.8.1 (isolated hill, ridge, "
    "or escarpment); the site is not checked")
GROUND_ELEVATION_FACTOR_KE = EngineeringDefault(
    "ground_elevation_factor_ke", 1.0, None,
    "ASCE 7-22 §26.9 and Table 26.9-1 Note 1: K_e = 1.00 is permitted for all ground elevations")
# Roof snow (apply_roof_loads; D10 11 Dec 2026 revised 12 Dec 2026: C_t is computed from Tables 7.3-2/7.3-3, not defaulted).
EXPOSURE_FACTOR_CE = EngineeringDefault(
    "exposure_factor_ce",
    1.0,
    None,
    "ASCE 7-22 Table 7.3-1 (p. 61): C_e = 1.0 for a partially exposed roof in Surface Roughness B or C "
    "(or sheltered in D); confirm terrain and roof exposure",
)
TORSION_MODE = EngineeringDefault(
    "torsion_mode",
    "auto",
    None,
    "ASCE 7-22 §12.8.4.2.1 (screen rigid-diaphragm 3D models in SDC B-F at Ax=1.0; include accidental torsion and Ax where required)",
)
ECCENTRICITY_RATIO = EngineeringDefault(
    "eccentricity_ratio",
    0.05,
    None,
    "ASCE 7-22 §12.8.4.2.2 item 2 (5% of building dimension perpendicular to seismic force)",
)
MODAL_COMBINATION = EngineeringDefault(
    "combination",
    "CQC",
    None,
    "ASCE 7-22 §12.9.1.3 (pp. 127–128): Complete Quadratic Combination, required where closely spaced modes have significant cross-correlation",
)
MODAL_DAMPING_RATIO = EngineeringDefault(
    "damping_ratio",
    0.05,
    None,
    "ASCE 7-22 Commentary C12.9.1.3 (CQC modal damping equal to the 5% damping of the design spectrum of §11.4.5)",
)
MODAL_NUM_MODES = EngineeringDefault(
    "num_modes",
    12,
    None,
    "as ETABS; ASCE 7-22 §12.9.1.1 requires 90% participation, checked separately",
)

# Model checker (MODEL_CHECK_PLAN.md §8 Q1, approved 27 November 2026)
COINCIDENT_TOLERANCE = EngineeringDefault(
    "coincident_tolerance",
    0.001,
    "m",
    "MODEL_CHECK_PLAN.md §8 Q1 (approved 27 November 2026)",
    "length",
    "kN, m",
)
# Model checker M3 (MODEL_CHECK_PLAN.md §6 M3, approved 28 November 2026)
COMBINATION_FACTOR_TOLERANCE = EngineeringDefault(
    "combination_factor_tolerance",
    0.01,
    None,
    "MODEL_CHECK_PLAN.md §6 M3 (approved 28 November 2026)",
)
# Results checks R2 (RESULTS_QUESTIONS_PLAN.md §7 Q1, approved 29 November 2026): the row of ASCE 7-22 Table 12.12-1
# (struct_load DRIFT_LIMIT_STRUCTURE_TYPES), which a CSI model does not state
DRIFT_LIMIT_STRUCTURE_TYPE = EngineeringDefault(
    "drift_limit_structure_type",
    "all_other",
    None,
    "ASCE 7-22 Table 12.12-1 row 'all other structures'; RESULTS_QUESTIONS_PLAN.md §7 Q1 (approved 29 November 2026)",
)
# Results check RC05 (RESULTS_QUESTIONS_PLAN.md §7 Q3, approved 29 November 2026): beta of ASCE 7-22 Eq. 12.8-19, the
# ratio of shear demand to design shear capacity, which a CSI model does not state
BETA_STABILITY = EngineeringDefault(
    "beta_stability",
    1.0,
    None,
    "ASCE 7-22 §12.8.7 (Eq. 12.8-19): beta permitted to be conservatively taken as 1.0, not less than 1.25/Omega_0; "
    "RESULTS_QUESTIONS_PLAN.md §7 Q3 (approved 29 November 2026)",
)

# Edits by prompt (MODEL_EDITS_PLAN.md §9 Q5 and Q3, approved 1 December 2026)
SCALE_FACTOR_SIGNIFICANT_FIGURES = EngineeringDefault(
    "scale_factor_significant_figures",
    4,
    None,
    "the RC02 scale factor SF x V/V_t rounded up to this many significant figures, so that round-off cannot leave "
    "V_t below V (ASCE 7-22 §12.9.1.4.1); MODEL_EDITS_PLAN.md §9 Q5 (approved 1 December 2026)",
)
EDIT_FOLDER_NAME = EngineeringDefault(
    "edit_folder_name",
    "struct_agent_edits",
    None,
    "folder beside the model that holds the copies and the edit log; MODEL_EDITS_PLAN.md §9 Q3 (approved "
    "1 December 2026)",
)


def concrete_modulus(fc: float, units: Any) -> float:
    """Ec = 57,000 sqrt(f'c [psi]) (ACI 318-25 §19.2.2.1, normal-weight concrete), for ``fc`` and the result in the
    stress unit of ``units``."""
    fc_psi = fc * conversion_factor(units, "lbf, in", "stress")
    return 57000.0 * fc_psi ** 0.5 * conversion_factor("lbf, in", units, "stress")
