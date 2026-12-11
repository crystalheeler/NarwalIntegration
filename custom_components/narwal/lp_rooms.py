"""Room extents and outlines from the robot's map (crystalheeler fork).

Ported from upstream master (map_renderer.room_extents / room_outlines) so the
fork's dashboard builder can draw room outlines read from the robot instead of
hard-coded coordinates. Coordinates are map grid pixels, the same space as the
map camera's calibration_points.
"""

from __future__ import annotations

import math
from typing import Any

from .narwal_client.map_renderer import _decode_packed_varints, decompress_map

_MIN_HOLE_AREA = 3.5


def room_extents(
    compressed: bytes,
    width: int,
    height: int,
    room_ids: set[int] | None = None,
) -> dict[int, tuple[float, float, int, int, int, int]]:
    """Return {room_id: (centre_x, centre_y, x0, y0, x1, y1)} in grid pixels.

    One pass over the room mask: the centroid room_label_points already
    computes, plus the room's real bounding box. Wall pixels (ptype & 0x10)
    stay out of the centroid, as before, but count towards the bounds, so the
    box covers the room as it is drawn.
    """
    if not compressed or width <= 0 or height <= 0:
        return {}
    decompressed = decompress_map(compressed)
    if not decompressed:
        return {}

    pixels = _decode_packed_varints(decompressed)
    expected = width * height
    if len(pixels) < expected:
        pixels.extend([0] * (expected - len(pixels)))
    elif len(pixels) > expected:
        pixels = pixels[:expected]

    sum_x: dict[int, int] = {}
    sum_y: dict[int, int] = {}
    count: dict[int, int] = {}
    box: dict[int, list[int]] = {}
    for i, val in enumerate(pixels):
        if val == 0 or val in (0x20, 0x28):
            continue
        room_id = val >> 8
        if room_ids is not None and room_id not in room_ids:
            continue
        x = i % width
        y = i // width
        bounds = box.get(room_id)
        if bounds is None:
            box[room_id] = [x, y, x, y]
        else:
            bounds[0] = min(bounds[0], x)
            bounds[1] = min(bounds[1], y)
            bounds[2] = max(bounds[2], x)
            bounds[3] = max(bounds[3], y)
        if (val & 0xFF) & 0x10:
            continue
        sum_x[room_id] = sum_x.get(room_id, 0) + x
        sum_y[room_id] = sum_y.get(room_id, 0) + y
        count[room_id] = count.get(room_id, 0) + 1

    extents: dict[int, tuple[float, float, int, int, int, int]] = {}
    for room_id, bounds in box.items():
        n = count.get(room_id, 0)
        if n:
            cx, cy = sum_x[room_id] / n, sum_y[room_id] / n
        else:
            cx = (bounds[0] + bounds[2]) / 2
            cy = (bounds[1] + bounds[3]) / 2
        extents[room_id] = (cx, cy, bounds[0], bounds[1], bounds[2], bounds[3])
    return extents


def _point_segment_distance(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    """Return perpendicular distance from point (px, py) to segment (ax, ay)-(bx, by)."""
    dx = bx - ax
    dy = by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _rdp_simplify(
    points: list[tuple[int, int]],
    epsilon: float = 1.2,
) -> list[tuple[int, int]]:
    """Simplify a closed polygon loop using Ramer-Douglas-Peucker."""
    if len(points) <= 4:
        return points

    # Split closed loop at the farthest vertex from index 0
    start = points[0]
    split_idx = max(
        range(1, len(points)),
        key=lambda i: (points[i][0] - start[0]) ** 2 + (points[i][1] - start[1]) ** 2,
    )

    def simplify_open(seq: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if len(seq) <= 2:
            return seq
        ax, ay = seq[0]
        bx, by = seq[-1]
        max_dist = -1.0
        max_idx = 0
        for idx in range(1, len(seq) - 1):
            dist = _point_segment_distance(seq[idx][0], seq[idx][1], ax, ay, bx, by)
            if dist > max_dist:
                max_dist = dist
                max_idx = idx
        if max_dist > epsilon:
            left = simplify_open(seq[: max_idx + 1])
            right = simplify_open(seq[max_idx:])
            return left[:-1] + right
        return [seq[0], seq[-1]]

    first_half = simplify_open(points[: split_idx + 1])
    second_half = simplify_open(points[split_idx:] + [points[0]])
    simplified = first_half[:-1] + second_half[:-1]
    return simplified if len(simplified) >= 3 else points


def _polygon_area(loop: list[tuple[int, int]]) -> float:
    """Return the absolute area of a closed grid loop using the shoelace formula."""
    if len(loop) < 3:
        return 0.0
    area2 = 0
    for i, (x1, y1) in enumerate(loop):
        x2, y2 = loop[(i + 1) % len(loop)]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) / 2.0


def _trace_all_boundary_loops(cells: set[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Trace all directed boundary loops around a set of grid cells."""
    if not cells:
        return []

    # Directed boundary edges around occupied cells (CCW around interior):
    # Bottom edge: (x, y) -> (x + 1, y) when (x, y - 1) not in cells
    # Right edge:  (x + 1, y) -> (x + 1, y + 1) when (x + 1, y) not in cells
    # Top edge:    (x + 1, y + 1) -> (x, y + 1) when (x, y + 1) not in cells
    # Left edge:   (x, y + 1) -> (x, y) when (x - 1, y) not in cells
    outgoing: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for x, y in cells:
        if (x, y - 1) not in cells:
            outgoing.setdefault((x, y), []).append((x + 1, y))
        if (x + 1, y) not in cells:
            outgoing.setdefault((x + 1, y), []).append((x + 1, y + 1))
        if (x, y + 1) not in cells:
            outgoing.setdefault((x + 1, y + 1), []).append((x, y + 1))
        if (x - 1, y) not in cells:
            outgoing.setdefault((x, y + 1), []).append((x, y))

    if not outgoing:
        return []

    dir_order = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    loops: list[list[tuple[int, int]]] = []

    for start_v in sorted(outgoing):
        for next_v in outgoing[start_v]:
            if (start_v, next_v) in visited_edges:
                continue

            loop: list[tuple[int, int]] = []
            curr_v = start_v
            curr_next = next_v
            max_steps = sum(len(v) for v in outgoing.values()) + 4

            for _ in range(max_steps):
                visited_edges.add((curr_v, curr_next))
                dx = curr_next[0] - curr_v[0]
                dy = curr_next[1] - curr_v[1]
                if not loop:
                    loop.append(curr_v)
                else:
                    prev_v = loop[-1]
                    if (curr_v[0] - prev_v[0], curr_v[1] - prev_v[1]) != (dx, dy):
                        loop.append(curr_v)

                if curr_next == start_v:
                    break

                candidates = [
                    nxt for nxt in outgoing.get(curr_next, [])
                    if (curr_next, nxt) not in visited_edges
                ]
                if not candidates:
                    break

                in_idx = dir_order.index((dx, dy))
                # Left-turn priority keeps interior on the left (CCW outer, CW holes)
                preferred_dirs = [
                    dir_order[(in_idx + 1) % 4],
                    dir_order[in_idx],
                    dir_order[(in_idx + 3) % 4],
                    dir_order[(in_idx + 2) % 4],
                ]
                chosen = candidates[0]
                for pdir in preferred_dirs:
                    target = (curr_next[0] + pdir[0], curr_next[1] + pdir[1])
                    if target in candidates:
                        chosen = target
                        break

                curr_v = curr_next
                curr_next = chosen

            if len(loop) >= 3:
                loops.append(loop)

    return loops


def _trace_room_boundary(
    cells: set[tuple[int, int]],
    min_hole_area: float = _MIN_HOLE_AREA,
) -> list[tuple[int, int]]:
    """Trace outer boundary and bridge significant interior cutouts (holes)."""
    loops = _trace_all_boundary_loops(cells)
    if not loops:
        return []

    loops.sort(key=_polygon_area, reverse=True)
    outer = _rdp_simplify(loops[0])

    # Merge significant interior cutouts (e.g. enclosed rooms inside a hallway)
    # via a keyhole bridge while ignoring tiny scan artifacts below min_hole_area.
    for hole_loop in loops[1:]:
        if _polygon_area(hole_loop) < min_hole_area:
            continue
        hole = _rdp_simplify(hole_loop)
        if len(hole) < 3:
            continue
        best_outer_idx = 0
        best_hole_idx = 0
        best_dist_sq = float("inf")
        for oi, (ox, oy) in enumerate(outer):
            for hi, (hx, hy) in enumerate(hole):
                dist_sq = (ox - hx) ** 2 + (oy - hy) ** 2
                if dist_sq < best_dist_sq:
                    best_dist_sq = dist_sq
                    best_outer_idx = oi
                    best_hole_idx = hi

        rotated_hole = hole[best_hole_idx:] + hole[:best_hole_idx]
        bridge_outer = outer[best_outer_idx]
        bridge_hole = rotated_hole[0]
        outer = (
            outer[: best_outer_idx + 1]
            + rotated_hole
            + [bridge_hole, bridge_outer]
            + outer[best_outer_idx + 1 :]
        )

    return outer


def room_outlines(
    compressed: bytes,
    width: int,
    height: int,
    room_ids: set[int] | None = None,
    min_hole_area: float = _MIN_HOLE_AREA,
) -> dict[int, list[list[int]]]:
    """Return {room_id: [[x, y], ...]} simplified boundary polygons in grid pixels."""
    if not compressed or width <= 0 or height <= 0:
        return {}
    decompressed = decompress_map(compressed)
    if not decompressed:
        return {}

    pixels = _decode_packed_varints(decompressed)
    expected = width * height
    if len(pixels) < expected:
        pixels.extend([0] * (expected - len(pixels)))
    elif len(pixels) > expected:
        pixels = pixels[:expected]

    room_cells: dict[int, set[tuple[int, int]]] = {}
    for i, val in enumerate(pixels):
        if val == 0 or val in (0x20, 0x28):
            continue
        room_id = val >> 8
        if room_ids is not None and room_id not in room_ids:
            continue
        x = i % width
        y = i // width
        room_cells.setdefault(room_id, set()).add((x, y))

    outlines: dict[int, list[list[int]]] = {}
    for room_id, cells in room_cells.items():
        boundary = _trace_room_boundary(cells, min_hole_area=min_hole_area)
        if boundary:
            outlines[room_id] = [[x, y] for x, y in boundary]
    return outlines




def build_rooms(static_map) -> dict[int, dict[str, Any]]:
    """Return {room_id: {name, pos_x, pos_y, outline}} for a static map."""
    if not static_map or not getattr(static_map, "rooms", None):
        return {}
    room_ids = {r.room_id for r in static_map.rooms if r.room_id > 0}
    extents = room_extents(
        static_map.compressed_map, static_map.width, static_map.height, room_ids
    )
    outlines = room_outlines(
        static_map.compressed_map, static_map.width, static_map.height, room_ids
    )
    rooms: dict[int, dict[str, Any]] = {}
    for room in static_map.rooms:
        extent = extents.get(room.room_id)
        if extent is None:
            continue
        cx, cy, *_ = extent
        rooms[room.room_id] = {
            "name": room.display_name,
            "pos_x": round(cx, 1),
            "pos_y": round(cy, 1),
            "outline": outlines.get(room.room_id) or [],
        }
    return rooms
