"""Fit MOS pad frames while preserving full-width, inward-facing leads."""
import copy
import math

import pya


def pad_access_region(device, net, dbu, core=None, pads=None):
    core = core or device.core_bounds
    pads = pads or device.pad_bounds
    x0,y0,x1,y1 = [round(v/dbu) for v in core]
    result = pya.Region(pya.Box(x0,y0,x1,y1))
    if net not in pads:return result
    a,b,c,e = [round(v/dbu) for v in pads[net]]
    result.insert(pya.Box(a,b,c,e))
    if net in device.circuit.inputs:bridge = a,b,x0,e
    elif net in device.circuit.outputs:bridge = x1,b,c,e
    elif net == "VDD":bridge = x0,y1,x1,e
    else:bridge = x0,b,x1,y0
    result.insert(pya.Box(*bridge))
    return result.merged()


def pad_access_errors(device, dbu):
    """Report real conductor footprints outside their own pad/corridor."""
    errors = []
    if not device.show_pads:return errors
    for (net,mask),metal in device.conductors_by_net.items():
        outside = metal-pad_access_region(device,net,dbu)
        if not outside.is_empty():
            errors.append(dict(net=net,mask=mask,bounds=str(outside.bbox())))
    return errors


def compact_mos_pad_frame(d, layout, cell):
    previous_compaction = getattr(d,"frame_compaction",{})
    if not (d.show_pads and d.uniform_pad_frame):return
    from utils.logic_quality import layout_quality
    dbu = layout.dbu
    half = round(d.wire_width/(2*dbu))
    old_core = tuple(round(v/dbu) for v in d.core_bounds)
    old_pads = dict(d.pad_bounds)
    gap = round(d.pad_gap/dbu)
    def rect(bounds):return pya.Region(pya.Box(*[round(v/dbu) for v in bounds]))
    def union(items):
        result = pya.Region()
        for region in items:result += region
        return result.merged()
    def stroke(paths):
        return union(pya.Region(pya.Box(min(a[0],b[0])-half,min(a[1],b[1])-half,
                                        max(a[0],b[0])+half,max(a[1],b[1])+half))
                     for path in paths for a,b in zip(path,path[1:]))
    original_wires = d.fabrication_wires
    pads_region = union(rect(b) for b in old_pads.values())
    pad_caps = pads_region.sized(half+1)
    fixed = union(d.preview_regions.get(role,pya.Region()) for role in ("channel","p_channel","resistor"))
    fixed += d.preview_regions["via12"]-pads_region
    fixed += union(region-pad_caps for region in d.fabrication_fixed.values())
    occupied = [fixed.dup(),fixed.dup()]
    wire_regions = {key:stroke(paths) for key,paths in original_wires.items()}
    for (net,mask),paths in original_wires.items():
        pad = [round(v/dbu) for v in old_pads[net]] if net in old_pads else None
        def inside(p):return pad and pad[0]-1 <= p[0] <= pad[2]+1 and pad[1]-1 <= p[1] <= pad[3]+1
        for path in paths:
            for a,b in zip(path,path[1:]):
                shape = stroke([[a,b]])
                shape -= pad_caps
                for axis in (0,1):
                    normal = a[1] == b[1] if axis == 0 else a[0] == b[0]
                    side = net in d.circuit.inputs+d.circuit.outputs if axis == 0 else net in ("VDD","VSS")
                    if mask not in (11,15) or not ((inside(a) or inside(b)) and normal and side):occupied[axis] += shape
    target = list(old_core)
    if not d.core_width:
        b = occupied[0].bbox();target[0],target[2] = max(target[0],b.left),min(target[2],b.right)
    if not d.core_height:
        b = occupied[1].bbox();target[1],target[3] = max(target[1],b.bottom),min(target[3],b.top)
    min_slot = round((d.via_size+2*d.enclosure)/dbu)
    minimum_height = max(len(d.circuit.inputs),len(d.circuit.outputs))*(min_slot+gap)-gap
    thickness = round(d.pad_size/dbu);bar = round(d.pad_height/dbu)

    def side_landings(x0,x1):
        result = {}
        for nets,left in ((d.circuit.inputs,True),(d.circuit.outputs,False)):
            x = x0-gap if left else x1+gap
            strip = pya.Region(pya.Box(x if left else x-1,old_core[1]-bar-gap,
                                       x+1 if left else x,old_core[3]+bar+gap))
            for net in nets:
                hit = wire_regions.get((net,15),pya.Region())&strip
                if not hit.is_empty():result[net] = hit.bbox().bottom,hit.bbox().top
        return result

    def heights(x0,x1):
        """Solve the two-variable pad-slot fit, including the whole lead width."""
        lo,hi = (old_core[1],old_core[3]) if d.core_height else (target[1],target[3])
        constraints = [(1,0,lo),(-1,0,-old_core[1]),(0,-1,-hi),(0,1,old_core[3]),(1,-1,-minimum_height)]
        landings = side_landings(x0,x1)
        for nets in (d.circuit.inputs,d.circuit.outputs):
            k = len(nets)
            for i,net in enumerate(nets):
                if net not in landings:continue
                low,high = landings[net]
                constraints.extend(((i+1,k-i-1,k*low-(k-i-1)*gap),(-i,-(k-i),-k*high-i*gap)))
        points = set()
        for i,(a,b,c) in enumerate(constraints):
            for x,y,z in constraints[:i]:
                det = a*y-b*x
                if not det:continue
                lower,upper = (c*y-b*z)/det,(a*z-c*x)/det
                for l in (math.floor(lower)-1,math.floor(lower),math.ceil(lower),math.ceil(lower)+1):
                    for u in (math.floor(upper)-1,math.floor(upper),math.ceil(upper),math.ceil(upper)+1):
                        if all(a*l+b*u <= c+1e-7 for a,b,c in constraints):points.add((l,u))
        return sorted(points,key=lambda p:(p[1]-p[0],abs(p[0]-lo)+abs(p[1]-hi),p))[:6],landings

    def clip_paths(paths,allowed):
        centre = allowed.sized(-half)
        result = []
        for path in paths:
            for a,b in zip(path,path[1:]):
                if a == b:continue
                vertical = a[0] == b[0]
                strip = pya.Region(pya.Box(a[0],min(a[1],b[1]),a[0]+1,max(a[1],b[1]))) if vertical else pya.Region(
                    pya.Box(min(a[0],b[0]),a[1],max(a[0],b[0]),a[1]+1))
                for poly in (strip&centre).each():
                    box = poly.bbox()
                    p,q = ((a[0],box.bottom),(a[0],box.top)) if vertical else ((box.left,a[1]),(box.right,a[1]))
                    if p != q:result.append([p,q])
        return result

    original_probes = list(d.conductor_terminals)
    old_contact = pya.Region(cell.shapes(layout.layer(15,0))).merged()
    def candidate(core,landings):
        x0,y0,x1,y1 = core
        left,right = x0-gap-thickness,x1+gap+thickness
        bottom,top = y0-gap-bar,y1+gap+bar
        pads = {}
        for nets,is_left in ((d.circuit.inputs,True),(d.circuit.outputs,False)):
            h = (y1-y0-(len(nets)-1)*gap)/len(nets)
            for i,net in enumerate(nets):
                t = round(y1-i*(h+gap));b = round(y1-i*(h+gap)-h)
                if net in landings and not (b <= landings[net][0] and landings[net][1] <= t):return None
                pads[net] = (left,b,x0-gap,t) if is_left else (x1+gap,b,right,t)
        pads.update(VDD=(left,y1+gap,right,top),VSS=(left,bottom,right,y0-gap))
        pads_um = {net:tuple(v*dbu for v in b) for net,b in pads.items()}
        core_um = tuple(v*dbu for v in core)
        allowed = {net:pad_access_region(d,net,dbu,core_um,pads_um) for net,_ in d.conductors_by_net}
        paths = {key:clip_paths(value,allowed[key[0]]) if key[1] == 15 else value for key,value in original_wires.items()}
        fixed,body = {},{}
        for name,dest in (("fabrication_fixed",fixed),("fabrication_body",body)):
            for key,region in getattr(d,name).items():
                net,mask = key
                if mask == 15:
                    if net in pads:region = region-rect(old_pads[net])+pya.Region(pya.Box(*pads[net]))
                    region = region & allowed[net]
                dest[key] = region
        updates = dict(d.conductors_by_net)
        for key in set(paths)|set(fixed):
            if key[1] == 15:updates[key] = (fixed.get(key,pya.Region())+stroke(paths.get(key,[]))).merged()
        contact = union(region for key,region in updates.items() if key[1] == 15)
        if not contact.space_check(round(d.spacing/dbu)-1).is_empty():return None
        probes = [(net,x,y,mask) for net,x,y,mask in original_probes if mask != 15 or net not in old_pads or
                  not rect(old_pads[net]).bbox().contains(pya.Point(round(x/dbu),round(y/dbu)))]
        for net,b in pads.items():probes.append((net,(b[0]+b[2])*dbu/2,(b[1]+b[3])*dbu/2,15))
        saved_probes,saved_core = d.conductor_terminals,d.core_bounds
        d.conductor_terminals,d.core_bounds = probes,core_um
        cell.shapes(layout.layer(15,0)).clear();cell.shapes(layout.layer(15,0)).insert(contact)
        try:
            d._validate_geometry(layout,cell)
            local = copy.copy(d);local.x=local.y=local.rotation=0
            layout_quality(layout,cell,local)
        except ValueError:return None
        finally:
            d.conductor_terminals,d.core_bounds = saved_probes,saved_core
            cell.shapes(layout.layer(15,0)).clear();cell.shapes(layout.layer(15,0)).insert(old_contact)
        return core_um,pads_um,updates,probes,contact,paths,fixed,body

    xs = [(target[0],target[2])]
    for side in (0,2):
        delta = target[side]-old_core[side]
        while abs(delta)>1:
            delta = int(delta/2)
            x = [old_core[0],old_core[2]];x[side//2] += delta
            xs.append(tuple(x))
    xs.append((old_core[0],old_core[2]))
    accepted = None
    for x0,x1 in sorted(set(xs),key=lambda p:p[1]-p[0]):
        options,landings = heights(x0,x1)
        for lower,upper in options:
            accepted = candidate((x0,lower,x1,upper),landings)
            if accepted is not None:break
        if accepted is not None:break
    if accepted is None:return
    core,pads,updates,probes,contact,paths,fixed,body = accepted
    d.core_bounds,d.pad_bounds,d.conductors_by_net,d.conductor_terminals = core,pads,updates,probes
    d.fabrication_wires,d.fabrication_fixed,d.fabrication_body = paths,fixed,body
    d.pin_positions = {net:((b[0]+b[2])/2,(b[1]+b[3])/2) for net,b in pads.items()}
    d.preview_regions["contact"] = union(region for key,region in fixed.items() if key[1] == 15)
    d.preview_regions["metal1"] = contact-d.preview_regions["contact"]
    new_pads = union(rect(b) for b in pads.values())
    d.preview_regions["pads"] = new_pads
    cell.shapes(layout.layer(15,0)).clear();cell.shapes(layout.layer(15,0)).insert(contact)
    cell.shapes(layout.layer(d.layers["pads"],0)).clear()
    if d.show_pad_markers:cell.shapes(layout.layer(d.layers["pads"],0)).insert(new_pads)
    from components.logic_circuits import port_label
    d.preview_regions["labels"] = pya.Region()
    if d.export_annotations:cell.shapes(layout.layer(d.layers["labels"],0)).clear()
    for net,(a,b,c,e) in pads.items():
        value = port_label(d.kind,net);size = d.pad_label_size or max(d.label_size,min(d.pad_size/5,d.pad_height/2))
        region = pya.TextGenerator.default_generator().text(value,dbu,size)
        region.transform(pya.Trans(round(((a+c)/2-size*len(value)*.3)/dbu),round(((b+e)/2-size*.35)/dbu)))
        if d.show_labels:d.preview_regions["labels"] += region
        if d.show_labels and d.export_annotations:cell.shapes(layout.layer(d.layers["labels"],0)).insert(region)
    fitted = [round(v/dbu) for v in core]
    d.frame_compaction = dict(left_trim_um=(fitted[0]-old_core[0])*dbu,right_trim_um=(old_core[2]-fitted[2])*dbu,
                             bottom_trim_um=(fitted[1]-old_core[1])*dbu,top_trim_um=(old_core[3]-fitted[3])*dbu)
    for key,value in previous_compaction.items():d.frame_compaction[key] = d.frame_compaction.get(key,0)+value
    for net in ("VDD","VSS"):
        a,b,c,e = pads[net];d.power_taps[net] = [(min(max(x,a),c),(b+e)/2) for x,y in d.power_taps[net]]
