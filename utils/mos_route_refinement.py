"""Straighten complete MOS wire trees in fabrication coordinates.

The router's grid is a topology aid. This pass includes local device escapes
and global routes in the same graph, so grid access points are not mistaken
for electrical terminals. Device bodies and pads stay fixed; openings and
wire attachment positions may slide when the final geometry remains valid.
"""
import copy
import math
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


def contact_exit_errors(device, key, wires, dbu):
    """Measure wire centres where they actually cross a native S/D edge."""
    half = round(device.wire_width/(2*dbu))
    electrodes = getattr(device,"contact_electrodes",[])
    bodies = [pya.Box(*[round(v/dbu) for v in e["bounds"]])
              for e in electrodes if (e["net"],e["mask"]) == key]
    own = pya.Region()
    for bounds in bodies:own.insert(bounds)
    errors = []
    for b in bodies:
        cx,cy = round((b.left+b.right)/2),round((b.bottom+b.top)/2)
        # Ignore an inner edge hidden inside a shared source/drain electrode.
        for side,strip,allowed in (
                ("left",pya.Box(b.left-1,b.bottom,b.left,b.top),pya.Box(b.left-1,cy-half-1,b.left,cy+half+1)),
                ("right",pya.Box(b.right,b.bottom,b.right+1,b.top),pya.Box(b.right,cy-half-1,b.right+1,cy+half+1)),
                ("bottom",pya.Box(b.left,b.bottom-1,b.right,b.bottom),pya.Box(cx-half-1,b.bottom-1,cx+half+1,b.bottom)),
                ("top",pya.Box(b.left,b.top,b.right,b.top+1),pya.Box(cx-half-1,b.top,cx+half+1,b.top+1))):
            off = (wires & (pya.Region(strip)-own))-pya.Region(allowed)
            if not off.is_empty():errors.append(dict(bounds=[v*dbu for v in (b.left,b.bottom,b.right,b.top)],side=side))
    return errors


def refine_routes(device,layout,cell,final_pass=False):
    d,dbu = device,layout.dbu
    previous = getattr(d,"route_refinement",None) if final_pass else None
    half = d.wire_width/(2*dbu)
    gap = round(d.spacing/dbu)-1
    pitch = round((d.routing_pitch or d.wire_width+d.spacing)/dbu)
    body_fixed = {key:region.merged() for key,region in d.fabrication_body.items()}
    physical_body = {key:region.dup() for key,region in body_fixed.items()}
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
    stats = dict(chains_changed=0,junctions_aligned=0,vias_aligned=0,via_groups_aligned=0,
                 dead_stubs_removed=0,attachments_aligned=0,via_pairs_removed=0,reverted=False)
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
    contact_film_keepout = {}
    probes = {}
    for net,x,y,mask in d.conductor_terminals:
        probes.setdefault(net,[]).append((mask,round(x/dbu),round(y/dbu)))

    def connected(net,updates,locations=None):
        """Test physical terminals and remaining openings, not grid points."""
        islands,by_mask = [],{}
        for mask in (11,15,16):
            key = net,mask
            region = (fixed.get(key,pya.Region())+updates.get(key,regions.get(key,pya.Region()))).merged()
            by_mask[mask] = []
            for polygon in region.each():
                by_mask[mask].append(len(islands));islands.append(pya.Region(polygon))
        parent = list(range(len(islands)))
        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]];i = parent[i]
            return i
        def hits(mask,x,y):
            point = pya.Region(pya.Box(x-1,y-1,x+1,y+1))
            return [i for i in by_mask[mask] if not (islands[i]&point).is_empty()]
        terminals = list(probes.get(net,[]))
        for owner,x,y,mask in (vias if locations is None else locations):
            if owner != net:continue
            a,b = hits(11,x,y),hits(mask,x,y)
            if len(a) != 1 or len(b) != 1:return False
            parent[root(a[0])] = root(b[0])
            terminals.extend(((11,x,y),(mask,x,y)))
        found = set()
        for mask,x,y in terminals:
            ids = hits(mask,x,y)
            if len(ids) != 1:return False
            found.add(root(ids[0]))
        return len(found) <= 1

    def body_hits(key,point):
        x,y = point
        cap = pya.Region(pya.Box(round(x-half)-1,round(y-half)-1,round(x+half)+1,round(y+half)+1))
        return [pya.Region(poly) for poly in physical_body.get(key,pya.Region()).each()
                if not (pya.Region(poly)&cap).is_empty()]

    def canonicalize(prune=False):
        # Rebuild topology after every edit: overlapping old branches must
        # not survive as duplicate arms or fictitious junctions.
        for key in sorted(keys):
            body_anchors[key] = {p for arm in paths[key] for p in (arm[0],arm[-1]) if body_hits(key,p)}
            anchors[key] = body_anchors[key] | {(x,y) for net,x,y,mask in vias
                                                if key in ((net,11),(net,mask))}
            paths[key] = _chains([(a,b) for arm in paths[key] for a,b in zip(arm,arm[1:])],anchors[key])
            regions[key] = stroke(paths[key])
            if not prune:continue
            while paths[key]:
                degree = {}
                for arm in paths[key]:
                    for end in (arm[0],arm[-1]):degree[end] = degree.get(end,0)+1
                changed = False
                for i,arm in enumerate(paths[key]):
                    if not any(degree[p] == 1 for p in (arm[0],arm[-1])):continue
                    updated = paths[key][:i]+paths[key][i+1:]
                    proposed = stroke(updated)
                    if not (fixed.get(key,pya.Region())+proposed).merged().space_check(gap).is_empty():continue
                    if not connected(key[0],{key:proposed}):continue
                    paths[key],regions[key] = updated,proposed
                    stats["dead_stubs_removed"] += 1;changed = True
                    break
                if not changed:break

    canonicalize(prune=True)

    def measure(value):
        m = wire_measures(value,pitch,dbu)
        return m["length_um"]+pitch*dbu*(4*m["bends"]+6*m["short_jogs"])

    def choices(old,a=None,b=None):
        a,b = a or old[0],b or old[-1]
        if a == b:return [[a]]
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

    def attachment_choices(key,old):
        result = choices(old)
        # An electrode is an area, not a mandatory centreline attachment.
        # Slide the wire cap along the same fixed island to remove a jog.
        for end,other in ((0,-1),(-1,0)):
            point = old[end];bodies = body_hits(key,point)
            if not bodies:continue
            locations = {(point[0],p[1]) for p in old}|{(p[0],point[1]) for p in old}
            for body in bodies:
                box = body.bbox()
                locations.update((point[0],min(max(p[1],box.bottom),box.top)) for p in old)
                locations.update((min(max(p[0],box.left),box.right),point[1]) for p in old)
            for location in sorted(locations):
                if location == point or sum(abs(a-b) for a,b in zip(point,location)) > 2*pitch:continue
                x,y = location
                cap = pya.Region(pya.Box(round(x-half)-1,round(y-half)-1,round(x+half)+1,round(y+half)+1))
                if not any(not (body&cap).is_empty() for body in bodies):continue
                result.extend(choices(old,a=location) if end == 0 else choices(old,b=location))
        return result

    def via_choices(key,arm,location):
        options = choices(arm,b=location)
        for body in body_hits(key,arm[0]):
            for start in ((arm[0][0],location[1]),(location[0],arm[0][1])):
                x,y = start
                cap = pya.Region(pya.Box(round(x-half)-1,round(y-half)-1,round(x+half)+1,round(y+half)+1))
                if not (body&cap).is_empty():options.extend(choices(arm,a=start,b=location))
        # A load/source neck already on this net can serve as the trunk for
        # an outgoing branch. Reuse it instead of leaving the electrode at
        # its corner just to reach a nearby opening.
        if body_hits(key,arm[0]):
            for chain in paths[key]:
                for a,b in zip(chain,chain[1:]):
                    if a[0] == b[0]:point = (a[0],location[1])
                    else:point = (location[0],a[1])
                    if (min(a[0],b[0]) <= point[0] <= max(a[0],b[0]) and
                        min(a[1],b[1]) <= point[1] <= max(a[1],b[1]) and
                        abs(point[0]-arm[0][0])+abs(point[1]-arm[0][1]) <= 4*pitch and
                        point not in arm):
                        options.extend(choices(arm,a=point,b=location))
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
        # Permit access to another point on the same gate electrode. Keep
        # all new metal off semiconductor and foreign electrode bodies.
        access = physical_body.get(key,pya.Region()).sized(round(half)+gap)
        if mask == 11:
            foreign_body = union(region for (owner,layer),region in physical_body.items()
                                 if layer in (15,16) and owner != net)
            access -= film+foreign_body
        else:
            if key not in contact_film_keepout:
                own,foreign = pya.Region(),pya.Region()
                for polygon in film.merged().each():
                    piece = pya.Region(polygon)
                    if not (piece&physical_body.get(key,pya.Region())).is_empty():own += piece
                    else:foreign += piece
                # A lead can leave another point on its own S/D perimeter.
                # It still cannot cover new semiconductor, and foreign
                # devices retain the complete material clearance.
                contact_film_keepout[key] = own+foreign.sized(gap)
            access -= contact_film_keepout[key]
        forbidden = (body+film.sized(gap))-(allowed+access)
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

    def safe(key,proposed,ctx,check_crossings=True):
        same,opposite,old_cross,forbidden,envelope = ctx
        if not (proposed&same).is_empty() or not (proposed&forbidden).is_empty():return False
        if not (proposed-envelope).is_empty():return False
        metal = (fixed.get(key,pya.Region())+proposed).merged()
        if not metal.space_check(gap).is_empty():return False
        if key[1] in (15,16) and contact_exit_errors(d,key,proposed,dbu):return False
        cross = (metal&opposite).merged()
        return not check_crossings or (cross.count() <= old_cross.count() and cross.area() <= old_cross.area())

    # Zero-length access strokes are raster caps, not device electrodes.
    # Keep them only if removing them would disconnect a physical terminal.
    for key in sorted(keys):
        extra = body_fixed.get(key,pya.Region())-physical_body.get(key,pya.Region())
        if extra.is_empty():continue
        saved_body,saved_fixed = body_fixed.get(key,pya.Region()),fixed
        body_fixed[key] = physical_body.get(key,pya.Region()).dup()
        fixed = fixed_for(vias)
        metal = (fixed.get(key,pya.Region())+regions[key]).merged()
        if connected(key[0],{}) and metal.space_check(gap).is_empty():
            stats["artificial_stubs_removed"] = stats.get("artificial_stubs_removed",0)+extra.count()
        else:body_fixed[key],fixed = saved_body,saved_fixed

    def trim_electrode_tails():
        # When a route crosses an electrode before reaching its old access
        # endpoint, stop at the near electrode edge. Do not keep the old lead
        # sticking out on the opposite side of an already-connected gate.
        for key in sorted(keys):
            body = physical_body.get(key,pya.Region())
            if body.is_empty():continue
            for _ in range(2):
                changed = False
                for index,path in enumerate(list(paths[key])):
                    options = []
                    for reverse in (False,True):
                        arm = list(reversed(path)) if reverse else path
                        for j,(a,b) in enumerate(zip(arm,arm[1:])):
                            vertical = a[0] == b[0]
                            strip = pya.Region(pya.Box(a[0],min(a[1],b[1]),a[0]+1,max(a[1],b[1]))) if vertical else pya.Region(
                                pya.Box(min(a[0],b[0]),a[1],max(a[0],b[0]),a[1]+1))
                            for poly in (body&strip).each():
                                bounds = poly.bbox()
                                if vertical:point = a[0],bounds.top if b[1]>a[1] else bounds.bottom
                                else:point = bounds.right if b[0]>a[0] else bounds.left,a[1]
                                candidate = _compress([point]+arm[j+1:])
                                if reverse:candidate = list(reversed(candidate))
                                if measure([candidate]) < measure([path])-1e-7:options.append(candidate)
                    for candidate in sorted(options,key=lambda p:measure([p])):
                        updated = paths[key][:index]+[candidate]+paths[key][index+1:]
                        proposed = stroke(updated)
                        if safe(key,proposed,context(key)) and connected(key[0],{key:proposed}):
                            paths[key],regions[key] = updated,proposed
                            stats["electrode_tails_trimmed"] = stats.get("electrode_tails_trimmed",0)+1
                            changed = True;break
                if not changed:break
        canonicalize(prune=True)

    def straighten(allow_attachments=True):
        for _ in range(3):
            changed = False
            for key in sorted(keys):
                chains = paths[key]
                ctx = context(key)
                for i,old in enumerate(chains):
                    if len(old)<3:continue
                    score = measure([old]);old_length = wire_measures([old],pitch,dbu)["length_um"]
                    options = attachment_choices(key,old) if allow_attachments else choices(old)
                    for candidate in sorted(options,key=lambda p:(measure([p]),p)):
                        if measure([candidate]) >= score-1e-7:break
                        if wire_measures([candidate],pitch,dbu)["length_um"] > old_length+1e-7:continue
                        proposed = stroke(chains[:i]+[candidate]+chains[i+1:])
                        if safe(key,proposed,ctx) and connected(key[0],{key:proposed}):
                            if candidate[0] != old[0] or candidate[-1] != old[-1]:stats["attachments_aligned"] += 1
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
                        if safe(key,proposed,ctx) and connected(key[0],{key:proposed}) and (best is None or measure(candidates)<best[0]):
                            best = measure(candidates),updated,proposed
                    if best:
                        _,chains,regions[key] = best;paths[key] = chains
                        stats["junctions_aligned"] += 1;changed = True;ctx = context(key)
            if not changed:break
    # Prefer retaining centred device access by aligning its opening first.
    # Electrode-edge attachment is the fallback when pad position constrains it.
    straighten(allow_attachments=False)
    canonicalize(prune=True)

    moved = []
    def align_vias():
        nonlocal fixed,vias
        for index,(net,x,y,mask) in enumerate(list(vias)):
            point = (x,y);pair = ((net,11),(net,mask))
            if any(point in body_anchors[key] for key in pair):continue
            incident = {key:[i for i,p in enumerate(paths[key]) if point in (p[0],p[-1])] for key in pair}
            if any(not ids for ids in incident.values()):continue
            arms = [(key,i,paths[key][i] if paths[key][i][-1] == point else list(reversed(paths[key][i])))
                    for key,ids in incident.items() for i in ids]
            if len(arms)>4:continue
            near = [p for _,_,arm in arms for p in arm if abs(p[0]-x)+abs(p[1]-y)<=2*pitch]
            for key,_,arm in arms:
                for body in body_hits(key,arm[0]):
                    b = body.bbox()
                    near.extend((x,round(v)) for v in (b.bottom+half,(b.bottom+b.top)/2,b.top-half))
                    near.extend((round(v),y) for v in (b.left+half,(b.left+b.right)/2,b.right-half))
            locations = {(a,b) for a in {p[0] for p in near}|{x} for b in {p[1] for p in near}|{y}
                         if 0<abs(a-x)+abs(b-y)<=2*pitch}
            old_score = measure([p for _,_,p in arms]);old_length = wire_measures([p for _,_,p in arms],pitch,dbu)["length_um"]
            old_fixed = fixed
            contexts = {key:context(key) for key in pair}
            best = None
            for location in sorted(locations,key=lambda p:(abs(p[0]-x)+abs(p[1]-y),p))[:12]:
                options = [sorted(via_choices(key,arm,location),key=lambda p:(measure([p]),p))[:2] for key,_,arm in arms]
                for replacements in product(*options):
                    score = measure(replacements)
                    if score >= old_score-1e-7 or (best is not None and score>=best[0]):continue
                    reattached = any(p[0] != arm[0] for p,(_,_,arm) in zip(replacements,arms))
                    allowance = pitch*dbu if reattached else 0.
                    if wire_measures(replacements,pitch,dbu)["length_um"]>old_length+allowance+1e-7:continue
                    updated = {key:list(paths[key]) for key in pair}
                    for (key,i,_),path in zip(arms,replacements):updated[key][i] = path
                    proposed = {key:stroke(updated[key]) for key in pair}
                    proposed_vias = list(vias);proposed_vias[index] = (net,*location,mask)
                    fixed = fixed_for(proposed_vias)
                    if all(safe(key,proposed[key],contexts[key]) for key in pair) and connected(net,proposed,proposed_vias):
                        best = score,location,updated,proposed,proposed_vias,fixed
                    fixed = old_fixed
            if best:
                _,location,updated,proposed,vias,fixed = best
                for key in pair:
                    paths[key],regions[key] = updated[key],proposed[key]
                    anchors[key].discard(point);anchors[key].add(location)
                moved.append((net,point,location));stats["vias_aligned"] += 1

    align_vias()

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
                    if all(safe(k,proposed[k],contexts[k]) for k in pair) and connected(net,proposed,candidate_vias):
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

    canonicalize(prune=True)
    straighten()
    canonicalize(prune=True)

    # A centred contact lead may meet a nearby via through a short T branch.
    # Moving the via alone merely transfers the jog to that branch. Move the
    # junction and opening together, retargeting every incident arm on both
    # layers before checking the complete physical net.
    for key in sorted(keys):
        net,mask = key
        if mask not in (11,15):continue
        by_point = {(x,y):i for i,(owner,x,y,other) in enumerate(vias)
                    if owner == net and other == 15}
        degree = {}
        for arm in paths[key]:
            for point in (arm[0],arm[-1]):degree[point] = degree.get(point,0)+1
        bridges = [p for p in paths[key] if len(p) == 2 and
                   sum(point in by_point for point in p) == 1 and
                   any(degree[point] >= 3 and point not in by_point for point in p)]
        for bridge in bridges:
            if abs(bridge[0][0]-bridge[1][0])+abs(bridge[0][1]-bridge[1][1]) > 2*pitch:continue
            positions = set(bridge)
            pair = {(net,11),(net,15)}
            if any(point in body_anchors[k] for point in positions for k in pair):continue
            ids = [by_point[p] for p in positions if p in by_point]
            affected = [(k,i,p) for k in pair for i,p in enumerate(paths[k])
                        if p[0] in positions or p[-1] in positions]
            if len(affected)>7:continue
            axis = 0 if bridge[0][0] == bridge[1][0] else 1
            offsets = {p[axis]-bridge[0][axis] for _,_,arm in affected for p in arm
                       if 0 < abs(p[axis]-bridge[0][axis]) <= pitch}
            old_score = measure([p for _,_,p in affected])
            old_length = wire_measures([p for _,_,p in affected],pitch,dbu)["length_um"]
            old_fixed = fixed;contexts = {k:context(k) for k in pair};best = None
            for offset in sorted(offsets,key=lambda v:(abs(v),v))[:6]:
                mapping = {p:tuple(p[j]+(offset if j == axis else 0) for j in (0,1)) for p in positions}
                options = [sorted(choices(p,a=mapping.get(p[0],p[0]),b=mapping.get(p[-1],p[-1])),
                                  key=lambda p:(measure([p]),p))[:2] for _,_,p in affected]
                for replacements in product(*options):
                    score = measure(replacements)
                    if score >= old_score-1e-7 or (best is not None and score >= best[0]):continue
                    if wire_measures(replacements,pitch,dbu)["length_um"] > old_length+1e-7:continue
                    updated = {k:list(paths[k]) for k in pair}
                    for (k,i,_),path in zip(affected,replacements):updated[k][i] = path
                    proposed = {k:stroke(v) for k,v in updated.items()}
                    locations = list(vias)
                    for i in ids:
                        owner,x,y,other = vias[i];locations[i] = (owner,*mapping[(x,y)],other)
                    fixed = fixed_for(locations)
                    if all(safe(k,proposed[k],contexts[k]) for k in pair) and connected(net,proposed,locations):
                        best = score,updated,proposed,locations,fixed,mapping
                    fixed = old_fixed
            if best:
                _,updated,proposed,vias,fixed,mapping = best
                for k in pair:
                    paths[k],regions[k] = updated[k],proposed[k]
                    for old,new in mapping.items():anchors[k].discard(old);anchors[k].add(new)
                moved.extend((net,old,new) for old,new in mapping.items())
                stats["junctions_aligned"] += 1;stats["vias_aligned"] += len(ids)
                stats["junction_via_groups_aligned"] = stats.get("junction_via_groups_aligned",0)+1
                by_point = {(x,y):i for i,(owner,x,y,other) in enumerate(vias) if owner == net and other == 15}
    canonicalize(prune=True)
    straighten()
    canonicalize(prune=True)

    align_vias()
    canonicalize(prune=True)
    straighten()
    canonicalize(prune=True)

    # A short excursion to the other plane followed immediately by a return
    # is redundant when the same path is legal on its neighbours' plane.
    # Delete both openings only after extracting the complete physical net.
    removed_vias = []
    protected = {(round(v["center"][0]/dbu),round(v["center"][1]/dbu))
                 for v in getattr(d,"load_openings",[])}
    for _ in range(len(vias)//2):
        changed = False
        for key in sorted(keys):
            net,mask = key
            if net in ("VDD","VSS") or mask not in (11,15):continue
            by_point = {(x,y):i for i,(owner,x,y,other_mask) in enumerate(vias) if owner == net and other_mask == 15}
            for index,bridge in enumerate(paths[key]):
                if bridge[0] == bridge[-1] or any(p not in by_point or p in protected for p in (bridge[0],bridge[-1])):continue
                if wire_measures([bridge],pitch,dbu)["length_um"]>8*pitch*dbu:continue
                ids = {by_point[bridge[0]],by_point[bridge[-1]]}
                target = net,15 if mask == 11 else 11
                updated = {key:paths[key][:index]+paths[key][index+1:],target:paths[target]+[bridge]}
                proposed = {k:stroke(v) for k,v in updated.items()}
                contexts = {k:context(k) for k in updated}
                candidate_vias = [v for i,v in enumerate(vias) if i not in ids]
                old_fixed = fixed;fixed = fixed_for(candidate_vias)
                if (all(safe(k,proposed[k],contexts[k]) for k in updated) and connected(net,proposed,candidate_vias)):
                    removed_vias.extend(v for i,v in enumerate(vias) if i in ids)
                    vias = candidate_vias
                    for k in updated:paths[k],regions[k] = updated[k],proposed[k]
                    stats["via_pairs_removed"] += 1;changed = True
                    break
                fixed = old_fixed
            if changed:break
        if not changed:break
        canonicalize(prune=True)
    straighten()
    canonicalize(prune=True)

    trim_electrode_tails()
    if final_pass and d.show_pads:
        rightmost = max((m["gate_center"][0] for m in d.native_devices if m.get("role") == "driver"),default=0.)
        for dev in d.native_devices:
            net = dev["gate"]
            if dev.get("role") != "driver" or net not in d.circuit.outputs:continue
            gx,gy = dev["gate_center"]
            a,b = dev["contacts"]
            if abs(a[0]-b[0])>dbu or gx < rightmost-dbu:continue
            pa,pb,pc,pe = [round(v/dbu) for v in d.pad_bounds[net]]
            gate_y = round(gy/dbu)
            sources = [((v["bounds"][0]+v["bounds"][2])/(2*dbu),(v["bounds"][1]+v["bounds"][3])/(2*dbu))
                       for v in d.contact_electrodes if v["net"] == net and v["mask"] == 15 and
                       pb+landing+gap <= (v["bounds"][1]+v["bounds"][3])/(2*dbu) <= pe-landing-gap]
            y = gate_y
            source = None
            if not pb+landing+gap <= y <= pe-landing-gap:
                if not sources:continue
                source = min(sources,key=lambda p:abs(p[1]-gate_y));y = round(source[1])
            else:source = next((p for p in sources if abs(p[1]-y)<1),None)
            x = math.ceil((pa+landing+gap)/pitch)*pitch
            if x > pc-landing-gap:continue
            if any(owner == net and vx == x and vy == y for owner,vx,vy,_ in vias):continue
            # Try a real pad opening and a straight gate extension. Keep it
            # only if old openings/branches can be removed and the complete
            # network becomes simpler without adding crossings or notches.
            saved_paths = {k:list(v) for k,v in paths.items()}
            saved_regions = {k:v.dup() for k,v in regions.items()}
            saved_vias,saved_fixed = list(vias),fixed
            saved_contexts = {k:context(k) for k in keys if k[0] == net}
            old_cost = measure([p for k in keys if k[0] == net for p in paths[k]])+8*pitch*dbu*sum(v[0] == net for v in vias)
            key = net,11;contact_key = net,15
            keys.update((key,contact_key))
            for k in (key,contact_key):
                paths.setdefault(k,[]);regions.setdefault(k,pya.Region());anchors.setdefault(k,set());body_anchors.setdefault(k,set())
            lead = [(round(gx/dbu),gate_y),(x,y)]
            if y != gate_y:
                limit = round(d.core_bounds[2]/dbu)-round(half)
                minimum = round((gx+dev["width"]/2+d.enclosure)/dbu)+round(half)+gap
                turns = {a[0] for path in paths[key] for a,b in zip(path,path[1:]) if a[0] == b[0] and minimum <= a[0] <= limit}
                turns.add(limit);turns = [t for t in turns if minimum <= t <= limit]
                if not turns:continue
                turn = min(turns)
                lead = [(round(gx/dbu),gate_y),(turn,gate_y),(turn,y),(x,y)]
            updated = paths[key]+[lead]
            proposed = stroke(updated)
            contact_updated = paths[contact_key]
            if source is not None:contact_updated = contact_updated+[[(round(source[0]),y),(x,y)]]
            contact_proposed = stroke(contact_updated)
            vias = vias+[(net,x,y,15)];fixed = fixed_for(vias)
            if not safe(contact_key,contact_proposed,saved_contexts[contact_key],check_crossings=False):
                # A supply trunk can block a direct contact-metal run. Keep
                # the source-side opening and bridge that trunk on the gate
                # plane, rather than taking both planes around its far end.
                contact_updated = paths[contact_key]
                contact_proposed = regions[contact_key]
            if (safe(key,proposed,saved_contexts[key],check_crossings=False) and
                safe(contact_key,contact_proposed,saved_contexts[contact_key],check_crossings=False) and
                connected(net,{key:proposed,contact_key:contact_proposed})):
                paths[key],regions[key] = updated,proposed
                paths[contact_key],regions[contact_key] = contact_updated,contact_proposed
                for old in list(saved_vias):
                    if old[0] != net:continue
                    remaining = list(vias);remaining.remove(old)
                    prior_fixed = fixed;fixed = fixed_for(remaining)
                    if connected(net,{},remaining):vias = remaining
                    else:fixed = prior_fixed
                canonicalize(prune=True)
                trim_electrode_tails()
                cost = measure([p for k in keys if k[0] == net for p in paths[k]])+8*pitch*dbu*sum(v[0] == net for v in vias)
                if cost < old_cost-1e-7 and all(safe(k,regions[k],saved_contexts[k]) for k in keys if k[0] == net):
                    stats["direct_pad_gate_connections"] = stats.get("direct_pad_gate_connections",0)+1
                    continue
            paths,regions,vias,fixed = saved_paths,saved_regions,saved_vias,saved_fixed
            canonicalize()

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
    for net,x,y,_ in removed_vias:
        d.route_vias.get(net,set()).discard((x*dbu,y*dbu))
    known = set(d.route_vias)|{net for net,_,_,_ in vias if net in d.circuit.outputs}
    d.route_vias = {net:{(x*dbu,y*dbu) for owner,x,y,_ in vias if owner == net} for net in known}
    if previous:
        for key,value in previous.items():
            if isinstance(value,int) and not isinstance(value,bool):stats[key] = stats.get(key,0)+value
        before = previous.get("before",before)
    d.route_refinement = dict(stats,before=before,after=after)
