"""Read/compare final deliverables against current implementation and install."""
import ast
import hashlib
import json
import os
import sys
import time
import zipfile
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__),".."))
OUT = os.path.join(ROOT,"output","mos_logic")
sys.path[:0] = [ROOT,os.path.join(ROOT,"tests"),os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import pya
from PyQt5.QtWidgets import QApplication
from components.logic_circuits import KINDS,circuit
from components.mos_logic import MOSLogic
from test_mos_logic import verify_layout
import nanodevice_toolkit as gui

app = QApplication.instance() or QApplication([])
report = dict(functions=[],installation=[],checks={})
expected = {f+"_"+k for f in ("nmos","cmos") for k in KINDS}
assert len(expected) == 18
assert {t.key for t in gui.MOS_LOGIC_TOOLS} == expected
assert len({t.pcell_name for t in gui.MOS_LOGIC_TOOLS}) == 18
report["checks"]["eighteen_independent_functions_and_pcells"] = True

launched = []
class CaptureDialog:
    def __init__(self,tools):
        launched.extend(t.key for t in tools)
    def exec_(self):
        return 0
original = gui.ToolkitDialog
try:
    gui.ToolkitDialog = CaptureDialog
    gui.launch_toolkit_dialog()
finally:
    gui.ToolkitDialog = original
assert expected <= set(launched)
report["checks"]["all_functions_in_launch_entrypoint"] = True

manifest = json.load(open(os.path.join(OUT,"manifest.json"),encoding="utf-8"))
assert {m["key"] for m in manifest["modules"]} == expected
saved = {m["key"]:m for m in manifest["modules"]}

def mask(cell,layout,number):
    return pya.Region(cell.begin_shapes_rec(layout.layer(number,0))).merged()

for tool in gui.MOS_LOGIC_TOOLS:
    started = time.time()
    family,kind = tool.key.split("_",1)
    params = {p.key:p.default for p in tool.params if p.key != "cell_name"}
    device = MOSLogic(family=family,kind=kind,**params)
    layout = pya.Layout()
    layout.dbu = .001
    cell = device.create_cell(layout)
    verify_layout(layout,cell,device)
    assert device.layout_quality["off_center_contact_exits"] == 0
    assert device.layout_quality["pad_access_violations"] == 0
    assert device.layout_quality["floating_conductor_islands"] == 0
    # Validate electrical/pad invariants against the saved physical GDS too.
    flat = pya.Layout()
    flat.read(os.path.join(OUT,saved[tool.key]["gds"]))
    verify_layout(flat,flat.top_cell(),device)
    used = {flat.get_info(i).layer for i in flat.layer_indexes() if not flat.top_cell().shapes(i).is_empty()}
    assert used == ({11,12,13,15} if family == "nmos" else {11,12,13,14,15,16})
    for number in used:
        assert (mask(cell,layout,number)^mask(flat.top_cell(),flat,number)).is_empty(),(tool.key,number,"stale GDS")
    for number in (11,15,16) if family == "cmos" else (11,15):
        assert mask(flat.top_cell(),flat,number).space_check(1999).is_empty(),(tool.key,number,"physical spacing")
    spec = circuit(kind)
    assert set(device.pad_bounds) == set(spec.ports)
    x0,y0,x1,y1 = device.core_bounds
    pads = device.pad_bounds
    for net in spec.inputs:
        assert abs(pads[net][2]-(x0-4)) < .001
    for net in spec.outputs:
        assert abs(pads[net][0]-(x1+4)) < .001
    for net in ("VDD","VSS"):
        assert abs(pads[net][3]-pads[net][1]-16) < .001
    if family == "nmos":
        assert device.load_type == "diode_nmos" and device.load_ratio == 4.
        assert device.load_width_ratio == .5
        assert device.load_overlay_margin == 2.
        assert len(device.load_openings) == len(spec.stages)
        assert device.route_refinement["after"]["short_jogs"] == 0
        assert not device.resistors and not device.resistor_centerlines
        assert len([m for m in device.mos if m.role == "load"]) == len(spec.stages)
        assert len(device.load_sizing) == len(spec.stages)
        for size in device.load_sizing.values():
            assert abs(size["effective_ratio"]-4.) < .01
            assert abs(size["actual_width_ratio"]-.5) < .001
    else:
        assert not device.resistors
        assert {m.polarity for m in device.mos} == {"n","p"}
    editable = pya.Layout()
    editable.read(os.path.join(OUT,saved[tool.key]["editable_oas"]))
    instance = next(editable.cell("TOP").each_inst())
    assert instance.is_pcell()
    assert instance.cell.pcell_declaration().name() == tool.pcell_name
    for number in used:
        assert (mask(editable.cell("TOP"),editable,number)^mask(cell,layout,number)).is_empty(),(tool.key,number,"OAS differs")
    entry = dict(key=tool.key,transistor_count=len(device.mos),load_count=len(device.resistors)+sum(m.role == "load" for m in device.mos),
                 load_type=getattr(device,"load_type",None),load_sizing=device.load_sizing,
                 bbox_um=[cell.dbbox().width(),cell.dbbox().height()],
                 internal_rotations=getattr(device,"stage_orientations",[0]*len(spec.stages)),
                 current_geometry_matches_gds_and_oas=True,extracted_connectivity=True,
                 four_sided_pads=True,physical_spacing=True,editable_pcell=True,
                 seconds=round(time.time()-started,2))
    report["functions"].append(entry)
    print("PASS current/source/GDS/OAS",tool.key,entry["bbox_um"],entry["seconds"],flush=True)

for kind in KINDS:
    key = "nmos_"+kind
    params = {p.key:p.default for p in gui.MOS_LOGIC_TOOLS[next(i for i,t in enumerate(gui.MOS_LOGIC_TOOLS) if t.key == key)].params if p.key != "cell_name"}
    device = MOSLogic(family="nmos",kind=kind,**dict(params,load_type="resistor"))
    source = pya.Layout();source.dbu = .001
    cell = device.create_cell(source)
    flat = pya.Layout();flat.read(os.path.join(OUT,"resistor",key+".gds"))
    verify_layout(flat,flat.top_cell(),device)
    assert device.route_refinement["after"]["short_jogs"] == 0
    assert device.layout_quality["off_center_contact_exits"] == 0
    assert device.layout_quality["pad_access_violations"] == 0
    assert device.layout_quality["floating_conductor_islands"] == 0
    editable = pya.Layout();editable.read(os.path.join(OUT,"resistor",key+"_editable.oas"))
    inst = next(editable.cell("TOP").each_inst())
    assert inst.is_pcell() and inst.pcell_parameter("load_type") == "resistor"
    for number in (11,12,13,15):
        assert (mask(cell,source,number)^mask(flat.top_cell(),flat,number)).is_empty(),(key,"stale resistor GDS")
        assert (mask(cell,source,number)^mask(editable.cell("TOP"),editable,number)).is_empty(),(key,"stale resistor OAS")
    print("PASS optional resistor/source/GDS/OAS",key,flush=True)

install_root = os.path.join(os.environ["USERPROFILE"],"KLayout","salt","nanodevice-toolkit")
for item in json.load(open(os.path.join(OUT,"install_report.json"),encoding="utf-8-sig")):
    relative = item["file"]
    source = os.path.join(ROOT,"lymtoolkit","toolkit",relative) if relative.startswith("nanodevice-toolkit") else os.path.join(ROOT,relative)
    target = os.path.join(install_root,relative)
    a = hashlib.sha256(open(source,"rb").read()).hexdigest()
    b = hashlib.sha256(open(target,"rb").read()).hexdigest()
    assert a == b,(relative,"installed file differs")
    report["installation"].append(dict(file=relative,sha256=a))
assert len(report["installation"]) >= 23
with zipfile.ZipFile(os.path.join(OUT,"mos_logic_modules.zip")) as archive:
    assert archive.testzip() is None
    for item in saved.values():
        for key in ("gds","editable_oas","preview"):
            filename = item[key]
            assert archive.read(filename) == open(os.path.join(OUT,filename),"rb").read()
    for kind in KINDS:
        for suffix in (".gds","_editable.oas"):
            filename = "resistor/nmos_"+kind+suffix
            assert archive.read(filename) == open(os.path.join(OUT,filename),"rb").read()
    for filename in ("load_drain_opening_v9.png","pad_route_fixes_v9.png","xor_alignment_v9.png",
                     "nmos_pad_route_defaults_v9.png","nmos_resistor_defaults_v9.png",
                     "cmos_layout_sheet.png","pad_route_comparison_v9.json","pad_route_comparison_v9.csv",
                     "load_sizing.csv","verification.xml"):
        assert archive.read(filename) == open(os.path.join(OUT,filename),"rb").read(),(filename,"stale bundle item")
modes = json.load(open(os.path.join(OUT,"load_modes_verification.json"),encoding="utf-8"))
assert {(m["key"],m["load_type"]) for m in modes} == {("nmos_"+k,t) for k in KINDS for t in ("diode_nmos","resistor")}
assert all(m["physical_connectivity"] and m["physical_dimensions"] and m["editable_oas_roundtrip"] for m in modes)
assert all(m["quality"]["short_jogs"] == 0 for m in modes)
assert sum(len(m["openings"]) for m in modes if m["load_type"] == "diode_nmos") == 55
report["checks"]["both_load_modes_no_short_jogs"] = True
report["checks"]["fifty_five_direct_load_openings_with_two_micron_overlay"] = True
report["checks"]["both_load_modes_all_nmos_functions"] = True
report["checks"]["all_twenty_seven_default_contact_exits_centred"] = True
report["checks"]["all_twenty_seven_pad_accesses_and_conductor_islands_checked"] = True
varied = json.load(open(os.path.join(OUT,"load_parameter_verification.json"),encoding="utf-8"))
assert {m["key"] for m in varied} == {"nmos_"+k for k in KINDS}
assert all(m["ratio"] == 8. and m["width_ratio"] == .3 and m["physical_connectivity"] and m["physical_dimensions"] for m in varied)
report["checks"]["adjustable_width_and_beta_all_nmos_functions"] = True
report["checks"]["installation_hashes_match"] = True
report["checks"]["bundle_contains_current_deliverables"] = True
suite = ET.parse(os.path.join(OUT,"verification.xml")).find("testsuite")
assert int(suite.get("tests")) >= 90 and suite.get("failures") == suite.get("errors") == "0"
report["checks"]["automated_test_count"] = int(suite.get("tests"))
with open(os.path.join(OUT,"completion_audit.json"),"w",encoding="utf-8") as handle:
    json.dump(report,handle,indent=2)
print("PASS final audit: all 18 circuits, artifacts, pad conventions, editable PCells and installed runtime",flush=True)
