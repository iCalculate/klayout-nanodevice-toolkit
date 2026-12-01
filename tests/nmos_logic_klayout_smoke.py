"""Run with Python + klayout + PyQt5; QT_QPA_PLATFORM=offscreen for headless QA.

Geometry checks also run in KLayout batch, but QApplication preview checks
require the standalone Python runtime to avoid mixing incompatible Qt builds.
"""
import itertools
import os
import sys

import pya

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "lymtoolkit", "toolkit", "nanodevice-toolkit"))
from components.nmos_logic import NMOSLogic, logic_gates, transistor_netlist
from utils.logic_router import LogicRouter, routing_metrics, straight_runs


# Route in the existing layer unless a real blockage requires crossing layers.
plain = LogicRouter(1., .4, .6, (0,0,6,6))
path = plain._search("signal", (0,0,0), {(0,6,4)})
assert routing_metrics([("signal",path)],1.)["vias"] == 0
assert routing_metrics([("signal",path)],1.)["bends"] == 1
assert len(list(straight_runs(path))) == 2
detour = LogicRouter(1., .4, .6, (0,0,6,6))
for y in range(3):
    detour.occupied[(0,3,y)] = "other"
path = detour._search("signal", (0,0,0), {(0,6,0)})
assert routing_metrics([("signal",path)],1.)["vias"] == 0
crossing = LogicRouter(1., .4, .6, (0,0,6,6))
for y in range(7):
    crossing.occupied[(0,3,y)] = "other"
path = crossing._search("signal", (0,0,0), {(0,6,0)})
assert routing_metrics([("signal",path)],1.)["vias"] == 2
thin = LogicRouter(1., .4, .6, (0,0,6,6))
thin.forbidden_edges = {((0,2,0),(0,3,0))}
path = thin._search("signal", (0,0,0), {(0,6,0)})
assert not any(tuple(sorted((a,b))) in thin.forbidden_edges for a,b in zip(path,path[1:]))

# Keep the same layer and offset a long parallel run instead of stacking it
# over the other metal. This covers fixed feeds and previously routed signals.
for source in ("fixed","routed"):
    offset = LogicRouter(1.,.4,.6,(0,0,12,8))
    offset.reserve_rectangle("other",1,-.2,3.8,12.2,4.2)
    if source == "fixed":
        offset.add_parallel_rectangle(1,-.2,3.8,12.2,4.2)
    else:
        assert offset._parallel_fraction((0,0,4),(0,1,4)) == 0.
        offset.routed_edges = {(1,x,4,1) for x in range(12)}
    path = offset._search("signal",(0,0,4),{(0,12,4)})
    assert routing_metrics([("signal",path)],1.)["vias"] == 0
    assert not any(offset._parallel_fraction(a,b) for a,b in zip(path,path[1:]))
crossing = LogicRouter(1.,.4,.6,(0,0,12,8))
crossing.add_parallel_rectangle(1,5.8,-.2,6.2,8.2)
path = crossing._search("signal",(0,0,4),{(0,12,4)})
assert routing_metrics([("signal",path)],1.)["bends"] == 0

# Same-net metal may use its designed narrow neck, but cannot turn inside
# the electrode envelope. Ordinary merged-polygon spacing misses this case.
access = LogicRouter(1.,.4,.6,(-4,-4,6,8))
access.dbu=.001
access.contact_body_bounds=[(-.6,-.6,2.6,4.6)]
access.contact_body_keepout=pya.Region(pya.Box(0,0,2000,4000)).sized(599)
access.fixed_contact_access={'signal':pya.Region(pya.Box(-2200,1800,2200,2200))}
assert access._fixed_edge_clear('signal',(0,-2,2),(0,0,2))
assert access._fixed_edge_clear('signal',(0,-2,2),(0,-2,0))
assert not access._fixed_edge_clear('signal',(0,0,2),(0,0,0))

# With one necessary layer change, horizontal travel belongs on contact
# metal and vertical travel on the gate layer. Short reverse escapes stay
# legal rather than forcing a pair of unnecessary vias.
directional=LogicRouter(1.,.4,.6,(0,0,12,12))
path=directional._search('signal',(0,0,0),{(1,12,12)})
assert routing_metrics([('signal',path)],1.)['vias']==1
assert all(not directional.nonpreferred(a[0],1 if a[1]!=b[1] else 2)
           for a,b in zip(path,path[1:]) if a[0]==b[0])
path=directional._search('signal',(1,0,0),{(1,1,0)})
assert routing_metrics([('signal',path)],1.)['vias']==0


def verify_metal_connectivity(layout, cell, device):
    """Extract real conductor islands and merge them only at actual vias."""
    islands = []
    by_layer = []
    for key in ("metal1", "metal2"):
        indices = []
        region = pya.Region(cell.shapes(layout.layer(device.layers[key], 0))).merged()
        for polygon in region.each():
            indices.append(len(islands))
            islands.append(pya.Region(polygon))
        by_layer.append(indices)
    parent = list(range(len(islands)))
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    vias = pya.Region(cell.shapes(layout.layer(device.layers["via12"], 0)))
    for via in vias.each():
        hits = [[i for i in indices if not (islands[i] & pya.Region(via)).is_empty()]
                for indices in by_layer]
        assert len(hits[0]) == len(hits[1]) == 1, "Via must connect exactly one island per metal"
        parent[root(hits[0][0])] = root(hits[1][0])
    seen_net, seen_root = {}, {}
    pins = list(device.terminals)
    pins += [(net,x,y,0) for net,x,y in device.fet_contacts]
    pins += [(net, x, y, 0) for net, (x, y) in getattr(device, "pin_positions", {}).items()]
    for net, x, y, layer in pins:
        point = pya.Box(round(x/layout.dbu)-1, round(y/layout.dbu)-1,
                        round(x/layout.dbu)+1, round(y/layout.dbu)+1)
        hits = [i for i in by_layer[layer] if not (islands[i] & pya.Region(point)).is_empty()]
        assert len(hits) == 1
        component = root(hits[0])
        assert seen_net.setdefault(net, component) == component, "Open net: " + net
        assert seen_root.setdefault(component, net) == net, "Shorted net: " + net
    if device.kind == "dff":
        verify_routing_clearance(layout,cell,device)


def verify_routing_clearance(layout,cell,device):
    """Use final polygons, not router occupancy or reported grid distances."""
    distance = round(device.spacing/layout.dbu)-1
    designed_contact = pya.Region()
    for a,b,c,d in device.electrode_bodies:
        designed_contact.insert(pya.Box(round(a/layout.dbu),round(b/layout.dbu),round(c/layout.dbu),round(d/layout.dbu)))
    half = (device.via_size+2*device.enclosure)/2
    for _,x,y in device.resistor_endpoints:
        designed_contact.insert(pya.Box(round((x-half)/layout.dbu),round((y-half)/layout.dbu),round((x+half)/layout.dbu),round((y+half)/layout.dbu)))
    for x,y in device.stage_centers:
        top = max(device.channel_width/2,device.contact_offset_y+device.channel_width/2+device.contact_overhang)+device.spacing+half
        designed_contact.insert(pya.Box(round((x-device.wire_width/2)/layout.dbu),round((y+device.contact_offset_y)/layout.dbu),
                                       round((x+device.wire_width/2)/layout.dbu),round((y+top)/layout.dbu)))
    designed_edges = designed_contact.merged().edges()
    for role in ("metal1","metal2"):
        metal = pya.Region(cell.shapes(layout.layer(device.layers[role],0))).merged()
        errors = metal.space_check(distance)
        unexpected = []
        for error in errors.each():
            edges = pya.Edges();edges.insert(error.first);edges.insert(error.second)
            # Channel L and resistor gap independently prescribe native device
            # gaps. Only the unchanged edges of that designed geometry are
            # exempt; every newly generated route edge must meet wire spacing.
            if role == "metal1" and (edges-designed_edges).is_empty():
                continue
            unexpected.append(str(error))
        assert not unexpected, "Insufficient physical metal spacing: {} {} params W/L={}/{} pitch={}".format(role,unexpected[:3],device.channel_width,device.channel_length,device.routing_pitch)
    electrodes = pya.Region()
    for a,b,c,d in device.electrode_bodies:
        electrodes.insert(pya.Box(round(a/layout.dbu),round(b/layout.dbu),round(c/layout.dbu),round(d/layout.dbu)))
    added_contact=device.preview_regions['metal1']-device.contact_fixed_routing
    assert (added_contact&electrodes.sized(distance)).is_empty(), 'Contact routing folds back or edge-merges into an electrode body'
    gate = pya.Region(cell.shapes(layout.layer(device.layers["gate"],0)))
    routing_gate = gate-device.preview_regions["gate"]
    assert (routing_gate & electrodes.sized(distance)).is_empty(), "Gate routing passes under or too near a contact electrode"
    assert (routing_gate&device.preview_regions['contact'].sized(distance)).is_empty(), 'Gate routing enters native contact/pad keepout'
    openings = pya.Region(cell.shapes(layout.layer(device.layers["via12"],0)))
    assert (openings.sized(round((device.enclosure+device.spacing)/layout.dbu)-1)&electrodes).is_empty(), "Layer change must be outside electrode bodies"
    load_keepout = device.preview_regions["resistor"].sized(distance)
    assert (gate & load_keepout).is_empty(), "Gate route is too close to a resistor"


def settle(state):
    for _ in range(100):
        before = dict(state)
        for _, inputs, output in logic_gates("dff"):
            state[output] = int(not all(state.get(i, 0) for i in inputs))
        if before == state:
            return
    raise AssertionError("Logic did not settle")


# Exhaustive short data/clock histories, initialized into a valid stored state.
for initial in (0, 1):
    for history in itertools.product(range(4), repeat=5):
        state = dict(D=initial, CLK=0, M=initial, MB=1-initial, Q=initial, QB=1-initial)
        settle(state)
        expected, previous = initial, 0
        for sample in history:
            d, clk = sample//2, sample % 2
            # Change data at stable clock, then change clock (setup-time abstraction).
            state["D"] = d
            settle(state)
            assert state["Q"] == expected
            state["CLK"] = clk
            if previous == 0 and clk == 1:
                expected = d
            settle(state)
            assert state["Q"] == expected and state["QB"] == 1-expected
            previous = clk

for kind, counts in (("inverter", (1, 1)), ("nand2", (2, 1)), ("dff", (18, 10))):
    mos, resistors = transistor_netlist(kind, "resistor")
    assert (len(mos), len(resistors)) == counts
    for dbu in (.001, .005):
        layout = pya.Layout()
        layout.dbu = dbu
        device = NMOSLogic(kind=kind,load_type="resistor")
        cell = device.create_cell(layout, "NMOS_"+kind.upper())
        region = lambda key: pya.Region(cell.shapes(layout.layer(device.layers[key], 0)))
        assert device.preview_regions["channel"].count() == counts[0]
        assert device.preview_regions["resistor"].count() == counts[1]
        assert set(info.layer for info in layout.layer_infos()) <= {6, 11, 12, 13, 15, 41}
        assert region("pads").is_empty()  # Optional marker mask is off by default.
        verify_metal_connectivity(layout, cell, device)
        # Every inter-metal via is enclosed on both sides.
        assert (region("via12") - region("metal1")).is_empty()
        assert (region("via12") - region("metal2")).is_empty()
        enclosed_vias = region("via12").sized(round(device.enclosure/dbu))
        assert (enclosed_vias-region("metal1")).is_empty()
        assert (enclosed_vias-region("metal2")).is_empty()
        assert ((region("metal2") & device.preview_regions["channel"])-device.preview_regions["gate"]).is_empty(), "Routing must not enlarge or create gates"
        allowed_resistor_contacts = pya.Region()
        half = (device.via_size+2*device.enclosure)/2
        for _, rx, ry in device.resistor_endpoints:
            allowed_resistor_contacts.insert(pya.Box(round((rx-half)/dbu), round((ry-half)/dbu),
                                                      round((rx+half)/dbu), round((ry+half)/dbu)))
        resistor = device.preview_regions["resistor"]
        assert ((region("contact") & resistor)-allowed_resistor_contacts).is_empty(), "Metal must not bypass resistor legs"
        for points in device.resistor_centerlines:
            length = sum(abs(a[0]-b[0])+abs(a[1]-b[1]) for a, b in zip(points, points[1:]))
            assert abs(length-device.resistor_length) < 1e-6
        if dbu == .001:
            out = os.path.join(ROOT, "output")
            os.makedirs(out, exist_ok=True)
            layout.write(os.path.join(out, "nmos_"+kind+"_example.gds"))

for params in (dict(wire_width=.5), dict(channel_length=float("nan")),
               dict(metal1_layer=32), dict(contact_size=1), dict(spacing=20)):
    try:
        NMOSLogic(**params)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid geometry was accepted: " + str(params))

# Dimensions need not align to the router grid; actual extracted nets must
# still stay connected and isolated after terminal escape routing.
for params in (dict(channel_width=16., stage_gap=25.),
               dict(channel_length=1.3, resistor_length=22.7, resistor_folds=1),
               dict(show_pads=True), dict(routing_pitch=6.)):
    layout = pya.Layout()
    layout.dbu = .001
    device = NMOSLogic(kind="dff",load_type="resistor", **params)
    cell = device.create_cell(layout)
    verify_metal_connectivity(layout, cell, device)

for kind in ("inverter", "nand2"):
    for params in (dict(export_annotations=True), dict(contact_offset_y=-3., contact_overhang=1.),
                   dict(pad_size=30., pad_height=15., pad_gap=5.), dict(resistor_folds=3),
                   dict(show_pad_markers=True)):
        layout = pya.Layout()
        device = NMOSLogic(kind=kind,load_type="resistor", **params)
        cell = device.create_cell(layout)
        verify_metal_connectivity(layout, cell, device)
        contact = pya.Region(cell.shapes(layout.layer(device.layers["contact"], 0)))
        pads = pya.Region()
        for a,b,c,d in device.pad_bounds.values():
            pads.insert(pya.Box(round(a/layout.dbu),round(b/layout.dbu),round(c/layout.dbu),round(d/layout.dbu)))
        assert (pads-contact).is_empty(), "Every pad must have real contact metal underneath"
        bounds = device.pad_bounds
        x0,y0,x1,y1 = device.core_bounds
        assert abs(bounds["OUT"][0]-x1-device.pad_gap) < 1e-9
        assert abs(bounds["VDD"][1]-y1-device.pad_gap) < 1e-9
        assert abs(y0-bounds["VSS"][3]-device.pad_gap) < 1e-9
        assert bounds["VDD"][0] == bounds["VSS"][0] and bounds["VDD"][2] == bounds["VSS"][2]
        for gate in ("IN",) if kind == "inverter" else ("PA", "PB"):
            assert abs(bounds[gate][2]-x0+device.pad_gap) < 1e-9
        if kind == "nand2":
            assert abs(bounds['PA'][1]-bounds['PB'][3]-device.pad_gap)<1e-8

# The DFF uses one aligned six-pad frame, and all active structures and
# gate-plane routes remain inside the user-visible green core boundary.
for params in (dict(core_columns=2), dict(core_columns=4),
               dict(core_width=360., core_height=360.),
               dict(side_pad_height=60., pad_size=40., pad_height=20.),
               dict(show_pads=False), dict(show_core_outline=False),
               dict(power_tap_count=1), dict(power_tap_count=3),
               dict(uniform_pad_frame=False,side_pad_height=40.,pad_size=30.,pad_height=16.)):
    layout = pya.Layout()
    device = NMOSLogic(kind="dff",load_type="resistor", **params)
    cell = device.create_cell(layout)
    verify_metal_connectivity(layout, cell, device)
    expected_taps = device.power_tap_count or len(set(x for x,y in device.stage_centers))
    assert all(len(taps) == expected_taps for taps in device.power_taps.values())
    x0,y0,x1,y1 = device.core_bounds
    core = pya.Region(pya.Box(round(x0/layout.dbu), round(y0/layout.dbu),
                             round(x1/layout.dbu), round(y1/layout.dbu)))
    for role in ("channel", "resistor", "gate", "metal2"):
        assert (device.preview_regions[role]-core).is_empty(), role
    if device.show_pads:
        b = device.pad_bounds
        assert b["VDD"][0] == b["VSS"][0] == b["D"][0] == b["CLK"][0]
        assert b["VDD"][2] == b["VSS"][2] == b["Q"][2] == b["QB"][2]
        assert b["D"][3] == b["Q"][3] == y1
        assert b["CLK"][1] == b["QB"][1] == y0
        assert b["VDD"][1] == y1+device.pad_gap
        assert b["VSS"][3] == y0-device.pad_gap
        if device.uniform_pad_frame:
            thickness = b["VDD"][3]-b["VDD"][1]
            for net in ("D","CLK","Q","QB"):
                assert abs(b[net][2]-b[net][0]-thickness) < 1e-8
            assert abs(b["D"][1]-b["CLK"][3]-device.pad_gap) < 1e-8
            assert abs(b["Q"][1]-b["QB"][3]-device.pad_gap) < 1e-8
    for net,path in device.route_paths:
        # These are the original grid paths, before smoothing and frame
        # trimming. Actual emitted gate polygons were checked above.
        rx0,ry0,rx1,ry1=getattr(device,'routing_core_bounds',device.core_bounds)
        pitch = device.routing_pitch or device.wire_width+device.spacing
        for layer,gx,gy in path:
            if not (rx0 <= gx*pitch <= rx1 and ry0 <= gy*pitch <= ry1):
                assert layer == 0  # Outer connections use only contact metal.

try:
    NMOSLogic(kind="dff", core_width=10., core_height=10.).create_cell(pya.Layout())
except ValueError as exc:
    assert "Core region too small" in str(exc)
else:
    raise AssertionError("Undersized explicit core was accepted")

for base in (11,):
    layout = pya.Layout()
    device = NMOSLogic(kind="dff", stack_base=base, show_labels=False,
                       show_core_outline=False, show_pad_markers=False)
    cell = device.create_cell(layout)
    used = {layout.get_info(index).layer for index in layout.layer_indexes()
            if not cell.shapes(index).is_empty()}
    assert used == {base,base+1,base+2,base+4}, "Only existing LabPDK process masks may be required"
try:
    NMOSLogic(kind="dff", stack_base=21)
except ValueError:
    pass
else:
    raise AssertionError("Second process group must not be selected for this module")

# The original Python API keeps its explicit compact-DFF contract above.
# Generalized GUI/PCell geometry, editing, previews and save/reopen coverage
# is in mos_logic_klayout_smoke.py for all 18 current Function declarations.
from nmos_logic_tools import logic_parameters
wiregap_defaults={p.key:p.default for p in logic_parameters('dff') if p.key!='cell_name'}
wiregap_defaults['load_type']='resistor'
for gap in (1.5,2.5):
    values=dict(wiregap_defaults);values.pop('spacing')
    layout=pya.Layout();layout.dbu=.001
    device=NMOSLogic(kind='dff',wire_gap=gap,**values)
    cell=device.create_cell(layout)
    assert device.wire_gap==device.spacing==gap
    verify_metal_connectivity(layout,cell,device)
    assert (len(device.mos),len(device.resistors))==(18,10)
    assert device.channel_width==10. and device.channel_length==4.
print('PASS: legacy transistor histories, local-route nets, native geometry, DBU and compact DFF API')
