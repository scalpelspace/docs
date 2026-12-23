#!/usr/bin/env python3
"""Generate connector pinout figures (SVG) from KiCad Gerber X2 exports.

Pad positions, pin numbers and nets come from the gerber ZIP of a revision, pin
names and types from its data file. Same inputs always give the same bytes.

    python _tools/pinout/generate.py            Check pins, write figures.
    python _tools/pinout/generate.py --check    Check only, write nothing.

A figure is drawn for each revision whose data file sets `pinout_figure`. Pins
are checked against the copper nets for every revision. See README.md.
"""

import argparse
import math
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import yaml

ROOT = Path(__file__).resolve().parents[2]

# Documented pin name -> net names that mean the same thing. Anything specific
# to one board belongs in that board's data file, as `net:` on the pin.
ALIASES = {
    "CANH": {"CAN+", "CAN1+"},
    "CANL": {"CAN-", "CAN1-"},
    "SCK": {"SPI_SCK"},
    "CIPO": {"MISO", "SPI_MISO"},
    "COPI": {"MOSI", "SPI_MOSI"},
    "NRESET": {"NRST"},
    "INT": {"CAN_NINT"},
    "A+": {"STEPPER_A+"},
    "A-": {"STEPPER_A-"},
    "B+": {"STEPPER_B+"},
    "B-": {"STEPPER_B-"},
}

TYPES = {  # Pin type -> (legend text, colour). Matches .ds-pin--* in the CSS.
    "pwr": ("Power", "#cf222e"),
    "in": ("Input", "#0969da"),
    "out": ("Output", "#1a7f37"),
    "io": ("I/O", "#9a6700"),
}


class PinoutError(Exception):
    pass


def num(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# ---------- Gerber and drill parsing (mm, Y pointing down) ----------


def arc_points(x0, y0, x1, y1, i, j, clockwise):
    """Flatten a gerber arc, excluding its start point (gerber Y points up)."""
    cx, cy = x0 + i, y0 + j
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = (a0 - a1 if clockwise else a1 - a0) % (2 * math.pi)
    if sweep < 1e-9:
        sweep = 2 * math.pi
    r = math.hypot(i, j)
    n = max(2, math.ceil(sweep / math.radians(10)))
    sign = -1 if clockwise else 1
    pts = [
        (
            cx + r * math.cos(a0 + sign * sweep * k / n),
            cy + r * math.sin(a0 + sign * sweep * k / n),
        )
        for k in range(1, n)
    ]
    return pts + [(x1, y1)]


def macro_value(expr, params):
    expr = re.sub(
        r"\$(\d+)", lambda m: f"({params.get(int(m[1]), 0.0)!r})", expr
    )
    expr = expr.replace("x", "*").replace("X", "*")
    if not re.fullmatch(r"[0-9eE.+\-*/() ]+", expr):
        raise PinoutError(f"unsupported aperture macro expression: {expr}")
    return float(eval(expr, {"__builtins__": {}}))  # Digits and operators only.


def rotate(pts, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def macro_shapes(body, args):
    """Expand an aperture macro into circles and polygons."""
    params = {k + 1: v for k, v in enumerate(args)}
    shapes = []
    for prim in body:
        if prim.startswith("0 ") or not prim:
            continue
        if prim.startswith("$"):
            key, expr = prim[1:].split("=")
            params[int(key)] = macro_value(expr, params)
            continue
        code, *rest = prim.split(",")
        v = [macro_value(e, params) for e in rest]
        if v[0] != 1:
            raise PinoutError("clear aperture macro primitives are unsupported")
        if code == "1":
            x, y = rotate([(v[2], v[3])], v[4] if len(v) > 4 else 0)[0]
            shapes.append(("circle", x, y, v[1] / 2))
        elif code == "4":
            flat = v[2 : 2 + 2 * (int(v[1]) + 1)]
            rot = v[len(flat) + 2]
            shapes.append(
                ("poly", rotate(list(zip(flat[::2], flat[1::2])), rot))
            )
        elif code == "20":
            w, x0, y0, x1, y1, rot = v[1:7]
            d = math.hypot(x1 - x0, y1 - y0)
            if d:
                nx, ny = -(y1 - y0) / d * w / 2, (x1 - x0) / d * w / 2
                shapes.append(
                    (
                        "poly",
                        rotate(
                            [
                                (x0 + nx, y0 + ny),
                                (x1 + nx, y1 + ny),
                                (x1 - nx, y1 - ny),
                                (x0 - nx, y0 - ny),
                            ],
                            rot,
                        ),
                    )
                )
        elif code == "21":
            w, h, x, y, rot = v[1:6]
            shapes.append(
                (
                    "poly",
                    rotate(
                        [
                            (x - w / 2, y - h / 2),
                            (x + w / 2, y - h / 2),
                            (x + w / 2, y + h / 2),
                            (x - w / 2, y + h / 2),
                        ],
                        rot,
                    ),
                )
            )
        else:
            raise PinoutError(f"unsupported aperture macro primitive {code}")
    return shapes


def aperture_shapes(kind, args, macros):
    if kind == "RoundRect":  # KiCad's macro: corner radius, then 4 corners.
        return [("round", args[0], list(zip(args[1:9:2], args[2:9:2])))]
    if kind in macros:
        return macro_shapes(macros[kind], args)
    if kind == "C":
        return [("circle", 0.0, 0.0, args[0] / 2)]
    if kind in ("R", "O"):
        w, h = args[0] / 2, args[1] / 2
        if kind == "R":
            return [("poly", [(-w, -h), (w, -h), (w, h), (-w, h)])]
        r = min(w, h)
        dx, dy = w - r, h - r
        bw, bh = (dx, h) if w > h else (w, dy)
        return [
            ("circle", -dx, -dy, r),
            ("circle", dx, dy, r),
            ("poly", [(-bw, -bh), (bw, -bh), (bw, bh), (-bw, bh)]),
        ]
    raise PinoutError(f"unsupported aperture {kind}")


class Layer:
    """One gerber layer: flashes, strokes and regions, with X2 attributes."""

    def __init__(self, text):
        self.flashes = []  # (x, y, shapes, pin, net); pin = (ref, number).
        self.strokes = []  # (width, points, component)
        self.regions = []  # points
        self._parse(text)

    def _parse(self, text):
        if "%MOMM*%" not in text or "%FSLAX46Y46*%" not in text:
            raise PinoutError("expected KiCad gerbers in mm, 4.6 format")
        macros, apertures = {}, {}
        pin = net = comp = current = None
        x = y = 0.0
        mode, in_region, path = 1, False, None

        def finish():
            nonlocal path
            if path and len(path) > 1:
                pts = [(px, -py) for px, py in path]
                if in_region:
                    self.regions.append(pts)
                else:
                    self.strokes.append((apertures[current][1][0], pts, comp))
            path = None

        for m in re.finditer(r"%([^%]*)%|([^*%\s][^*%]*)\*", text):
            if m[1] is not None:
                block = [p.strip().replace("\n", "") for p in m[1].split("*")]
                head = block[0]
                if head.startswith("AM"):
                    macros[head[2:]] = [p for p in block[1:] if p]
                elif head.startswith("AD"):
                    a = re.match(r"ADD(\d+)([^,]+),?(.*)", head)
                    args = [float(v) for v in a[3].split("X")] if a[3] else []
                    apertures[a[1]] = (a[2], args)
                elif head.startswith("TO.P,"):
                    pin = tuple(head[5:].split(",")[:2])
                elif head.startswith("TO.N,"):
                    net = head[5:]
                elif head.startswith("TO.C,"):
                    finish()
                    comp = head[5:]
                elif head.startswith("TD"):
                    finish()
                    name = head[2:]
                    pin = None if name in ("", ".P") else pin
                    net = None if name in ("", ".N") else net
                    comp = None if name in ("", ".C") else comp
                elif head.startswith("LPC"):
                    raise PinoutError("clear polarity is unsupported")
                continue

            cmd = m[2].strip()
            if cmd.startswith("G04"):
                continue
            if cmd in ("G36", "G37"):
                finish()
                in_region = cmd == "G36"
                continue
            if cmd in ("G01", "G02", "G03"):
                mode = int(cmd[2])
                continue
            if re.fullmatch(r"D[1-9]\d+", cmd):
                finish()
                current = cmd[1:]
                continue
            c = re.fullmatch(
                r"(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0([123])",
                cmd,
            )
            if not c:
                if cmd in ("G75", "M02"):
                    continue
                raise PinoutError(f"unsupported gerber command {cmd}")
            nx = int(c[1]) / 1e6 if c[1] else x
            ny = int(c[2]) / 1e6 if c[2] else y
            if c[5] == "1":
                path = path or [(x, y)]
                if mode == 1:
                    path.append((nx, ny))
                else:
                    i, j = int(c[3] or 0) / 1e6, int(c[4] or 0) / 1e6
                    path += arc_points(x, y, nx, ny, i, j, mode == 2)
            elif c[5] == "2":
                if (nx, ny) != (x, y) or in_region:
                    finish()
            else:
                finish()
                kind, args = apertures[current]
                shapes = aperture_shapes(kind, args, macros)
                self.flashes.append((nx, -ny, shapes, pin, net))
            x, y = nx, ny
        finish()


def parse_drill(text):
    """Return component holes and slots as (diameter, x0, y0, x1, y1)."""
    if "\nMETRIC" not in text:
        raise PinoutError("expected metric drill files")
    tools, holes, via, current = {}, [], False, None
    for line in text.splitlines():
        if "TA.AperFunction" in line:
            via = "ViaDrill" in line
        elif m := re.fullmatch(r"T(\d+)C([\d.]+)", line):
            tools[m[1]] = (float(m[2]), via)
        elif m := re.fullmatch(r"T(\d+)", line):
            current = tools.get(m[1])
        elif m := re.fullmatch(
            r"X(-?[\d.]+)Y(-?[\d.]+)(?:G85X(-?[\d.]+)Y(-?[\d.]+))?", line
        ):
            if not current[1]:
                x0, y0 = float(m[1]), -float(m[2])
                x1 = float(m[3]) if m[3] else x0
                y1 = -float(m[4]) if m[4] else y0
                holes.append((current[0], x0, y0, x1, y1))
        elif line.startswith("X"):
            raise PinoutError(f"unsupported drill command {line}")
    return holes


def chain(paths, tol=0.01):
    """Join open paths end to end into closed loops."""
    todo, loops = [list(p) for p in paths], []
    while todo:
        loop = todo.pop(0)
        while math.dist(loop[0], loop[-1]) > tol:
            for k, p in enumerate(todo):
                if math.dist(loop[-1], p[0]) <= tol:
                    loop += p[1:]
                elif math.dist(loop[-1], p[-1]) <= tol:
                    loop += p[-2::-1]
                else:
                    continue
                del todo[k]
                break
            else:
                raise PinoutError("outline is not closed")
        loops.append(loop)
    return loops


class Board:
    def __init__(self, archive):
        with zipfile.ZipFile(archive) as z:

            def read(suffix):
                hits = [n for n in z.namelist() if n.endswith(suffix)]
                if len(hits) != 1:
                    raise PinoutError(f"{archive.name}: expected one *{suffix}")
                return z.read(hits[0]).decode("utf-8").replace("\r\n", "\n")

            self.copper = Layer(read("-F_Cu.gbr"))
            self.back = Layer(read("-B_Cu.gbr"))
            self._art = {
                k: read(f"-{k}.gbr")
                for k in ("F_Mask", "F_Silkscreen", "F_Courtyard", "Edge_Cuts")
            }
            self._drills = [read("-PTH_drill.drl"), read("-NPTH_drill.drl")]
        self.pads = {}  # (ref, pin) -> (x, y, net), top side first.
        for layer in (self.copper, self.back):
            for x, y, _, pin, net in layer.flashes:
                if pin:
                    self.pads.setdefault(pin, (x, y, net or ""))
        self.top_pins = {f[3] for f in self.copper.flashes if f[3]}

    def load_art(self):
        self.mask = Layer(self._art["F_Mask"])
        self.silk = Layer(self._art["F_Silkscreen"])
        self.courtyard = Layer(self._art["F_Courtyard"])
        self.outline = chain(
            [s[1] for s in Layer(self._art["Edge_Cuts"]).strokes]
        )
        self.holes = [h for d in self._drills for h in parse_drill(d)]


# ---------- Pin checks ----------


def component(conn):
    """PCB reference of a connector, where it differs from the documented one."""
    return conn.get("component", conn["ref"])


def pad_numbers(pin):
    """Pads of a documented pin: `pad` (one or a list), else the pin itself."""
    pads = pin.get("pad", pin["pin"])
    return [str(p) for p in (pads if isinstance(pads, list) else [pads])]


def check_pins(rev, board):
    """Compare documented pins with the copper. Returns a list of problems."""
    problems = []
    refs = {ref for ref, _ in board.pads}
    for conn in rev.get("connectors") or []:
        ref, pins = component(conn), conn.get("pins")
        if ref not in refs:
            problems.append(f"{ref}: no such component on the board")
            continue
        if not pins:
            continue
        listed = set()
        for p in pins:
            for n in pad_numbers(p):
                listed.add(n)
                where = f"{ref} pad {n} ({p['name']})"
                pad = board.pads.get((ref, n))
                if not pad:
                    problems.append(f"{where}: no such pad")
                    continue
                net = pad[2].rsplit("/", 1)[-1]
                if "net" in p:
                    ok = str(p["net"]) == net
                else:
                    name = p["name"]
                    ok = name in (net, net.lstrip("+")) or net in ALIASES.get(
                        name, ()
                    )
                if not ok:
                    problems.append(f"{where}: pad is on net {net or '(none)'}")
        missing = sorted(
            (
                n
                for (r, n), (_, _, net) in board.pads.items()
                if r == ref
                and n.isdigit()
                and n not in listed
                and not net.startswith("unconnected-")
            ),
            key=int,
        )
        if missing:
            problems.append(f"{ref}: undocumented pads {', '.join(missing)}")
    return problems


# ---------- Drawing ----------

SIZE = 440  # Longest board side, in figure units.
ROW, CHIP_H, CHIP_NUM, CHAR, TITLE = 25, 20, 24, 8.4, 24
STYLE = """
text{font:600 14px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.t{font:600 14px system-ui,sans-serif;fill:#27262b}
.m{font:400 13px system-ui,sans-serif;fill:#5c5962}
@media (prefers-color-scheme:dark){.t{fill:#e6e1e8}.m{fill:#a3a1a8}}
"""


def path_d(pts, close=False):
    d = "M" + "L".join(f"{num(x)} {num(y)}" for x, y in pts)
    return d + ("Z" if close else "")


def shapes_svg(x, y, shapes):
    """Flashed pad shape as SVG path data (gerber Y up -> SVG Y down)."""
    d = []
    for s in shapes:
        if s[0] == "circle":
            _, cx, cy, r = s
            if r:
                a, b = num(r), num(2 * r)
                d.append(
                    f"M{num(x + cx - r)} {num(y - cy)}"
                    f"a{a} {a} 0 1 0 {b} 0a{a} {a} 0 1 0 -{b} 0Z"
                )
            continue
        pts = [(x + px, y - py) for px, py in s[-1]]
        area = sum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1])
        )
        # Same winding as the circles, so overlaps never cancel out.
        pts = pts if area < 0 else pts[::-1]
        if s[0] == "poly":
            d.append(path_d(pts, True))
            continue
        rad, part = s[1], []
        for a, b in zip(pts, pts[1:] + pts[:1]):  # Offset edges, round corners.
            if (length := math.dist(a, b)) < 1e-6:
                continue
            nx = (b[1] - a[1]) / length * -rad
            ny = (b[0] - a[0]) / length * rad
            start = f"{num(a[0] + nx)} {num(a[1] + ny)}"
            part.append(
                f"A{num(rad)} {num(rad)} 0 0 0 {start}" if part else f"M{start}"
            )
            part.append(f"L{num(b[0] + nx)} {num(b[1] + ny)}")
        d.append("".join(part) + f"A{num(rad)} {num(rad)} 0 0 0 {part[0][1:]}Z")
    return "".join(d)


def board_transform(scale, ox, oy):
    return f"scale({num(scale)}) translate({num(-ox)} {num(-oy)})"


def board_svg(board, scale, ox, oy, bodies):
    out = []
    outline = "".join(path_d(p, True) for p in board.outline)
    holes = "".join(
        f'<path d="M{num(x0)} {num(y0)}L{num(x1)} {num(y1)}" '
        f'stroke-width="{num(d)}"/>'
        for d, x0, y0, x1, y1 in board.holes
    )
    out.append(
        f'<mask id="b" maskUnits="userSpaceOnUse" x="{num(ox)}" y="{num(oy)}" '
        f'width="{num(SIZE / scale)}" height="{num(SIZE / scale)}">'
        f'<path d="{outline}" fill="#fff" fill-rule="evenodd"/>'
        f'<g stroke="#000" stroke-linecap="round">{holes}</g></mask>'
    )
    out.append(
        f'<g transform="{board_transform(scale, ox, oy)}" ' 'mask="url(#b)">'
    )
    out.append(
        f'<path d="{outline}" fill="#23221c" fill-rule="evenodd" '
        'stroke="#77756a" stroke-width=".25"/>'
    )

    widths = {}
    for w, pts, _ in board.silk.strokes:
        widths.setdefault(w, []).append(path_d(pts))
    out.append(
        '<g fill="none" stroke="#d9d9d4" stroke-linecap="round" '
        'stroke-linejoin="round">'
    )
    for w in sorted(widths):
        out.append(f'<path stroke-width="{num(w)}" d="{"".join(widths[w])}"/>')
    out.append("</g>")
    regions = "".join(path_d(p, True) for p in board.silk.regions)
    out.append(f'<path d="{regions}" fill="#d9d9d4"/>')
    # Connector bodies cover the silkscreen under them, pads stay visible.
    if bodies:
        d = "".join(path_d(p, True) for p in bodies)
        out.append(f'<path d="{d}" fill="#4a4943"/>')

    # Mask openings show laminate, or plated copper where a pad sits in them.
    openings = "".join(
        shapes_svg(x, y, s) for x, y, s, _, _ in board.mask.flashes
    )
    openings += "".join(path_d(p, True) for p in board.mask.regions)
    out.append(f'<path d="{openings}" fill="#5d6148"/>')
    centres = {(round(f[0], 3), round(f[1], 3)) for f in board.mask.flashes}
    copper = "".join(
        shapes_svg(x, y, s)
        for x, y, s, _, _ in board.copper.flashes
        if (round(x, 3), round(y, 3)) in centres
    )
    out.append(f'<path d="{copper}" fill="#c8a432"/>')

    out.append("</g>")
    return out


class Block:
    """Labels of one connector (or one half of a split header) on one side.

    `rows` holds (pin, x, y, exit): pads in label order, top to bottom, where
    exit is the coordinate at which the leader leaves the connector.
    """

    def __init__(self, conn, rows, vertical):
        self.conn, self.rows, self.vertical = conn, rows, vertical
        self.title = f"{conn['ref']}: {conn['name']}"
        longest = max(len(str(p[0]["pin"])) for p in rows)
        self.num_w = max(CHIP_NUM, math.ceil(CHAR * longest + 7))
        self.width = max(
            max(self.chip_w(p[0]) for p in rows), CHAR * len(self.title)
        )
        self.height = TITLE + ROW * len(rows)
        self.x = self.y = 0.0  # Edge nearest the leaders, top of the block.
        self.xs, self.ys = [p[1] for p in rows], [p[2] for p in rows]
        self.centre = sum(p[3] if vertical else p[2] for p in rows) / len(rows)
        self.fixed = False

    def chip_w(self, pin):
        return self.num_w + 14 + CHAR * len(pin["name"])

    def choose_side(self, others, w, h):
        first, last = self.rows[0], self.rows[-1]
        if self.vertical:
            self.side = (
                "left" if sum(self.xs) / len(self.xs) < w / 2 else "right"
            )
            self.right = self.side == "right"
            # Behind another header the leaders would cross, so go over the top
            # or bottom edge instead.
            if any(
                o.vertical
                and (
                    min(o.xs) > max(self.xs)
                    if self.right
                    else max(o.xs) < min(self.xs)
                )
                and min(o.ys) <= max(self.ys)
                and min(self.ys) <= max(o.ys)
                for o in others
            ):
                self.side = "top" if self.centre < h / 2 else "bottom"
                self.right = True
            return
        ends = {
            "left": min(self.xs),
            "right": w - max(self.xs),
            "top": min(self.ys),
            "bottom": h - max(self.ys),
        }
        self.side = min(("top", "bottom", "left", "right"), key=ends.get)
        ascending = first[1] <= last[1]
        if self.side in ("top", "bottom"):
            # Labels sit where leaders do not cross and pin 1 reads first.
            self.right = ascending == (self.side == "top")
        else:
            # Row end on to the edge: the nearest pin leaves straight, the rest
            # step up or down.
            self.right = self.side == "right"
            self.fixed = True
            self.down = ascending != self.right

    def route(self, k, w):
        _, px, py, out = self.rows[k]
        ry = self.row_y(k)
        if not self.vertical:
            return [(px, py), (px, ry), (self.x, ry)]
        if self.side in ("top", "bottom"):
            step = k if self.side == "top" else len(self.rows) - 1 - k
            return [
                (px, py),
                (px + 14 * step, py),
                (px + 14 * step, ry),
                (self.x, ry),
            ]
        sign = 1 if self.right else -1
        pts = [(px, py)]
        if out != py:  # Inner row: slip between the pads of the outer row.
            pts.append((px + sign * abs(out - py), out))
        bend = w + 10 if self.right else -10
        return pts + [(bend, out), (self.x - sign * 8, ry), (self.x, ry)]

    def row_y(self, k):
        return self.y + TITLE + ROW * k + ROW / 2

    def rect(self):
        x0 = self.x if self.right else self.x - self.width
        return x0, self.y, x0 + self.width, self.y + self.height


def groups(values, tol):
    """Cluster sorted distinct values that are within tol of each other."""
    out = []
    for v in sorted(set(values)):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def make_blocks(conn, pads, scale, w):
    """Split a connector into label blocks by the shape of its pin rows."""
    ref = conn["ref"]
    pins = [(p, *pads[n][:2]) for p in conn["pins"] for n in pad_numbers(p)]
    columns = groups([p[1] for p in pins], 0.1 * scale)
    lines = groups([p[2] for p in pins], 0.1 * scale)
    if len(lines) == 1 and len(columns) > 1:
        return [Block(conn, [(*p, p[1]) for p in pins], False)]
    if len(columns) > 2:
        raise PinoutError(f"{ref}: unsupported pin arrangement")

    # Vertical rows. Columns far apart are separate headers (Uno-style), close
    # together they are one double-row header.
    split = len(columns) == 2 and columns[1][0] - columns[0][-1] > 5 * scale
    if len(columns) == 1 or split:
        return [
            Block(
                conn,
                sorted(
                    ((*p, p[2]) for p in pins if p[1] in c), key=lambda p: p[3]
                ),
                True,
            )
            for c in columns
        ]
    return [double_row(conn, pins, columns, w)]


def double_row(conn, pins, columns, w):
    """Double-row header at the edge: the inner row exits between the pads."""
    right = sum(p[1] for p in pins) / len(pins) >= w / 2
    inner = columns[0] if right else columns[1]
    half = (columns[1][0] - columns[0][0]) / 2
    # Exit on the side that keeps the documented pin order down the labels.
    pairs = [
        (a, b)
        for a in pins
        for b in pins
        if abs(a[2] - b[2]) < 1e-6 and a[1] in inner and b[1] not in inner
    ]
    inner_first = all(pins.index(a) < pins.index(b) for a, b in pairs)
    offset = -half if inner_first else half
    rows = [(*p, p[2] + (offset if p[1] in inner else 0)) for p in pins]
    return Block(conn, sorted(rows, key=lambda p: p[3]), True)


def place(blocks, w, h):
    for b in blocks:
        b.choose_side([o for o in blocks if o is not b], w, h)
    for side in ("left", "right"):
        column = sorted(
            (b for b in blocks if b.side == side), key=lambda b: b.centre
        )
        for b in column:
            b.x = -44 if side == "left" else w + 44
            if b.fixed:
                if not b.down:
                    b.rows.reverse()
                near = 0 if b.down else len(b.rows) - 1
                b.y = b.rows[near][2] - TITLE - ROW * near - ROW / 2
        column = [b for b in column if not b.fixed]
        gap = 14
        y = -math.inf
        for b in column:
            b.y = y = max(b.centre - TITLE - (b.height - TITLE) / 2, y)
            y += b.height + gap
        # Share any push-down between both ends of the column.
        if column:
            wanted = [b.centre - TITLE - (b.height - TITLE) / 2 for b in column]
            shift = sum(b.y - t for b, t in zip(column, wanted)) / len(column)
            for b in column:
                b.y -= shift
    for b in blocks:
        if b.side in ("top", "bottom"):
            reach = 14 * (len(b.rows) - 1) if b.vertical else 0
            b.x = max(b.xs) + reach + 18 if b.right else min(b.xs) - 18
            b.y = -14 - b.height if b.side == "top" else h + 10
    rects = [(b, b.rect()) for b in blocks]
    for i, (a, ra) in enumerate(rects):
        for b, rb in rects[i + 1 :]:
            if (
                ra[0] < rb[2]
                and rb[0] < ra[2]
                and ra[1] < rb[3]
                and rb[1] < ra[3]
            ):
                raise PinoutError(
                    f"labels of {a.conn['ref']} and " f"{b.conn['ref']} overlap"
                )


def block_svg(b, w, scale, ox, oy):
    halo, lines, chips = [], [], []
    for k, (p, px, py, _) in enumerate(b.rows):
        if p["type"] not in TYPES:
            raise PinoutError(f"{b.conn['ref']}: unknown pin type {p['type']}")
        colour, ry = TYPES[p["type"]][1], b.row_y(k)
        pts = b.route(k, w)
        halo.append(path_d([(x / scale + ox, y / scale + oy) for x, y in pts]))
        lines.append(
            f'<path d="{path_d(pts)}" fill="none" stroke="{colour}" '
            f'stroke-width="2" stroke-linejoin="round"/>'
            f'<circle cx="{num(px)}" cy="{num(py)}" r="4" '
            f'fill="{colour}" stroke="#fff" stroke-width="1.5"/>'
        )
        cw, nw = b.chip_w(p), b.num_w
        x0 = b.x if b.right else b.x - cw
        nx = x0 if b.right else x0 + cw - nw
        tx = x0 + nw + 7 if b.right else x0 + 7
        top = ry - CHIP_H / 2
        chips.append(
            f'<rect x="{num(x0)}" y="{num(top)}" width="{num(cw)}" '
            f'height="{CHIP_H}" rx="4" fill="{colour}"/>'
            f'<rect x="{num(nx + 2)}" y="{num(top + 2)}" width="{nw - 4}" '
            f'height="{CHIP_H - 4}" rx="2.5" fill="#fff"/>'
            f'<text x="{num(nx + nw / 2)}" y="{num(ry + 5)}" '
            f'text-anchor="middle" fill="{colour}">{escape(str(p["pin"]))}</text>'
            f'<text x="{num(tx)}" y="{num(ry + 5)}" fill="#fff">'
            f'{escape(p["name"])}</text>'
        )
    anchor = "start" if b.right else "end"
    chips.append(
        f'<text class="t" x="{num(b.x)}" y="{num(b.y + 16)}" '
        f'text-anchor="{anchor}">{escape(b.title)}</text>'
    )
    # In board coordinates, so the mask clips it to the board outline.
    return [
        f'<g transform="{board_transform(scale, ox, oy)}" mask="url(#b)">'
        f'<path d="{"".join(halo)}" fill="none" stroke="#23221c" '
        f'stroke-width="{num(4 / scale)}"/></g>',
        *lines,
        *chips,
    ]


def figure(title, rev, board):
    board.load_art()
    pts = [p for loop in board.outline for p in loop]
    ox, oy = min(p[0] for p in pts), min(p[1] for p in pts)
    bw, bh = max(p[0] for p in pts) - ox, max(p[1] for p in pts) - oy
    scale = SIZE / max(bw, bh)
    w, h = bw * scale, bh * scale

    refs = [component(c) for c in rev["connectors"]]
    bodies = [
        loop
        for ref in refs
        for loop in chain(
            [s[1] for s in board.courtyard.strokes if s[2] == ref]
        )
    ]
    body = board_svg(board, scale, ox, oy, bodies)
    for loop in bodies:
        loop = [((x - ox) * scale, (y - oy) * scale) for x, y in loop]
        body.append(
            f'<path d="{path_d(loop, True)}" fill="none" stroke="#fff" '
            'stroke-opacity=".75" stroke-width="1.5" '
            'stroke-dasharray="5 3"/>'
        )
    blocks = []
    for conn in rev["connectors"]:
        ref = component(conn)
        pads = {
            n: ((x - ox) * scale, (y - oy) * scale, net)
            for (r, n), (x, y, net) in board.pads.items()
            if r == ref
        }
        if not any(r == ref for r, _ in board.top_pins):
            raise PinoutError(f"{ref}: bottom side connectors are unsupported")
        if conn.get("pins"):
            blocks += make_blocks(conn, pads, scale, w)
        else:
            cx = sum(p[0] for p in pads.values()) / len(pads)
            cy = sum(p[1] for p in pads.values()) / len(pads)
            tw = CHAR * len(ref) + 12
            body.append(
                f'<rect x="{num(cx - tw / 2)}" y="{num(cy - 10)}" '
                f'width="{num(tw)}" height="20" rx="4" fill="#fff"/>'
                f'<text x="{num(cx)}" y="{num(cy + 5)}" '
                f'text-anchor="middle" fill="#27262b">{escape(ref)}</text>'
            )
    place(blocks, w, h)
    for b in blocks:
        body += block_svg(b, w, scale, ox, oy)

    rects = [b.rect() for b in blocks] + [(0, 0, w, h)]
    x0, y0 = min(r[0] for r in rects), min(r[1] for r in rects)
    x1, y1 = max(r[2] for r in rects), max(r[3] for r in rects)

    # Legend, centred under everything else.
    used = {p["type"] for c in rev["connectors"] for p in c.get("pins") or []}
    items = [TYPES[t] for t in TYPES if t in used]
    widths = [22 + 7.5 * len(text) + 14 for text, _ in items]
    x = (x0 + x1) / 2 - (sum(widths) + 70) / 2
    y1 += 34
    body.append(
        f'<text class="m" x="{num(x)}" y="{num(y1 - 4)}">Top view</text>'
    )
    x += 78
    for (text, colour), width in zip(items, widths):
        body.append(
            f'<rect x="{num(x)}" y="{num(y1 - 15)}" width="13" '
            f'height="13" rx="3" fill="{colour}"/><text class="m" '
            f'x="{num(x + 18)}" y="{num(y1 - 4)}">{text}</text>'
        )
        x += width

    pad = 10
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    vw, vh = x1 - x0, y1 - y0
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{num(vw)}" '
            f'height="{num(vh)}" viewBox="{num(x0)} {num(y0)} {num(vw)} {num(vh)}" '
            'role="img">',
            "<!-- Generated by _tools/pinout/generate.py. Do not edit. -->",
            f"<title>{escape(title)}</title>",
            f"<style>{STYLE}</style>",
            *body,
            "</svg>",
            "",
        ]
    )


# ---------- Command line ----------


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "only", nargs="*", help="products to process (default: all)"
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="write nothing, fail if a figure is out of date",
    )
    args = ap.parse_args()

    failed = False
    found = set()
    for data in sorted((ROOT / "_data/products").glob("*/rev_*.yml")):
        product = data.parent.name
        if args.only and product not in args.only:
            continue
        found.add(product)
        rev = yaml.safe_load(data.read_text(encoding="utf-8"))
        label = f"{product} {rev['slug']}"
        assets = ROOT / "products" / product / rev["slug"] / "assets"
        gerbers = [
            d["file"]
            for d in rev.get("downloads") or []
            if d["label"] == "Gerbers"
        ]
        name = rev.get("pinout_figure")
        if not gerbers:
            print(f"SKIP  {label}: no gerbers")
            failed |= bool(name)
            continue
        try:
            board = Board(assets / gerbers[0])
            problems = check_pins(rev, board)
            if problems:
                raise PinoutError("\n      ".join(problems))
            if not name:
                print(f"OK    {label}: pins match, no figure requested")
                continue
            info = yaml.safe_load(
                (data.parent / "product.yml").read_text(encoding="utf-8")
            )
            svg = figure(
                f"{info['name']} {rev['name']} connector pinout", rev, board
            )
            target = assets / name
            if args.check:
                current = (
                    target.read_text(encoding="utf-8")
                    if target.exists()
                    else None
                )
                if current != svg:
                    raise PinoutError(f"{name} is out of date, run generate.py")
            else:
                target.write_bytes(svg.encode("utf-8"))
            print(f"OK    {label}: {name}")
        except PinoutError as e:
            failed = True
            print(f"FAIL  {label}: {e}")
    if unknown := set(args.only) - found:
        failed = True
        print(f"FAIL  unknown products: {', '.join(sorted(unknown))}")
    return failed


if __name__ == "__main__":
    sys.exit(main())
