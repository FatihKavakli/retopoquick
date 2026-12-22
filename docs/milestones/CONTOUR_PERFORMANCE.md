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

## Shift + wheel (segment count)

- **Reported:** Shift + wheel in Contour was slow.
- **Cause:** each step deleted the loop and cut it again (`new_cut`), with a full section, about 350 ms with SDF. Its plane was also fitted again to the new vertices, so nothing could be reused.
- **Fix:**
  - The plane and ray of the first step are kept for the loop / string that step made (`_ct_count_place` / `_ct_count_remember`).
  - Sections are cached by surface, method, options, plane and ray (`_ct_crawl`, the last 6).
  - The later steps only resample the cached section. As a side effect, the loop no longer drifts as its plane is fitted again at every step.
- **Test:** `gui_native_contour` 9 / 9. Shift + wheel ×3 with SDF goes 16 → 17 → 18 → 19 vertices, and the section is computed once.

## Guide curve

Measured by `tests/blender/bench_contour.py -- --faces 1000000` on Blender 5.3.1: 22 rings, one point moved per frame.

| Case | Sections cut per frame | Median | Worst |
|---|---|---|---|
| Gentle curve, drag | 11 | 15.1 ms | 15.9 ms |
| Strongly bent curve, drag | 44 | 23.1 ms | 28.2 ms |
| All rings exact (Walk) | 22 | about 740 ms | |

- **Target:** at most 33 ms per drag frame. Met on both. On the bent curve planes that cross are turned and cut again; crossing is tested on the raw sections, so each ring is resampled and matched to its neighbour only once, at the end.
- **Exact rings:** cut one per timer step after the mouse rests, so the interface is not blocked for the whole refresh.
