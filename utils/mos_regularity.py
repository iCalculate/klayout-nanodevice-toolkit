"""Physical alignment, equal-pitch rows and balanced sparse columns."""
from collections import Counter,defaultdict
from statistics import median
import copy
import math

import pya


def stage_centres(device):
    result = []
    for stage in device.circuit.stages:
        points = [m["gate_center"] for m in device.native_devices
                  if m["name"].startswith(stage.name+"_") and m.get("role","driver") != "load"]
        result.append(tuple(sum(p[axis] for p in points)/len(points) for axis in (0,1)))
    return result


def stage_footprints(device):
    result = []
    for i in range(len(device.circuit.stages)):
        region = device.stage_contact_regions.get(i,pya.Region()).dup()
        for (stage,_),film in device.stage_film_regions.items():
            if stage == i:region += film
        box = region.bbox()
        dbu = device._fabrication_dbu
        result.append((box.left*dbu,box.bottom*dbu,box.right*dbu,box.top*dbu))
    return result


def regularity(device):
    if not hasattr(device,"placement_recipe"):
        return dict(alignment_error_um=0.,pitch_error_um=0.,column_balance_um=0.,orientation_breaks=0)
    centres = stage_centres(device)
    footprints = stage_footprints(device)
    rows,columns = defaultdict(list),defaultdict(list)
    for i,pose in enumerate(device.placement_recipe):
        columns[pose[1]].append(i);rows[pose[2]].append(i)
    populated = [ids for ids in columns.values() if len(ids)>1]
    sparse = {ids[0] for ids in columns.values() if len(ids)==1} if populated else set()
    alignment = pitch_error = balance = 0.
    orientation = 0
    for ids in rows.values():
        ids = [i for i in ids if i not in sparse]
        if len(ids)>1:
            ys = [centres[i][1] for i in ids]
            alignment += sum(abs(y-median(ys)) for y in ys)
            xs = sorted(centres[i][0] for i in ids)
            gaps = [b-a for a,b in zip(xs,xs[1:])]
            pitch_error += sum(abs(gap-median(gaps)) for gap in gaps)
        groups = defaultdict(list)
        for i in ids:
            stage = device.circuit.stages[i]
            groups[(stage.operation,len(stage.inputs))].append(device.placement_recipe[i][0])
        orientation += sum(len(turns)-Counter(turns).most_common(1)[0][1] for turns in groups.values())
    for ids in populated:
        xs = [centres[i][0] for i in ids]
        alignment += sum(abs(x-median(xs)) for x in xs)
    if populated:
        mid = median((min(footprints[i][1] for i in ids)+max(footprints[i][3] for i in ids))/2 for ids in populated)
        balance = sum(abs((footprints[i][1]+footprints[i][3])/2-mid) for i in sparse)
    # Column pitch also matters when only two devices occupy each row.
    xvalues = sorted(median(centres[i][0] for i in ids) for ids in columns.values())
    gaps = [b-a for a,b in zip(xvalues,xvalues[1:])]
    if gaps:pitch_error += sum(abs(gap-median(gaps)) for gap in gaps)
    lattice = defaultdict(list)
    for dev in device.native_devices:
        if dev.get("role") != "driver":continue
        a,b = dev["contacts"]
        axis = 0 if abs(a[0]-b[0])>abs(a[1]-b[1]) else 1
        pitch = dev["length"]+device.contact_size
        lattice[(dev["polarity"],axis,pitch)].extend((a[axis],b[axis]))
    contact_pitch = 0.
    for (_,_,pitch),values in lattice.items():
        contact_pitch += min(sum(min((v-phase)%pitch,(phase-v)%pitch) for v in values) for phase in values)
    return dict(alignment_error_um=round(alignment,4),pitch_error_um=round(pitch_error,4),
                driver_contact_pitch_error_um=round(contact_pitch,4),
                column_balance_um=round(balance,4),orientation_breaks=orientation)


def regular_score(quality,wire_width=2.):
    from utils.logic_quality import quality_score
    return (quality_score(quality,wire_width)+500*quality.get("alignment_error_um",0)+
            180*quality.get("pitch_error_um",0)+350*quality.get("column_balance_um",0)+
            800*quality.get("orientation_breaks",0))


def optimize_regularity(device,layout,cell):
    """Project measured transistor centres onto legal, regular floorplans.

    Compare uniform pitches and centred single-device columns. Every pose is
    rebuilt and routed; no gate type or circuit name receives fixed positions.
    """
    d,dbu = device,layout.dbu
    from utils.logic_quality import layout_quality
    step = d.routing_pitch or d.wire_width+d.spacing
    state = dict(d.__dict__)
    masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup() for i in layout.layer_indexes()
             if not cell.shapes(i).is_empty()}
    q = layout_quality(layout,cell,d)
    best = regular_score(q,d.wire_width),state,masks,q,dict(d.selected_profile)
    original = copy.deepcopy(d.placement_recipe)
    columns = sorted({pose[1] for pose in original});colmap = {c:i for i,c in enumerate(columns)}
    normalized = [[pose[0],colmap[pose[1]],pose[2],0.,0.] for pose in original]
    count = len(columns)
    if max(p[2] for p in normalized)>=math.ceil(len(normalized)/count):return
    centres = stage_centres(d)
    footprints = stage_footprints(d)
    rowgroups,colgroups = defaultdict(list),defaultdict(list)
    for i,pose in enumerate(normalized):rowgroups[pose[2]].append(i);colgroups[pose[1]].append(i)
    xs = {col:median(centres[i][0] for i in ids) for col,ids in colgroups.items()}
    distances = [(centres[b][0]-centres[a][0])/(normalized[b][1]-normalized[a][1])
                 for ids in rowgroups.values() for a,b in zip(sorted(ids,key=lambda i:normalized[i][1]),
                 sorted(ids,key=lambda i:normalized[i][1])[1:]) if normalized[b][1] != normalized[a][1]]
    if not distances:return
    lo,hi = min(distances),max(distances)
    pitches = sorted({max(step,round(v/step)*step) for v in (lo,median(distances),hi,lo-step,hi+step)})
    # Use larger transistor groups as the alignment reference, rather than
    # letting a lone inverter displace the whole NAND/NOR row.
    ys = {}
    fullcols = {col for col,ids in colgroups.items() if len(ids)>1}
    for row,ids in rowgroups.items():
        refs = [i for i in ids if normalized[i][1] in fullcols] or ids
        maximum = max(len(d.circuit.stages[i].inputs) for i in refs)
        ys[row] = median(centres[i][1] for i in refs if len(d.circuit.stages[i].inputs) == maximum)
    middle = median((min(footprints[i][1] for i in ids)+max(footprints[i][3] for i in ids))/2
                    for col,ids in colgroups.items() if col in fullcols) if fullcols else (min(ys.values())+max(ys.values()))/2
    modes = [tuple(p[0] for p in normalized)]
    turns = Counter(p[0] for p in normalized).most_common(2)
    for turn,_ in turns[:1]:
        uniform = (turn,)*len(normalized)
        if uniform not in modes:modes.append(uniform)
    for col,ids in colgroups.items():
        if fullcols and len(ids) == 1 and len(d.circuit.stages[ids[0]].inputs) == 1 and d.unit_rotation == -1:
            for template in list(modes):
                for angle in (0,90,180,270):
                    variant = list(template);variant[ids[0]] = angle
                    if tuple(variant) not in modes:modes.append(tuple(variant))
    if len(normalized)>8:modes = modes[:2]
    seen = set()
    candidates = []
    for turns in modes:
        d.__dict__.update(state);d.core_columns=count
        reference = [list(pose) for pose in normalized]
        for pose,turn in zip(reference,turns):pose[0]=turn
        d._placement_hint,d._freeze_placement = reference,True
        d._net_weights,d._routing_refine = None,False;d._seen_placements.clear();cell.clear()
        d._build(layout,cell,d.selected_profile["attempt"],placement_only=True)
        basecentres = stage_centres(d)
        basefootprints = stage_footprints(d)
        mode_ys = dict(ys)
        changed_rows = any(turns[i] != modes[0][i] for i in range(len(reference)) if reference[i][1] in fullcols)
        if changed_rows:
            shift = (min(footprints[i][1] for i in range(len(reference)) if reference[i][1] in fullcols)-
                     min(basefootprints[i][1] for i in range(len(reference)) if reference[i][1] in fullcols))
            for row,ids in rowgroups.items():
                refs = [i for i in ids if reference[i][1] in fullcols] or ids
                mode_ys[row] = median(basecentres[i][1] for i in refs)+shift
        projected_middle = median((min(basefootprints[i][1]+mode_ys[reference[i][2]]-basecentres[i][1] for i in ids)+
                                   max(basefootprints[i][3]+mode_ys[reference[i][2]]-basecentres[i][1] for i in ids))/2
                                  for col,ids in colgroups.items() if col in fullcols) if fullcols else middle
        for pitch in pitches:
            for centered in (True,False):
                for leading in ((-2*step,-step,0.) if centered else (0.,)):
                    recipe = []
                    for i,pose in enumerate(reference):
                        row,col = pose[2],pose[1]
                        sparse = centered and bool(fullcols) and len(colgroups[col]) == 1
                        offset = (basefootprints[i][1]+basefootprints[i][3])/2-basecentres[i][1]
                        y = projected_middle-offset if sparse else mode_ys[row]
                        x = xs[min(xs)]+col*pitch+(leading if sparse and col == min(xs) else 0.)
                        dy = y-basecentres[i][1]
                        if sparse:dy = round(dy/(step/2))*(step/2)
                        recipe.append(pose[:3]+[round((x-basecentres[i][0])/dbu)*dbu,round(dy/dbu)*dbu])
                    signature = tuple(tuple(p) for p in recipe)
                    if signature not in seen:seen.add(signature);candidates.append(recipe)
        # Also balance a sparse column without disturbing already legal dense
        # columns. This is important when their complementary devices face in
        # opposite directions and a global grid projection is too restrictive.
        for leading in (-2*step,-step,0.,step,2*step):
            for vertical in (-2*step,-step,0.,step,2*step):
                recipe = []
                for i,pose in enumerate(reference):
                    col = pose[1]
                    sparse = bool(fullcols) and len(colgroups[col]) == 1
                    offset = (basefootprints[i][1]+basefootprints[i][3])/2-basecentres[i][1]
                    x = centres[i][0]+(leading if sparse else 0.)
                    y = projected_middle-offset+vertical if sparse else (mode_ys[pose[2]] if changed_rows else centres[i][1])
                    dy = y-basecentres[i][1]
                    if sparse:dy = round(dy/(step/2))*(step/2)
                    recipe.append(pose[:3]+[round((x-basecentres[i][0])/dbu)*dbu,round(dy/dbu)*dbu])
                signature = tuple(tuple(p) for p in recipe)
                if signature not in seen:seen.add(signature);candidates.append(recipe)
    # Reject physically impossible projections before routing, and spend the
    # routing-order budget on the most regular surviving geometries first.
    ranked = []
    for recipe in candidates:
        d.__dict__.update(state);d.core_columns=count
        d._placement_hint,d._freeze_placement = recipe,True
        d._net_weights,d._routing_refine = None,False;d._seen_placements.clear();cell.clear()
        try:
            d._build(layout,cell,d.selected_profile["attempt"],placement_only=True)
            d._validate_geometry(layout,cell)
            metrics = regularity(d)
            penalty = (500*metrics["alignment_error_um"]+180*metrics["pitch_error_um"]+
                       350*metrics["column_balance_um"]+800*metrics["orientation_breaks"])
            ranked.append((penalty,recipe))
        except ValueError:
            continue
    candidates = [recipe for _,recipe in sorted(ranked,key=lambda item:(item[0],item[1]))]
    if len(normalized)>8:candidates = candidates[:24]
    rescue_attempts = 0
    for recipe in candidates:
        d.__dict__.update(state);d.core_columns=count
        d._placement_hint,d._freeze_placement = recipe,True
        d._net_weights,d._routing_refine = None,False;d._seen_placements.clear();cell.clear()
        try:
            try:
                d._build(layout,cell,d.selected_profile["attempt"])
            except ValueError as exc:
                if not str(exc).startswith("No local route for ") or rescue_attempts >= 12:raise
                rescue_attempts += 1;d._routing_refine = True;d._seen_placements.clear();cell.clear()
                d._build(layout,cell,d.selected_profile["attempt"])
            core = pya.Region(pya.Box(*[round(v/dbu) for v in d.core_bounds]))
            devices = pya.Region()
            for role in ("channel","p_channel","resistor"):
                devices += d.preview_regions.get(role,pya.Region())
            for bounds in d.electrode_bodies:
                devices.insert(pya.Box(*[round(v/dbu) for v in bounds]))
            if not (devices-core).is_empty():continue
            candidate = layout_quality(layout,cell,d);score = regular_score(candidate,d.wire_width)
            d.optimization_candidates.append(dict(phase="regular_layout",quality=candidate,score=score,
                                                 placement=d.placement_recipe,columns=count))
            if candidate["area_um2"]>q["area_um2"]*1.15:continue
            if score < best[0]:
                profile = dict(d.selected_profile,placement=d.placement_recipe,columns=count,refine=d._routing_refine)
                d.layout_quality,d.selected_profile = candidate,profile
                regions = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup() for i in layout.layer_indexes()
                           if not cell.shapes(i).is_empty()}
                best = score,dict(d.__dict__),regions,candidate,profile
        except ValueError:
            continue
    # A regular floorplan can need a different routing order. Refine the
    # winning geometry before accepting extra crossings as a placement cost.
    d.__dict__.update(best[1])
    d._placement_hint,d._freeze_placement = best[4]["placement"],True
    d._net_weights,d._routing_refine = None,True;d._seen_placements.clear();cell.clear()
    try:
        d._build(layout,cell,best[4]["attempt"])
        candidate = layout_quality(layout,cell,d)
        score = regular_score(candidate,d.wire_width)
        if score < best[0] and candidate["area_um2"] <= q["area_um2"]*1.15:
            profile = dict(best[4],refine=True)
            d.layout_quality,d.selected_profile = candidate,profile
            regions = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup() for i in layout.layer_indexes()
                       if not cell.shapes(i).is_empty()}
            best = score,dict(d.__dict__),regions,candidate,profile
    except ValueError:
        pass
    _,state,masks,q,profile = best
    d.__dict__.update(state);d.layout_quality,d.selected_profile = q,profile
    cell.clear()
    for mask,region in masks.items():cell.shapes(layout.layer(mask,0)).insert(region)
