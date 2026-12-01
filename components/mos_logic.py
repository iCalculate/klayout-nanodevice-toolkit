"""LabPDK nMOS/CMOS logic with a common four-sided probing frame (um).

All functions share a graph-driven placement search and a clearance-aware
two-plane Manhattan router. The old nMOS DFF remains an explicit compatibility option.
P contacts are local on 16/0; an explicit 12/0 opening joins each external
P terminal to 11/0. They never silently short to the 15/0 routing plane.
"""
import math
import hashlib
import json
import os
import copy

import pya

from components.logic_circuits import circuit, port_label
from components.nmos_logic import NMOSLogic
from utils.logic_router import LogicRouter, routing_metrics, straight_runs
from utils.mos_placement import rotate_point,dependency_groups


class MOSLogic:
    _PROFILE_CACHE = {}
    _GEOMETRY_CACHE = {}
    _PRESET_PROFILES = None
    PROFILE_VERSION = "pad-access-cleanup-9"

    def __init__(self, family="nmos", kind="inverter", p_channel_length=0.,
                 p_channel_width=0., unit_rotation=-1, native_style="auto", legacy_dff=False, **parameters):
        if family not in ("nmos", "cmos"):
            raise ValueError("Logic family must be nmos or cmos")
        self.circuit = circuit(kind)
        # Reuse the original parameter validation and serialization contract.
        # CMOS has no loads, so load-specific constraints must not reject it.
        checked = dict(parameters)
        if legacy_dff and family == "nmos":
            checked.setdefault("load_type", "resistor")
        requested_columns = checked.get("core_columns",0)
        if requested_columns == 0:
            checked["core_columns"] = min(10,max(1,math.ceil(len(self.circuit.stages)/2)))
        if family == "cmos":
            for key in tuple(checked):
                if key.startswith("resistor_") or key in ("load_type", "load_ratio", "load_width_ratio", "load_overlay_margin"):
                    checked.pop(key)
            dummy_width = max(float(checked.get("wire_width",2.)),
                              float(checked.get("via_size",1.))+2*float(checked.get("enclosure",.5)))
            checked.update(resistor_width=dummy_width,resistor_length=8*(dummy_width+2),
                           resistor_gap=2.,resistor_folds=1,load_type="resistor")
        base = NMOSLogic(kind="dff" if family == "nmos" and kind == "dff" else "inverter", **checked)
        self.__dict__.update(base.__dict__)
        self.family, self.kind = family, kind
        if family == "cmos":
            self.__dict__.pop("load_type", None)
            self.__dict__.pop("load_ratio", None)
            self.__dict__.pop("load_width_ratio", None)
            self.__dict__.pop("load_overlay_margin", None)
        self.requested_columns = requested_columns
        if native_style not in ("auto","stacked","planar"):
            raise ValueError("Native style must be auto, stacked or planar")
        self._native_style_request = native_style
        self.native_style = ("stacked" if native_style == "auto" else native_style) if family == "nmos" else "planar"
        self.unit_rotation = int(unit_rotation)
        if self.unit_rotation not in (-1,0,90,180,270) or self.unit_rotation != unit_rotation:
            raise ValueError("Internal device rotation must be Auto (-1), 0, 90, 180 or 270 degrees")
        self._legacy = base if legacy_dff and family == "nmos" and kind == "dff" else None
        self.p_channel_length = float(p_channel_length) or self.channel_length
        self.p_channel_width = float(p_channel_width) or self.channel_width
        if not all(math.isfinite(v) and v > 0 for v in (self.p_channel_length, self.p_channel_width)):
            raise ValueError("P channel length and width must be finite and positive")
        if family == "cmos":
            if self.p_channel_width < max(self.wire_width, self.via_size+2*self.enclosure):
                raise ValueError("P channel width must enclose the wiring and openings")
            if self.p_channel_length+self.contact_size < self.wire_width+self.spacing:
                raise ValueError("P gate landings require more separation")
            if abs(self.contact_offset_y) >= self.p_channel_width+self.contact_overhang-self.enclosure:
                raise ValueError("P contacts must overlap the P channel")
            self.layers.update(p_channel=14, p_contact=16)
        if self.uniform_pad_frame:
            self.pad_size = self.pad_height
            self.side_pad_height = 0.
        self.mos, self.resistors = self.circuit.netlist(family, getattr(self,"load_type","diode_nmos"))
        self._configuration = (family,kind,self.p_channel_length,self.p_channel_width,self.unit_rotation,native_style,requested_columns,
                               tuple(sorted((k,repr(v)) for k,v in checked.items() if k not in ("x","y","rotation"))))
        presentation = {"x","y","rotation","show_labels","show_layer_legend","show_unit_map","export_annotations",
                        "show_core_outline","show_pad_markers","label_size","pad_label_size"}
        geometry = {k:v for k,v in self.__dict__.items() if isinstance(v,(str,int,float,bool)) and k not in presentation}
        if family == "nmos" and self.load_type == "resistor":
            # Reuse the verified film-load profiles when users select the
            # original load. The ratio has no effect on that geometry.
            geometry.pop("load_type",None)
            geometry.pop("load_ratio",None)
            geometry.pop("load_width_ratio",None)
            geometry.pop("load_overlay_margin",None)
        self.geometry_fingerprint = hashlib.sha256(json.dumps(geometry,sort_keys=True).encode()).hexdigest()
        self._load_seed_fingerprint = None
        if family == "nmos" and self.load_type == "diode_nmos" and (self.load_ratio != 4. or self.load_width_ratio != .5 or self.load_overlay_margin != 2.):
            seed_geometry = dict(geometry,load_ratio=4.,load_width_ratio=.5,load_overlay_margin=2.)
            self._load_seed_fingerprint = hashlib.sha256(json.dumps(seed_geometry,sort_keys=True).encode()).hexdigest()

    @property
    def wire_gap(self):
        return self.spacing

    @property
    def ports(self):
        return self.circuit.ports

    def create_cell(self, layout, name=None, target_cell=None):
        if self._legacy is not None:
            cell = self._legacy.create_cell(layout, name or "NMOS_DFF", target_cell)
            self.__dict__.update(self._legacy.__dict__)
            return cell
        name = name or (self.family + "_" + self.kind).upper()
        cell = target_cell if target_cell is not None else layout.create_cell(name)
        geometry_key = (layout.dbu,tuple(sorted((k,repr(v)) for k,v in self.__dict__.items()
                                               if isinstance(v,(str,int,float,bool)))))
        cached_geometry = self._GEOMETRY_CACHE.get(geometry_key)
        if cached_geometry is not None:
            state,masks = cached_geometry
            self.__dict__.update(copy.deepcopy(state))
            self.selected_profile["cache_hit"] = True
            cell.clear()
            for mask,region in masks.items():
                cell.shapes(layout.layer(mask,0)).insert(region)
            return cell
        if min(self.channel_length, self.p_channel_length, self.via_size,
               self.spacing, self.enclosure) < 2*layout.dbu:
            raise ValueError("Layout grid is too coarse for requested dimensions")
        from utils.logic_quality import layout_quality,quality_score,routing_pressure
        failure,best = None,None
        self.route_attempt_errors = []
        self._seen_placements = set()
        self.optimization_candidates = []
        self._placement_hint,self._net_weights,self._freeze_placement = None,None,False
        cache_key = (self._configuration,layout.dbu)
        cached = self._PROFILE_CACHE.get(cache_key)
        if cached is None and layout.dbu == .001:
            if self._PRESET_PROFILES is None:
                try:
                    with open(os.path.join(os.path.dirname(__file__),"logic_layout_presets.json"),encoding="utf-8") as handle:
                        data = json.load(handle)
                    MOSLogic._PRESET_PROFILES = data["profiles"] if data.get("version") == self.PROFILE_VERSION else {}
                except (OSError,ValueError,KeyError):
                    MOSLogic._PRESET_PROFILES = {}
            preset = self._PRESET_PROFILES.get(self.geometry_fingerprint)
            if preset is not None:
                cached = (preset["native_style"],preset["attempt"],preset.get("refine",False),preset.get("placement"),preset.get("columns",self.core_columns))
            elif self._load_seed_fingerprint:
                seed = self._PRESET_PROFILES.get(self._load_seed_fingerprint)
                if seed is not None:
                    # A ratio edit retains the regular default arrangement.
                    # Repack using the new load envelopes and reroute, with
                    # extra lanes if needed; every candidate is validated.
                    for growth in range(3):
                        self.native_style = seed["native_style"]
                        self.core_columns = seed.get("columns",self.core_columns)
                        self._placement_hint = seed.get("placement")
                        self._freeze_placement = self._placement_hint is not None
                        self._routing_refine = False
                        attempt = seed["attempt"]+growth*8
                        cell.clear()
                        try:
                            if self._build(layout,cell,attempt) is False:continue
                            self.layout_quality = layout_quality(layout,cell,self)
                            self.selected_profile = dict(native_style=self.native_style,attempt=attempt,refine=False,
                                placement=self.placement_recipe,columns=self.core_columns,cache_hit=False,load_ratio_seed=True)
                            self._PROFILE_CACHE[cache_key] = (self.native_style,attempt,False,self.placement_recipe,self.core_columns)
                            self._cache_geometry(layout,cell,geometry_key)
                            return cell
                        except ValueError:
                            self._seen_placements.clear()
                    self.core_columns = min(int(self.requested_columns) or self.core_columns,len(self.circuit.stages))
        if cached is not None:
            self.native_style,attempt = cached[:2]
            self._routing_refine = cached[2] if len(cached) > 2 else False
            self._placement_hint = cached[3] if len(cached) > 3 else None
            self._freeze_placement = self._placement_hint is not None
            if len(cached) > 4:
                self.core_columns = cached[4]
            try:
                self._build(layout,cell,attempt)
                self.layout_quality = layout_quality(layout,cell,self)
                self.selected_profile = dict(native_style=self.native_style,attempt=attempt,refine=self._routing_refine,
                                             placement=self.placement_recipe,columns=self.core_columns,cache_hit=True)
                self._cache_geometry(layout,cell,geometry_key)
                return cell
            except ValueError:
                self._seen_placements.clear()
                self._PROFILE_CACHE.pop(cache_key,None)
        styles = (("stacked","planar") if self.family == "nmos" and self._native_style_request == "auto" else (self.native_style,))
        variants = range(8) if self.unit_rotation == -1 else (0,)
        for growth in range(6):
            for style in styles:
                for variant in variants:
                    attempt = growth*8+variant
                    cell.clear()
                    self.native_style = style
                    self._routing_refine = False
                    self._placement_hint,self._net_weights,self._freeze_placement = None,None,False
                    try:
                        if self._build(layout,cell,attempt) is False:
                            continue
                        quality = layout_quality(layout,cell,self)
                        score = quality_score(quality,self.wire_width)
                        self.optimization_candidates.append(dict(native_style=style,attempt=attempt,quality=quality,score=score))
                        if best is None or score < best[0]:
                            masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                                     for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
                            best = (score,dict(self.__dict__),masks,quality,(style,attempt,False,self.placement_recipe,self.core_columns))
                    except ValueError as exc:
                        failure = exc
                        self.route_attempt_errors.append((style,attempt,str(exc)))
            if best is not None and growth >= 1:
                break
        if best is not None:
            if self.requested_columns == 0:
                count = len(self.circuit.stages)
                initial_columns = best[4][4]
                alternatives = ({1,count} if count <= 2 else {math.ceil(count/3),min(10,count,initial_columns+1)})-{initial_columns}
                for columns in sorted(alternatives):
                    # An orientation that routes in two rows may fail in three.
                    # Search orientations again instead of transferring only one
                    # winning pose between incompatible aspect ratios.
                    style = best[4][0]
                    base_growth = best[4][1]//8
                    for growth in sorted({max(0,base_growth-1),base_growth,base_growth+1}):
                        self._seen_placements.clear()
                        for variant in variants:
                            self.__dict__.update(best[1])
                            self.core_columns,self.native_style = columns,style
                            attempt = growth*8+variant
                            self._placement_hint,self._net_weights,self._freeze_placement = None,None,False
                            self._routing_refine = False
                            cell.clear()
                            try:
                                if self._build(layout,cell,attempt) is False:
                                    continue
                                q = layout_quality(layout,cell,self)
                                score = quality_score(q,self.wire_width)
                                self.optimization_candidates.append(dict(phase="column_search",columns=columns,
                                                                         native_style=style,attempt=attempt,quality=q,score=score))
                                if score < best[0]:
                                    masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                                             for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
                                    best = (score,dict(self.__dict__),masks,q,(style,attempt,False,self.placement_recipe,columns))
                            except ValueError as exc:
                                self.route_attempt_errors.append((style,attempt,"columns="+str(columns)+": "+str(exc)))
            for iteration in range(2):
                self.__dict__.update(best[1])
                self.native_style,attempt = best[4][:2]
                self._net_weights = routing_pressure(self)
                self._placement_hint,self._freeze_placement = best[4][3],False
                self._routing_refine = False
                self._seen_placements.clear()
                cell.clear()
                try:
                    self._build(layout,cell,attempt)
                    feedback_quality = layout_quality(layout,cell,self)
                    score = quality_score(feedback_quality,self.wire_width)
                    self.optimization_candidates.append(dict(phase="routing_feedback",iteration=iteration,
                                                             quality=feedback_quality,score=score))
                    if score >= best[0]:
                        break
                    masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                             for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
                    best = (score,dict(self.__dict__),masks,feedback_quality,
                            (self.native_style,attempt,False,self.placement_recipe,self.core_columns))
                except ValueError:
                    break
            # Refine only the winning floorplan with the complete route-order
            # search. Retain the fast result if the physical result is worse.
            self.__dict__.update(best[1])
            self.native_style,attempt = best[4][:2]
            self.core_columns = best[4][4]
            self._routing_refine = True
            self._placement_hint,self._freeze_placement = best[4][3],True
            self._net_weights = None
            self._seen_placements.clear()
            cell.clear()
            try:
                self._build(layout,cell,attempt)
                refined = layout_quality(layout,cell,self)
                score = quality_score(refined,self.wire_width)
                if score < best[0]:
                    masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                             for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
                    best = (score,dict(self.__dict__),masks,refined,(self.native_style,attempt,True,self.placement_recipe,self.core_columns))
            except ValueError:
                pass
            candidates,errors = self.optimization_candidates,self.route_attempt_errors
            _,state,masks,quality,profile = best
            self.__dict__.update(state)
            self.optimization_candidates,self.route_attempt_errors = candidates,errors
            self.layout_quality = quality
            self.selected_profile = dict(native_style=profile[0],attempt=profile[1],refine=profile[2],placement=profile[3],columns=profile[4],cache_hit=False)
            cell.clear()
            for mask,region in masks.items():
                cell.shapes(layout.layer(mask,0)).insert(region)
            self.optimize_spacing(layout,cell)
            if len(self.circuit.stages)>1 and not self.core_width and not self.core_height:
                from utils.mos_regularity import optimize_regularity
                optimize_regularity(self,layout,cell)
            p = self.selected_profile
            profile = (p["native_style"],p["attempt"],p["refine"],p["placement"],p["columns"])
            self._PROFILE_CACHE[cache_key] = profile
            if len(self._PROFILE_CACHE) > 128:
                self._PROFILE_CACHE.pop(next(iter(self._PROFILE_CACHE)))
            self._cache_geometry(layout,cell,geometry_key)
            return cell
        raise failure

    def optimize_spacing(self,layout,cell):
        """Compress actual row, column and individual-device gaps to convergence."""
        from utils.logic_quality import layout_quality,quality_score
        step = self.routing_pitch or self.wire_width+self.spacing

        def snapshot():
            return (quality_score(self.layout_quality,self.wire_width),dict(self.__dict__),
                    {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                     for i in layout.layer_indexes() if not cell.shapes(i).is_empty()})

        best = snapshot()

        def trial(recipe,phase,**details):
            nonlocal best
            self.__dict__.update(best[1])
            profile = dict(self.selected_profile)
            self._placement_hint,self._freeze_placement = recipe,True
            self._net_weights,self._routing_refine = None,False
            self._seen_placements.clear()
            cell.clear()
            try:
                self._build(layout,cell,profile["attempt"])
                q = layout_quality(layout,cell,self)
                score = quality_score(q,self.wire_width)
                self.optimization_candidates.append(dict(phase=phase,quality=q,score=score,**details))
                old = best[1]["layout_quality"]
                if (score < best[0] and q["area_um2"] <= old["area_um2"]+.001 and
                        q["core_area_um2"] <= old["core_area_um2"]+.001):
                    self.layout_quality = q
                    self.selected_profile = dict(profile,placement=self.placement_recipe,refine=False)
                    best = snapshot()
                    return True
            except ValueError:
                pass
            return False

        for _ in range(8):
            improved = False
            recipe = best[1]["selected_profile"]["placement"]
            cuts = [(axis,boundary) for axis in (0,1)
                    if not (self.core_width if axis == 0 else self.core_height)
                    for boundary in range(1,1+max(pose[axis+1] for pose in recipe))]
            for axis,boundary in cuts:
                recipe = [list(pose)+[0.]*(5-len(pose)) for pose in best[1]["selected_profile"]["placement"]]
                for pose in recipe:
                    if pose[axis+1] >= boundary:pose[axis+3] -= step
                improved |= trial(recipe,"gap_compaction",axis=axis,boundary=boundary)
            # One crowded device must not freeze every other device in its
            # row or column. Use actual native footprints to locate isolated
            # excess gaps, then test a rigid, grid-aligned device translation.
            self.__dict__.update(best[1])
            if not self.core_width and not self.core_height:
                boxes = {}
                for index in range(len(self.circuit.stages)):
                    region = self.stage_contact_regions.get(index,pya.Region()).dup()
                    for (stage,_),film in self.stage_film_regions.items():
                        if stage == index:region += film
                    box = region.bbox()
                    boxes[index] = (box.left*layout.dbu,box.bottom*layout.dbu,
                                    box.right*layout.dbu,box.top*layout.dbu)
                moves = []
                for index,box in boxes.items():
                    for axis in (0,1):
                        if self.stage_bounds[index][axis] < step-.001:continue
                        peers = [other[axis+2] for j,other in boxes.items() if j != index and
                                 other[axis+2] <= box[axis]+.001 and
                                 min(other[3-axis],box[3-axis]) > max(other[1-axis],box[1-axis])]
                        previous = max(peers,default=0.)
                        gap = box[axis]-previous
                        if gap >= self.spacing+step-.001:moves.append((gap,index,axis))
                for _,index,axis in sorted(moves,reverse=True)[:4]:
                    recipe = [list(pose)+[0.]*(5-len(pose)) for pose in best[1]["selected_profile"]["placement"]]
                    recipe[index][axis+3] -= step
                    improved |= trial(recipe,"device_gap_compaction",axis=axis,stage=index)
            if not improved:break
        self.__dict__.update(best[1])
        cell.clear()
        for mask,region in best[2].items():
            cell.shapes(layout.layer(mask,0)).insert(region)

    def _cache_geometry(self,layout,cell,key):
        masks = {layout.get_info(i).layer:pya.Region(cell.shapes(i)).dup()
                 for i in layout.layer_indexes() if not cell.shapes(i).is_empty()}
        self._GEOMETRY_CACHE[key] = (copy.deepcopy(self.__dict__),masks)
        if len(self._GEOMETRY_CACHE) > 48:
            self._GEOMETRY_CACHE.pop(next(iter(self._GEOMETRY_CACHE)))

    def _build(self, layout, cell, attempt, placement_only=False):
        d, dbu = self, layout.dbu
        d._fabrication_dbu = dbu
        wire, gap = d.wire_width, d.spacing
        step = d.routing_pitch or wire+gap
        landing = d.via_size+2*d.enclosure
        up = lambda value: math.ceil(value/step-1e-9)*step
        down = lambda value: math.floor(value/step+1e-9)*step
        snap = lambda value: round(value/step)*step
        d.preview_regions = {key: pya.Region() for key in d.layers}
        d.conductor_terminals, d.terminals = [], []
        d.stage_centers, d.electrode_bodies, d.gate_stems = [], [], []
        d.contact_electrodes = []
        d.__dict__.pop("frame_compaction",None)
        d.resistor_centerlines, d.resistor_endpoints = [], []
        d.fet_contacts, d.native_devices = [], []
        d.pad_bounds, d.pin_positions, d.buses = {}, {}, {}
        fixed, blockers, anchors = [], [], {}
        d.conductors_by_net = {}
        d.native_contact_access = {}
        d.stage_output_rectangles = {}
        d.designed_gate_region = pya.Region()
        d.stage_label_requests = []
        d.stage_power_terminals = []
        d.stage_film_regions,d.stage_contact_regions = {},{}
        d.fabrication_wires,d.fabrication_fixed,d.fabrication_body = {},{},{}
        d.fabrication_vias = []
        d.load_openings = []
        d.native_net_groups = {}
        active_transform = None
        fet_anchor = None

        def point(x,y):
            if fet_anchor is not None:
                x,y = y,fet_anchor-x
            if active_transform is None:
                return x,y
            angle,dx,dy = active_transform
            rx,ry = rotate_point(x,y,angle)
            return rx+dx,ry+dy

        def bounds_transform(bounds):
            a,b,c,e = bounds
            ax,ay = point(a,b)
            bx,by = point(c,e)
            return min(ax,bx),min(ay,by),max(ax,bx),max(ay,by)

        def rectangle(bounds):
            return pya.Box(*[round(v/dbu) for v in bounds])

        def emit(role, bounds, net=None, reserve=True, clearance=None, wire_segment=False, via_landing=False):
            bounds = bounds_transform(bounds)
            shape = rectangle(bounds)
            d.preview_regions[role].insert(shape)
            if active_transform is not None:
                if role in ("channel","p_channel","resistor"):
                    d.stage_film_regions.setdefault((index,d.layers[role]),pya.Region()).insert(shape)
                elif role in ("contact","p_contact"):
                    d.stage_contact_regions.setdefault(index,pya.Region()).insert(shape)
            if role not in ("pads", "labels", "structure_region") or (
                    d.show_pad_markers if role == "pads" else d.export_annotations):
                cell.shapes(layout.layer(d.layers[role], 0)).insert(shape)
            if net is not None:
                d.conductors_by_net.setdefault((net, d.layers[role]), pya.Region()).insert(shape)
                if not wire_segment and d.layers[role] in (11,15,16):
                    d.fabrication_fixed.setdefault((net,d.layers[role]),pya.Region()).insert(shape)
                    if not via_landing:
                        d.fabrication_body.setdefault((net,d.layers[role]),pya.Region()).insert(shape)
                if reserve and role in ("contact", "metal1", "gate", "metal2"):
                    fixed.append((net, 0 if role in ("contact", "metal1") else 1,
                                  *bounds, gap if clearance is None else clearance))

        def square(role, x, y, size, net=None, via_landing=False, contact_mask=15):
            if role == "via12" and net is not None:
                px,py = point(x,y)
                d.fabrication_vias.append((net,round(px/dbu),round(py/dbu),contact_mask))
                net = None
            emit(role, (x-size/2, y-size/2, x+size/2, y+size/2), net,via_landing=via_landing)

        def stroke(role, points, width, net=None):
            if net is not None and d.layers[role] in (11,15,16):
                d.fabrication_wires.setdefault((net,d.layers[role]),[]).append(
                    [(round(px/dbu),round(py/dbu)) for px,py in (point(x,y) for x,y in points)])
            for (ax, ay), (bx, by) in zip(points, points[1:]):
                bounds = (min(ax,bx)-width/2,min(ay,by)-width/2,
                          max(ax,bx)+width/2,max(ay,by)+width/2)
                emit(role,bounds,net,wire_segment=True)
                if role == "contact" and active_transform is not None:
                    d.native_contact_access.setdefault(net,pya.Region()).insert(rectangle(bounds_transform(bounds)))

        def text(value, x, y, size=None):
            if not d.show_labels:
                return
            size = size or d.label_size
            x,y = point(x,y)
            region = pya.TextGenerator.default_generator().text(value, dbu, size)
            region.transform(pya.Trans(round(x/dbu), round(y/dbu)))
            d.preview_regions["labels"] += region
            if d.export_annotations:
                cell.shapes(layout.layer(d.layers["labels"], 0)).insert(region)

        def pin(net, x, y, plane):
            nonlocal active_transform,fet_anchor
            x,y = point(x,y)
            node = (plane, round(x/step), round(y/step))
            gx,gy = node[1]*step,node[2]*step
            if abs(gx-x)>dbu/2 or abs(gy-y)>dbu/2:
                saved_transform,saved_anchor = active_transform,fet_anchor
                active_transform = fet_anchor = None
                try:
                    stroke("contact" if plane == 0 else "gate",[(x,y),(gx,y),(gx,gy)],wire,net)
                finally:
                    active_transform,fet_anchor = saved_transform,saved_anchor
            anchors.setdefault(net, []).append(node)
            d.terminals.append((net, x, y, plane))
            return node

        def contact_probe(net, x, y, layer):
            x,y = point(x,y)
            d.conductor_terminals.append((net, x, y, layer))

        diode_load = d.family == "nmos" and d.load_type == "diode_nmos"
        npitch = d.channel_length+d.contact_size
        ppitch = d.p_channel_length+d.contact_size
        n_half = max(d.channel_width/2, abs(d.contact_offset_y)+d.channel_width/2+d.contact_overhang)
        n_gate = down(min(-n_half-gap-wire/2, -d.channel_width/2-d.gate_overhang))
        n_tip = n_gate
        p_half = max(d.p_channel_width/2, abs(d.contact_offset_y)+d.p_channel_width/2+d.contact_overhang)
        p_row = up(n_half+p_half+2*(gap+wire/2)+step) if d.family == "cmos" else 0.
        shared_gate = d.family == "cmos" and abs(npitch-ppitch) < dbu
        if d.family == "cmos" and not shared_gate:
            p_row += 3*step
        middle_gate = snap((n_half+p_row-p_half)/2)
        p_output_track = up(p_row+p_half+gap+wire/2)
        p_tip = p_output_track+step
        p_gate = middle_gate+step
        rstep = d.resistor_width+d.resistor_gap
        rspan = (2*d.resistor_folds-1)*rstep
        rbottom = up(n_half+gap+landing/2)
        rtop = rbottom+d.resistor_leg_height+d.resistor_width/2
        d.load_sizing = {}
        columns = min(d.core_columns, len(d.circuit.stages))
        rows = math.ceil(len(d.circuit.stages)/columns)
        growth = attempt//8
        lane = (growth-1)*step+max(0., d.stage_gap-gap)
        margin_x = up(max(d.core_margin_x or d.core_margin, (1+max(0,growth-1))*step))
        margin_y = up(max(d.core_margin, (1+max(0,growth-1))*step))
        access = up(d.contact_size/2+gap+wire/2)
        profiles = []
        for stage in d.circuit.stages:
            count = len(stage.inputs)
            left = down(-access-wire/2)
            right = up(max(count*npitch+access+wire/2,
                           count*ppitch+access+wire/2 if d.family == "cmos" else rspan+gap+landing+step+wire/2))
            lower = down(min(n_gate-wire/2, n_tip-wire/2 if stage.operation == "NOR" else n_gate-wire/2)) if d.family == "nmos" else down(min(-n_half, n_tip-wire/2 if stage.operation == "NOR" else -n_half))
            upper = up(rtop) if d.family == "nmos" else up(p_tip+wire/2 if stage.operation == "NAND" else p_row+p_half)
            gate_y = n_gate if d.family == "nmos" else middle_gate
            pins = [(net,(j+.5)*npitch,gate_y) for j,net in enumerate(stage.inputs)]
            pins.append((stage.output,-access,snap(d.contact_offset_y)))
            if stage.operation == "NOR":
                pins.append(("VSS",snap(npitch),n_tip))
                if d.family == "nmos":
                    pins.append((stage.output,up(count*npitch+access),snap(d.contact_offset_y)))
            else:
                pins.append(("VSS",up(count*npitch+access),snap(d.contact_offset_y)))
            if d.family == "nmos":
                pins.append(("VDD",up(rspan+gap+landing+step),rbottom))
            elif stage.operation == "NAND":
                pins.append(("VDD",snap(ppitch),p_tip))
            else:
                pins.append(("VDD",up(count*ppitch+access),snap(p_row+d.contact_offset_y)))
            stage_rbottom = rbottom
            if d.family == "nmos" and d.native_style == "stacked":
                anchor = up(count*npitch)
                stage_rbottom = up(anchor+d.contact_size/2+gap+landing/2)
                out_x = up(n_half+gap+wire/2)
                left = down(min(n_gate,n_tip if stage.operation == "NOR" else n_gate)-wire/2)
                right = up(max(d.resistor_leg_height+d.resistor_width/2,out_x+wire/2))
                lower = down(anchor-up(count*npitch+access)-wire/2)
                upper = up(stage_rbottom+rspan+gap+landing+step+wire/2)
                pins = [(net,n_gate,anchor-snap((j+.5)*npitch)) for j,net in enumerate(stage.inputs)]
                pins.append((stage.output,out_x,anchor))
                pins.append(("VSS",n_tip if stage.operation == "NOR" else snap(d.contact_offset_y),
                             anchor-snap(npitch) if stage.operation == "NOR" else anchor-up(count*npitch+access)))
                pins.append(("VDD",0.,up(stage_rbottom+rspan+gap+landing+step)))
            load = None
            if diode_load:
                from utils.nmos_load import load_dimensions
                load = load_dimensions(stage,d.channel_width,d.channel_length,d.load_ratio,
                                       d.load_width_ratio,dbu)
                # Vertical active load shares the output electrode of a
                # stacked pull-down. Planar pull-downs use a short access neck.
                stacked = d.native_style == "stacked"
                source_y = up(count*npitch) if stacked else up(n_half+gap+d.contact_size/2)
                if stacked and load["width"] > d.channel_width:
                    source_y += up(d.contact_size+gap)
                drain_y = source_y+d.contact_size+load["length"]
                contact_half = load["width"]/2+d.contact_overhang
                overlap = min(d.contact_size/2,max(d.enclosure,d.via_size))
                # Extend G straight into D. Even after the requested overlay
                # error, the entire opening stays beyond the N-film edge.
                opening_y = math.ceil((drain_y-d.contact_size/2+overlap+d.load_overlay_margin+
                                       d.via_size/2+dbu)/dbu-1e-9)*dbu
                robust_landing = d.via_size+2*(d.enclosure+d.load_overlay_margin)
                drain_half = max(contact_half,robust_landing/2)
                drain_top = max(drain_y+d.contact_size/2,opening_y+robust_landing/2)
                side_escape = up(drain_half+gap+wire/2)
                vdd_y = up(max(drain_y+d.contact_size/2+gap+wire/2,drain_top+wire/2))
                load.update(source_y=source_y,drain_y=drain_y,opening_y=opening_y,
                            robust_landing=robust_landing,overlay_margin=d.load_overlay_margin,
                            drain_half=drain_half,drain_top=drain_top,side_escape=side_escape,
                            gate_y=(source_y+drain_y)/2,vdd_y=vdd_y)
                d.load_sizing[stage.name] = dict(load)
                right = up(max((out_x if stacked else count*npitch+access)+wire/2,
                               drain_half,side_escape+wire/2))
                left = down(min(left,-drain_half,-side_escape-wire/2))
                upper = up(vdd_y+wire/2)
                pins = [p for p in pins if p[0] != "VDD"]+[("VDD",0.,vdd_y)]
            profiles.append(dict(bounds=(left,lower,right,upper),pins=pins,rbottom=stage_rbottom,load=load))
        from utils.mos_placement import place_logic
        variant = attempt%8
        turn = (0,90,180,270)[variant-4] if variant >= 4 and d.unit_rotation == -1 else d.unit_rotation
        if d.unit_rotation == -1 and d._placement_hint is not None and not d._freeze_placement:
            turn = -1
        placement,packed_w,packed_h = place_logic(d.circuit,profiles,columns,lane,margin_x,margin_y,step,turn,
                                                  preserve_order=variant >= 4 or
                                                  (bool(dependency_groups(d.circuit)[0]) and variant in (1,3)),
                                                  seed=(0,180,270,90)[variant%4],initial=d._placement_hint,
                                                  net_weights=d._net_weights,
                                                  freeze=d._freeze_placement or (variant >= 4 and d._placement_hint is None))
        d.placement_recipe = [[placement[i][0],placement[i][2],placement[i][3],placement[i][4],placement[i][5]]
                              for i in range(len(profiles))]
        minimum_w = packed_w+2*margin_x
        minimum_h = packed_h+2*margin_y
        region_w, region_h = d.core_width or up(minimum_w), d.core_height or up(minimum_h)
        if region_w < minimum_w-dbu or region_h < minimum_h-dbu:
            raise ValueError("Core region too small; minimum {:.3f} x {:.3f} um".format(minimum_w, minimum_h))
        x0,y0 = -margin_x,-margin_y
        d.core_bounds = (x0, y0, x0+region_w, y0+region_h)
        x0, y0, x1, y1 = d.core_bounds
        signature = (d.native_style,d.core_bounds,tuple(sorted(placement.items())))
        if signature in d._seen_placements:
            return False
        d._seen_placements.add(signature)
        d.stage_orientations = []
        d.stage_mirrors = []
        d.stage_columns = []
        d.stage_bounds = []

        for index, stage in enumerate(d.circuit.stages):
            angle,(dx,dy),col,row,_,_ = placement[index]
            dx += down((region_w-minimum_w)*col/max(1,columns-1))
            dy += down((region_h-minimum_h)*row/max(1,rows-1))
            active_transform = (angle,dx,dy)
            ox,oy = 0.,0.
            rbottom = profiles[index]["rbottom"]
            fet_anchor = up(len(stage.inputs)*npitch) if d.family == "nmos" and d.native_style == "stacked" else None
            d.stage_centers.append(point(0.,0.))
            d.stage_orientations.append(angle%360)
            d.stage_mirrors.append(angle >= 360)
            d.stage_columns.append(col)
            fixed_start = len(fixed)
            terminal_start = len(d.terminals)
            bstart,estart,gstart,rstart,restart,fstart,devstart = (len(blockers),len(d.electrode_bodies),len(d.gate_stems),
                len(d.resistor_centerlines),len(d.resistor_endpoints),len(d.fet_contacts),len(d.native_devices))
            for polarity in (("n",) if d.family == "nmos" else ("n", "p")):
                p = polarity == "p"
                length, width = (d.p_channel_length, d.p_channel_width) if p else (d.channel_length, d.channel_width)
                pitch = length+d.contact_size
                cy = oy+(p_row if p else 0.)
                supply = "VDD" if p else "VSS"
                series = stage.operation == ("NOR" if p else "NAND")
                prefix = stage.name+"_"+polarity.upper()
                if series:
                    nets = [stage.output]+[prefix+"_STACK"]*(len(stage.inputs)-1)+[supply]
                else:
                    nets = [stage.output, supply] if len(stage.inputs) == 1 else [stage.output, supply, stage.output]
                role, channel_role = ("p_contact", "p_channel") if p else ("contact", "channel")
                lower = cy+d.contact_offset_y-width/2-d.contact_overhang
                upper = cy+d.contact_offset_y+width/2+d.contact_overhang
                for j, net in enumerate(nets):
                    cx = ox+j*pitch
                    bounds = (cx-d.contact_size/2, lower, cx+d.contact_size/2, upper)
                    emit(role, bounds, net)
                    d.electrode_bodies.append(bounds)
                    d.contact_electrodes.append(dict(net=net,mask=d.layers[role],bounds=bounds_transform(bounds)))
                    contact_probe(net, cx, cy+d.contact_offset_y, d.layers[role])
                    if p:
                        blockers.append(("__p_contact__", 0, *bounds, gap))
                    blockers.append(("__electrode_body__", 1, *bounds, gap))
                    if net.endswith("_STACK"):
                        continue
                    contact_y = cy+d.contact_offset_y
                    if fet_anchor is not None and net == stage.output:
                        tip_x = snap(cx)
                        tip_y = up(n_half+gap+wire/2)
                        access_points = [(cx,contact_y),(cx,tip_y),(tip_x,tip_y)]
                    elif j in (0,len(nets)-1):
                        tip_x = ox-access if j == 0 else up(cx+access)
                        tip_y = snap(contact_y)
                        access_points = [(cx,contact_y),(tip_x,contact_y),(tip_x,tip_y)]
                    else:
                        tip_y = oy+(p_tip if p else n_tip)
                        tip_x = cx
                        access_points = [(cx,contact_y),(cx,tip_y),(tip_x,tip_y)]
                    stroke(role, access_points, wire, net)
                    if p:
                        # Only the terminal's actual opening can join this P
                        # metal to the global gate plane; no 15/16 overlap.
                        for (ax,ay),(bx,by) in zip(access_points,access_points[1:]):
                            blockers.append(("__p_stub__",0,min(ax,bx)-wire/2,min(ay,by)-wire/2,
                                             max(ax,bx)+wire/2,max(ay,by)+wire/2,gap))
                        if j == 0:
                            blockers.append(("__p_stub__",1,tip_x+landing/2+gap,contact_y-wire/2,
                                             cx,contact_y+wire/2,0.))
                        elif j == len(nets)-1:
                            blockers.append(("__p_stub__",1,cx,contact_y-wire/2,
                                             tip_x-landing/2-gap,contact_y+wire/2,0.))
                        else:
                            blockers.append(("__p_stub__",1,cx-wire/2,upper,
                                             cx+wire/2,tip_y-landing/2-gap,0.))
                        square("gate", tip_x, tip_y, landing, net,via_landing=True)
                        square("via12", tip_x, tip_y, d.via_size,net,contact_mask=16)
                        if net != stage.output:
                            pin(net,tip_x,tip_y,1)
                    else:
                        if d.family != "cmos" or net != stage.output or j == 0:
                            pin(net,tip_x,tip_y,0)
                        d.fet_contacts.append((net, cx, cy+d.contact_offset_y))
                for j, gate in enumerate(stage.inputs):
                    cx = ox+(j+.5)*pitch
                    overlap = min(d.contact_size/2, max(d.enclosure, d.via_size))
                    channel_bounds = (cx-length/2-overlap, cy-width/2,
                                      cx+length/2+overlap, cy+width/2)
                    emit(channel_role, channel_bounds)
                    blockers.append(("__channel__", 0, cx-length/2, cy-width/2,
                                     cx+length/2, cy+width/2, 0.))
                    blockers.append(("__channel__", 1, cx-length/2, cy-width/2,
                                     cx+length/2, cy+width/2, 0.))
                    gate_bounds = (cx-length/2,cy-width/2-d.enclosure,cx+length/2,cy+width/2+d.enclosure)
                    emit("gate",gate_bounds,gate)
                    d.designed_gate_region.insert(rectangle(bounds_transform(gate_bounds)))
                    if d.family == "cmos" and shared_gate:
                        points = []
                        if not p:
                            start = cy+width/2+d.enclosure+wire/2
                            finish = oy+p_row-d.p_channel_width/2-d.enclosure-wire/2
                            stroke("gate",[(cx,start),(cx,finish)],wire,gate)
                            tip_x,tip_y = snap(cx),oy+middle_gate
                            points = [(cx,start),(cx,tip_y),(tip_x,tip_y)]
                    elif d.family == "cmos":
                        tip_x = snap(cx)
                        tip_y = oy+(p_gate if p else middle_gate-step)
                        start = cy-width/2-d.enclosure-wire/2 if p else cy+width/2+d.enclosure+wire/2
                        points = [(cx,start),(cx,tip_y),(tip_x,tip_y)]
                    else:
                        tip_x,tip_y = snap(cx),oy+n_gate
                        points = [(cx,cy-width/2-d.enclosure-wire/2),(cx,tip_y),(tip_x,tip_y)]
                    if points:
                        stroke("gate", points, wire, gate)
                        pin(gate, tip_x, tip_y, 1)
                    contact_probe(gate, cx, cy, 11)
                    if points:
                        d.gate_stems.append(dict(stage=stage.name, net=gate, center_x=cx,
                                                 points=points, width=wire))
                    d.native_devices.append(dict(name=prefix+str(j), polarity=polarity,
                                                  role="driver",width=width,length=length,
                                                  gate=gate, channel=channel_bounds,
                                                  gate_center=(cx,cy),contacts=((cx-pitch/2,cy+d.contact_offset_y),
                                                                                 (cx+pitch/2,cy+d.contact_offset_y))))
            # FETs may turn independently of the load. This keeps the nMOS
            # pull-down below the load, with its gate on the input side.
            for i in range(bstart,len(blockers)):
                owner,plane,a,b,c,e,clearance = blockers[i]
                blockers[i] = (owner,plane,*bounds_transform((a,b,c,e)),clearance)
            fet_block_end = len(blockers)
            for i in range(estart,len(d.electrode_bodies)):
                d.electrode_bodies[i] = bounds_transform(d.electrode_bodies[i])
            for i in range(gstart,len(d.gate_stems)):
                stem = d.gate_stems[i]
                stem["points"] = [point(*p) for p in stem["points"]]
                stem["rotation"] = (angle+(270 if fet_anchor is not None else 0))%360
                stem["center_x"] = stem["points"][0][0]
            for i in range(fstart,len(d.fet_contacts)):
                net,x,y = d.fet_contacts[i]
                d.fet_contacts[i] = (net,*point(x,y))
            for i in range(devstart,len(d.native_devices)):
                dev = d.native_devices[i]
                dev["channel"] = bounds_transform(dev["channel"])
                dev["gate_center"] = point(*dev["gate_center"])
                dev["contacts"] = tuple(point(*p) for p in dev["contacts"])
            native_anchor = fet_anchor
            fet_anchor = None
            if d.family == "cmos":
                # Join the complementary drain networks locally. The global
                # router sees one driven output, rather than rebuilding the
                # same P/N drain connection around every neighbouring stage.
                lx = -access
                ny,py = snap(d.contact_offset_y),snap(p_row+d.contact_offset_y)
                stroke("gate",[(lx,ny),(lx,py)],wire,stage.output)
                square("gate",lx,ny,landing,stage.output,via_landing=True)
                square("via12",lx,ny,d.via_size,stage.output)
                if stage.operation == "NAND":
                    rx = up(len(stage.inputs)*ppitch+access)
                    stroke("gate",[(lx,py),(lx,p_output_track),(rx,p_output_track),(rx,py)],wire,stage.output)
                if stage.operation == "NOR":
                    rx = up(len(stage.inputs)*npitch+access)
                    out_y = down(-n_half-gap-wire/2)
                    stroke("gate",[(lx,ny),(lx,out_y),(rx,out_y),(rx,ny)],wire,stage.output)
                    square("gate",rx,ny,landing,stage.output,via_landing=True)
                    square("via12",rx,ny,d.via_size,stage.output)
            if diode_load:
                load = profiles[index]["load"]
                width,length = load["width"],load["length"]
                sy,dy_load,gy = load["source_y"],load["drain_y"],load["gate_y"]
                opening_y,load_landing = load["opening_y"],load["robust_landing"]
                # Source = stage output; drain and gate = VDD, physically
                # joined through one external dielectric opening per load.
                for net,cy in ((stage.output,sy),("VDD",dy_load)):
                    bounds = (-width/2-d.contact_overhang,cy-d.contact_size/2,
                              width/2+d.contact_overhang,cy+d.contact_size/2)
                    if net == "VDD":
                        bounds = (-load["drain_half"],cy-d.contact_size/2,load["drain_half"],load["drain_top"])
                    emit("contact",bounds,net)
                    d.electrode_bodies.append(bounds_transform(bounds))
                    d.contact_electrodes.append(dict(net=net,mask=15,bounds=bounds_transform(bounds)))
                    blockers.append(("__electrode_body__",1,*bounds,gap))
                    contact_probe(net,0.,cy,15)
                    d.fet_contacts.append((net,*point(0.,cy)))
                source = (d.contact_offset_y,native_anchor) if native_anchor is not None else (0.,d.contact_offset_y)
                stroke("contact",[source,(0.,source[1]),(0.,sy)],wire,stage.output)
                overlap = min(d.contact_size/2,max(d.enclosure,d.via_size))
                channel = (-width/2,sy+d.contact_size/2-overlap,
                           width/2,dy_load-d.contact_size/2+overlap)
                emit("channel",channel)
                active = (-width/2,sy+d.contact_size/2,width/2,dy_load-d.contact_size/2)
                for plane in (0,1):blockers.append(("__channel__",plane,*active,0.))
                gate_bounds = (-width/2-d.enclosure,active[1],width/2+d.enclosure,active[3])
                emit("gate",gate_bounds,"VDD")
                gate_half = max(width/2+d.enclosure,load_landing/2)
                extension = (-gate_half,active[3],gate_half,opening_y+load_landing/2)
                pad_bounds = (-load_landing/2,opening_y-load_landing/2,
                              load_landing/2,opening_y+load_landing/2)
                intended = pya.Region()
                for bounds in (gate_bounds,extension,pad_bounds):
                    intended.insert(rectangle(bounds_transform(bounds)))
                # The contacted drain film may be covered by this extension;
                # the uncontacted, effective W/L stays exactly as specified.
                d.designed_gate_region += intended & pya.Region(rectangle(bounds_transform(channel)))
                emit("gate",extension,"VDD")
                square("gate",0.,opening_y,load_landing,"VDD",via_landing=True)
                square("via12",0.,opening_y,d.via_size,"VDD")
                d.load_openings.append(dict(stage=stage.name,center=point(0.,opening_y),
                                            overlay_margin=d.load_overlay_margin))
                if angle%360 in (90,270):
                    # A quarter-turned unit exits D toward world VCC rather
                    # than taking a tight corner alongside the drain body.
                    sx = (1 if angle%360 == 90 else -1)*(-1 if angle >= 360 else 1)
                    access_y = (dy_load-d.contact_size/2+load["drain_top"])/2
                    tip = (sx*load["side_escape"],access_y)
                    stroke("contact",[(0.,dy_load),(0.,access_y),tip],wire,"VDD")
                    supply_node = pin("VDD",*tip,0)
                else:
                    stroke("contact",[(0.,dy_load),(0.,load["vdd_y"])],wire,"VDD")
                    supply_node = pin("VDD",0.,load["vdd_y"],0)
                # Alternative drain-metal exits are already connected by D.
                # The gate keeps its direct axial tie; no side gate lead or
                # external gate-drain opening is added for supply routing.
                supply_group = {supply_node}
                side = load["side_escape"]
                access_y = (dy_load-d.contact_size/2+load["drain_top"])/2
                for sx in (-1,1):
                    tip = sx*side,access_y
                    stroke("contact",[(0.,dy_load),(0.,access_y),tip],wire,"VDD")
                    supply_group.add(pin("VDD",*tip,0))
                d.native_net_groups.setdefault("VDD",[]).append(supply_group)
                contact_probe("VDD",0.,gy,11)
                d.native_devices.append(dict(name=stage.name+"_LOAD",polarity="n",role="load",
                    width=width,length=length,gate="VDD",channel=bounds_transform(channel),
                    gate_center=point(0.,gy),contacts=(point(0.,dy_load),point(0.,sy))))
            elif d.family == "nmos":
                points = [(ox, oy+rbottom)]
                for j in range(2*d.resistor_folds):
                    rx, ry = ox+j*rstep, oy+rbottom+(d.resistor_leg_height if j % 2 == 0 else 0.)
                    points.append((rx, ry))
                    if j+1 < 2*d.resistor_folds:
                        points.append((rx+rstep, ry))
                if native_anchor is not None:
                    points = [(y-rbottom,x+rbottom) for x,y in points]
                # DPath, rather than square caps, preserves the specified load
                # centerline length and avoids widening every meander corner.
                load = pya.DPath([pya.DPoint(*p) for p in points], d.resistor_width).polygon().to_itype(dbu)
                load.transform(pya.ICplxTrans(1.,(angle%360+(180 if angle >= 360 else 0))%360,
                                             angle >= 360,round(dx/dbu),round(dy/dbu)))
                d.preview_regions["resistor"].insert(load)
                cell.shapes(layout.layer(d.layers["resistor"], 0)).insert(load)
                d.resistor_centerlines.append(points)
                endpoints = ((stage.output,0.,rbottom),("VDD",0.,rbottom+rspan)) if native_anchor is not None else (
                             (stage.output,ox,oy+rbottom),("VDD",ox+rspan,oy+rbottom))
                for net,rx,ry in endpoints:
                    square("contact",rx,ry,landing,net)
                    contact_probe(net,rx,ry,15)
                    d.resistor_endpoints.append((net,rx,ry))
                if native_anchor is not None:
                    stroke("contact",[(0.,native_anchor),(0.,rbottom)],wire,stage.output)
                    vdd_y = up(rbottom+rspan+gap+landing+step)
                    stroke("contact",[(0.,rbottom+rspan),(0.,vdd_y)],wire,"VDD")
                    pin("VDD",0.,vdd_y,0)
                    load_bounds = (-d.resistor_width/2,rbottom-d.resistor_width/2,
                                   d.resistor_leg_height+d.resistor_width/2,rbottom+rspan+d.resistor_width/2)
                else:
                    stroke("contact",[(ox,oy+d.contact_offset_y),(ox,oy+rbottom)],wire,stage.output)
                    vdd_x = up(ox+rspan+gap+landing+step)
                    stroke("contact",[(ox+rspan,oy+rbottom),(vdd_x,oy+rbottom)],wire,"VDD")
                    pin("VDD",vdd_x,oy+rbottom,0)
                    load_bounds = (ox-d.resistor_width/2,oy+rbottom-d.resistor_width/2,
                                   ox+rspan+d.resistor_width/2,oy+rbottom+d.resistor_leg_height+d.resistor_width/2)
                for plane in (0,1):
                    blockers.append(("__resistor__",plane,*load_bounds,gap))
            for i in range(fet_block_end,len(blockers)):
                owner,plane,a,b,c,e,clearance = blockers[i]
                blockers[i] = (owner,plane,*bounds_transform((a,b,c,e)),clearance)
            for i in range(rstart,len(d.resistor_centerlines)):
                d.resistor_centerlines[i] = [point(*p) for p in d.resistor_centerlines[i]]
            for i in range(restart,len(d.resistor_endpoints)):
                net,x,y = d.resistor_endpoints[i]
                d.resistor_endpoints[i] = (net,*point(x,y))
            label_bounds = bounds_transform(profiles[index]["bounds"])
            d.stage_bounds.append(label_bounds)
            if d.family == "cmos" or stage.operation != "NOR":
                d.stage_output_rectangles[stage.output] = [item for item in fixed[fixed_start:] if item[0] == stage.output]
            active_transform = None
            d.stage_label_requests.append((stage.name,label_bounds))
            d.stage_power_terminals.extend((col,net,x,y) for net,x,y,plane in d.terminals[terminal_start:]
                                           if net in ("VDD","VSS") and plane == 0)

        d.native_fixed = tuple(fixed)
        d.native_regions = {role: region.dup() for role, region in d.preview_regions.items()}
        if placement_only:
            return True
        for (index,mask),film in d.stage_film_regions.items():
            keepout = film.sized(round(gap/dbu)-1)
            for (other,other_mask),other_film in d.stage_film_regions.items():
                if other < index and mask == other_mask and not (keepout&other_film).is_empty():
                    raise ValueError("No local route: semiconductor spacing between stages")
            for other,contact in d.stage_contact_regions.items():
                if other != index and not (keepout&contact).is_empty():
                    raise ValueError("No local route: foreign contact over a semiconductor device")
        self._validate_geometry(layout,cell)
        for mask in ((11,15,16) if d.family == "cmos" else (11,15)):
            native_nets = [(net,region) for (net,layer),region in d.conductors_by_net.items() if layer == mask]
            for i,(net,region) in enumerate(native_nets):
                for other,other_region in native_nets[:i]:
                    if not (region&other_region).is_empty():
                        raise ValueError("No local route: native "+net+" touches "+other)
        thickness = d.pad_size
        left, right = x0-d.pad_gap-thickness, x1+d.pad_gap+thickness
        bottom, top = y0-d.pad_gap-d.pad_height, y1+d.pad_gap+d.pad_height
        pad_rectangles = {}
        for nets, side in ((d.circuit.inputs, "left"), (d.circuit.outputs, "right")):
            slot_h = (y1-y0-(len(nets)-1)*d.pad_gap)/len(nets)
            side_h = d.side_pad_height or slot_h
            if side_h > slot_h or side_h < landing:
                raise ValueError("Side pad height does not fit the core and port count")
            for i, net in enumerate(nets):
                center = y1-slot_h/2-i*(slot_h+d.pad_gap)
                bounds = ((left, center-side_h/2, x0-d.pad_gap, center+side_h/2) if side == "left"
                          else (x1+d.pad_gap, center-side_h/2, right, center+side_h/2))
                pad_rectangles[net] = bounds
        pad_rectangles.update(VDD=(left, y1+d.pad_gap, right, top),
                              VSS=(left, bottom, right, y0-d.pad_gap))
        router = LogicRouter(step, wire, gap,
                             (math.floor(left/step)-1, math.floor(bottom/step)-1,
                              math.ceil(right/step)+1, math.ceil(top/step)+1))
        router.VIA_COST,router.BEND_COST = 32.,4.
        router.PARALLEL_COST,router.WRONG_WAY_COST,router.CROSSING_COST = 20.,1.,12.
        router.core_rectangle = d.core_bounds
        router.external_nodes, router.preconnected_roots = {}, {}
        pad_roots = {}
        d.power_taps = {"VDD": [], "VSS": []}
        d.power_tap_contacts = {"VDD": [], "VSS": []}
        direct_roots = {}
        for net, bounds in pad_rectangles.items():
            a,b,c,e = bounds
            px, py = (a+c)/2, snap((b+e)/2)
            if not d.show_pads:
                a,b,c,e = px-landing/2,py-landing/2,px+landing/2,py+landing/2
            emit("contact", (a,b,c,e), net)
            d.pad_bounds[net] = (a,b,c,e)
            if d.show_pads:
                emit("pads", (a,b,c,e))
            d.pin_positions[net] = (px, py)
            contact_probe(net, px, py, 15)
            label = port_label(d.kind, net)
            size = d.pad_label_size or max(d.label_size, min(thickness/5, d.pad_height/2))
            text(label, (a+c)/2-size*len(label)*.3, (b+e)/2-size*.35, size)
            flexible = d.show_pads and (net not in ("VDD","VSS") or d.power_tap_count == 0)
            if flexible:
                if net in d.circuit.inputs:
                    corridor = (a+wire/2,b+wire/2,x0+wire/2,e-wire/2)
                elif net in d.circuit.outputs:
                    corridor = (x1-wire/2,b+wire/2,c-wire/2,e-wire/2)
                elif net == "VDD":
                    corridor = (x0+wire/2,y1-wire/2,x1-wire/2,e-wire/2)
                else:
                    corridor = (x0+wire/2,b+wire/2,x1-wire/2,y0+wire/2)
                ca,cb,cc,ce = corridor
                router.external_nodes[net] = {(0,gx,gy) for gx in range(math.ceil(ca/step),math.floor(cc/step)+1)
                                             for gy in range(math.ceil(cb/step),math.floor(ce/step)+1)}
                pad_roots[net] = {(0,gx,gy) for gx in range(math.ceil((a+wire/2)/step),math.floor((c-wire/2)/step)+1)
                                 for gy in range(math.ceil((b+wire/2)/step),math.floor((e-wire/2)/step)+1)}
                pin(net,snap(px),py,0)
            elif net in ("VDD", "VSS"):
                count = d.power_tap_count or columns
                if count > max(1, math.floor((x1-x0)/step)-1):
                    raise ValueError("Too many power taps for the core width")
                xs = ([snap(x0+(i+.5)*(x1-x0)/count) for i in range(count)] if count > 1 else [snap((x0+x1)/2)])
                py_feed = snap((b+e)/2)
                inner_y = down(y1-wire/2) if net == "VDD" else up(y0+wire/2)
                for fx in xs:
                    stroke("contact", [(fx,py_feed), (fx,inner_y)], wire, net)
                    pin(net, fx, inner_y, 0)
                    d.power_taps[net].append((fx,py_feed))
                if not d.show_pads:
                    stroke("contact", [(min(xs+[px]),py_feed), (max(xs+[px]),py_feed)], wire, net)
            else:
                inner_x = up(x0+wire/2) if net in d.circuit.inputs else down(x1-wire/2)
                stroke("contact", [(px,py), (inner_x,py)], wire, net)
                pin(net, inner_x, py, 0)

        if d.show_pads and d.power_tap_count == 0 and variant%2 == 0:
            # Directly connect the outermost reachable supply terminal in each
            # column. These are real power trees, not decorative pad spokes.
            material = d.preview_regions["channel"]+d.preview_regions["resistor"]+d.preview_regions.get("p_channel",pya.Region())
            material = material.sized(round(gap/dbu)-1)
            for net in ("VDD","VSS"):
                other_contact = pya.Region()
                for (owner,mask),region in d.conductors_by_net.items():
                    if mask == 15 and owner != net:
                        other_contact += region
                other_contact = other_contact.sized(round(gap/dbu)-1)
                for col in sorted({col for col,owner,x,y in d.stage_power_terminals if owner == net}):
                    points = [(x,y) for c,owner,x,y in d.stage_power_terminals if c == col and owner == net]
                    px,py = (max(points,key=lambda p:p[1]) if net == "VDD" else min(points,key=lambda p:p[1]))
                    a,b,c,e = d.pad_bounds[net]
                    target_y = snap((b+e)/2)
                    bounds = (px-wire/2,min(py,target_y)-wire/2,px+wire/2,max(py,target_y)+wire/2)
                    proposed = pya.Region(rectangle(bounds))
                    if not (proposed&other_contact).is_empty() or not (proposed&material).is_empty():
                        continue
                    stroke("contact",[(px,py),(px,target_y)],wire,net)
                    roots = direct_roots.setdefault(net,set())
                    roots.update((0,round(px/step),gy) for gy in range(math.ceil(min(py,target_y)/step),math.floor(max(py,target_y)/step)+1))
                    d.power_taps[net].append((px,target_y))

        # Reserve the complete emitted footprint, including off-grid device
        # access. Native device gaps have their own geometry; all new tracks
        # must satisfy Wire Gap against both fixed conductors and keepouts.
        for owner, plane, a,b,c,e,clearance in fixed+blockers:
            router.fixed_rectangles[plane].append((owner,a,b,c,e,clearance))
            if not owner.startswith("__"):
                router.add_parallel_rectangle(plane,a,b,c,e)
            margin = clearance+wire/2-1e-7
            for gx in range(math.ceil((a-margin)/step), math.floor((c+margin)/step)+1):
                for gy in range(math.ceil((b-margin)/step), math.floor((e+margin)/step)+1):
                    node = (plane,gx,gy)
                    prior = router.occupied.get(node)
                    router.occupied[node] = owner if prior is None or prior == owner else "__blocked__"
        for net, nodes in anchors.items():
            for node in nodes:
                if router.occupied.get(node,net) != net:
                    raise ValueError("No local route: terminal blocked for {} at {}".format(net,node))
        # Same-net electrode edges are not routing corridors. Only the small
        # designed neck may touch the body; otherwise a return track can make
        # a sub-spacing notch that occupancy alone does not detect.
        body = pya.Region()
        router.contact_body_bounds = []
        for a,b,c,e in d.electrode_bodies:
            body.insert(rectangle((a,b,c,e)))
            router.contact_body_bounds.append((a-gap,b-gap,c+gap,e+gap))
        router.contact_body_keepout = body.sized(round(gap/dbu)-1)
        router.fixed_contact_access = {net:region.merged() for net,region in d.native_contact_access.items()}
        router.dbu = dbu
        for net,nodes in pad_roots.items():
            router.preconnected_roots[net] = {node for node in nodes|direct_roots.get(net,set()) if router.occupied.get(node) == net}
        router.preconnected_groups = d.native_net_groups
        # These roots are genuinely joined by the local drain bridges and
        # openings. Input gates bearing the same net name are not included.
        for net,rectangles in d.stage_output_rectangles.items():
            if net in pad_roots:
                continue
            roots = set()
            for _,plane,a,b,c,e,_ in rectangles:
                for gx in range(math.ceil(a/step),math.floor(c/step)+1):
                    for gy in range(math.ceil(b/step),math.floor(e/step)+1):
                        node = (plane,gx,gy)
                        if router.occupied.get(node) == net:
                            roots.add(node)
            if roots:
                router.preconnected_roots[net] = roots
        paths = (router.route(anchors) if d._routing_refine else
                 router.route(anchors,variants=(4,0,5),adaptive_attempts=4,affected_limit=2))
        d.route_paths = paths
        d.routing_stats = routing_metrics(paths, step)
        d.route_length = d.routing_stats["length_um"]
        d.route_vias, d.gate_route_segments, d.contact_route_segments = {}, {}, {}
        for net, path in paths:
            for a,b in zip(path,path[1:]):
                if a[0] != b[0]:
                    x,y = a[1]*step,a[2]*step
                    square("metal1", x,y,landing, net,via_landing=True)
                    square("metal2", x,y,landing, net,via_landing=True)
                    square("via12", x,y,d.via_size,net)
                    d.route_vias.setdefault(net,set()).add((x,y))
            for a,b in straight_runs(path):
                plane, ax, ay = a
                _, bx, by = b
                points = [(ax*step,ay*step),(bx*step,by*step)]
                stroke("metal1" if plane == 0 else "metal2", points, wire, net)
                (d.contact_route_segments if plane == 0 else d.gate_route_segments).setdefault(net,[]).append(tuple(points))
        if d.show_pads and d.power_tap_count == 0:
            for net in ("VDD","VSS"):
                boundary = d.pad_bounds[net][1 if net == "VDD" else 3]
                contacts = {(x,boundary) for x,y in d.power_taps[net]}
                for a,b in d.contact_route_segments.get(net,[]):
                    if a[0] == b[0] and min(a[1],b[1])-wire/2 <= boundary <= max(a[1],b[1])+wire/2:
                        contacts.add((a[0],boundary))
                d.power_taps[net] = sorted(contacts)
        from utils.mos_route_refinement import refine_routes
        refine_routes(d,layout,cell)
        self._compact_frame(layout,cell,text)
        refine_routes(d,layout,cell,final_pass=True)
        self._compact_frame(layout,cell,text)
        from utils.mos_pad_frame import pad_access_errors
        d.pad_access_violations = pad_access_errors(d,dbu)
        if d.show_pads and d.uniform_pad_frame and d.pad_access_violations:
            raise ValueError("No local route: conductor outside its pad access corridor: "+str(d.pad_access_violations[0]))
        self._label_stages(layout,text)
        x0,y0,x1,y1 = d.core_bounds
        if d.show_core_outline:
            bw = max(2*dbu, .15)
            for bounds in ((x0,y0,x1,y0+bw),(x0,y1-bw,x1,y1),
                           (x0,y0,x0+bw,y1),(x1-bw,y0,x1,y1)):
                emit("structure_region", bounds)
        for layer_id in set(d.layers.values()):
            layer = layout.layer(layer_id,0)
            region = pya.Region(cell.shapes(layer)).merged()
            cell.shapes(layer).clear()
            cell.shapes(layer).insert(region)
        self._validate_geometry(layout,cell)
        d.unit_clearance = d.spacing if d.stage_gap_auto else d.stage_gap
        cell.transform(pya.ICplxTrans(1., d.rotation, False, round(d.x/dbu), round(d.y/dbu)))
        return True

    def _label_stages(self,layout,text):
        """Put optional unit IDs in real free space, without enlarging cells."""
        if not self.show_labels:
            return
        d,dbu = self,layout.dbu
        occupied = pya.Region()
        for role in ("channel","p_channel","resistor","contact","p_contact","gate","metal1","metal2","via12"):
            occupied += d.preview_regions.get(role,pya.Region())
        occupied = occupied.merged().sized(round(min(1.,d.spacing/2)/dbu))
        cx0,cy0,cx1,cy1 = d.core_bounds
        step = max(d.label_size,2.)
        for value,(x0,y0,x1,y1) in d.stage_label_requests:
            glyph = pya.TextGenerator.default_generator().text(value,dbu,d.label_size).bbox()
            width,height = glyph.width()*dbu,glyph.height()*dbu
            left,right = max(x0,cx0),min(x1-width,cx1-width)
            bottom,top = max(y0,cy0),min(y1-height,cy1-height)
            candidates = [(left+ix*step,bottom+iy*step)
                          for ix in range(max(0,int((right-left)/step)+1))
                          for iy in range(max(0,int((top-bottom)/step)+1))]
            candidates.sort(key=lambda p:abs(p[0]-left)+abs(p[1]-(bottom+top)/2))
            for x,y in candidates:
                bounds = pya.Region(pya.Box(round(x/dbu),round(y/dbu),round((x+width)/dbu),round((y+height)/dbu)))
                if (bounds&occupied).is_empty():
                    text(value,x-glyph.left*dbu,y-glyph.bottom*dbu,d.label_size)
                    occupied += bounds.sized(round(min(1.,d.spacing/2)/dbu))
                    break

    def _validate_geometry(self,layout,cell):
        d,dbu = self,layout.dbu
        for mask,roles in ((11,("gate",)),(15,("contact",)),(16,("p_contact",))):
            if mask == 16 and d.family != "cmos":
                continue
            native = pya.Region()
            for role in roles:
                native += d.native_regions.get(role,pya.Region())
            native_edges = native.merged().edges()
            metal = pya.Region(cell.shapes(layout.layer(mask,0))).merged()
            native_min_length = min(d.channel_length,d.p_channel_length) if d.family == "cmos" else d.channel_length
            if native_min_length >= d.spacing:
                if not metal.space_check(round(d.spacing/dbu)-1).is_empty():
                    raise ValueError("No local route: insufficient physical metal spacing on layer "+str(mask))
                continue
            for error in metal.space_check(round(d.spacing/dbu)-1).each():
                edges = pya.Edges()
                edges.insert(error.first)
                edges.insert(error.second)
                if (edges-native_edges).is_empty():
                    continue
                raise ValueError("No local route: insufficient final metal spacing on layer "+str(mask))
        gate = pya.Region(cell.shapes(layout.layer(11,0)))
        active = d.preview_regions["channel"]+d.preview_regions.get("p_channel",pya.Region())
        if not ((gate&active)-d.designed_gate_region).is_empty():
            raise ValueError("No local route: interconnect creates an unintended gate")
        if not (gate&d.preview_regions["resistor"]).is_empty():
            raise ValueError("No local route: gate routing crosses an ungated resistor")
        for opening in d.load_openings:
            x,y = opening["center"]
            half = d.via_size/2
            hole = pya.Region(pya.Box(*[round(v/dbu) for v in (x-half,y-half,x+half,y+half)]))
            if not (hole-pya.Region(cell.shapes(layout.layer(12,0)))).is_empty():
                raise ValueError("No local route: missing load drain opening")
            if not (hole.sized(math.ceil(opening["overlay_margin"]/dbu))&active).is_empty():
                raise ValueError("No local route: load opening violates channel overlay clearance")
            robust = hole.sized(math.ceil((opening["overlay_margin"]+d.enclosure)/dbu))
            for mask in (11,15):
                if not (robust-pya.Region(cell.shapes(layout.layer(mask,0)))).is_empty():
                    raise ValueError("No local route: load opening lacks overlay enclosure")
        allowed = pya.Region()
        half = (d.via_size+2*d.enclosure)/2
        for _,x,y in d.resistor_endpoints:
            allowed.insert(pya.Box(round((x-half)/dbu),round((y-half)/dbu),round((x+half)/dbu),round((y+half)/dbu)))
        if not ((pya.Region(cell.shapes(layout.layer(15,0)))&d.preview_regions["resistor"])-allowed).is_empty():
            raise ValueError("No local route: contact metal bypasses a load resistor")

    def _compact_frame(self,layout,cell,text):
        from utils.mos_pad_frame import compact_mos_pad_frame
        compact_mos_pad_frame(self,layout,cell)


class CMOSLogic(MOSLogic):
    def __init__(self, kind="inverter", **parameters):
        super().__init__(family="cmos", kind=kind, **parameters)
