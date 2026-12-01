"""Truth/state checks use the actual switched transistor networks, not gates."""
import itertools
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
from components.logic_circuits import KINDS, circuit


def settle(spec, family, state):
    mos, loads = spec.netlist(family)
    state.update(VDD=1, VSS=0)
    # Resolve each physical pull network in gate order, an ideal setup/hold
    # abstraction. This is not an analog timing or propagation-delay model.
    for _ in range(100):
        before = dict(state)
        for stage in spec.stages:
            graph = {}
            for m in mos:
                if not m.name.startswith(stage.name+"_"):
                    continue
                on = state.get(m.gate, 0) == (1 if m.polarity == "n" else 0)
                if on:
                    graph.setdefault(m.drain, set()).add(m.source)
                    graph.setdefault(m.source, set()).add(m.drain)
            seen, todo = set(), [stage.output]
            while todo:
                node = todo.pop()
                if node not in seen:
                    seen.add(node)
                    todo.extend(graph.get(node, ()))
            assert not {"VDD", "VSS"} <= seen, (family, stage, "supply short")
            if "VSS" in seen:
                state[stage.output] = 0
            elif "VDD" in seen or any(y == stage.output for _, _, y in loads):
                state[stage.output] = 1
            else:
                raise AssertionError((family, stage, "undriven output"))
        if state == before:
            return
    raise AssertionError((family, spec.kind, "network did not settle", state))


@pytest.mark.parametrize("family", ["nmos", "cmos"])
@pytest.mark.parametrize("kind", ["inverter", "and_nand", "or_nor", "xor_xnor", "nand2"])
def test_combinational_transistor_truth(family, kind):
    spec = circuit(kind)
    for values in itertools.product((0,1), repeat=len(spec.inputs)):
        state = dict(zip(spec.inputs, values))
        settle(spec, family, state)
        if kind == "inverter":
            assert state["OUT"] == 1-values[0]
        elif kind == "nand2":
            assert state["OUT"] == int(not all(values))
        else:
            expected = dict(and_nand=values[0] & values[1],
                            or_nor=values[0] | values[1],
                            xor_xnor=values[0] ^ values[1])[kind]
            assert (state["Y"], state["YB"]) == (expected, 1-expected)


@pytest.mark.parametrize("family", ["nmos", "cmos"])
def test_latches(family):
    sr, dl = circuit("sr_latch"), circuit("d_latch")
    state = dict(S=1, R=0)
    settle(sr, family, state)
    assert (state["Q"],state["QB"]) == (1,0)
    for s,r,expected in ((0,0,1),(0,1,0),(0,0,0),(1,0,1)):
        state.update(S=s,R=r)
        settle(sr,family,state)
        assert (state["Q"],state["QB"]) == (expected,1-expected)
    state.update(S=1,R=1)
    settle(sr,family,state)
    assert (state["Q"],state["QB"]) == (0,0)
    state = dict(D=0,EN=1)
    settle(dl,family,state)
    for en,data,expected in ((1,1,1),(0,1,1),(0,0,1),(1,0,0),(0,1,0)):
        state.update(D=data,EN=en)
        settle(dl,family,state)
        assert (state["Q"],state["QB"]) == (expected,1-expected)


@pytest.mark.parametrize("family", ["nmos", "cmos"])
@pytest.mark.parametrize("kind", ["dff", "jkff", "tff"])
def test_edge_triggered_histories(family, kind):
    spec = circuit(kind)
    controls = spec.inputs[:-1]
    samples = tuple(itertools.product((0,1),repeat=len(controls)))
    for initial in (0,1):
        for history in itertools.product(samples,repeat=4):
            state = dict(Q=initial,QB=1-initial,M=initial,MB=1-initial,CLK=0)
            state.update(zip(controls, samples[0]))
            settle(spec,family,state)
            expected = initial
            for values in history:
                state.update(zip(controls,values))
                settle(spec,family,state)
                assert state["Q"] == expected
                if kind == "dff":
                    expected = values[0]
                elif kind == "tff":
                    expected ^= values[0]
                else:
                    j,k = values
                    expected = (j & (1-expected)) | ((1-k) & expected)
                state["CLK"] = 1
                settle(spec,family,state)
                assert (state["Q"],state["QB"]) == (expected,1-expected)
                # Change every control while high: output must remain held.
                state.update(zip(controls, (1-v for v in values)))
                settle(spec,family,state)
                assert state["Q"] == expected
                state["CLK"] = 0
                settle(spec,family,state)
                assert state["Q"] == expected


def verify_layout(layout, cell, device):
    import pya
    masks = (15,11,16) if device.family == "cmos" else (15,11)
    regions = {m:pya.Region(cell.shapes(layout.layer(m,0))).merged() for m in masks}
    islands, by_mask = [], {}
    for mask, region in regions.items():
        by_mask[mask] = []
        for poly in region.each():
            by_mask[mask].append(len(islands))
            islands.append(pya.Region(poly))
    parent = list(range(len(islands)))
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for via in pya.Region(cell.shapes(layout.layer(12,0))).each():
        probe = pya.Region(via)
        hits = {m:[i for i in ids if not (islands[i]&probe).is_empty()] for m,ids in by_mask.items()}
        assert len(hits[11]) == 1, ("gate opening", hits)
        contacts = hits[15]+hits.get(16,[])
        assert len(contacts) == 1, ("contact opening", hits)
        parent[root(contacts[0])] = root(hits[11][0])
        enclosed = probe.sized(round(device.enclosure/layout.dbu))
        assert (enclosed-regions[11]).is_empty(), "gate enclosure"
        assert (enclosed-(regions[15]+regions.get(16,pya.Region()))).is_empty(), "contact enclosure"
    terminals = getattr(device, "conductor_terminals", None)
    if terminals is None:
        terminals = [(n,x,y,15 if z == 0 else 11) for n,x,y,z in device.terminals]
        terminals += [(n,x,y,15) for n,x,y in device.fet_contacts]
        terminals += [(n,x,y,15) for n,(x,y) in device.pin_positions.items()]
    transform = pya.ICplxTrans(1.,device.rotation,False,round(device.x/layout.dbu),round(device.y/layout.dbu))
    owners, connected = {}, {}
    for net,x,y,mask in terminals:
        point = transform*pya.Point(round(x/layout.dbu),round(y/layout.dbu))
        probe = pya.Region(pya.Box(point.x-1,point.y-1,point.x+1,point.y+1))
        hits = [i for i in by_mask[mask] if not (islands[i]&probe).is_empty()]
        assert len(hits) == 1, (net, x, y, mask, "missing conductor")
        component = root(hits[0])
        assert connected.setdefault(net,component) == component, ("open net", net)
        assert owners.setdefault(component,net) == net, ("shorted net", net,owners[component])
    if hasattr(device,"native_devices"):
        expected = {m.name:m for m in device.mos}
        def extracted_net(x,y,mask):
            pt = transform*pya.Point(round(x/layout.dbu),round(y/layout.dbu))
            probe = pya.Region(pya.Box(pt.x-1,pt.y-1,pt.x+1,pt.y+1))
            hits = [i for i in by_mask[mask] if not (islands[i]&probe).is_empty()]
            assert len(hits) == 1,(x,y,mask)
            return owners[root(hits[0])]
        assert len(device.native_devices) == len(expected)
        for physical in device.native_devices:
            m = expected[physical["name"]]
            cx,cy = physical["gate_center"]
            mask = 16 if m.polarity == "p" else 15
            ends = {extracted_net(x,y,mask) for x,y in physical["contacts"]}
            assert ends == {m.drain,m.source},("transistor endpoints",m,ends)
            assert extracted_net(cx,cy,11) == m.gate,("transistor gate",m)
    if device.family == "cmos":
        assert (regions[15]&regions[16]).is_empty(), "N/P contacts must not implicitly join"
        assert device.resistors == ()
    if hasattr(device, "native_regions"):
        for mask, role in ((13,"channel"),(14,"p_channel")):
            if role not in device.native_regions:
                continue
            active = device.native_regions[role].transformed(transform)
            native_gate = getattr(device,"designed_gate_region",device.native_regions["gate"]).transformed(transform)
            assert ((regions[11]&active)-native_gate).is_empty(), "unintended gate"
    if device.show_pads:
        b = device.pad_bounds
        x0,y0,x1,y1 = device.core_bounds
        for net in device.circuit.inputs:
            assert b[net][2] == pytest.approx(x0-device.pad_gap)
        for net in device.circuit.outputs:
            assert b[net][0] == pytest.approx(x1+device.pad_gap)
        assert b["VDD"][1] == pytest.approx(y1+device.pad_gap)
        assert b["VSS"][3] == pytest.approx(y0-device.pad_gap)
        if device.uniform_pad_frame:
            for nets in (device.circuit.inputs,device.circuit.outputs):
                for a,c in zip(nets,nets[1:]):
                    assert b[a][1]-b[c][3] == pytest.approx(device.pad_gap)


@pytest.mark.parametrize("family",["nmos","cmos"])
@pytest.mark.parametrize("kind",["and_nand","or_nor"])
def test_compact_physical_network(family,kind):
    import pya
    from components.mos_logic import MOSLogic
    device = MOSLogic(family=family,kind=kind,contact_size=6.,gate_overhang=5.,
                      spacing=2.,pad_height=16.,pad_gap=4.,stage_gap=0.,
                      core_columns=2,core_margin=8.,core_margin_x=4.)
    layout = pya.Layout()
    layout.dbu = .001
    cell = device.create_cell(layout)
    verify_layout(layout,cell,device)
    assert cell.dbbox().width()*cell.dbbox().height() < 16000.
    assert all(angle in (0,90,180,270) for angle in device.stage_orientations)


@pytest.mark.parametrize("angle",[180,270])
def test_rotated_devices_keep_transistor_nets_and_pad_directions(angle):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters("nmos","inverter") if s.key != "cell_name"}
    device = MOSLogic(family="nmos",kind="inverter",**dict(params,unit_rotation=angle))
    layout = pya.Layout()
    layout.dbu = .001
    cell = device.create_cell(layout)
    verify_layout(layout,cell,device)
    assert device.stage_orientations == [angle]


def test_auto_column_cache_does_not_override_explicit_columns():
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters("nmos","and_nand") if s.key != "cell_name"}
    for columns in (0,1,0):
        device = MOSLogic(family="nmos",kind="and_nand",**dict(params,core_columns=columns))
        layout = pya.Layout()
        layout.dbu = .001
        cell = device.create_cell(layout)
        verify_layout(layout,cell,device)
        if columns:
            assert device.core_columns == columns
            assert set(device.stage_columns) == {0}


def test_router_reaches_pad_edge_between_grid_lines():
    from utils.logic_router import LogicRouter,routing_metrics
    router = LogicRouter(5.,2.,3.,(0,0,20,4))
    router.fixed_rectangles[0].append(("signal",68.,0.,80.,20.,3.))
    router.reserve_rectangle("signal",0,68.,0.,80.,20.)
    path = router._search("signal",(0,0,2),{(0,15,2)})
    metrics = routing_metrics([("signal",path)],5.)
    assert metrics["vias"] == metrics["bends"] == 0


@pytest.mark.parametrize("family,kind,misaligned_vias",[("nmos","and_nand",True),("nmos","d_latch",False),("cmos","d_latch",True)])
def test_fabrication_refinement_aligns_escapes_and_preserves_native_nets(family,kind,misaligned_vias):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters(family,kind) if s.key != "cell_name"}
    device = MOSLogic(family=family,kind=kind,**params)
    layout = pya.Layout()
    layout.dbu = .001
    cell = device.create_cell(layout)
    verify_layout(layout,cell,device)
    result = device.route_refinement
    assert not result["reverted"]
    assert result["after"]["short_jogs"] <= result["before"]["short_jogs"]
    assert result["after"]["bends"] < result["before"]["bends"]
    assert result["after"]["length_um"] <= result["before"]["length_um"]
    if misaligned_vias:
        assert result["vias_aligned"] > 0
        assert result["after"]["short_jogs"] < result["before"]["short_jogs"]
    for mask in ((11,15,16) if family == "cmos" else (11,15)):
        assert pya.Region(cell.shapes(layout.layer(mask,0))).merged().space_check(1999).is_empty()


def test_default_inverter_input_is_straight_through_its_opening():
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters("nmos","inverter") if s.key != "cell_name"}
    d = MOSLogic(family="nmos",kind="inverter",**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    gate_y = round(d.native_devices[0]["gate_center"][1]/layout.dbu)
    for mask in (11,15):
        paths = d.fabrication_wires[("IN",mask)]
        assert paths and all(y == gate_y for path in paths for _,y in path)
    assert all(y == gate_y for net,_,y,_ in d.fabrication_vias if net == "IN")


@pytest.mark.parametrize("family",["nmos","cmos"])
def test_default_xor_dense_columns_have_aligned_transistor_centres(family):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters(family,"xor_xnor") if s.key != "cell_name"}
    d = MOSLogic(family=family,kind="xor_xnor",**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    centres = []
    for stage in d.circuit.stages:
        pts = [m["gate_center"] for m in d.native_devices if m["name"].startswith(stage.name+"_")]
        centres.append(tuple(sum(p[axis] for p in pts)/len(pts) for axis in (0,1)))
    columns = {}
    for i,pose in enumerate(d.placement_recipe):columns.setdefault(pose[1],[]).append(i)
    for ids in columns.values():
        if len(ids)>1:assert max(centres[i][0] for i in ids)-min(centres[i][0] for i in ids) <= layout.dbu
    for row in {p[2] for p in d.placement_recipe}:
        ids = [i for i,p in enumerate(d.placement_recipe) if p[2] == row and len(columns[p[1]])>1]
        if ids:assert max(centres[i][1] for i in ids)-min(centres[i][1] for i in ids) <= layout.dbu


@pytest.mark.parametrize("family",["nmos","cmos"])
def test_default_d_latch_uses_lower_half_of_input_column(family):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters(family,"d_latch") if s.key != "cell_name"}
    d = MOSLogic(family=family,kind="d_latch",**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    first = d.stage_contact_regions[0].dup()
    for (stage,_),film in d.stage_film_regions.items():
        if stage == 0:first += film
    assert first.bbox().bottom*layout.dbu < (d.core_bounds[1]+d.core_bounds[3])/2-d.spacing


if __name__ == "__main__":
    import time
    import pya
    from components.mos_logic import MOSLogic
    families = sys.argv[1:] or ("nmos","cmos")
    failures = []
    for family in families:
        for kind in KINDS:
            started = time.time()
            device = MOSLogic(family=family,kind=kind,contact_size=6.,gate_overhang=5.,
                              spacing=2.,pad_height=16.,pad_gap=4.,stage_gap=0.,
                              core_columns=5,core_margin=8.,core_margin_x=4.)
            layout = pya.Layout()
            layout.dbu = .001
            try:
                cell = device.create_cell(layout)
                verify_layout(layout,cell,device)
                layout.write(os.path.join(ROOT,"output",family+"_"+kind+"_probe.gds"))
                print("PASS",family,kind,cell.dbbox(),device.routing_stats,round(time.time()-started,2),flush=True)
            except Exception as exc:
                failures.append((family,kind,repr(exc)))
                import traceback
                traceback.print_exc()
                print("FAIL",family,kind,repr(exc),round(time.time()-started,2),flush=True)
    assert not failures, failures
