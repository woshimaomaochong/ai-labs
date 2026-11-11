"""判定一次结果（用 kernel 环境运行）：python check.py <task_id> <A|B> <run_dir>  → 打印 JSON 并写 run_dir/check.json。
A 组读 model.stl；B 组读 model.usda（内核精确实体：几何校验、精确体积），再细分成网格做同样的网格检查。
判定只看文件本身，不看 Claude 自己怎么说。"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).parent))
from tasks import TASKS  # noqa: E402


def mesh_from_poly(pb):
    a = pb.to_numpy_arrays()
    pts = np.asarray(a["points"], dtype=float)
    stream = np.asarray(a["faces"]).ravel()
    tris, i = [], 0
    while i < len(stream):
        n = int(stream[i])
        idx = stream[i + 1:i + 1 + n]
        for k in range(1, n - 1):
            tris.append((idx[0], idx[k], idx[k + 1]))
        i += n + 1
    return trimesh.Trimesh(pts, np.asarray(tris), process=True)


def load(arm, rd):
    exact = None
    if arm == "A":
        f = rd / "model.stl"
        if not f.exists():
            return None, None, "没有 model.stl"
        m = trimesh.load(f, force="mesh", process=True)
        return m, exact, None
    f = rd / "model.usda"
    if not f.exists():
        return None, None, "没有 model.usda"
    import usd_brep as sm
    breps = sm.usd.import_breps(str(f))
    if not breps:
        return None, None, "model.usda 里没有实体"
    meshes = []
    exact = {"bodies": len(breps), "manifold": all(b.is_manifold_solid() for b in breps),
             "volume": float(sum(abs(b.volume()) for b in breps)), "faces": sum(b.face_count() for b in breps)}
    for b in breps:
        pb = sm.tessellate(b, chord_height_tolerance=0.02, curve_angle_tolerance_deg=5.0, surface_angle_tolerance_deg=5.0)
        meshes.append(mesh_from_poly(pb))
    m = trimesh.util.concatenate(meshes)
    m.merge_vertices(digits_vertex=4)
    return m, exact, None


def teeth(m, lo, hi):
    """半高处横切，从中心打 1440 条射线取轮廓最外缘半径，数高于齿高一半的连续段。"""
    from shapely.geometry import LineString
    z = (m.bounds[0][2] + m.bounds[1][2]) / 2
    sec = m.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1))
    if sec is None:
        return 0
    planar, T = sec.to_2D()
    polys = planar.polygons_full
    if not polys:
        return 0
    poly = max(polys, key=lambda g: g.area)
    cx, cy = poly.centroid.x, poly.centroid.y
    R = 3 * (hi + 5)
    rs = []
    for k in range(1440):
        t = 2 * math.pi * k / 1440
        ray = LineString([(cx, cy), (cx + R * math.cos(t), cy + R * math.sin(t))])
        inter = poly.boundary.intersection(ray)
        pts = [inter] if inter.geom_type == "Point" else list(getattr(inter, "geoms", []))
        rs.append(max((math.hypot(q.x - cx, q.y - cy) for q in pts if q.geom_type == "Point"), default=0.0))
    above = np.array(rs) > (lo + hi) / 2
    if above.all() or not above.any():
        return int(above.any())
    start = int(np.argmin(above))
    a = np.roll(above, -start)
    return int(np.sum(a[1:] & ~a[:-1]) + a[0])


def check(tid, arm, rd):
    t = next(x for x in TASKS if x["id"] == tid)
    ex = t["expect"]
    m, exact, err = load(arm, Path(rd))
    out = {"task": tid, "arm": arm, "file_ok": m is not None, "error": err, "items": {}}
    if m is None:
        out["pass"] = False
        return out
    bodies = m.split(only_watertight=False)
    wt = bool(m.is_watertight)
    euler = int(m.euler_number)
    genus = (2 * len(bodies) - euler) / 2 if wt else None
    vol = float(abs(m.volume)) if wt else None
    if exact:
        vol = exact["volume"]
    ext = sorted(float(v) for v in m.extents)
    out.update({"watertight": wt, "bodies": len(bodies), "triangles": int(len(m.faces)), "genus": genus, "volume": vol,
                "extents": [round(v, 2) for v in ext], "exact": exact,
                "self_intersect_free": None})
    it = out["items"]
    it["封闭实体"] = wt and len(bodies) == 1 and (exact is None or (exact["manifold"] and exact["bodies"] == 1))
    it["孔/环数对"] = genus == ex["genus"]
    if "volume" in ex:
        it["体积误差≤3%"] = vol is not None and abs(vol - ex["volume"]) / ex["volume"] <= 0.03
        out["volume_err_pct"] = None if vol is None else round((vol - ex["volume"]) / ex["volume"] * 100, 2)
    if "volume_range" in ex:
        lo, hi = ex["volume_range"]
        it["体积在合理范围"] = vol is not None and lo <= vol <= hi
    if "extents" in ex:
        want = sorted(ex["extents"])
        out["extents_err_mm"] = [round(a - b, 2) for a, b in zip(ext, want)]
        it["外形尺寸误差≤0.2mm"] = all(abs(a - b) <= 0.2 for a, b in zip(ext, want))
    if tid == "mug":
        it["杯高 95、外径 80"] = abs(m.extents[2] - 95) <= 0.5 or abs(sorted(m.extents)[1] - 95) <= 0.5
    if tid == "gear":
        n = teeth(m, 17.5, 22.0)
        out["teeth_found"] = n
        it["20 个齿"] = n == 20
    out["pass"] = all(bool(v) for v in it.values())
    return out


if __name__ == "__main__":
    tid, arm, rd = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    res = check(tid, arm, rd)
    (rd / "check.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
