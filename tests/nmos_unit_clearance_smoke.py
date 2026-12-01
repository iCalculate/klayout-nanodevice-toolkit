"""Wire-gap-linked subunit clearance and final contact/pad avoidance."""
import ast
import os
import sys
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[ROOT,os.path.join(ROOT,'lymtoolkit','toolkit','nanodevice-toolkit')]
import pya
from components.nmos_logic import NMOSLogic
from nmos_logic_tools import logic_parameters

# Reuse polygon-based extraction, without executing the full GUI smoke suite.
tree=ast.parse(open(os.path.join(ROOT,'tests','nmos_logic_klayout_smoke.py'),encoding='utf-8').read())
for node in tree.body:
    if isinstance(node,ast.FunctionDef) and node.name in ('verify_metal_connectivity','verify_routing_clearance'):
        exec(compile(ast.Module(body=[node],type_ignores=[]),'geometry_checks','exec'))
defaults={p.key:p.default for p in logic_parameters('dff') if p.key!='cell_name'}
defaults['load_type']='resistor'  # Explicit legacy film-load geometry.
assert defaults['stage_gap']==0.
for gap in (1.5,2.,2.5):
    layout=pya.Layout();layout.dbu=.001
    device=NMOSLogic(kind='dff',**dict(defaults,spacing=gap))
    cell=device.create_cell(layout)
    verify_metal_connectivity(layout,cell,device)
    assert device.unit_clearance==gap
    assert device.routing_channel_clearance>=gap
    assert device.channel_width==10. and device.channel_length==4.
    origins=sorted({x for x,y in device.stage_centers})
    assert origins[1]-origins[0]<=origins[2]-origins[1]
    assert (device.preview_regions['metal2']&device.preview_regions['contact'].sized(round(gap/layout.dbu)-1)).is_empty()
    if gap==2.:
        assert origins[1]-origins[0]<origins[2]-origins[1]
        assert cell.dbbox().width()<246.
        assert device.routing_simplification['tracks_compacted']>=1
        closest=[]
        for line in device.resistor_centerlines:
            rx0=min(x for x,y in line);rx1=max(x for x,y in line)
            top=max(y for x,y in line)+device.resistor_width/2
            for paths in list(device.gate_route_chains.values())+list(device.contact_route_chains.values()):
                for path in paths:
                    for a,b in zip(path,path[1:]):
                        ax,ay=a[0]*layout.dbu,a[1]*layout.dbu
                        bx,by=b[0]*layout.dbu,b[1]*layout.dbu
                        if ay==by and ay>top and min(ax,bx)<=rx0 and max(ax,bx)>=rx1:
                            closest.append(ay-device.wire_width/2-top)
        assert any(abs(value-gap)<2*layout.dbu for value in closest),closest
    print('PASS gap',gap,'bbox',cell.dbbox(),'column pitches',[b-a for a,b in zip(origins,origins[1:])],flush=True)
