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
        # 和 B 组一样按 0.0001 毫米合并顶点（第二期加：Opus 有两次把同一点算出百万分之一毫米的差，网格其实是闭合的；第一期结果不受影响）
        m.merge_vertices(digits_vertex=4)
        m.update_faces(m.nondegenerate_faces())
        m.remove_unreferenced_vertices()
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


def radial_profile(m, cx, cy, theta, z0, z1, step=0.02):
    """从轴线沿 theta 方向水平打射线，取第一次穿出表面的距离 → r(z)。轴线在实体内部（螺杆是实心的）。"""
    zs = np.arange(z0, z1, step)
    d = np.array([math.cos(theta), math.sin(theta), 0.0])
    org = np.column_stack([np.full_like(zs, cx), np.full_like(zs, cy), zs])
    loc, idx, _ = m.ray.intersects_location(org, np.tile(d, (len(zs), 1)), multiple_hits=True)
    r = np.full(len(zs), np.nan)
    for p, i in zip(loc, idx):
        dist = float(np.dot(p - org[i], d))
        if dist > 1e-6 and (np.isnan(r[i]) or dist < r[i]):
            r[i] = dist
    return zs, r


def thread_checks(m, ex, out, it):
    z0 = m.bounds[0][2]
    head = m.section(plane_origin=(0, 0, z0 + 3.2), plane_normal=(0, 0, 1))
    area, cx, cy = 0.0, 0.0, 0.0
    if head is not None:
        polys = head.to_2D()[0].polygons_full
        if polys:
            g = max(polys, key=lambda g: g.area)
            area = g.area
            c = head.to_2D()[1] @ np.array([g.centroid.x, g.centroid.y, 0, 1])
            cx, cy = float(c[0]), float(c[1])
    out["hex_area"] = round(area, 1)
    it["六角头大小对"] = abs(area - ex["hex_area"]) / ex["hex_area"] <= 0.03
    lo, hi = z0 + 6.4 + 3, z0 + 36.4 - 3
    zs, r0 = radial_profile(m, cx, cy, 0.0, lo, hi)
    _, r90 = radial_profile(m, cx, cy, math.pi / 2, lo, hi)
    if np.isnan(r0).any() or np.isnan(r90).any():
        it["螺纹（螺距/螺旋/右旋）"] = False
        out["thread"] = "射线没打到表面"
        return
    a, b = r0 - r0.mean(), r90 - r90.mean()
    # 螺距：自相关第一个峰
    ac = np.correlate(a, a, "full")[len(a) - 1:]
    lag_lo, lag_hi = int(0.8 / 0.02), int(2.5 / 0.02)
    pitch = (lag_lo + int(np.argmax(ac[lag_lo:lag_hi]))) * 0.02
    # 90° 方向相对 0° 方向的轴向错位：右旋应为 +螺距/4（r90(z) = r0(z − p/4)）
    best, shift = -1e9, 0.0
    for k in range(-int(pitch / 0.02 / 2), int(pitch / 0.02 / 2) + 1):
        if k >= 0:
            v = float(np.dot(b[k:], a[:len(a) - k]))
        else:
            v = float(np.dot(b[:k], a[-k:]))
        if v > best:
            best, shift = v, k * 0.02
    rmaj, rmin = float(np.percentile(r0, 97)), float(np.percentile(r0, 3))
    out["thread"] = {"pitch": round(pitch, 3), "shift_90deg": round(shift, 3), "r_major": round(rmaj, 3), "r_minor": round(rmin, 3)}
    it["螺距 1.5"] = abs(pitch - ex["pitch"]) <= 0.08
    it["是螺旋线且右旋"] = abs(shift - ex["pitch"] / 4) <= 0.12
    it["大径/小径对"] = abs(rmaj - ex["r_major"]) <= 0.15 and abs(rmin - ex["r_minor"]) <= 0.25


def loops_on_half_plane(m, cx, cy):
    """过轴线的竖直平面（y=cy）切开，统计 x>cx 一侧的钢丝截面（每个闭合环的中心 z）。"""
    sec = m.section(plane_origin=(cx, cy, 0), plane_normal=(0, 1, 0))
    if sec is None:
        return []
    zs = []
    for poly in sec.discrete:
        c = poly.mean(axis=0)
        if c[0] > cx:
            zs.append(float(c[2]))
    return sorted(zs)


def spring_checks(m, ex, out, it):
    (x0, y0, z0), (x1, y1, z1) = m.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    zs = loops_on_half_plane(m, cx, cy)
    gaps = np.diff(zs) if len(zs) > 1 else np.array([])
    out["spring"] = {"loops_one_side": len(zs), "gaps": [round(g, 2) for g in gaps]}
    it["6 圈节距 6 毫米"] = int(np.sum(np.abs(gaps - ex["pitch"]) <= 0.4)) >= 5
    it["高 40、外径 22"] = abs((z1 - z0) - ex["height"]) <= 0.2 and abs(max(x1 - x0, y1 - y0) - ex["outer_d"]) <= 0.3
    flat = []
    for z in (z0 + 0.1, z1 - 0.1):
        s = m.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1))
        flat.append(0.0 if s is None else float(sum(p.area for p in s.to_2D()[0].polygons_full)))
    out["spring"]["end_area"] = [round(a, 1) for a in flat]
    it["两端磨平"] = min(flat) >= 10


def fan_checks(m, ex, out, it):
    (x0, y0, z0), (x1, y1, z1) = m.bounds
    s = m.section(plane_origin=(0, 0, (z0 + z1) / 2), plane_normal=(0, 0, 1))
    cx = cy = 0.0
    hub = m.section(plane_origin=(0, 0, (z0 + z1) / 2), plane_normal=(0, 0, 1))
    # 轴心：取通孔（截面里最小的洞）的中心；找不到就用包围盒中心
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if hub is not None:
        planar, T = hub.to_2D()
        holes = [h for g in planar.polygons_full for h in g.interiors]
        if holes:
            from shapely.geometry import Polygon
            h = min((Polygon(x) for x in holes), key=lambda p: p.area)
            c = T @ np.array([h.centroid.x, h.centroid.y, 0, 1])
            cx, cy = float(c[0]), float(c[1])
    rmax = float(np.max(np.hypot(m.vertices[:, 0] - cx, m.vertices[:, 1] - cy)))
    out["fan"] = {"r_max": round(rmax, 2), "height": round(z1 - z0, 2)}
    it["外径 60"] = abs(rmax - ex["radius"]) <= 0.3
    it["高度不超过轮毂"] = (z1 - z0) <= ex["height"] + 0.2
    # 半高、半径 25 的圆上采样，数实体占据的连续段 = 叶片数；每段弧长 → 倾角
    blades, tilt = 0, None
    if s is not None:
        from shapely.geometry import Point
        from shapely.ops import unary_union
        planar, T = s.to_2D()
        poly = unary_union(planar.polygons_full)
        Ti = np.linalg.inv(T)
        N, R = 7200, 25.0
        ang = np.arange(N) * 2 * math.pi / N
        pts3 = np.column_stack([cx + R * np.cos(ang), cy + R * np.sin(ang), np.full(N, (z0 + z1) / 2), np.ones(N)])
        p2 = (Ti @ pts3.T).T
        inside = np.array([poly.contains(Point(p[0], p[1])) for p in p2])
        if inside.any() and not inside.all():
            st = int(np.argmin(inside))
            a = np.append(np.roll(inside, -st), False)
            starts = np.where(a[1:] & ~a[:-1])[0] + 1
            ends = np.where(~a[1:] & a[:-1])[0] + 1
            widths = [(e - s_) * 2 * math.pi * R / N for s_, e in zip(starts, ends)]
            blades = len(widths)
            if widths:
                w = float(np.median(widths))
                tilt = math.degrees(math.asin(min(1.0, 1.5 / w)))
                out["fan"]["blade_width_r25"] = round(w, 2)
    out["fan"].update({"blades": blades, "tilt_deg": None if tilt is None else round(tilt, 1)})
    it["5 片叶片"] = blades == ex["blades"]
    it["倾斜约 30 度"] = tilt is not None and abs(tilt - ex["tilt"]) <= 8


def check(tid, arm, rd):
    t = next(x for x in TASKS if x["id"] == tid)
    ex = t["expect"]
    m, exact, err = load(arm[0], Path(rd))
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
    if it["封闭实体"]:
        if tid == "bolt":
            it["总高 36.4"] = abs(m.extents[2] - ex["height"]) <= 0.2
            thread_checks(m, ex, out, it)
        if tid == "spring":
            spring_checks(m, ex, out, it)
        if tid == "fan":
            fan_checks(m, ex, out, it)
    out["pass"] = all(bool(v) for v in it.values())
    return out


if __name__ == "__main__":
    tid, arm, rd = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    res = check(tid, arm, rd)
    (rd / "check.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
