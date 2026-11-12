"""第二期画面素材（kernel 环境）：python make_assets2.py [名字 ...] → assets2/
沿用第一期 make_assets 的镜头/编码工具；Opus/Fable 网格很密，统一不画三角边，用平滑着色。"""
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pyvista as pv
import trimesh
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).parent))
import check  # noqa: E402
import make_assets as ma  # noqa: E402

OUT = Path(r"E:\cad_lab") / "assets2"
OUT.mkdir(parents=True, exist_ok=True)
ma.OUT = OUT
RUNS, REFS = ma.RUNS, Path(r"E:\cad_lab\refs")
BG, W, H, FONT = ma.BG, ma.W, ma.H, ma.FONT
COL = {"A": "#f0a898", "A-opus": "#f0a898", "A-fable": "#c9a6ff", "B": "#ffd60a", "B-opus": "#ffd60a", "ref": "#9fb3c8"}


def load(run):
    if run.startswith("ref:"):
        m = trimesh.load(REFS / run[4:] / "model.stl", force="mesh", process=True)
        arm = "ref"
    else:
        tid, arm, _ = run.split("_")
        m, _, _ = check.load(arm[0], RUNS / run)
        if tid == "tee" and m.extents[1] > m.extents[2] + 10:
            m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    pm = pv.PolyData(np.asarray(m.vertices, float), np.hstack([np.full((len(m.faces), 1), 3), m.faces]).ravel())
    return m, pm, arm


def add(p, pm, arm, color=None):
    pm = pm.compute_normals(split_vertices=True, feature_angle=35, auto_orient_normals=True)
    p.add_mesh(pm, color=color or COL[arm], smooth_shading=True, specular=0.35, specular_power=20)


def label(path, texts):
    ma.label(path, texts)


def tiles(name, imgs, titles, foot=None, sep=True):
    w = W // len(imgs)
    im = Image.new("RGB", (W, H), BG)
    for j, t in enumerate(imgs):
        im.paste(Image.open(t).resize((w, H)), (j * w, 0))
    d = ImageDraw.Draw(im)
    if sep:
        for j in range(1, len(imgs)):
            d.line([(j * w, 0), (j * w, H)], fill="#555", width=3)
    if foot:
        d.rectangle([0, H - 72, W, H], fill=BG)
    im.save(OUT / name)
    tx = [(w * (j + 0.5), 50, t, 34 if len(imgs) < 3 else 30, "#ffffff") for j, t in enumerate(titles)]
    if foot:
        tx.append((W / 2, H - 40, foot, 26, "#bbbbbb"))
    label(OUT / name, tx)
    print("ok", name)


def cam_shot(run, out, focus, pos, size, parallel=None, color=None):
    m, pm, arm = load(run)
    p = ma.plotter(size=size)
    add(p, pm, arm, color)
    p.camera.focal_point, p.camera.position, p.camera.up = focus, pos, (0, 0, 1)
    if parallel:
        p.enable_parallel_projection()
        p.camera.parallel_scale = parallel
    p.screenshot(str(out))
    p.close()
    return out


def turn(name, runs, titles, seconds=5, fps=30, elev=20, zoom=1.15, foot=None):
    fr = OUT / f"_{name}_frames"
    fr.mkdir(exist_ok=True)
    for f in fr.glob("*.png"):
        f.unlink()
    loaded = [load(r) for r in runs]
    n = int(seconds * fps)
    for k in range(n):
        p = ma.plotter(shape=(1, len(runs)))
        for j, (m, pm, arm) in enumerate(loaded):
            p.subplot(0, j)
            add(p, pm, arm)
            p.camera_position = "iso"
            p.camera.elevation = elev
            p.camera.azimuth = 360 * k / n
            p.reset_camera()
            p.camera.zoom(zoom)
        f = fr / f"{k:04d}.png"
        p.screenshot(str(f))
        p.close()
        w = W / len(runs)
        tx = [(w * (j + 0.5), 46, t, 36 if len(runs) < 3 else 32, "#ffffff") for j, t in enumerate(titles)]
        if foot:
            tx.append((W / 2, H - 40, foot, 26, "#bbbbbb"))
        label(f, tx)
    ma.encode(fr, OUT / f"{name}.mp4", fps)
    print("ok", name)


# ---------- 各个素材 ----------

def reuse():
    src = Path(r"E:\cad_lab") / "assets"
    for f in ("mug_split.mp4", "web_repo.png"):
        shutil.copy2(src / f, OUT / f)
    print("ok reuse")


def mug_opus():
    turn("mug_opus", ["mug_A-opus_0"], ["Opus 光着手：一整块"], seconds=6)


def new3():
    turn("new3", ["bolt_A-opus_0", "spring_A-opus_0", "fan_A-opus_0"], ["M10 螺栓", "压缩弹簧", "风扇叶轮"], seconds=6, zoom=1.25,
         foot="三道新题 · 图为 Opus 光着手交的模型")


def joint2():
    """马克杯把手上端接口：上期 Sonnet 光着手 vs 这期 Opus 光着手。"""
    outs = []
    for run in ("mug_A_0", "mug_A-opus_0"):
        m, _, _ = load(run)
        v = np.asarray(m.vertices)
        near = v[(v[:, 0] > 40.5) & (v[:, 0] < 47) & (np.abs(v[:, 1]) < 10)]
        zj = float(np.percentile(near[:, 2], 97))
        outs.append(cam_shot(run, OUT / f"_joint_{run}.png", (41.0, 0.0, zj), (79, -46, zj + 22), (640, 760)))
    tiles("joint2.png", outs, ["上期 Sonnet 光着手：两块硬插", "Opus 光着手：平滑圆角，一整块"])


def bolt_zoom():
    """螺纹推近：Opus 光着手 vs Sonnet 加内核那次失败（下面三分之二是光杆）。"""
    outs = [cam_shot(r, OUT / f"_bolt_{r}.png", (0, 0, 21), (70, -70, 26), (640, 760), parallel=17)
            for r in ("bolt_A-opus_0", "bolt_B_1")]
    tiles("bolt_pair.png", outs, ["Opus 光着手：全长螺纹", "Sonnet 加内核：只做了顶端一段"],
          foot="螺杆长 30 毫米，要求全长都是螺纹")


def bolt_turn():
    fr = OUT / "_bolt_turn_frames"
    fr.mkdir(exist_ok=True)
    for f in fr.glob("*.png"):
        f.unlink()
    m, pm, arm = load("bolt_A-opus_0")
    n = 150
    for k in range(n):
        p = ma.plotter()
        add(p, pm, arm)
        q = k / (n - 1)
        q = q * q * (3 - 2 * q)
        ang = math.radians(-60 + 120 * k / n)
        dist = 120 - 55 * q
        fz = 18 + 6 * q
        p.camera.focal_point = (0, 0, fz)
        p.camera.position = (dist * math.cos(ang), dist * math.sin(ang), fz + 25 - 15 * q)
        p.camera.up = (0, 0, 1)
        f = fr / f"{k:04d}.png"
        p.screenshot(str(f))
        p.close()
        label(f, [(W / 2, 46, "Opus 光着手：1 次代码，38 秒，6 毛钱", 36, "#ffffff")])
    ma.encode(fr, OUT / "bolt_opus.mp4")
    print("ok bolt_opus")


def fan_pair():
    """叶片侧视：Opus 30 度 vs Sonnet 加内核那次 60 度。正交、沿叶片径向看过去。"""
    outs = []
    for run in ("fan_A-opus_0", "fan_B_1"):
        m, _, _ = load(run)
        # 找一片叶片的方向：半高、半径 25 处实体所在的角度
        z = m.bounds.mean(axis=0)[2]
        best = None
        for a in np.linspace(0, 2 * math.pi, 720, endpoint=False):
            pt = np.array([[25 * math.cos(a), 25 * math.sin(a), z]])
            if m.contains(pt)[0]:
                best = a
                break
        a = best or 0.0
        d = np.array([math.cos(a), math.sin(a), 0])
        foc = 25 * d + np.array([0, 0, z])
        pos = foc + 150 * d
        outs.append(cam_shot(run, OUT / f"_fan_{run}.png", tuple(foc), tuple(pos), (640, 760), parallel=13))
    tiles("fan_pair.png", outs, ["Opus 光着手：倾斜 30 度", "Sonnet 加内核：倾斜 60 度"], foot="顺着一片叶片往里看 · 要求相对水平面倾斜 30 度")


def tee_three():
    """三通接口三连：Fable 光着手 / Opus 加内核 / Opus 光着手。"""
    outs = []
    for run in ("tee_A-fable_0", "tee_B-opus_1", "tee_A-opus_1"):
        outs.append(cam_shot(run, OUT / f"_tee3_{run}.png", (0, 0, 12), (60, -90, 60), (720, 760), parallel=22))
    tiles("tee_three.png", outs, ["Fable 光着手", "Opus 加内核", "Opus 光着手"], foot="主管和支管交接处的 3 毫米圆角，同一个角度、同样放大")


def tee_top():
    """Opus 光着手那次的鼓包：俯视，画 ±15 毫米红线（和第一期同样的画法）。"""
    outs = []
    for run in ("tee_A-opus_1", "tee_A-fable_0"):
        m, pm, arm = load(run)
        p = ma.plotter(size=(640, 760))
        add(p, pm, arm)
        ctr = m.bounds.mean(axis=0)
        for y in (-15, 15):
            p.add_mesh(pv.Line((ctr[0] - 60, y, m.bounds[1][2] + 1), (ctr[0] + 60, y, m.bounds[1][2] + 1)), color="#ff4d4d", line_width=4)
        p.enable_parallel_projection()
        p.camera.focal_point = (ctr[0], 15, m.bounds[1][2])
        p.camera.position = (ctr[0], 15, m.bounds[1][2] + 250)
        p.camera.up = (0, 1, 0)
        p.camera.parallel_scale = 6
        out = OUT / f"_teetop_{run}.png"
        p.screenshot(str(out))
        p.close()
        outs.append(out)
    tiles("tee_bulge2.png", outs, ["Opus 光着手：鼓出红线，宽 31.76", "Fable 光着手：贴着红线，宽 30"],
          foot="俯视三通侧面交接处 · 红线是外径 30 毫米的边界")


def thread_profile():
    """测螺纹：0 度、90 度两个方向的半径曲线，真右旋错开 1/4 螺距。"""
    m, _, _ = load("bolt_A-opus_0")
    zs, r0 = check.radial_profile(m, 0, 0, 0.0, 16, 22, 0.01)
    _, r90 = check.radial_profile(m, 0, 0, math.pi / 2, 16, 22, 0.01)
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 30)
    fs = ImageFont.truetype(FONT, 24)
    X0, X1 = 120, 1200
    rows = [(r0, "#7cc6f0", "0 度方向", 250), (r90, "#ffd60a", "转 90 度", 500)]
    sx = (X1 - X0) / (zs[-1] - zs[0])
    for r, col, name, yb in rows:
        pts = [(X0 + (z - zs[0]) * sx, yb + 90 - (rr - 4.0) * 150) for z, rr in zip(zs, r)]
        d.line(pts, fill=col, width=4)
        d.text((X0, yb - 125), name + "：从轴心往外量到螺纹表面的距离", font=f, fill=col)
    # 标出同一个牙顶在两条曲线上的位置
    k0 = int(np.argmax(r0[: int(1.5 / 0.01)]))
    z0 = zs[k0]
    z90 = z0 + 0.375
    for z, yb, col in ((z0, 250, "#7cc6f0"), (z90, 500, "#ffd60a")):
        x = X0 + (z - zs[0]) * sx
        d.line([(x, yb - 75), (x, 650)], fill=col, width=2)
    x0, x9 = X0 + (z0 - zs[0]) * sx, X0 + (z90 - zs[0]) * sx
    d.line([(x0, 660), (x9, 660)], fill="#ffffff", width=4)
    d.text((W / 2, 700), "往上错开 0.375 毫米 = 四分之一螺距 → 真螺旋、右旋", font=f, fill="#ffffff", anchor="mm")
    d.text((W - 30, 740), "横轴：沿螺杆的高度（6 毫米）· 曲线来自 Opus 交的螺栓", font=fs, fill="#888888", anchor="rm")
    im.save(OUT / "thread_profile.png")
    print("ok thread_profile")


def spring_section():
    """弹簧竖剖面（钢丝截面 + 间距）和离底面 0.1 毫米的横切面。"""
    m, _, _ = load("spring_A-opus_0")
    (x0, y0, z0), (x1, y1, z1) = m.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    sec = m.section(plane_origin=(cx, cy, 0), plane_normal=(0, 1, 0))
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 28)
    S = 15.0
    P = lambda x, z: (330 + (x - cx) * S, 700 - (z - z0) * S)
    cents = []
    for poly in sec.discrete:
        d.polygon([P(p[0], p[2]) for p in poly], fill="#f0a898", outline="#ffffff")
        c = poly.mean(axis=0)
        if c[0] > cx:
            cents.append(c[2])
    cents.sort()
    for a, b in zip(cents, cents[1:]):
        xa = P(cx + 13, 0)[0]
        ya, yb = P(0, a)[1], P(0, b)[1]
        d.line([(xa, ya), (xa, yb)], fill="#ffd60a", width=3)
        d.text((xa + 12, (ya + yb) / 2), f"{b - a:.1f}", font=f, fill="#ffd60a", anchor="lm")
    d.line([P(cx - 14, z0), P(cx + 14, z0)], fill="#ff6b6b", width=2)
    d.text((330, 40), "竖着剖开：数钢丝、量间距（毫米）", font=f, fill="#ffffff", anchor="mm")
    # 右：离底面 0.1 毫米的横切面，Opus 的 vs 没磨平的假弹簧
    for j, (mm, name) in enumerate(((m, "Opus 的：磨平，切出一大片"), (trimesh.load(REFS / "spring_unground" / "model.stl"), "没磨平：只有一个小点"))):
        s = mm.section(plane_origin=(0, 0, mm.bounds[0][2] + 0.1), plane_normal=(0, 0, 1))
        ox, oy = 880, 210 + j * 300
        ccx, ccy = mm.bounds.mean(axis=0)[:2]
        d.ellipse([ox - 11 * 9, oy - 11 * 9, ox + 11 * 9, oy + 11 * 9], outline="#555555", width=2)
        if s is not None:
            for poly in s.discrete:
                d.polygon([(ox + (p[0] - ccx) * 9, oy - (p[1] - ccy) * 9) for p in poly], fill="#ffd60a")
        d.text((ox, oy + 125), name, font=f, fill="#ffffff", anchor="mm")
    d.text((880, 40), "离底面 0.1 毫米横切一刀", font=f, fill="#ffffff", anchor="mm")
    im.save(OUT / "spring_section.png")
    print("ok spring_section", [round(x, 1) for x in cents])


def fan_section():
    m, _, _ = load("fan_A-opus_0")
    z = m.bounds.mean(axis=0)[2]
    s = m.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1))
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 30)
    S, C = 10.5, (470, 385)
    for poly in s.discrete:
        d.polygon([(C[0] + p[0] * S, C[1] - p[1] * S) for p in poly], fill="#f0a898", outline="#ffffff")
    r = 25 * S
    d.ellipse([C[0] - r, C[1] - r, C[0] + r, C[1] + r], outline="#7cc6f0", width=3)
    k = 0
    for a in np.linspace(0, 2 * math.pi, 3600, endpoint=False):
        pt = np.array([[25 * math.cos(a), 25 * math.sin(a), z]])
        if m.contains(pt)[0]:
            x, y = C[0] + 25 * math.cos(a) * S, C[1] - 25 * math.sin(a) * S
            d.ellipse([x - 4, y - 4, x + 4, y + 4], fill="#ffd60a")
    d.text((1000, 260), "半高处横切", font=f, fill="#ffffff", anchor="mm")
    d.text((1000, 320), "蓝圈：半径 25 毫米", font=f, fill="#7cc6f0", anchor="mm")
    d.text((1000, 380), "黄点：碰到叶片", font=f, fill="#ffd60a", anchor="mm")
    d.text((1000, 470), "5 段 → 5 片叶片", font=f, fill="#ffffff", anchor="mm")
    d.text((1000, 530), "每段宽 3.0 毫米", font=f, fill="#ffffff", anchor="mm")
    d.text((1000, 590), "1.5 ÷ 3.0 → 倾斜 30 度", font=f, fill="#ffffff", anchor="mm")
    im.save(OUT / "fan_section.png")
    print("ok fan_section")


def fakes():
    """我们自己造的四个假零件，全部被判定拦下。"""
    outs = []
    specs = [("ref:bolt_rings", (0, 0, 21), (70, -70, 26), 17), ("ref:bolt_left", (0, 0, 21), (70, -70, 26), 17),
             ("ref:spring_unground", (0, 0, 21), (70, -70, 30), 25), ("ref:fan_vertical", (0, 0, 6), (60, -70, 60), 34)]
    for run, foc, pos, ps in specs:
        outs.append(cam_shot(run, OUT / f"_fake_{run[4:]}.png", foc, pos, (480, 760), parallel=ps))
    tiles("fakes.png", outs, ["同心环冒充螺纹 ×", "左旋螺纹 ×", "两端没磨平 ×", "叶片竖直 ×"], foot="我们自己造的假零件：全部被判定拦下")


JOBS = {"reuse": reuse, "mug_opus": mug_opus, "new3": new3, "joint2": joint2, "bolt_pair": bolt_zoom, "bolt_turn": bolt_turn,
        "fan_pair": fan_pair, "tee_three": tee_three, "tee_top": tee_top, "thread": thread_profile, "spring": spring_section,
        "fan_section": fan_section, "fakes": fakes}

if __name__ == "__main__":
    for nm in sys.argv[1:] or list(JOBS):
        JOBS[nm]()
