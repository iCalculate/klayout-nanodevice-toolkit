"""Micrometre lattice coordinates shared by NanoMark GUI and generators."""

import math


def validate_basis(origin, column, row):
    origin, column, row = (tuple(float(v) for v in p) for p in (origin, column, row))
    if any(len(p) != 2 for p in (origin, column, row)):
        raise ValueError("Origin and basis vectors must have two coordinates.")
    if not all(math.isfinite(v) for p in (origin, column, row) for v in p):
        raise ValueError("Origin and basis vectors must be finite.")
    lc, lr = math.hypot(*column), math.hypot(*row)
    determinant = column[0] * row[1] - column[1] * row[0]
    if min(lc, lr) <= 1e-9 or abs(determinant) <= lc * lr * 1e-9:
        raise ValueError("O, A and B must be distinct and non-collinear.")
    return origin, column, row


def basis_from_points(origin, a, b, column_intervals=1, row_intervals=1):
    """A/B may be neighbours or span several lattice intervals from O."""
    intervals = (float(column_intervals), float(row_intervals))
    if not all(math.isfinite(n) and n >= 1 and n.is_integer() for n in intervals):
        raise ValueError("Reference intervals must be positive integers.")
    column = tuple((float(a[k]) - float(origin[k])) / intervals[0] for k in range(2))
    row = tuple((float(b[k]) - float(origin[k])) / intervals[1] for k in range(2))
    return validate_basis(origin, column, row)


def lattice_point(origin, column, row, i, j):
    return tuple(origin[k] + i * column[k] + j * row[k] for k in range(2))


def fill_active_lattice(origin, column, row, center, width, height,
                        numbering_corner="top_left", reference_intervals=(1, 1)):
    """Fill an axis-aligned area without moving the three reference marks.

    Returns (column_id, row_id, x, y) records. Clipped skew rows can have
    different lengths; columns restart at the chosen side of each row.
    The area contains mark centres, including centres on its boundary.
    """
    origin, column, row = validate_basis(origin, column, row)
    width, height = float(width), float(height)
    if not all(math.isfinite(v) for v in (*center, width, height)) or min(width, height) <= 0:
        raise ValueError("Active area centre and dimensions must be finite; dimensions must be positive.")
    if numbering_corner not in ("top_left", "top_right", "bottom_left", "bottom_right"):
        raise ValueError("Unknown numbering corner.")
    if any(int(n) != n or n < 1 for n in reference_intervals):
        raise ValueError("Reference intervals must be positive integers.")
    bounds = (center[0] - width / 2, center[0] + width / 2,
              center[1] - height / 2, center[1] + height / 2)
    xmin, xmax, ymin, ymax = bounds
    tol = 1e-6
    references = (origin, lattice_point(origin, column, row, reference_intervals[0], 0),
                  lattice_point(origin, column, row, 0, reference_intervals[1]))
    if any(not (xmin-tol <= x <= xmax+tol and ymin-tol <= y <= ymax+tol) for x, y in references):
        raise ValueError("Active area must contain all three reference mark centres O, A and B. Enlarge or move the active area.")
    determinant = column[0]*row[1] - column[1]*row[0]
    def inverse(x, y):
        x, y = x-origin[0], y-origin[1]
        return ((x*row[1]-y*row[0])/determinant, (column[0]*y-column[1]*x)/determinant)
    corners = [inverse(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
    jmin, jmax = math.ceil(min(p[1] for p in corners)-tol), math.floor(max(p[1] for p in corners)+tol)
    if jmax-jmin > 1000000:
        raise ValueError("Active area contains too many lattice rows. Increase the reference spacing.")
    rows = []
    total = 0
    for j in range(jmin, jmax+1):
        lo, hi = -math.inf, math.inf
        for axis, low, high in ((0, xmin, xmax), (1, ymin, ymax)):
            base = origin[axis] + j*row[axis]
            step = column[axis]
            if abs(step) < 1e-12:
                if not low-tol <= base <= high+tol:
                    lo, hi = 1, 0
                    break
            else:
                first, last = sorted(((low-base)/step, (high-base)/step))
                lo, hi = max(lo, first), min(hi, last)
        if lo > hi+tol:
            continue
        imin, imax = math.ceil(lo-tol), math.floor(hi+tol)
        total += max(0, imax-imin+1)
        if total > 100000:
            raise ValueError("Active area contains more than 100000 marks. Increase the reference spacing.")
        points = [lattice_point(origin, column, row, i, j) for i in range(imin, imax+1)]
        points = [(x, y) for x, y in points if xmin-tol <= x <= xmax+tol and ymin-tol <= y <= ymax+tol]
        if points:
            points.sort(key=lambda p: (p[0], -p[1]), reverse=numbering_corner.endswith("right"))
            rows.append(points)
    rows.sort(key=lambda points: (max(p[1] for p in points), -min(p[0] for p in points)),
              reverse=numbering_corner.startswith("top"))
    return [(i, j, x, y) for j, points in enumerate(rows) for i, (x, y) in enumerate(points)]


def annotation_reference_points(annotation, box_outline):
    """Return labelled points, retaining intermediate multi-ruler vertices.

    KLayout single-click crosses expose coincident p1/p2. Box outlines
    expose diagonal corners; all other rulers expose their segment vertices.
    """
    points = list(annotation.points) if hasattr(annotation, "points") else [annotation.p1, annotation.p2]
    if annotation.outline == box_outline and len(points) == 2:
        x0, x1 = sorted((points[0].x, points[1].x))
        y0, y1 = sorted((points[0].y, points[1].y))
        return [("BL", (x0, y0)), ("BR", (x1, y0)),
                ("TL", (x0, y1)), ("TR", (x1, y1))]
    return [("P%d" % (k + 1), (p.x, p.y)) for k, p in enumerate(points)]
