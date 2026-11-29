"""
Live acceptance tests for the deterministic model checker (MODEL_CHECK_PLAN.md §7, M4).

Runs only with ``pytest --csi``. Builds a two-story 3D concrete frame in SAP2000 27 and ETABS 23
strictly via raw CSI COM API calls (never via the ecosystem's writers or push_project):
- Seeded version with six errors:
  (1) MC02: coincident joint that duplicates another without connecting
  (2) MC03: joint with no element, no support, and no added mass
  (3) MC05: self-weight multiplier in two dead patterns
  (4) MC06: mass source with element self-mass on and the self-weight pattern included
  (5) MC08: missing ASCE 7-22 §2.3.1 load combination (1.4D omitted)
  (6) MC09: gross stiffness on concrete frames in a model with a lateral load pattern
- Clean version of the same model: zero findings.
- Report export in both Markdown and self-contained HTML, verifying every finding appears in each.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pytest

from struct_agent import check_model, export_model_check_report, import_open_model
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession


def _existing_patterns(m: Any) -> Set[str]:
    out = check(m.LoadPatterns.GetNameList(0, []), "LoadPatterns.GetNameList")
    names = out[-1] if isinstance(out, (list, tuple)) else out
    return {str(x) for x in (names or ())}


def _add_api_combos(
    m: Any,
    *,
    dead_pats: List[str],
    live_pat: str,
    wind_pat: str,
    omit_14d: bool,
) -> None:
    combos: List[Tuple[str, List[Tuple[str, float]]]] = []
    if not omit_14d:
        combos.append(("LC_1.4D", [(dp, 1.4) for dp in dead_pats]))
    combos.extend([
        ("LC_1.2D_1.6L", [(dp, 1.2) for dp in dead_pats] + [(live_pat, 1.6)]),
        ("LC_1.2D_1.0L_pW", [(dp, 1.2) for dp in dead_pats] + [(live_pat, 1.0), (wind_pat, 1.0)]),
        ("LC_1.2D_1.0L_mW", [(dp, 1.2) for dp in dead_pats] + [(live_pat, 1.0), (wind_pat, -1.0)]),
        ("LC_0.9D_pW", [(dp, 0.9) for dp in dead_pats] + [(wind_pat, 1.0)]),
        ("LC_0.9D_mW", [(dp, 0.9) for dp in dead_pats] + [(wind_pat, -1.0)]),
    ])
    for cname, terms in combos:
        check(m.RespCombo.Add(cname, 0), f"RespCombo.Add({cname})")
        for pat, factor in terms:
            check(m.RespCombo.SetCaseList(cname, 0, pat, float(factor)), f"RespCombo.SetCaseList({cname}, {pat})")


def _build_raw_sap2000_frame(m: Any, *, seeded: bool) -> Dict[str, Any]:
    """Build the two-story concrete frame directly through SAP2000 COM calls (units: kN, m)."""
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    check(m.SetMergeTol(1e-5), "SetMergeTol")

    check(m.PropMaterial.SetMaterial("C30", 2), "PropMaterial.SetMaterial(C30)")
    check(m.PropMaterial.SetMPIsotropic("C30", 25_000_000.0, 0.2, 0.0), "PropMaterial.SetMPIsotropic(C30)")
    check(m.PropMaterial.SetWeightAndMass("C30", 1, 24.0), "PropMaterial.SetWeightAndMass(C30)")
    check(m.PropMaterial.SetOConcrete_2("C30", 30_000.0, 30_000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1), "SetOConcrete_2")
    check(m.PropFrame.SetRectangle("RC40", "C30", 0.40, 0.40), "PropFrame.SetRectangle(RC40)")
    if not seeded:
        check(m.PropFrame.SetModifiers("RC40", [1.0, 1.0, 1.0, 1.0, 0.7, 0.7, 1.0, 1.0]), "SetModifiers(RC40)")

    existing_pats = _existing_patterns(m)
    dead_pat = "DEAD" if "DEAD" in existing_pats else "Dead"
    if dead_pat not in existing_pats:
        check(m.LoadPatterns.Add(dead_pat, 1, 1.0, True), f"LoadPatterns.Add({dead_pat})")
    else:
        check(m.LoadPatterns.SetSelfWTMultiplier(dead_pat, 1.0), f"SetSelfWTMultiplier({dead_pat})")
    check(m.LoadPatterns.Add("SDL", 2, 0.0, True), "LoadPatterns.Add(SDL)")
    check(m.LoadPatterns.Add("LIVE", 3, 0.0, True), "LoadPatterns.Add(LIVE)")
    check(m.LoadPatterns.Add("WINDX", 6, 0.0, True), "LoadPatterns.Add(WINDX)")
    dead_pats = [dead_pat, "SDL"]
    if seeded:
        check(m.LoadPatterns.Add("DEAD2", 1, 1.0, True), "LoadPatterns.Add(DEAD2)")
        dead_pats = [dead_pat, "DEAD2", "SDL"]

    pts_xy = [(0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)]
    levels: Dict[int, List[str]] = {0: [], 1: [], 2: []}
    for story_idx, z in ((0, 0.0), (1, 3.5), (2, 7.0)):
        for corner_idx, (x, y) in enumerate(pts_xy, start=1):
            jname = f"N{story_idx}_{corner_idx}"
            check(m.PointObj.AddCartesian(x, y, z, "", jname, "Global", True), f"AddCartesian({jname})")
            if story_idx == 0:
                check(m.PointObj.SetRestraint(jname, [True] * 6), f"SetRestraint({jname})")
            levels[story_idx].append(jname)

    dup_joint = "J_DUP"
    orphan_joint = "J_ORPHAN"
    if seeded:
        check(m.PointObj.AddCartesian(0.0004, 0.0, 3.5, "", dup_joint, "Global", True), f"AddCartesian({dup_joint})")
        check(m.PointObj.AddCartesian(2.5, 2.0, 3.5, "", orphan_joint, "Global", True), f"AddCartesian({orphan_joint})")

    frame_names: List[str] = []
    for st in (0, 1):
        for c_idx in range(4):
            cname = f"C{st + 1}_{c_idx + 1}"
            check(m.FrameObj.AddByPoint(levels[st][c_idx], levels[st + 1][c_idx], "", "RC40", cname), f"AddByPoint({cname})")
            frame_names.append(cname)
    for st in (1, 2):
        for b_idx in range(4):
            bname = f"B{st}_{b_idx + 1}"
            j_start = dup_joint if (seeded and st == 1 and b_idx == 0) else levels[st][b_idx]
            j_end = levels[st][(b_idx + 1) % 4]
            check(m.FrameObj.AddByPoint(j_start, j_end, "", "RC40", bname), f"AddByPoint({bname})")
            frame_names.append(bname)
            check(m.FrameObj.SetLoadDistributed(bname, "SDL", 1, 6, 0.0, 1.0, -5.0, -5.0, "Global", True, False), "SetLoadDist(SDL)")
            check(m.FrameObj.SetLoadDistributed(bname, "LIVE", 1, 6, 0.0, 1.0, -4.0, -4.0, "Global", True, False), "SetLoadDist(LIVE)")

    check(m.PointObj.SetLoadForce(levels[1][0], "WINDX", [10.0, 0.0, 0.0, 0.0, 0.0, 0.0], False, "Global"), "SetLoadForce(W1)")
    check(m.PointObj.SetLoadForce(levels[2][0], "WINDX", [20.0, 0.0, 0.0, 0.0, 0.0, 0.0], False, "Global"), "SetLoadForce(W2)")

    ms_pats = ["SDL", dead_pat] if seeded else ["SDL"]
    ms_sfs = [1.0] * len(ms_pats)
    old_ms = list(check(m.SourceMass.GetNameList(0, []), "SourceMass.GetNameList")[1] or ())
    check(m.SourceMass.SetMassSource("MS1", True, True, True, True, len(ms_pats), ms_pats, ms_sfs), "SetMassSource(MS1)")
    for nm in old_ms:
        if nm != "MS1":
            m.SourceMass.Delete(nm)

    _add_api_combos(m, dead_pats=dead_pats, live_pat="LIVE", wind_pat="WINDX", omit_14d=seeded)
    return {
        "dead_pat": dead_pat,
        "dup_pair": {levels[1][0], dup_joint},
        "orphan": orphan_joint,
        "frames": set(frame_names),
    }


def _etabs_add_joint(m: Any, x: float, y: float, z: float, label: str) -> str:
    out = check(m.PointObj.AddCartesian(x, y, z, "", label, "Global", True), f"AddCartesian({label})")
    return str(out[-1] if isinstance(out, (list, tuple)) else out)


def _etabs_add_frame(m: Any, j1: str, j2: str, sec: str, label: str) -> str:
    out = check(m.FrameObj.AddByPoint(j1, j2, "", sec, label), f"AddByPoint({label})")
    fid = str(out[-1] if isinstance(out, (list, tuple)) else out)
    check(m.FrameObj.SetEndLengthOffset(fid, False, 0.0, 0.0, 0.0), f"SetEndLengthOffset({fid})")
    return fid


def _build_raw_etabs_frame(m: Any, edb_path: Path, *, seeded: bool) -> Dict[str, Any]:
    """Build the two-story concrete frame directly through ETABS COM calls (units: kN, m)."""
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    check(m.SetMergeTol(1e-5), "SetMergeTol")
    check(
        m.Story.SetStories_2(0.0, 2, ["Story1", "Story2"], [3.5, 3.5], [True, False], ["None", "Story1"], [False, False], [0.0, 0.0], [0, 0]),
        "Story.SetStories_2",
    )

    check(m.PropMaterial.SetMaterial("C30", 2), "PropMaterial.SetMaterial(C30)")
    check(m.PropMaterial.SetMPIsotropic("C30", 25_000_000.0, 0.2, 0.0), "PropMaterial.SetMPIsotropic(C30)")
    check(m.PropMaterial.SetWeightAndMass("C30", 1, 24.0), "PropMaterial.SetWeightAndMass(C30)")
    check(m.PropMaterial.SetOConcrete_1("C30", 30_000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1), "SetOConcrete_1")
    check(m.PropFrame.SetRectangle("RC40", "C30", 0.40, 0.40), "PropFrame.SetRectangle(RC40)")
    if not seeded:
        check(m.PropFrame.SetModifiers("RC40", [1.0, 1.0, 1.0, 1.0, 0.7, 0.7, 1.0, 1.0]), "SetModifiers(RC40)")

    existing_pats = _existing_patterns(m)
    dead_pat = "Dead" if "Dead" in existing_pats else "DEAD"
    if dead_pat not in existing_pats:
        check(m.LoadPatterns.Add(dead_pat, 1, 1.0, True), f"LoadPatterns.Add({dead_pat})")
    else:
        check(m.LoadPatterns.SetSelfWTMultiplier(dead_pat, 1.0), f"SetSelfWTMultiplier({dead_pat})")
    live_pat = "Live" if "Live" in existing_pats else "LIVE"
    if live_pat not in existing_pats:
        check(m.LoadPatterns.Add(live_pat, 3, 0.0, True), f"LoadPatterns.Add({live_pat})")
    check(m.LoadPatterns.Add("SDL", 2, 0.0, True), "LoadPatterns.Add(SDL)")
    check(m.LoadPatterns.Add("WINDX", 6, 0.0, True), "LoadPatterns.Add(WINDX)")
    dead_pats = [dead_pat, "SDL"]
    if seeded:
        check(m.LoadPatterns.Add("DEAD2", 1, 1.0, True), "LoadPatterns.Add(DEAD2)")
        dead_pats = [dead_pat, "DEAD2", "SDL"]

    pts_xy = [(0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)]
    levels: Dict[int, List[str]] = {0: [], 1: [], 2: []}
    for st_idx, z in ((0, 0.0), (1, 3.5), (2, 7.0)):
        for c_idx, (x, y) in enumerate(pts_xy, start=1):
            uid = _etabs_add_joint(m, x, y, z, f"N{st_idx}_{c_idx}")
            if st_idx == 0:
                check(m.PointObj.SetRestraint(uid, [True] * 6), f"SetRestraint({uid})")
            levels[st_idx].append(uid)

    dup_uid = _etabs_add_joint(m, 0.0004, 0.0, 3.5, "J_DUP") if seeded else ""
    orphan_uid = _etabs_add_joint(m, 2.5, 2.0, 3.5, "J_ORPHAN") if seeded else ""

    frame_uids: List[str] = []
    for st in (0, 1):
        for c_idx in range(4):
            frame_uids.append(_etabs_add_frame(m, levels[st][c_idx], levels[st + 1][c_idx], "RC40", f"C{st + 1}_{c_idx + 1}"))
    for st in (1, 2):
        for b_idx in range(4):
            j_start = dup_uid if (seeded and st == 1 and b_idx == 0) else levels[st][b_idx]
            j_end = levels[st][(b_idx + 1) % 4]
            bid = _etabs_add_frame(m, j_start, j_end, "RC40", f"B{st}_{b_idx + 1}")
            frame_uids.append(bid)
            check(m.FrameObj.SetLoadDistributed(bid, "SDL", 1, 6, 0.0, 1.0, -5.0, -5.0, "Global", True, False), "SetLoadDist(SDL)")
            check(m.FrameObj.SetLoadDistributed(bid, live_pat, 1, 6, 0.0, 1.0, -4.0, -4.0, "Global", True, False), "SetLoadDist(LIVE)")

    check(m.PointObj.SetLoadForce(levels[1][0], "WINDX", [10.0, 0.0, 0.0, 0.0, 0.0, 0.0], False, "Global"), "SetLoadForce(W1)")
    check(m.PointObj.SetLoadForce(levels[2][0], "WINDX", [20.0, 0.0, 0.0, 0.0, 0.0, 0.0], False, "Global"), "SetLoadForce(W2)")

    db = m.DatabaseTables
    db.CancelTableEditing()
    fields = [
        "Name", "IsDefault", "IncLateral", "IncVertical", "LumpMass",
        "SourceSelf", "SourceAdded", "SourceLoads", "MoveMass",
        "RatioX", "RatioY", "LoadPattern", "Multiplier",
    ]
    rows = [["MS1", "Yes", "Yes", "Yes", "No", "Yes", "Yes", "Yes", "No", "", "", "SDL", "1"]]
    if seeded:
        rows.append(["MS1", "", "", "", "", "", "", "", "", "", "", dead_pat, "1"])
    flat = [cell for row in rows for cell in row]
    check(db.SetTableForEditingArray("Mass Source Definition", 1, fields, len(rows), flat), "SetTableForEditingArray(MassSource)")
    raw = db.ApplyEditedTables(True, 0, 0, 0, 0, "")
    assert raw[-1] == 0 and int(raw[0]) == 0 and int(raw[1]) == 0, f"Mass Source Definition edit failed: {raw}"

    _add_api_combos(m, dead_pats=dead_pats, live_pat=live_pat, wind_pat="WINDX", omit_14d=seeded)
    check(m.File.Save(str(edb_path)), "File.Save(.EDB)")
    return {
        "dead_pat": dead_pat,
        "dup_pair": {levels[1][0], dup_uid},
        "orphan": orphan_uid,
        "frames": set(frame_uids),
    }


def _assert_seeded_findings_and_reports(
    program: str,
    pid: int,
    meta: Dict[str, Any],
    out_dir: Path,
) -> None:
    imp = import_open_model(program, process_id=pid)
    assert imp.ok, imp.error
    proj = imp.data["project"]

    chk = check_model(proj)
    assert chk.ok, chk.error
    report = proj.model_check_report
    assert report is not None

    findings = report.findings
    assert [f.check_id for f in findings] == ["MC02", "MC03", "MC05", "MC06", "MC08", "MC09"]
    by_id = {f.check_id: f for f in findings}

    assert by_id["MC02"].severity == "warning"
    assert {oid for _k, oid in by_id["MC02"].objects} == meta["dup_pair"]

    assert by_id["MC03"].severity == "warning"
    assert by_id["MC03"].objects == [("joint", meta["orphan"])]

    assert by_id["MC05"].severity == "error"
    assert set(by_id["MC05"].objects) == {("load_pattern", meta["dead_pat"]), ("load_pattern", "DEAD2")}

    assert by_id["MC06"].severity == "error"
    assert set(by_id["MC06"].objects) == {("mass_source", "MS1"), ("load_pattern", meta["dead_pat"])}

    assert by_id["MC08"].severity == "warning"
    assert "1.4D" in by_id["MC08"].message

    assert by_id["MC09"].severity == "warning"
    assert {oid for _k, oid in by_id["MC09"].objects} == meta["frames"]

    md_path = out_dir / f"{program}_seeded_report.md"
    html_path = out_dir / f"{program}_seeded_report.html"
    assert export_model_check_report(proj, md_path, "markdown").ok
    assert export_model_check_report(proj, html_path, "html").ok

    md_text = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")
    assert "<script" not in html_text.lower()
    rr = report.read_report
    for text in (md_text, html_text):
        flat = " ".join(text.split())  # long text is wrapped at spaces
        assert max(len(line) for line in text.splitlines()) <= 400
        for f in findings:
            assert f.check_id in text
            if text is md_text:
                assert f.message in flat
            for kind, oid in f.objects:
                assert rr.format_object(kind, oid) in flat
        assert "coincident_tolerance" in text
        assert "combination_factor_tolerance" in text


@pytest.mark.live
def test_sap2000_live_model_check_seeded_and_clean(tmp_path: Path) -> None:
    before = program_pids(Sap2000LiveSession.IMAGE_NAME)
    sess = Sap2000LiveSession(model_dir=tmp_path / "sap_mc_live")
    sess.start(visible=False)
    try:
        pid = sess._pid
        seeded_meta = _build_raw_sap2000_frame(sess._model, seeded=True)
        _assert_seeded_findings_and_reports("sap2000", pid, seeded_meta, tmp_path)

        _build_raw_sap2000_frame(sess._model, seeded=False)
        imp_clean = import_open_model("sap2000", process_id=pid)
        assert imp_clean.ok, imp_clean.error
        chk_clean = check_model(imp_clean.data["project"])
        assert chk_clean.ok, chk_clean.error
        assert imp_clean.data["project"].model_check_report.findings == []
    finally:
        sess.close()
        for pid in program_pids(Sap2000LiveSession.IMAGE_NAME) - before:
            kill_process_tree(pid)


@pytest.mark.live
def test_etabs_live_model_check_seeded_and_clean(tmp_path: Path) -> None:
    before = program_pids(EtabsLiveSession.IMAGE_NAME)
    etabs_dir = tmp_path / "etabs_mc_live"
    etabs_dir.mkdir(parents=True, exist_ok=True)
    sess = EtabsLiveSession(model_dir=etabs_dir)
    sess.start(visible=False)
    try:
        pid = sess._pid
        seeded_meta = _build_raw_etabs_frame(sess._model, etabs_dir / "seeded.EDB", seeded=True)
        _assert_seeded_findings_and_reports("etabs", pid, seeded_meta, tmp_path)

        _build_raw_etabs_frame(sess._model, etabs_dir / "clean.EDB", seeded=False)
        imp_clean = import_open_model("etabs", process_id=pid)
        assert imp_clean.ok, imp_clean.error
        chk_clean = check_model(imp_clean.data["project"])
        assert chk_clean.ok, chk_clean.error
        assert imp_clean.data["project"].model_check_report.findings == []
    finally:
        sess.close()
        for pid in program_pids(EtabsLiveSession.IMAGE_NAME) - before:
            kill_process_tree(pid)
