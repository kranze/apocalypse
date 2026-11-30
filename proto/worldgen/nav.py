"""Begehbarkeit und Wegfindung fuer eine Figur, die 2x2 Kacheln (0,5 x 0,5 m) belegt.

Karten sind flache bytearrays (Index y*w+x). Eine Figur wird durch ihren Anker (obere linke
Kachel) beschrieben. Die Clearance-Karte markiert alle Anker, an denen alle vier Kacheln der
Figur begehbar sind; BFS/A* laufen auf dieser Karte (8er-Nachbarschaft, kein Eckenschneiden).
"""
from __future__ import annotations

import base64
import heapq
from collections import deque

FIG = 2  # Figurengroesse in Kacheln (0,5 m bei TILE_M = 0.25)

NB8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def clearance(walk, w, h):
    """Anker-Karte: 1 wenn die 2x2-Figur dort komplett auf begehbaren Kacheln steht."""
    n = w * h
    a = walk
    b = bytes(a[1:]) + b"\0"
    c = bytes(a[w:]) + bytes(w)
    d = bytes(a[w + 1:]) + bytes(w + 1)
    out = bytearray(x & y & z & v for x, y, z, v in zip(a, b, c, d))
    for y in range(h):
        out[y * w + w - 1] = 0
    out[n - w:n] = bytes(w)
    return out


def decode_layer(b64, w, h):
    raw = bytearray(base64.b64decode(b64))
    if len(raw) != w * h:
        raise ValueError("Ebenen-Groesse passt nicht")
    return raw


def walk_from(struct, names, objects, w, h):
    """Begehbarkeits-Karte aus einer Struktur-Ebene (bytes), Legende und blockierenden Objekten
    (Koordinaten im selben Raster wie die Ebene)."""
    ok = bytearray(len(names))
    for i, nm in enumerate(names):
        ok[i] = 1 if nm in ("", "door") else 0
    walk = bytearray(bytes(struct).translate(bytes(ok) + bytes(256 - len(ok))))
    for o in objects:
        if o["blocks"]:
            for y in range(o["y"], o["y"] + o["h"]):
                i = y * w + o["x"]
                walk[i:i + o["w"]] = bytes(o["w"])
    return walk


def walk_map(world):
    """Begehbarkeits-Karte (1 = begehbar) aus einem generierten Welt-Dict. Objekte in gedrehten
    Frames (``frame`` gesetzt) liegen in lokalen Kacheln und zaehlen hier nicht."""
    w, h = world["width"], world["height"]
    struct = decode_layer(world["struct"], w, h)
    objs = [o for o in world["objects"] if o.get("frame") is None]
    return walk_from(struct, world["legend"]["struct"], objs, w, h)


def anchors_touching(clear, w, h, rect):
    """Alle freien Anker, deren Figur das Rechteck (x,y,rw,rh) beruehrt."""
    x, y, rw, rh = rect
    out = []
    for ay in range(max(0, y - FIG + 1), min(h, y + rh)):
        for ax in range(max(0, x - FIG + 1), min(w, x + rw)):
            if clear[ay * w + ax]:
                out.append((ax, ay))
    return out


def reach(clear, w, h, starts, box=None):
    """BFS (8er-Nachbarschaft) ueber Anker; box = (x0,y0,x1,y1) begrenzt (Anker, inklusive).
    Rueckgabe: bytearray-Markierung der erreichten Anker."""
    seen = bytearray(w * h)
    x0, y0, x1, y1 = box if box else (0, 0, w - 1, h - 1)
    dq = deque()
    for (x, y) in starts:
        if clear[y * w + x] and not seen[y * w + x]:
            seen[y * w + x] = 1
            dq.append(y * w + x)
    while dq:
        i = dq.popleft()
        y, x = divmod(i, w)
        for dx, dy in NB8:
            nx, ny = x + dx, y + dy
            if nx < x0 or nx > x1 or ny < y0 or ny > y1:
                continue
            j = ny * w + nx
            if seen[j] or not clear[j]:
                continue
            if dx and dy and not (clear[y * w + nx] and clear[ny * w + x]):
                continue
            seen[j] = 1
            dq.append(j)
    return seen


def find_path(clear, w, h, start, goal):
    """A* (8er-Nachbarschaft, Octile-Heuristik) fuer die 2x2-Figur. Gibt Ankerliste oder None."""
    if not clear[start[1] * w + start[0]] or not clear[goal[1] * w + goal[0]]:
        return None
    gx, gy = goal

    def hh(x, y):
        dx, dy = abs(x - gx), abs(y - gy)
        return (dx + dy) + (1.41421356 - 2) * min(dx, dy)

    best = {start: 0.0}
    prev = {}
    pq = [(hh(*start), 0.0, start)]
    while pq:
        _f, g, cur = heapq.heappop(pq)
        if cur == goal:
            path = [cur]
            while cur in prev:
                cur = prev[cur]
                path.append(cur)
            return path[::-1]
        if g > best.get(cur, 1e18):
            continue
        x, y = cur
        for dx, dy in NB8:
            nx, ny = x + dx, y + dy
            if nx < 0 or ny < 0 or nx >= w - 1 or ny >= h - 1 or not clear[ny * w + nx]:
                continue
            if dx and dy and not (clear[y * w + nx] and clear[ny * w + x]):
                continue
            ng = g + (1.41421356 if dx and dy else 1.0)
            if ng < best.get((nx, ny), 1e18):
                best[(nx, ny)] = ng
                prev[(nx, ny)] = cur
                heapq.heappush(pq, (ng + hh(nx, ny), ng, (nx, ny)))
    return None
