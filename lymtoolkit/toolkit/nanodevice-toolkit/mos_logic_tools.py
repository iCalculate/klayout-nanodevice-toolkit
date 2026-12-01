"""Eighteen independent NanoDevice functions sharing one logic registry."""
import os

import pya

from addon_api import ToolSpec, ParameterSpec
from components.logic_circuits import KINDS, TITLES, circuit
from components.mos_logic import MOSLogic
from nmos_logic_tools import logic_parameters, _draw_layer_legend, _draw_unit_map


LOGIC_FUNCTIONS = tuple((family, kind) for family in ("nmos", "cmos") for kind in KINDS)


def tool_key(family, kind):
    return family+"_"+kind


def pcell_name(family, kind):
    suffix = dict(inverter="Inverter", and_nand="ANDNAND", or_nor="ORNOR",
                  xor_xnor="XORXNOR", sr_latch="SRLatch", d_latch="DLatch",
                  dff="DFlipFlop", jkff="JKFlipFlop", tff="TFlipFlop")[kind]
    return family.upper()+suffix+"PCell"


def mos_parameters(family, kind):
    # The existing DFF is the source of truth for pad/routing defaults.
    params = logic_parameters("dff")
    load_params = [s for s in params if s.key in ("load_type","load_ratio","load_width_ratio","load_overlay_margin")]
    params = [s for s in params if s.key not in ("load_type","load_ratio","load_width_ratio","load_overlay_margin")]
    for spec in params:
        if spec.key == "cell_name":
            spec.default = tool_key(family,kind).upper()
        elif spec.key == "core_columns":
            spec.default = 0
            spec.minimum = 0
            spec.tooltip = "0 = route-guided automatic column count; a positive value limits the number of columns."
        elif spec.key in ("channel_length", "channel_width") and family == "cmos":
            spec.label = "N "+spec.label
        elif spec.key == "show_unit_map" and (family,kind) != ("nmos","dff"):
            spec.default = False
        elif spec.key == "stack_base" and family == "cmos":
            spec.choices = [("Gate11 / Diel12 / N13 / P14 / N-contact15 / P-contact16",11)]
        if spec.key == "power_tap_count":
            spec.tooltip = "0 = automatic supply access along the pad edge; positive values fix the number of supply-frame entries."
        if spec.key == "core_margin_x" and (family,kind) != ("nmos","dff"):
            spec.tooltip = "Minimum horizontal routing margin. 0 uses the vertical margin; automatic cores reserve the tracks required by the circuit."
    if (family,kind) != ("nmos","dff"):
        params = [s for s in params if s.key != "show_unit_map"]
    params.append(ParameterSpec("unit_rotation","Internal Device Rotation","Ur","Structure / Routing",-1,
                                    kind="choice",choices=[("Auto: optimize all four directions",-1),("0 degrees",0),("90 degrees",90),
                                                           ("180 degrees",180),("270 degrees",270)]))
    if family == "nmos":
        # Keep every existing common PCell parameter index, including Ur.
        params.extend(load_params)
    if family == "cmos":
        params = [s for s in params if not s.key.startswith("resistor_") and s.key not in ("load_type","load_ratio","load_width_ratio","load_overlay_margin")]
        index = next(i for i,s in enumerate(params) if s.key == "channel_width")+1
        params[index:index] = [
            ParameterSpec("p_channel_length", "P Channel Length", "Lp", "Transistor / Contacts",4.,
                          minimum=.01,maximum=100000.,suffix=" um"),
            ParameterSpec("p_channel_width", "P Channel Width", "Wp", "Transistor / Contacts",10.,
                          minimum=.01,maximum=100000.,suffix=" um"),
        ]
    return params


def make_mos_logic_tools(shape_to_paths, draw_path):
    from mos_logic_pcell import ensure_mos_logic_pcells
    ensure_mos_logic_pcells()
    tools = []
    for family,kind in LOGIC_FUNCTIONS:
        layers = dict(channel=13,resistor=13,contact=15,gate=11,metal1=15,metal2=11,
                      via12=12,dielectric=12,pads=41,labels=6,structure_region=6)
        if family == "cmos":
            layers.update(p_channel=14,p_contact=16)
        def validate(values, family=family,kind=kind):
            params = dict(values)
            params.pop("cell_name",None)
            try:
                MOSLogic(family=family,kind=kind,**params)
            except (TypeError,ValueError) as exc:
                return {"errors":[str(exc)]}
            return {}
        tool = ToolSpec(key=tool_key(family,kind),title=("nMOS" if family == "nmos" else "CMOS")+" "+TITLES[kind],
                        library_name="NanoDeviceToolkitLib",pcell_name=pcell_name(family,kind),
                        preview_renderer=None,params=mos_parameters(family,kind),
                        preview_layers=[(role,dict(p_channel="P-type channel (14/0)",p_contact="P contact (16/0)",
                                                  contact="N contact / common routing (15/0)",gate="Gate (11/0)",
                                                  metal1="Contact routing (15/0)",metal2="Gate routing (11/0)",
                                                  via12="Dielectric openings (12/0)").get(role,role.replace("_"," ").title()))
                                        for role in layers if family != "cmos" or role != "resistor"],
                        layer_ids={role:[layer] for role,layer in layers.items()},validator=validate,
                        preview_policy="manual",documentation_path=os.path.join(os.path.dirname(__file__),"manuals","mos_logic.html"))
        def render(scene,values,visible_layers=None,tool=tool,family=family,kind=kind):
            from PyQt5.QtGui import QColor,QPen,QBrush
            params = dict(values)
            params.pop("cell_name",None)
            device = MOSLogic(family=family,kind=kind,**params)
            layout = pya.Layout()
            layout.dbu = .001
            device.create_cell(layout)
            scene._mos_device = device
            scene._mos_layout = layout
            palette = dict(channel="#159ce5",resistor="#32b7ce",contact="#f3bc42",gate="#b397f6",
                           metal1="#f3bc42",metal2="#b397f6",via12="#e89bff",pads="#f3bc42",
                           labels="#e8e8d8",structure_region="#29d36b",p_channel="#ff8840",p_contact="#ffc840")
            transform = pya.ICplxTrans(1.,device.rotation,False,round(device.x/layout.dbu),round(device.y/layout.dbu))
            roles = ("structure_region","channel","p_channel","gate","contact","p_contact","resistor","via12","pads","labels")
            for role in roles:
                if role not in device.preview_regions:
                    continue
                group = (("contact","metal1") if role == "contact" else ("gate","metal2") if role == "gate" else (role,))
                if not any((visible_layers or {}).get(key,True) for key in group):
                    continue
                # Pad marker has its own optional mask; real pads are already
                # part of contact metal and must not be drawn twice.
                if role == "pads" and not device.show_pad_markers:
                    continue
                region = pya.Region()
                for key in group:
                    if (visible_layers or {}).get(key,True):
                        region += device.preview_regions[key]
                color = QColor(palette[role])
                fill = QColor(color)
                fill.setAlpha(200 if role in ("contact","p_contact") else 175 if role in ("channel","p_channel") else 235)
                for polygon in region.merged().each():
                    for path in shape_to_paths(polygon.transformed(transform),layout.dbu):
                        draw_path(scene,path,QPen(color,0),QBrush(fill))
            if (family,kind) == ("nmos","dff") and device.show_unit_map:
                _draw_actual_unit_map(scene,device,shape_to_paths,draw_path,layout.dbu)
            if device.show_layer_legend:
                if family == "nmos":
                    _draw_layer_legend(scene,device,shape_to_paths,draw_path,palette,layout.dbu)
                else:
                    _draw_cmos_legend(scene,device,shape_to_paths,draw_path,palette,layout.dbu)
        tool.preview_renderer = render
        tools.append(tool)
    return tools


def _draw_actual_unit_map(scene,device,shape_to_paths,draw_path,dbu):
    from PyQt5.QtGui import QColor,QPen,QBrush
    bounds = scene.itemsBoundingRect()
    size = max(3.,device.label_size)
    groups = {}
    for index,col in enumerate(device.stage_columns):
        groups.setdefault(col,[]).append(index)
    names = []
    for col,indices in sorted(groups.items()):
        value = " / ".join(device.circuit.stages[i].name for i in indices)
        names.append(value)
        center = sum((device.stage_bounds[i][0]+device.stage_bounds[i][2])/2 for i in indices)/len(indices)
        if device.rotation != 0:
            center = bounds.left()+(col+.5)*bounds.width()/len(groups)
        region = pya.TextGenerator.default_generator().text(value,dbu,size)
        width = region.bbox().width()*dbu
        color = QColor("#ecece4")
        for polygon in region.each():
            for path in shape_to_paths(polygon,dbu):
                path.translate(center-width/2,bounds.bottom()+2.2*size)
                draw_path(scene,path,QPen(color,0),QBrush(color))
    scene._nmos_unit_map = tuple(names)


def _draw_cmos_legend(scene,device,shape_to_paths,draw_path,palette,dbu):
    from PyQt5.QtGui import QColor,QPen,QBrush
    bounds = scene.itemsBoundingRect()
    size = max(3.5,device.label_size*1.25)
    entries = [("channel","13/0  N-type channel"),("p_channel","14/0  P-type channel"),
               ("contact","15/0  N contact, common routing, power and pads"),
               ("p_contact","16/0  P contacts and local access"),
               ("gate","11/0  Gates, routing and contact bridges"),
               ("via12","12/0  Explicit contact / gate openings")]
    if device.show_pad_markers:
        entries.append(("pads","41/0  Optional pad marker"))
    if device.export_annotations:
        entries.append(("labels","6/0  Exported labels / guides"))
    for index,(role,value) in enumerate(entries):
        region = pya.TextGenerator.default_generator().text(value,dbu,size)
        color = QColor(palette[role])
        for polygon in region.each():
            for path in shape_to_paths(polygon,dbu):
                path.translate(bounds.left(),bounds.bottom()+3*size+index*1.8*size)
                draw_path(scene,path,QPen(color,0),QBrush(color))
    scene._mos_layer_legend = tuple(value for _,value in entries)
