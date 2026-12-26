"""Spatial queries used for collision-free prop/building placement.

`SpatialHashGrid` is the primary, portable structure (pure Python, unit
testable outside Blender). `build_kdtree` is an optional exact-nearest-
neighbor path using `mathutils.kdtree.KDTree`, which ships with Blender's
`mathutils` module - no scipy required either way (see ARCHITECTURE.md).
"""
import math


class SpatialHashGrid:
    """A 2D spatial hash grid mapping (x, y) cells to the items placed in them."""

    def __init__(self, cell_size=5.0):
        self.cell_size = cell_size
        self._cells = {}
        self._covering = {}     # cell -> items whose bounding box touches it
        self._max_radius = 0.0

    def _cell_coord(self, x, y):
        return (math.floor(x / self.cell_size), math.floor(y / self.cell_size))

    def insert(self, item_id, x, y, radius=0.0):
        """Register a circle (id, centre, radius) in the grid."""
        cell = self._cell_coord(x, y)
        self._cells.setdefault(cell, []).append((item_id, x, y, radius))
        for covered in self._cells_under(x, y, radius):
            self._covering.setdefault(covered, []).append((item_id, x, y, radius))
        # A query's cell search span is derived from radius sums (see
        # query_radius below); it must grow with the largest
        # item radius ever inserted; not just the query's own radius,
        # otherwise a query point can sit many cells away from a big item's
        # center cell yet still overlap it (e.g. registering whole building
        # footprints as large bounding circles alongside small props) and
        # the search would miss it entirely.
        self._max_radius = max(self._max_radius, radius)

    def remove(self, item_id, x, y):
        """Forget the circle registered under `item_id`."""
        cell = self._cell_coord(x, y)
        bucket = self._cells.get(cell)
        if not bucket:
            return
        for _, ix, iy, radius in [entry for entry in bucket if entry[0] == item_id]:
            for covered in self._cells_under(ix, iy, radius):
                self._covering[covered] = [entry for entry in self._covering.get(covered, ())
                                           if entry[0] != item_id or entry[1:3] != (ix, iy)]
        self._cells[cell] = [entry for entry in bucket if entry[0] != item_id]

    def query_radius(self, x, y, radius):
        """Return the ids of all items whose center lies within `radius` of (x, y)."""
        result = []
        span = int(math.ceil((radius + self._max_radius) / self.cell_size)) + 1
        cx0, cy0 = self._cell_coord(x, y)
        for cx in range(cx0 - span, cx0 + span + 1):
            for cy in range(cy0 - span, cy0 + span + 1):
                for item_id, ix, iy, _ in self._cells.get((cx, cy), ()):
                    if (ix - x) ** 2 + (iy - y) ** 2 <= radius * radius:
                        result.append(item_id)
        return result

    def has_collision(self, x, y, radius):
        """True if a circle of `radius` at (x, y) overlaps any existing item's own footprint radius."""
        # Overlapping circles have overlapping bounding boxes, so they share
        # at least one cell of `_covering` - however large the other one is.
        hypot = math.hypot
        for cell in self._cells_under(x, y, radius):
            for _, ix, iy, item_radius in self._covering.get(cell, ()):
                if hypot(ix - x, iy - y) < radius + item_radius:
                    return True
        return False

    def _cells_under(self, x, y, radius):
        """Every cell the bounding box of a circle touches."""
        x0, y0 = self._cell_coord(x - radius, y - radius)
        x1, y1 = self._cell_coord(x + radius, y + radius)
        return [(cx, cy) for cx in range(x0, x1 + 1) for cy in range(y0, y1 + 1)]


def build_kdtree(points):
    """Build a `mathutils.kdtree.KDTree` from an iterable of (x, y, z) points.

    Requires `mathutils` (bundled with Blender). Kept separate from
    `SpatialHashGrid` so pure-python code paths never need it.
    """
    from mathutils.kdtree import KDTree

    points = list(points)
    kd = KDTree(len(points))
    for index, co in enumerate(points):
        kd.insert(co, index)
    kd.balance()
    return kd
