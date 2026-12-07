"""Reusable 3-D Gaussian Splat World renderer for the pDigger Outdoors SDK.

Combines:
  - Clean flat metric yard ground surfels (with dark-slate studio vignette horizon fade, optional raised zone
    decks, and optional voxel-denoised vertical `Scene3D` structures)
  - Curved parametric automotive & human 3-D Gaussian splats from `tools/live_splat_4090.py` + the compact
    shippable 76 KB `SplatAssistNet` neural relighting/appearance weights (`tools/weights/splat_assist_v1.npz`)
  - `gsplat.rasterization(..., render_mode="RGB+ED")` with true 3-D depth-occluded glowing ground footprints,
    front-bumper trajectory ribbons, and floating vehicle/worker labels.

Works both with live multi-view camera streams (`LiveGsplatTrackSolver`) and directly from any `Yard` or
`Replay` snapshot (`boxes_3d(now)`). Optional runtime deps: `torch`, `gsplat`, `numpy`, `Pillow`.
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pdigger_outdoors_sdk.scene3d import Box3D, Scene3D

PANEL_RGB = (14, 19, 24)
CHIP_RGB = (11, 16, 20)
BORDER_RGB = (52, 72, 82)
CYAN_RGB = (68, 218, 242)
BLUE_RGB = (74, 174, 238)
ORANGE_RGB = (244, 154, 84)
YELLOW_RGB = (238, 200, 108)
TEAL_RGB = (42, 206, 172)


def _load_render_deps() -> tuple[Any, Any, Any, Any, Any, Any]:
    torch = importlib.import_module("torch")
    gsplat = importlib.import_module("gsplat")
    np = importlib.import_module("numpy")
    pil_img = importlib.import_module("PIL.Image")
    pil_draw = importlib.import_module("PIL.ImageDraw")
    pil_font = importlib.import_module("PIL.ImageFont")
    return torch, gsplat, np, pil_img, pil_draw, pil_font


def voxel_statistical_denoise(xyz: Any, *, voxel_size: float = 0.16, min_nbrs: int = 16) -> Any:
    """Fast vectorized 3-D voxel neighborhood filter eliminating isolated confetti/edge outlier points."""
    np = importlib.import_module("numpy")
    pts = np.asarray(xyz, dtype=np.float32)
    if len(pts) == 0:
        return np.zeros((0,), dtype=bool)
    q = np.floor(pts / voxel_size).astype(np.int64)
    qi = q - q.min(axis=0)
    dims = qi.max(axis=0) + 3
    sx = int(dims[1] * dims[2])
    sy = int(dims[2])
    flat = (qi[:, 0] + 1) * sx + (qi[:, 1] + 1) * sy + (qi[:, 2] + 1)
    uniq, inv, cnts = np.unique(flat, return_inverse=True, return_counts=True)
    nbr_sum = cnts[inv].astype(np.int32)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if dx == 0 and dy == 0 and dz == 0:
                    continue
                q_off = flat + dx * sx + dy * sy + dz
                pos = np.searchsorted(uniq, q_off)
                valid = pos < len(uniq)
                hit = np.zeros(len(flat), dtype=bool)
                hit[valid] = uniq[pos[valid]] == q_off[valid]
                nbr_sum[hit] += cnts[pos[hit]]
    return nbr_sum >= min_nbrs


def look_at_cv(
    eye: Sequence[float],
    target: Sequence[float],
    up: Sequence[float] = (0.0, 0.0, 1.0),
) -> Any:
    """Compute an OpenCV world-to-camera 4x4 matrix looking from `eye` toward `target`."""
    np = importlib.import_module("numpy")
    eye_v = np.asarray(eye, dtype=np.float64)
    tgt_v = np.asarray(target, dtype=np.float64)
    up_v = np.asarray(up, dtype=np.float64)
    fwd = tgt_v - eye_v
    fwd /= max(1e-9, float(np.linalg.norm(fwd)))
    right = np.cross(fwd, up_v)
    right /= max(1e-9, float(np.linalg.norm(right)))
    down = np.cross(fwd, right)
    rot = np.stack([right, down, fwd], axis=0)
    w2c = np.eye(4, dtype=np.float64)
    w2c[:3, :3] = rot
    w2c[:3, 3] = -rot @ eye_v
    return w2c


def project_cv(pts: Any, w2c: Any, k_mat: Any) -> tuple[Any, Any]:
    """Project world-space (N, 3) points into image pixels (u, v, z) with OpenCV intrinsics."""
    np = importlib.import_module("numpy")
    p = (np.asarray(pts, dtype=np.float64) @ w2c[:3, :3].T) + w2c[:3, 3]
    z = p[:, 2]
    ok = z > 0.5
    safe_z = np.where(ok, z, 1.0)
    u = k_mat[0, 2] + k_mat[0, 0] * (p[:, 0] / safe_z)
    v = k_mat[1, 2] + k_mat[1, 1] * (p[:, 1] / safe_z)
    return np.stack([u, v, z], axis=1), ok


def build_metric_ground_gaussians(
    *,
    center_xy: tuple[float, float] = (3.0, 2.0),
    radii_xy: tuple[float, float] = (24.0, 14.5),
    step: float = 0.16,
    grid_lines: bool = True,
    device: str = "cuda",
) -> dict[str, Any]:
    """Create a clean flat dark-asphalt studio yard plane with smooth dark-slate horizon vignette."""
    torch, _gsplat, np, _pi, _pd, _pf = _load_render_deps()
    cx, cy = center_xy
    rx, ry = radii_xy
    xs = np.arange(cx - rx * 1.05, cx + rx * 1.05, step, dtype=np.float32)
    ys = np.arange(cy - ry * 1.05, cy + ry * 1.05, step, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    wx, wy = gx.ravel(), gy.ravel()
    r_ell = np.hypot((wx - cx) / max(1.0, rx), (wy - cy) / max(1.0, ry))
    keep = r_ell <= 1.05
    wx, wy, r_ell = wx[keep], wy[keep], r_ell[keep]

    # Subtle asphalt concrete base + crisp metric grid lines fading smoothly into studio slate
    base = np.tile(np.array([0.23, 0.25, 0.27], dtype=np.float32), (len(wx), 1))
    if grid_lines:
        on_grid = (np.abs((wx + 0.05) % 4.0) < step * 0.65) | (np.abs((wy + 0.05) % 4.0) < step * 0.65)
        base[on_grid] = np.array([0.30, 0.34, 0.38], dtype=np.float32)

    fade = np.clip(1.0 - (r_ell - 0.68) / 0.37, 0.0, 1.0).astype(np.float32)
    fade = fade * fade * (3.0 - 2.0 * fade)
    bg = np.array([PANEL_RGB[0] / 255.0, PANEL_RGB[1] / 255.0, PANEL_RGB[2] / 255.0], dtype=np.float32)
    cols = base * fade[:, None] + bg[None, :] * (1.0 - fade[:, None])
    opac = (0.12 + 0.85 * fade).astype(np.float32)

    pts = np.stack([wx, wy, np.full_like(wx, -0.01)], axis=1)
    quats = np.zeros((len(pts), 4), dtype=np.float32)
    quats[:, 0] = 1.0
    scales = np.tile(np.array([step * 0.72, step * 0.72, 0.012], dtype=np.float32), (len(pts), 1))
    dev = torch.device(device)
    return {
        "means": torch.from_numpy(pts).to(dev),
        "quats": torch.from_numpy(quats).to(dev),
        "scales": torch.from_numpy(scales).to(dev),
        "opacities": torch.from_numpy(opac).to(dev),
        "colors": torch.from_numpy(cols).to(dev),
    }


def scene3d_to_vertical_gaussians(
    scene: Scene3D,
    *,
    min_z: float = 0.34,
    max_z: float = 5.0,
    voxel_size: float = 0.16,
    min_nbrs: int = 16,
    device: str = "cuda",
) -> dict[str, Any]:
    """Convert vertical `Scene3D` points (`z >= min_z`) into denoised static Gaussians (never buries ground cars)."""
    torch, _gsplat, np, _pi, _pd, _pf = _load_render_deps()
    live_mod = importlib.import_module("live_splat_4090")
    dev = torch.device(device)
    if not scene.points:
        empty3 = torch.zeros((0, 3), dtype=torch.float32, device=dev)
        return {
            "means": empty3,
            "quats": torch.zeros((0, 4), dtype=torch.float32, device=dev),
            "scales": empty3,
            "opacities": torch.zeros((0,), dtype=torch.float32, device=dev),
            "colors": empty3,
        }
    xyz = np.array([[p.x, p.y, p.z] for p in scene.points], dtype=np.float32)
    nrm = np.array([[p.nx, p.ny, p.nz] for p in scene.points], dtype=np.float32)
    rgb = np.array([[p.r / 255.0, p.g / 255.0, p.b / 255.0] for p in scene.points], dtype=np.float32)
    keep = (xyz[:, 2] >= min_z) & (xyz[:, 2] <= max_z)
    xyz, nrm, rgb = xyz[keep], nrm[keep], rgb[keep]
    if len(xyz) > 0 and min_nbrs > 1:
        ok = voxel_statistical_denoise(xyz, voxel_size=voxel_size, min_nbrs=min_nbrs)
        xyz, nrm, rgb = xyz[ok], nrm[ok], rgb[ok]
    pts_t = torch.from_numpy(xyz).to(dev)
    nrm_t = torch.from_numpy(nrm).to(dev)
    quats_t = live_mod._normals_to_quats_gpu(nrm_t, torch)
    scales_t = torch.tensor([0.048, 0.048, 0.014], dtype=torch.float32, device=dev).expand(len(pts_t), 3).contiguous()
    opac_t = torch.full((len(pts_t),), 0.94, dtype=torch.float32, device=dev)
    return {
        "means": pts_t,
        "quats": quats_t,
        "scales": scales_t,
        "opacities": opac_t,
        "colors": torch.from_numpy(rgb).to(dev),
    }


def build_box_splats(
    boxes: Sequence[Box3D],
    *,
    assist_weights: str | Path | None = None,
    use_default_assist: bool = True,
    device: str = "cuda",
) -> dict[str, dict[str, Any]]:
    """Build world-space curved automotive & human Gaussian splats directly from SDK `Box3D` objects.

    Useful when rendering from a `Replay` recording or `Yard.now()` snapshot without raw camera streams.
    Automatically applies the shippable 76 KB `SplatAssistNet` neural relighting weights when present.
    """
    torch, _gsplat, _np, _pi, _pd, _pf = _load_render_deps()
    live_mod = importlib.import_module("live_splat_4090")
    dev = torch.device(device)
    w_path = (
        Path(assist_weights)
        if assist_weights is not None
        else (live_mod.DEFAULT_ASSIST_WEIGHTS if use_default_assist else None)
    )
    assist_net = live_mod.SplatAssistNet.from_npz(w_path, dev) if (w_path is not None and w_path.exists()) else None

    out: dict[str, dict[str, Any]] = {}
    with torch.no_grad():
        for box in boxes:
            tid = box.visit or box.id
            st = live_mod._StructuredTrackState(box, dev)
            if assist_net is not None:
                st.recompute_shaded_colors(torch, assist_net=assist_net)
            rad = math.radians(box.heading_deg)
            cos_h, sin_h = math.cos(rad), math.sin(rad)
            r_obj = torch.tensor(
                [[cos_h, -sin_h, 0.0], [sin_h, cos_h, 0.0], [0.0, 0.0, 1.0]],
                dtype=torch.float32,
                device=dev,
            )
            t_obj = torch.tensor(box.center, dtype=torch.float32, device=dev)
            w_means = st.surf_means @ r_obj.T + t_obj
            w_quats = live_mod._quat_mul_yaw(st.surf_quats, rad, torch)
            out[tid] = {
                "means": w_means,
                "quats": w_quats,
                "scales": st.surf_scales,
                "opacities": st.surf_opacities,
                "colors": st.surf_colors,
                "box": box,
            }
    return out


def render_splat_frame(
    static_gaussians: Mapping[str, Any],
    dynamic_splats: Mapping[str, Mapping[str, Any]],
    boxes: Sequence[Box3D],
    *,
    eye: Sequence[float],
    target: Sequence[float],
    width: int = 1280,
    height: int = 720,
    focal_px: float = 1020.0,
    paths_by_id: Mapping[str, Sequence[tuple[float, float, float]]] | None = None,
    banner: str = "3-D GAUSSIAN SPLAT WORLD  ·  NEURAL-ASSISTED LIVE VEHICLES",
    device: str = "cuda",
) -> Any:
    """Render one annotated 3-D Gaussian Splat frame (PIL Image) with RGB+ED 3-D occlusion."""
    torch, gsplat, np, pil_img, pil_draw, pil_font = _load_render_deps()
    dev = torch.device(device)

    parts_m = [static_gaussians["means"]]
    parts_q = [static_gaussians["quats"]]
    parts_s = [static_gaussians["scales"]]
    parts_o = [static_gaussians["opacities"]]
    parts_c = [static_gaussians["colors"]]
    for item in dynamic_splats.values():
        parts_m.append(item["means"])
        parts_q.append(item["quats"])
        parts_s.append(item["scales"])
        parts_o.append(item["opacities"])
        parts_c.append(item["colors"])

    all_m = torch.cat(parts_m, dim=0)
    all_q = torch.cat(parts_q, dim=0)
    all_s = torch.cat(parts_s, dim=0)
    all_o = torch.cat(parts_o, dim=0)
    all_c = torch.cat(parts_c, dim=0)

    k_np = np.array(
        [[focal_px, 0.0, width * 0.5], [0.0, focal_px, height * 0.52], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    k_gpu = torch.tensor(k_np, dtype=torch.float32, device=dev).unsqueeze(0)
    bg_gpu = torch.tensor(
        [PANEL_RGB[0] / 255.0, PANEL_RGB[1] / 255.0, PANEL_RGB[2] / 255.0],
        dtype=torch.float32,
        device=dev,
    ).view(1, 1, 3)
    w2c = look_at_cv(eye, target)
    w2c_gpu = torch.tensor(w2c, dtype=torch.float32, device=dev).unsqueeze(0)

    with torch.no_grad():
        render_ed, alpha_r, _ = gsplat.rasterization(
            means=all_m,
            quats=all_q,
            scales=all_s,
            opacities=all_o,
            colors=all_c,
            viewmats=w2c_gpu,
            Ks=k_gpu,
            width=width,
            height=height,
            render_mode="RGB+ED",
        )
    rgb = (render_ed[0, ..., :3] + (1.0 - alpha_r[0]) * bg_gpu).clamp(0.0, 1.0)
    depth_map = render_ed[0, ..., 3].cpu().numpy()
    im = pil_img.fromarray((rgb.cpu().numpy() * 255.0).astype(np.uint8))
    draw = pil_draw.Draw(im, "RGBA")
    f_chip = pil_font.load_default()

    # Draw smooth curved ground trajectory ribbons starting cleanly at each vehicle's front bumper
    if paths_by_id:
        for box in boxes:
            tid = box.visit or box.id
            pts_3d = paths_by_id.get(tid)
            if not pts_3d or len(pts_3d) < 2:
                continue
            bcol = ORANGE_RGB if box.kind == "person" else (CYAN_RGB if box.size[0] >= 10.0 else BLUE_RGB)
            proj_p, ok_p = project_cv(pts_3d, w2c, k_np)
            pts2d = [(float(proj_p[k, 0]), float(proj_p[k, 1])) for k in range(len(pts_3d)) if ok_p[k]]
            if len(pts2d) >= 2:
                draw.line(pts2d, fill=(*bcol, 88), width=8 if box.size[0] >= 10.0 else 4, joint="curve")
                draw.line(pts2d, fill=(*bcol, 230), width=3 if box.size[0] >= 10.0 else 2, joint="curve")

    # Draw sleek depth-occluded ground footprints + short corner ticks + floating chips
    for box in boxes:
        is_semi = box.size[0] >= 10.0
        bcol = (
            ORANGE_RGB
            if box.kind == "person"
            else (CYAN_RGB if is_semi else (YELLOW_RGB if box.type == "utv" else BLUE_RGB))
        )
        corners = np.asarray(box.corners(), dtype=np.float64)
        proj, ok = project_cv(corners, w2c, k_np)
        if not np.all(ok):
            continue
        c_proj, c_ok = project_cv([box.center], w2c, k_np)
        if not c_ok[0]:
            continue
        cu, cv, cz = round(float(c_proj[0, 0])), round(float(c_proj[0, 1])), float(c_proj[0, 2])
        if 0 <= cu < width and 0 <= cv < height:
            z_ren = float(depth_map[cv, cu])
            if z_ren > 0.5 and z_ren < cz - max(1.6, box.size[0] * 0.55):
                continue
        base_pts = [(float(proj[i, 0]), float(proj[i, 1])) for i in (0, 1, 2, 3, 0)]
        draw.line(base_pts, fill=(*bcol, 65), width=5 if is_semi else 3)
        draw.line(base_pts, fill=(*bcol, 210), width=2 if is_semi else 1)
        for b_i, t_i in ((0, 4), (1, 5), (2, 6), (3, 7)):
            p0 = proj[b_i, :2]
            p1 = proj[b_i, :2] + 0.14 * (proj[t_i, :2] - proj[b_i, :2])
            draw.line([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1]))], fill=(*bcol, 165), width=1)
        lx = float(np.mean(proj[4:8, 0]))
        ly = float(np.min(proj[4:8, 1])) - 10.0
        if 24 < lx < width - 24 and 44 < ly < height - 24:
            label = (box.type or box.kind or "object").replace("_", "-")
            if box.speed_mps is not None and box.speed_mps > 0.2:
                label = f"{label} · {box.speed_mps:.1f} m/s"
            tw = len(label) * 7 + 16
            draw.rounded_rectangle(
                (lx - tw * 0.5, ly - 18, lx + tw * 0.5, ly + 4),
                radius=6,
                fill=(*CHIP_RGB, 224),
                outline=bcol,
                width=1,
            )
            draw.text((lx - tw * 0.5 + 8, ly - 13), label, font=f_chip, fill=bcol)

    if banner:
        bw = len(banner) * 7 + 22
        draw.rounded_rectangle((18, 16, 18 + bw, 42), radius=7, fill=(*CHIP_RGB, 232), outline=CYAN_RGB, width=1)
        draw.text((28, 23), banner, font=f_chip, fill=CYAN_RGB)
    stat = f"{len(all_m):,} splats · 76 KB neural assist"
    sw = len(stat) * 7 + 22
    draw.rounded_rectangle(
        (width - 18 - sw, 16, width - 18, 42),
        radius=7,
        fill=(*CHIP_RGB, 232),
        outline=BORDER_RGB,
        width=1,
    )
    draw.text((width - 18 - sw + 10, 23), stat, font=f_chip, fill=TEAL_RGB)
    return im
