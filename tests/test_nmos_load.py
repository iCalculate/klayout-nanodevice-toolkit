"""Active-load topology, stack compensation and fabricated W/L matching."""
import math
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
from components.logic_circuits import KINDS,circuit
from utils.nmos_load import load_dimensions


@pytest.mark.parametrize("kind",KINDS+("nand2",))
def test_every_nmos_stage_has_a_real_diode_connected_load(kind):
    spec = circuit(kind)
    mos,resistors = spec.netlist("nmos")
    assert not resistors
    active = [m for m in mos if m.role == "load"]
    assert len(active) == len(spec.stages)
    for stage in spec.stages:
        assert [m for m in active if m.name == stage.name+"_LOAD"] == [
            next(m for m in active if m.source == stage.output and m.gate == m.drain == "VDD")]
    old_mos,old_resistors = spec.netlist("nmos","resistor")
    assert all(m.role == "driver" for m in old_mos)
    assert len(old_resistors) == len(spec.stages)
    assert [m for m in mos if m.role == "driver"] == list(old_mos)
    cmos,_ = spec.netlist("cmos")
    assert all(m.role == "driver" for m in cmos)


@pytest.mark.parametrize("ratio",[1.,4.,7.5,10.,32.])
@pytest.mark.parametrize("kind",["inverter","and_nand","or_nor"])
@pytest.mark.parametrize("width_ratio",[.3,.5,.8])
def test_sizing_compensates_the_weakest_driver_path(kind,ratio,width_ratio):
    for stage in circuit(kind).stages:
        size = load_dimensions(stage,10.,4.,ratio,width_ratio,.001)
        series = len(stage.inputs) if stage.operation == "NAND" else 1
        measured = (10./4./series)/(size["width"]/size["length"])
        assert size["width"] == pytest.approx(10.*width_ratio)
        assert size["length"] == pytest.approx(4.*width_ratio*ratio*series,abs=.001)
        assert measured == pytest.approx(ratio,rel=.001)
        assert size["single_driver_ratio"] == pytest.approx(measured*series)


@pytest.mark.parametrize("ratio",[0.,-1.,float('nan'),float('inf')])
def test_invalid_ratio_is_rejected(ratio):
    from components.mos_logic import MOSLogic
    with pytest.raises(ValueError,match="ratio"):
        MOSLogic(load_ratio=ratio)


@pytest.mark.parametrize("fraction",[0.,-1.,float('nan'),float('inf'),.05])
def test_invalid_or_unmanufacturable_width_fraction_is_rejected(fraction):
    from components.mos_logic import MOSLogic
    with pytest.raises(ValueError,match="width|Width"):
        MOSLogic(load_width_ratio=fraction)


@pytest.mark.parametrize("ratio,wire,via,angle,fraction",[(4.,2.,1.,0,.5),(10.,2.,1.,90,.3),(7.5,4.,2.,180,.8)])
def test_load_is_physically_sized_and_shorted(ratio,wire,via,angle,fraction):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    from test_mos_logic import verify_layout
    params = {p.key:p.default for p in mos_parameters("nmos","inverter") if p.key != "cell_name"}
    params.update(load_ratio=ratio,load_width_ratio=fraction,wire_width=wire,via_size=via,unit_rotation=angle)
    d = MOSLogic(**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout)
    verify_layout(layout,cell,d)
    loads = [m for m in d.native_devices if m["role"] == "load"]
    drivers = [m for m in d.native_devices if m["role"] == "driver"]
    assert len(loads) == len(drivers) == 1
    assert (drivers[0]["width"],drivers[0]["length"]) == (10.,4.)
    assert loads[0]["width"] == pytest.approx(10.*fraction)
    assert (10./4.)/(loads[0]["width"]/loads[0]["length"]) == pytest.approx(ratio,rel=.001)
    for mask in (11,15):
        assert pya.Region(cell.shapes(layout.layer(mask,0))).merged().space_check(1999).is_empty()


def test_load_parameters_and_legacy_choices_survive_pcell_serialization(tmp_path):
    import pya
    from mos_logic_tools import make_mos_logic_tools
    tools = make_mos_logic_tools(None,None)
    for tool in tools:
        parameters = {p.key:p for p in tool.params}
        if tool.key.startswith("cmos_"):
            assert not any(k in parameters for k in ("load_type","load_ratio","load_width_ratio","load_overlay_margin"))
            continue
        assert parameters["load_type"].default == "diode_nmos"
        assert [p.key for p in tool.params][-4:] == ["load_type","load_ratio","load_width_ratio","load_overlay_margin"]
        assert parameters["load_width_ratio"].default == .5
        assert parameters["load_overlay_margin"].default == 2.
        assert parameters["load_ratio"].default == 4.
        assert parameters["resistor_length"].visible_if == {"load_type":"resistor"}
    layout = pya.Layout()
    top = layout.create_cell("TOP")
    for mode in ("diode_nmos","resistor"):
        cell = layout.create_cell("NMOSInverterPCell","NanoDeviceToolkitLib",dict(load_type=mode,load_ratio=8.,load_width_ratio=.3))
        assert cell.is_pcell_variant() and not cell.bbox().empty()
        values = cell.pcell_parameters_by_name()
        assert values["load_type"] == mode and values["load_ratio"] == 8.
        assert values["load_width_ratio"] == .3
        top.insert(pya.CellInstArray(cell.cell_index(),pya.Trans(0 if mode == "diode_nmos" else 200000,0)))
    path = str(tmp_path/"loads.oas")
    layout.write(path)
    reopened = pya.Layout();reopened.read(path)
    modes = {c.pcell_parameters_by_name()["load_type"] for c in reopened.each_cell() if c.is_pcell_variant()}
    assert modes == {"diode_nmos","resistor"}
    assert all(c.pcell_parameters_by_name()["load_width_ratio"] == .3
               for c in reopened.each_cell() if c.is_pcell_variant())


@pytest.mark.parametrize("angle",[0,90,180,270])
def test_load_gate_extends_directly_into_drain_with_two_micron_overlay(angle):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    from test_mos_logic import verify_layout
    params = {p.key:p.default for p in mos_parameters("nmos","inverter") if p.key != "cell_name"}
    d = MOSLogic(**dict(params,unit_rotation=angle))
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    load = next(m for m in d.native_devices if m["role"] == "load")
    if angle == 0:
        assert not d.fabrication_wires.get(("VDD",11)),"G-D tie must not use an external gate lead"
    hole = d.load_openings[0]
    hx,hy = hole["center"];gx,gy = load["gate_center"];dx,dy = load["contacts"][0]
    assert abs((hx-gx)*(dy-gy)-(hy-gy)*(dx-gx)) < layout.dbu
    film = pya.Region(cell.shapes(layout.layer(13,0)))
    metals = {m:pya.Region(cell.shapes(layout.layer(m,0))) for m in (11,15)}
    half = d.via_size/2
    opening = pya.Region(pya.Box(*[round(v/layout.dbu) for v in (hx-half,hy-half,hx+half,hy+half)]))
    assert (opening.sized(round(2./layout.dbu))&film).is_empty()
    for ox in (-2.,0.,2.):
        for oy in (-2.,0.,2.):
            shifted = opening.transformed(pya.Trans(round(ox/layout.dbu),round(oy/layout.dbu)))
            assert (shifted&film).is_empty()
            for metal in metals.values():
                assert (shifted.sized(round(d.enclosure/layout.dbu))-metal).is_empty()
    bodies = [pya.Region(pya.Box(*[round(v/layout.dbu) for v in b])) for b in d.electrode_bodies
              if b[0]<=dx<=b[2] and b[1]<=dy<=b[3]]
    robust = opening.sized(round((2.+d.enclosure)/layout.dbu))
    assert any((robust-body).is_empty() for body in bodies),"opening must land inside the drain electrode"
