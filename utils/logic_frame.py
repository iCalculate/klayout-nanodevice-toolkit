"""Fit the automatic DFF pad frame to the completed routing geometry."""
import math

import pya


def compact_vertical_pad_frame(d, layout, cell, box, label):
    """Trim unused working space without moving devices, routes or vias."""
    d.__dict__.pop('frame_compaction',None)
    d.routing_core_bounds=d.core_bounds
    if not (d.kind == 'dff' and d.show_pads and d.uniform_pad_frame and not d.core_height):
        return
    dbu=layout.dbu
    def rectangle(bounds):
        return pya.Region(pya.Box(*[round(value/dbu) for value in bounds]))
    old_pads=pya.Region()
    for bounds in d.pad_bounds.values():old_pads+=rectangle(bounds)
    occupied=d.preview_regions['contact']-old_pads
    for role in ('channel','resistor','gate','metal2','via12'):
        occupied+=d.preview_regions[role]
    # Fixed supply spokes extend into the old bars and must not determine
    # the content bounds. All routed contact tracks remain part of them.
    half=d.wire_width/2
    for paths in d.contact_route_chains.values():
        for path in paths:
            for a,b in zip(path,path[1:]):
                occupied+=rectangle((min(a[0],b[0])*dbu-half,min(a[1],b[1])*dbu-half,
                                     max(a[0],b[0])*dbu+half,max(a[1],b[1])*dbu+half))
    content=occupied.bbox()
    x0,old_bottom,x1,old_top=d.core_bounds
    bottom=max(old_bottom,content.bottom*dbu)
    top=min(old_top,content.top*dbu)
    if top-bottom<=d.pad_gap or (top>=old_top-dbu and bottom<=old_bottom+dbu):return
    gap=d.pad_gap
    # The routed tree may enter any point of an old pad, not just its named
    # port centre. Retain every such landing when shortening the side pads.
    middle_low=old_bottom
    middle_high=old_top
    for net in ('D','CLK','Q','QB'):
        a,b,c,e=d.pad_bounds[net]
        landings=[d.pin_positions[net]]
        landings.extend((x*dbu,y*dbu) for path in d.contact_route_chains.get(net,[]) for x,y in path
                        if a<=x*dbu<=c and b<=y*dbu<=e)
        if net in ('CLK','QB'):
            middle_low=max(middle_low,max(min(e,y+half) for x,y in landings)+gap/2)
        else:
            middle_high=min(middle_high,min(max(b,y-half) for x,y in landings)-gap/2)
    if (bottom+top)/2<middle_low:top=min(old_top,2*middle_low-bottom)
    if (bottom+top)/2>middle_high:bottom=max(old_bottom,2*middle_high-top)
    if top>=old_top-dbu and bottom<=old_bottom+dbu:return
    middle=(bottom+top)/2
    pads={}
    for net,(a,b,c,e) in d.pad_bounds.items():
        if net in ('D','Q'):pads[net]=(a,middle+gap/2,c,top)
        elif net in ('CLK','QB'):pads[net]=(a,bottom,c,middle-gap/2)
        elif net=='VDD':pads[net]=(a,top+gap,c,top+gap+d.pad_height)
        else:pads[net]=(a,bottom-gap-d.pad_height,c,bottom-gap)
    for net in ('D','CLK','Q','QB'):
        px,py=d.pin_positions[net]
        a,b,c,e=pads[net]
        if not (a+half<=px<=c-half and b+half<=py<=e-half):return
    new_pads=pya.Region()
    for bounds in pads.values():new_pads+=rectangle(bounds)
    envelope=rectangle((min(b[0] for b in pads.values()),bottom-gap-d.pad_height,
                        max(b[2] for b in pads.values()),top+gap+d.pad_height))
    contact_mask=layout.layer(d.layers['contact'],0)
    contact=d.preview_regions['contact']-old_pads+d.preview_regions['metal1']+new_pads
    cell.shapes(contact_mask).clear()
    cell.shapes(contact_mask).insert((contact&envelope).merged())
    d.preview_regions['contact']=((d.preview_regions['contact']-old_pads+new_pads)&envelope).merged()
    d.preview_regions['metal1']=(d.preview_regions['metal1']&envelope).merged()
    d.contact_fixed_region=((d.contact_fixed_region-old_pads+d.contact_fixed_routing+new_pads)&envelope).merged()
    d.contact_fixed_routing=(d.contact_fixed_routing&envelope).merged()
    old_bounds=set(d.pad_bounds.values())
    clipped=[]
    for net,a,b,c,e in d.contact_fixed_rectangles:
        if (a,b,c,e) in old_bounds:continue
        b=max(b,bottom-gap-d.pad_height);e=min(e,top+gap+d.pad_height)
        if b<e:clipped.append((net,a,b,c,e))
    d.contact_fixed_rectangles=clipped+[(net,*bounds) for net,bounds in pads.items()]
    d.preview_regions['pads']=new_pads
    pad_mask=layout.layer(d.layers['pads'],0)
    cell.shapes(pad_mask).clear()
    if d.show_pad_markers:cell.shapes(pad_mask).insert(new_pads)
    d.core_bounds=(x0,bottom,x1,top)
    d.pad_bounds=pads
    d.pin_positions={net:((a+c)/2,(b+e)/2) for net,(a,b,c,e) in pads.items()}
    pitch=d.routing_pitch or d.wire_width+d.spacing
    for net in ('VDD','VSS'):
        a,b,c,e=pads[net]
        tap_y=(math.ceil((b+half)/pitch) if net=='VDD' else math.floor((e-half)/pitch))*pitch
        tap_y=max(b+half,min(e-half,tap_y))
        d.power_taps[net]=[(x,tap_y) for x,y in d.power_taps[net]]
        d.power_tap_contacts[net]=[(px,tap_y,cx,cy) for px,py,cx,cy in d.power_tap_contacts[net]]
    # This runs before unit labels are added, so only frame annotations need
    # rebuilding. Side labels follow the new equal-height pad rectangles.
    if d.export_annotations:cell.shapes(layout.layer(d.layers['labels'],0)).clear()
    d.preview_regions['labels']=pya.Region()
    d.preview_regions['structure_region']=pya.Region()
    if d.show_core_outline:
        width=max(2*dbu,.15)
        for bounds in ((x0,bottom,x1,bottom+width),(x0,top-width,x1,top),
                       (x0,bottom,x0+width,top),(x1-width,bottom,x1,top)):
            box('structure_region',*bounds)
    for net,(a,b,c,e) in pads.items():
        text=dict(D='A(D)',CLK='B(CLK)',Q='Q',QB='Q',VDD='VCC',VSS='GND')[net]
        size=d.pad_label_size or max(d.label_size,min(d.pad_size/5,d.pad_height/2))
        tx,ty=(a+c)/2-size*len(text)*.3,(b+e)/2-size*.35
        label(text,tx,ty,size=size)
        if net=='QB' and d.show_labels:box('labels',tx,ty+size*.8,tx+size*.55,ty+size*.86)
    d.frame_compaction=dict(top_trim_um=old_top-top,bottom_trim_um=bottom-old_bottom,
                            content_bottom_um=content.bottom*dbu,content_top_um=content.top*dbu)
