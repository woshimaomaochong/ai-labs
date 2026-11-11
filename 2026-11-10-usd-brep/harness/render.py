"""把一次结果渲染成图（kernel 环境）：python render.py <task_id> <A|B> <run_dir> [chord]
输出 run_dir/view_iso.png（整体）、view_cut.png（沿中心剖开）。B 组按 chord（弦高容差，默认 0.02 毫米）重新细分精确实体。"""
import sys
from pathlib import Path

import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).parent))
import check  # noqa: E402

pv.OFF_SCREEN = True
INK = "#1c1c1e"
BODY = {"A": "#f2b8ae", "B": "#ffd60a"}


def to_pv(m):
    faces = np.hstack([np.full((len(m.faces), 1), 3), m.faces]).ravel()
    return pv.PolyData(np.asarray(m.vertices), faces)


def shot(mesh, out, arm, cut=False, size=(1200, 1000)):
    p = pv.Plotter(off_screen=True, window_size=size)
    p.set_background("#eeede8")
    if cut:
        c = mesh.center
        mesh = mesh.clip(normal="y", origin=c, invert=False)
    p.add_mesh(mesh, color=BODY[arm], show_edges=(arm == "A"), edge_color="#7a5a52", line_width=0.4,
               smooth_shading=(arm == "B"), specular=0.3)
    p.camera_position = "iso"
    p.camera.azimuth = 25
    p.camera.elevation = 10
    p.reset_camera()
    p.camera.zoom(1.15)
    p.screenshot(str(out))
    p.close()


if __name__ == "__main__":
    tid, arm, rd = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    m, exact, err = check.load(arm, rd)
    if m is None:
        print("没有模型：", err)
        sys.exit(1)
    pm = to_pv(m)
    shot(pm, rd / "view_iso.png", arm)
    shot(pm, rd / "view_cut.png", arm, cut=True)
    print("ok", rd)
