"""Native contact/gate Manhattan tree router for compact logic modules.

Grid spacing includes the requested wire-to-wire clearance. All terminal
escapes are reserved before routing; different nets never share a grid node
on the same metal. Vias require both metals at that position to be available.
"""
import heapq
import math


def straight_runs(path):
    """Maximal collinear conductor runs; layer changes are emitted separately."""
    if not path:
        return
    start = previous = path[0]
    heading = None
    for node in path[1:]:
        if node[0] != previous[0]:
            if heading is not None:
                yield start, previous
            start, previous, heading = node, node, None
            continue
        direction = (node[1]-previous[1], node[2]-previous[2])
        if heading is not None and direction != heading:
            yield start, previous
            start = previous
        heading = direction
        previous = node
    if heading is not None:
        yield start, previous


def routing_metrics(paths, pitch):
    vias, bends, length, gate_length = set(), 0, 0., 0.
    for _, path in paths:
        previous_direction = None
        for a,b in zip(path,path[1:]):
            if a[0] != b[0]:
                vias.add((a[1],a[2]))
                continue
            direction = (b[1]-a[1],b[2]-a[2])
            bends += int(previous_direction is not None and direction != previous_direction)
            previous_direction = direction
            length += pitch
            if a[0] == 1:
                gate_length += pitch
    return dict(vias=len(vias), bends=bends, length_um=length, gate_length_um=gate_length)


class LogicRouter:
    VIA_COST = 20.
    BEND_COST = 5.
    PARALLEL_COST = 16.
    WRONG_WAY_COST = 4.
    CROSSING_COST = 0.

    @staticmethod
    def nonpreferred(layer,axis):
        # Contact metal carries horizontal trunks; gates carry vertical
        # branches. This is a soft cost, so short terminal escapes stay legal.
        return axis != (1 if layer == 0 else 2)
    def __init__(self, pitch, wire_width, spacing, bounds):
        self.pitch, self.wire_width, self.spacing = pitch, wire_width, spacing
        self.bounds = bounds
        self.occupied = {}
        self.paths = []
        self.fixed_rectangles = [[],[]]
        self.edge_clearance_cache = {}
        self.fixed_parallel_runs = [[],[]]
        self.parallel_fraction_cache = {}
        self.routed_edges = set()
        self.fixed_crossing_cache = {}

    def _crossing_fraction(self,net,a,b):
        """Projected overlap with foreign conductors, including perpendiculars."""
        layer,x,y,axis = edge = self._edge_key(a,b)
        opposite = 1-layer
        key = edge+(len(self.fixed_rectangles[opposite]),)
        intervals = self.fixed_crossing_cache.get(key)
        if intervals is None:
            intervals = []
            half = self.wire_width/2
            start = (x if axis == 1 else y)*self.pitch
            end = start+self.pitch
            coordinate = (y if axis == 1 else x)*self.pitch
            for owner,a0,b0,c0,e0,_ in self.fixed_rectangles[opposite]:
                if owner.startswith("__"):
                    continue
                lo,hi,cross_lo,cross_hi = (a0,c0,b0,e0) if axis == 1 else (b0,e0,a0,c0)
                if coordinate+half <= cross_lo+1e-7 or coordinate-half >= cross_hi-1e-7:
                    continue
                left,right = max(start,lo-half),min(end,hi+half)
                if right > left:
                    intervals.append((owner,left-start,right-start))
            self.fixed_crossing_cache[key] = intervals
        ranges = sorted((lo,hi) for owner,lo,hi in intervals if owner != net)
        occupied = 0.
        previous = 0.
        for lo,hi in ranges:
            occupied += max(0.,hi-max(previous,lo))
            previous = max(previous,hi)
        fraction = occupied/self.pitch
        for px,py in ((a[1],a[2]),(b[1],b[2])):
            owner = self.occupied.get((opposite,px,py))
            if owner in (None,net) or owner.startswith("__"):
                continue
            other_edges = ((opposite,px,py,1),(opposite,px-1,py,1),
                           (opposite,px,py,2),(opposite,px,py-1,2))
            if any(other in self.routed_edges for other in other_edges):
                fraction += .5
        return min(1.,fraction)

    @staticmethod
    def _edge_key(a,b):
        return (a[0],min(a[1],b[1]),min(a[2],b[2]),1 if a[1] != b[1] else 2)

    def add_parallel_rectangle(self,layer,xa,ya,xb,yb):
        """Track thin fixed conductors; pads and local via landings are exempt."""
        width,height = xb-xa,yb-ya
        if width > height and height <= self.wire_width+1e-7:
            run = (1,(ya+yb)/2,xa+height/2,xb-height/2,height)
        elif height > width and width <= self.wire_width+1e-7:
            run = (2,(xa+xb)/2,ya+width/2,yb-width/2,width)
        else:
            return
        if run[3]-run[2] < self.pitch*.75:
            return
        self.fixed_parallel_runs[layer].append(run)
        self.parallel_fraction_cache.clear()

    def _parallel_fraction(self,a,b):
        """Parallel projected overlap only; perpendicular crossings stay cheap."""
        layer,x,y,axis = key = self._edge_key(a,b)
        if (1-layer,x,y,axis) in self.routed_edges:
            return 1.
        if key in self.parallel_fraction_cache:
            return self.parallel_fraction_cache[key]
        start = (x if axis == 1 else y)*self.pitch
        end = start+self.pitch
        coordinate = (y if axis == 1 else x)*self.pitch
        intervals = []
        for direction,center,lo,hi,width in self.fixed_parallel_runs[1-layer]:
            if direction != axis or abs(center-coordinate) >= (width+self.wire_width)/2-1e-7:
                continue
            lo,hi = max(start,lo),min(end,hi)
            if hi > lo:
                intervals.append((lo,hi))
        # Duplicate fixed rectangles and overlapping branches count just once.
        length,previous = 0.,start
        for lo,hi in sorted(intervals):
            length += max(0.,hi-max(previous,lo))
            previous = max(previous,hi)
        fraction = min(1.,length/self.pitch)
        self.parallel_fraction_cache[key] = fraction
        return fraction

    def _fixed_edge_clear(self,net,a,b):
        """Check the entire wire/via footprint, including between grid nodes."""
        key = (net,)+tuple(sorted((a,b)))
        if key in self.edge_clearance_cache:
            return self.edge_clearance_cache[key]
        h,p = self.wire_width/2,self.pitch
        xa,ya = min(a[1],b[1])*p-h,min(a[2],b[2])*p-h
        xb,yb = max(a[1],b[1])*p+h,max(a[2],b[2])*p+h
        layers = (a[0],) if a[0] == b[0] else (0,1)
        clear = True
        if 0 in layers and hasattr(self,'contact_body_keepout'):
            if any(xb>x0-1e-7 and xa<x1+1e-7 and yb>y0-1e-7 and ya<y1+1e-7
                   for x0,y0,x1,y1 in self.contact_body_bounds):
                import pya
                region=pya.Region(pya.Box(round(xa/self.dbu),round(ya/self.dbu),round(xb/self.dbu),round(yb/self.dbu)))
                if not ((region&self.contact_body_keepout)-self.fixed_contact_access.get(net,pya.Region())).is_empty():
                    self.edge_clearance_cache[key]=False
                    return False
        for layer in layers:
            for other,ox0,oy0,ox1,oy1,clearance in self.fixed_rectangles[layer]:
                if other == net:
                    # Existing conductors can be joined, but skimming an edge
                    # without joining it creates a narrow notch in the same net.
                    if xb >= ox0 and xa <= ox1 and yb >= oy0 and ya <= oy1:
                        continue
                    if layer == 0:
                        gap = None
                        approach_axis = None
                        if min(xb,ox1) > max(xa,ox0):
                            approach_axis = 2
                            if 0 < oy0-yb < clearance:
                                gap = (max(xa,ox0),yb,min(xb,ox1),oy0)
                            elif 0 < ya-oy1 < clearance:
                                gap = (max(xa,ox0),oy1,min(xb,ox1),ya)
                        elif min(yb,oy1) > max(ya,oy0):
                            approach_axis = 1
                            if 0 < ox0-xb < clearance:
                                gap = (xb,max(ya,oy0),ox0,min(yb,oy1))
                            elif 0 < xa-ox1 < clearance:
                                gap = (ox1,max(ya,oy0),xa,min(yb,oy1))
                        if gap is None:
                            continue
                        # A straight approach can be less than one gap away
                        # before its next grid edge actually reaches the metal.
                        # Reject transverse skimming, not this temporary gap.
                        if a[0] == b[0] and ((approach_axis == 1 and a[1] != b[1]) or
                                             (approach_axis == 2 and a[2] != b[2])):
                            continue
                        gx0,gy0,gx1,gy1 = gap
                        if any(owner == net and rx0 <= gx0 and ry0 <= gy0 and rx1 >= gx1 and ry1 >= gy1
                               for owner,rx0,ry0,rx1,ry1,_ in self.fixed_rectangles[layer]):
                            # A filled elbow is connected metal, not a slot.
                            continue
                if (xb > ox0-clearance+1e-7 and xa < ox1+clearance-1e-7 and
                        yb > oy0-clearance+1e-7 and ya < oy1+clearance-1e-7):
                    clear = False
                    break
            if not clear:
                break
        self.edge_clearance_cache[key] = clear
        return clear

    def _route_score(self):
        metrics = routing_metrics(self.paths,self.pitch)
        overlapping = {}
        for layer,x,y,axis in self.routed_edges:
            a = (layer,x,y)
            b = (layer,x+int(axis == 1),y+int(axis == 2))
            fraction = self._parallel_fraction(a,b)
            if fraction:
                key = (x,y,axis)
                overlapping[key] = max(overlapping.get(key,0.),fraction)
        groups = {}
        for (x,y,axis),fraction in overlapping.items():
            if fraction >= .5:
                groups.setdefault((axis,y if axis == 1 else x),[]).append(x if axis == 1 else y)
        longest = 0
        for positions in groups.values():
            previous,count = None,0
            for value in sorted(positions):
                count = count+1 if previous is not None and value == previous+1 else 1
                longest = max(longest,count)
                previous = value
        wrong_way=sum(self.nonpreferred(layer,axis) for layer,x,y,axis in self.routed_edges)
        crossing = (sum(self._crossing_fraction(net,a,b) for net,path in self.paths
                        for a,b in zip(path,path[1:]) if a[0] == b[0]) if self.CROSSING_COST else 0.)
        return (metrics["length_um"]/self.pitch+self.VIA_COST*metrics["vias"]+self.WRONG_WAY_COST*wrong_way+
                self.BEND_COST*metrics["bends"]+self.PARALLEL_COST*sum(overlapping.values())+
                self.CROSSING_COST*crossing+12.*longest*longest)

    def reserve_rectangle(self, net, layer, x1, y1, x2, y2):
        # Reserve against the centreline of another wire. An exact clearance
        # equality is legal; the epsilon prevents blocking adjacent grid lanes.
        margin = self.spacing+self.wire_width/2-1e-7
        for gx in range(math.ceil((x1-margin)/self.pitch), math.floor((x2+margin)/self.pitch)+1):
            for gy in range(math.ceil((y1-margin)/self.pitch), math.floor((y2+margin)/self.pitch)+1):
                node = (layer, gx, gy)
                previous = self.occupied.get(node)
                if previous is not None and previous != net:
                    raise ValueError("Terminal escapes are too close: {} / {}".format(previous, net))
                self.occupied[node] = net

    def _search(self, net, start, targets):
        xmin, ymin, xmax, ymax = self.bounds
        forbidden_edges = getattr(self, "forbidden_edges", ())
        pin_escapes = getattr(self,"pin_escapes",{})
        tx0, tx1 = min(p[1] for p in targets), max(p[1] for p in targets)
        ty0, ty1 = min(p[2] for p in targets), max(p[2] for p in targets)
        def heuristic(node):
            return max(tx0-node[1], 0, node[1]-tx1)+max(ty0-node[2], 0, node[2]-ty1)
        # Heading is part of the search state: penalizing bends without it
        # cannot distinguish a straight continuation from an avoidable corner.
        initial = start+(0,)
        queue = [(heuristic(start), 0., initial)]
        distance, previous = {initial: 0.}, {}
        while queue:
            _, cost, state = heapq.heappop(queue)
            if cost != distance[state]:
                continue
            node, heading = state[:3], state[3]
            if node in targets:
                path = [node]
                while state != initial:
                    state = previous[state]
                    path.append(state[:3])
                self.last_search_cost = cost
                return path[::-1]
            layer, x, y = node
            for candidate in ((layer, x-1, y), (layer, x+1, y),
                              (layer, x, y-1), (layer, x, y+1), (1-layer, x, y)):
                z, nx, ny = candidate
                if not (xmin <= nx <= xmax and ymin <= ny <= ymax):
                    continue
                if hasattr(self, "core_rectangle"):
                    cx0, cy0, cx1, cy1 = self.core_rectangle
                    h = self.wire_width/2
                    inside = cx0+h <= nx*self.pitch <= cx1-h and cy0+h <= ny*self.pitch <= cy1-h
                    if not inside and candidate not in self.external_nodes.get(net, set()):
                        continue
                if self.occupied.get(candidate, net) != net:
                    continue
                if node in pin_escapes and candidate != pin_escapes[node]:
                    continue
                if candidate in pin_escapes and node != pin_escapes[candidate]:
                    continue
                if z == layer and tuple(sorted((node,candidate))) in forbidden_edges:
                    continue
                if not self._fixed_edge_clear(net,node,candidate):
                    continue
                if z != layer:
                    next_heading = heading
                    weight = self.VIA_COST
                else:
                    next_heading = 1 if nx != x else 2
                    weight = 1.+(self.BEND_COST if heading and heading != next_heading else 0.)
                    weight += self.WRONG_WAY_COST*self.nonpreferred(layer,next_heading)
                    weight += self.PARALLEL_COST*self._parallel_fraction(node,candidate)
                    if self.CROSSING_COST:
                        weight += self.CROSSING_COST*self._crossing_fraction(net,node,candidate)
                next_state = candidate+(next_heading,)
                new_cost = cost+weight
                if new_cost < distance.get(next_state, float("inf")):
                    distance[next_state] = new_cost
                    previous[next_state] = state
                    heapq.heappush(queue, (new_cost+heuristic(candidate), new_cost, next_state))
        raise ValueError("No local route for {}. Increase Stage Gap or routing space.".format(net))

    def _route_once(self, anchors, variant):
        # Local signals grow as shared trees, with alternative net orders if
        # congestion prevents a complete route inside the same core.
        def priority(item):
            net, nodes = item
            if isinstance(variant,tuple):
                return (variant.index(net),)
            span = max(n[1] for n in nodes)-min(n[1] for n in nodes)+max(n[2] for n in nodes)-min(n[2] for n in nodes)
            if variant == 1:
                return (0 if net in ("VDD", "VSS") else 1, -span, net)
            if variant == 2:
                return (0 if net in ("VDD", "VSS") else 1 if net in ("Q", "QB") else 2, span, net)
            if variant == 3:
                return (0, span, net)
            if variant == 4:
                return (0 if net in ("CLK","CLKB","D","DB","EN","NEXT_D") else 2 if net in ("VDD","VSS") else 1,-span,net)
            if variant == 5:
                return (1 if net in ("VDD","VSS") else 0,-span,net)
            return (0 if net in ("VDD", "VSS") else 2 if net in ("CLK", "CLKB", "EN") else 1, span, net)
        ordered = sorted(anchors.items(), key=priority)
        self.net_order = tuple(net for net,nodes in ordered)
        for net, nodes in ordered:
            remaining = list(dict.fromkeys(nodes))
            tree = set(getattr(self, "preconnected_roots", {}).get(net, ()))
            if tree:
                remaining = [node for node in remaining if node not in tree]
            else:
                tree = {remaining.pop(0)}
            groups = getattr(self,"preconnected_groups",{}).get(net,())
            def expand_native_groups():
                changed = True
                while changed:
                    changed = False
                    for group in groups:
                        if tree&group and not group <= tree:
                            tree.update(group);changed = True
            expand_native_groups()
            remaining = [node for node in remaining if node not in tree]
            while remaining:
                start = min(remaining, key=lambda p: min(abs(p[1]-q[1])+abs(p[2]-q[2]) for q in tree))
                self.failed_net = net
                alternatives = next((group for group in groups if start in group),{start})
                best_path,failure = None,None
                for terminal in sorted(alternatives):
                    try:
                        candidate = self._search(net,terminal,tree)
                        score = self.last_search_cost,len(candidate),candidate
                        if best_path is None or score < best_path[0]:best_path = score,candidate
                    except ValueError as exc:
                        failure = exc
                if best_path is None:raise failure
                path = best_path[1]
                remaining.remove(start)
                for node in path:
                    self.occupied[node] = net
                self.routed_edges.update(self._edge_key(a,b) for a,b in zip(path,path[1:]) if a[0] == b[0])
                tree.update(path)
                expand_native_groups()
                remaining = [node for node in remaining if node not in tree]
                self.paths.append((net, path))
        return self.paths

    def route(self, anchors, variants=None, adaptive_attempts=18, affected_limit=4):
        initial = dict(self.occupied)
        failure = None
        best = None
        for variant in ((4,5,3,0,2,1) if variants is None else variants):
            self.occupied = dict(initial)
            self.paths = []
            self.routed_edges = set()
            try:
                self._route_once(anchors, variant)
                score = self._route_score()
                if best is None or score < best[0]:
                    best = (score,self.paths,self.occupied,self.routed_edges,self.net_order)
            except ValueError as exc:
                failure = exc
        if best is not None:
            # A late net may have no good lane left even with overlap costs.
            # Give the most affected signals earlier access and reroute the
            # other nets, retaining only a complete, better-scoring solution.
            _,self.paths,self.occupied,self.routed_edges,self.net_order = best
            affected = {}
            for net,path in self.paths:
                edges = {self._edge_key(a,b) for a,b in zip(path,path[1:]) if a[0] == b[0]}
                affected[net] = affected.get(net,0.)+sum(self._parallel_fraction(
                    (z,x,y),(z,x+int(axis == 1),y+int(axis == 2))) for z,x,y,axis in edges)
            priorities = sorted((net for net in affected if affected[net]),
                                key=lambda net:(net in ("VDD","VSS"),-affected[net],net))
            for net in priorities[:affected_limit]:
                order = (net,)+tuple(other for other in best[4] if other != net)
                self.occupied,self.paths,self.routed_edges = dict(initial),[],set()
                try:
                    self._route_once(anchors,order)
                    score = self._route_score()
                    if score < best[0]:
                        best = (score,self.paths,self.occupied,self.routed_edges,self.net_order)
                except ValueError:
                    pass
            _,self.paths,self.occupied,self.routed_edges,self.net_order = best
            return self.paths
        # Prioritize the net that was trapped by an earlier route. Every retry
        # starts from the unchanged fixed conductors; it never relaxes spacing.
        order = self.net_order
        tried = set()
        for attempt in range(adaptive_attempts):
            failed = self.failed_net
            order = (failed,)+tuple(net for net in order if net != failed)
            if order in tried:
                import random
                shuffled = list(order)
                random.Random(attempt).shuffle(shuffled)
                order = tuple(shuffled)
            tried.add(order)
            self.occupied = dict(initial)
            self.paths = []
            self.routed_edges = set()
            try:
                return self._route_once(anchors,order)
            except ValueError as exc:
                failure = exc
        raise failure


def route_logic_module(device, terminals, box, square, label, extents, dbu):
    """Route the folded DFF around the device islands, with local pin access."""
    import pya
    pitch = device.routing_pitch or device.wire_width+device.spacing
    wire, spacing = device.wire_width, device.spacing
    x0, y0, x1, y1 = extents
    pin_gap = device.pad_gap
    snap = lambda value: round(value/pitch)
    side_height = device.side_pad_height or (y1-y0-pin_gap)/2
    if 2*side_height+pin_gap > y1-y0:
        raise ValueError("Side pad height is too large for the core region")
    left, right = x0-pin_gap-device.pad_size, x1+pin_gap+device.pad_size
    bottom, top = y0-pin_gap-device.pad_height, y1+pin_gap+device.pad_height
    pad_rectangles = dict(D=(left,y1-side_height,x0-pin_gap,y1),
                          CLK=(left,y0,x0-pin_gap,y0+side_height),
                          Q=(x1+pin_gap,y1-side_height,right,y1),
                          QB=(x1+pin_gap,y0,right,y0+side_height),
                          VDD=(left,y1+pin_gap,right,top),
                          VSS=(left,bottom,right,y0-pin_gap))
    port_positions = {net: ((a+c)/2,(b+d)/2) for net,(a,b,c,d) in pad_rectangles.items()}
    router = LogicRouter(pitch, wire, spacing,
                         (math.floor(left/pitch), math.floor(bottom/pitch),
                          math.ceil(right/pitch), math.ceil(top/pitch)))
    router.core_rectangle = extents
    router.external_nodes = {}
    router.preconnected_roots = {}
    router.pin_escapes = {}
    router.forbidden_edges = getattr(device, "gate_routing_forbidden_edges", set())
    gate_segments = {}
    contact_escape_segments={}
    flexible_rectangles=set()
    fixed_routing=device.preview_regions['metal1'].dup()
    def fixed_box(*rectangle):
        box('metal1',*rectangle)
        fixed_routing.insert(pya.Box(*[round(v/dbu) for v in rectangle]))
    anchors = {}
    # Existing FET contacts and gate leads are real conductors, not empty
    # routing space. Overlapping clearance zones become blocked cells.
    def reserve_fixed(net, plane, xa, ya, xb, yb, keepout=False, check_contacts=True):
        if check_contacts and plane == 0 and not net.startswith("__") and not keepout:
            # Validate continuous geometry too: a short spoke can touch a
            # neighbouring contact even if no grid node is shared.
            clearance = 0.
            for other,layer,ox0,oy0,ox1,oy1 in getattr(device,"router_obstacles",[]):
                if layer != 0 or other == net or other.startswith("__"):
                    continue
                if (min(xb,ox1+clearance) >= max(xa,ox0-clearance) and
                        min(yb,oy1+clearance) >= max(ya,oy0-clearance)):
                    raise ValueError("No local route: fixed {} lead touches {}. Increase core margin.".format(net,other))
        router.fixed_rectangles[plane].append((net,xa,ya,xb,yb,spacing))
        if not net.startswith("__"):
            router.add_parallel_rectangle(plane,xa,ya,xb,yb)
        margin = spacing+wire/2-1e-7
        for gx in range(math.ceil((xa-margin)/pitch), math.floor((xb+margin)/pitch)+1):
            for gy in range(math.ceil((ya-margin)/pitch), math.floor((yb+margin)/pitch)+1):
                node = (plane, gx, gy)
                prior = router.occupied.get(node)
                router.occupied[node] = net if prior is None or prior == net else "__blocked__"
    obstacles = getattr(device, "router_obstacles", [])
    for obstacle in sorted(obstacles, key=lambda item: item[0].startswith("__")):
        reserve_fixed(*obstacle, keepout=obstacle[0].startswith("__"), check_contacts=False)
    for net, xa, ya, xb, yb in getattr(device, "local_metal1", []):
        reserve_fixed(net, 0, xa, ya, xb, yb)
    for rectangle in getattr(device,"electrode_bodies",[]):
        # Dielectric isolation does not make the bulk contact electrode a
        # routing corridor. Layer changes belong on the external access stubs.
        reserve_fixed("__electrode_body__",1,*rectangle,check_contacts=False)
    for node in getattr(device, "gate_routing_forbidden", set()):
        router.occupied[node] = "__channel_gate_keepout__"
    direct_supply_ends=set()
    if device.power_tap_count == 0:
        for column in sorted({x for x,y in device.stage_centers}):
            candidates=[item for item in device.power_contacts['VDD'] if abs(item[0]-column)<1e-7]
            _,_,cx,cy=max(candidates,key=lambda item:item[1])
            direct_supply_ends.add(('VDD',cx,cy))
    for net, tx, ty, plane in terminals:
        gx, gy = snap(tx), snap(ty)
        if plane == 1:
            stem = next((stem for stem in device.gate_stems
                         if stem["net"] == net and abs(stem["center_x"]-tx)<1e-8
                         and abs(stem["points"][-1][1]-ty)<1e-8),None)
            direction = stem["escape_direction"] if stem else (-1 if gx*pitch <= tx else 1)
            gx = math.floor(tx/pitch) if direction < 0 else math.ceil(tx/pitch)
            if abs(tx-gx*pitch) > 1e-8:
                # Leave an off-grid gate on its own centreline first. A
                # horizontal snap at the pin otherwise produces a tiny
                # sideways/downwards staircase after global rerouting.
                gy-=1
                router.pin_escapes[(plane,gx,gy)] = (plane,gx+direction,gy)
        is_resistor_end = (net, tx, ty) in getattr(device, "resistor_endpoints", [])
        if is_resistor_end and (net,tx,ty) in direct_supply_ends:
            # The automatic column feed already joins this load end to the
            # supply pad. A second snapped escape creates a redundant return
            # and, off-grid, can leave a sub-spacing slot beside that feed.
            continue
        if is_resistor_end and net != "VDD":
            # The output contact and this load end already share one continuous
            # contact-metal lead. Routing them again creates a redundant loop.
            continue
        if is_resistor_end:
            # Escape sideways from the resistor's exposed end before joining
            # the grid; extending metal up its leg would shorten the load.
            gx = math.ceil(tx/pitch)+1 if net == "VDD" else math.floor(tx/pitch)-1
            gy = math.ceil(ty/pitch)
        sx, sy = gx*pitch, gy*pitch
        # Short orthogonal escape to the routing lattice; reserve its actual
        # footprint so off-grid terminals cannot be clipped by another wire.
        escape_legs=(((tx,ty,tx,sy),(tx,sy,sx,sy)) if plane == 1 else
                     ((tx,ty,sx,ty),(sx,ty,sx,sy)))
        for xa, ya, xb, yb in escape_legs:
            if plane == 1 and (xa != xb or ya != yb):
                gate_segments.setdefault(net,[]).append(((xa,ya),(xb,yb)))
            if plane == 0 and (xa != xb or ya != yb):
                contact_escape_segments.setdefault(net,[]).append(((xa,ya),(xb,yb)))
            xa, xb = min(xa, xb)-wire/2, max(xa, xb)+wire/2
            ya, yb = min(ya, yb)-wire/2, max(ya, yb)+wire/2
            box("metal1" if plane == 0 else "metal2", xa, ya, xb, yb)
            reserve_fixed(net, plane, xa, ya, xb, yb)
            if plane == 0:flexible_rectangles.add((net,xa,ya,xb,yb))
        mouth = router.pin_escapes.get((plane,gx,gy))
        if mouth is not None:
            _,mx,my = mouth
            gate_segments.setdefault(net,[]).append(((sx,sy),(mx*pitch,my*pitch)))
            rectangle = (min(sx,mx*pitch)-wire/2,min(sy,my*pitch)-wire/2,
                         max(sx,mx*pitch)+wire/2,max(sy,my*pitch)+wire/2)
            box("metal2",*rectangle)
            reserve_fixed(net,plane,*rectangle)
            if router.occupied.get(mouth,net) != net:
                raise ValueError("No local route: gate escape is blocked for {}".format(net))
        if is_resistor_end:
            router.occupied[(plane, gx, gy)] = net
        if router.occupied.get((plane, gx, gy), net) != net:
            raise ValueError("Routing terminal blocked for {}. Increase spacing or stage gap.".format(net))
        anchors.setdefault(net, []).append(mouth if mouth is not None else (plane,gx,gy))
    device.pin_positions = {}
    device.power_taps = {"VDD": [], "VSS": []}
    device.power_tap_contacts = {"VDD": [], "VSS": []}
    for net, (px, py) in port_positions.items():
        gx, gy = snap(px), snap(py)
        px, py = gx*pitch, gy*pitch
        a,b,c,d = pad_rectangles[net] if device.show_pads else (px-wire/2,py-wire/2,px+wire/2,py+wire/2)
        box("contact", a,b,c,d)
        reserve_fixed(net, 0, a,b,c,d)
        device.pad_bounds[net] = (a,b,c,d)
        if device.show_pads:
            box("pads", a,b,c,d)
        text = dict(D="A(D)", CLK="B(CLK)", Q="Q", QB="Q", VDD="VCC", VSS="GND")[net]
        text_size = device.pad_label_size or max(device.label_size, min(device.pad_size/5, device.pad_height/2))
        text_x, text_y = (a+c)/2-text_size*len(text)*.3, (b+d)/2-text_size*.35
        label(text, text_x, text_y, size=text_size)
        if net == "QB" and device.show_labels:
            # Keep the complement bar with the other preview-only annotations.
            rectangle = (text_x,text_y+text_size*.8,text_x+text_size*.55,text_y+text_size*.86)
            box("labels", *rectangle)
        if net in ("D", "CLK"):
            entry = (math.ceil(x0/pitch), gy)
        elif net in ("Q", "QB"):
            entry = (math.floor(x1/pitch), gy)
        elif net == "VDD":
            entry = (gx, math.floor(y1/pitch))
        else:
            entry = (gx, math.ceil(y0/pitch))
        # The contact pad is already one conductor. Start visible spokes at
        # its inner edge instead of drawing wires through the pad labels.
        feed_x = (math.floor((c-wire/2)/pitch) if net in ("D","CLK") else
                  math.ceil((a+wire/2)/pitch) if net in ("Q","QB") else gx)
        feeds = [(feed_x,gy,entry[0],entry[1])]
        if net in ("VDD", "VSS"):
            columns = sorted({x for x,y in device.stage_centers})
            count = device.power_tap_count or len(columns)
            if device.power_tap_count == 0:
                offset = ((2*device.resistor_folds-1)*(device.resistor_width+device.resistor_gap)+device.resistor_width/2+spacing+wire/2
                          if net == "VDD" else 2*(device.contact_size+device.channel_length))
                xs = [x+offset for x in columns]
                if net == 'VDD':
                    for index,column in enumerate(columns):
                        sources=[item for item in device.power_contacts['VSS'] if abs(item[0]-column)<1e-7]
                        if not sources:continue
                        _,_,source_x,_=max(sources,key=lambda item:item[1])
                        if source_x-column < (2*device.resistor_folds-1)*(device.resistor_width+device.resistor_gap):
                            # A one-FET stage has a closer source than a NAND.
                            # Put its supply column beyond that source access,
                            # so top and bottom loads meet one straight feed.
                            xs[index]=max(xs[index],source_x+device.contact_size/2+spacing+wire/2+pitch)
            elif count == 1:
                xs = [(x0+x1)/2]
            else:
                xs = [x0+pitch+i*(x1-x0-2*pitch)/(count-1) for i in range(count)]
            project = math.ceil if device.power_tap_count == 0 else round
            feed_columns = sorted({max(math.ceil(x0/pitch)+1,min(math.floor(x1/pitch)-1,project(x/pitch))) for x in xs})
            if len(feed_columns) < count:
                raise ValueError("Too many power taps for the core width and routing pitch")
            feed_y = math.ceil((b+wire/2)/pitch) if net == "VDD" else math.floor((d-wire/2)/pitch)
            feed_y = max(math.ceil(b/pitch),min(math.floor(d/pitch),feed_y))
            feeds = [(fx,feed_y,fx,entry[1]) for fx in feed_columns]
            device.power_taps[net] = [(fx*pitch,feed_y*pitch) for fx in feed_columns]
        feed_rectangles = []
        for feed_index,(fx,fy,tx,ty) in enumerate(feeds):
            ex,ey = tx*pitch,ty*pitch
            xa,ya,xb,yb = min(fx*pitch,ex)-wire/2,min(fy*pitch,ey)-wire/2,max(fx*pitch,ex)+wire/2,max(fy*pitch,ey)+wire/2
            fixed_box(xa,ya,xb,yb)
            reserve_fixed(net,0,xa,ya,xb,yb)
            feed_rectangles.append((xa,ya,xb,yb))
            if net in ("VDD", "VSS") and device.power_tap_count == 0:
                column = columns[feed_index]
                candidates = [item for item in device.power_contacts[net] if abs(item[0]-column) < 1e-7]
                choose = max if net == "VDD" else min
                _,_,cx,cy = choose(candidates,key=lambda item:item[1])
                # Feed the top load and bottom source directly in contact
                # metal. Every column feed is functional, not an unused stub.
                for ax,ay,bx,by in ((cx,cy,fx*pitch,cy), (fx*pitch,cy,ex,ey)):
                    rectangle = (min(ax,bx)-wire/2,min(ay,by)-wire/2,max(ax,bx)+wire/2,max(ay,by)+wire/2)
                    fixed_box(*rectangle)
                    reserve_fixed(net,0,*rectangle)
                    feed_rectangles.append(rectangle)
                device.power_tap_contacts[net].append((fx*pitch,fy*pitch,cx,cy))
        if net in ("VDD", "VSS") and not device.show_pads:
            # Small-pin mode still needs a real shared conductor joining every
            # supply feed; disconnected spokes must never be treated as roots.
            xa = min([px]+[fx*pitch for fx,fy,tx,ty in feeds])-wire/2
            xb = max([px]+[fx*pitch for fx,fy,tx,ty in feeds])+wire/2
            rectangle = (xa,py-wire/2,xb,py+wire/2)
            fixed_box(*rectangle)
            reserve_fixed(net,0,*rectangle)
            feed_rectangles.append(rectangle)
        allowed = set()
        for rectangle in [(a,b,c,d)]+feed_rectangles:
            ra,rb,rc,rd = rectangle
            for ix in range(math.ceil(ra/pitch), math.floor(rc/pitch)+1):
                for iy in range(math.ceil(rb/pitch), math.floor(rd/pitch)+1):
                    allowed.add((0,ix,iy))
        router.external_nodes[net] = allowed
        # All these points are already joined by one physical contact-metal
        # pad and its feed spokes. Start the net tree from every such point.
        router.preconnected_roots[net] = {node for node in allowed if router.occupied.get(node) == net}
        anchors.setdefault(net, []).append((0, gx, gy))
        device.pin_positions[net] = (px, py)
    # Electrode bodies are not routing corridors, even for their own net.
    # Only the pre-existing narrow access neck/feed may enter the body zone.
    # Otherwise a route can turn back along the pad edge and merge into it,
    # hiding a bad access shape from ordinary same-net spacing checks.
    body=pya.Region()
    router.contact_body_bounds=[]
    for a,b,c,d in device.electrode_bodies:
        body.insert(pya.Box(round(a/dbu),round(b/dbu),round(c/dbu),round(d/dbu)))
        router.contact_body_bounds.append((a-spacing,b-spacing,c+spacing,d+spacing))
    router.contact_body_keepout=body.sized(round(spacing/dbu)-1)
    router.dbu=dbu
    router.fixed_contact_access={}
    for owner,a,b,c,d,_ in router.fixed_rectangles[0]:
        if owner.startswith('__'):continue
        router.fixed_contact_access.setdefault(owner,pya.Region()).insert(pya.Box(round(a/dbu),round(b/dbu),round(c/dbu),round(d/dbu)))
    router.fixed_contact_access={owner:(region&fixed_routing).merged() for owner,region in router.fixed_contact_access.items()}
    paths = router.route(anchors)
    device.contact_fixed_region=(device.preview_regions['contact']+fixed_routing).merged()
    device.contact_fixed_routing=fixed_routing
    device.contact_fixed_rectangles=[item[:5] for item in router.fixed_rectangles[0]
                                     if not item[0].startswith('__') and item[:5] not in flexible_rectangles]
    contact_segments=contact_escape_segments
    vias = set()
    net_vias = {}
    for net, path in paths:
        for a, b in zip(path, path[1:]):
            z, ax, ay = a
            bz, bx, by = b
            if z != bz:
                vias.add((ax,ay))
                net_vias.setdefault(net,set()).add((ax*pitch,ay*pitch))
        for a,b in straight_runs(path):
            z,ax,ay = a
            _,bx,by = b
            if z == 1:
                gate_segments.setdefault(net,[]).append(((ax*pitch,ay*pitch),(bx*pitch,by*pitch)))
            else:
                contact_segments.setdefault(net,[]).append(((ax*pitch,ay*pitch),(bx*pitch,by*pitch)))
            box("metal1" if z == 0 else "metal2",
                min(ax,bx)*pitch-wire/2, min(ay,by)*pitch-wire/2,
                max(ax,bx)*pitch+wire/2, max(ay,by)*pitch+wire/2)
    for ax,ay in sorted(vias):
        square("metal1", ax*pitch, ay*pitch, wire)
        square("metal2", ax*pitch, ay*pitch, wire)
        square("via12", ax*pitch, ay*pitch, device.via_size)
    device.routing_stats = routing_metrics(paths, pitch)
    device.pin_escape_neighbors = dict(router.pin_escapes)
    device.route_length = device.routing_stats["length_um"]
    device.route_paths = paths
    device.gate_route_segments = gate_segments
    device.contact_route_segments=contact_segments
    device.route_vias = net_vias
    device.buses = {}  # Local trees replace dedicated global signal buses.
