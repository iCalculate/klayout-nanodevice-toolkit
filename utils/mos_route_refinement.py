"""Straighten complete MOS wire trees in fabrication coordinates.

The router's grid is a topology aid. This pass includes local device escapes
and global routes in the same graph, so grid access points are not mistaken
for electrical terminals. Device bodies and pads stay fixed; openings and
wire attachment positions may slide when the final geometry remains valid.
"""
import copy
from itertools import product

import pya

from utils.logic_smoothing import _chains, _compress


def wire_measures(paths, pitch, dbu):
    length = 0
    bends = jogs = 0
    for path in paths:
        lengths = [abs(a[0]-b[0])+abs(a[1]-b[1]) for a,b in zip(path,path[1:])]
        length += sum(lengths)
        bends += max(0,len(path)-2)
        if len(path) > 2:
            jogs += sum(0 < value < pitch-1 for value in lengths)
    return dict(length_um=length*dbu,bends=bends,short_jogs=jogs)


def refine_routes(device,layout,cell):
    d,dbu = device,layout.dbu
    half = d.wire_width/(2*dbu)
    gap = round(d.spacing/dbu)-1
    pitch = round((d.routing_pitch or d.wire_width+d.spacing)/dbu)
    body_fixed = {key:region.merged() for key,region in d.fabrication_body.items()}
    vias = sorted(set(d.fabrication_vias))
    landing = (d.via_size+2*d.enclosure)/(2*dbu)

    def fixed_for(locations):
        result = {key:region.dup() for key,region in body_fixed.items()}
        for net,x,y,mask in locations:
            for layer in (11,mask):
                result.setdefault((net,layer),pya.Region()).insert(
                    pya.Box(round(x-landing),round(y-landing),round(x+landing),round(y+landing)))
        return {key:region.merged() for key,region in result.items()}

    fixed = fixed_for(vias)

    def stroke(paths):
        result = pya.Region()
        for path in paths:
            for a,b in zip(path,path[1:]):
                result.insert(pya.Box(round(min(a[0],b[0])-half),round(min(a[1],b[1])-half),
                                      round(max(a[0],b[0])+half),round(max(a[1],b[1])+half)))
        return result.merged()

    def union(items):
        result = pya.Region()
        for item in items:result += item
        return result.merged()

    paths,anchors,body_anchors,regions = {},{},{},{}
    for key,raw in d.fabrication_wires.items():
        anchors[key] = set()
        body_anchors[key] = set()
        nonzero = stroke([[a,b] for path in raw for a,b in zip(path,path[1:]) if a != b])
        for path in raw:
            for a,b in zip(path,path[1:]):
                if a == b:
                    dot = pya.Region(pya.Box(round(a[0]-half),round(a[1]-half),round(a[0]+half),round(a[1]+half)))
                    if not (dot-nonzero).is_empty():
                        fixed.setdefault(key,pya.Region()).insert(dot)
                        body_fixed.setdefault(key,pya.Region()).insert(dot)
            for x,y in (path[0],path[-1]):
                probe = pya.Region(pya.Box(round(x-half)-1,round(y-half)-1,round(x+half)+1,round(y+half)+1))
                if not (probe&fixed.get(key,pya.Region())).is_empty():anchors[key].add((x,y))
                if not (probe&body_fixed.get(key,pya.Region())).is_empty():body_anchors[key].add((x,y))
        anchors[key].update((x,y) for net,x,y,mask in vias if key in ((net,11),(net,mask)))
        segments = [(a,b) for path in raw for a,b in zip(path,path[1:])]
        paths[key] = _chains(segments,anchors[key])
        regions[key] = stroke(paths[key])
    keys = set(fixed)|set(paths)
    for key in keys:
        paths.setdefault(key,[]);anchors.setdefault(key,set());body_anchors.setdefault(key,set());regions.setdefault(key,pya.Region())
    old_masks = {mask:pya.Region(cell.shapes(layout.layer(mask,0))).merged() for mask in (11,12,15,16)}
    stats = dict(chains_changed=0,junctions_aligned=0,vias_aligned=0,via_groups_aligned=0,reverted=False)
    for mask in (11,15,16):
        reconstructed = union(fixed.get(k,pya.Region())+regions[k] for k in keys if k[1] == mask)
        if not (reconstructed^old_masks[mask]).is_empty():
            d.route_refinement = dict(stats,skipped="nonuniform wire geometry")
            return
    before = wire_measures([p for value in paths.values() for p in value],pitch,dbu)
    original_regions = {k:r.dup() for k,r in regions.items()}
    body = union(pya.Region(pya.Box(*[round(v/dbu) for v in bounds])) for bounds in d.electrode_bodies).sized(gap)
    film = union(d.preview_regions.get(role,pya.Region()) for role in ("channel","p_channel","resistor"))
    core = pya.Region(pya.Box(*[round(v/dbu) for v in d.core_bounds]))

    def measure(value):
        m = wire_measures(value,pitch,dbu)
        return m["length_um"]+pitch*dbu*(4*m["bends"]+6*m["short_jogs"])

    def choices(old,a=None,b=None):
        a,b = a or old[0],b or old[-1]
        candidates = [[a,(a[0],b[1]),b],[a,(b[0],a[1]),b]]
        for x in {p[0] for p in old}:candidates.append([a,(x,a[1]),(x,b[1]),b])
        for y in {p[1] for p in old}:candidates.append([a,(a[0],y),(b[0],y),b])
        if a == old[0] and b == old[-1]:
            for i in range(len(old)-2):
                for j in range(i+2,min(len(old),i+6)):
                    p,q = old[i],old[j]
                    for corner in ((p[0],q[1]),(q[0],p[1])):
                        candidates.append(old[:i]+[p,corner,q]+old[j+1:])
        else:
            kept = list(old);kept[0],kept[-1] = a,b
            if len(kept)>2:
                kept[-2] = (b[0],kept[-2][1]) if old[-2][0] == old[-1][0] else (kept[-2][0],b[1])
                candidates.append(kept)
        result = set()
        for value in candidates:
            value = _compress(value)
            if len(value)<2 or value[0] == value[-1]:continue
            if any(a[0] != b[0] and a[1] != b[1] for a,b in zip(value,value[1:])):continue
            result.add(tuple(value))
        return [list(value) for value in sorted(result)]

    def via_choices(key,arm,location):
        options = choices(arm,b=location)
        # A wire endpoint inside a probe pad is not a fixed electrical pin.
        # Slide it within the same pad while moving the opening, rather than
        # transferring an off-grid dogleg from one layer to the other.
        net,mask = key
        if mask == 15 and net in d.pad_bounds:
            a,b,c,e = [round(v/dbu) for v in d.pad_bounds[net]]
            start = arm[0]
            if a+half <= start[0] <= c-half and b+half <= start[1] <= e-half:
                for candidate in ((start[0],location[1]),(location[0],start[1])):
                    if a+half <= candidate[0] <= c-half and b+half <= candidate[1] <= e-half:
                        options.extend(choices(arm,a=candidate,b=location))
        return options

    def context(key):
        net,mask = key
        same = union(fixed.get(k,pya.Region())+regions[k] for k in keys if k[1] == mask and k[0] != net).sized(gap)
        opposite = union(fixed.get(k,pya.Region())+regions[k] for k in keys
                         if k[0] != net and ((mask == 11 and k[1] in (15,16)) or (mask != 11 and k[1] == 11)))
        cross = ((fixed.get(key,pya.Region())+regions[key])&opposite).merged()
        allowed = (original_regions[key]+fixed.get(key,pya.Region())).sized(1)
        forbidden = (body+film.sized(gap))-allowed
        if mask in (15,16):
            same += union(fixed.get(k,pya.Region())+regions[k] for k in keys if k[1] in (15,16) and k[1] != mask)
        envelope = core+allowed
        if net in d.pad_bounds:
            a,b,c,e = [round(v/dbu) for v in d.pad_bounds[net]]
            x0,y0,x1,y1 = [round(v/dbu) for v in d.core_bounds]
            if net == "VDD":corridor = (x0,y1,x1,e)
            elif net == "VSS":corridor = (x0,b,x1,y0)
            elif net in d.circuit.inputs:corridor = (a,b,x0,e)
            else:corridor = (x1,b,c,e)
            envelope += pya.Region(pya.Box(*corridor))
        return same,opposite,cross,forbidden,envelope

    def safe(key,proposed,ctx):
        same,opposite,old_cross,forbidden,envelope = ctx
        if not (proposed&same).is_empty() or not (proposed&forbidden).is_empty():return False
        if not (proposed-envelope).is_empty():return False
        metal = (fixed.get(key,pya.Region())+proposed).merged()
        if not metal.space_check(gap).is_empty():return False
        cross = (metal&opposite).merged()
        return cross.count() <= old_cross.count() and cross.area() <= old_cross.area()

    for _ in range(3):
        changed = False
        for key in sorted(keys):
            chains = paths[key]
            ctx = context(key)
            for i,old in enumerate(chains):
                if len(old)<3:continue
                score = measure([old]);old_length = wire_measures([old],pitch,dbu)["length_um"]
                for candidate in sorted(choices(old),key=lambda p:(measure([p]),p)):
                    if measure([candidate]) >= score-1e-7:break
                    if wire_measures([candidate],pitch,dbu)["length_um"] > old_length+1e-7:continue
                    proposed = stroke(chains[:i]+[candidate]+chains[i+1:])
                    if safe(key,proposed,ctx):
                        chains[i] = candidate;regions[key] = proposed
                        stats["chains_changed"] += 1;changed = True;ctx = context(key)
                        break
            endpoints = {}
            for i,path in enumerate(chains):
                for point in (path[0],path[-1]):endpoints.setdefault(point,[]).append(i)
            for junction,ids in sorted(endpoints.items()):
                if len(ids)<3 or junction in anchors[key]:continue
                ids = [i for i in ids if junction in (chains[i][0],chains[i][-1])]
                if len(ids)<3:continue
                arms = [chains[i] if chains[i][-1] == junction else list(reversed(chains[i])) for i in ids]
                near = [p for arm in arms for p in arm if abs(p[0]-junction[0])+abs(p[1]-junction[1]) <= 2*pitch]
                locations = {(x,y) for x in {p[0] for p in near} for y in {p[1] for p in near}}
                old_score = measure(arms);old_length = wire_measures(arms,pitch,dbu)["length_um"]
                best = None
                for location in sorted(locations):
                    if location == junction:continue
                    candidates = []
                    for arm in arms:
                        options = choices(arm,b=location)
                        if not options:break
                        candidates.append(min(options,key=lambda p:(measure([p]),p)))
                    if len(candidates) != len(arms) or measure(candidates) >= old_score-1e-7:continue
                    if wire_measures(candidates,pitch,dbu)["length_um"] > old_length+1e-7:continue
                    updated = list(chains)
                    for i,path in zip(ids,candidates):updated[i] = path
                    proposed = stroke(updated)
                    if safe(key,proposed,ctx) and (best is None or measure(candidates)<best[0]):
                        best = measure(candidates),updated,proposed
                if best:
                    _,chains,regions[key] = best;paths[key] = chains
                    stats["junctions_aligned"] += 1;changed = True;ctx = context(key)
        if not changed:break

    moved = []
    for index,(net,x,y,mask) in enumerate(list(vias)):
        point = (x,y);pair = ((net,11),(net,mask))
        if any(point in body_anchors[key] for key in pair):continue
        incident = {key:[i for i,p in enumerate(paths[key]) if point in (p[0],p[-1])] for key in pair}
        if any(not ids for ids in incident.values()):continue
        arms = [(key,i,paths[key][i] if paths[key][i][-1] == point else list(reversed(paths[key][i])))
                for key,ids in incident.items() for i in ids]
        if len(arms)>4:continue
        near = [p for _,_,arm in arms for p in arm if abs(p[0]-x)+abs(p[1]-y)<=2*pitch]
        locations = {(a,b) for a in {p[0] for p in near}|{x} for b in {p[1] for p in near}|{y}
                     if 0<abs(a-x)+abs(b-y)<=pitch}
        old_score = measure([p for _,_,p in arms]);old_length = wire_measures([p for _,_,p in arms],pitch,dbu)["length_um"]
        old_fixed = fixed
        contexts = {key:context(key) for key in pair}
        best = None
        for location in sorted(locations,key=lambda p:(abs(p[0]-x)+abs(p[1]-y),p))[:12]:
            options = [sorted(via_choices(key,arm,location),key=lambda p:(measure([p]),p))[:2] for key,_,arm in arms]
            for replacements in product(*options):
                score = measure(replacements)
                if score >= old_score-1e-7 or (best is not None and score>=best[0]):continue
                if wire_measures(replacements,pitch,dbu)["length_um"]>old_length+1e-7:continue
                updated = {key:list(paths[key]) for key in pair}
                for (key,i,_),path in zip(arms,replacements):updated[key][i] = path
                proposed = {key:stroke(updated[key]) for key in pair}
                proposed_vias = list(vias);proposed_vias[index] = (net,*location,mask)
                fixed = fixed_for(proposed_vias)
                if all(safe(key,proposed[key],contexts[key]) for key in pair):
                    best = score,location,updated,proposed,proposed_vias,fixed
                fixed = old_fixed
        if best:
            _,location,updated,proposed,vias,fixed = best
            for key in pair:
                paths[key],regions[key] = updated[key],proposed[key]
                anchors[key].discard(point);anchors[key].add(location)
            moved.append((net,point,location));stats["vias_aligned"] += 1

    # Two openings can constrain one another: moving only one transfers a
    # dogleg to the opposite end of their connecting trunk. Move that trunk
    # and both openings together, while retargeting every incident branch.
    for key in sorted(keys):
        if key[1] != 11:continue
        net = key[0]
        by_point = {(x,y):i for i,(owner,x,y,_) in enumerate(vias) if owner == net}
        bridges = [p for p in paths[key] if len(p) == 2 and all(pt in by_point for pt in p)]
        for bridge in bridges:
            if any(p not in by_point for p in bridge):continue
            if abs(bridge[0][0]-bridge[1][0])+abs(bridge[0][1]-bridge[1][1])>4*pitch:continue
            ids = [by_point[p] for p in bridge]
            positions = {(vias[i][1],vias[i][2]) for i in ids}
            pair = {(net,layer) for i in ids for layer in (11,vias[i][3])}
            if any(pos in body_anchors[k] for pos in positions for k in pair):continue
            affected = [(k,i,p) for k in pair for i,p in enumerate(paths[k]) if p[0] in positions or p[-1] in positions]
            if len(affected)>6:continue
            axis = 0 if bridge[0][0] == bridge[1][0] else 1
            offsets = {p[axis]-bridge[0][axis] for _,_,arm in affected for p in arm
                       if 0<abs(p[axis]-bridge[0][axis])<=pitch}
            old_score = measure([p for _,_,p in affected]);old_length = wire_measures([p for _,_,p in affected],pitch,dbu)["length_um"]
            old_fixed = fixed;contexts = {k:context(k) for k in pair};best = None
            for offset in sorted(offsets,key=lambda value:(abs(value),value))[:6]:
                mapping = {p:tuple(p[j]+(offset if j == axis else 0) for j in (0,1)) for p in positions}
                options = [sorted(choices(p,a=mapping.get(p[0],p[0]),b=mapping.get(p[-1],p[-1])),
                                  key=lambda value:(measure([value]),value))[:2] for _,_,p in affected]
                for replacements in product(*options):
                    score = measure(replacements)
                    if score>=old_score-1e-7 or (best is not None and score>=best[0]):continue
                    if wire_measures(replacements,pitch,dbu)["length_um"]>old_length+1e-7:continue
                    updated = {k:list(paths[k]) for k in pair}
                    for (k,i,_),path in zip(affected,replacements):updated[k][i] = path
                    proposed = {k:stroke(updated[k]) for k in pair}
                    candidate_vias = list(vias)
                    for i in ids:
                        owner,x,y,mask = vias[i];candidate_vias[i] = (owner,*mapping[(x,y)],mask)
                    fixed = fixed_for(candidate_vias)
                    if all(safe(k,proposed[k],contexts[k]) for k in pair):
                        best = score,updated,proposed,candidate_vias,fixed,mapping
                    fixed = old_fixed
            if best:
                _,updated,proposed,vias,fixed,mapping = best
                for k in pair:
                    paths[k],regions[k] = updated[k],proposed[k]
                    for old,new in mapping.items():
                        anchors[k].discard(old);anchors[k].add(new)
                moved.extend((net,old,new) for old,new in mapping.items())
                stats["vias_aligned"] += len(ids);stats["via_groups_aligned"] += 1
                by_point = {(x,y):i for i,(owner,x,y,_) in enumerate(vias) if owner == net}

    new_masks = {mask:union(fixed.get(k,pya.Region())+regions[k] for k in keys if k[1] == mask) for mask in (11,15,16)}
    opening_half = d.via_size/(2*dbu)
    new_masks[12] = union(pya.Region(pya.Box(round(x-opening_half),round(y-opening_half),round(x+opening_half),round(y+opening_half)))
                          for _,x,y,_ in vias)
    for mask,region in new_masks.items():
        cell.shapes(layout.layer(mask,0)).clear();cell.shapes(layout.layer(mask,0)).insert(region)
    try:
        d._validate_geometry(layout,cell)
        from utils.logic_quality import layout_quality
        local = copy.copy(d);local.x=local.y=local.rotation=0
        layout_quality(layout,cell,local)
    except ValueError:
        for mask,region in old_masks.items():
            cell.shapes(layout.layer(mask,0)).clear();cell.shapes(layout.layer(mask,0)).insert(region)
        d.route_refinement = dict(stats,reverted=True,before=before,after=before)
        return
    for key in keys:d.conductors_by_net[key] = fixed.get(key,pya.Region())+regions[key]
    d.preview_regions["gate"] = union(region for key,region in fixed.items() if key[1] == 11)
    d.preview_regions["metal2"] = union(region for key,region in regions.items() if key[1] == 11)
    d.preview_regions["contact"] = union(region for key,region in fixed.items() if key[1] == 15)
    d.preview_regions["metal1"] = union(region for key,region in regions.items() if key[1] == 15)
    if d.family == "cmos":d.preview_regions["p_contact"] = new_masks[16]
    after = wire_measures([p for value in paths.values() for p in value],pitch,dbu)
    d.fabrication_wires = paths
    d.fabrication_vias = vias
    d.fabrication_body,d.fabrication_fixed = body_fixed,fixed
    d.preview_regions["via12"] = new_masks[12]
    for net,old,new in moved:
        old_um = (old[0]*dbu,old[1]*dbu)
        if old_um in d.route_vias.get(net,set()):
            d.route_vias[net].remove(old_um);d.route_vias[net].add((new[0]*dbu,new[1]*dbu))
    d.route_refinement = dict(stats,before=before,after=after)
