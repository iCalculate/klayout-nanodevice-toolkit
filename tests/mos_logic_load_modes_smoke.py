"""Verify/export both load choices for every editable nMOS function."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"lymtoolkit/toolkit/nanodevice-toolkit")]
import pya
from components.logic_circuits import KINDS
from components.mos_logic import MOSLogic
from mos_logic_tools import mos_parameters,pcell_name
from mos_logic_pcell import ensure_mos_logic_pcells
from test_mos_logic import verify_layout

ensure_mos_logic_pcells()
out = ROOT/"output/mos_logic"
report = []
for mode in ("diode_nmos","resistor"):
    for kind in KINDS:
        params = {p.key:p.default for p in mos_parameters("nmos",kind) if p.key != "cell_name"}
        params["load_type"] = mode
        device = MOSLogic(family="nmos",kind=kind,**params)
        layout = pya.Layout();layout.dbu = .001
        cell = device.create_cell(layout)
        verify_layout(layout,cell,device)
        editable = pya.Layout();editable.dbu = .001
        variant = editable.create_cell(pcell_name("nmos",kind),"NanoDeviceToolkitLib",params)
        top = editable.create_cell("TOP")
        instance = top.insert(pya.CellInstArray(variant.cell_index(),pya.Trans()))
        assert instance.is_pcell() and instance.pcell_parameter("load_type") == mode
        for mask in (11,12,13,15):
            actual = pya.Region(top.begin_shapes_rec(editable.layer(mask,0)))
            expected = pya.Region(cell.shapes(layout.layer(mask,0)))
            assert (actual^expected).is_empty(),(kind,mode,mask)
        folder = out if mode == "diode_nmos" else out/"resistor"
        folder.mkdir(parents=True,exist_ok=True)
        path = folder/("nmos_"+kind+"_editable.oas")
        editable.write(str(path))
        layout.write(str(folder/("nmos_"+kind+".gds")))
        reopened = pya.Layout();reopened.read(str(path))
        restored = next(reopened.cell("TOP").each_inst())
        assert restored.is_pcell() and restored.pcell_parameter("load_type") == mode
        assert restored.pcell_parameter("load_ratio") == 4.
        assert restored.pcell_parameter("load_width_ratio") == .5
        loads = [m for m in device.mos if m.role == "load"]
        assert len(loads if mode == "diode_nmos" else device.resistors) == len(device.circuit.stages)
        if mode == "resistor":
            assert len(device.resistor_centerlines) == len(device.circuit.stages)
            for points in device.resistor_centerlines:
                length = sum(abs(a[0]-b[0])+abs(a[1]-b[1]) for a,b in zip(points,points[1:]))
                assert abs(length-80.) < .002
        report.append(dict(key="nmos_"+kind,load_type=mode,ratio=4.,width_ratio=.5,stage_count=len(device.circuit.stages),
                           transistor_count=len(device.mos),physical_connectivity=True,
                           physical_dimensions=True,editable_oas_roundtrip=True,sizing=device.load_sizing,
                           quality=device.layout_quality,refinement=device.route_refinement,openings=device.load_openings,
                           profile=device.selected_profile))
        print("PASS selectable load / physical masks / editable OAS",kind,mode,flush=True)
(out/"load_modes_verification.json").write_text(json.dumps(report,indent=2))
print("PASS all 9 nMOS functions with both load modes",flush=True)
varied = []
for kind in KINDS:
    params = {p.key:p.default for p in mos_parameters("nmos",kind) if p.key != "cell_name"}
    params.update(load_ratio=8.,load_width_ratio=.3)
    device = MOSLogic(family="nmos",kind=kind,**params)
    layout = pya.Layout();layout.dbu = .001
    cell = device.create_cell(layout);verify_layout(layout,cell,device)
    varied.append(dict(key="nmos_"+kind,ratio=8.,width_ratio=.3,physical_connectivity=True,
                       physical_dimensions=True,sizing=device.load_sizing))
    print("PASS changed beta ratio=8 / width fraction=0.3",kind,flush=True)
(out/"load_parameter_verification.json").write_text(json.dumps(varied,indent=2))
