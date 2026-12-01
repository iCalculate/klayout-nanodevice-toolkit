"""Pack actual envelopes using all four orientations and real supply pins."""
import math


def dependency_groups(spec):
    """Infer reciprocal feedback and reconvergent fan-in from the netlist."""
    drivers = {stage.output:i for i,stage in enumerate(spec.stages)}
    parents = [{drivers[net] for net in stage.inputs if net in drivers} for stage in spec.stages]
    strong,used = [],set()
    for i,inputs in enumerate(parents):
        for j in sorted(inputs):
            if i < j and i in parents[j] and i not in used and j not in used:
                strong.append((i,j));used.update((i,j))
    weak = []
    # Both inputs of a gate, or both input branches of a feedback pair, should
    # arrive from neighbouring blocks. No cell/function names are involved.
    targets = [(i,) for i in range(len(parents))]+strong
    for target in targets:
        incoming = set().union(*(parents[i] for i in target))-set(target)
        if len(incoming) == 2 and not incoming&used:
            pair = tuple(sorted(incoming))
            weak.append(pair);used.update(pair)
    return strong,weak


def flow_order(spec,columns,rows):
    strong,weak = dependency_groups(spec)
    if rows == 1:
        return list(range(len(spec.stages)))+[None]*(columns*rows-len(spec.stages)),strong,weak

    def pack(active):
        grouped = {i:pair for pair in strong+active for i in pair}
        groups,seen = [],set()
        for index in range(len(spec.stages)):
            if index in seen:
                continue
            group = grouped.get(index,(index,))
            groups.append(group);seen.update(group)
        result = []
        for group in groups:
            free = rows-len(result)%rows
            if len(group) > free:
                result.extend([None]*free)
            result.extend(group)
        return result

    active = list(weak)
    while len(pack(active)) > columns*rows and active:
        remove = min(active,key=lambda pair:len(pack([p for p in active if p != pair])))
        active.remove(remove)
    order = pack(active)
    if len(order) > columns*rows:
        order = list(range(len(spec.stages)))
    return order+[None]*(columns*rows-len(order)),strong,active


def rotate_point(x,y,angle):
    if angle >= 360:
        x = -x
    angle %= 360
    return ((x,y),(-y,x),(-x,-y),(y,-x))[angle//90]


def place_logic(spec, profiles, columns, lane, margin_x, margin_y, step, rotation=-1, preserve_order=False, seed=0,
                initial=None,net_weights=None,freeze=False):
    rows = math.ceil(len(profiles)/columns)
    slots = [(x,rows-1-y) for x in range(columns) for y in range(rows)]
    order,feedback_pairs,fanin_pairs = flow_order(spec,columns,rows)
    if not preserve_order:
        # Keep an independent topological seed alongside clustered seeds.
        # A feedback grouping is a preference, not a mandatory floorplan.
        order = list(range(len(profiles)))+[None]*(len(slots)-len(profiles))
    angles = [seed if rotation == -1 else rotation]*len(profiles)
    offsets = [(0.,0.)]*len(profiles)
    if initial is not None:
        order = [None]*len(slots)
        for index,pose in enumerate(initial):
            angle,col,row = pose[:3]
            order[slots.index((col,row))] = index
            angles[index] = angle
            offsets[index] = tuple(pose[3:5]) if len(pose) >= 5 else (0.,0.)
    net_weights = net_weights or {}

    def positions(arrangement, turns):
        widths,heights = [0.]*columns,[0.]*rows
        for slot,index in enumerate(arrangement):
            if index is None:
                continue
            col,row = slots[slot]
            a,b,c,d = profiles[index]["bounds"]
            w,h = c-a,d-b
            if turns[index]%180 == 90:
                w,h = h,w
            widths[col],heights[row] = max(widths[col],w),max(heights[row],h)
        xs = [sum(widths[:i])+i*lane for i in range(columns)]
        ys = [sum(heights[:i])+i*lane for i in range(rows)]
        width = max((xs[i]+widths[i] for i in range(columns) if widths[i]),default=0.)
        height = max((ys[i]+heights[i] for i in range(rows) if heights[i]),default=0.)
        result = {}
        for slot,index in enumerate(arrangement):
            if index is None:
                continue
            col,row = slots[slot]
            a,b,c,d = profiles[index]["bounds"]
            angle = turns[index]
            # Unrotated local bounds start at (a,b). Translation after the
            # rotation makes every envelope start at its packed slot origin.
            corners = [rotate_point(x,y,angle) for x,y in ((a,b),(c,d))]
            shift = (xs[col]-min(x for x,y in corners),ys[row]-min(y for x,y in corners))
            ox,oy = offsets[index]
            shift = (shift[0]+ox,shift[1]+oy)
            result[index] = (angle,shift,col,row,ox,oy)
        # Offsets allow route-guided compaction of individual column/row gaps.
        width = max(max(rotate_point(x,y,result[i][0])[0]+result[i][1][0]
                        for x,y in ((p["bounds"][0],p["bounds"][1]),(p["bounds"][2],p["bounds"][3])))
                    for i,p in enumerate(profiles))
        height = max(max(rotate_point(x,y,result[i][0])[1]+result[i][1][1]
                         for x,y in ((p["bounds"][0],p["bounds"][1]),(p["bounds"][2],p["bounds"][3])))
                     for i,p in enumerate(profiles))
        return result,width,height

    def score(arrangement,turns):
        placed,width,height = positions(arrangement,turns)
        nets = {}
        for index,stage in enumerate(spec.stages):
            angle,(dx,dy),_,_,_,_ = placed[index]
            for net,x,y in profiles[index]["pins"]:
                px,py = rotate_point(x,y,angle)
                nets.setdefault(net,[]).append((px+dx,py+dy))
        for ports,x in ((spec.inputs,-margin_x),(spec.outputs,width+margin_x)):
            for i,net in enumerate(ports):
                nets.setdefault(net,[]).append((x,height*(1-(i+.5)/len(ports))))
        nets.setdefault("VDD",[]).append((width/2,height+margin_y))
        nets.setdefault("VSS",[]).append((width/2,-margin_y))
        span = sum(net_weights.get(net,1.)*(max(x for x,y in pts)-min(x for x,y in pts)+
                                          max(y for x,y in pts)-min(y for x,y in pts)) for net,pts in nets.items())
        grouping = sum((abs(placed[a][2]-placed[b][2])+abs(placed[a][3]-placed[b][3])/max(1,rows))*weight
                       for pairs,weight in ((feedback_pairs,24),(fanin_pairs,8)) for a,b in pairs)
        # Prefer a small physical footprint; wire span breaks ties and avoids
        # shrinking the box at the expense of circuit-wide feedback detours.
        return (width+2*margin_x)*(height+2*margin_y)+3*step*span+step*step*grouping

    current = score(order,angles)
    for _ in range(0 if freeze else 8):
        best = None
        if rotation == -1:
            for index in range(len(profiles)):
                for angle in range(0,720,90):
                    if angle == angles[index]:
                        continue
                    candidate = list(angles)
                    candidate[index] = angle
                    value = score(order,candidate)
                    if value < current-1e-6 and (best is None or value < best[0]):
                        best = (value,list(order),candidate)
        for i in range(0 if preserve_order else len(order)):
            for j in range(i+1,len(order)):
                candidate = list(order)
                candidate[i],candidate[j] = candidate[j],candidate[i]
                value = score(candidate,angles)
                if value < current-1e-6 and (best is None or value < best[0]):
                    best = (value,candidate,list(angles))
        if preserve_order:
            # Move complete columns and exchange rows within a column. This
            # retains feedback groups while allowing route-driven relocation.
            exchanges = []
            for a in range(columns):
                for b in range(a+1,columns):
                    exchanges.append([(a*rows+r,b*rows+r) for r in range(rows)])
                for ra in range(rows):
                    for rb in range(ra+1,rows):
                        exchanges.append([(a*rows+ra,a*rows+rb)])
            for exchange in exchanges:
                candidate = list(order)
                for a,b in exchange:
                    candidate[a],candidate[b] = candidate[b],candidate[a]
                value = score(candidate,angles)
                if value < current-1e-6 and (best is None or value < best[0]):
                    best = (value,candidate,list(angles))
        if best is None:
            break
        current,order,angles = best
    placed,width,height = positions(order,angles)
    return placed,width,height
