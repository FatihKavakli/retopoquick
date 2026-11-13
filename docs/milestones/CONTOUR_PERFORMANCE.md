# Contour Performance

Asked by the user: optimize Contour; Walk / SDF were slow on dense sources.

- **Measured with** `tests/blender/bench_contour.py`, in background:
  - Source: a stretched UV sphere, 998k triangles.
  - Three sections each, at the default options.
  - The section points are written out, so each change could be checked against the previous result.

| | Before | After |
|---|---|---|
| WALK per section | ~95 ms | ~35 ms |
| SDF per section | ~720 ms | ~350 ms |
| FAST per section | ~1 ms | ~1 ms |
| Surface build (once, cached) | ~750 ms | ~850 ms (now includes the triangle bounds) |
| Section points | — | **identical** for all three methods (every point, rounded to 1e-5) |

## Changes (`geometry/contour_ops.py`)

- **Triangle bounds:**
  - Each triangle gets a bounding sphere, computed once with the surface.
  - A section only looks at the triangles whose sphere reaches its plane (`Surface.near_plane`): a few thousand instead of a million.
- **WALK:**
  - Plane distances are computed for the candidate triangles' vertices only.
  - The crossing points are computed for all crossing triangles at once (numpy), in the same order and with the same arithmetic as before.
- **SDF:** its distance samples and snaps use a slab of the triangles within 9 × grid size of the plane (`Surface.slab`). The answers stay the same:
  - **nearest(p), for p in the plane:** if the nearest triangle is within the slab's thickness, it is in the slab. A farther answer is asked of the whole surface.
  - **raycast(p, d), with p and d in the plane:** every triangle such a ray can hit crosses the plane, so it is in the slab.
- **Skipped work:**
  - Marching squares skips cells with no sign change.
  - The band fill reads cached samples without a function call.

## Not changed

- **SDF still samples the distance at every grid node of its band:** one BVH query per node, about 38k nodes per section here. Blender's Python API has no batched nearest query.
- **The grid is set by the user's options** (SDF grid size, subdivisions). A coarser grid is faster but gives a different result, so the defaults stay.
- **The grab recomputes the section when the mouse stops**, once per moved loop, as in RetopoFlow.

## Tests

- B contour 12 / 12
- G `gui_contours` 23 / 23
- G `gui_native_contour` 8 / 8
- U pass
- No full run
