# NanoDevice Toolkit Library

This is a standalone KLayout library for NanoDevice GUI tools and NanoDevice FET structures.

The GUI provides **18 editable logic functions**, nine each for **nMOS** and
**CMOS**: Inverter, AND/NAND, OR/NOR, XOR/XNOR, SR Latch, D Latch, D Flip-Flop,
JK Flip-Flop and T Flip-Flop. Paired gates expose both real output polarities.
Each has an independent Function entry and editable PCell, with a vector icon.
Stage placement packs actual device envelopes and optimizes terminal spans;
**Internal Device Rotation = Auto** can turn individual subunits by 90 degrees.
CMOS shares corresponding N/P gate leads and joins its drain networks locally,
reducing global routing detours. The outer pad orientation stays fixed.
All logic modules use **Regenerate**: selecting a tool, changing parameters or
toggling preview layers marks the preview pending; click the button to rebuild.
The previous layout stays visible during edits. Insert uses the current values.
Every module uses the same four-sided probing frame: **VCC above, GND below,
all inputs left, all outputs right**. An inverter has one input/output; paired
gates have A/B and Y/YB. JK has J/K/CLK on the left. The core boundary is hidden
by default. SR is active high, D latch transparent high, and flip-flops sample
on the rising edge. No asynchronous reset is included.
All outer pad edges align. A deterministic placement pass reduces signal spans;
internal routes stay inside the core and short contact-metal spokes reach pads.
The default DFF arrangement is **2 rows x 5 columns**, with related cells
paired vertically in signal-flow order. Other column counts remain editable.

| Column | Circuit section | Top cell | Bottom cell |
| --- | --- | --- | --- |
| 1 | Independent input inverters | ID: DB = NOT D | IC: CLKB = NOT CLK |
| 2 | Master input gates | MS: MSB = NAND(D, CLKB) | MR: MRB = NAND(DB, CLKB) |
| 3 | Master feedback latch | MQ: M = NAND(MSB, MB) | MB: MB = NAND(MRB, M) |
| 4 | Slave input gates | SS: SSB = NAND(M, CLK) | SR: SRB = NAND(MB, CLK) |
| 5 | Slave feedback latch / outputs | SQ: Q = NAND(SSB, QB) | SB: QB = NAND(SRB, Q) |

This groups feedback partners together and follows the schematic from left to
right; it is a routing heuristic, not a proof of a globally shortest layout.
The preview includes the same five-column function map below the layout.

Default geometry is channel **W = 10 um, L = 4 um**, with **2 um resistor
width and 2 um meander gap**. The compact GUI presets use 6 um contacts,
**Wire Gap = 2 um** is the minimum edge-to-edge routing clearance. It controls
both metal planes, track pitch and device access; native channel length and
resistor gap remain independent. The existing `spacing` config/PCell key is
retained for compatibility; Python callers may also pass `wire_gap`.
The compact DFF preset uses a 4 um horizontal core margin and 8 um vertical
margin. `Horizontal Core Margin = 0` uses the original Core Margin on both axes.
**Minimum Stage Gap = 0** now follows Wire Gap, removing the old fixed 12 um
unit clearance. The first column is sized for its two single-FET input cells,
instead of reserving a NAND-sized column. The default width is **238 um**
(previously 246 um), with unchanged channels and pads. Only the inter-row tracks
needed to complete routing without long stacked runs are added; that does not
inflate the outer margins. All GUI logic presets use a zero automatic stage gap.
**Uniform Pad Frame** is enabled by default: side-pad width and supply-bar
thickness share **Common Pad Thickness = 16 um**. Side-pad heights follow each
side's port count; every adjacent pad gap and the pad-to-core gap is **4 um**.
Disable the link to edit side-pad dimensions independently. The inverter fills
one side-pad row; other modules divide each side by its port count.
All dimensions remain editable after insertion.

These modules use the existing **LabPDK 11-19 group** only: N-type `13/0`,
N contact `15/0`, bottom gate `11/0`, and bottom-dielectric openings `12/0`.
CMOS adds P-type `14/0` and local P contacts `16/0`, joined to gate routing
through explicit external dielectric openings; N/P contact overlap is not a
connection. P and N dimensions are independently editable. CMOS has no load
resistors. Shared routing and outer pads remain on `15/0`,
following WriteReadArray. The second process group is not selectable for these modules.
Contact metal itself forms routing and pads. Optional `41/0` pad markers are
off by default; no separate pad mask is needed for electrical connectivity.
Both contact metal and the existing gate metal route in either direction.
DFF gate pins stay on the native gate layer; dielectric openings are inserted
only where a net actually changes between contact and gate metal. Direction-aware
path search penalizes bends and layer changes, emits continuous straight runs,
reserves centred gate stems with collinear grid escapes to avoid tiny jogs,
and avoids extending gates or adding gates over N-type material. DFF drain/source
access landings sit outside the contact-electrode bodies; gate routes and layer
changes keep clear of those bodies. Complete wire footprints are checked against
fixed geometry, including between grid nodes, using the requested edge spacing.
Resistor keepouts include that spacing, and routing stays inside the core by its
full width. Cell pitch includes room for the external access landings. Congestion
retries change route order while preserving the same clearance rules. Placement uses
actual terminal locations rather than only the centres of logic-stage tiles.
Parallel projected contact/gate overlap adds a length-dependent routing cost;
perpendicular crossings and local via landings remain available. Complete route
orders are compared, with additional attempts prioritizing affected signals.
Both total overlap and the longest continuous stacked run enter that comparison.
A final pass works in fabrication coordinates: it straightens all gate-access
and interconnect chains, moves shared junctions together with their branches,
and aligns vias with the meeting wires when this removes an offset. Candidates
must preserve connectivity, electrode/resistor keepouts, edge spacing and the
short-overlap budget. Device pins stay fixed. Emitted route statistics use the
final chains; the original grid-search statistics remain separately available.
Gate exits may join a long straight track at the native stem tip; only tiny
side steps are rejected. This lets a neighbouring clock track straighten too,
freeing the upper-right SSB entry from its old two-corner staircase. Via
landings remain centred on both incident metal tracks.
Contact routing and resistor-end grid escapes receive the same cleanup, and
unnecessary dangling grid tips are removed only when every pin remains connected.
The input-inverter supply feed accounts for its shorter source position rather
than inheriting the two-FET NAND access geometry.
Complete track/via groups on both metals are also moved off the routing lattice
when safe, making the clearance above a device row equal Wire Gap instead of
including grid-rounding slack. All native contact and pad polygons participate
in final gate-route keepout checks. Intended via landings remain on external
contact-metal stubs, outside the electrode bodies.
No new routing/resistor mask assignments are introduced. The load is an ungated
meander of the same N-type film, so its resistance depends on that film's sheet
resistance and contacts. The semantic preview uses one gold color for all
contacts, contact routing, power feeds and pads on `15/0`, with the same opacity.
Channel is blue; DFF gate-layer routes are purple and loads are cyan. The optional
core outline is off by default; single-stage loads remain green. Shared material masks retain LabPDK colors in
KLayout itself. See [the complete logic manual](manuals/mos_logic.html).

Adjust channel length/width, contact size/overhang/Y offset, pad width/height/gap,
load centreline length/width/folds/gap, stage spacing, wire width and rotation.
The modules show probing pads by default. DFF additionally exposes core
columns, core width/height (0 = automatic), minimum routing margin, side-pad
height (0 = automatic), pad label size and core-boundary visibility (off by default).
VCC and GND use one functional contact-metal feed per column by default: five
feeds per supply in the 2 x 5 layout. Top-row loads and bottom-row sources connect
directly in contact metal; remaining terminals route to the nearest shared supply
tree. `Power Taps per Supply = 0` selects one per column; explicit counts are editable.
The preview includes a color/layer legend and an optional DFF unit function map;
neither is exported as geometry.
Explicit
regions below the required minimum are rejected; automatic regions expand only
when routing requires additional spacing. After insertion select the instance and press `Q` to edit its PCell
parameters. Library names are `NMOSInverterPCell`, `NMOSNAND2PCell`, and
`NMOSDFlipFlopPCell` in `NanoDeviceToolkitLib`. Dimensions are in micrometres;
geometry follows the destination DBU. Transistor-level timing, noise margins,
process DRC and LVS still need process-specific validation. Default exports contain
only process masks `11/12/13/15`. Text and guides are preview-only unless the user
explicitly enables annotation export on `6/0`; optional `41/0` pad markers remain off.

The GUI includes a PDK-layered **Cross Bar Array** generator. It creates `N`
shared vertical top-gate columns (`18/0`) and `M` shared horizontal back-gate
rows (`11/0`). Their `N x M` intersections are the devices and require only
`N + M` external pads: one upper pad per column and one left pad per row. Bar
widths can be uniform or linearly graded, producing a two-dimensional width
sweep. Every crossing has back dielectric (`12/0`) and top dielectric (`17/0`)
with independent X/Y extensions beyond its actual overlap footprint. PDK
feature, line-spacing, pad-isolation, and dielectric-overlap checks are applied
before layout creation.

Cross-bar breakout geometry follows the same array conventions as the Sense /
Latch and Write / Read generators: square pads are duplicated onto the
conductor layer and the common pad layer (`41/0`), connections can use `line`
or `block` style, and pad size, overlap, row offset, and column offset are
independently adjustable. Horizontal-row pads can all be placed on either the
left or right, while vertical-column pads can all be placed on either the top
or bottom; every combination retains exactly `N + M` pads. Optional `R[i]` /
`C[i]` note labels and per-site grid outlines are also available. The mark is
placed in every blank interval bounded by four neighbouring crossings, giving
`(N - 1) x (M - 1)` marks rather than marks on devices. Cross, box-frame, diamond, circle,
triangle, L, and T mark types are supported. It defaults to `3/0` and has
independent size, line width, fine X/Y gap offset, and layer controls. A shared
interval-skip setting subsamples the gap grid in both directions: zero marks
every gap, one skips one gap after every mark, and so on.

![Cross bar array structure](../../../docs/assets/crossbar_structure_diagram.png)

The GUI includes a **Woodpile Cross Device** generator for one horizontal
back-gate bar crossing one vertical top-gate bar. Each bar connects through an
inner landing and trapezoidal fanout to its own outer probing pad. The two bars
are equal-width by default but can be sized independently. The material at the
crossing can be selected as n-type (`13/0`) or p-type (`14/0`); the back-gate
and top-gate structures use `11/0` and `18/0`, respectively. Both outer pads
default to square `80 x 80 um` pads without chamfered corners. Back-gate and
top-gate outer pads share synchronized length, width, chamfer type, and chamfer
size controls. Pad length is measured along each bar and pad width across it,
so rectangular pads rotate with their corresponding horizontal or vertical bar.

The GUI also includes a component-based **HEMT Device** generator. It supports
single-finger `S-G-D` and symmetric double-finger `S-G-D-G-S` layouts with
independent controls for gate length/width, source and drain access spacing,
ohmic dimensions, mesa margins, optional gate dielectric, and compact outer
gate/source/drain metal fields.

`Lsg` and `Lgd` may be zero. Independent Source-Gate and Gate-Drain overlap
parameters extend only the corresponding Gate edges while the Source and Drain
remain fixed. The resulting Gate length is `Lg + Osg + Ogd`; the signed edge
separations are `Lsg - Osg` and `Lgd - Ogd`, so zero spacing makes each
configured overlap equal its physical overlap directly.

For a single-finger device, gate pads are placed on both the left and right;
source and drain occupy the upper and lower fields. Their internal landing and
fanout are one complete trapezoid ending at a separate, solid rectangular outer
pad. Optional **Split Fine / Coarse EBL** mode moves core source/drain metal to
layer `26/0` and core gate metal to `28/0`; the large fanout and pads remain on
their corresponding `16/0` and `18/0` layers. In this mode only the fanout area
next to the inner contact is drawn as an open-ended fine-layer U: the inner
ohmic is the base and two adjustable-width sloped arms extend towards the
coarse fanout. `Fwid` is the shared line width for both Source and Drain inner
pad bases and all U arms. The double-finger centre Drain is a horizontal U that
opens towards its right-side coarse fanout; it is no longer a filled fine-layer
rectangle. U depth, line width, and fine/coarse overlap are independently
adjustable. The double-finger centre Drain and the gate transitions also
receive finite fine/coarse overlap. A
separate Gate Pad Retraction / Gap retracts only the right edge of the
left-side gate pad/manifold. The centre drain inner electrode and gate fingers
remain fixed.

HEMT alignment marks can be disabled, placed at the four device corners, or
placed at four corners plus the four side midpoints. Cross, box-frame, and
diamond marks are supported with adjustable size, line width, and independent
X/Y margins. Marks are written to the alignment-mark layer (`3/0`).

The **TLM** generator also supports optional split fine/coarse EBL exposure.
The channel-scale inner contacts and their fine leads are written to the
corresponding layer in the `21-29` stack (`15 -> 25`, `16 -> 26`), while the
square bridge pads immediately outside the channel, coarse fanout, and outer
probe pads remain on the original `11-19` metal layer. The bridge pads use an
adjustable, lithography-friendly edge gap and follow the selected two-row or
four-sided channel ring instead of following the widely distributed outer
pads. Each bridge contains an independently adjustable concentric fine-layer
square, and its fine route terminates at the square centre. Contact-to-bridge
connections use constant-width Manhattan routes with horizontal/vertical lane
assignment and overlap checks shared with the NanoRoute routing utilities.
Bridge-to-outer connections use a unified tangent construction: each square
bridge pad defines an inscribed circle, and the two ends of the probe pad's
inward edge connect to the corresponding envelope tangency points. The upper
and lower bridge rows support an adjustable outward V-step (`0,1,2,1,0` for
five pads), while the left/right outer pads align with the horizontal frame's
outer boundary. An optional negative bridge-centre mark reuses NanoMark's
diagonal-square, bonecross, split-bonecross (the EBL composite mark with a
checkerboard-like centre), or plain-cross geometry and is subtracted from the
coarse metal. For
larger electrode counts, both bridge and outer pads can switch automatically
from two rows to an isolated four-sided rectangular frame. The requested channel-to-bridge gap
is treated as a minimum and expands only when additional routing lanes are
required to avoid pad or route interference. All four spacing
distributions (`linear`, `log`, `exp`, and `inv`) work with centred or
left-to-right stepping in both lithography modes.

The active Mesa is centred on the requested device origin and sized from the
effective contact stack plus X/Y Mesa margins. Every gate finger extends past
both Mesa edges. `Gate Pad Edge = 0` tracks `Outer Metal Depth` automatically,
while a non-zero value overrides it. `Gate Control Margin` limits the effective
vertical contact edge so it remains narrower than the gate coverage.

`Mesa Width = 0` keeps the automatic contact-based Mesa width. A non-zero
value sets the centred Mesa width explicitly and may be smaller than `Gate
Width`, allowing the etched Mesa to define the effective channel width.
Changing `Mesa Width` does not pull the double-finger drain fanout into the
active core: the centre drain remains narrow until it clears the gate/Mesa
region. Upper and lower source structures remain mirror-symmetric about the
device centreline.

Included PCell:
- `NanoDeviceFETPCell`
- `MOSFETPCell`

The GUI keeps two separate MOSFET entries: `MOSFET` inserts the original
static component cell, while `MOSFET - PCell` inserts an editable PCell
instance with the same parameter form and preview.

Default layers:
- Channel: `14/0`
- Source/Drain: `16/0`
- Gate: `18/0`

Install:
1. Run `lymtoolkit\install_lymtoolkit.bat`
2. Restart KLayout
3. Open the `Libraries` panel
4. Use `NanoDeviceToolkitLib -> NanoDeviceFETPCell`
5. Or open the GUI tool from `Tools -> NanoDevice -> NanoDevice GUI`

GUI highlights:
- Extensible toolkit-style architecture
- Symbolic preview before insertion; expensive add-ons may opt into manual
  **Regenerate** mode with a compact Preparing/percentage/Ready indicator.
- Separate `Preview`, `Insert`, `Symbols`, and per-function `Manual` actions
- Illustrated, dependency-free local HTML manuals with parameter-to-geometry annotations
- Parameter symbols included for future schematic/annotation diagrams

Main adjustable parameters:
- Comb region size
- Finger width / spacing / count
- Channel length
- Top/bottom bus width
- Source and drain pad size / left-stacked placement
- Source and drain lead width
- Gate cover mode: `global` or `channel_only`
- Gate enclosure grow/shrink
- Gate pad size / position
- Gate lead width
