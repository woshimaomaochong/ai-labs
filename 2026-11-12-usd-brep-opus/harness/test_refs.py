"""给新判定做对照样本：正确的螺栓/弹簧/叶轮，和几种常见「假」做法（同心环冒充螺纹、左旋、没磨平、叶片竖直）。
用 manifold3d 造，存 refs/<名字>/model.stl，再逐个跑 check.py 看判定对不对。"""
import json
import math
import subprocess
import sys
from pathlib import Path

import manifold3d as mf
import numpy as np
import trimesh

ROOT = Path(r"E:\cad_lab")
OUT = ROOT / "refs"
sys.stdout.reconfigure(encoding="utf-8")


def to_tm(man):
    g = man.to_mesh()
    return trimesh.Trimesh(np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts), process=True)


def thread_profile(u, p=1.5, rmaj=5.0, rmin=4.08):
    """轴向位置 u（一个螺距内）→ 半径：梯形牙（近似 60° 牙型）。"""
    u = u % p
    h = rmaj - rmin
    flank = h * math.tan(math.radians(30))  # 半牙侧在轴向的宽度
    crest, root = p / 8, p / 4
    # 0..root/2 牙底，再爬升 flank，牙顶 crest，下降 flank，牙底
    a = root / 2
    if u < a:
        return rmin
    if u < a + flank:
        return rmin + h * (u - a) / flank
    if u < a + flank + crest:
        return rmaj
    if u < a + 2 * flank + crest:
        return rmaj - h * (u - a - flank - crest) / flank
    return rmin


def bolt(kind="ok"):
    hexcs = mf.CrossSection.circle(17 / math.sqrt(3), 6)
    head = mf.Manifold.extrude(hexcs, 6.4)
    L, p = 30.0, 1.5
    if kind == "rings":
        pts = [(0, 0)] + [(thread_profile(z), z) for z in np.arange(0, L, 0.05)] + [(thread_profile(L), L), (0, L)]
        shank = mf.Manifold.revolve(mf.CrossSection([[(r, z) for r, z in pts]]), 128)
    else:
        sign = -1 if kind == "left" else 1
        N = 720
        poly = []
        for k in range(N):
            phi = 2 * math.pi * k / N
            u = (-sign * phi / (2 * math.pi)) * p  # 右旋：角度增加时牙沿 +z 前进 → 截面在 z=0 处 r(φ)=f(−φp/2π)
            r = thread_profile(u)
            poly.append((r * math.cos(phi), r * math.sin(phi)))
        cs = mf.CrossSection([poly])
        shank = mf.Manifold.extrude(cs, L, n_divisions=int(L / p * 48), twist_degrees=sign * 360 * L / p)
    shank = shank.translate((0, 0, 6.4))
    return to_tm(head + shank)


def tube_along(path, r=1.0, seg=24):
    """沿折线扫圆管（自己算顶点），两端封口。"""
    path = np.asarray(path)
    n = len(path)
    t = np.gradient(path, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    up = np.array([0, 0, 1.0])
    rings = []
    for i in range(n):
        a = np.cross(t[i], up)
        a /= np.linalg.norm(a)
        b = np.cross(t[i], a)
        ang = np.linspace(0, 2 * math.pi, seg, endpoint=False)
        rings.append(path[i] + r * (np.cos(ang)[:, None] * a + np.sin(ang)[:, None] * b))
    V = np.vstack(rings + [path[:1], path[-1:]])
    F = []
    for i in range(n - 1):
        for j in range(seg):
            a0, a1 = i * seg + j, i * seg + (j + 1) % seg
            b0, b1 = a0 + seg, a1 + seg
            F += [(a0, b0, a1), (a1, b0, b1)]
    c0, c1 = n * seg, n * seg + 1
    for j in range(seg):
        F.append((c0, (j + 1) % seg, j))
        F.append((c1, (n - 1) * seg + j, (n - 1) * seg + (j + 1) % seg))
    m = trimesh.Trimesh(V, np.array(F), process=True)
    m.fix_normals()
    return m


def spring(kind="ok"):
    # 中心线：收紧圈 1 圈（2.5）+ 工作圈 6 圈（6）+ 收紧圈 1 圈（2.5）= 41；加线径后 43，两端各磨 1.5 → 40
    zs, ph = [], []
    for k in range(8 * 180 + 1):
        turn = k / 180
        if turn <= 1:
            z = 2.5 * turn
        elif turn <= 7:
            z = 2.5 + 6 * (turn - 1)
        else:
            z = 38.5 + 2.5 * (turn - 7)
        zs.append(z)
        ph.append(2 * math.pi * turn)
    path = np.column_stack([10 * np.cos(ph), 10 * np.sin(ph), np.array(zs) - 1.5 + 1.0])  # 中心线最低点 z=−0.5
    m = tube_along(path)
    if kind == "unground":
        m.apply_translation((0, 0, -m.bounds[0][2]))
        return m
    mm = mf.Manifold(mf.Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))
    box = mf.Manifold.cube((60, 60, 40)).translate((-30, -30, 0))
    return to_tm(mm ^ box)


def fan(kind="ok"):
    hub = mf.Manifold.cylinder(12, 10, 10, 96) - mf.Manifold.cylinder(14, 3, 3, 48).translate((0, 0, -1))
    tilt = 90 if kind == "vertical" else 30
    chord = 20.0 if tilt == 30 else 10.0
    blade = mf.Manifold.cube((21, chord, 1.5), center=True).rotate((tilt, 0, 0)).translate((19.0, 0, 6))
    out = hub
    for i in range(5):
        out = out + blade.rotate((0, 0, 72 * i))
    out = out ^ mf.Manifold.cylinder(12, 30, 30, 256)
    return to_tm(out)


CASES = {"bolt": ["ok", "rings", "left"], "spring": ["ok", "unground"], "fan": ["ok", "vertical"]}
if __name__ == "__main__":
    for tid, kinds in CASES.items():
        for k in kinds:
            rd = OUT / f"{tid}_{k}"
            rd.mkdir(parents=True, exist_ok=True)
            m = {"bolt": bolt, "spring": spring, "fan": fan}[tid](k)
            m.export(rd / "model.stl")
            p = subprocess.run([sys.executable, str(ROOT / "harness" / "check.py"), tid, "A", str(rd)], capture_output=True)
            try:
                r = json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])
                extra = r.get("thread") or r.get("spring") or r.get("fan")
                print(f"{tid}_{k:9s} 过={r['pass']} 体积={r['volume'] and round(r['volume'])} 孔={r['genus']} {r['items']} {extra}")
            except Exception:
                print(tid, k, "判定出错", p.stderr.decode("utf-8", "replace")[-800:])
