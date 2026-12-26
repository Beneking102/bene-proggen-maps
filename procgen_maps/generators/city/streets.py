"""Street network construction from raw layout segments, and road mesh building.

`build_street_graph` is pure Python: it merges the layout's segments into
a node/edge graph and classifies intersections by node degree. A bent
street is a chain of edges; `StreetGraph.streets` joins them again, from
one junction to the next, and everything that runs along a street (the
mesh, paint, lamps, trees, cars, signs) walks along those.
`build_street_meshes` is the bpy build step: the whole street network as
ONE mesh object (v0.12.0; it used to be one object per edge and per
intersection, ~1,100 objects for a Metropole) - per edge an asphalt strip
(width by street class) plus a raised sidewalk with a curb on each side,
per node an asphalt fan and the sidewalk corner pieces, two material
slots. The road width/lane count the asphalt shader needs are per-face
float attributes (`procgen_maps_road_width` / `procgen_maps_road_lanes`)
instead of per-object custom properties. Terrain-follow samples
`generators.terrain.sample_world_height` directly rather than ray-casting
against the generated mesh, for speed and to avoid depsgraph-ordering
issues.

Every road strip carries two UV maps in *meters* (materials/road_mat.py
reads them to paint lane lines, crosswalks and paving joints without any
texture files): `ProcgenMaps_Road` = (distance along, signed distance
across) and `ProcgenMaps_RoadEnds` = (distance to the start node,
distance to the end node) minus the intersection fan radius, or a large
sentinel at ends that are not intersections, so zebra crossings only
appear where streets actually cross.
"""
import bisect
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import numpy as np

from ...utils import polygon as poly
from .layout import StreetSegment
from .setback import SIDEWALK_WIDTH

_SNAP_TOLERANCE = 0.5  # meters; merges near-identical endpoints from overlapping block-perimeter segments
_MAX_ROAD_SEGMENT_LENGTH = 3.0   # meters; strips are chopped into chunks this size at most so they follow the terrain (see _build_road_strip)

STREETS_PREFIX = "ProcgenMaps_Street"
MARKINGS_OBJECT_NAME = "ProcgenMaps_StreetMarkings"
STREET_NETWORK_OBJECT_NAME = f"{STREETS_PREFIX}_Network"
ROAD_WIDTH_ATTRIBUTE = "procgen_maps_road_width"   # per-face float: asphalt width in meters (0 on sidewalks/fans)
ROAD_LANES_ATTRIBUTE = "procgen_maps_road_lanes"   # per-face float: 1 = local, 2 = arterial (0 on sidewalks/fans)

CURB_HEIGHT = 0.12            # meters the sidewalk surface sits above the asphalt
ROAD_LIFT = 0.05              # meters above terrain, avoids z-fighting with the ground
FAN_LIFT = 0.01               # meters an intersection fan sits above the strips it covers (coplanar = z-fighting)
_MAX_REACH = 3.2              # times half the street's width; streets at an acute angle overlap instead of getting a crossing this long
SIDEWALK_SKIRT = 0.6          # meters the sidewalk's outer edge extends down into the ground (hides the road-bed step)
COUNTRY_SHOULDER = 2.2        # meters of sunk ground beside a country road's asphalt (no sidewalk; the grass verge covers it)
COUNTRY_VERGE_WIDTH = 3.0     # meters the grass verge reaches out from the asphalt edge ...
COUNTRY_VERGE_SINK = 0.3      # ... ending this far *below* the heightfield, so it disappears into the ground
VERGE_SLOT = 2                # material slot of the verge faces (the terrain material; validation skips them)
_SIDEWALK_MIN_LENGTH = 1.0    # meters; shorter leftover sidewalk pieces (tiny blocks) are skipped


@dataclass
class Street:
    """The way from one junction (or dead end) to the next: the nodes along
    it, the indices of its edges and its class."""
    nodes: List[int]
    edges: List[int]
    street_class: str


@dataclass
class StreetGraph:
    """Nodes (points), edges (node pair + class) and per-node degree of the street network."""
    nodes: List[Tuple[float, float]] = field(default_factory=list)
    edges: List[Tuple[int, int, str]] = field(default_factory=list)  # (node_a, node_b, street_class)
    node_degree: Dict[int, int] = field(default_factory=dict)

    @property
    def streets(self) -> List[Street]:
        """The edges joined into streets."""
        if getattr(self, "_streets", None) is None:
            self._streets = join_streets(self)
        return self._streets

    @property
    def bends(self) -> set:
        """Nodes inside a street: no junction, just a point of its curve."""
        return {node for street in self.streets for node in street.nodes[1:-1]}

    def path(self, street: Street) -> List[Tuple[float, float]]:
        """The street's polyline."""
        return [self.nodes[node] for node in street.nodes]


_MAX_BEND = math.radians(40.0)        # a sharper corner between two streets is built like a junction


def join_streets(graph: StreetGraph) -> List[Street]:
    """Chains of edges of one class through nodes where nothing else meets
    and the street bends by less than `_MAX_BEND`. Pure Python."""
    incident = defaultdict(list)
    for index, (a, b, _cls) in enumerate(graph.edges):
        incident[a].append(index)
        incident[b].append(index)

    def onward(node, index):
        """The edge that continues edge `index` past `node`, or None."""
        others = incident[node]
        if len(others) != 2:
            return None
        other = others[0] if others[1] == index else others[1]
        if graph.edges[other][2] != graph.edges[index][2]:
            return None
        far = [n for e in (index, other) for n in graph.edges[e][:2] if n != node]
        (x, y), (ax, ay), (bx, by) = graph.nodes[node], graph.nodes[far[0]], graph.nodes[far[1]]
        turn = math.atan2(by - y, bx - x) - math.atan2(y - ay, x - ax)
        return other if abs(math.remainder(turn, math.tau)) < _MAX_BEND else None

    streets, used = [], set()
    starts = [(index, node) for index, edge in enumerate(graph.edges) for node in edge[:2] if onward(node, index) is None]
    starts += [(index, edge[0]) for index, edge in enumerate(graph.edges)]        # what is left are closed loops
    for index, node in starts:
        if index in used:
            continue
        nodes, edges = [node], []
        while index is not None and index not in used:
            used.add(index)
            edges.append(index)
            a, b, _cls = graph.edges[index]
            node = b if node == a else a
            nodes.append(node)
            index = onward(node, index)
        streets.append(Street(nodes, edges, graph.edges[edges[0]][2]))
    return streets


def _snap(point: Tuple[float, float]) -> Tuple[float, float]:
    return (round(point[0] / _SNAP_TOLERANCE) * _SNAP_TOLERANCE,
            round(point[1] / _SNAP_TOLERANCE) * _SNAP_TOLERANCE)


def build_street_graph(segments: List[StreetSegment]) -> StreetGraph:
    """Merge ends that lie within _SNAP_TOLERANCE and drop doubled segments."""
    node_index: Dict[Tuple[float, float], int] = {}
    nodes: List[Tuple[float, float]] = []

    def node_id(point):
        """The node index of a point, creating the node on first use."""
        key = _snap(point)
        if key not in node_index:
            node_index[key] = len(nodes)
            nodes.append(tuple(point))
        return node_index[key]

    edge_class: Dict[Tuple[int, int], str] = {}
    for seg in segments:
        a, b = node_id(seg.start), node_id(seg.end)
        if a == b:
            continue
        key = (a, b) if a < b else (b, a)
        if key in edge_class and (edge_class[key] == "arterial" or seg.street_class == "local"):
            continue
        edge_class[key] = seg.street_class

    degree: Dict[int, int] = defaultdict(int)
    edges = []
    for (a, b), street_class in edge_class.items():
        edges.append((a, b, street_class))
        degree[a] += 1
        degree[b] += 1

    return StreetGraph(nodes=nodes, edges=edges, node_degree=dict(degree))


def node_fan_radii(graph: StreetGraph, preset) -> Dict[int, float]:
    """How far (meters) the asphalt of every crossing reaches into its streets:
    half the widest street meeting there, and where streets cross at an angle
    as far as their curbs take to meet. Pure Python, unit-tested."""
    radii: Dict[int, float] = {}
    for (a, b, street_class) in graph.edges:
        width = preset.street_width_arterial if street_class == "arterial" else preset.street_width_local
        for node in (a, b):
            radii[node] = max(radii.get(node, 0.0), width / 2.0)
    half_widths = dict(radii)
    for _round in range(2):                       # a street is straight as far as its crossing reaches, so its direction depends on it
        for node, outgoing in _outgoing(graph, [street_ribbon(graph, street, radii) for street in graph.streets], preset).items():
            reach, half = _curb_reach(outgoing), half_widths[node]
            skewed = reach > half - 0.02 and abs(reach - half) > 1e-5
            radii[node] = reach + 0.15 if skewed and reach < _MAX_REACH * half else half
    return radii


def _outgoing(graph, ribbons, preset):
    """node -> [(direction, half width)] of the streets leaving it."""
    found = defaultdict(list)
    for street, ribbon in zip(graph.streets, ribbons):
        half = _edge_half_width(street.street_class, preset)
        if not ribbon.closed or graph.node_degree[street.nodes[0]] > 2:
            dx, dy = ribbon.direction(ribbon.length)
            found[street.nodes[0]].append((ribbon.direction(0.0), half))
            found[street.nodes[-1]].append(((-dx, -dy), half))
    return found


def _curb_reach(outgoing) -> float:
    """Meters from the node to where the curbs of neighbouring streets have met."""
    ordered = sorted(outgoing, key=lambda item: math.atan2(item[0][1], item[0][0]))
    reach = 0.0
    for ((ax, ay), h1), ((bx, by), h2) in zip(ordered, ordered[1:] + ordered[:1]):
        sine, cosine = ax * by - ay * bx, ax * bx + ay * by
        if len(ordered) > 1 and sine > 0.02:
            reach = max(reach, (h2 + h1 * cosine) / sine, (h1 + h2 * cosine) / sine)
    return reach


def sidewalk_trim(node_degree: int, fan_radius: float) -> float:
    """How far (meters) a strip's sidewalk stops short of the node at that
    end: at any node another street meets (degree >= 2, i.e. a corner or
    an intersection) the sidewalk must clear the crossing street's own
    half width plus its sidewalk, otherwise it would run straight across
    that street's asphalt. A dead end (degree 1) keeps its sidewalk to the
    very end. Pure Python, unit-tested."""
    if node_degree <= 1:
        return 0.0
    return fan_radius + SIDEWALK_WIDTH


def _edge_half_width(street_class, preset):
    return (preset.street_width_arterial if street_class == "arterial" else preset.street_width_local) / 2.0


def _line_intersection(p, d, q, e):
    """Intersection of the lines p + s*d and q + t*e (2-D), or None if parallel."""
    denominator = d[0] * e[1] - d[1] * e[0]
    if abs(denominator) < 1e-9:
        return None
    s = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / denominator
    return (p[0] + d[0] * s, p[1] + d[1] * s)


def corner_sidewalk_paths(node, outgoing, fan_radius, arc_segments=6):
    """Sidewalk pieces that close the gaps between the trimmed sidewalk
    strips meeting at a node. `outgoing` is [(direction (unit dx, dy),
    half_width), ...] for every edge leaving `node`.

    Each strip stops `sidewalk_trim` short of the node, so without these
    pieces every 90-degree corner lost a sidewalk-width square of pavement
    (grass showing between the two curbs), a straight-through node lost a
    2 x trim long stretch, and the outside of a bend had nothing at all.

    Returns one (inner_path, outer_path) pair per wedge between two
    angularly consecutive edges - polylines of equal length that
    _build_node_mesh zips into curb + slab quads. The inner path runs
    along the asphalt edge: strip end -> asphalt corner -> strip end for a
    convex wedge, straight across for a 180-degree wedge, and an arc
    around the node for a reflex wedge (the outside of a bend). Pure
    Python, unit-tested."""
    if len(outgoing) < 2:
        return []
    trim = fan_radius + SIDEWALK_WIDTH
    ordered = sorted(outgoing, key=lambda item: math.atan2(item[0][1], item[0][0]))
    pieces = []
    for i, (d1, h1) in enumerate(ordered):
        d2, h2 = ordered[(i + 1) % len(ordered)]
        n1 = (-d1[1], d1[0])          # left of d1: faces the next edge counter-clockwise
        n2 = (d2[1], -d2[0])          # right of d2: faces back toward d1
        inner1 = (node[0] + d1[0] * trim + n1[0] * h1, node[1] + d1[1] * trim + n1[1] * h1)
        outer1 = (node[0] + d1[0] * trim + n1[0] * (h1 + SIDEWALK_WIDTH),
                  node[1] + d1[1] * trim + n1[1] * (h1 + SIDEWALK_WIDTH))
        inner2 = (node[0] + d2[0] * trim + n2[0] * h2, node[1] + d2[1] * trim + n2[1] * h2)
        outer2 = (node[0] + d2[0] * trim + n2[0] * (h2 + SIDEWALK_WIDTH),
                  node[1] + d2[1] * trim + n2[1] * (h2 + SIDEWALK_WIDTH))
        wedge = (math.atan2(d2[1], d2[0]) - math.atan2(d1[1], d1[0])) % (2 * math.pi)
        if abs(wedge - math.pi) < math.radians(3):
            pieces.append(([inner1, inner2], [outer1, outer2]))
        elif wedge < math.pi:
            corner = _line_intersection(inner1, d1, inner2, d2)
            outer_corner = _line_intersection(outer1, d1, outer2, d2)
            if corner is None or outer_corner is None:
                pieces.append(([inner1, inner2], [outer1, outer2]))
            else:
                pieces.append(([inner1, corner, inner2], [outer1, outer_corner, outer2]))
        else:
            # Reflex wedge (outside of a bend): follow strip 1's curb back
            # to the node, sweep around the asphalt fan, then out along
            # strip 2's curb, so the pavement hugs the asphalt with no
            # grass wedge between them.
            inner = [inner1, (node[0] + n1[0] * fan_radius, node[1] + n1[1] * fan_radius)]
            outer = [outer1, (node[0] + n1[0] * (fan_radius + SIDEWALK_WIDTH),
                              node[1] + n1[1] * (fan_radius + SIDEWALK_WIDTH))]
            start = math.atan2(n1[1], n1[0])
            sweep = (math.atan2(n2[1], n2[0]) - start) % (2 * math.pi)
            for k in range(1, arc_segments):
                angle = start + sweep * k / arc_segments
                inner.append((node[0] + math.cos(angle) * fan_radius, node[1] + math.sin(angle) * fan_radius))
                outer.append((node[0] + math.cos(angle) * (fan_radius + SIDEWALK_WIDTH),
                              node[1] + math.sin(angle) * (fan_radius + SIDEWALK_WIDTH)))
            inner.append((node[0] + n2[0] * fan_radius, node[1] + n2[1] * fan_radius))
            outer.append((node[0] + n2[0] * (fan_radius + SIDEWALK_WIDTH),
                          node[1] + n2[1] * (fan_radius + SIDEWALK_WIDTH)))
            inner.append(inner2)
            outer.append(outer2)
            pieces.append((inner, outer))
    return pieces


def intersection_outline(node, outgoing, fan_radius):
    """The asphalt of a crossing or bend as one polygon around `node`:
    [(point, mouth)], counter-clockwise. A `mouth` point starts the edge
    shared with the end of a street strip (cut off at `fan_radius`); the
    rest runs along the curbs of corner_sidewalk_paths. None where streets
    meet at such an acute angle that their strips still overlap at
    `fan_radius` - those keep an overlapping fan. Pure Python."""
    if len(outgoing) < 2:
        return None
    ordered = sorted(outgoing, key=lambda item: math.atan2(item[0][1], item[0][0]))
    outline = []

    def add(point, mouth=False):
        if outline and math.dist(outline[-1][0], point) < 1e-4:
            outline.pop()
        outline.append((point, mouth))

    for (d, half), (inner, _outer) in zip(ordered, corner_sidewalk_paths(node, outgoing, fan_radius)):
        x, y = node[0] + d[0] * fan_radius, node[1] + d[1] * fan_radius
        add((x + d[1] * half, y - d[0] * half), True)
        add((x - d[1] * half, y + d[0] * half))
        for point in inner[1:-1]:
            add(point)
    if math.dist(outline[0][0], outline[-1][0]) < 1e-4:
        outline.pop()
    angles = [math.atan2(p[1] - node[1], p[0] - node[0]) for p, _mouth in outline]
    steps = [(b - a) % (2.0 * math.pi) for a, b in zip(angles, angles[1:] + angles[:1])]
    if min(steps) < 1e-3 or max(steps) > math.pi * 0.98 or abs(sum(steps) - 2.0 * math.pi) > 1e-6:
        return None      # not star-shaped around the node
    return outline


def _refine(points, limit=None):
    """Indices and fractions that split a polyline into pieces of at most `limit` meters: [(k, t)]."""
    limit = limit or _MAX_ROAD_SEGMENT_LENGTH
    result = []
    for k, (p, q) in enumerate(zip(points, points[1:])):
        pieces = max(1, math.ceil(math.dist(p, q) / limit - 1e-6))
        result += [(k, i / pieces) for i in range(pieces)]
    return result + [(len(points) - 2, 1.0)]


def _along(points, k, t):
    (ax, ay), (bx, by) = points[k], points[k + 1]
    return (ax + (bx - ax) * t, ay + (by - ay) * t)


def road_corridors(graph: StreetGraph, preset):
    """(ax, ay, bx, by, half_width) per edge, half_width covering asphalt plus
    both sidewalks - the ground footprint every street object occupies
    (a country road has no sidewalks: asphalt plus its skirt).
    generators/terrain.py's lower_terrain_under_corridors uses it so the
    terrain mesh never pokes through the road surface."""
    return [(graph.nodes[a][0], graph.nodes[a][1], graph.nodes[b][0], graph.nodes[b][1],
             _edge_half_width(street_class, preset) + (COUNTRY_SHOULDER if street_class == "country" else SIDEWALK_WIDTH))
            for (a, b, street_class) in graph.edges]


def node_corridor_discs(graph: StreetGraph, preset):
    """(cx, cy, radius) per junction and corner: the pavement there reaches
    fan_radius + 2 x SIDEWALK_WIDTH around the node, and the outside of a
    corner sweeps a full arc of that radius."""
    radii, bends = node_fan_radii(graph, preset), graph.bends
    return [(graph.nodes[n][0], graph.nodes[n][1], (radii[n] + SIDEWALK_WIDTH) * math.sqrt(2.0))
            for n, degree in graph.node_degree.items() if degree >= 2 and n not in bends]


class Ribbon:
    """A street's own coordinates: meters `along` its middle and meters
    `across` to its left. Bends are mitred, so lines at any distance from
    the middle stay parallel. Near both ends the street is straight for
    `leads` meters, which is what the junctions are built for."""

    def __init__(self, points, leads=(0.0, 0.0)):
        path = poly.Path(points)
        lead_a, lead_b = (min(lead, path.length * 0.45) for lead in leads)
        first, last = lead_a, path.length - lead_b
        middle = [(at, p) for at, p in zip(path.starts, path.points) if first + 1.0 < at < last - 1.0]
        self.points = [path.points[0]] + ([path.at(first)[:2]] if lead_a else []) + [p for _at, p in middle] \
            + ([path.at(last)[:2]] if lead_b else []) + [path.points[-1]]
        self.points = [p for i, p in enumerate(self.points) if i == 0 or math.dist(p, self.points[i - 1]) > 1e-6]
        self.starts = poly.Path(self.points).starts
        self.length = self.starts[-1]
        self.mitres = [(q[0] - p[0], q[1] - p[1]) for p, q in zip(self.points, poly.offset_path(self.points, 1.0))]
        self.closed = len(self.points) > 3 and math.dist(self.points[0], self.points[-1]) < 1e-6
        if self.closed:                 # both ends share the mitre of the bend between them
            wrapped = poly.offset_path([self.points[-2]] + self.points[:2], 1.0)[1]
            self.mitres[0] = self.mitres[-1] = (wrapped[0] - self.points[0][0], wrapped[1] - self.points[0][1])

    def point(self, along, across=0.0):
        """The map position."""
        i = min(max(bisect.bisect_right(self.starts, along) - 1, 0), len(self.points) - 2)
        t = (along - self.starts[i]) / (self.starts[i + 1] - self.starts[i])
        (ax, ay), (bx, by), (mx, my), (nx, ny) = self.points[i], self.points[i + 1], self.mitres[i], self.mitres[i + 1]
        ax, ay, bx, by = ax + mx * across, ay + my * across, bx + nx * across, by + ny * across
        return ax + (bx - ax) * t, ay + (by - ay) * t

    def direction(self, along):
        """Unit vector of the driving direction."""
        i = min(max(bisect.bisect_right(self.starts, along) - 1, 0), len(self.points) - 2)
        (ax, ay), (bx, by) = self.points[i], self.points[i + 1]
        length = self.starts[i + 1] - self.starts[i]
        return (bx - ax) / length, (by - ay) / length

    def stations(self, begin, finish):
        """Distances from `begin` to `finish`, at every bend and at most
        _MAX_ROAD_SEGMENT_LENGTH apart: where the mesh has vertices."""
        marks = [begin] + [at for at in self.starts if begin + 0.05 < at < finish - 0.05] + [finish]
        result = []
        for a, b in zip(marks, marks[1:]):
            count = max(1, math.ceil((b - a) / _MAX_ROAD_SEGMENT_LENGTH - 1e-6))
            result += [a + (b - a) * i / count for i in range(count)]
        return result + [finish]


def street_ribbon(graph: StreetGraph, street: Street, radii) -> Ribbon:
    """The Ribbon of a street, straight where its junctions reach."""
    leads = [sidewalk_trim(graph.node_degree.get(node, 0), radii[node]) for node in (street.nodes[0], street.nodes[-1])]
    return Ribbon(graph.path(street), [lead + 0.5 if lead else 0.0 for lead in leads])


def straight_nodes(graph: StreetGraph):
    """Nodes where exactly two collinear streets meet: the strips join there without a fan."""
    directions = defaultdict(list)
    for a, b, _street_class in graph.edges:
        (ax, ay), (bx, by) = graph.nodes[a], graph.nodes[b]
        length = math.hypot(bx - ax, by - ay) or 1.0
        dx, dy = (bx - ax) / length, (by - ay) / length
        directions[a].append((dx, dy))
        directions[b].append((-dx, -dy))
    return {node for node, found in directions.items()
            if len(found) == 2 and abs(found[0][0] * found[1][0] + found[0][1] * found[1][1] + 1.0) < 1e-3}


def build_street_meshes(graph: StreetGraph, preset, terrain_params=None, collection=None):
    """Build the whole street network (asphalt strips + sidewalks/curbs per
    edge, fans + sidewalk corners per node) into one mesh object. Returns
    the created objects (a one-element list)."""
    import bpy

    from .. import terrain as terrain_gen
    from ...materials import road_mat

    def height_at(_x, _y):
        # Every vertex lies a fixed distance above the ground at its own
        # position, so _RoadMeshData.drape adds the ground for all at once.
        return ROAD_LIFT

    from ...materials import terrain_mat

    asphalt = road_mat.get_or_create_road_material()
    sidewalk = road_mat.get_or_create_sidewalk_material()
    # Country-road verges wear the terrain material so they blend into
    # whatever ground they lie on (it shades by world position).
    verge = terrain_mat.get_or_create_terrain_material()
    fan_radius_by_node = node_fan_radii(graph, preset)
    height_fn = (lambda x, y: terrain_gen.sample_world_height(x, y, terrain_params)) if terrain_params is not None else None
    data = _RoadMeshData()
    markings = _MarkingMeshData()

    ribbons = [street_ribbon(graph, street, fan_radius_by_node) for street in graph.streets]
    outgoing_by_node = _outgoing(graph, ribbons, preset)
    country_nodes = defaultdict(lambda: True)   # True while every street at the node is a country road
    for street in graph.streets:
        for node in (street.nodes[0], street.nodes[-1]):
            country_nodes[node] &= street.street_class == "country"

    straight = straight_nodes(graph)
    outlines = {}        # node -> its asphalt polygon; the strips of these nodes end at the fan radius
    for node, outgoing in outgoing_by_node.items():
        if len(outgoing) >= 2 and node not in straight and not country_nodes[node]:
            outline = intersection_outline(graph.nodes[node], outgoing, fan_radius_by_node[node])
            if outline is not None:
                outlines[node] = outline
    ends = [(street.nodes[0], street.nodes[-1]) for street in graph.streets]
    for (a, b), ribbon in zip(ends, ribbons):
        # Two crossings closer than their radii: nothing would be left of the street between them.
        if a in outlines and b in outlines and ribbon.length < fan_radius_by_node[a] + fan_radius_by_node[b] + 1.0:
            outlines.pop(a), outlines.pop(b, None)
    strip_trims = [(fan_radius_by_node[a] if a in outlines else 0.0, fan_radius_by_node[b] if b in outlines else 0.0)
                   for a, b in ends]
    stations = [ribbon.stations(trims[0], ribbon.length - trims[1]) for ribbon, trims in zip(ribbons, strip_trims)]
    edge_heights = _edge_height_profiles(graph, preset, height_fn, ribbons, stations)

    for index, (street, ribbon, (a, b)) in enumerate(zip(graph.streets, ribbons, ends)):
        arterial = street.street_class == "arterial"
        width = preset.street_width_arterial if arterial else preset.street_width_local
        degree_a, degree_b = (graph.node_degree.get(node, 0) for node in (a, b))
        if ribbon.closed and degree_a == 2:
            degree_a = degree_b = 0             # a ring that nothing else joins
        radius_a, radius_b = fan_radius_by_node[a], fan_radius_by_node[b]
        _build_road_strip(
            data, ribbon, stations[index], width, height_at,
            crosswalk_ends=(degree_a >= 3, degree_b >= 3), fan_radii=(radius_a, radius_b),
            sidewalk_trims=(sidewalk_trim(degree_a, radius_a), sidewalk_trim(degree_b, radius_b)),
            lanes=2.0 if arterial else 1.0, with_sidewalks=street.street_class != "country")
        if street.street_class != "country":
            _build_markings(markings, ribbon, stations[index], width,
                            crosswalk_ends=(degree_a >= 3, degree_b >= 3),
                            line_trims=(0.0 if degree_a < 2 or a in straight else radius_a,
                                        0.0 if degree_b < 2 or b in straight else radius_b),
                            fan_radii=(radius_a, radius_b), lanes=2.0 if arterial else 1.0,
                            edge_heights=edge_heights[index])

    for node_index, outgoing in outgoing_by_node.items():
        if len(outgoing) < 2:
            continue
        if country_nodes[node_index]:
            # A sharp bend of the country road: the asphalt fan plus a verge ring, no sidewalk corners.
            _build_node_mesh(data, graph.nodes[node_index], fan_radius_by_node[node_index], [], height_at,
                             with_fan=True, verge=True)
            continue
        # Asphalt for every crossing and every corner; a straight-through
        # node (two collinear edges) needs none, its strips already meet.
        _build_node_mesh(data, graph.nodes[node_index], fan_radius_by_node[node_index], outgoing, height_at,
                         with_fan=node_index not in straight, outline=outlines.get(node_index))

    if height_fn is not None:
        data.drape(height_fn)
    mesh = data.to_mesh(STREET_NETWORK_OBJECT_NAME, (asphalt, sidewalk, verge))
    obj = bpy.data.objects.new(STREET_NETWORK_OBJECT_NAME, mesh)
    obj["procgen_maps_street_class"] = "network"
    obj["procgen_maps_street_edges"] = len(graph.streets)
    obj["procgen_maps_street_nodes"] = len(graph.nodes)
    if collection is not None:
        collection.objects.link(obj)
    marking_mesh = markings.to_mesh(MARKINGS_OBJECT_NAME, [
        road_mat.get_or_create_road_markings_material(), road_mat.get_or_create_road_markings_material(yellow=True)])
    if marking_mesh is None:
        return [obj]
    marking_obj = bpy.data.objects.new(MARKINGS_OBJECT_NAME, marking_mesh)
    marking_obj.visible_shadow = False       # paint: the small lift must not show as a shadow
    if collection is not None:
        collection.objects.link(marking_obj)
    return [obj, marking_obj]


MARKING_LIFT = 0.02           # meters the painted lines float above the asphalt, clear of z-fighting
_STOP_LINE = 0.4              # meters, thickness of a stop line
_STOP_LINE_GAP = 1.2          # meters from a crosswalk to where the lane lines end (and the stop line begins)


class _MarkingMeshData:
    """Flat painted quads - lane lines and zebra stripes as geometry, so they
    render the same in every engine instead of only in Blender's shader."""

    def __init__(self):
        self.verts, self.faces, self.yellow = [], [], []

    def quad(self, points, yellow):
        base = len(self.verts)
        self.verts.extend(points)
        self.faces.append((base, base + 1, base + 2, base + 3))
        self.yellow.append(yellow)

    def to_mesh(self, name, materials):
        import bpy

        if not self.verts:
            return None
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.verts, [], self.faces)
        for material in materials:
            mesh.materials.append(material)
        mesh.polygons.foreach_set("material_index", np.array(self.yellow, dtype=np.int32))
        mesh.update(calc_edges=True)
        return mesh


def asphalt_profile(stations, left, right):
    """The surface of the asphalt strip as a function of (along, across),
    given the heights of its left and right edge at every station.
    Returns (height(along, across, half), cuts(across, half)): `cuts` are the
    distances along the street where the surface folds under a line at
    `across` - the stations and the diagonals of the quads between them."""
    count = len(stations) - 1

    def height(along, across, half):
        i = min(count - 1, max(0, bisect.bisect_right(stations, along) - 1))
        t = min(1.0, max(0.0, (along - stations[i]) / (stations[i + 1] - stations[i])))
        s = (half - across) / (2.0 * half)        # 0 at the left edge, 1 at the right one
        l0, l1, r0, r1 = left[i], left[i + 1], right[i], right[i + 1]
        if s >= t:                                # triangle left0, right0, right1
            return l0 + (r0 - l0) * s + (r1 - r0) * t
        return l0 + (l1 - l0) * t + (r1 - l1) * s

    def cuts(across, half):
        s = (half - across) / (2.0 * half)
        result = list(stations[1:-1])
        result += [a + (b - a) * s for i, (a, b) in enumerate(zip(stations, stations[1:]))
                   if abs(left[i] + right[i + 1] - right[i] - left[i + 1]) > 0.02]
        return sorted(result)

    return height, cuts


def marking_quads(length, width, crosswalk_ends, line_trims, fan_radii, lanes):
    """[(u0, u1, v0, v1, yellow)] of one street in (along, across) meters:
    center line(s), lane dividers, edge lines, stop lines and zebra stripes.
    Lines keep out of the intersections (`line_trims`) and end before a
    crosswalk; dashes are spread so that none is cut off."""
    from ...materials.road_mat import CROSSWALK_END, CROSSWALK_START, DASH_PERIOD

    quads = []
    half = width / 2.0
    begin, finish = line_trims[0], length - line_trims[1]
    if crosswalk_ends[0]:
        begin = max(begin, fan_radii[0] + CROSSWALK_END + _STOP_LINE_GAP)
    if crosswalk_ends[1]:
        finish = min(finish, length - fan_radii[1] - CROSSWALK_END - _STOP_LINE_GAP)

    if finish - begin > 2.0:
        dash = DASH_PERIOD / 2.0
        gaps = max(1, round((finish - begin - dash) / DASH_PERIOD))
        pitch = (finish - begin - dash) / gaps
        dashes = [(begin + k * pitch, begin + k * pitch + dash) for k in range(gaps + 1)] if pitch > dash else [(begin, finish)]
        if lanes > 1.5:
            quads += [(begin, finish, v0, v1, True) for v0, v1 in ((-0.23, -0.11), (0.11, 0.23))]
            for v in (-width * 0.25, width * 0.25):
                quads += [(u0, u1, v - 0.06, v + 0.06, False) for u0, u1 in dashes]
        else:
            quads += [(u0, u1, -0.07, 0.07, False) for u0, u1 in dashes]
        for v in (-(half - 0.3), half - 0.3):
            quads.append((begin, finish, v - 0.06, v + 0.06, False))
        # Traffic keeps to the right: it arrives at the end on the right half, at the start on the left one.
        center = 0.35 if lanes > 1.5 else 0.2
        if crosswalk_ends[0]:
            quads.append((begin - _STOP_LINE, begin, center, half - 0.24, False))
        if crosswalk_ends[1]:
            quads.append((finish, finish + _STOP_LINE, -(half - 0.24), -center, False))

    count = int(width - 0.5 + 0.5)                # one meter per stripe and gap, a stripe at both sides
    first = -(count - 0.5) / 2.0
    for end in (0, 1):
        near, far = fan_radii[end] + CROSSWALK_START, fan_radii[end] + CROSSWALK_END
        if not crosswalk_ends[end] or far > length:
            continue
        u0, u1 = (near, far) if end == 0 else (length - far, length - near)
        quads += [(u0, u1, first + k, first + k + 0.5, False) for k in range(count)]
    return quads


def _build_markings(data, ribbon, stations, width, crosswalk_ends, line_trims, fan_radii, lanes, edge_heights):
    """Lay one street's paint onto its asphalt, folded wherever the asphalt folds."""
    half = width / 2.0
    height, cuts_at = asphalt_profile(stations, *edge_heights)
    lift = ROAD_LIFT + MARKING_LIFT

    def point(u, v):
        return (*ribbon.point(u, v), height(u, v, half) + lift)

    for u0, u1, v0, v1, yellow in marking_quads(ribbon.length, width, crosswalk_ends, line_trims, fan_radii, lanes):
        cuts = [u for u in cuts_at((v0 + v1) / 2.0, half) if u0 + 0.02 < u < u1 - 0.02]
        for a, b in zip([u0] + cuts, cuts + [u1]):
            data.quad([point(a, v0), point(b, v0), point(b, v1), point(a, v1)], yellow)


def _edge_height_profiles(graph, preset, height_fn, ribbons, stations):
    """Per street the terrain heights along both asphalt edges, at the same
    points _build_road_strip puts its vertices (one vectorised lookup)."""
    points, counts = [], []
    for street, ribbon, marks in zip(graph.streets, ribbons, stations):
        half = _edge_half_width(street.street_class, preset)
        for side in (half, -half):
            points += [ribbon.point(along, side) for along in marks]
        counts.append(len(marks))
    if not points:
        return []
    xy = np.array(points)
    z = np.zeros(len(xy)) if height_fn is None else np.asarray(height_fn(xy[:, 0], xy[:, 1]))
    result, at = [], 0
    for count in counts:
        result.append((z[at:at + count].tolist(), z[at + count:at + 2 * count].tolist()))
        at += 2 * count
    return result


class _RoadMeshData:
    """Accumulates verts/faces plus the per-vertex UV pairs and per-face
    material index for one road object, then writes them to a mesh."""

    def __init__(self):
        self.verts = []
        self.road_uv = []      # (along, across) meters, per vertex
        self.end_uv = []       # (to start, to end) meters minus fan radius, per vertex
        self.faces = []
        self.material_index = []
        self.road_width = []   # per face, meters (asphalt strips only)
        self.road_lanes = []   # per face, 1 local / 2 arterial (asphalt strips only)

    def add_vert(self, co, road_uv, end_uv):
        self.verts.append(co)
        self.road_uv.append(road_uv)
        self.end_uv.append(end_uv)
        return len(self.verts) - 1

    def add_face(self, indices, material_index, width=0.0, lanes=0.0):
        self.faces.append(tuple(indices))
        self.material_index.append(material_index)
        self.road_width.append(width)
        self.road_lanes.append(lanes)

    def drape(self, height):
        """Lift every vertex by `height(x, y)` (called once, with arrays)."""
        if self.verts:
            verts = np.array(self.verts, dtype=np.float64)
            verts[:, 2] += height(verts[:, 0], verts[:, 1])
            self.verts = verts.tolist()

    def to_mesh(self, name, materials):
        import bpy

        from ...materials import road_mat

        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.verts, [], self.faces)
        mesh.update(calc_edges=True)
        for material in materials:
            mesh.materials.append(material)
        mesh.polygons.foreach_set("material_index", self.material_index)
        for attribute_name, values in ((ROAD_WIDTH_ATTRIBUTE, self.road_width), (ROAD_LANES_ATTRIBUTE, self.road_lanes)):
            attribute = mesh.attributes.new(attribute_name, 'FLOAT', 'FACE')
            attribute.data.foreach_set("value", values)

        loop_verts = np.fromiter((i for face in self.faces for i in face), dtype=np.int64)
        for uv_name, per_vertex in ((road_mat.ROAD_UV_NAME, self.road_uv), (road_mat.ROAD_END_UV_NAME, self.end_uv)):
            layer = mesh.uv_layers.new(name=uv_name)
            layer.data.foreach_set("uv", np.array(per_vertex, dtype=np.float32)[loop_verts].ravel())
        return mesh


def _build_road_strip(data, ribbon, stations, width, height_at, crosswalk_ends=(False, False), fan_radii=(0.0, 0.0),
                      sidewalk_trims=(0.0, 0.0), lanes=1.0, with_sidewalks=True):
    """The asphalt of one street between its first and last station, with a
    pair of vertices at each: they follow the bends and the ground.

    The sidewalks (one per side, SIDEWALK_WIDTH wide, CURB_HEIGHT above
    the asphalt, with a vertical curb face) are built the same way over the
    trimmed range so they stop short of crossing streets (see
    sidewalk_trim). The asphalt itself stops where the crossing's own
    polygon (intersection_outline) takes over. Appends to the shared `data`."""
    from ...materials import road_mat

    length, point_at, half = ribbon.length, ribbon.point, width / 2.0

    def end_uv_at(along):
        to_start = along - fan_radii[0] if crosswalk_ends[0] else road_mat.ROAD_END_SENTINEL
        to_end = (length - along) - fan_radii[1] if crosswalk_ends[1] else road_mat.ROAD_END_SENTINEL
        return (to_start, to_end)

    # Asphalt strip: material 0, across = +half (left) / -half (right).
    segment_count = len(stations) - 1
    ring = []
    for along in stations:
        left = point_at(along, half)
        right = point_at(along, -half)
        ring.append((data.add_vert((left[0], left[1], height_at(*left)), (along, half), end_uv_at(along)),
                     data.add_vert((right[0], right[1], height_at(*right)), (along, -half), end_uv_at(along))))
    for i in range(segment_count):
        (l0, r0), (l1, r1) = ring[i], ring[i + 1]
        # Two triangles, not a quad: on uneven ground a quad folds along
        # whichever diagonal an engine picks, and the paint must know which.
        data.add_face((l0, r0, r1), 0, width=width, lanes=lanes)
        data.add_face((l0, r1, l1), 0, width=width, lanes=lanes)

    no_ends = (road_mat.ROAD_END_SENTINEL, road_mat.ROAD_END_SENTINEL)
    if not with_sidewalks:
        # Country road: no sidewalk but a grass verge (terrain material,
        # VERGE_SLOT) sloping from the asphalt edge down into the ground
        # COUNTRY_VERGE_WIDTH out, so the sunk road bed never shows as a
        # trench and the road's edge is a soft shoulder, not a dark drop
        # (v0.14 had a vertical asphalt skirt there, which read as a
        # floating road with a black outline).
        for side in (1.0, -1.0):
            edge = [ring[i][0 if side > 0 else 1] for i in range(segment_count + 1)]
            feet = []
            for along in stations:
                across = side * (half + COUNTRY_VERGE_WIDTH)
                px, py = point_at(along, across)
                feet.append(data.add_vert((px, py, height_at(px, py) - ROAD_LIFT - COUNTRY_VERGE_SINK),
                                          (along, across), no_ends))
            for i in range(segment_count):
                if side > 0:
                    data.add_face((edge[i], edge[i + 1], feet[i + 1], feet[i]), VERGE_SLOT)
                else:
                    data.add_face((edge[i + 1], edge[i], feet[i], feet[i + 1]), VERGE_SLOT)
        return

    # Sidewalks + curbs: material 1. No crosswalk/marking data needed (the
    # sidewalk shader only reads the along/across UV for its paving joints),
    # so their end UVs just carry the sentinel.
    walk_start = sidewalk_trims[0]
    walk_end = length - sidewalk_trims[1]
    if walk_end - walk_start >= _SIDEWALK_MIN_LENGTH:
        walk_stations = ribbon.stations(walk_start, walk_end)
        walk_segments = len(walk_stations) - 1
        for side in (1.0, -1.0):
            inner_across = side * half
            outer_across = side * (half + SIDEWALK_WIDTH)
            rows = []
            for along in walk_stations:
                inner = point_at(along, inner_across)
                outer = point_at(along, outer_across)
                inner_z = height_at(*inner)
                outer_z = height_at(*outer) + CURB_HEIGHT
                rows.append((
                    data.add_vert((inner[0], inner[1], inner_z), (along, inner_across), no_ends),                 # curb foot
                    data.add_vert((inner[0], inner[1], inner_z + CURB_HEIGHT), (along, inner_across), no_ends),   # curb top
                    data.add_vert((outer[0], outer[1], outer_z), (along, outer_across), no_ends),
                    data.add_vert((outer[0], outer[1], outer_z - SIDEWALK_SKIRT), (along, outer_across), no_ends),  # skirt foot
                ))
            for i in range(walk_segments):
                (f0, t0, o0, s0), (f1, t1, o1, s1) = rows[i], rows[i + 1]
                if side > 0:
                    data.add_face((f0, f1, t1, t0), 1)   # curb face, facing the road
                    data.add_face((t0, t1, o1, o0), 1)   # sidewalk top
                    data.add_face((o0, o1, s1, s0), 1)   # outer skirt, facing away from the road
                else:
                    data.add_face((f1, f0, t0, t1), 1)
                    data.add_face((t1, t0, o0, o1), 1)
                    data.add_face((o1, o0, s0, s1), 1)


def _build_node_mesh(data, center, radius, outgoing, height_at, with_fan=True, sides=8, verge=False, outline=None):
    """Per street node: the asphalt (slot 0) - the polygon `outline` that
    the strips end at, or a fan that covers their overlapping ends - plus the sidewalk corner pieces (slot 1) from
    corner_sidewalk_paths that join the trimmed strips of the meeting
    streets - or, with `verge` (a country-road bend), a grass verge ring
    (VERGE_SLOT) around the fan instead. Appends to the shared `data`."""
    from ...materials import road_mat

    cx, cy = center
    no_marks = (0.0, road_mat.NO_MARKINGS_V)
    no_ends = (road_mat.ROAD_END_SENTINEL, road_mat.ROAD_END_SENTINEL)
    if with_fan and outline is not None:
        rim = []
        closed = outline + outline[:1]
        for (p, mouth), (q, _next) in zip(closed, closed[1:]):
            # The mouth stays one straight edge, like the strip it meets; curbs follow the ground.
            rim += [p] if mouth else [_along((p, q), k, t) for k, t in _refine((p, q))[:-1]]
        middle = [((x + cx) / 2.0, (y + cy) / 2.0) for x, y in rim]
        hub = data.add_vert((cx, cy, height_at(cx, cy)), no_marks, no_ends)
        outer, inner = ([data.add_vert((x, y, height_at(x, y)), no_marks, no_ends) for x, y in points] for points in (rim, middle))
        for i in range(len(rim)):
            j = (i + 1) % len(rim)
            data.add_face((hub, inner[i], inner[j]), 0)
            data.add_face((inner[i], outer[i], outer[j]), 0)
            data.add_face((inner[i], outer[j], inner[j]), 0)
    elif with_fan:
        hub = data.add_vert((cx, cy, height_at(cx, cy) + FAN_LIFT), no_marks, no_ends)
        rim = []
        for i in range(sides):
            angle = (2 * math.pi * i) / sides
            px = cx + radius * math.cos(angle)
            py = cy + radius * math.sin(angle)
            rim.append(data.add_vert((px, py, height_at(px, py) + FAN_LIFT), no_marks, no_ends))
        for i in range(sides):
            data.add_face((hub, rim[i], rim[(i + 1) % sides]), 0)
        if verge:
            outer_radius = radius + COUNTRY_VERGE_WIDTH
            feet = []
            for i in range(sides):
                angle = (2 * math.pi * i) / sides
                px = cx + outer_radius * math.cos(angle)
                py = cy + outer_radius * math.sin(angle)
                feet.append(data.add_vert((px, py, height_at(px, py) - ROAD_LIFT - COUNTRY_VERGE_SINK),
                                          (px - cx, py - cy), no_ends))
            for i in range(sides):
                j = (i + 1) % sides
                data.add_face((rim[i], feet[i], feet[j], rim[j]), VERGE_SLOT)

    for inner_path, outer_path in corner_sidewalk_paths(center, outgoing, radius):
        pieces = _refine(inner_path)
        inner_path, outer_path = ([_along(path, k, t) for k, t in pieces] for path in (inner_path, outer_path))
        feet, tops, outers, skirts = [], [], [], []
        for (ix, iy), (ox, oy) in zip(inner_path, outer_path):
            inner_z = height_at(ix, iy)
            feet.append(data.add_vert((ix, iy, inner_z), (ix - cx, iy - cy), no_ends))
            tops.append(data.add_vert((ix, iy, inner_z + CURB_HEIGHT), (ix - cx, iy - cy), no_ends))
            if outers and abs(data.verts[outers[-1]][0] - ox) < 1e-6 and abs(data.verts[outers[-1]][1] - oy) < 1e-6:
                outers.append(outers[-1])   # equal-width crossing: outer corner coincides with the strip ends
                skirts.append(skirts[-1])
            else:
                outer_z = height_at(ox, oy) + CURB_HEIGHT
                outers.append(data.add_vert((ox, oy, outer_z), (ox - cx, oy - cy), no_ends))
                skirts.append(data.add_vert((ox, oy, outer_z - SIDEWALK_SKIRT), (ox - cx, oy - cy), no_ends))
        for k in range(len(inner_path) - 1):
            if inner_path[k] != inner_path[k + 1]:
                data.add_face((feet[k], feet[k + 1], tops[k + 1], tops[k]), 1)     # curb, facing the road
            quad = (tops[k], tops[k + 1], outers[k + 1], outers[k])
            unique = []
            for v in quad:
                if v not in unique:
                    unique.append(v)
            if len(unique) >= 3:
                data.add_face(unique, 1)                                             # slab top
            if outers[k] != outers[k + 1]:
                data.add_face((outers[k + 1], outers[k], skirts[k], skirts[k + 1]), 1)   # outer skirt
