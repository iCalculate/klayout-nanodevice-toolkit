"""Truth/state checks use the actual switched transistor networks, not gates."""
import itertools
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
from components.logic_circuits import KINDS, circuit


def settle(spec, family, state):
    load_type = "resistor" if family == "nmos_resistor" else "diode_nmos"
    family = "nmos" if family == "nmos_resistor" else family
    mos, loads = spec.netlist(family,load_type)
    state.update(VDD=1, VSS=0)
    # Resolve each physical pull network in gate order, an ideal setup/hold
    # abstraction. This is not an analog timing or propagation-delay model.
    for _ in range(100):
        before = dict(state)
        for stage in spec.stages:
            graph = {}
            for m in mos:
                if not m.name.startswith(stage.name+"_") or m.role == "load":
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
            elif ("VDD" in seen or any(y == stage.output for _, _, y in loads) or
                  any(m.role == "load" and m.source == stage.output and m.drain == m.gate == "VDD" for m in mos)):
                state[stage.output] = 1
            else:
                raise AssertionError((family, stage, "undriven output"))
        if state == before:
            return
    raise AssertionError((family, spec.kind, "network did not settle", state))


@pytest.mark.parametrize("family", ["nmos", "nmos_resistor", "cmos"])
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


@pytest.mark.parametrize("family", ["nmos", "nmos_resistor", "cmos"])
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


@pytest.mark.parametrize("family", ["nmos", "nmos_resistor", "cmos"])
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
            if "width" in physical:
                box = pya.Box(*[round(v/layout.dbu) for v in physical["channel"]]).transformed(transform)
                film_mask = 14 if m.polarity == "p" else 13
                # Effective channel excludes the semiconductor under S/D
                # contacts; a direct G-D extension can cover contacted film.
                gated = (regions[11] & pya.Region(cell.shapes(layout.layer(film_mask,0))) & pya.Region(box))-regions[mask]
                bounds = gated.bbox()
                measured = sorted((bounds.width()*layout.dbu,bounds.height()*layout.dbu))
                assert measured == pytest.approx(sorted((physical["width"],physical["length"])),abs=2*layout.dbu)
            if m.role == "load":
                assert m.gate == m.drain == "VDD" and m.source != "VDD"
                assert extracted_net(*physical["contacts"][0],mask) == "VDD"
                assert extracted_net(*physical["contacts"][1],mask) == m.source
    if device.family == "nmos" and getattr(device,"load_type",None) == "diode_nmos":
        assert len([m for m in device.mos if m.role == "load"]) == len(device.circuit.stages)
        assert not device.resistors and not device.resistor_centerlines
        assert device.preview_regions["resistor"].is_empty()
        physical = {m["name"]:m for m in device.native_devices}
        for stage in device.circuit.stages:
            load = physical[stage.name+"_LOAD"]
            driver = physical[stage.name+"_N0"]
            assert (driver["width"],driver["length"]) == (device.channel_width,device.channel_length)
            assert load["width"]/driver["width"] == pytest.approx(device.load_width_ratio,abs=2*layout.dbu/driver["width"])
            series = len(stage.inputs) if stage.operation == "NAND" else 1
            ratio = (driver["width"]/driver["length"]/series)/(load["width"]/load["length"])
            assert ratio >= device.load_ratio-1e-6
            assert ratio == pytest.approx(device.load_ratio,rel=.01)
        film = pya.Region(cell.shapes(layout.layer(13,0)))
        actual_openings = pya.Region(cell.shapes(layout.layer(12,0)))
        for item in device.load_openings:
            x,y = item["center"];half = device.via_size/2
            hole = pya.Region(pya.Box(*[round(v/layout.dbu) for v in (x-half,y-half,x+half,y+half)])).transformed(transform)
            assert (hole-actual_openings).is_empty()
            assert (hole.sized(round(item["overlay_margin"]/layout.dbu))&film).is_empty(),"load opening overlay / semiconductor"
            robust = hole.sized(round((item["overlay_margin"]+device.enclosure)/layout.dbu))
            assert (robust-regions[11]).is_empty() and (robust-regions[15]).is_empty(),"load opening overlay enclosure"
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


def test_router_uses_another_exit_on_the_same_native_electrode():
    from utils.logic_router import LogicRouter
    router = LogicRouter(1.,.4,.6,(0,0,8,3))
    near,alternate,target = (0,6,0),(1,0,0),(1,8,0)
    for point in ((0,5,0),(0,7,0),(0,6,1),(1,6,0)):
        router.occupied[point] = "blocked"
    router.preconnected_roots = {"signal":{target}}
    router.preconnected_groups = {"signal":[{near,alternate}]}
    paths = router._route_once({"signal":[near,alternate]},0)
    assert len(paths) == 1
    assert paths[0][1][0] == alternate and paths[0][1][-1] == target
    assert all(a[0] == b[0] for a,b in zip(paths[0][1],paths[0][1][1:]))


@pytest.mark.parametrize("family,kind,misaligned_vias",[("nmos","and_nand",True),("nmos","d_latch",False),("cmos","d_latch",True)])
def test_fabrication_refinement_aligns_escapes_and_preserves_native_nets(family,kind,misaligned_vias):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters(family,kind) if s.key != "cell_name"}
    if family == "nmos":params["load_type"] = "resistor"  # Known misaligned legacy fixtures.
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
        assert result["vias_aligned"]+result.get("attachments_aligned",0) > 0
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
    ys = set()
    wires = []
    for mask in (11,15):
        paths = d.fabrication_wires[("IN",mask)]
        # The opening can be in the input pad, or its landing can touch the
        # native gate. Either case can eliminate a whole layer's wire stub.
        wires.extend(paths)
        ys.update(y for path in paths for _,y in path)
    ys.update(y for net,_,y,_ in d.fabrication_vias if net == "IN")
    assert wires and any(net == "IN" for net,_,_,_ in d.fabrication_vias)
    assert len(ys) == 1


@pytest.mark.parametrize("axis",[0,1])
@pytest.mark.parametrize("side",[-1,1])
def test_contact_exit_check_detects_an_off_centre_lead(axis,side):
    import pya
    from types import SimpleNamespace
    from utils.mos_route_refinement import contact_exit_errors
    d = SimpleNamespace(wire_width=2.,contact_electrodes=[dict(net="OUT",mask=15,bounds=(0.,0.,10.,10.))])
    def lead(offset):
        bounds = ((-4000,offset-1000,0,offset+1000) if side == -1 else (10000,offset-1000,14000,offset+1000))
        if axis == 1:bounds = (bounds[1],bounds[0],bounds[3],bounds[2])
        return pya.Region(pya.Box(*bounds))
    assert not contact_exit_errors(d,("OUT",15),lead(5000),.001)
    assert contact_exit_errors(d,("OUT",15),lead(8000),.001)


def test_automatic_frame_fits_all_four_sides_and_preserves_explicit_sizes():
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters("nmos","inverter") if s.key != "cell_name"}
    d = MOSLogic(family="nmos",kind="inverter",**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    assert cell.dbbox().width() < 60. and cell.dbbox().height() < 72.
    assert all(d.frame_compaction[edge+"_trim_um"] > 0 for edge in ("left","right","top","bottom"))
    assert d.layout_quality["off_center_contact_exits"] == 0
    explicit = MOSLogic(family="nmos",kind="inverter",**dict(params,core_width=120.,core_height=140.))
    layout2 = pya.Layout();layout2.dbu = .001
    cell2 = explicit.create_cell(layout2);verify_layout(layout2,cell2,explicit)
    a,b,c,e = explicit.core_bounds
    assert c-a == 120. and e-b == 140.


def test_pad_access_rejects_a_lead_outside_its_side_pad():
    import pya
    from types import SimpleNamespace
    from utils.mos_pad_frame import pad_access_errors
    d = SimpleNamespace(show_pads=True,core_bounds=(0.,0.,40.,40.),
        circuit=SimpleNamespace(inputs=("A","B"),outputs=("Y",)),
        pad_bounds={"A":(-20.,22.,-4.,40.)},conductors_by_net={})
    pad = pya.Region(pya.Box(-20000,22000,-4000,40000))
    d.conductors_by_net[("A",15)] = pad+pya.Region(pya.Box(-4000,25000,0,27000))
    assert not pad_access_errors(d,.001)
    d.conductors_by_net[("A",15)] = pad+pya.Region(pya.Box(-4000,21000,0,23000))
    assert pad_access_errors(d,.001)


@pytest.mark.parametrize("kind",["or_nor","xor_xnor","d_latch"])
def test_marked_pads_have_full_width_inward_access(kind):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {p.key:p.default for p in mos_parameters("nmos",kind) if p.key != "cell_name"}
    d = MOSLogic(family="nmos",kind=kind,**params)
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    assert not d.pad_access_violations
    assert d.layout_quality["pad_access_violations"] == 0
    assert d.layout_quality["floating_conductor_islands"] == 0
    for mask in (11,15):assert pya.Region(cell.shapes(layout.layer(mask,0))).merged().space_check(1999).is_empty()


def test_d_latch_feedback_gate_exits_right_into_its_external_pad():
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    d = MOSLogic(family="nmos",kind="d_latch",**{p.key:p.default for p in mos_parameters("nmos","d_latch") if p.key != "cell_name"})
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    dev = next(m for m in d.native_devices if m.get("role") == "driver" and m["gate"] == "QB")
    x,y = dev["gate_center"];right = x+dev["width"]/2+d.enclosure
    assert d.route_refinement.get("direct_pad_gate_connections",0) >= 1
    paths = d.fabrication_wires[("QB",11)]
    assert paths and all(py == round(y/layout.dbu) for path in paths for _,py in path)
    assert min(px*layout.dbu for path in paths for px,_ in path) >= right-layout.dbu
    a,b,c,e = d.pad_bounds["QB"]
    assert any(net == "QB" and a < vx*layout.dbu < c and b < vy*layout.dbu < e for net,vx,vy,_ in d.fabrication_vias)
    upper = next(m for m in d.native_devices if m.get("role") == "driver" and m["gate"] == "Q")
    left = upper["gate_center"][0]-upper["width"]/2-d.enclosure
    assert d.conductors_by_net[("Q",11)].bbox().left*layout.dbu >= left-layout.dbu


@pytest.mark.parametrize("mode",["diode_nmos","resistor"])
@pytest.mark.parametrize("kind",["or_nor","xor_xnor","dff"])
def test_marked_input_detours_are_removed_in_both_load_modes(mode,kind):
    import pya
    from components.mos_logic import MOSLogic
    from mos_logic_tools import mos_parameters
    params = {s.key:s.default for s in mos_parameters("nmos",kind) if s.key != "cell_name"}
    d = MOSLogic(family="nmos",kind=kind,**dict(params,load_type=mode))
    layout = pya.Layout();layout.dbu = .001
    cell = d.create_cell(layout);verify_layout(layout,cell,d)
    assert not d.route_refinement["reverted"]
    assert d.route_refinement["after"]["short_jogs"] == 0
    assert d.layout_quality["off_center_contact_exits"] == 0
    if (mode,kind) == ("resistor","dff"):
        assert d.route_refinement["via_pairs_removed"] >= 1
    if (mode,kind) == ("diode_nmos","or_nor"):
        driver = next(m for m in d.native_devices if m["name"] == "NOR_N0")
        x,y = driver["contacts"][1]
        outside = x-d.channel_width/2-d.contact_overhang
        assert max(py*layout.dbu for path in d.fabrication_wires[("VSS",15)]
                   for px,py in path if px*layout.dbu < outside) <= y+layout.dbu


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
        pts = [m["gate_center"] for m in d.native_devices
               if m["name"].startswith(stage.name+"_") and m.get("role","driver") != "load"]
        centres.append(tuple(sum(p[axis] for p in pts)/len(pts) for axis in (0,1)))
    columns = {}
    for i,pose in enumerate(d.placement_recipe):columns.setdefault(pose[1],[]).append(i)
    for ids in columns.values():
        if len(ids)>1:assert max(centres[i][0] for i in ids)-min(centres[i][0] for i in ids) <= layout.dbu
    for row in {p[2] for p in d.placement_recipe}:
        ids = [i for i,p in enumerate(d.placement_recipe) if p[2] == row and len(columns[p[1]])>1]
        if ids and family == "cmos":assert max(centres[i][1] for i in ids)-min(centres[i][1] for i in ids) <= layout.dbu
    if family == "nmos":
        # Align actual transistor contact rows, including the one-transistor
        # output inverter, rather than averaging one- and two-device stages.
        assert d.layout_quality["driver_contact_pitch_error_um"] <= layout.dbu
        assert d.layout_quality["pitch_error_um"] <= layout.dbu
        source_y = max((e["bounds"][1]+e["bounds"][3])/2 for e in d.contact_electrodes if e["net"] == "Y")
        assert max(y*layout.dbu for path in d.fabrication_wires[("Y",11)] for _,y in path) <= source_y+layout.dbu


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
