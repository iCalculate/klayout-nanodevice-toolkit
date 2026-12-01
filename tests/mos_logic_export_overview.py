"""Package the verified smoke exports into a preview/catalog/download bundle."""
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0,ROOT)
import pya
from PIL import Image,ImageChops,ImageDraw,ImageFont
from components.logic_circuits import KINDS,TITLES

out = os.path.join(ROOT,"output","mos_logic")
font_path = os.path.join(os.environ.get("WINDIR","C:/Windows"),"Fonts","segoeui.ttf")
font = ImageFont.truetype(font_path,25)
bg = (23,34,45)
manifest = []
catalog = pya.Layout()
catalog.dbu = .001
top = catalog.create_cell("MOS_LOGIC_CATALOG")
overview = Image.new("RGB",(1800,3000),bg)

for fi,family in enumerate(("nmos","cmos")):
    with open(os.path.join(out,"metrics_"+family+".json"),encoding="utf-8") as handle:
        metrics = {m["key"]:m for m in json.load(handle)}
    assert len(metrics) == 9, family+" exports have not all passed"
    sheet = Image.new("RGB",(1800,1500),bg)
    draw = ImageDraw.Draw(sheet)
    for i,kind in enumerate(KINDS):
        key = family+"_"+kind
        path = os.path.join(out,key+".png")
        preview = Image.open(path).convert("RGB")
        box = ImageChops.difference(preview,Image.new("RGB",preview.size,bg)).getbbox()
        if box:
            preview = preview.crop(box)
        preview.thumbnail((560,430),Image.Resampling.LANCZOS)
        x,y = (i%3)*600,(i//3)*500
        sheet.paste(preview,(x+(600-preview.width)//2,y+55+(430-preview.height)//2))
        title = ("nMOS" if family == "nmos" else "CMOS")+" "+TITLES[kind]
        draw.text((x+300,y+12),title,font=font,fill=(236,236,228),anchor="mt")
        b = metrics[key]["bbox_um"]
        entry = dict(metrics[key],width_um=round(b[2]-b[0],3),height_um=round(b[3]-b[1],3),
                     gds=key+".gds",editable_oas=key+"_editable.oas",preview=key+".png")
        manifest.append(entry)
        source = pya.Layout()
        source.read(os.path.join(out,key+".gds"))
        cell = catalog.create_cell(key.upper())
        cell.copy_tree(source.top_cell())
        bounds = cell.bbox()
        dx = round((i%3)*420/catalog.dbu)-bounds.left
        dy = round((5-fi*3-i//3)*320/catalog.dbu)-bounds.bottom
        top.insert(pya.CellInstArray(cell.cell_index(),pya.Trans(dx,dy)))
    sheet.save(os.path.join(out,family+"_overview.png"))
    overview.paste(sheet,(0,fi*1500))

overview.save(os.path.join(out,"overview.png"))
catalog.write(os.path.join(out,"logic_catalog.gds"))
with open(os.path.join(out,"manifest.json"),"w",encoding="utf-8") as handle:
    json.dump(dict(function_count=18,modules=manifest),handle,indent=2)
bundle = os.path.join(out,"mos_logic_modules.zip")
with zipfile.ZipFile(bundle,"w",zipfile.ZIP_DEFLATED) as archive:
    previews = {m["preview"] for m in manifest}|{"nmos_overview.png","cmos_overview.png","overview.png",
                 "nmos_layout_sheet.png","cmos_layout_sheet.png","nmos_load_comparison.png",
                 "nmos_halfwidth_defaults.png","nmos_halfwidth_load_comparison.png"}
    previews.update(("nmos_resistor_layout_sheet.png","pad_route_fixes_v9.png","xor_alignment_v9.png",
                     "load_drain_opening_v9.png","nmos_pad_route_defaults_v9.png","nmos_resistor_defaults_v9.png","cmos_pad_route_defaults_v9.png"))
    for name in sorted(os.listdir(out)):
        if name.endswith((".gds",".oas")) or name in previews or name in ("manifest.json","verification.xml","load_modes_verification.json","load_parameter_verification.json","load_sizing.csv","active_load_comparison.json","active_load_comparison.csv","pad_route_comparison_v9.json","pad_route_comparison_v9.csv"):
            archive.write(os.path.join(out,name),name)
    optional = os.path.join(out,"resistor")
    if os.path.isdir(optional):
        for name in sorted(os.listdir(optional)):
            if name.endswith((".gds",".oas")):
                archive.write(os.path.join(optional,name),"resistor/"+name)
    archive.write(os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit","manuals","mos_logic.html"),"manual.html")
print("PASS 18 verified modules, combined GDS, two family overviews and ZIP bundle",flush=True)
print(bundle,flush=True)
