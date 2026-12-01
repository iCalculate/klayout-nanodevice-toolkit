# NanoMark Toolkit

Install:
1. Run `lymtoolkit\install_lymtoolkit.bat`
2. Restart KLayout
3. Open `Tools -> NanoMark -> NanoMark GUI`
4. Or click the `NanoMark` toolbar button

Included:
- `EBL Writefield Mark` GUI
- `General Mark Array` GUI
- `CV-MarkArray` GUI with built-in OpenCV-compatible ArUco 4x4 / 5x5 / 6x6 / Original marker generation
- CV arrays can read three ruler crosses, a ruler/GDS box, or multi-ruler vertices; O/A/B remain mark centres while the lattice fills an active area with configurable centre and X/Y size
- Fill Active Area numbers generated rows from Top Left by default (display 1,1), supports all four starting corners, and exports an exact ID-to-coordinate table; fixed counts remain available for legacy configs
- [CV recognition and three-point array manual (中文)](manuals/cv_mark_recognition.md), [offline HTML](manuals/cv_mark_recognition.html); open from the GUI's `CV Recognition Manual` button
- Standalone image detection example: repository `examples/detect_cv_marks.py` (OpenCV + NumPy; pairs column/row codes and recovers layout coordinates from exported JSON)
- `Nano Metal Dot / Line Arrays`: circular orthogonal/hexagonal arrays, square orthogonal arrays, regular-hexagon hexagonal arrays, and horizontal/vertical line arrays
- Configurable feature-size thresholds route structures to M1-M5 (31/0, 33/0, 35/0, 37/0, 39/0)
- Reserved, auto-fit polygon-label bands prevent labels from overlapping measured structures
- Configurable inter-block gaps and shared corner marks
- Four-quadrant mode is the default; each quadrant independently selects circle orthogonal/hexagonal, square orthogonal, regular-hexagon hexagonal, horizontal/vertical lines, diamond orthogonal, or cross orthogonal
- Marks and polygon labels both default to 3/0; the label layer remains independently selectable
- Default M1-M4 upper size thresholds are 2, 3, 5, and 10 um; larger features route to M5
- Every local pattern is centred after fitting the maximum number of complete periods, avoiding a left-aligned remainder
- Dense patterns use reusable primitive cells and CellInstArray references; NanoMark preview expands them only for display and insertion preserves the GDS hierarchy
- Live preview with pan / zoom
- Import / export parameter JSON
- Insert generated mark geometry into the active KLayout cell
