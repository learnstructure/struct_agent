"""
The load, case, and combination calls of the fake ``SapModel`` (MODEL_EDITS_PLAN.md E3), mixed into
``edit_fakes.FakeModel``. Behaviour as probed in SAP2000 27.1.0 and ETABS 23.3.2 on 2 December 2026:

- ``LoadPatterns.Add(name, type, sw, True)`` adds the linear static case ``name`` with the load (Load, name, 1); an
  existing name (any letter case) or a type outside 1 to 39 returns 1. ``LoadPatterns.Delete`` returns 1 while a
  case's loads name the pattern (API page) and deletes the pattern's object loads with it.
- ``LoadCases.Delete`` and ``RespCombo.Delete`` delete a case or combination that a combination names, returning 0.
- ``SetCaseList`` changes a term in place and adds a new one at the end; a name that is no case or combination
  returns 1. ``DeleteCase`` keeps the order of the others.
- Distributed loads: values in [F/L] of the present units; SAP2000 reads the Global system back as 'GLOBAL', ETABS as
  'Global'; ETABS stores a Z load (6) as gravity (10) with the opposite sign. An object load on a locked model is
  refused (return 1, as the frame assignments of P3a-1).
- Mass sources: SAP2000 ``SourceMass``; ETABS has no such object, only the table 'Mass Source Definition' (field
  LoadPattern only when a mass source takes loads). ``AreaObj.GetLoadUniform`` of group ALL returns 1 when the model
  has no area object (probe 3). Design combinations: SAP2000 ``Design*.GetCombo*``; ETABS the
  tables '... Design Load Combination Data' (field ComboName), listed as available only when they have rows.
- ETABS ``RespCombo.GetCaseList_1`` gives each term's mode (0: the whole case). The table 'Load Combination
  Definitions' (ETABS 23.3.2, probe of 5 December 2026 cited in ``struct_link.backends.csi.etabs.api_combinations``)
  has the fields Name, Type, IsAuto, LoadName, and SF; the first row of a combination states its Type and IsAuto
  ('Yes' for a combination in ``auto_combos``, which the design generated), its other rows leave them blank.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

LENGTH_PER_M = {6: 1.0, 5: 1000.0}
CASE_TYPES = {"LinearStatic": 1, "NonlinearStatic": 2, "Modal": 3, "ResponseSpectrum": 4, "LinearHistory": 5}
SAP2000_DESIGN = ("DesignConcrete.GetComboStrength", "DesignSteel.GetComboStrength", "DesignSteel.GetComboDeflection",
                  "DesignAluminum.GetComboStrength", "DesignAluminum.GetComboDeflection",
                  "DesignColdFormed.GetComboStrength", "DesignColdFormed.GetComboDeflection")
ETABS_DESIGN = ("Concrete Frame Design Load Combination Data", "Shear Wall Design Load Combination Data",
                "Concrete Slab Design Load Combination Data", "Steel Design Load Combination Data",
                "Composite Beam Design Load Combination Data", "Composite Column Design Load Combination Data")


class _Obj:
    pass


class _LoadApi:
    """Patterns, cases, combinations, frame distributed loads, and the users of an item (E3 / Part 0)."""

    def _init_loads(self) -> None:
        self.etabs = self.name.lower().endswith(".edb")
        self.patterns: Dict[str, Tuple[int, float]] = {"DEAD": (1, 1.0), "EQX": (5, 0.0)}
        self.selected_patterns: List[str] = ["DEAD"]  # deliberately omits newly added patterns until selected
        self.case_types: Dict[str, str] = {"DEAD": "LinearStatic", "MODAL": "Modal", "EQX": "LinearStatic",
                                           "RSX": "ResponseSpectrum"}
        self.static: Dict[str, List[Tuple[str, str, float]]] = {"DEAD": [("Load", "DEAD", 1.0)],
                                                                 "EQX": [("Load", "EQX", 1.0)]}
        self.modal_loads: List[str] = []                      # patterns named by the loads of MODAL (eigen)
        self.combos: Dict[str, Dict[str, Any]] = {}           # name -> {"type": code, "terms": [(kind, name, sf)]}
        self.auto_combos: set = set()                         # combinations the design generated (IsAuto = Yes)
        self.dist: List[Dict[str, Any]] = []                  # distributed loads, values in kN/m
        self.point_loads: List[Tuple[str, str]] = []          # (frame, pattern)
        self.frame_gravity: List[Tuple[str, str]] = []        # (frame, pattern)
        self.joint_loads: List[Tuple[str, str]] = []          # (joint, pattern)
        self.joint_displ: List[Tuple[str, str]] = []          # (joint, pattern)
        self.area_loads: List[Tuple[str, str]] = []           # (area, pattern)
        self.area_to_frame: List[Tuple[str, str]] = []        # (area, pattern)
        self.notional: List[Tuple[str, str]] = []             # (notional_pattern, base_pattern)
        self.shell_load_sets: List[Tuple[str, str]] = []      # (set_name, pattern)
        self.pdelta_patterns: List[str] = []
        self.auto_codes: Dict[str, str] = {}
        self.areas: List[str] = []                            # area objects (none: area load reads return 1)
        self.mass_sources: Dict[str, List[str]] = {"MSSSRC1": []}
        self.design: Dict[str, List[str]] = {k: [] for k in (ETABS_DESIGN if self.etabs else SAP2000_DESIGN)}
        self.section_mods: Dict[str, List[float]] = {}
        self.extra_tables: Dict[str, Tuple[List[str], List[List[Any]]]] = {}
        self.unreadable_fields: set = set()
        self.unreadable_rows: set = set()
        self.omit_pattern_field: set = set()
        self.fail_get_selected_patterns: bool = False
        self.fail_select_patterns: bool = False

    def _build_load_api(self) -> None:
        fake = self
        lp = self.LoadPatterns = _Obj()
        lp.GetNameList = lambda n, names: [len(fake.patterns), list(fake.patterns), 0]
        lp.GetLoadType = lambda name, t: [fake.patterns[name][0], 0]
        lp.GetSelfWTMultiplier = lambda name, x: [fake.patterns[name][1], 0]
        lp.GetAutoSeismicCode = lambda name, c="": [fake.auto_codes[name] if name in fake.auto_codes else "", 0]
        lp.GetAutoWindCode = lambda name, c="": [fake.auto_codes[name] if name in fake.auto_codes else "", 0]
        lp.GetAutoWaveCode = lambda name, c="": [fake.auto_codes[name] if name in fake.auto_codes else "", 0]
        lp.Add = lambda name, code, sw=0.0, add_case=True: fake._add_pattern(name, code, sw, add_case)
        lp.Delete = lambda name: fake._delete_pattern(name)
        lc = self.LoadCases
        lc.GetNameList = lambda n, names: [len(fake.case_types), list(fake.case_types), 0]
        lc.GetTypeOAPI = lambda name, a, b: [CASE_TYPES[fake.case_types[name]], 0, 0]
        lc.GetTypeOAPI_1 = lambda name, *a: [CASE_TYPES[fake.case_types[name]], 1, 0, 0, 0, 0]
        lc.Delete = lambda name: fake._delete_case(name)
        lc.StaticLinear = _Obj()
        lc.StaticLinear.GetLoads = lambda case, *a: fake._static_loads(case)
        lc.StaticLinear.SetLoads = lambda case, n, t, names, sf: fake._set_static(case, t, names, sf)
        lc.ModalEigen = _Obj()
        lc.ModalEigen.GetLoads = lambda case, *a: [len(fake.modal_loads), ["Load"] * len(fake.modal_loads),
                                                   list(fake.modal_loads), [99.0] * len(fake.modal_loads),
                                                   [False] * len(fake.modal_loads), 0]
        rc = self.RespCombo
        rc.GetNameList = lambda *a: [len(fake.combos), list(fake.combos), 0]
        rc.GetTypeOAPI = lambda name, t: [fake.combos[name]["type"], 0]
        rc.GetCaseList = lambda name, *a: fake._case_list(name)
        rc.GetCaseList_1 = lambda name, *a: fake._case_list_1(name)
        rc.Add = lambda name, code: fake._add_combo(name, code)
        rc.SetCaseList = lambda name, kind, cname, sf: fake._set_term(name, kind, cname, sf)
        rc.DeleteCase = lambda name, kind, cname: fake._delete_term(name, kind, cname)
        rc.Delete = lambda name: fake._delete_combo(name)
        fo = self.FrameObj
        fo.GetLoadDistributed = lambda name, *a: fake._get_dist(name, a[-1])
        fo.SetLoadDistributed = lambda name, pat, typ, d, d1, d2, v1, v2, cs="Global", rel=True, rep=True, item=0: (
            fake._set_dist(name, pat, typ, d, d1, d2, v1, v2, cs, rel, rep))
        fo.DeleteLoadDistributed = lambda name, pat, item=0: fake._delete_dist(name, pat)
        fo.GetLoadPoint = lambda name, *a: fake._object_loads(fake.point_loads, 9)
        self.PointObj = _Obj()
        self.PointObj.GetNameList = lambda n, names: [6, [str(k) for k in range(1, 7)], 0]
        self.PointObj.GetLoadForce = lambda name, *a: fake._object_loads(fake.joint_loads, 11)
        self.AreaObj = _Obj()
        self.AreaObj.GetNameList = lambda n, names: [len(fake.areas), list(fake.areas), 0]
        self.AreaObj.GetLoadUniform = lambda name, *a: (
            fake._object_loads(fake.area_loads, 6) if fake.areas else [0, [], [], [], [], [], 1])
        self.PropFrame.GetModifiers = lambda name, values: [
            list(fake.section_mods[name]) if name in fake.section_mods else [1.0] * 8, 0]
        self.DatabaseTables = _Obj()
        self.DatabaseTables.GetLoadPatternsSelectedForDisplay = lambda *a: (
            [0, [], 1] if fake.fail_get_selected_patterns
            else [len(fake.selected_patterns), list(fake.selected_patterns), 0])
        self.DatabaseTables.SetLoadPatternsSelectedForDisplay = lambda pats: fake._set_selected_patterns(pats)
        self.DatabaseTables.GetAvailableTables = lambda *a: fake._available_tables()
        self.DatabaseTables.GetAllFieldsInTable = lambda key, *a: fake._all_fields(key)
        self.DatabaseTables.GetTableForDisplayArray = lambda key, *a: fake._table(key)
        if not self.etabs:
            self.SourceMass = _Obj()
            self.SourceMass.GetNameList = lambda n, names: [len(fake.mass_sources), list(fake.mass_sources), 0]
            self.SourceMass.GetMassSource = lambda ms, *a: [False, False, bool(fake.mass_sources[ms]), True,
                                                            len(fake.mass_sources[ms]), list(fake.mass_sources[ms]),
                                                            [1.0] * len(fake.mass_sources[ms]), 0]
            for key in SAP2000_DESIGN:
                obj, call = key.split(".")
                if not hasattr(self, obj):
                    setattr(self, obj, _Obj())
                setattr(getattr(self, obj), call, lambda n, names, k=key: [len(fake.design[k]), list(fake.design[k]), 0])

    # ── patterns and cases ──
    def _set_selected_patterns(self, pats: Any) -> int:
        if self.fail_select_patterns:
            return 1
        self.selected_patterns = [str(p) for p in pats if p]
        return 0

    def _add_pattern(self, name: str, code: int, sw: float, add_case: bool) -> int:
        self.changes.append(("LoadPatterns.Add", name, code, sw, add_case))
        if any(p.casefold() == name.casefold() for p in self.patterns) or not 1 <= code <= 39:
            return 1
        self.patterns[name] = (int(code), float(sw))
        if add_case:
            self.case_types[name] = "LinearStatic"
            self.static[name] = [("Load", name, 1.0)]
            self.status[name] = 1
        return 0

    def _delete_pattern(self, name: str) -> int:
        self.changes.append(("LoadPatterns.Delete", name))
        if any(n == name for loads in self.static.values() for _, n, _ in loads) or len(self.patterns) == 1:
            return 1  # Delete_{Load_Pattern}.htm: refused while an analysis case names it
        del self.patterns[name]
        self.dist = [x for x in self.dist if x["pattern"] != name]
        for store in ("point_loads", "frame_gravity", "joint_loads", "joint_displ", "area_loads", "area_to_frame"):
            setattr(self, store, [x for x in getattr(self, store) if x[1] != name])
        return 0

    def _delete_case(self, name: str) -> int:
        self.changes.append(("LoadCases.Delete", name))
        if name not in self.case_types:
            return 1
        del self.case_types[name]
        self.static.pop(name)
        self.status.pop(name)
        return 0

    def _static_loads(self, case: str) -> List[Any]:
        loads = self.static[case]
        return [len(loads), [t for t, _, _ in loads], [n for _, n, _ in loads], [s for _, _, s in loads], 0]

    def _set_static(self, case: str, types: Any, names: Any, sfs: Any) -> int:
        self.changes.append(("StaticLinear.SetLoads", case, list(names), list(sfs)))
        if any(t == "Load" and n not in self.patterns for t, n in zip(types, names)):
            return 1
        self.static[case] = [(t, n, float(s)) for t, n, s in zip(types, names, sfs)]
        return 0

    # ── combinations ──
    def _case_list(self, name: str) -> List[Any]:
        if name not in self.combos:
            return [0, [], [], [], 1]
        terms = self.combos[name]["terms"]
        return [len(terms), [k for k, _, _ in terms], [n for _, n, _ in terms], [s for _, _, s in terms], 0]

    def _case_list_1(self, name: str) -> List[Any]:
        n, kinds, names, sfs, ret = self._case_list(name)
        return [n, kinds, names, [0] * n, sfs, ret]

    def _combination_rows(self) -> List[List[Any]]:
        types = {0: "Linear Add", 1: "Envelope", 2: "Absolute Add", 3: "SRSS", 4: "Range Add"}
        rows = []
        for name, combo in self.combos.items():
            for i, (_, cname, sf) in enumerate(combo["terms"]):
                first = i == 0
                rows.append([name, types[combo["type"]] if first else None,
                             ("Yes" if name in self.auto_combos else "No") if first else None, cname, f"{sf:g}"])
        return rows

    def _add_combo(self, name: str, code: int) -> int:
        self.changes.append(("RespCombo.Add", name, code))
        if any(n.casefold() == name.casefold() for n in list(self.combos) + list(self.case_types)):
            return 1
        self.combos[name] = {"type": int(code), "terms": []}
        return 0

    def _set_term(self, name: str, kind: int, cname: str, sf: float) -> List[Any]:
        self.changes.append(("RespCombo.SetCaseList", name, kind, cname, sf))
        if cname not in (self.case_types if kind == 0 else self.combos):
            return [kind, 1]
        terms = self.combos[name]["terms"]
        for i, (k, n, _) in enumerate(terms):
            if (k, n) == (kind, cname):
                terms[i] = (kind, cname, float(sf))
                return [kind, 0]
        terms.append((kind, cname, float(sf)))
        return [kind, 0]

    def _delete_term(self, name: str, kind: int, cname: str) -> int:
        self.changes.append(("RespCombo.DeleteCase", name, kind, cname))
        self.combos[name]["terms"] = [t for t in self.combos[name]["terms"] if (t[0], t[1]) != (kind, cname)]
        return 0

    def _delete_combo(self, name: str) -> int:
        self.changes.append(("RespCombo.Delete", name))
        return 0 if self.combos.pop(name, None) is not None else 1

    # ── frame distributed loads ──
    def _line_factor(self) -> float:
        return 1.0 / LENGTH_PER_M[self.present]  # present-unit value per kN/m

    def _get_dist(self, name: str, item: int) -> List[Any]:
        rows = [x for x in self.dist if item == 1 or x["frame"] == name]
        f = self._line_factor()
        cols = [[x["frame"] for x in rows], [x["pattern"] for x in rows], [x["type"] for x in rows],
                [x["csys"] for x in rows], [x["dir"] for x in rows], [x["rd1"] for x in rows],
                [x["rd2"] for x in rows], [x["rd1"] * 6.0 for x in rows], [x["rd2"] * 6.0 for x in rows],
                [x["v1"] * f for x in rows], [x["v2"] * f for x in rows]]
        return [len(rows), *cols, 0]

    def _set_dist(self, name: str, pat: str, typ: int, d: int, d1: float, d2: float, v1: float, v2: float, cs: str,
                  rel: bool, rep: bool) -> int:
        self.changes.append(("SetLoadDistributed", name, pat, d, v1, v2, rep))
        if self.locked or pat not in self.patterns or not rel:
            return 1
        if rep:
            self.dist = [x for x in self.dist if not (x["frame"] == name and x["pattern"] == pat)]
        if cs.casefold() == "global":
            cs = "Global" if self.etabs else "GLOBAL"
        if self.etabs and d == 6:  # ETABS stores a Z load as gravity with the opposite sign
            d, v1, v2 = 10, -v1, -v2
        f = self._line_factor()
        self.dist.append({"frame": name, "pattern": pat, "type": typ, "csys": cs, "dir": d, "rd1": d1, "rd2": d2,
                          "v1": v1 / f, "v2": v2 / f})
        return 0

    def _delete_dist(self, name: str, pat: str) -> int:
        self.changes.append(("DeleteLoadDistributed", name, pat))
        if self.locked:
            return 1
        self.dist = [x for x in self.dist if not (x["frame"] == name and x["pattern"] == pat)]
        return 0

    @staticmethod
    def _object_loads(store: List[Tuple[str, str]], width: int) -> List[Any]:
        """``[n, objects, patterns, <width - 3 more arrays>, 0]`` of a Get*Load call on group ALL."""
        n = len(store)
        return [n, [o for o, _ in store], [p for _, p in store]] + [[0] * n] * (width - 3) + [0]

    # ── database tables (SAP2000 and ETABS) ──
    def _table_data(self, key: str) -> Tuple[List[str], List[List[Any]]]:
        sel = set(self.selected_patterns)
        if self.etabs:
            if key == "Load Pattern Definitions":
                return ["Name", "Type"], [[p, str(t)] for p, (t, _) in self.patterns.items()]
            if key == "Load Pattern Definitions - Auto Notional Loads":
                return ["LoadPattern", "BasePattern"], [[n, b] for n, b in self.notional]
            if key == "Frame Loads Assignments - Distributed":
                return ["UniqueName", "LoadPattern"], [
                    [x["frame"], x["pattern"]] for x in self.dist if x["pattern"] in sel]
            if key == "Frame Loads Assignments - Point":
                return ["UniqueName", "LoadPattern"], [[o, p] for o, p in self.point_loads if p in sel]
            if key == "Joint Loads Assignments - Force":
                return ["UniqueName", "LoadPattern"], [[o, p] for o, p in self.joint_loads if p in sel]
            if key == "Joint Loads Assignments - Ground Displacement":
                return ["UniqueName", "LoadPattern"], [[o, p] for o, p in self.joint_displ if p in sel]
            if key == "Area Load Assignments - Uniform":
                return ["UniqueName", "LoadPattern"], [[o, p] for o, p in self.area_loads if p in sel]
            if key == "Shell Uniform Load Sets":
                return ["Name", "LoadPattern"], [[s, p] for s, p in self.shell_load_sets]
            if key == "P-Delta Option Definition":
                return ["LoadPattern"], [[p] for p in self.pdelta_patterns]
            if key == "Mass Source Definition":
                loads = any(self.mass_sources.values())
                fields = ["Name", "IsDefault", "SourceLoads"] + (["LoadPattern", "Multiplier"] if loads else [])
                rows = [[ms, "Yes", "Yes" if pats else "No"] + ([pat or "", "1"] if loads else [])
                        for ms, pats in self.mass_sources.items() for pat in pats or [None]]
                return fields, rows
            if key in self.design:
                return ["ComboType", "ComboName"], [["Strength", c] for c in self.design[key]]
            if key == "Load Combination Definitions":
                return ["Name", "Type", "IsAuto", "LoadName", "SF"], self._combination_rows()
        else:
            if key == "Load Pattern Definitions":
                has_not = bool(self.notional)
                fields = ["LoadPat", "DesignType", "SelfWtMult"] + (["NotBasePat"] if has_not else [])
                not_map = {n: b for n, b in self.notional}
                rows = [[p, str(t), str(sw)] + ([not_map[p] if p in not_map else ""] if has_not else [])
                        for p, (t, sw) in self.patterns.items()]
                return fields, rows
            if key == "Frame Loads - Distributed":
                return ["Frame", "LoadPat"], [[x["frame"], x["pattern"]] for x in self.dist if x["pattern"] in sel]
            if key == "Frame Loads - Point":
                return ["Frame", "LoadPat"], [[o, p] for o, p in self.point_loads if p in sel]
            if key == "Frame Loads - Gravity":
                return ["Frame", "LoadPat"], [[o, p] for o, p in self.frame_gravity if p in sel]
            if key == "Joint Loads - Force":
                return ["Joint", "LoadPat"], [[o, p] for o, p in self.joint_loads if p in sel]
            if key == "Joint Loads - Ground Displacement":
                return ["Joint", "LoadPat"], [[o, p] for o, p in self.joint_displ if p in sel]
            if key == "Area Loads - Uniform":
                return ["Area", "LoadPat"], [[o, p] for o, p in self.area_loads if p in sel]
            if key == "Area Loads - Uniform To Frame":
                return ["Area", "LoadPat"], [[o, p] for o, p in self.area_to_frame if p in sel]
        if key in self.extra_tables:
            return self.extra_tables[key]
        return [], []

    def _available_tables(self) -> List[Any]:
        if self.etabs:
            keys = ["Load Pattern Definitions", "Mass Source Definition"]
            if self.notional:
                keys.append("Load Pattern Definitions - Auto Notional Loads")
            if self.dist:
                keys.append("Frame Loads Assignments - Distributed")
            if self.point_loads:
                keys.append("Frame Loads Assignments - Point")
            if self.joint_loads:
                keys.append("Joint Loads Assignments - Force")
            if self.joint_displ:
                keys.append("Joint Loads Assignments - Ground Displacement")
            if self.area_loads:
                keys.append("Area Load Assignments - Uniform")
            if self.shell_load_sets:
                keys.append("Shell Uniform Load Sets")
            if self.pdelta_patterns:
                keys.append("P-Delta Option Definition")
            keys += [k for k in ETABS_DESIGN if self.design[k]]
            if self.combos:
                keys.append("Load Combination Definitions")
        else:
            keys = ["Load Pattern Definitions"]
            if self.dist:
                keys.append("Frame Loads - Distributed")
            if self.point_loads:
                keys.append("Frame Loads - Point")
            if self.frame_gravity:
                keys.append("Frame Loads - Gravity")
            if self.joint_loads:
                keys.append("Joint Loads - Force")
            if self.joint_displ:
                keys.append("Joint Loads - Ground Displacement")
            if self.area_loads:
                keys.append("Area Loads - Uniform")
            if self.area_to_frame:
                keys.append("Area Loads - Uniform To Frame")
        keys += [k for k in self.extra_tables if k not in keys]
        return [len(keys), keys, keys, [0] * len(keys), 0]

    def _all_fields(self, key: str) -> List[Any]:
        if key in self.unreadable_fields:
            return [1, 0, [], [], [], [], [], 1]
        fields, _ = self._table_data(key)
        return [1, len(fields), fields, fields, fields, [""] * len(fields), [True] * len(fields), 0]

    def _table(self, key: str) -> List[Any]:
        if key in self.unreadable_rows:
            return [[], 1, [], 0, [], 1]
        fields, rows = self._table_data(key)
        if key in self.omit_pattern_field:
            drop = {"LoadPat", "NotBasePat", "LoadPattern", "BasePattern"}
            keep_idx = [i for i, f in enumerate(fields) if f not in drop]
            fields = [fields[i] for i in keep_idx]
            rows = [[r[i] for i in keep_idx] for r in rows]
        return [[], 1, fields, len(rows), [v for r in rows for v in r], 0]
