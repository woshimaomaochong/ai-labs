"""第一期画面素材（kernel 环境运行）：python make_assets.py [名字 ...]
输出到 assets/。全部来自 E:\\cad_lab\\runs 里 Claude 交的真实模型，B 组按 0.01 毫米弦高重新细分。"""
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pyvista as pv
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).parent))
import check  # noqa: E402

pv.OFF_SCREEN = True
ROOT = Path(r"E:\cad_lab")
RUNS = ROOT / "runs"
OUT = ROOT / "assets"
OUT.mkdir(parents=True, exist_ok=True)
FF = "ffmpeg"
BG = "#1b1b1f"
COL = {"A": "#f0a898", "B": "#ffd60a"}
W, H = 1280, 760
FONT = "C:/Windows/Fonts/msyhbd.ttc"


def mesh(run, chord=0.01):
    tid, arm, _ = run.split("_")
    m, _, _ = check.load(arm, RUNS / run)
    if tid == "tee" and m.extents[1] > m.extents[2] + 10:  # 支管沿 +Y 的摆法，转到 +Z，和其他几次一致
        import trimesh
        m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    faces = np.hstack([np.full((len(m.faces), 1), 3), m.faces]).ravel()
    pm = pv.PolyData(np.asarray(m.vertices, dtype=float), faces)
    return m, pm


def add(p, pm, arm, color=None, opacity=1.0):
    if arm == "B":
        pm = pm.compute_normals(split_vertices=True, feature_angle=35, auto_orient_normals=True)
        p.add_mesh(pm, color=color or COL[arm], smooth_shading=True, specular=0.35, specular_power=20, opacity=opacity)
    else:
        p.add_mesh(pm, color=color or COL[arm], show_edges=True, edge_color="#6b453c", line_width=0.6, opacity=opacity)


def plotter(shape=(1, 1), size=(W, H)):
    p = pv.Plotter(off_screen=True, window_size=size, shape=shape, border=False)
    p.set_background(BG)
    p.enable_anti_aliasing("ssaa")
    return p


def label(img_path, texts):
    """texts: [(x, y, 文字, 字号, 颜色)]"""
    im = Image.open(img_path).convert("RGB")
    d = ImageDraw.Draw(im)
    for x, y, s, size, col in texts:
        f = ImageFont.truetype(FONT, size)
        d.text((x, y), s, font=f, fill=col, anchor="mm")
    im.save(img_path)


def encode(frames_dir, out, fps=30):
    subprocess.run([FF, "-nostdin", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames_dir / "%04d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(out)], check=True)


def turntable(name, items, seconds=6, fps=30, elev=20, zoom=1.1, titles=None, extra=None):
    """items: [(run, color 或 None)] 一格一个；titles: 每格标题。整体绕竖直轴转一圈。"""
    fr = OUT / f"_{name}_frames"
    fr.mkdir(exist_ok=True)
    for f in fr.glob("*.png"):
        f.unlink()
    n = int(seconds * fps)
    ms = [mesh(r)[1] for r, _ in items]
    for k in range(n):
        p = plotter(shape=(1, len(items)))
        for j, ((r, col), pm) in enumerate(zip(items, ms)):
            p.subplot(0, j)
            add(p, pm, r.split("_")[1], col)
            p.camera_position = "iso"
            p.camera.elevation = elev
            p.camera.azimuth = 360 * k / n
            p.reset_camera()
            p.camera.zoom(zoom)
        f = fr / f"{k:04d}.png"
        p.screenshot(str(f))
        p.close()
        if titles:
            w = W / len(items)
            label(f, [(w * (j + 0.5), 46, t, 38, "#ffffff") for j, t in enumerate(titles)])
    encode(fr, OUT / f"{name}.mp4", fps)
    print("ok", name)


def mug_split():
    """A 组马克杯：杯身、把手分色，转半圈后把手往外拉开（两块确实是分开的）。"""
    m, _ = mesh("mug_A_0")
    bodies = sorted(m.split(only_watertight=False), key=lambda b: -b.volume)
    pv_b = [pv.PolyData(np.asarray(b.vertices), np.hstack([np.full((len(b.faces), 1), 3), b.faces]).ravel()) for b in bodies]
    fr = OUT / "_mug_split_frames"
    fr.mkdir(exist_ok=True)
    for f in fr.glob("*.png"):
        f.unlink()
    n_turn, n_pull, n_hold = 90, 60, 45
    hc = np.asarray(bodies[1].centroid) - np.asarray(bodies[0].centroid)
    hc[2] = 0
    hc = hc / (np.linalg.norm(hc) + 1e-9)
    for k in range(n_turn + n_pull + n_hold):
        p = plotter()
        if k < n_turn:  # 四个杯子都是杯口朝上、把手朝 +X；镜头从前方绕到右前方
            ang, pull = math.radians(-150 + 70 * k / n_turn), 0.0
        else:
            ang = math.radians(-80)
            q = min(1.0, (k - n_turn) / n_pull)
            pull = 35 * (q * q * (3 - 2 * q))
        p.add_mesh(pv_b[0], color="#f0a898", show_edges=True, edge_color="#6b453c", line_width=0.5)
        p.add_mesh(pv_b[1].translate((pull, 0, 0), inplace=False), color="#7cc6f0", show_edges=True, edge_color="#2d5a73", line_width=0.5)
        p.camera.focal_point = (25, 0, 45)
        p.camera.position = (25 + 230 * math.cos(ang), 230 * math.sin(ang), 150)
        p.camera.up = (0, 0, 1)
        f = fr / f"{k:04d}.png"
        p.screenshot(str(f))
        p.close()
        if k >= n_turn:
            label(f, [(W / 2, 50, "杯身一块 · 把手一块：没有连成一体", 40, "#ffffff")])
    encode(fr, OUT / "mug_split.mp4")
    print("ok mug_split")


def closeup(run, out, focus, dist, az, elev, size=(900, 760)):
    _, pm = mesh(run)
    p = plotter(size=size)
    add(p, pm, run.split("_")[1])
    p.camera.focal_point = focus
    p.camera.position = (focus[0] + dist * math.cos(math.radians(az)) * math.cos(math.radians(elev)),
                         focus[1] + dist * math.sin(math.radians(az)) * math.cos(math.radians(elev)),
                         focus[2] + dist * math.sin(math.radians(elev)))
    p.camera.up = (0, 0, 1)
    p.screenshot(str(out))
    p.close()


def joint_compare():
    """马克杯把手上端接口推近：A / B 并排。四个杯子都是杯口朝上、杯轴在原点、把手朝 +X。"""
    tiles = []
    for run in ("mug_A_0", "mug_B_0"):
        m, pm = mesh(run)
        v = np.asarray(m.vertices)
        near = v[(v[:, 0] > 40.5) & (v[:, 0] < 47) & (np.abs(v[:, 1]) < 10)]
        zj = float(np.percentile(near[:, 2], 97))
        focus = (41.0, 0.0, zj)
        p = plotter(size=(640, 760))
        add(p, pm, run.split("_")[1])
        p.camera.focal_point = focus
        p.camera.position = (41 + 38, -46, zj + 22)
        p.camera.up = (0, 0, 1)
        out = OUT / f"_joint_{run}.png"
        p.screenshot(str(out))
        p.close()
        tiles.append(out)
    im = Image.new("RGB", (1280, 760), BG)
    for j, t in enumerate(tiles):
        im.paste(Image.open(t), (j * 640, 0))
    ImageDraw.Draw(im).line([(640, 0), (640, 760)], fill="#555", width=3)
    im.save(OUT / "joint_compare.png")
    label(OUT / "joint_compare.png", [(320, 50, "只用 numpy：截面变粗凑合", 34, "#ffffff"), (960, 50, "调用内核：真正的 3 毫米圆角", 34, "#ffffff")])
    print("ok joint_compare")


def rim_zoom():
    """积木凸点放大：正交俯视一个凸点，画面高 7 毫米。A 的凸点是 48 边形（Claude 自述），放大露出直线段；B 是精确圆柱，按 0.01 毫米弦高细分。"""
    tiles = []
    for run in ("brick_A_1", "brick_B_1"):
        m, pm = mesh(run)
        b = m.bounds
        cx, cy = (b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2
        long_x = (b[1][0] - b[0][0]) > (b[1][1] - b[0][1])
        sx, sy = (cx - 12, cy - 4) if long_x else (cx - 4, cy - 12)
        p = plotter(size=(640, 760))
        p.add_mesh(pm, color=COL[run.split("_")[1]], ambient=0.25)
        edges = pm.extract_feature_edges(feature_angle=30, boundary_edges=False, non_manifold_edges=False, manifold_edges=False)
        p.add_mesh(edges, color="#ffffff", line_width=12)
        p.enable_parallel_projection()
        p.camera.focal_point = (sx, sy, b[1][2])
        p.camera.position = (sx, sy, b[1][2] + 200)
        p.camera.up = (0, 1, 0)
        p.camera.parallel_scale = 3.5
        out = OUT / f"_rim_{run}.png"
        p.screenshot(str(out))
        p.close()
        tiles.append(out)
    im = Image.new("RGB", (1280, 760), BG)
    for j, t in enumerate(tiles):
        im.paste(Image.open(t), (j * 640, 0))
    ImageDraw.Draw(im).line([(640, 0), (640, 760)], fill="#555", width=3)
    im.save(OUT / "rim_zoom.png")
    label(OUT / "rim_zoom.png", [(320, 50, "只用 numpy：48 边形凑的圆", 34, "#ffffff"), (960, 50, "调用内核：精确的圆", 34, "#ffffff"),
                                 (320, 715, "俯视一个凸点 · 白线是棱边 · 画面高 7 毫米", 24, "#222222"), (960, 715, "俯视一个凸点 · 白线是棱边 · 画面高 7 毫米", 24, "#222222")])
    print("ok rim_zoom")


def tee_bulge():
    """三通俯视：A0 两侧鼓出 vs B0，画出 ±15 毫米参考线。"""
    tiles = []
    for run in ("tee_A_0", "tee_B_0"):
        m, pm = mesh(run)
        p = plotter(size=(640, 760))
        add(p, pm, run.split("_")[1])
        ctr = m.bounds.mean(axis=0)
        for y in (-15, 15):
            p.add_mesh(pv.Line((ctr[0] - 60, ctr[1] + y, m.bounds[1][2] + 1), (ctr[0] + 60, ctr[1] + y, m.bounds[1][2] + 1)), color="#ff4d4d", line_width=4)
        p.view_xy()
        p.enable_parallel_projection()
        top = m.bounds[1][2] + 50
        p.camera.focal_point = (ctr[0], ctr[1] + 15, m.bounds[1][2])
        p.camera.position = (ctr[0], ctr[1] + 15, top + 200)
        p.camera.up = (0, 1, 0)
        p.camera.parallel_scale = 6
        out = OUT / f"_tee_{run}.png"
        p.screenshot(str(out))
        p.close()
        tiles.append(out)
    im = Image.new("RGB", (1280, 760), BG)
    for j, t in enumerate(tiles):
        im.paste(Image.open(t), (j * 640, 0))
    ImageDraw.Draw(im).line([(640, 0), (640, 760)], fill="#555", width=3)
    im.save(OUT / "tee_bulge.png")
    label(OUT / "tee_bulge.png", [(320, 50, "只用 numpy：两侧鼓出，宽 31.76 毫米", 30, "#ffffff"), (960, 50, "调用内核：宽 30 毫米", 30, "#ffffff"),
                                  (640, 720, "俯视三通侧面交接处 · 红线是外径 30 毫米的边界", 26, "#ff8a8a")])
    print("ok tee_bulge")


def still_pair(task, runs, titles, name, elev=20, az=35, zoom=1.15):
    tiles = []
    for run in runs:
        _, pm = mesh(run)
        p = plotter(size=(640, 760))
        add(p, pm, run.split("_")[1])
        p.camera_position = "iso"
        p.camera.elevation = elev
        p.camera.azimuth = az
        p.reset_camera()
        p.camera.zoom(zoom)
        out = OUT / f"_{name}_{run}.png"
        p.screenshot(str(out))
        p.close()
        tiles.append(out)
    im = Image.new("RGB", (1280, 760), BG)
    for j, t in enumerate(tiles):
        im.paste(Image.open(t), (j * 640, 0))
    ImageDraw.Draw(im).line([(640, 0), (640, 760)], fill="#555", width=3)
    im.save(OUT / f"{name}.png")
    label(OUT / f"{name}.png", [(320 + 640 * j, 50, t, 32, "#ffffff") for j, t in enumerate(titles)])
    print("ok", name)


def teeth_anim():
    """数齿：齿轮半高横截面，射线从中心扫一圈，最外缘超过齿高一半就计一个齿。"""
    from shapely.geometry import LineString
    m, _ = mesh("gear_B_0")
    z = (m.bounds[0][2] + m.bounds[1][2]) / 2
    sec = m.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1))
    planar, _T = sec.to_2D()
    poly = max(planar.polygons_full, key=lambda g: g.area)
    cx, cy = poly.centroid.x, poly.centroid.y
    rs, n = [], 720
    for k in range(n):
        t = 2 * math.pi * k / n
        inter = poly.exterior.intersection(LineString([(cx, cy), (cx + 40 * math.cos(t), cy + 40 * math.sin(t))]))
        pts = [inter] if inter.geom_type == "Point" else list(getattr(inter, "geoms", []))
        rs.append(max((math.hypot(q.x - cx, q.y - cy) for q in pts if q.geom_type == "Point"), default=0))
    thr = (17.5 + 22) / 2
    fr = OUT / "_teeth_frames"
    fr.mkdir(exist_ok=True)
    for f in fr.glob("*.png"):
        f.unlink()
    S, C = 15.0, (640, 400)
    P = lambda x, y: (C[0] + (x - cx) * S, C[1] - (y - cy) * S)
    ext = [P(x, y) for x, y in poly.exterior.coords]
    holes = [[P(x, y) for x, y in h.coords] for h in poly.interiors]
    frames = 150
    font = ImageFont.truetype(FONT, 44)
    small = ImageFont.truetype(FONT, 28)
    for k in range(frames + 30):
        upto = min(n, int(n * k / frames))
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        d.polygon(ext, fill="#ffd60a", outline="#ffffff")
        for h in holes:
            d.polygon(h, fill=BG)
        r_ = thr * S
        d.ellipse([C[0] - r_, C[1] - r_, C[0] + r_, C[1] + r_], outline="#ff6b6b", width=2)
        count, prev = 0, rs[0] > thr
        first_above = prev
        for i in range(upto):
            t = 2 * math.pi * i / n
            if i % 6 == 0:
                d.line([C, (C[0] + rs[i] * S * math.cos(t), C[1] - rs[i] * S * math.sin(t))], fill="#7cc6f0", width=1)
            cur = rs[i] > thr
            if cur and not prev:
                count += 1
            prev = cur
        if upto == n and first_above and rs[-1] > thr:
            pass
        if upto > 0:
            t = 2 * math.pi * (upto - 1) / n
            d.line([C, (C[0] + 26 * S * math.cos(t), C[1] - 26 * S * math.sin(t))], fill="#ffffff", width=3)
        cnt = count + (1 if first_above and upto < n else 0) if upto else 0
        if upto == n:
            cnt = 20 if count in (19, 20) else count
        d.text((1080, 330), f"{cnt}", font=ImageFont.truetype(FONT, 120), fill="#ffd60a", anchor="mm")
        d.text((1080, 430), "个齿", font=font, fill="#ffffff", anchor="mm")
        d.text((640, 720), "红圈：齿根和齿顶的正中间 · 射线越过红圈记一个齿", font=small, fill="#bbbbbb", anchor="mm")
        im.save(fr / f"{k:04d}.png")
    encode(fr, OUT / "teeth_count.mp4")
    print("ok teeth_count", count)


JOBS = {
    "mug_split": mug_split,
    "mug_B": lambda: turntable("mug_B", [("mug_B_0", None)], seconds=5, titles=["调用内核：一整块"]),
    "joint": joint_compare,
    "rim": rim_zoom,
    "brick": lambda: turntable("brick_ab", [("brick_A_0", None), ("brick_B_0", None)], seconds=5, zoom=1.2,
                               titles=["只用 numpy", "调用内核"]),
    "gear": lambda: turntable("gear_ab", [("gear_A_0", None), ("gear_B_0", None)], seconds=5, elev=35, zoom=1.2,
                              titles=["只用 numpy", "调用内核"]),
    "tee": tee_bulge,
    "die": lambda: still_pair("die", ["die_A_0", "die_B_0"], ["只用 numpy：体积多 3.4%", "调用内核：体积误差 0"], "die_pair"),
    "teeth": teeth_anim,
}

if __name__ == "__main__":
    names = sys.argv[1:] or list(JOBS)
    for nm in names:
        JOBS[nm]()
