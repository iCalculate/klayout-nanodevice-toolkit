"""Detect NanoMark column/row pairs. Requires numpy and opencv-python.

python examples/detect_cv_marks.py image.png --config nanomark.json
All image coordinates returned by this script are pixels; layout coordinates
are micrometres in the generating cell, before any external GDS transform.
"""

import argparse
import json
import math

import cv2
import numpy as np


def grid_contract(values):
    """Read exported GUI values without importing KLayout or this repository."""
    if values.get("array_mode") == "basis" and values.get("basis_extent") == "active":
        raise ValueError("Fill Active Area configs require the exported cv_grid coordinate table. Export Config from NanoMark again.")
    if values.get("array_mode", "pitch") == "basis":
        nx, ny = int(values["col_count"]), int(values["row_count"])
        origin = (values["origin_x"], values["origin_y"])
        column = (values["col_vec_x"], values["col_vec_y"])
        row = (values["row_vec_x"], values["row_vec_y"])
    else:
        px, py = values["mark_pitch_x"], values["mark_pitch_y"]
        nx = max(int(values["active_width"] // max(px, 0.001)), 1)
        ny = max(int(values["active_height"] // max(py, 0.001)), 1)
        origin = (-(nx - 1) * px / 2, -(ny - 1) * py / 2)
        column, row = (px, 0), (0, py)
    family, depth = values.get("cv_family", "aruco4x4"), str(values.get("cv_depth", "auto"))
    # Earlier exported configs carried a single cv_encoding instead.
    if "cv_family" not in values and values.get("cv_encoding", "auto") != "auto":
        encoding = values["cv_encoding"]
        if encoding == "aruco_original":
            family = encoding
        else:
            family, depth = encoding.rsplit("_", 1)
    if family == "aruco_original":
        dictionary = "DICT_ARUCO_ORIGINAL"
        capacity = 1024
    else:
        if depth == "auto":
            depth = next((str(n) for n in (50, 100, 250, 1000) if n >= max(nx, ny)), None)
            if depth is None:
                raise ValueError("No dictionary in this family can cover this grid.")
        dictionary = "DICT_%s_%s" % (family.removeprefix("aruco").upper(), depth)
        capacity = int(depth)
    if max(nx, ny) > capacity:
        raise ValueError("Wrapped IDs cannot uniquely locate a mark. Supply extra position information or use Strict IDs.")
    return nx, ny, origin, column, row, dictionary


def exported_grid(payload):
    """Return dictionary and unique (column ID,row ID) -> design centre map."""
    grid = payload.get("cv_grid")
    if grid is None:
        nx, ny, origin, column, row, dictionary = grid_contract(payload["values"])
        return dictionary, {(i, j): [origin[k]+i*column[k]+j*row[k] for k in range(2)]
                            for i in range(nx) for j in range(ny)}
    locations = {}
    for mark in grid["marks"]:
        key = (mark["column_id"], mark["row_id"])
        if key in locations:
            raise ValueError("Wrapped IDs cannot uniquely locate a mark. Use Strict IDs or additional position constraints.")
        locations[key] = mark["center_um"]
    return grid["dictionary"], locations


def detect_pairs(gray, dictionary_name, size_um=24.0, gap_um=15.0, border_bits=1):
    """Project each ArUco square to two possible central-mark locations.

    Retain mutually unique column/row matches; repeated IDs are preserved.
    Input must have dark GDS modules on a light background, without mirroring.
    """
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary_name))
    params = cv2.aruco.DetectorParameters()
    params.markerBorderBits = int(border_bits)
    detector = cv2.aruco.ArucoDetector(dictionary, params)
    corners, ids, _rejected = detector.detectMarkers(gray)
    if ids is None:
        return [], 0
    size, gap = float(size_um), max(float(gap_um), 0.0)
    if not math.isfinite(size) or size <= 0:
        raise ValueError("CV size must be finite and positive.")
    square = np.float32([[0, 0], [size, 0], [size, size], [0, size]])
    role_locations = np.float32([[[-gap, size + gap], [size + gap, -gap]]])
    detections = []
    for marker_id, corner in zip(ids.flatten(), corners):
        quad = np.float32(corner).reshape(4, 2)
        transform = cv2.getPerspectiveTransform(square, quad)
        col_center, row_center = cv2.perspectiveTransform(role_locations, transform)[0]
        scale = np.linalg.norm(quad - np.roll(quad, 1, axis=0), axis=1).mean()
        detections.append((int(marker_id), col_center, row_center, max(2.0, float(scale) * 0.15)))
    matches = []
    for ci, col in enumerate(detections):
        for ri, row in enumerate(detections):
            if ci == ri:
                continue
            error = float(np.linalg.norm(col[1] - row[2]))
            if error <= min(col[3], row[3]):
                matches.append((ci, ri, error))
    pairs = []
    for ci, ri, error in matches:
        # An ambiguous physical detection must not be assigned to two marks.
        if sum(ci in (a, b) for a, b, _ in matches) != 1 or sum(ri in (a, b) for a, b, _ in matches) != 1:
            continue
        col, row = detections[ci], detections[ri]
        pairs.append({"column_id": col[0], "row_id": row[0],
                      "center_px": ((col[1] + row[2]) / 2).tolist(),
                      "pair_error_px": error})
    return pairs, len(detections)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("--config", required=True, help="NanoMark Export Config JSON")
    parser.add_argument("--invert", action="store_true", help="Invert bright-module images before detection")
    args = parser.parse_args()
    with open(args.config, encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload.get("tool_key") != "cv_mark_array":
        raise ValueError("Use a CV-MarkArray config.")
    values = payload["values"]
    dictionary, locations = exported_grid(payload)
    gray = cv2.imread(args.image, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError("Cannot read image: " + args.image)
    if args.invert:
        gray = 255 - gray
    pairs, detected = detect_pairs(gray, dictionary, values["cv_size"], values["quad_gap"], values["cv_module_border"])
    result = []
    for pair in pairs:
        i, j = pair["column_id"], pair["row_id"]
        if (i, j) not in locations:
            continue
        pair["display_column"] = i + int(values.get("index_base", 1))
        pair["display_row"] = j + int(values.get("index_base", 1))
        pair["layout_center_um"] = locations[(i, j)]
        result.append(pair)
    print(json.dumps({"dictionary": dictionary, "detected_squares": detected, "marks": result}, indent=2))


if __name__ == "__main__":
    main()
