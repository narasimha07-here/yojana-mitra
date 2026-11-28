"""Generate the original Yojana Mitra rotary telephone GLB."""
import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAU = math.tau
BINARY = bytearray()
MODEL = {
    "asset": {"version": "2.0", "generator": "Yojana Mitra rotary phone"},
    "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
    "accessors": [], "bufferViews": [], "materials": [],
}


def material(name, color, roughness, metal=0):
    MODEL["materials"].append({
        "name": name, "doubleSided": True,
        "pbrMetallicRoughness": {
            "baseColorFactor": [*color, 1], "roughnessFactor": roughness, "metallicFactor": metal,
        },
    })
    return len(MODEL["materials"]) - 1


BAKELITE = material("Black green Bakelite", (.027, .053, .043), .22, .06)
EDGE = material("Moulded rim", (.013, .028, .022), .3, .12)
BRASS = material("Warm brushed brass", (.68, .44, .19), .31, .72)
IVORY = material("Bone dial paper", (.92, .78, .55), .62)
BLACK = material("Deep shadow", (.006, .011, .009), .55)
PRINT = material("Dark green dial printing", (.08, .115, .083), .8)
CORD = material("Braided dark cord", (.025, .036, .029), .72)


def node(name, parent=None, **values):
    nodes = MODEL["nodes"]
    index = len(nodes)
    nodes.append({"name": name, **values})
    if parent is None:
        MODEL["scenes"][0]["nodes"].append(index)
    else:
        nodes[parent].setdefault("children", []).append(index)
    return index


def accessor(values, kind, floating):
    while len(BINARY) % 4:
        BINARY.append(0)
    offset = len(BINARY)
    if floating:
        for point in values:
            BINARY.extend(struct.pack("<3f", *point))
    else:
        BINARY.extend(struct.pack(f"<{len(values)}H", *values))
    views = MODEL["bufferViews"]
    views.append({
        "buffer": 0, "byteOffset": offset, "byteLength": len(BINARY) - offset,
        "target": 34962 if floating else 34963,
    })
    entry = {
        "bufferView": len(views) - 1, "componentType": 5126 if floating else 5123,
        "count": len(values), "type": kind,
    }
    if floating:
        entry["min"] = [min(column) for column in zip(*values)]
        entry["max"] = [max(column) for column in zip(*values)]
    MODEL["accessors"].append(entry)
    return len(MODEL["accessors"]) - 1


def mesh(name, points, faces, surface, parent):
    position = accessor(points, "VEC3", True)
    indices = accessor(faces, "SCALAR", False)
    MODEL["meshes"].append({"primitives": [{
        "attributes": {"POSITION": position}, "indices": indices, "material": surface,
    }]})
    node(name, parent, mesh=len(MODEL["meshes"]) - 1)


def loft(name, rings, surface, parent):
    count = len(rings[0])
    points = [point for ring in rings for point in ring]
    faces = []
    for row in range(len(rings) - 1):
        for side in range(count):
            a = row * count + side
            b = row * count + (side + 1) % count
            faces.extend((a, a + count, b, b, a + count, b + count))
    first = len(points)
    for ring in (rings[0], rings[-1]):
        points.append(tuple(sum(parts) / count for parts in zip(*ring)))
    last_ring = (len(rings) - 1) * count
    for side in range(count):
        after = (side + 1) % count
        faces.extend((first, side, after, first + 1, last_ring + after, last_ring + side))
    mesh(name, points, faces, surface, parent)


def shell(name, layers, surface, parent, center=(0, 0, 0), rounding=5):
    cx, cy, cz = center
    rings = []
    for y, width, depth in layers:
        ring = []
        for step in range(64):
            angle = TAU * step / 64
            x, z = math.cos(angle), math.sin(angle)
            ring.append((
                cx + math.copysign(abs(x) ** (2 / rounding) * width, x),
                cy + y,
                cz + math.copysign(abs(z) ** (2 / rounding) * depth, z),
            ))
        rings.append(ring)
    loft(name, rings, surface, parent)


def disc(name, x, z, layers, surface, parent):
    shell(name, [(y, radius, radius) for y, radius in layers], surface, parent, (x, 0, z), 2)


def tube(name, centers, radius, surface, parent, steps=12):
    rings = []
    for position, point in enumerate(centers):
        previous = centers[max(0, position - 1)]
        following = centers[min(len(centers) - 1, position + 1)]
        tangent = tuple(b - a for a, b in zip(previous, following))
        length = math.hypot(*tangent)
        tx, ty, tz = (part / length for part in tangent)
        length = math.hypot(tx, tz)
        normal = (-tz / length, 0, tx / length) if length > .0001 else (1, 0, 0)
        nx, ny, nz = normal
        cross = (ty*nz - tz*ny, tz*nx - tx*nz, tx*ny - ty*nx)
        rings.append([
            tuple(component + radius * (math.cos(angle) * n + math.sin(angle) * c)
                  for component, n, c in zip(point, normal, cross))
            for angle in (TAU * step / steps for step in range(steps))
        ])
    loft(name, rings, surface, parent)


phone = node("Rotary telephone")
shell("Lower chassis", [(.06, 1.52, 1.13), (.12, 1.6, 1.22), (.22, 1.59, 1.2),
                        (.28, 1.5, 1.14)], EDGE, phone, (0, 0, .13))
shell("Bakelite body", [(.22, 1.5, 1.13), (.29, 1.55, 1.18), (.42, 1.51, 1.14),
                       (.67, 1.35, 1.04), (.88, 1.21, .89), (.94, 1.13, .77)],
      BAKELITE, phone, (0, 0, .02))
for x in (-.82, .82):
    shell("Handset cradle", [(.77, .4, .29), (1.03, .38, .26), (1.21, .30, .18),
                            (1.25, .25, .16)], EDGE, phone, (x, 0, -.64), 3)
    shell("Cradle contact", [(1.23, .115, .083), (1.30, .109, .079)],
          BRASS, phone, (x, 0, -.64), 3)

handset = node("Handset", phone)
shell("Curved receiver handle", [(1.23, 1.06, .18), (1.32, 1.19, .235), (1.46, 1.15, .25),
                                 (1.55, .94, .223), (1.57, .7, .191)],
      BAKELITE, handset, (0, 0, -.73), 3)
for x in (-1.12, 1.12):
    shell("Handset earpiece", [(1.12, .29, .27), (1.17, .33, .31), (1.32, .375, .34),
                             (1.51, .37, .33), (1.62, .28, .265), (1.65, .19, .18)],
          BAKELITE, handset, (x, 0, -.64), 3)
    shell("Earpiece rim", [(1.10, .26, .25), (1.13, .29, .28), (1.17, .29, .28)],
          EDGE, handset, (x, 0, -.64), 3)

angle = .32
dial = node("Dial assembly", phone, translation=[0, .945, .33],
            rotation=[math.sin(angle / 2), 0, 0, math.cos(angle / 2)])
disc("Dial mounting", 0, 0, [(-.09, .79), (.04, .81), (.085, .755)], EDGE, dial)
disc("Stationary brass surround", 0, 0, [(.063, .744), (.102, .754), (.118, .728)], BRASS, dial)
rotor = node("DialRotor", dial)
disc("Finger wheel", 0, 0, [(.112, .708), (.129, .707), (.157, .67)], BAKELITE, rotor)
for index in range(10):
    theta = TAU * (index + .1) / 11
    x = .55 * math.cos(theta)
    z = .55 * math.sin(theta)
    disc("Finger aperture rim", x, z, [(.15, .106), (.181, .107), (.19, .095)], BRASS, rotor)
    disc("Finger aperture inset", x, z, [(.187, .083), (.193, .08)], BLACK, rotor)
disc("Centre label rim", 0, 0, [(.156, .33), (.185, .323), (.195, .306)], BRASS, dial)
disc("Centre label", 0, 0, [(.193, .291), (.202, .283)], IVORY, dial)
for z, size in [(-.062, .101), (-.005, .145), (.051, .075)]:
    shell("Dial label line", [(.201, size, .007), (.205, size, .007)], PRINT, dial, (0, 0, z), 4)
shell("Finger stop", [(.155, .09, .065), (.231, .096, .068), (.247, .077, .051)],
      BRASS, dial, (.631, 0, -.271), 4)

centers = []
for index in range(297):
    fraction = index / 296
    phase = TAU * 11 * fraction
    centers.append((
        -1.4 - .51 * math.sin(math.pi * .83 * fraction) + .084 * math.cos(phase),
        1.21 * (1 - fraction) ** 4 + .13 + .08 * math.sin(phase),
        -.68 + 1.36 * fraction,
    ))
tube("Coiled receiver lead", centers, .029, CORD, phone, 9)
tube("Lead plug", [(-1.93, .14, .68), (-1.76, .13, .77), (-1.53, .31, .73)], .036, CORD, phone)

MODEL["buffers"] = [{"byteLength": len(BINARY)}]
payload = json.dumps(MODEL, separators=(",", ":")).encode()
payload += b" " * (-len(payload) % 4)
BINARY.extend(b"\0" * (-len(BINARY) % 4))
length = 12 + 8 + len(payload) + 8 + len(BINARY)
output = struct.pack("<4sII", b"glTF", 2, length)
output += struct.pack("<I4s", len(payload), b"JSON") + payload
output += struct.pack("<I4s", len(BINARY), b"BIN\0") + BINARY
(ROOT / "frontend" / "assets" / "rotary-phone.glb").write_bytes(output)
