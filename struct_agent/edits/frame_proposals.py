"""
Change lists of frame edits (``MODEL_EDITS_PLAN.md`` §5, E2): the section, the property modifiers, and the end
releases of frame objects selected by name, by group, or by story. They only read the program; nothing changes until
a person confirms (``session.py``).

The selection is expanded to frame objects when the list is made, so the list names every object that is changed
(§2 Rule 2). A story is the program's in ETABS (``cFrameObj.GetNameListOnStory``, with columns, beams, and braces
told apart by ``cFrameObj.GetDesignOrientation``). SAP2000 has no stories: a story is a level of the read model
(the Z grid lines that the reader names, ``describe_model`` topic 'stories'), and a frame belongs to the level of its
upper end, as ETABS lists the columns below a level and the beams at it (§8 P6, §9 Q7(b)).
"""

from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import ChangeList, ChangeRow, EditTarget, classify_frame_members, conversion_factor, parse_units
from struct_link.backends.csi.com import CsiApiError
from struct_link.backends.csi.edits import (
    MODIFIER_NAMES,
    RELEASE_DOFS,
    etabs_story_frames,
    frame_names,
    frame_section_names,
    group_frames,
    read_section_modifiers,
    unstable_releases,
)
from struct_link.backends.csi.results_design import etabs_label_reader

from ..model_check._query_helpers import _StoryResolver
from ..model_check.results_common import fmt
from .attach import EditRefused
from .kinds import read_state
from .proposals import _side_effects, now_iso

MEMBER_ROLES = ("column", "beam", "brace")
_SELECTION_KEYS = ("frames", "group", "story")
_RELEASE_KEYS = ("i_end", "j_end", "i_fixity", "j_fixity", "force_unit", "length_unit")


# ── selection ────────────────────────────────────────────────────────────────────────────────────────────────────

def _selection_kind(selection: Dict[str, Any]) -> Tuple[str, Any, Optional[List[str]]]:
    """(kind, value, members) of a selection with exactly one of 'frames', 'group', 'story'; 'members' (roles)
    is required with a story and refused otherwise."""
    if not isinstance(selection, dict):
        raise EditRefused("selection must be an object with one of 'frames' (names), 'group', or 'story'.")
    unknown = sorted(set(selection) - set(_SELECTION_KEYS) - {"members"})
    given = [k for k in _SELECTION_KEYS if k in selection]
    if unknown or len(given) != 1:
        raise EditRefused(f"selection needs exactly one of {list(_SELECTION_KEYS)} (and 'members' with a story); got "
                          f"{sorted(selection)}.")
    kind = given[0]
    members = selection.get("members")  # None: not given (required with a story and refused otherwise, below)
    if kind == "story":
        if not members or not set(members) <= set(MEMBER_ROLES):
            raise EditRefused(f"A story selection needs 'members', a list of {list(MEMBER_ROLES)}; got {members!r}.")
    elif members is not None:
        raise EditRefused("'members' applies only to a story selection.")
    value = selection[kind]
    if kind == "frames" and (not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value)):
        raise EditRefused("selection 'frames' must be a non-empty list of frame names.")
    if kind != "frames" and (not isinstance(value, str) or not value.strip()):
        raise EditRefused(f"selection {kind!r} must be a name.")
    return kind, value, list(members) if members else None


def _sap2000_story(project: Any, rr: Any, story: str, members: Sequence[str]) -> Tuple[List[str], str]:
    """SAP2000 frame names of ``story`` (a level of the read model) with the roles ``members``, and the note that
    states the levels."""
    model = project.model
    if not model.stories:
        raise EditRefused("SAP2000 has no stories; use a group or names.")
    resolver = _StoryResolver.from_model(model, rr)
    names = [name for name, _ in resolver.levels]
    if story not in names:
        raise EditRefused(f"The read SAP2000 model has no level {story!r}; its levels (Z grid lines) are {names}.")
    at = names.index(story)
    if at == 0:
        raise EditRefused(f"Level {story!r} is the lowest level; no frame ends below it.")
    if "frame" not in rr.object_labels:
        raise EditRefused("The read SAP2000 model states no frame names; read the model again.")
    roles = classify_frame_members(model)
    labels = rr.object_labels["frame"]
    picked: List[str] = []
    for el in model.elements:
        if el.id in roles and roles[el.id] in members and resolver.story_of_frame(el) == story:
            if str(el.id) not in labels:
                raise EditRefused(f"Frame {el.id} of the read model has no SAP2000 name; read the model again.")
            picked.append(labels[str(el.id)].label)
    note = (f"SAP2000 has no stories: story {story!r} is the level at {fmt(resolver.levels[at][1])} of the read model "
            f"(Z grid lines), and its {', '.join(members)} frames are those whose upper end is at that level (columns "
            f"from the level below, at {fmt(resolver.levels[at - 1][1])}; beams at the level), as ETABS lists a story "
            "(MODEL_EDITS_PLAN.md §9 Q7(b)).")
    return picked, note


def expand_selection(m: Any, project: Any, rr: Any, selection: Dict[str, Any]) -> Tuple[List[EditTarget], str]:
    """The frame objects of ``selection`` as targets (ETABS with label and story), and the note that states how they
    were found. Every name must be a frame object of the open model."""
    kind, value, members = _selection_kind(selection)
    if kind == "frames":
        names, note = list(dict.fromkeys(value)), f"Frames named in the request: {len(set(value))}."
    elif kind == "group":
        try:
            names = group_frames(m, value)
        except CsiApiError as exc:  # an unknown group, or its assignments not read: nothing is proposed
            raise EditRefused(str(exc)) from exc
        note = f"Group {value!r}: {len(names)} frame objects (GroupDef.GetAssignments, object type 2)."
    elif rr.program == "ETABS":
        try:
            listed = etabs_story_frames(m, value)
        except CsiApiError as exc:  # an unknown story, or its frames not read: nothing is proposed
            raise EditRefused(str(exc)) from exc
        names = [n for n, role in listed if role in members]
        left = sorted({role for _, role in listed if role not in members})
        note = (f"ETABS story {value!r}: {len(listed)} frames listed (FrameObj.GetNameListOnStory: the columns below "
                f"the level and the beams at it); {len(names)} with design orientation {', '.join(members)} are "
                f"selected" + (f", and those of orientation {', '.join(left)} are left out." if left else "."))
    else:
        names, note = _sap2000_story(project, rr, value, members)
    if not names:
        raise EditRefused(f"The selection {selection} has no frame objects.")
    existing = set(frame_names(m))
    missing = [n for n in names if n not in existing]
    if missing:
        hint = " (ETABS frames are named by their unique names)" if rr.program == "ETABS" else ""
        raise EditRefused(f"No frame object named {missing} in the open model{hint}; read the model again or name "
                          "existing frames.")
    if rr.program != "ETABS":
        return [EditTarget(kind="frame", name=n) for n in names], note
    label_of = etabs_label_reader(m)
    targets = []
    for n in names:
        lbl = label_of(n)
        targets.append(EditTarget(kind="frame", name=n, label=lbl.label, story=lbl.story))
    return targets, note


# ── new values ───────────────────────────────────────────────────────────────────────────────────────────────────

def _number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def modifier_updates(modifiers: Dict[str, Any]) -> Dict[int, float]:
    """The modifiers to set, by their index in :data:`MODIFIER_NAMES` (unitless); the others keep each frame's
    value. A negative or non-finite value is refused."""
    if not isinstance(modifiers, dict) or not modifiers:
        raise EditRefused(f"modifiers must be an object with some of {list(MODIFIER_NAMES)}.")
    unknown = sorted(set(modifiers) - set(MODIFIER_NAMES))
    if unknown:
        raise EditRefused(f"Unknown modifiers {unknown}; the frame modifiers are {list(MODIFIER_NAMES)}.")
    out: Dict[int, float] = {}
    for key, value in modifiers.items():
        if not _number(value) or value < 0.0:
            raise EditRefused(f"Modifier {key} must be a finite number of zero or more (unitless); got {value!r}.")
        out[MODIFIER_NAMES.index(key)] = float(value)
    return out


def _dofs(releases: Dict[str, Any], key: str) -> List[bool]:
    if key not in releases or not isinstance(releases[key], list) or not set(releases[key]) <= set(RELEASE_DOFS):
        raise EditRefused(f"releases needs {key!r}, the list of the released degrees of freedom at that end (any of "
                          f"{list(RELEASE_DOFS)}, [] for none).")
    return [dof in releases[key] for dof in RELEASE_DOFS]


def _fixity(releases: Dict[str, Any], key: str, released: List[bool], from_units: Any, to_units: Any) -> List[float]:
    """The partial fixity springs of one end in ``to_units``: given only for released DOFs, each > 0 ([F/L] for U,
    [FL/rad] for R, in ``from_units``). A released DOF that is not named has no spring (0, a free release)."""
    if key not in releases:
        return [0.0] * len(RELEASE_DOFS)
    given = releases[key]
    if not isinstance(given, dict):
        raise EditRefused(f"releases {key!r} must be an object of degree of freedom -> spring value.")
    values = [0.0] * len(RELEASE_DOFS)
    end = key[0].upper()
    for dof, value in given.items():
        if dof not in RELEASE_DOFS or not released[RELEASE_DOFS.index(dof)]:
            raise EditRefused(f"Partial fixity {dof} at the {end} end: springs apply only to released degrees of "
                              "freedom (SetReleases_{Frame_Object}.htm, Remarks).")
        if not _number(value) or value <= 0.0:
            raise EditRefused(f"Partial fixity {dof} at the {end} end must be a positive number; got {value!r}. "
                              "Leave it out for a free release.")
        dims = (1, -1, 0, 0) if dof.startswith("U") else (1, 1, 0, 0)
        values[RELEASE_DOFS.index(dof)] = float(value) * conversion_factor(from_units, to_units, dims)
    return values


def releases_state(releases: Dict[str, Any], units: str) -> Dict[str, List[Any]]:
    """The complete release state of both ends in ``units`` (the list's units), from the request. Unstable sets are
    refused by the rule of the API pages (``SetReleases_{Frame_Object}.htm``; ETABS ``cFrameObj.SetReleases``)."""
    if not isinstance(releases, dict):
        raise EditRefused("releases must be an object with 'i_end' and 'j_end'.")
    unknown = sorted(set(releases) - set(_RELEASE_KEYS))
    if unknown:
        raise EditRefused(f"Unknown release keys {unknown}; the keys are {list(_RELEASE_KEYS)}.")
    i_end, j_end = _dofs(releases, "i_end"), _dofs(releases, "j_end")
    unstable = unstable_releases(i_end, j_end)
    if unstable:
        raise EditRefused(f"Unstable end releases ({'; '.join(unstable)}): SAP2000 and ETABS refuse them "
                          "(SetReleases_{Frame_Object}.htm; ETABS cFrameObj.SetReleases, Remarks).")
    model_units = parse_units(units)
    overrides = {key[: -len("_unit")]: str(releases[key]) for key in ("force_unit", "length_unit") if key in releases}
    given_units = model_units.model_copy(update=overrides)
    return {"i": i_end, "j": j_end,
            "i_fixity": _fixity(releases, "i_fixity", i_end, given_units, model_units),
            "j_fixity": _fixity(releases, "j_fixity", j_end, given_units, model_units)}


# ── rows ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _release_text(state: Dict[str, List[Any]]) -> str:
    ends = []
    for end in ("i", "j"):
        dofs = [d + (f" (spring {fmt(s)})" if s else "")
                for d, r, s in zip(RELEASE_DOFS, state[end], state[f"{end}_fixity"]) if r]
        ends.append(f"{end.upper()}: {', '.join(dofs) if dofs else 'none'}")
    return "; ".join(ends)


def _modifier_text(values: Sequence[float], indices: Sequence[int]) -> str:
    return ", ".join(f"{MODIFIER_NAMES[k]} {fmt(values[k])}" for k in indices)


class _Sections:
    """The modifiers of each frame section (``PropFrame.GetModifiers``), read once per list, and the first example of
    an effective modifier (object x section) where a section modifier is not 1."""

    def __init__(self, m: Any) -> None:
        self._m = m
        self._mods: Dict[str, List[float]] = {}
        self.example: Optional[str] = None

    def mods(self, section: str) -> List[float]:
        if section not in self._mods:
            self._mods[section] = read_section_modifiers(self._m, section)
        return self._mods[section]

    def effect(self, frame: str, section: str, obj: Sequence[float], indices: Sequence[int]) -> str:
        """'section S: ...; effective: ...' for ``indices``; records the first example where the section's modifier
        is not 1."""
        sec = self.mods(section)
        eff = [o * s for o, s in zip(obj, sec)]
        k = next((i for i in indices if sec[i] != 1.0), None)
        if self.example is None and k is not None:
            self.example = (f"frame {frame} with section {section}: {MODIFIER_NAMES[k]} {fmt(obj[k])} (object) x "
                            f"{fmt(sec[k])} (section) = {fmt(eff[k])} (effective)")
        if not indices:
            return f"section {section}: all 1; effective: all 1"
        return f"section {section}: {_modifier_text(sec, indices)}; effective: {_modifier_text(eff, indices)}"


def _section_row(m: Any, target: EditTarget, section: str, sections: _Sections) -> Optional[ChangeRow]:
    old = read_state(m, "frame_section", target)
    if old["auto_select"]:
        raise EditRefused(f"Frame {target.name} has the auto select list {old['auto_select']!r} (analysis section "
                          f"{old['section']!r}). Assigning the list again would start it at its starting section, so "
                          "an undo could not restore the analysis section exactly; it is not edited "
                          "(MODEL_EDITS_PLAN.md §2 Rule 8).")
    new = {"section": section, "auto_select": ""}
    if new == old:
        return None
    obj = read_state(m, "frame_modifiers", target)["modifiers"]
    old_sec, new_sec = sections.mods(old["section"]), sections.mods(section)
    shown = [k for k in range(len(MODIFIER_NAMES)) if any(v != 1.0 for v in (old_sec[k], new_sec[k], obj[k]))]
    after = sections.effect(target.name, section, obj, shown)  # first: the note's example is after the edit
    return ChangeRow(edit_kind="frame_section", target=target, field="section",
                     old_value=f"{old['section']} ({sections.effect(target.name, old['section'], obj, shown)})",
                     new_value=f"{section} ({after})", old_state=old, new_state=new)


def _modifiers_row(m: Any, target: EditTarget, mods: Dict[int, float], sections: _Sections) -> Optional[ChangeRow]:
    old = read_state(m, "frame_modifiers", target)
    values = [mods[k] if k in mods else v for k, v in enumerate(old["modifiers"])]
    changed = [k for k in sorted(mods) if old["modifiers"][k] != values[k]]
    if not changed:
        return None
    section = read_state(m, "frame_section", target)["section"]
    after = sections.effect(target.name, section, values, changed)  # first: the note's example is after the edit
    before = sections.effect(target.name, section, old["modifiers"], changed)
    return ChangeRow(edit_kind="frame_modifiers", target=target, field="property modifiers",
                     old_value=f"{_modifier_text(old['modifiers'], changed)} ({before})",
                     new_value=f"{_modifier_text(values, changed)} ({after})",
                     old_state=old, new_state={"modifiers": values})


def _releases_row(m: Any, target: EditTarget, rel: Dict[str, List[Any]], fixity_unit: str) -> Optional[ChangeRow]:
    old = read_state(m, "frame_releases", target)
    if rel == old:
        return None
    springs = any(old["i_fixity"] + old["j_fixity"] + rel["i_fixity"] + rel["j_fixity"])
    return ChangeRow(edit_kind="frame_releases", target=target, field="end releases", old_value=_release_text(old),
                     new_value=_release_text(rel), unit=fixity_unit if springs else None, old_state=old,
                     new_state=rel)


def _kind_notes(section: Optional[str], mods: Optional[Dict[int, float]], rel: Optional[Dict[str, Any]],
                example: Optional[str]) -> List[str]:
    notes = []
    if example is not None:
        notes.append("A frame section of this list has a property modifier other than 1. SAP2000 and ETABS multiply "
                     "the modifiers of a frame object by those of its section (CSI Analysis Reference Manual, §7.8 "
                     f"Property Modifiers, p. 7-18), so the rows show both and their product: {example}.")
    if section is not None:
        notes.append(f"Section {section!r} is a frame section of the model (PropFrame.GetNameList); it is assigned "
                     "to each frame object (FrameObj.SetSection, ItemType Object).")
    if mods is not None:
        notes.append("Property modifiers are unitless object assignments (FrameObj.SetModifiers); the modifiers not "
                     "named keep each frame's value. A frame whose old modifiers are all one is restored by deleting "
                     "its assignment (FrameObj.DeleteModifiers), because both read as ones (MODEL_EDITS_PLAN.md §4.5).")
    if rel is not None:
        notes.append("End releases replace those of both ends (FrameObj.SetReleases). Partial fixity springs are in "
                     "the units of this list and apply only to released degrees of freedom.")
    notes.append("The assistant never runs the analysis or the design: after the edit, run them in the program, "
                 "then read the model again.")
    return notes


def frame_change_list(m: Any, project: Any, rr: Any, selection: Dict[str, Any], section: Optional[str],
                      modifiers: Optional[Dict[str, Any]], releases: Optional[Dict[str, Any]], *,
                      version: Optional[str], process_id: int, model_file: str, locked: bool) -> ChangeList:
    """The change list of a frame edit: one row per selected frame object and kind whose state changes, with the
    complete old and new states. ``m`` has the present units of the read report (``rr.units``)."""
    if section is None and modifiers is None and releases is None:
        raise EditRefused("Give at least one of section, modifiers, or releases.")
    if section is not None and section not in frame_section_names(m):
        raise EditRefused(f"The model has no frame section {section!r}; define it in the program first.")
    mods = modifier_updates(modifiers) if modifiers is not None else None
    rel = releases_state(releases, rr.units) if releases is not None else None
    targets, selection_note = expand_selection(m, project, rr, selection)
    units = parse_units(rr.units)
    fixity_unit = f"{units.force}/{units.length} for U, {units.force}·{units.length}/rad for R"
    rows: List[ChangeRow] = []
    unchanged = 0
    sections = _Sections(m)
    for target in targets:
        found = [row for row in (_section_row(m, target, section, sections) if section is not None else None,
                                 _modifiers_row(m, target, mods, sections) if mods is not None else None,
                                 _releases_row(m, target, rel, fixity_unit) if rel is not None else None)
                 if row is not None]
        rows += found
        unchanged += not found
    if not rows:
        raise EditRefused(f"All {len(targets)} selected frames hold these values already; nothing to change.")
    notes = [selection_note] + ([f"{unchanged} of the {len(targets)} selected frames hold the new values already "
                                 "and have no row."] if unchanged else []) + _kind_notes(section, mods, rel, sections.example)
    return ChangeList(
        id=f"CL-{uuid.uuid4().hex[:8]}", purpose="edit", created_time=now_iso(), program=rr.program, version=version,
        process_id=process_id, model_file=model_file, units=rr.units, model_locked=locked, rows=rows,
        side_effects=_side_effects(m, locked), source=f"propose_frame_edit: selection {selection}", notes=notes,
    )
