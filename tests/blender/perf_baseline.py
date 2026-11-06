"""Performance baseline measurements (informational, never pass/fail).

Numbers are wall-clock seconds on the machine that ran them; compare only runs from the
same machine. Each timing is the median of `repeat` runs unless noted.
"""

import copy
import ctypes
import gc
import math
import statistics
import sys
import time

import bpy
import bmesh

from tests.blender import bl_mesh, rf_headless
from tests.fixtures.generate import FIXTURES, build_fixture, remove_object


def _rss_mb():
    """Resident memory of this process in MB (Windows / Linux / macOS), or None."""
    try:
        if sys.platform == 'win32':
            class PMC(ctypes.Structure):
                _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong),
                            ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                            ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                            ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
            k32.K32GetProcessMemoryInfo.restype = ctypes.c_int
            pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
            if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return None
            return pmc.WorkingSetSize / 2**20
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 2**20 if sys.platform == 'darwin' else r / 1024
    except Exception:
        return None


def _timeit(fn, repeat=3):
    ts = []
    out = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t0)
    return round(statistics.median(ts), 4), out


def _uv_sphere(name, u, v):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=1.0)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _quad_grid(name, n):
    bm = bmesh.new()
    rows = [[bm.verts.new((i / n * 2 - 1, j / n * 2 - 1, 0.0)) for i in range(n + 1)] for j in range(n + 1)]
    for j in range(n):
        for i in range(n):
            bm.faces.new((rows[j][i], rows[j][i + 1], rows[j + 1][i + 1], rows[j + 1][i]))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def run(repeat=3):
    rf_headless.load()
    rfmesh = rf_headless.module('retopoflow.rfmesh.rfmesh')
    maths = rf_headless.module('addon_common.common.maths')
    perf = {'note': 'seconds, median of %d unless noted; machine-specific' % repeat}

    # fixture generation and integrity check cost
    gen = {}
    for name in FIXTURES:
        t, obj = _timeit(lambda: build_fixture(name, obj_name=f'perf_{name}'), repeat=1)
        tc, _ = _timeit(lambda: bl_mesh.report(obj), repeat=1)
        gen[name] = {'build_s': t, 'meshcheck_s': tc, 'faces': len(obj.data.polygons)}
        remove_object(obj)
    perf['fixtures'] = gen

    # source loading: RF3 RFSource.new vs. Blender's BVHTree.FromObject reference
    src = {}
    for label, (u, v) in {'sphere_8k': (128, 64), 'sphere_131k': (512, 256), 'sphere_524k': (1024, 512)}.items():
        obj = _uv_sphere(f'perf_{label}', u, v)
        reps = 1 if u >= 512 else repeat
        gc.collect()
        rss0 = _rss_mb()
        t_rf, s = _timeit(lambda: rfmesh.RFSource.new(obj), repeat=reps)
        def rebuild_bvh():
            s.dirty()                     # drops the cached BVH
            return s.get_bvh()
        t_bvh, _ = _timeit(rebuild_bvh, repeat=reps)
        rss1 = _rss_mb()
        t_ref, _ = _timeit(lambda: bl_mesh.bvh_world(obj), repeat=reps)
        # raycast throughput (1000 rays toward the centre)
        rays = []
        for k in range(1000):
            th = math.acos(1 - 2 * (k + 0.5) / 1000); ph = math.pi * (1 + 5 ** 0.5) * k
            d = maths.Direction((math.sin(th) * math.cos(ph), math.sin(th) * math.sin(ph), math.cos(th)))
            rays.append(maths.Ray(maths.Point(d * 5.0), -d))
        t_rc, _ = _timeit(lambda: [s.raycast(r) for r in rays], repeat=reps)
        # M06 source query engine: cold build, warm refresh (cache hit), queries
        sq = rf_headless.module('retopoflow.rfmesh.source_query')
        cache = sq.SourceCache(); cache.install()
        t_cold, idx = _timeit(lambda: sq.SourceIndex([obj], cache=cache), repeat=1)
        t_warm, _ = _timeit(lambda: idx.refresh(), repeat=reps)
        t_q_rc, _ = _timeit(lambda: [idx.raycast(r.o, r.d) for r in rays], repeat=reps)
        t_q_nn, _ = _timeit(lambda: [idx.nearest(r.o * 0.3) for r in rays], repeat=reps)
        cache.uninstall()
        src[label] = {
            'faces': len(obj.data.polygons),
            'rfsource_new_s': t_rf,
            'rfsource_bvh_rebuild_s': t_bvh,
            'blender_bvh_fromobject_s': t_ref,
            'raycast_1000_s': t_rc,
            'query_index_build_cold_s': t_cold,
            'query_index_refresh_cached_s': t_warm,
            'query_raycast_1000_s': t_q_rc,
            'query_nearest_1000_s': t_q_nn,
            'rss_delta_mb_after_load': None if rss0 is None else round(rss1 - rss0, 1),
        }
        del s
        remove_object(obj)
    perf['source_loading'] = src

    # target: setup, undo snapshot (deepcopy) and commit, on a ~20k-face quad grid
    obj = _quad_grid('perf_target', 141)
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True); bpy.context.view_layer.objects.active = obj
    t_new, t = _timeit(lambda: rfmesh.RFTarget.new(obj, 1.0), repeat=1)
    t_copy, _ = _timeit(lambda: copy.deepcopy(t), repeat=repeat)
    gc.collect()
    rss0 = _rss_mb()
    snaps = [copy.deepcopy(t) for _ in range(20)]
    rss1 = _rss_mb()
    t.bme.verts.ensure_lookup_table()

    def commit():
        t.bme.verts[0].co.z += 0.001
        t.dirty(); t.clean()
    t_commit, _ = _timeit(commit, repeat=repeat)

    # shared mesh operations (M05): single-step op vs. transactional (snapshot) op
    mesh_ops = rf_headless.module('retopoflow.rfmesh.mesh_ops')
    from mathutils import Vector
    def create_face_op():
        vs = [mesh_ops.create_vert(t.bme, Vector(co)) for co in ((5, 5, 0), (6, 5, 0), (6, 6, 0))]
        mesh_ops.create_face(t.bme, vs)
    def merge_op():
        vs = [mesh_ops.create_vert(t.bme, Vector((9, 9, z))) for z in (0, 0.001)]
        mesh_ops.merge_verts(t.bme, vs)
    t_face, _ = _timeit(create_face_op, repeat=repeat)
    t_merge, _ = _timeit(merge_op, repeat=repeat)
    perf['mesh_ops_20k'] = {
        'create_face_s': t_face,
        'merge_verts_transactional_s': t_merge,
    }
    perf['target_20k'] = {
        'faces': len(obj.data.polygons),
        'rftarget_new_s': t_new,
        'undo_snapshot_deepcopy_s': t_copy,
        'rss_mb_per_undo_snapshot': None if rss0 is None else round((rss1 - rss0) / 20, 2),
        'commit_clean_s': t_commit,
    }
    del snaps, t
    gc.collect()
    remove_object(obj)
    perf['peak_rss_mb'] = _rss_mb()
    return perf
