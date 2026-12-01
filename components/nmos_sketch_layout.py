"""Horizontal resistor-load logic, following the user's compact sketch."""
import math
import pya


def create_sketch_layout(device, layout, name, target_cell=None):
    from components.nmos_logic import logic_gates
    from utils.logic_router import route_logic_module
    d, dbu = device, layout.dbu
    if min(d.channel_length, d.via_size, d.spacing, d.enclosure) < 2*dbu:
        raise ValueError("Layout grid is too coarse for requested dimensions")
    cell = target_cell if target_cell is not None else layout.create_cell(name)
    layers = {k: layout.layer(v, 0) for k, v in d.layers.items()}
    def box(key, x1, y1, x2, y2):
        shape = pya.Box(round(x1/dbu), round(y1/dbu), round(x2/dbu), round(y2/dbu))
        if (key != "pads" or d.show_pad_markers) and (key not in ("structure_region","labels") or d.export_annotations):
            cell.shapes(layers[key]).insert(shape)
        d.preview_regions[key].insert(shape)
    def square(key, x, y, size):
        box(key, x-size/2, y-size/2, x+size/2, y+size/2)
    def path(key, points, width):
        poly = pya.DPath([pya.DPoint(x, y) for x, y in points], width).polygon()
        shape = poly.to_itype(dbu)
        cell.shapes(layers[key]).insert(shape)
        d.preview_regions[key].insert(shape)
    def label(text, x, y, size=None):
        if d.show_labels:
            region = pya.TextGenerator.default_generator().text(text, dbu, size or d.label_size)
            region = region.transformed(pya.Trans(round(x/dbu), round(y/dbu)))
            if d.export_annotations:
                cell.shapes(layers["labels"]).insert(region)
            d.preview_regions["labels"] += region
    landing = d.via_size+2*d.enclosure
    wire, c, w, l = d.wire_width, d.contact_size, d.channel_width, d.channel_length
    pitch = c+l
    rstep = d.resistor_width+d.resistor_gap
    rspan = (2*d.resistor_folds-1)*rstep
    contact_top = d.contact_offset_y+w/2+d.contact_overhang
    contact_bottom = d.contact_offset_y-w/2-d.contact_overhang
    ry = max(w/2, contact_top)+d.spacing+landing/2
    rh = d.resistor_leg_height
    gy = min(-w/2, contact_bottom)-max(d.gate_overhang, d.spacing+landing)
    step = d.routing_pitch or wire+d.spacing
    stage_pads = d.show_pads and d.kind != "dff"
    unit_gap=d.spacing if d.stage_gap_auto else d.stage_gap
    sx = math.ceil((max(2*pitch+c, rspan+landing,
                        2*d.pad_size+d.spacing if stage_pads else 0.)+unit_gap)/step)*step
    if d.kind == "dff":
        # Access drain/source on small landings outside the electrode bodies.
        # Neighbouring cells need room for two distinct access wires here.
        access = math.ceil((c/2+d.spacing+wire/2)/step)*step
        sx = max(sx,math.ceil((2*pitch+2*access+wire+d.spacing)/step)*step)
    sy = math.ceil((ry+rh+d.resistor_width/2-gy+d.stage_gap+2*d.label_size+
                    (d.pad_height if stage_pads else 0.))/step)*step
    gates = logic_gates(d.kind)
    placement = {}
    first_column_saving=0.
    if d.kind == "dff":
        from utils.logic_placement import place_stages
        rows = math.ceil(len(gates)/d.core_columns)
        tile_left, tile_right = -access-wire/2, max(2*pitch+access+wire/2, rspan+d.resistor_width/2)
        tile_bottom, tile_top = gy-2*d.label_size, ry+rh+d.resistor_width/2
        margin_x=d.core_margin_x or d.core_margin
        if d.core_columns==5 and getattr(d,'_compact_input_column',True):
            # Both input cells have one FET. Their column must not reserve
            # the width of a two-FET NAND plus an empty generic tile margin.
            first_vdd=rspan+d.resistor_width/2+d.spacing+wire/2
            if pitch<rspan:first_vdd=max(first_vdd,pitch+c/2+d.spacing+wire/2+step)
            first_vdd=math.ceil(first_vdd/step)*step
            first_stride=math.ceil(max(pitch+2*access+wire+d.spacing,pitch+c+unit_gap,
                                        first_vdd+access+wire+d.spacing)/step)*step
            first_column_saving=max(0.,sx-first_stride)
        min_width = (d.core_columns-1)*sx-first_column_saving+tile_right-tile_left+2*margin_x
        min_height = (rows-1)*sy+tile_top-tile_bottom+2*d.core_margin
        region_width = d.core_width or min_width
        region_height = d.core_height or min_height
        if region_width < min_width or region_height < min_height:
            raise ValueError("Core region too small; minimum {:.3f} x {:.3f} um".format(min_width, min_height))
        if d.core_columns > 1:
            sx += (region_width-min_width)/(d.core_columns-1)
        if rows > 1:
            sy += (region_height-min_height)/(rows-1)
        d.core_bounds = (tile_left-margin_x, tile_bottom-d.core_margin,
                         tile_left-margin_x+region_width,
                         tile_bottom-d.core_margin+region_height)
        placement, _ = place_stages(gates, d.core_columns, sx, sy, pitch, gy,
                                    d.contact_offset_y, d.core_bounds, d.side_pad_height)
    terminals, d.local_metal1, d.stage_centers = [], [], []
    d.router_obstacles = []
    d.preview_regions = {k: pya.Region() for k in layers}
    d.resistor_centerlines = []
    d.resistor_endpoints = []
    d.power_contacts = {"VDD": [], "VSS": []}
    d.gate_stems = []
    d.electrode_bodies = []
    d.fet_contacts=[]
    def contact_terminal(net, x, y, gate=False):
        # Contacts are the routing metal. Gate coupling uses a bottom-dielectric
        # opening in a contact-only landing, following WriteReadArray.
        if gate and d.kind == "dff":
            terminals.append((net, x, y, 1))
            return
        if gate:
            square("contact", x, y, landing)
            square("via12", x, y, d.via_size)
        terminals.append((net, x, y, 0))
    def fixed_wire(net, points):
        path("metal1", points, wire)
        for (xa, ya), (xb, yb) in zip(points, points[1:]):
            d.local_metal1.append((net, min(xa, xb)-wire/2, min(ya, yb)-wire/2,
                                  max(xa, xb)+wire/2, max(ya, yb)+wire/2))
    d.pin_positions = {}
    d.pad_bounds = {}
    stage_labels = []
    for index, (stage, inputs, output) in enumerate(gates):
        ox = (placement[index][0]*sx-(first_column_saving if placement[index][0]>0 else 0.)) if d.kind == "dff" else 0.
        oy = placement[index][1]*sy if d.kind == "dff" else 0.
        n = len(inputs)
        end = n*pitch
        d.stage_centers.append((ox, oy))
        for j in range(n+1):
            cx = ox+j*pitch
            box("contact", cx-c/2, oy+contact_bottom, cx+c/2, oy+contact_top)
            net = output if j == 0 else "VSS" if j == n else stage+"_STACK"
            d.router_obstacles.append((net, 0, cx-c/2, oy+contact_bottom, cx+c/2, oy+contact_top))
            d.electrode_bodies.append((cx-c/2,oy+contact_bottom,cx+c/2,oy+contact_top))
            d.fet_contacts.append((net,cx,oy+d.contact_offset_y))
        gate_pins = []
        for j, gate in enumerate(inputs):
            cx = ox+(j+.5)*pitch
            overlap = min(c/2, max(d.enclosure, d.via_size))
            box("channel", cx-l/2-overlap, oy-w/2, cx+l/2+overlap, oy+w/2)
            d.router_obstacles.append(("__channel_keepout__", 0, cx-l/2, oy-w/2, cx+l/2, oy+w/2))
            box("gate", cx-l/2, oy-w/2-d.enclosure, cx+l/2, oy+w/2+d.enclosure)
            # Bottom gate pads fan out only when large probe pads are requested.
            width = d.pad_size if stage_pads else landing
            px = ox+end/2+(j-(n-1)/2)*(width+(d.pad_gap if stage_pads else d.spacing))
            if not stage_pads:
                px = cx
            py = oy+gy-(d.pad_height/2 if stage_pads else 0.)
            elbow = oy-w/2-d.enclosure-d.spacing
            if d.kind == "dff":
                px = cx
                py = math.floor((oy+gy)/step)*step
                lead_top = oy-w/2-d.enclosure
                gate_lead = [(cx, lead_top), (cx, py)]
            else:
                gate_lead = [(cx, oy-w/2), (cx, elbow), (px, elbow), (px, py)]
            path("gate", gate_lead, wire)
            d.gate_stems.append(dict(stage=stage,net=gate,center_x=cx,points=gate_lead,width=wire,
                                     escape_direction=-1 if j == 0 else 1))
            if stage_pads:
                box("contact", px-width/2, py-d.pad_height/2, px+width/2, py+d.pad_height/2)
                box("pads", px-width/2, py-d.pad_height/2, px+width/2, py+d.pad_height/2)
                d.pad_bounds[gate] = (px-width/2, py-d.pad_height/2, px+width/2, py+d.pad_height/2)
            square("gate", px, py, landing)
            contact_terminal(gate, px, py, gate=True)
            d.router_obstacles.append((gate, 1, cx-l/2, oy-w/2-d.enclosure, cx+l/2, oy+w/2+d.enclosure))
            for (xa,ya),(xb,yb) in zip(gate_lead,gate_lead[1:]):
                d.router_obstacles.append((gate,1,min(xa,xb)-wire/2,min(ya,yb)-wire/2,
                                            max(xa,xb)+wire/2,max(ya,yb)+wire/2))
            if d.kind != "dff":
                d.router_obstacles.append((gate, 0, px-width/2, py-(d.pad_height/2 if stage_pads else landing/2),
                                           px+width/2, py+(d.pad_height/2 if stage_pads else landing/2)))
            gate_pins.append((gate, px, py))
            if d.kind != "dff":
                d.pin_positions[gate] = (px, py)
                label(gate, px-width/2, py-(d.pad_height/2 if d.show_pads else landing)-d.label_size)
        # The load meander sits directly above the channel; both ends face down.
        points = [(ox, oy+ry)]
        for j in range(2*d.resistor_folds):
            x = ox+j*rstep
            top = oy+ry+rh if j % 2 == 0 else oy+ry
            points.append((x, top))
            if j+1 < 2*d.resistor_folds:
                points.append((x+rstep, top))
        path("resistor", points, d.resistor_width)
        d.resistor_centerlines.append(points)
        for net, x in ((output, ox), ("VDD", ox+rspan)):
            square("contact", x, oy+ry, landing)
            contact_terminal(net, x, oy+ry)
            d.resistor_endpoints.append((net, x, oy+ry))
            if net == "VDD":
                d.power_contacts[net].append((ox,oy,x,oy+ry))
            d.router_obstacles.append((net, 0, x-landing/2, oy+ry-landing/2, x+landing/2, oy+ry+landing/2))
        if d.kind == "dff":
            cy = oy+d.contact_offset_y
            out_x = math.floor((ox-c/2-d.spacing-wire/2)/step)*step
            pin_y = round(cy/step)*step
            fixed_wire(output,[(ox,cy),(out_x,cy),(out_x,pin_y)])
            contact_terminal(output,out_x,pin_y)
            if oy == 0 and d.power_tap_count == 0:
                # The bottom-row source already has a direct contact-metal
                # feed to GND. It needs no extra gate-layer access landing.
                source_x = math.ceil((ox+end)/step)*step
            else:
                source_x = math.ceil((ox+end+c/2+d.spacing+wire/2)/step)*step
            fixed_wire("VSS",[(ox+end,cy),(source_x,cy),(source_x,pin_y)])
            contact_terminal("VSS",source_x,pin_y)
        else:
            contact_terminal(output, ox, oy+d.contact_offset_y)
            contact_terminal("VSS", ox+end, oy+d.contact_offset_y)
        d.power_contacts["VSS"].append((ox,oy,ox+end,oy+d.contact_offset_y))
        # Local OUT-to-resistor connection, with explicit contacts at both ends.
        fixed_wire(output, [(ox, oy+d.contact_offset_y), (ox, oy+ry)])
        d.router_obstacles.extend([
            ("__resistor_keepout__", plane, ox-d.resistor_width/2, oy+ry-d.resistor_width/2,
             ox+rspan+d.resistor_width/2, oy+ry+rh+d.resistor_width/2)
            for plane in (0, 1)
        ])
        if d.kind == "dff":
            stage_labels.append((stage,ox,oy))
            continue
        # OUT is a narrow vertical pad; supply and ground sit to the right.
        pad_right = max(end+c/2, rspan+landing/2,
                        max(x+d.pad_size/2 for _, x, _ in gate_pins) if d.show_pads else end)
        right = pad_right+d.pad_gap+(d.pad_size/2 if d.show_pads else landing)
        out_x = -c-d.pad_gap
        pad_h = d.pad_height if d.show_pads else landing
        vdd_y = ry+d.pad_gap+pad_h/2
        vss_y = -w/2-d.pad_gap-pad_h/2
        lower = min(contact_bottom, -w/2)
        upper = ry+rh+d.resistor_width/2
        if d.show_pads:
            # One outer frame: OUT/VDD share a top edge, all lower pads share
            # a bottom edge, and VDD/GND share their left/right edges.
            lower = min(bounds[1] for bounds in d.pad_bounds.values())
            upper = max(upper, vdd_y+pad_h/2)
            vss_y = lower+pad_h/2
            vdd_y = upper-pad_h/2
            out_x = min(-c-d.pad_gap,
                        min(bounds[0] for bounds in d.pad_bounds.values())-d.pad_gap-c/2)
        d.pin_positions.update(OUT=(out_x, d.contact_offset_y), VDD=(right, vdd_y), VSS=(right, vss_y))
        for net, points in ((output, [(ox, d.contact_offset_y), (out_x, d.contact_offset_y)]),
                            ("VDD", [(rspan, ry), (right, ry), (right, vdd_y)]),
                            ("VSS", [(end, d.contact_offset_y), (right, d.contact_offset_y), (right, vss_y)])):
            fixed_wire(net, points)
        for net in ("OUT", "VDD", "VSS"):
            px, py = d.pin_positions[net]
            pw = c if net == "OUT" else d.pad_size
            ph = upper-lower if net == "OUT" else pad_h
            center_y = (upper+lower)/2 if net == "OUT" else py
            if not d.show_pads:
                pw = ph = landing
                center_y = py
            box("contact", px-pw/2, center_y-ph/2, px+pw/2, center_y+ph/2)
            if d.show_pads:
                box("pads", px-pw/2, center_y-ph/2, px+pw/2, center_y+ph/2)
                d.pad_bounds[net] = (px-pw/2, center_y-ph/2, px+pw/2, center_y+ph/2)
            label("GND" if net == "VSS" else net, px-pw/2,
                  center_y-ph/2-d.label_size if net == "VSS" else center_y+ph/2+d.spacing/2)
        d.buses = {}
    d.terminals = terminals
    if d.kind == "dff":
        # Gate metal may route freely except where it would extend a device's
        # designed gate or create an unintended gate over N-type material.
        forbidden = (d.preview_regions["channel"]-d.preview_regions["gate"])
        forbidden = forbidden.sized(max(0, round(wire/(2*dbu))-1))
        d.gate_routing_forbidden = set()
        d.gate_routing_forbidden_edges = set()
        for polygon in forbidden.each():
            bounds = polygon.bbox()
            for ix in range(math.ceil(bounds.left*dbu/step), math.floor(bounds.right*dbu/step)+1):
                for iy in range(math.ceil(bounds.bottom*dbu/step), math.floor(bounds.top*dbu/step)+1):
                    if polygon.inside(pya.Point(round(ix*step/dbu),round(iy*step/dbu))):
                        d.gate_routing_forbidden.add((1,ix,iy))
            # A thin keepout can fall between grid points. Block crossing
            # edges too, so a legal pair of endpoints cannot bridge over it.
            for ix in range(math.floor(bounds.left*dbu/step)-1, math.ceil(bounds.right*dbu/step)+1):
                for iy in range(math.floor(bounds.bottom*dbu/step)-1, math.ceil(bounds.top*dbu/step)+1):
                    for dx,dy in ((1,0),(0,1)):
                        ax,ay = round(ix*step/dbu),round(iy*step/dbu)
                        bx,by = round((ix+dx)*step/dbu),round((iy+dy)*step/dbu)
                        if (min(bx,bounds.right) >= max(ax,bounds.left) and
                                min(by,bounds.top) >= max(ay,bounds.bottom)):
                            d.gate_routing_forbidden_edges.add(((1,ix,iy),(1,ix+dx,iy+dy)))
        if d.show_core_outline:
            x0, y0, x1, y1 = d.core_bounds
            border = max(2*dbu, .15)
            for rectangle in ((x0,y0,x1,y0+border), (x0,y1-border,x1,y1),
                              (x0,y0,x0+border,y1), (x1-border,y0,x1,y1)):
                box("structure_region", *rectangle)
        route_logic_module(d, terminals, box, square, label, d.core_bounds,dbu)
        from utils.logic_smoothing import smooth_gate_routes
        smooth_gate_routes(d,layout,cell)
        from utils.logic_frame import compact_vertical_pad_frame
        compact_vertical_pad_frame(d,layout,cell,box,label)
        # Same-net merging can hide narrow slots between an access escape
        # and a fixed supply feed. Check the emitted polygons as well as
        # foreign-net keepouts before accepting this routing attempt.
        distance=round(d.spacing/dbu)-1
        designed=d.preview_regions['contact'].dup()
        for ox,oy in d.stage_centers:
            designed.insert(pya.Box(round((ox-wire/2)/dbu),round((oy+d.contact_offset_y)/dbu),
                                    round((ox+wire/2)/dbu),round((oy+ry)/dbu)))
        native_edges=designed.merged().edges()
        for role in ('metal1','metal2'):
            region=pya.Region(cell.shapes(layers[role])).merged()
            for error in region.space_check(distance).each():
                edges=pya.Edges();edges.insert(error.first);edges.insert(error.second)
                if role=='metal1' and (edges-native_edges).is_empty():continue
                raise ValueError('No local route: insufficient final '+role+' spacing')
        allowed_load_contacts=pya.Region()
        for _,rx,ry in d.resistor_endpoints:
            allowed_load_contacts.insert(pya.Box(round((rx-landing/2)/dbu),round((ry-landing/2)/dbu),
                                                  round((rx+landing/2)/dbu),round((ry+landing/2)/dbu)))
        contact_metal=pya.Region(cell.shapes(layers['contact']))
        if not ((contact_metal&d.preview_regions['resistor'])-allowed_load_contacts).is_empty():
            raise ValueError('No local route: contact routing bypasses a resistor leg')
        native_contact=d.preview_regions['contact']
        if not (d.preview_regions['metal2']&native_contact.sized(round(d.spacing/dbu)-1)).is_empty():
            raise ValueError('No local route: gate routing enters a native contact pad keepout')
        d.unit_clearance=d.spacing if d.stage_gap_auto else d.stage_gap
        d.routing_channel_clearance=d.stage_gap
        if d.stage_gap_auto and not d.core_width and not d.core_height and not getattr(d,'_last_route_attempt',False):
            overlap=((d.preview_regions['gate']+d.preview_regions['metal2'])&d.preview_regions['metal1']).merged()
            maximum=max((max(p.bbox().width(),p.bbox().height())*dbu for p in overlap.each()),default=0.)
            if maximum>max(5*wire,2*step)+dbu:
                # Add only the inter-row routing tracks that are needed. Do
                # not enlarge the chip's outer margins to cure congestion.
                raise ValueError('No local route without long stacked tracks; add an inter-row track')
        # Keep preview identifiers in nearby free space, rather than drawing
        # them on the signal tracks immediately below each gate.
        covered = pya.Region()
        for role in ("contact","gate","channel","resistor","metal1","metal2"):
            covered += d.preview_regions[role]
        covered = covered.merged().sized(round(min(1.,d.spacing/2)/dbu))
        for stage,ox,oy in stage_labels:
            glyph = pya.TextGenerator.default_generator().text(stage,dbu,d.label_size).bbox()
            tw,th = glyph.width()*dbu,glyph.height()*dbu
            right = ox+math.ceil((rspan+d.resistor_width/2+d.spacing+wire/2)/step)*step+wire/2+d.spacing+tw/2
            left = ox-d.resistor_width/2-d.spacing-tw/2
            candidates = [(x,oy+ry+rh*f) for f in (.5,.3,.7) for x in (right,left)]
            def footprint(point):
                x,y = point
                return pya.Region(pya.Box(round((x-tw/2)/dbu),round((y-th/2)/dbu),
                                          round((x+tw/2)/dbu),round((y+th/2)/dbu)))
            x,y = min(candidates,key=lambda point:(covered&footprint(point)).area())
            label(stage,x-tw/2-glyph.left*dbu,y-th/2-glyph.bottom*dbu)
            covered += footprint((x,y))
    for layer_index in set(layers.values()):
        region = pya.Region(cell.shapes(layer_index)).merged()
        cell.shapes(layer_index).clear()
        cell.shapes(layer_index).insert(region)
    cell.transform(pya.ICplxTrans(1., d.rotation, False, round(d.x/dbu), round(d.y/dbu)))
    return cell
