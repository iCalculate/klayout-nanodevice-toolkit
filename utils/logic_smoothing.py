"""Straighten gate access and interconnect chains in fabrication coordinates.

The grid router chooses topology. This pass removes grid-access doglegs while
preserving all gate pins, junctions and vias, and validates the final polygons.
"""
import pya


def _on(point,a,b):
    x,y=point
    return (a[0] == b[0] == x and min(a[1],b[1]) <= y <= max(a[1],b[1]) or
            a[1] == b[1] == y and min(a[0],b[0]) <= x <= max(a[0],b[0]))


def _compress(points):
    result=[]
    for point in points:
        if result and point == result[-1]:
            continue
        while len(result)>1 and (result[-2][0] == result[-1][0] == point[0] or
                                  result[-2][1] == result[-1][1] == point[1]):
            result.pop()
        result.append(point)
    return result


def _chains(segments,terminals):
    segments=[(a,b) for a,b in segments if a != b]
    splits=[{a,b} for a,b in segments]
    for i,(a,b) in enumerate(segments):
        for point in terminals:
            if _on(point,a,b):
                splits[i].add(point)
        for j in range(i):
            c,d=segments[j]
            for point in (a,b):
                if _on(point,c,d):splits[j].add(point)
            for point in (c,d):
                if _on(point,a,b):splits[i].add(point)
            if (a[0] == b[0]) != (c[0] == d[0]):
                point=(a[0],c[1]) if a[0] == b[0] else (c[0],a[1])
                if _on(point,a,b) and _on(point,c,d):
                    splits[i].add(point);splits[j].add(point)
    graph={}
    for points in splits:
        ordered=sorted(points)
        for a,b in zip(ordered,ordered[1:]):
            graph.setdefault(a,set()).add(b);graph.setdefault(b,set()).add(a)
    stops={p for p,adjacent in graph.items() if len(adjacent) != 2 or p in terminals}
    visited=set();result=[]
    for start in sorted(stops)+sorted(set(graph)-stops):
        for neighbor in sorted(graph[start]):
            if tuple(sorted((start,neighbor))) in visited:continue
            chain=[start,neighbor];previous,current=start,neighbor
            visited.add(tuple(sorted((start,neighbor))))
            while current not in stops:
                following=next(p for p in graph[current] if p != previous)
                edge=tuple(sorted((current,following)))
                if edge in visited:break
                visited.add(edge);chain.append(following)
                previous,current=current,following
            result.append(_compress(chain))
    return result


def smooth_gate_routes(device,layout,cell):
    d,dbu=device,layout.dbu
    point=lambda p:(round(p[0]/dbu),round(p[1]/dbu))
    half=d.wire_width/(2*dbu)
    distance=round(d.spacing/dbu)-1
    def stroke(paths,points=()):
        region=pya.Region()
        for path in paths:
            for a,b in zip(path,path[1:]):
                region.insert(pya.Box(round(min(a[0],b[0])-half),round(min(a[1],b[1])-half),
                                      round(max(a[0],b[0])+half),round(max(a[1],b[1])+half)))
        for x,y in points:
            region.insert(pya.Box(round(x-half),round(y-half),round(x+half),round(y+half)))
        return region.merged()
    pins={};native={}
    landing=(d.via_size+2*d.enclosure)/(2*dbu)
    for stem in d.gate_stems:
        net=stem['net'];pin=point(stem['points'][-1]);pins.setdefault(net,set()).add(pin)
        region=native.setdefault(net,pya.Region())
        x,y=point(stem['points'][0])
        region.insert(pya.Box(round(x-d.channel_length/(2*dbu)),y,
                              round(x+d.channel_length/(2*dbu)),round(y+(d.channel_width+2*d.enclosure)/dbu)))
        region+=stroke([[point(p) for p in stem['points']]])
        px,py=pin
        region.insert(pya.Box(round(px-landing),round(py-landing),round(px+landing),round(py+landing)))
    vias={net:{point(p) for p in points} for net,points in d.route_vias.items()}
    chains={}
    for net,segments in d.gate_route_segments.items():
        chains[net]=_chains([(point(a),point(b)) for a,b in segments],pins.get(net,set())|vias.get(net,set()))
    regions={net:stroke(paths,pins.get(net,set())|vias.get(net,set())) for net,paths in chains.items()}
    contact_pins={}
    seeds={}
    for net,x,y,layer in d.terminals:
        seeds.setdefault(net,[]).append((layer,point((x,y))))
        if layer == 0:contact_pins.setdefault(net,set()).add(point((x,y)))
    for net,position in d.pin_positions.items():seeds.setdefault(net,[]).append((0,point(position)))
    contact_chains={net:_chains([(point(a),point(b)) for a,b in segments],
                               contact_pins.get(net,set())|vias.get(net,set()))
                    for net,segments in d.contact_route_segments.items()}
    for net in vias:contact_chains.setdefault(net,[])
    contact_regions={net:stroke(paths,vias.get(net,set())|contact_pins.get(net,set())) for net,paths in contact_chains.items()}
    fixed_contact={}
    for net,a,b,c,e in d.contact_fixed_rectangles:
        fixed_contact.setdefault(net,pya.Region()).insert(pya.Box(round(a/dbu),round(b/dbu),round(c/dbu),round(e/dbu)))
    fixed_contact={net:(region&d.contact_fixed_region).merged() for net,region in fixed_contact.items()}
    def connected(net,gate_region,contact_region,via_points):
        islands=[];by_layer=[]
        for region in (fixed_contact.get(net,pya.Region())+contact_region,native.get(net,pya.Region())+gate_region):
            indices=[]
            for polygon in region.merged().each():
                indices.append(len(islands));islands.append(pya.Region(polygon))
            by_layer.append(indices)
        parent=list(range(len(islands)))
        def root(index):
            while parent[index] != index:index=parent[index]
            return index
        def hit(point,layer):
            x,y=point;probe=pya.Region(pya.Box(x-1,y-1,x+1,y+1))
            return [i for i in by_layer[layer] if not (islands[i]&probe).is_empty()]
        for position in via_points:
            a,b=hit(position,0),hit(position,1)
            if len(a) != 1 or len(b) != 1:return False
            parent[root(a[0])]=root(b[0])
        target=None
        for layer,position in seeds.get(net,[]):
            found=hit(position,layer)
            if len(found) != 1:return False
            current=root(found[0])
            if target is None:target=current
            elif target != current:return False
        return True
    electrodes=pya.Region()
    for a,b,c,e in d.electrode_bodies:
        electrodes.insert(pya.Box(round(a/dbu),round(b/dbu),round(c/dbu),round(e/dbu)))
    electrode_keepout=electrodes.sized(distance)
    contact_access={net:(region&d.contact_fixed_routing).merged() for net,region in fixed_contact.items()}
    load_contacts={}
    for net,rx,ry in d.resistor_endpoints:
        x,y=point((rx,ry))
        load_contacts.setdefault(net,pya.Region()).insert(pya.Box(round(x-landing),round(y-landing),round(x+landing),round(y+landing)))
    def valid_contact_access(net,region):
        return (((region&electrode_keepout)-contact_access.get(net,pya.Region())).is_empty() and
                ((region&d.preview_regions['resistor'])-load_contacts.get(net,pya.Region())).is_empty())
    load_keepout=d.preview_regions['resistor'].sized(distance)
    unintended_channel=d.preview_regions['channel']-d.preview_regions['gate']
    core=pya.Region(pya.Box(*[round(x/dbu) for x in d.core_bounds]))
    contact_routing=d.preview_regions['metal1']
    stats=dict(chains_changed=0,gate_branches_changed=0,junctions_moved=0,vias_moved=0,length_saved_um=0.,bends_removed=0)
    stats['contact_chains_changed']=0
    stats['contact_spurs_removed']=0
    changes=[]
    def measures(path,gate_pins):
        directions=[int(a[0] != b[0]) for a,b in zip(path,path[1:])]
        bends=sum(a != b for a,b in zip(directions,directions[1:]))
        bends+=int(path[0] in gate_pins and bool(directions) and directions[0] == 1)
        bends+=int(path[-1] in gate_pins and bool(directions) and directions[-1] == 1)
        length=sum(abs(a[0]-b[0])+abs(a[1]-b[1]) for a,b in zip(path,path[1:]))*dbu
        return length,bends
    def side_exits(path,gate_pins):
        if len(path)<2:return 0
        return int(path[0] in gate_pins and path[1][0] != path[0][0])+int(path[-1] in gate_pins and path[-2][0] != path[-1][0])
    def wrong_way(paths,layer):
        return sum((abs(a[0]-b[0]) if layer == 1 else abs(a[1]-b[1]))*dbu
                   for path in paths for a,b in zip(path,path[1:]))
    from utils.logic_router import LogicRouter
    direction_cost=LogicRouter.WRONG_WAY_COST
    def totals(gate_paths,contact_paths):
        gate_length=length=0.;bends=0
        for net,paths in gate_paths.items():
            for path in paths:
                count,corners=measures(path,pins.get(net,set()))
                gate_length+=count;length+=count;bends+=corners
        for paths in contact_paths.values():
            for path in paths:
                count,corners=measures(path,set());length+=count;bends+=corners
        return length,bends,gate_length
    before_totals=totals(chains,contact_chains)
    def candidates_for(a,b,old,gate_pins):
        candidates=[_compress([a,(a[0],b[1]),b]),_compress([a,(b[0],a[1]),b])]
        for y in sorted({p[1] for p in old}):
            candidates.append(_compress([a,(a[0],y),(b[0],y),b]))
        for x in sorted({p[0] for p in old}):
            candidates.append(_compress([a,(x,a[1]),(x,b[1]),b]))
        if len(old)>=3:
            retained=list(old);retained[0]=a;retained[-1]=b
            retained[-2]=(b[0],old[-2][1]) if old[-2][0] == old[-1][0] else (old[-2][0],b[1])
            candidates.append(_compress(retained))
            # A long path can be forced around an obstacle yet still contain
            # a removable dogleg near its middle or far end. Keep its valid
            # prefix/suffix and simplify every contiguous subpath too.
            for first in range(len(retained)-2):
                for last in range(first+2,len(retained)):
                    p,q=retained[first],retained[last]
                    for corner in ((p[0],q[1]),(q[0],p[1])):
                        candidates.append(_compress(retained[:first]+[p,corner,q]+retained[last+1:]))
            step=round((d.routing_pitch or d.wire_width+d.spacing)/dbu)
            for reverse in (False,True):
                arm=list(reversed(retained)) if reverse else retained
                if arm[0] not in gate_pins or arm[1][1] != arm[0][1]:continue
                for offset in (step,2*step):
                    y=arm[0][1]-offset
                    adjusted=[arm[0],(arm[0][0],y),(arm[1][0],y)]+arm[2:]
                    candidates.append(_compress(list(reversed(adjusted)) if reverse else adjusted))
        unique=[];seen=set()
        for candidate in candidates:
            key=tuple(candidate)
            if key in seen:continue
            seen.add(key)
            if len(candidate)>1:
                if a in gate_pins:
                    if candidate[1][1]>a[1]:continue
                    if candidate[1][0] != a[0] and any(p[1] != a[1] for p in candidate) and abs(candidate[1][0]-a[0])<2*(d.routing_pitch or d.wire_width+d.spacing)/dbu:continue
                if b in gate_pins:
                    if candidate[-2][1]>b[1]:continue
                    if candidate[-2][0] != b[0] and any(p[1] != b[1] for p in candidate) and abs(candidate[-2][0]-b[0])<2*(d.routing_pitch or d.wire_width+d.spacing)/dbu:continue
            unique.append(candidate)
        return unique
    def clear_gate_path(path,foreign):
        proposed=stroke([path])
        return ((proposed-core).is_empty() and all((proposed&blocked).is_empty()
                for blocked in (foreign,electrode_keepout,load_keepout,unintended_channel)))
    def safe(new_paths,updated,net,foreign):
        proposed=stroke(new_paths)
        for forbidden in (foreign,electrode_keepout,load_keepout,unintended_channel):
            if not (proposed&forbidden).is_empty():return False
        if not (proposed-core).is_empty():return False
        if not (updated+native.get(net,pya.Region())).merged().space_check(distance).is_empty():return False
        if not connected(net,updated,contact_regions.get(net,pya.Region()),vias.get(net,set())):return False
        overlap=(updated&contact_routing).merged()
        previous=(regions[net]&contact_routing).merged()
        longest=lambda region:max((max(p.bbox().width(),p.bbox().height())*dbu for p in region.each()),default=0.)
        return longest(overlap) <= max(2*(d.routing_pitch or d.wire_width+d.spacing),longest(previous))+1e-7
    def straighten_gate_trees():
        for _ in range(2):
            accepted=0
            for net,paths in chains.items():
                gate_pins=pins.get(net,set())
                foreign=pya.Region()
                for other,region in native.items():
                    if other != net:foreign+=region
                for other,region in regions.items():
                    if other != net:foreign+=region
                foreign=foreign.merged().sized(distance)
                for index,old in enumerate(paths):
                    if len(old)<2 or old[0] == old[-1]:continue
                    a,b=old[0],old[-1]
                    candidates=candidates_for(a,b,old,gate_pins)
                    old_length,old_bends=measures(old,gate_pins)
                    old_overlap=(regions[net]&contact_routing).area()*dbu*dbu/d.wire_width
                    best=None
                    for candidate in candidates:
                        if candidate == old or len(candidate)<2:continue
                        length,bends=measures(candidate,gate_pins)
                        if bends>old_bends or length>old_length+1e-7:continue
                        updated=stroke(paths[:index]+[candidate]+paths[index+1:],gate_pins|vias.get(net,set()))
                        if not safe([candidate],updated,net,foreign):continue
                        overlap=(updated&contact_routing).area()*dbu*dbu/d.wire_width
                        gain=old_length-length+5*(d.routing_pitch or d.wire_width+d.spacing)*(old_bends-bends)+4*(old_overlap-overlap)
                        gain+=direction_cost*(wrong_way([old],1)-wrong_way([candidate],1))
                        gain+=3*(d.routing_pitch or d.wire_width+d.spacing)*(side_exits(old,gate_pins)-side_exits(candidate,gate_pins))
                        if gain>1e-7 and (best is None or gain>best[0]):
                            best=(gain,candidate,updated,length,bends)
                    if best is not None:
                        _,candidate,updated,length,bends=best
                        paths[index]=candidate;regions[net]=updated;accepted+=1
                        stats['chains_changed']+=1
                        stats['gate_branches_changed']+=int(a in gate_pins or b in gate_pins)
                        stats['length_saved_um']+=old_length-length
                        stats['bends_removed']+=old_bends-bends
                        changes.append(dict(net=net,before=old,after=candidate))
                # Grid junctions can cause a dogleg even after every individual
                # arm is shortest. Move the shared junction with all its arms.
                endpoints={}
                for index,path in enumerate(paths):
                    if len(path)<2:continue
                    for endpoint in (path[0],path[-1]):endpoints.setdefault(endpoint,[]).append(index)
                for junction,indices in sorted(endpoints.items()):
                    if len(indices)<3 or junction in gate_pins or junction in vias.get(net,set()):continue
                    indices=[i for i in indices if paths[i][0] == junction or paths[i][-1] == junction]
                    if len(indices)<3:continue
                    arms=[paths[i] if paths[i][-1] == junction else list(reversed(paths[i])) for i in indices]
                    reach=3*(d.routing_pitch or d.wire_width+d.spacing)/dbu
                    nearby=[p for arm in arms for p in arm if abs(p[0]-junction[0])<=reach and abs(p[1]-junction[1])<=reach]
                    locations={(x,y) for x in {p[0] for p in nearby} for y in {p[1] for p in nearby}}
                    old_length=sum(measures(arm,gate_pins)[0] for arm in arms)
                    old_bends=sum(measures(arm,gate_pins)[1] for arm in arms)
                    old_overlap=(regions[net]&contact_routing).area()*dbu*dbu/d.wire_width
                    best=None
                    from itertools import product
                    for location in sorted(locations):
                        if location == junction:continue
                        options=[]
                        for arm in arms:
                            choices=candidates_for(arm[0],location,arm,gate_pins)
                            choices=[p for p in choices if clear_gate_path(p,foreign)]
                            choices.sort(key=lambda p:measures(p,gate_pins)[0]+5*(d.routing_pitch or d.wire_width+d.spacing)*measures(p,gate_pins)[1])
                            options.append(choices[:2])
                        for replacements in product(*options):
                            length=sum(measures(arm,gate_pins)[0] for arm in replacements)
                            bends=sum(measures(arm,gate_pins)[1] for arm in replacements)
                            if length>old_length+1e-7 or bends>old_bends:continue
                            proposed=list(paths)
                            for i,arm in zip(indices,replacements):proposed[i]=arm
                            updated=stroke(proposed,gate_pins|vias.get(net,set()))
                            if not safe(replacements,updated,net,foreign):continue
                            overlap=(updated&contact_routing).area()*dbu*dbu/d.wire_width
                            gain=old_length-length+5*(d.routing_pitch or d.wire_width+d.spacing)*(old_bends-bends)+4*(old_overlap-overlap)
                            gain+=direction_cost*(wrong_way(arms,1)-wrong_way(replacements,1))
                            if gain>1e-7 and (best is None or gain>best[0]):
                                best=(gain,proposed,updated,length,bends,location)
                    if best is not None:
                        _,proposed,updated,length,bends,location=best
                        paths[:]=proposed;regions[net]=updated;accepted+=1
                        stats['junctions_moved']+=1
                        stats['length_saved_um']+=old_length-length;stats['bends_removed']+=old_bends-bends
                        changes.append(dict(net=net,junction_before=junction,junction_after=location))
            if not accepted:break
    straighten_gate_trees()
    # Place a via at the natural meeting point of its two layers. Moving the
    # landing with both incident branches removes offsets that cannot be fixed
    # by straightening just the gate layer (for example a gate beside a via).
    def union(regions):
        result=pya.Region()
        for region in regions.values():result+=region
        return result.merged()
    def longest(region):
        return max((max(p.bbox().width(),p.bbox().height())*dbu for p in region.merged().each()),default=0.)
    # Contact tracks deserve the same geometry cleanup as gate tracks. Keep
    # resistor end access outside the film and allow only the existing local
    # end-contact footprint inside its spacing envelope.
    def contact_keepout(net):
        allowed=fixed_contact.get(net,pya.Region()).sized(distance)
        for owner,rx,ry in d.resistor_endpoints:
            if owner != net:continue
            x,y=point((rx,ry));h=landing+distance
            allowed.insert(pya.Box(round(x-h),round(y-h),round(x+h),round(y+h)))
        return load_keepout-allowed
    for _ in range(2):
        improved=False
        for net,paths in contact_chains.items():
            foreign=union({other:contact_regions.get(other,pya.Region())+fixed_contact.get(other,pya.Region())
                           for other in set(contact_regions)|set(fixed_contact) if other != net}).sized(distance)
            gate_all=union(regions)
            for index,old in enumerate(paths):
                if len(old)<3:continue
                length_before,bends_before=measures(old,set())
                contact_all=d.contact_fixed_routing+union(contact_regions)
                overlap_before=(gate_all&contact_all).merged()
                best=None
                for candidate in candidates_for(old[0],old[-1],old,set()):
                    length,bends=measures(candidate,set())
                    if candidate == old or length>length_before+1e-7 or bends>bends_before:continue
                    proposed=stroke([candidate])
                    if not valid_contact_access(net,proposed):continue
                    if not (proposed-(core+fixed_contact.get(net,pya.Region()))).is_empty():continue
                    if any(not (proposed&blocked).is_empty() for blocked in (foreign,contact_keepout(net),d.preview_regions['channel'])):continue
                    updated=stroke(paths[:index]+[candidate]+paths[index+1:],vias.get(net,set())|contact_pins.get(net,set()))
                    if not (updated+fixed_contact.get(net,pya.Region())).merged().space_check(distance).is_empty():continue
                    if not connected(net,regions.get(net,pya.Region()),updated,vias.get(net,set())):continue
                    overlap=(gate_all&(d.contact_fixed_routing+union({**contact_regions,net:updated}))).merged()
                    if longest(overlap)>max(longest(overlap_before),2*(d.routing_pitch or d.wire_width+d.spacing))+1e-7:continue
                    gain=length_before-length+5*(d.routing_pitch or d.wire_width+d.spacing)*(bends_before-bends)+4*(overlap_before.area()-overlap.area())*dbu*dbu/d.wire_width
                    gain+=direction_cost*(wrong_way([old],0)-wrong_way([candidate],0))
                    if gain>1e-7 and (best is None or gain>best[0]):best=(gain,candidate,updated)
                if best:
                    _,candidate,updated=best;paths[index]=candidate;contact_regions[net]=updated;improved=True
                    stats['contact_chains_changed']+=1
                    changes.append(dict(net=net,plane=0,before=old,after=candidate))
        if not improved:break
    from itertools import product
    reach=3*(d.routing_pitch or d.wire_width+d.spacing)/dbu
    for net in sorted(vias):
        if net not in chains or net not in contact_chains:continue
        gate_pins=pins.get(net,set())
        gate_foreign=union({other:regions.get(other,pya.Region())+native.get(other,pya.Region())
                            for other in set(regions)|set(native) if other != net}).sized(distance)
        contact_foreign=union({other:contact_regions.get(other,pya.Region())+fixed_contact.get(other,pya.Region())
                               for other in set(contact_regions)|set(fixed_contact) if other != net}).sized(distance)
        for via in sorted(vias[net]):
            if via in gate_pins or via in contact_pins.get(net,set()):continue
            g_indices=[i for i,p in enumerate(chains[net]) if len(p)>1 and via in (p[0],p[-1])]
            c_indices=[i for i,p in enumerate(contact_chains[net]) if len(p)>1 and via in (p[0],p[-1])]
            if not 1 <= len(g_indices) <= 2 or len(c_indices) != 1:continue
            if any(via in values for other,values in vias.items() if other != net):continue
            g_arms=[chains[net][i] if chains[net][i][-1] == via else list(reversed(chains[net][i])) for i in g_indices]
            c_arm=contact_chains[net][c_indices[0]]
            c_arm=c_arm if c_arm[-1] == via else list(reversed(c_arm))
            locations={p for arm in g_arms+[c_arm] for p in arm}
            for pin in gate_pins:
                for p in c_arm:
                    locations.add((pin[0],p[1]));locations.add((p[0],pin[1]))
            locations={p for p in locations if p != via and abs(p[0]-via[0])<=reach and abs(p[1]-via[1])<=reach
                       and p not in vias[net]}
            old_length=sum(measures(p,gate_pins)[0] for p in g_arms)+measures(c_arm,set())[0]
            old_bends=sum(measures(p,gate_pins)[1] for p in g_arms)+measures(c_arm,set())[1]
            contact_routing=d.contact_fixed_routing+union(contact_regions)
            gate_routing=union(regions)
            old_overlap_region=(gate_routing&contact_routing).merged()
            old_overlap=old_overlap_region.area()*dbu*dbu/d.wire_width
            best=None
            for location in sorted(locations):
                moved_vias=(vias[net]-{via})|{location}
                options=[]
                for arm in g_arms:
                    choices=candidates_for(arm[0],location,arm,gate_pins)
                    choices=[p for p in choices if clear_gate_path(p,gate_foreign)]
                    choices.sort(key=lambda p:measures(p,gate_pins)[0]+5*(d.routing_pitch or d.wire_width+d.spacing)*measures(p,gate_pins)[1])
                    options.append(choices[:2])
                contact_choices=candidates_for(c_arm[0],location,c_arm,set())
                contact_choices.sort(key=lambda p:measures(p,set())[0]+5*(d.routing_pitch or d.wire_width+d.spacing)*measures(p,set())[1])
                for replacements in product(*options,contact_choices[:2]):
                    new_g=list(replacements[:-1]);new_c=replacements[-1]
                    length=sum(measures(p,gate_pins)[0] for p in new_g)+measures(new_c,set())[0]
                    bends=sum(measures(p,gate_pins)[1] for p in new_g)+measures(new_c,set())[1]
                    if length>old_length+1e-7 or bends>old_bends:continue
                    proposed_g=stroke(new_g,[location]);proposed_c=stroke([new_c],[location])
                    if not valid_contact_access(net,proposed_c):continue
                    if not (proposed_g-core).is_empty():continue
                    if not (proposed_c-(core+fixed_contact.get(net,pya.Region()))).is_empty():continue
                    if any(not (proposed_g&blocked).is_empty() for blocked in (gate_foreign,electrode_keepout,load_keepout,unintended_channel)):continue
                    if any(not (proposed_c&blocked).is_empty() for blocked in (contact_foreign,load_keepout,d.preview_regions['channel'])):continue
                    new_gate_paths=list(chains[net]);new_contact_paths=list(contact_chains[net])
                    for i,path in zip(g_indices,new_g):new_gate_paths[i]=path
                    new_contact_paths[c_indices[0]]=new_c
                    updated_g=stroke(new_gate_paths,gate_pins|moved_vias)
                    updated_c=stroke(new_contact_paths,moved_vias|contact_pins.get(net,set()))
                    if not (updated_g+native.get(net,pya.Region())).merged().space_check(distance).is_empty():continue
                    if not (updated_c+fixed_contact.get(net,pya.Region())).merged().space_check(distance).is_empty():continue
                    if not connected(net,updated_g,updated_c,moved_vias):continue
                    g_all=union({**regions,net:updated_g})
                    c_all=d.contact_fixed_routing+union({**contact_regions,net:updated_c})
                    overlap_region=(g_all&c_all).merged()
                    if longest(overlap_region)>max(longest(old_overlap_region),2*(d.routing_pitch or d.wire_width+d.spacing))+1e-7:continue
                    overlap=overlap_region.area()*dbu*dbu/d.wire_width
                    gain=old_length-length+5*(d.routing_pitch or d.wire_width+d.spacing)*(old_bends-bends)+4*(old_overlap-overlap)
                    gain+=direction_cost*(wrong_way(g_arms,1)+wrong_way([c_arm],0)-wrong_way(new_g,1)-wrong_way([new_c],0))
                    if gain>1e-7 and (best is None or gain>best[0]):
                        best=(gain,location,new_gate_paths,new_contact_paths,updated_g,updated_c,length,bends)
            if best is not None:
                _,location,new_gate_paths,new_contact_paths,updated_g,updated_c,length,bends=best
                vias[net].remove(via);vias[net].add(location)
                chains[net]=new_gate_paths;contact_chains[net]=new_contact_paths
                regions[net]=updated_g;contact_regions[net]=updated_c
                stats['vias_moved']+=1;stats['length_saved_um']+=old_length-length;stats['bends_removed']+=old_bends-bends
                changes.append(dict(net=net,via_before=via,via_after=location))
    # A terminal may already meet a real supply feed before its old snapped
    # grid tip. Remove such dangling tips after checking every electrical pin.
    for net,paths in contact_chains.items():
        for _ in range(2):
            removed=False
            degree={}
            for path in paths:
                if len(path)>1:
                    for endpoint in (path[0],path[-1]):degree[endpoint]=degree.get(endpoint,0)+1
            protected=contact_pins.get(net,set())|vias.get(net,set())
            for index,path in enumerate(paths):
                if len(path)<2 or not any(degree.get(p)==1 and p not in protected for p in (path[0],path[-1])):continue
                proposed=paths[:index]+paths[index+1:]
                updated=stroke(proposed,protected)
                if not (updated+fixed_contact.get(net,pya.Region())).merged().space_check(distance).is_empty():continue
                if not connected(net,regions.get(net,pya.Region()),updated,vias.get(net,set())):continue
                paths[:]=proposed;contact_regions[net]=updated;removed=True
                stats['contact_spurs_removed']+=1
                break
            if not removed:break
    # Remove grid rounding above device rows. Move a complete track and its
    # vias on both metals together, so a 2 um keepout does not become 4.5 um
    # of empty space merely because the routing lattice is 4 um wide.
    stats['tracks_compacted']=0
    protected={position for points in seeds.values() for layer,position in points}
    protected|={position for points in pins.values() for position in points}
    grid=(d.routing_pitch or d.wire_width+d.spacing)/dbu
    targets=sorted({round((max(y for x,y in line)+d.resistor_width/2+d.spacing+d.wire_width/2)/dbu)
                    for line in d.resistor_centerlines})
    for target_y in targets:
        levels=sorted({a[1] for paths in list(chains.values())+list(contact_chains.values()) for path in paths
                       for a,b in zip(path,path[1:]) if a[1]==b[1] and abs(a[0]-b[0])>2*grid
                       and target_y<a[1]<=target_y+3*grid})
        for old_y in levels:
            if any(y==old_y for x,y in protected):continue
            moved=lambda p:(p[0],target_y if p[1]==old_y else p[1])
            gs={net:[_compress([moved(p) for p in path]) for path in paths] for net,paths in chains.items()}
            cs={net:[_compress([moved(p) for p in path]) for path in paths] for net,paths in contact_chains.items()}
            vs={net:{moved(p) for p in points} for net,points in vias.items()}
            gr={net:stroke(paths,pins.get(net,set())|vs.get(net,set())) for net,paths in gs.items()}
            cr={net:stroke(paths,contact_pins.get(net,set())|vs.get(net,set())) for net,paths in cs.items()}
            if any(not valid_contact_access(net,region) for net,region in cr.items()):continue
            ga=union(gr)+union(native);ca=union(cr)+d.contact_fixed_region
            if not ga.merged().space_check(distance).is_empty() or not ca.merged().space_check(distance).is_empty():continue
            if not (union(gr)-core).is_empty():continue
            if any(not (union(gr)&r).is_empty() for r in (electrode_keepout,load_keepout,unintended_channel)):continue
            valid=True
            for layer,rs,base in ((1,gr,native),(0,cr,fixed_contact)):
                for net,region in rs.items():
                    foreign=union({other:rs.get(other,pya.Region())+base.get(other,pya.Region()) for other in set(rs)|set(base) if other!=net})
                    if not (region&foreign.sized(distance)).is_empty():valid=False;break
                if not valid:break
            if not valid:continue
            if any(not connected(net,gr.get(net,pya.Region()),cr.get(net,pya.Region()),vs.get(net,set())) for net in seeds):continue
            overlap=(union(gr)&(d.contact_fixed_routing+union(cr))).merged()
            previous=(union(regions)&(d.contact_fixed_routing+union(contact_regions))).merged()
            if longest(overlap)>max(longest(previous),2*grid*dbu)+dbu:continue
            chains,contact_chains,vias,regions,contact_regions=gs,cs,vs,gr,cr
            stats['tracks_compacted']+=1
            changes.append(dict(track_y_before=old_y,track_y_after=target_y,both_metals=True))
    # Contact/via moves can unblock a previously necessary gate dogleg.
    # Revisit whole gate trees against their final neighbouring conductors.
    contact_routing=d.contact_fixed_routing+union(contact_regions)
    straighten_gate_trees()
    # Re-split at the actual new junctions, so metadata and route statistics
    # describe the emitted geometry rather than the original grid search.
    chains={net:_chains([(a,b) for path in paths for a,b in zip(path,path[1:])],pins.get(net,set())|vias.get(net,set()))
            for net,paths in chains.items()}
    contact_chains={net:_chains([(a,b) for path in paths for a,b in zip(path,path[1:])],contact_pins.get(net,set())|vias.get(net,set()))
                    for net,paths in contact_chains.items()}
    after_totals=totals(chains,contact_chains)
    stats['length_saved_um']=round(before_totals[0]-after_totals[0],6)
    stats['bends_removed']=before_totals[1]-after_totals[1]
    d.routing_grid_stats=dict(d.routing_stats)
    d.routing_stats=dict(vias=sum(len(points) for points in vias.values()),bends=after_totals[1],
                         length_um=after_totals[0],gate_length_um=after_totals[2],
                         nonpreferred_length_um=wrong_way(list(p for paths in chains.values() for p in paths),1)+
                                               wrong_way(list(p for paths in contact_chains.values() for p in paths),0))
    d.route_length=after_totals[0]
    result=pya.Region()
    for region in regions.values():result+=region
    d.preview_regions['metal2']=result.merged()
    mask=layout.layer(d.layers['gate'],0)
    cell.shapes(mask).clear()
    cell.shapes(mask).insert((d.preview_regions['gate']+result).merged())
    contact_result=union(contact_regions)
    if any(not valid_contact_access(net,region) for net,region in contact_regions.items()):
        raise ValueError('No local route: contact access enters an electrode body or exposed resistor')
    d.preview_regions['metal1']=(d.contact_fixed_routing+contact_result).merged()
    contact_mask=layout.layer(d.layers['contact'],0)
    cell.shapes(contact_mask).clear()
    cell.shapes(contact_mask).insert((d.contact_fixed_region+contact_result).merged())
    via_result=pya.Region();via_half=d.via_size/(2*dbu)
    for points in vias.values():
        for x,y in points:
            via_result.insert(pya.Box(round(x-via_half),round(y-via_half),round(x+via_half),round(y+via_half)))
    d.preview_regions['via12']=via_result
    via_mask=layout.layer(d.layers['via12'],0)
    cell.shapes(via_mask).clear();cell.shapes(via_mask).insert(via_result)
    d.route_vias={net:{(x*dbu,y*dbu) for x,y in points} for net,points in vias.items()}
    d.contact_route_chains=contact_chains
    d.routing_simplification=stats
    d.gate_route_chains=chains
    d.routing_shortcuts=changes
