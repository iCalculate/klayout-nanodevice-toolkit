"""Generate/verify all 18 functions, editable PCells, previews and exports.

Run: .venv/Scripts/python.exe tests/mos_logic_klayout_smoke.py [nmos|cmos]
Output artifacts go to output/mos_logic/ (ignored by Git).
"""
import json
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
import pya
from PyQt5.QtWidgets import QApplication,QGraphicsScene
from PyQt5.QtGui import QImage,QPainter,QColor,QFont,QFontDatabase
from PyQt5.QtCore import QRectF,Qt
from components.mos_logic import MOSLogic
from components.logic_circuits import KINDS
from test_mos_logic import verify_layout
import nanodevice_toolkit as gui

app = QApplication.instance() or QApplication([])
font_path = os.path.join(os.environ.get("WINDIR","C:/Windows"),"Fonts","segoeui.ttf")
if os.path.isfile(font_path):
    QFontDatabase.addApplicationFont(font_path)
out = os.path.join(ROOT,"output","mos_logic")
os.makedirs(out,exist_ok=True)
requested = sys.argv[1:]
families = {f for f in requested if f in ("nmos","cmos")} or {"nmos","cmos"}
keys = {k for k in requested if k not in ("nmos","cmos")}
metrics = []
failures = []

for tool in gui.MOS_LOGIC_TOOLS:
    family,kind = tool.key.split("_",1)
    if family not in families:
        continue
    if keys and tool.key not in keys:
        continue
    started = time.time()
    try:
        values = {p.key:p.default for p in tool.params}
        assert tool.validator(values) == {}
        params = {k:v for k,v in values.items() if k != "cell_name"}
        layout = pya.Layout()
        layout.dbu = .001
        device = MOSLogic(family=family,kind=kind,**params)
        cell = device.create_cell(layout,values["cell_name"])
        verify_layout(layout,cell,device)
        from utils.logic_quality import layout_quality
        quality = layout_quality(layout,cell,device)
        # Native channel/contact gaps are specified by device dimensions.
        # All new routing edges, including same-net notches, meet Wire Gap.
        for mask in ((11,15,16) if family == "cmos" else (11,15)):
            region = pya.Region(cell.shapes(layout.layer(mask,0))).merged()
            errors = list(region.space_check(round(device.spacing/layout.dbu)-1).each())
            assert not errors,("physical spacing",mask,[str(e) for e in errors[:3]])
        used = {layout.get_info(i).layer for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
        assert used <= ({11,12,13,15} if family == "nmos" else {11,12,13,14,15,16})
        assert 14 not in used if family == "nmos" else 14 in used
        layout.write(os.path.join(out,tool.key+".gds"))

        library = pya.Library.library_by_name(tool.library_name)
        declaration = library.layout().pcell_declaration(tool.pcell_name)
        assert [p.name for p in declaration.get_parameters()] == [p.key for p in tool.params]
        editable = pya.Layout()
        editable.dbu = .001
        variant = editable.create_cell(tool.pcell_name,tool.library_name,values)
        assert variant is not None and not variant.bbox().empty()
        top = editable.create_cell("TOP")
        instance = top.insert(pya.CellInstArray(variant.cell_index(),pya.Trans()))
        assert instance.is_pcell()
        path = os.path.join(out,tool.key+"_editable.oas")
        editable.write(path)
        reopened = pya.Layout()
        reopened.read(path)
        assert next(reopened.cell("TOP").each_inst()).is_pcell()
        # Verify an actual PCell edit rotates/rebuilds the physical geometry.
        before = instance.cell.dbbox()
        edited = instance.change_pcell_parameter("rotation",90)
        if edited is not None:
            instance = edited
        assert instance.pcell_parameter("rotation") == 90
        after = instance.cell.dbbox()
        assert abs(before.width()-after.height()) < .002

        scene = QGraphicsScene()
        tool.preview_renderer(scene,values)
        verify_layout(scene._mos_layout,scene._mos_layout.top_cell(),scene._mos_device)
        bounds = scene.itemsBoundingRect().adjusted(-5,-5,5,5)
        image = QImage(1100,850,QImage.Format_ARGB32)
        image.fill(QColor("#17222d"))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        scale = min(1040/bounds.width(),765/bounds.height())
        rw,rh = bounds.width()*scale,bounds.height()*scale
        painter.save()
        scene.render(painter,QRectF((1100-rw)/2,55+(765-rh)/2,rw,rh),bounds,Qt.KeepAspectRatio)
        painter.restore()
        painter.setPen(QColor("#ecece4"))
        painter.setFont(QFont("Segoe UI",16,QFont.Bold))
        painter.drawText(QRectF(20,8,1060,38),Qt.AlignCenter,tool.title)
        painter.end()
        assert image.save(os.path.join(out,tool.key+".png"))
        metrics.append(dict(key=tool.key,bbox_um=[cell.dbbox().left,cell.dbbox().bottom,cell.dbbox().right,cell.dbbox().top],
                            transistor_count=len(device.mos),driver_count=sum(m.role == "driver" for m in device.mos),
                            load_count=len(device.resistors)+sum(m.role == "load" for m in device.mos),
                            load_type=getattr(device,"load_type",None),load_ratio=getattr(device,"load_ratio",None),
                            load_width_ratio=getattr(device,"load_width_ratio",None),
                            load_sizing=device.load_sizing,
                            routing=device.routing_stats,quality=quality,profile=device.selected_profile,
                            refinement=device.route_refinement,
                            seconds=round(time.time()-started,2)))
        print("PASS",tool.key,cell.dbbox(),round(time.time()-started,2),flush=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        failures.append((tool.key,repr(exc)))
        print("FAIL",tool.key,repr(exc),flush=True)

metrics_path = os.path.join(out,"metrics_"+"_".join(sorted(families))+".json")
saved_metrics = list(metrics)
if keys and os.path.isfile(metrics_path):
    with open(metrics_path,encoding="utf-8") as handle:
        saved_metrics.extend(m for m in json.load(handle) if m["key"] not in keys)
with open(metrics_path,"w",encoding="utf-8") as handle:
    json.dump(saved_metrics,handle,indent=2)
assert not failures, failures
print("PASS",len(metrics),"logic functions: geometry, physical spacing, editable PCells, rotation, previews",flush=True)
