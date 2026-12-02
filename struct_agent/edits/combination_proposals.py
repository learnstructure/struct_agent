"""
Change lists of load combination edits (``MODEL_EDITS_PLAN.md`` §5, E3): add a combination with its type and terms,
or change or add terms of an existing one (term kind case or combination, name, scale factor). They only read the
program; nothing changes until a person confirms (``session.py``).

The type of an existing combination is never changed: ETABS 23 has no ``cCombo.SetTypeOAPI``. A term that names no
existing case or combination is refused before the list is made (SAP2000 and ETABS return 1 for it, probe of
2 December 2026).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from struct_core import ChangeList, ChangeRow, EditTarget
from struct_link.backends.csi.edits import TERM_KINDS, case_names, combination_names
from struct_link.backends.csi.results_read import COMBO_TYPES

from ..model_check.results_common import fmt
from .attach import EditRefused
from .frame_proposals import _number
from .kinds import read_state
from .load_proposals import _list, _taken

_TERM_KEYS = {"kind", "name", "scale_factor"}


def _combo_text(state: Dict[str, Any]) -> str:
    combo = state["combination"]
    if combo is None:
        return "none"
    terms = " + ".join(f"{fmt(t['scale_factor'])} {t['name']}" + (" (combination)" if t["kind"] == "combination" else "")
                       for t in combo["terms"])
    return f"{COMBO_TYPES[combo['combo_type']]}: {terms}"


def _terms(m: Any, name: str, terms: Any) -> List[Dict[str, Any]]:
    """The requested terms, each naming an existing case or another existing combination, with a finite factor
    other than zero; no term twice."""
    if not isinstance(terms, list) or not terms:
        raise EditRefused("terms must be a non-empty list of {kind, name, scale_factor}.")
    existing = {"case": case_names(m), "combination": [c for c in combination_names(m) if c != name]}
    out: List[Dict[str, Any]] = []
    for term in terms:
        if not isinstance(term, dict) or set(term) != _TERM_KEYS:
            raise EditRefused(f"Each term is {{kind, name, scale_factor}}; got {term!r}.")
        if term["kind"] not in existing:
            raise EditRefused(f"Term kind {term['kind']!r} is not one of {sorted(TERM_KINDS.values())}.")
        if term["name"] not in existing[term["kind"]]:
            raise EditRefused(f"The model has no {term['kind']} {term['name']!r} (another than {name!r}) for a term.")
        if not _number(term["scale_factor"]) or term["scale_factor"] == 0:
            raise EditRefused(f"The scale factor of term {term['name']!r} must be a finite number other than zero.")
        if any((t["kind"], t["name"]) == (term["kind"], term["name"]) for t in out):
            raise EditRefused(f"Term {term['name']!r} is given twice.")
        out.append({"kind": term["kind"], "name": term["name"], "scale_factor": float(term["scale_factor"])})
    return out


def combination_row(m: Any, name: str, combo_type: Optional[str], terms: Any) -> ChangeRow:
    """The row that adds combination ``name`` (``combo_type`` required) or changes and adds terms of the existing
    one (``combo_type`` refused); terms of an existing combination that are not named keep their factors."""
    if not isinstance(name, str) or not name.strip():
        raise EditRefused("combination must be a name.")
    target = EditTarget(kind="combination", name=name)
    old = read_state(m, "combination", target)
    wanted = _terms(m, name, terms)
    if old["combination"] is None:
        labels = {v: k for k, v in COMBO_TYPES.items()}
        if combo_type not in labels:
            raise EditRefused(f"A new combination needs combo_type, one of {sorted(labels)}; got {combo_type!r}.")
        clash = _taken(name, case_names(m) + combination_names(m))
        if clash is not None:
            raise EditRefused(f"The model has a case or combination {clash!r}; a new combination needs a new name.")
        new = {"combination": {"combo_type": labels[combo_type], "terms": wanted}}
    else:
        if combo_type is not None:
            raise EditRefused(f"Combination {name!r} exists; its type is not changed (ETABS has no "
                              "RespCombo.SetTypeOAPI). Leave combo_type out to change or add its terms.")
        current = [dict(t) for t in old["combination"]["terms"]]
        for term in wanted:
            found = [t for t in current if (t["kind"], t["name"]) == (term["kind"], term["name"])]
            if found:
                found[0]["scale_factor"] = term["scale_factor"]
            else:
                current.append(term)
        new = {"combination": {"combo_type": old["combination"]["combo_type"], "terms": current}}
        if new == old:
            raise EditRefused(f"Combination {name!r} holds these terms already; nothing to change.")
    return ChangeRow(edit_kind="combination", target=target, field="combination", old_value=_combo_text(old),
                     new_value=_combo_text(new), old_state=old, new_state=new)


def combination_change_list(m: Any, rr: Any, name: str, combo_type: Optional[str], terms: Any, *,
                            version: Optional[str], process_id: int, model_file: str, locked: bool) -> ChangeList:
    """The change list of one combination edit. ``m`` has the present units of the read report."""
    row = combination_row(m, name, combo_type, terms)
    added = row.old_state["combination"] is None
    notes = (["RespCombo.Add, then RespCombo.SetCaseList for each term. An undo deletes the combination, and only "
              "while no other combination and no design combination names it."] if added else
             ["RespCombo.SetCaseList changes the factor of a term in place and adds a new term at the end; the terms "
              "not named keep their factors. An undo sets the old factors again and deletes the added terms "
              "(RespCombo.DeleteCase)."])
    notes.append("Scale factors are unitless.")
    return _list(m, rr, [row], f"propose_combination_edit: {name}", notes, version=version, process_id=process_id,
                 model_file=model_file, locked=locked)
