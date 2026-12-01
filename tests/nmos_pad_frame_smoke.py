"""Automatic pad-frame trimming must preserve all internal conductors."""
import ast
import copy
import os
import sys

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[ROOT,os.path.join(ROOT,'lymtoolkit','toolkit','nanodevice-toolkit')]
import pya
from components.nmos_logic import NMOSLogic
from nmos_logic_tools import logic_parameters
import utils.logic_frame as frame

tree=ast.parse(open(os.path.join(ROOT,'tests','nmos_logic_klayout_smoke.py'),encoding='utf-8').read())
for node in tree.body:
    if isinstance(node,ast.FunctionDef) and node.name in ('verify_metal_connectivity','verify_routing_clearance'):
        exec(compile(ast.Module(body=[node],type_ignores=[]),'geometry_checks','exec'))
original=frame.compact_vertical_pad_frame
seen=[]
def checked(device,layout,cell,*args):
    routes=copy.deepcopy((device.gate_route_chains,device.contact_route_chains,device.route_vias,device.stage_centers))
    masks={layer:pya.Region(cell.shapes(layout.layer(layer,0))) for layer in (11,12,13,15)}
    before=cell.dbbox()
    original(device,layout,cell,*args)
    assert routes==(device.gate_route_chains,device.contact_route_chains,device.route_vias,device.stage_centers)
    for layer in (11,12,13):
        assert (masks[layer]^pya.Region(cell.shapes(layout.layer(layer,0)))).is_empty(),layer
    if hasattr(device,'frame_compaction'):
        x0,y0,x1,y1=device.core_bounds
        content=pya.Region(pya.Box(round(x0/layout.dbu),round(y0/layout.dbu),round(x1/layout.dbu),round(y1/layout.dbu)))
        assert ((masks[15]^pya.Region(cell.shapes(layout.layer(15,0))))&content).is_empty()
        assert cell.dbbox().height()<before.height()
        assert cell.dbbox().width()==before.width()
    seen.append(device)
frame.compact_vertical_pad_frame=checked
defaults={p.key:p.default for p in logic_parameters('dff') if p.key!='cell_name'}
defaults['load_type']='resistor'  # Explicit legacy film-load geometry.
for changes in ({},{'core_height':250.},{'show_core_outline':True,'export_annotations':True,'show_pad_markers':True}):
    layout=pya.Layout();layout.dbu=.001
    d=NMOSLogic(kind='dff',**dict(defaults,**changes));cell=d.create_cell(layout)
    verify_metal_connectivity(layout,cell,d)
    if changes.get('core_height'):
        assert not hasattr(d,'frame_compaction')
        assert abs(d.core_bounds[3]-d.core_bounds[1]-250.)<layout.dbu
    else:
        assert d.frame_compaction['top_trim_um']==12.
        assert d.frame_compaction['bottom_trim_um']==3.5
        assert abs(cell.dbbox().height()-155.5)<layout.dbu
        b=d.pad_bounds
        assert b['VDD'][1]-d.frame_compaction['content_top_um']==d.pad_gap
        assert d.frame_compaction['content_bottom_um']-b['VSS'][3]==d.pad_gap
        assert b['D'][1]-b['CLK'][3]==b['Q'][1]-b['QB'][3]==d.pad_gap
        assert b['D'][3]==b['Q'][3]==d.core_bounds[3]
        assert b['CLK'][1]==b['QB'][1]==d.core_bounds[1]
        islands=[pya.Region(p) for p in pya.Region(cell.shapes(layout.layer(15,0))).merged().each()]
        for supply in ('VDD','VSS'):
            for px,py,cx,cy in d.power_tap_contacts[supply]:
                probes=[pya.Region(pya.Box(round(x/layout.dbu)-1,round(y/layout.dbu)-1,
                                           round(x/layout.dbu)+1,round(y/layout.dbu)+1)) for x,y in ((px,py),(cx,cy))]
                assert any(all(not (island&probe).is_empty() for probe in probes) for island in islands)
    print('PASS frame',changes,'bbox',cell.dbbox(),flush=True)
print('PASS unchanged routing, four masks, power feeds, aligned gaps and fixed-height frame',flush=True)
