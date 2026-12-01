"""Measure actual logic masks: crossings, openings, footprint and wire area.

Inter-layer overlap is counted only between different electrical nets. Real
openings union conductor islands first, so a via landing is not a crossing.
"""
import pya


def layout_quality(layout,cell,device):
    dbu = layout.dbu
    masks = (11,15,16) if device.family == "cmos" else (11,15)
    regions = {m:pya.Region(cell.begin_shapes_rec(layout.layer(m,0))).merged() for m in masks}
    islands,by_mask = [],{}
    for mask,region in regions.items():
        by_mask[mask] = []
        for polygon in region.each():
            by_mask[mask].append(len(islands))
            islands.append(pya.Region(polygon))
    parent = list(range(len(islands)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    openings = pya.Region(cell.begin_shapes_rec(layout.layer(12,0))).merged()
    for opening in openings.each():
        probe = pya.Region(opening)
        hits = [i for i,region in enumerate(islands) if not (region&probe).is_empty()]
        if len(hits) != 2 or sum(i in by_mask[11] for i in hits) != 1:
            raise ValueError("No local route: an opening must join exactly one gate and one contact island")
        for i in hits[1:]:
            parent[root(i)] = root(hits[0])
    probes = getattr(device,"conductor_terminals",None)
    if probes is None:
        probes = [(net,x,y,15 if plane == 0 else 11) for net,x,y,plane in device.terminals]
        probes += [(net,x,y,15) for net,x,y in device.fet_contacts]
        probes += [(net,x,y,15) for net,(x,y) in device.pin_positions.items()]
    transform = pya.ICplxTrans(1.,device.rotation,False,round(device.x/dbu),round(device.y/dbu))
    owners = {}
    net_components = {}
    for net,x,y,mask in probes:
        point = transform*pya.Point(round(x/dbu),round(y/dbu))
        probe = pya.Region(pya.Box(point.x-1,point.y-1,point.x+1,point.y+1))
        hits = [i for i in by_mask[mask] if not (islands[i]&probe).is_empty()]
        if len(hits) != 1:
            raise ValueError("No local route: missing physical terminal for "+net)
        component = root(hits[0])
        if owners.setdefault(component,net) != net:
            raise ValueError("No local route: shorted nets "+owners[component]+" / "+net)
        if net_components.setdefault(net,component) != component:
            raise ValueError("No local route: open physical net "+net)
    crossings = pya.Region()
    for i in by_mask[11]:
        for mask in masks[1:]:
            for j in by_mask[mask]:
                if root(i) != root(j):
                    crossings += islands[i]&islands[j]
    crossings.merge()
    box = cell.dbbox()
    width,height = box.width(),box.height()
    x0,y0,x1,y1 = device.core_bounds
    # Width-normalized conductor area after removing probe pads and native
    # electrode/gate bodies is a geometry-based wire measure, including local
    # bridges and access stubs that a global-route counter would miss.
    native_bodies = pya.Region()
    for bounds in device.electrode_bodies:
        native_bodies.insert(pya.Box(*[round(v/dbu) for v in bounds]))
    native_bodies.transform(transform)
    pad_region = pya.Region()
    for bounds in device.pad_bounds.values():
        pad_region.insert(pya.Box(*[round(v/dbu) for v in bounds]))
    pad_region.transform(transform)
    gate_body = getattr(device,"designed_gate_region",pya.Region())
    if gate_body.is_empty():
        for stem in device.gate_stems:
            # Legacy DFF gate stems are vertical and start at the native gate.
            cx = stem["center_x"]
            gy = max(y for _,y in stem["points"])
            gate_body.insert(pya.Box(round((cx-device.channel_length/2)/dbu),round(gy/dbu),
                                     round((cx+device.channel_length/2)/dbu),round((gy+device.channel_width+2*device.enclosure)/dbu)))
    gate_body = gate_body.transformed(transform)
    wire_area = (regions[11]-gate_body).area()
    for mask in masks[1:]:
        wire_area += (regions[mask]-pad_region-native_bodies).area()
    from utils.mos_regularity import regularity
    from utils.mos_route_refinement import contact_exit_errors
    off_center = []
    pad_overshoots = []
    floating_islands = 0
    from utils.mos_pad_frame import pad_access_region
    inverse = transform.inverted()
    for mask in masks:
        if mask == 11:continue
        for i in by_mask[mask]:
            owner = owners.get(root(i))
            if owner is not None:
                off_center.extend(contact_exit_errors(device,(owner,mask),islands[i].transformed(inverse),dbu))
    for i,island in enumerate(islands):
        owner = owners.get(root(i))
        if owner is None:floating_islands += 1
        elif device.show_pads and not (island.transformed(inverse)-pad_access_region(device,owner,dbu)).is_empty():
            pad_overshoots.append(owner)
    return dict(width_um=round(width,4),height_um=round(height,4),
                area_um2=round(width*height,4),core_area_um2=round((x1-x0)*(y1-y0),4),
                vias=openings.count(),crossings=crossings.count(),
                crossing_area_um2=round(crossings.area()*dbu*dbu,4),
                max_overlap_span_um=round(max((max(p.bbox().width(),p.bbox().height())*dbu for p in crossings.each()),default=0.),4),
                wire_area_um2=round(wire_area*dbu*dbu,4),
                wire_equivalent_um=round(wire_area*dbu*dbu/device.wire_width,4),
                route_length_um=round(device.routing_stats["length_um"],4),
                bends=device.routing_stats["bends"],
                wire_bends=getattr(device,"route_refinement",{}).get("after",{}).get("bends",device.routing_stats["bends"]),
                short_jogs=getattr(device,"route_refinement",{}).get("after",{}).get("short_jogs",0),
                off_center_contact_exits=len(off_center),
                pad_access_violations=len(pad_overshoots),floating_conductor_islands=floating_islands,
                rotations=getattr(device,"stage_orientations",[0]*len(device.circuit.stages)),
                mirrors=getattr(device,"stage_mirrors",[False]*len(device.circuit.stages)),
                native_style=getattr(device,"native_style","legacy"),**regularity(device))


def quality_score(metrics,wire_width=2.):
    """Equivalent routing distance plus area, rather than HPWL alone."""
    return (metrics["area_um2"]+.7*metrics["core_area_um2"]+10*wire_width*metrics["wire_equivalent_um"]+
            90*wire_width**2*metrics["vias"]+70*wire_width**2*metrics["crossings"]+
            8*metrics["crossing_area_um2"]+12*wire_width**2*metrics.get("wire_bends",metrics["bends"])+
            30*wire_width**2*metrics.get("short_jogs",0))


def routing_pressure(device):
    """Turn actual detours and layer changes into placement-net weights."""
    metrics = {}
    for net,path in device.route_paths:
        item = metrics.setdefault(net,dict(length=0.,vias=0))
        for a,b in zip(path,path[1:]):
            if a[0] != b[0]:
                item["vias"] += 1
            else:
                item["length"] += abs(a[1]-b[1])+abs(a[2]-b[2])
    pitch = device.routing_pitch or device.wire_width+device.spacing
    terminals = {}
    for net,x,y,_ in device.terminals:
        terminals.setdefault(net,[]).append((x,y))
    weights = {}
    for net,item in metrics.items():
        points = terminals.get(net,[])
        span = (max(x for x,y in points)-min(x for x,y in points)+
                max(y for x,y in points)-min(y for x,y in points)) if points else pitch
        detour = item["length"]*pitch/max(pitch,span)
        weights[net] = 1.+min(5.,max(0.,detour-1.)+.3*item["vias"])
    return weights
