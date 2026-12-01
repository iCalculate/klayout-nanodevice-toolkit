"""Non-default grids, dimensions, orientations, frames and legacy Python API."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
import pya
from components.mos_logic import MOSLogic
from components.nmos_logic import NMOSLogic
from mos_logic_tools import mos_parameters
from test_mos_logic import verify_layout

cases = [
    ("nmos","and_nand",dict(spacing=1.5)),
    ("cmos","or_nor",dict(spacing=2.5)),
    ("cmos","and_nand",dict(p_channel_length=6.,p_channel_width=16.)),
    ("cmos","inverter",dict(unit_rotation=90,x=37.,y=-21.,rotation=270)),
    ("nmos","inverter",dict(unit_rotation=180)),
    ("cmos","inverter",dict(unit_rotation=270)),
    ("nmos","sr_latch",dict(show_pads=False)),
    ("cmos","and_nand",dict(show_pads=False,power_tap_count=3)),
    ("nmos","xor_xnor",dict(core_width=320.,core_height=240.,uniform_pad_frame=False,
                              side_pad_height=60.,pad_size=20.,pad_height=12.,unit_rotation=0,core_columns=3)),
    ("cmos","inverter",dict(wire_width=4.,via_size=2.,enclosure=1.,p_channel_width=16.)),
    ("nmos","inverter",dict(channel_length=1.3,resistor_length=22.7,resistor_folds=1)),
    ("cmos","sr_latch",dict(export_annotations=True,show_core_outline=True,show_pad_markers=True)),
]
failures = []
for family,kind,changes in cases:
    started = time.time()
    params = {p.key:p.default for p in mos_parameters(family,kind) if p.key != "cell_name"}
    params.update(changes)
    d = MOSLogic(family=family,kind=kind,**params)
    layout = pya.Layout()
    layout.dbu = .005 if changes.get("channel_length") == 1.3 else .001
    try:
        cell = d.create_cell(layout)
        verify_layout(layout,cell,d)
        if "unit_rotation" in changes:
            assert set(d.stage_orientations) == {changes["unit_rotation"]}
        if changes.get("core_columns",0) > 0:
            assert d.core_columns == changes["core_columns"]
        if changes.get("core_height"):
            assert d.core_bounds[3]-d.core_bounds[1] == changes["core_height"]
        print("PASS",family,kind,changes,cell.dbbox(),round(time.time()-started,2),flush=True)
    except Exception as exc:
        failures.append((family,kind,changes,repr(exc)))
        print("FAIL",failures[-1],flush=True)

for kind in ("inverter","nand2"):
    d = NMOSLogic(kind=kind,contact_offset_y=-3.,contact_overhang=1.,resistor_folds=3)
    layout = pya.Layout()
    cell = d.create_cell(layout)
    verify_layout(layout,cell,d)
    assert d.ports == (("IN","OUT","VDD","VSS") if kind == "inverter" else ("PA","PB","OUT","VDD","VSS"))
    print("PASS legacy Python",kind,cell.dbbox(),flush=True)
assert not failures,failures
