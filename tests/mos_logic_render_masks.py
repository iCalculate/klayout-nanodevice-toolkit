"""Render actual exported masks as readable default-layout comparison sheets."""
import json
import os
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import pya
from PIL import Image,ImageDraw,ImageFont
from components.logic_circuits import KINDS,TITLES,circuit

OUT = ROOT/"output"/"mos_logic"
BG = (23,34,45)
COLORS = {13:((36,166,207),220),14:((255,136,64),215),11:((179,151,246),235),
          15:((243,188,66),215),16:((255,209,92),225),12:((232,155,255),255)}


def font(size,bold=False):
    name = "segoeuib.ttf" if bold else "segoeui.ttf"
    try:return ImageFont.truetype(str(Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/name),size)
    except OSError:return ImageFont.load_default(size=size)


def render(path,size,spec,scale=None):
    layout = pya.Layout();layout.read(str(path));cell = layout.top_cell();b = cell.dbbox()
    w,h = size;aa = 3
    scale = scale or min((w-24)/b.width(),(h-24)/b.height())
    ox,oy = (w-b.width()*scale)/2,(h-b.height()*scale)/2
    result = Image.new("RGB",(w*aa,h*aa),BG)
    def pt(p):return (round((ox+(p.x*layout.dbu-b.left)*scale)*aa),round((oy+(b.top-p.y*layout.dbu)*scale)*aa))
    for mask,(colour,alpha) in COLORS.items():
        region = pya.Region(cell.begin_shapes_rec(layout.layer(mask,0))).merged()
        opacity = Image.new("L",result.size,0);draw = ImageDraw.Draw(opacity)
        for poly in region.each():
            draw.polygon([pt(p) for p in poly.each_point_hull()],fill=alpha)
            for hole in range(poly.holes()):draw.polygon([pt(p) for p in poly.each_point_hole(hole)],fill=0)
        result.paste(Image.new("RGB",result.size,colour),(0,0),opacity)
    result = result.resize(size,Image.Resampling.LANCZOS);draw = ImageDraw.Draw(result)
    def label(value,x,y):
        draw.text((ox+(x-b.left)*scale,oy+(b.top-y)*scale),value,
                  font=font(min(17,max(10,round(4*scale))),True),fill="#fffff5",anchor="mm")
    label("VCC",(b.left+b.right)/2,b.top-8);label("GND",(b.left+b.right)/2,b.bottom+8)
    for nets,x in ((spec.inputs,b.left+8),(spec.outputs,b.right-8)):
        top,bottom = b.top-20,b.bottom+20
        height = (top-bottom-(len(nets)-1)*4)/len(nets)
        for i,net in enumerate(nets):label(net,x,top-i*(height+4)-height/2)
    return result


def render_crop(path,bounds,size,outline_film=False):
    layout = pya.Layout();layout.read(str(path));cell = layout.top_cell()
    x0,y0,x1,y1 = bounds;w,h = size;aa = 3
    sx,sy = w/(x1-x0),h/(y1-y0)
    def pt(p):return (round((p.x*layout.dbu-x0)*sx*aa),round((y1-p.y*layout.dbu)*sy*aa))
    clip = pya.Region(pya.Box(*[round(v/layout.dbu) for v in bounds]))
    result = Image.new("RGB",(w*aa,h*aa),BG)
    for mask,(colour,alpha) in COLORS.items():
        region = pya.Region(cell.begin_shapes_rec(layout.layer(mask,0)))&clip
        opacity = Image.new("L",result.size,0);draw = ImageDraw.Draw(opacity)
        for poly in region.each():
            draw.polygon([pt(p) for p in poly.each_point_hull()],fill=alpha)
            for hole in range(poly.holes()):draw.polygon([pt(p) for p in poly.each_point_hole(hole)],fill=0)
        result.paste(Image.new("RGB",result.size,colour),(0,0),opacity)
    if outline_film:
        draw = ImageDraw.Draw(result)
        for poly in (pya.Region(cell.begin_shapes_rec(layout.layer(13,0)))&clip).each():
            points = [pt(p) for p in poly.each_point_hull()]
            draw.line(points+[points[0]],fill="#36d4f2",width=2*aa)
    return result.resize(size,Image.Resampling.LANCZOS)


def render_load_detail(active,before=None):
    hx,hy = active["openings"][0]["center"]
    path = OUT/"nmos_inverter.gds"
    sheet = Image.new("RGB",(1500,640),BG);draw = ImageDraw.Draw(sheet)
    bounds = hx-8,hy-18,hx+18,hy+8
    panels = [(before or path,"Before: external G-D loop" if before else "Direct G-D load"),
              (path,"After: gate into drain")]
    for i,(source,title) in enumerate(panels):
        draw.text((i*500+250,22),title,font=font(24,True),fill="#f4f4ea",anchor="mt")
        sheet.paste(render_crop(source,bounds,(450,450)),(i*500+25,85))
    draw.text((1250,22),"Opening: +/-2 um overlay",font=font(24,True),fill="#f4f4ea",anchor="mt")
    zoom = hx-6,hy-7,hx+6,hy+5
    tile = render_crop(path,zoom,(450,450),True);paint = ImageDraw.Draw(tile)
    def xy(x,y):return ((x-zoom[0])*37.5,(zoom[3]-y)*37.5)
    # Exact 1 um opening + 2 um displacement in either direction.
    a,b = xy(hx-2.5,hy+2.5),xy(hx+2.5,hy-2.5)
    for start,end in (((a[0],a[1]),(b[0],a[1])),((b[0],a[1]),(b[0],b[1])),
                      ((b[0],b[1]),(a[0],b[1])),((a[0],b[1]),(a[0],a[1]))):
        length = abs(end[0]-start[0])+abs(end[1]-start[1])
        for step in range(0,round(length),12):
            t,u = step/length,min(step+7,length)/length
            paint.line((start[0]+(end[0]-start[0])*t,start[1]+(end[1]-start[1])*t,
                        start[0]+(end[0]-start[0])*u,start[1]+(end[1]-start[1])*u),fill="#7df0a8",width=2)
    # The film edge is obtained from the exported mask, not nominal sizing.
    layout = pya.Layout();layout.read(str(path));cell = layout.top_cell()
    below = pya.Region(pya.Box(*[round(v/layout.dbu) for v in (hx-3,hy-12,hx+3,hy)]))
    film = pya.Region(cell.shapes(layout.layer(13,0)))&below
    top = film.bbox().top*layout.dbu;gap = hy-.5-top
    px,py = xy(hx+3.8,top);_,qy = xy(hx+3.8,hy-.5)
    paint.line((px,py,px,qy),fill="#e8e8d8",width=2)
    for y in (py,qy):paint.line((px-5,y,px+5,y),fill="#e8e8d8",width=2)
    paint.text((px+8,(py+qy)/2),f"{gap:.3f} um",font=font(17),fill="#e8e8d8",anchor="lm")
    sheet.paste(tile,(1025,85))
    draw.text((750,585),"Actual GDS masks | cyan outline: semiconductor | green box: opening displacement window",font=font(20),fill="#cfdae4",anchor="mm")
    sheet.save(OUT/"load_drain_opening_v9.png")


def main(before_inverter=None):
    manifest = json.loads((OUT/"manifest.json").read_text())
    metrics = {m["key"]:m for m in manifest["modules"]}
    for family in ("nmos","cmos"):
        sheet = Image.new("RGB",(1800,1530),BG);draw = ImageDraw.Draw(sheet)
        for i,kind in enumerate(KINDS):
            key = family+"_"+kind;x,y = (i%3)*600,(i//3)*500
            draw.text((x+300,y+20),family.upper()+" "+TITLES[kind],font=font(25,True),fill="#f4f4ea",anchor="mt")
            sheet.paste(render(OUT/(key+".gds"),(564,400),circuit(kind)),(x+18,y+60))
            m = metrics[key];q = m["quality"]
            detail = (f"{m['driver_count']} drivers + {m['load_count']} G=D loads | ratio 4" if family == "nmos" else
                      f"{m['transistor_count']} complementary N/P transistors")
            draw.text((x+300,y+476),detail,font=font(16),fill="#cfdae4",anchor="mm")
        draw.text((900,1510),"Actual GDS masks | each cell independently scaled | N: blue, P: orange, gate: violet, contacts: gold",font=font(17),fill="#cfdae4",anchor="mm")
        sheet.save(OUT/(family+"_layout_sheet.png"))
        if family == "nmos":
            sheet.save(OUT/"nmos_halfwidth_defaults.png")
            sheet.save(OUT/"nmos_pad_route_defaults_v9.png")
        else:
            sheet.save(OUT/"cmos_pad_route_defaults_v9.png")
    modes = json.loads((OUT/"load_modes_verification.json").read_text())
    resistor = {m["key"]:m for m in modes if m["load_type"] == "resistor"}
    sheet = Image.new("RGB",(1800,1530),BG);draw = ImageDraw.Draw(sheet)
    for i,kind in enumerate(KINDS):
        x,y = (i%3)*600,(i//3)*500;key = "nmos_"+kind
        draw.text((x+300,y+20),"NMOS "+TITLES[kind],font=font(25,True),fill="#f4f4ea",anchor="mt")
        sheet.paste(render(OUT/"resistor"/(key+".gds"),(564,400),circuit(kind)),(x+18,y+60))
        m = resistor[key]
        draw.text((x+300,y+476),f"{m['stage_count']} film loads | {m['quality']['vias']} openings",font=font(16),fill="#cfdae4",anchor="mm")
    draw.text((900,1510),"Film-resistor option - actual GDS masks - each cell independently scaled",font=font(18),fill="#cfdae4",anchor="mm")
    sheet.save(OUT/"nmos_resistor_layout_sheet.png")
    sheet.save(OUT/"nmos_resistor_defaults_v9.png")
    active = next(m for m in modes if m["key"] == "nmos_inverter" and m["load_type"] == "diode_nmos")
    render_load_detail(active,before_inverter)
    # Same physical scale makes the load choices directly comparable.
    sheet = Image.new("RGB",(1400,820),BG);draw = ImageDraw.Draw(sheet)
    paths = [OUT/"resistor"/"nmos_inverter.gds",OUT/"nmos_inverter.gds"]
    sizes = []
    for path in paths:
        l = pya.Layout();l.read(str(path));b = l.top_cell().dbbox();sizes.append((b.width(),b.height()))
    scale = min(640/max(w for w,h in sizes),590/max(h for w,h in sizes))
    for i,(path,title,subtitle) in enumerate(zip(paths,["Film resistor - optional","G=D nMOS load - default"],
            ["Original 80 um ungated N-film meander","Driver W/L=10/4 um | Load W/L=5/8 um"])):
        x = i*700
        draw.text((x+350,22),title,font=font(28,True),fill="#f4f4ea",anchor="mt")
        sheet.paste(render(path,(680,620),circuit("inverter"),scale),(x+10,80))
        draw.text((x+350,733),subtitle,font=font(20),fill="#cfdae4",anchor="mm")
    draw.text((700,790),"Actual exported masks - same physical scale - default effective drive/load ratio = 4",font=font(20),fill="#cfdae4",anchor="mm")
    sheet.save(OUT/"nmos_load_comparison.png")
    sheet.save(OUT/"nmos_halfwidth_load_comparison.png")
    print("PASS actual-mask NMOS/CMOS sheets and same-scale load comparison",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser();parser.add_argument("--before-inverter",type=Path)
    main(parser.parse_args().before_inverter)
