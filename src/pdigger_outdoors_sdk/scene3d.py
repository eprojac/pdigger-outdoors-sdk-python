"""3-D oriented boxes, Marigold depth/normals/albedo point clouds, and annotated splat-world exports.

This module uses only the Python standard library so core SDK dependencies stay minimal (`httpx` only),
while accepting either plain sequences or NumPy-like 2-D/3-D arrays for Marigold depth, normals, and albedo maps.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import Frame, FrameObject, Now, YardObject
from .text import cargo_words, load_words

__all__ = [
    "DEFAULT_SIZE_M",
    "Box3D",
    "CameraCalibration",
    "CameraObservation",
    "GaussianSplat",
    "MovingObjectSplat",
    "MovingSplatTracker",
    "Point3D",
    "Scene3D",
    "SplatFrame",
    "boxes_3d",
    "estimate_moving_splats",
    "export_splat_world",
    "moving_object_mask",
]

DEFAULT_SIZE_M: dict[str, tuple[float, float, float]] = {
    "semi_trailer": (16.5, 2.55, 3.9),
    "semi_tractor": (6.2, 2.5, 3.6),
    "straight_truck": (9.0, 2.5, 3.3),
    "pickup": (5.5, 1.9, 1.9),
    "car": (4.5, 1.8, 1.5),
    "utv": (3.0, 1.5, 1.9),
    "skid_steer": (3.2, 1.8, 2.1),
    "wheel_loader": (7.5, 2.6, 3.3),
    "tractor": (5.0, 2.4, 2.9),
    "forklift": (3.2, 1.2, 2.2),
    "other_machinery": (6.0, 2.5, 3.0),
    "freight_rail_wagon": (14.0, 3.0, 3.4),
    "locomotive": (16.0, 3.1, 4.2),
    "human": (0.65, 0.65, 1.75),
}

_EDGE_PAIRS: tuple[tuple[int, int], ...] = (
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 0),
    (4, 5),
    (5, 6),
    (6, 7),
    (7, 4),
    (0, 4),
    (1, 5),
    (2, 6),
    (3, 7),
)


def _size_for(obj: YardObject | FrameObject) -> tuple[float, float, float]:
    if obj.size_m is not None:
        return obj.size_m
    if obj.kind == "person":
        return DEFAULT_SIZE_M["human"]
    return DEFAULT_SIZE_M.get(obj.type or "", (4.5, 1.8, 1.6))


def _load_text(obj: YardObject | FrameObject) -> str | None:
    if isinstance(obj, YardObject):
        return load_words(obj.load)
    if obj.load is None:
        return None
    text_val = obj.load.get("text")
    if isinstance(text_val, str) and text_val:
        return text_val
    state = obj.load.get("state")
    return state if isinstance(state, str) and state else None


def _cargo_text(obj: YardObject | FrameObject) -> str | None:
    return cargo_words(obj.cargo) if isinstance(obj, YardObject) else None


def _iso_or_none(dt: datetime | None) -> str | None:
    return None if dt is None else dt.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, kw_only=True)
class Box3D:
    """An oriented 3-D bounding box in the place's world coordinates (+X east/deck, +Y north/across, +Z up)."""

    id: str
    visit: str | None = None
    kind: str | None = None
    type: str | None = None
    label: str | None = None
    center: tuple[float, float, float]
    """Box centre `(x, y, z)` in metres, with `z = ground_z + height / 2`."""
    size: tuple[float, float, float]
    """`(length, width, height)` in metres."""
    heading_deg: float = 0.0
    has_heading: bool = True
    speed_mps: float | None = None
    state: str | None = None
    load: str | None = None
    cargo: str | None = None
    zones: tuple[str, ...] = ()
    cameras: tuple[str, ...] = ()
    boxes_2d: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)

    @classmethod
    def from_object(
        cls,
        obj: YardObject | FrameObject,
        *,
        ground_z: float = 0.0,
        stream: str | None = None,
    ) -> Box3D | None:
        """Build a 3-D box from a `YardObject` or `FrameObject`; returns `None` when position is missing."""
        if obj.x is None or obj.y is None:
            return None
        length, width, height = _size_for(obj)
        heading = 0.0 if obj.heading_deg is None else obj.heading_deg
        visit: str | None
        if isinstance(obj, YardObject):
            visit = obj.visit or obj.id
            speed = obj.speed_mps
            state = obj.state
            zones = obj.zones
            cameras = obj.cameras
            boxes_2d = dict(obj.boxes)
        else:
            visit = obj.object
            speed = None
            state = obj.action
            zones = ()
            cameras = (stream,) if stream else ()
            boxes_2d = {stream: obj.box} if stream and obj.box is not None else {}
        return cls(
            id=obj.id,
            visit=visit,
            kind=obj.kind,
            type=obj.type,
            label=obj.label,
            center=(obj.x, obj.y, ground_z + height / 2.0),
            size=(length, width, height),
            heading_deg=heading,
            has_heading=obj.heading_deg is not None,
            speed_mps=speed,
            state=state,
            load=_load_text(obj),
            cargo=_cargo_text(obj),
            zones=zones,
            cameras=cameras,
            boxes_2d=boxes_2d,
        )

    def corners(self) -> tuple[tuple[float, float, float], ...]:
        """The 8 world-space corners: 4 bottom corners counter-clockwise, then 4 top corners."""
        cx, cy, cz = self.center
        hl, hw, hh = self.size[0] / 2.0, self.size[1] / 2.0, self.size[2] / 2.0
        rad = math.radians(self.heading_deg)
        cos_h, sin_h = math.cos(rad), math.sin(rad)
        base = ((hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw))
        pts: list[tuple[float, float, float]] = []
        for dz in (-hh, hh):
            for u, v in base:
                pts.append((cx + u * cos_h - v * sin_h, cy + u * sin_h + v * cos_h, cz + dz))
        return tuple(pts)

    def edges(self) -> tuple[tuple[tuple[float, float, float], tuple[float, float, float]], ...]:
        """The 12 wireframe edge segments of this box."""
        c = self.corners()
        return tuple((c[a], c[b]) for a, b in _EDGE_PAIRS)

    def transform_matrix(self) -> tuple[tuple[float, float, float, float], ...]:
        """4x4 object-to-world rigid transform matrix (useful for driving rigid dynamic Gaussian splats)."""
        cx, cy, cz = self.center
        rad = math.radians(self.heading_deg)
        cos_h, sin_h = math.cos(rad), math.sin(rad)
        return (
            (cos_h, -sin_h, 0.0, cx),
            (sin_h, cos_h, 0.0, cy),
            (0.0, 0.0, 1.0, cz),
            (0.0, 0.0, 0.0, 1.0),
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable 3-D box with corners, 4x4 pose, and semantic metadata."""
        return {
            "id": self.id,
            "visit": self.visit,
            "kind": self.kind,
            "type": self.type,
            "label": self.label,
            "center": list(self.center),
            "size_m": list(self.size),
            "heading_deg": self.heading_deg,
            "has_heading": self.has_heading,
            "speed_mps": self.speed_mps,
            "state": self.state,
            "load": self.load,
            "cargo": self.cargo,
            "zones": list(self.zones),
            "cameras": list(self.cameras),
            "boxes_2d": {k: list(v) for k, v in self.boxes_2d.items()},
            "corners": [list(p) for p in self.corners()],
            "transform_matrix": [list(row) for row in self.transform_matrix()],
        }


def boxes_3d(
    source: Now | Frame | Iterable[YardObject | FrameObject | Box3D],
    *,
    ground_z: float = 0.0,
) -> list[Box3D]:
    """Extract all positioned 3-D oriented boxes from a `Now` snapshot, `Frame`, or iterable of objects."""
    stream: str | None = None
    items: Iterable[YardObject | FrameObject | Box3D]
    if isinstance(source, Now):
        items = source.objects
    elif isinstance(source, Frame):
        stream = source.stream
        items = source.objects
    else:
        items = source
    out: list[Box3D] = []
    for item in items:
        if isinstance(item, Box3D):
            out.append(item)
        else:
            box = Box3D.from_object(item, ground_z=ground_z, stream=stream)
            if box is not None:
                out.append(box)
    return out


@dataclass(frozen=True, kw_only=True)
class CameraCalibration:
    """Calibrated pinhole + radial camera model tied to a place's 3-D coordinate frame (`site.R`, `site.t`).

    Camera frame uses OpenGL/scene convention (`+X` right, `+Y` up, `-Z` forward), matching the unit's `scene.json`.
    World point is `p_world = R @ (p_cam * scale) + t`.
    """

    camera_id: str
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    rotation: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    translation: tuple[float, float, float]
    k1: float = 0.0
    k2: float = 0.0
    scale: float = 1.0

    @classmethod
    def from_scene_dict(cls, data: Mapping[str, Any], *, camera_id: str | None = None) -> CameraCalibration:
        """Read a calibrated camera from the unit's `scene.json` structure."""
        site = data.get("site")
        if not isinstance(site, Mapping) or "R" not in site or "t" not in site:
            raise ValueError("scene dict must include site.R and site.t")
        raw_r = site["R"]
        raw_t = site["t"]
        rotation = (
            (float(raw_r[0][0]), float(raw_r[0][1]), float(raw_r[0][2])),
            (float(raw_r[1][0]), float(raw_r[1][1]), float(raw_r[1][2])),
            (float(raw_r[2][0]), float(raw_r[2][1]), float(raw_r[2][2])),
        )
        translation = (float(raw_t[0]), float(raw_t[1]), float(raw_t[2]))
        dist = data.get("distortion")
        k1 = 0.0
        k2 = 0.0
        if isinstance(dist, Mapping) and dist.get("model") == "radial_k1k2":
            k1 = float(dist.get("k1") or 0.0)
            k2 = float(dist.get("k2") or 0.0)
        mpu = data.get("meters_per_unit")
        scale = float(mpu) if isinstance(mpu, (int, float)) and not isinstance(mpu, bool) and mpu > 0 else 1.0
        cid = camera_id or str((data.get("calibration") or {}).get("camera") or site.get("name") or "camera")
        return cls(
            camera_id=cid,
            width=int(data["image_width"]),
            height=int(data["image_height"]),
            fx=float(data["fx"]),
            fy=float(data["fy"]),
            cx=float(data["cx"]),
            cy=float(data["cy"]),
            rotation=rotation,
            translation=translation,
            k1=k1,
            k2=k2,
            scale=scale,
        )

    def _undistort_norm(self, xd: float, yd: float) -> tuple[float, float]:
        if self.k1 == 0.0 and self.k2 == 0.0:
            return xd, yd
        x, y = xd, yd
        for _ in range(6):
            r2 = x * x + y * y
            factor = 1.0 + r2 * (self.k1 + self.k2 * r2)
            if abs(factor) < 1e-6:
                break
            x, y = xd / factor, yd / factor
        return x, y

    def unproject(self, u: float, v: float, depth: float, *, along_ray: bool = False) -> tuple[float, float, float]:
        """Unproject pixel `(u, v)` and metric `depth` (positive forward) into world `(x, y, z)`."""
        xd = (u - self.cx) / self.fx
        yd = (v - self.cy) / self.fy
        xn, yn = self._undistort_norm(xd, yd)
        # Camera frame: +X right, +Y up (-yn), -Z forward
        if along_ray:
            norm = math.sqrt(xn * xn + yn * yn + 1.0)
            z_depth = depth / norm
        else:
            z_depth = depth
        cx, cy, cz = xn * z_depth, -yn * z_depth, -z_depth
        r = self.rotation
        tx, ty, tz = self.translation
        s = self.scale
        return (
            (r[0][0] * cx + r[0][1] * cy + r[0][2] * cz) * s + tx,
            (r[1][0] * cx + r[1][1] * cy + r[1][2] * cz) * s + ty,
            (r[2][0] * cx + r[2][1] * cy + r[2][2] * cz) * s + tz,
        )

    def camera_normal_to_world(self, nx: float, ny: float, nz: float) -> tuple[float, float, float]:
        """Rotate a Marigold camera-space normal (`+X` right, `+Y` up, `+Z` toward viewer) into world space."""
        r = self.rotation
        wx = r[0][0] * nx + r[0][1] * ny + r[0][2] * nz
        wy = r[1][0] * nx + r[1][1] * ny + r[1][2] * nz
        wz = r[2][0] * nx + r[2][1] * ny + r[2][2] * nz
        mag = math.sqrt(wx * wx + wy * wy + wz * wz)
        if mag < 1e-9:
            return (0.0, 0.0, 1.0)
        return (wx / mag, wy / mag, wz / mag)

    def project_with_depth(self, x: float, y: float, z: float) -> tuple[float, float, float] | None:
        """Project a world point `(x, y, z)` into `(u, v, depth_m)`; returns `None` if behind the camera."""
        dx = (x - self.translation[0]) / self.scale
        dy = (y - self.translation[1]) / self.scale
        dz = (z - self.translation[2]) / self.scale
        r = self.rotation
        cx = r[0][0] * dx + r[1][0] * dy + r[2][0] * dz
        cy = r[0][1] * dx + r[1][1] * dy + r[2][1] * dz
        cz = r[0][2] * dx + r[1][2] * dy + r[2][2] * dz
        if cz >= -1e-3:
            return None
        xn = -cx / cz
        yn = cy / cz
        r2 = xn * xn + yn * yn
        factor = 1.0 + r2 * (self.k1 + self.k2 * r2)
        return (self.cx + self.fx * xn * factor, self.cy + self.fy * yn * factor, -cz * self.scale)

    def project(self, x: float, y: float, z: float) -> tuple[float, float] | None:
        """Project a world point `(x, y, z)` into pixel `(u, v)`; returns `None` if behind the camera."""
        got = self.project_with_depth(x, y, z)
        return None if got is None else (got[0], got[1])

    def world_to_gl_matrix(self) -> tuple[tuple[float, float, float, float], ...]:
        """4x4 camera-to-world transform in OpenGL/Nerfstudio/gsplat convention."""
        r = self.rotation
        tx, ty, tz = self.translation
        return (
            (r[0][0], r[0][1], r[0][2], tx),
            (r[1][0], r[1][1], r[1][2], ty),
            (r[2][0], r[2][1], r[2][2], tz),
            (0.0, 0.0, 0.0, 1.0),
        )


@dataclass(frozen=True, slots=True)
class Point3D:
    """One world-space surface point from Marigold depth + normals + albedo."""

    x: float
    y: float
    z: float
    nx: float
    ny: float
    nz: float
    r: int
    g: int
    b: int


def _to_u8(v: float) -> int:
    val = round(v * 255.0) if v <= 1.0 else round(v)
    return max(0, min(255, int(val)))


def _normal_at(normals: Any, row: int, col: int, channels_first: bool) -> tuple[float, float, float]:
    if channels_first:
        return (float(normals[0][row][col]), float(normals[1][row][col]), float(normals[2][row][col]))
    px = normals[row][col]
    return (float(px[0]), float(px[1]), float(px[2]))


def _albedo_at(albedo: Any, row: int, col: int, channels_first: bool) -> tuple[int, int, int]:
    if channels_first:
        return (
            _to_u8(float(albedo[0][row][col])),
            _to_u8(float(albedo[1][row][col])),
            _to_u8(float(albedo[2][row][col])),
        )
    px = albedo[row][col]
    return (_to_u8(float(px[0])), _to_u8(float(px[1])), _to_u8(float(px[2])))


@dataclass
class Scene3D:
    """A complete 3-D yard scene combining Marigold point cloud (depth + normals + albedo) with SDK 3-D boxes."""

    place: str | None = None
    time: datetime | None = None
    points: list[Point3D] = field(default_factory=list)
    boxes: list[Box3D] = field(default_factory=list)

    @classmethod
    def from_marigold(
        cls,
        depth: Any,
        normals: Any,
        albedo: Any,
        camera: CameraCalibration,
        *,
        place: str | None = None,
        depth_scale: float = 1.0,
        depth_offset: float = 0.0,
        log_depth: bool = True,
        along_ray: bool = False,
        stride: int = 4,
        min_depth: float = 0.5,
        max_depth: float = 60.0,
        mask: Any | None = None,
    ) -> Scene3D:
        """Unproject Marigold depth, normals, and albedo maps through a calibrated camera into a world `Scene3D`.

        Accepts either `(H, W)` / `(H, W, 3)` or `(3, H, W)` nested lists or NumPy arrays.
        When `log_depth=True`, metric depth is `exp(depth_scale * raw + depth_offset)`.
        When `log_depth=False`, metric depth is `depth_scale * raw + depth_offset`.
        """
        if stride < 1:
            raise ValueError("stride must be >= 1")
        height = len(depth)
        width = len(depth[0]) if height > 0 else 0
        normals_cf = len(normals) == 3 and height != 3
        albedo_cf = len(albedo) == 3 and height != 3
        sx = camera.width / float(width) if width > 0 else 1.0
        sy = camera.height / float(height) if height > 0 else 1.0
        pts: list[Point3D] = []
        for row in range(0, height, stride):
            d_row = depth[row]
            m_row = mask[row] if mask is not None else None
            for col in range(0, width, stride):
                if m_row is not None and not bool(m_row[col]):
                    continue
                raw_d = float(d_row[col])
                metric_d = (
                    math.exp(depth_scale * raw_d + depth_offset) if log_depth else depth_scale * raw_d + depth_offset
                )
                if not (min_depth <= metric_d <= max_depth):
                    continue
                x, y, z = camera.unproject((col + 0.5) * sx, (row + 0.5) * sy, metric_d, along_ray=along_ray)
                nx, ny, nz = camera.camera_normal_to_world(*_normal_at(normals, row, col, normals_cf))
                r, g, b = _albedo_at(albedo, row, col, albedo_cf)
                pts.append(Point3D(x, y, z, nx, ny, nz, r, g, b))
        return cls(place=place, points=pts)

    def merge(self, other: Scene3D) -> Scene3D:
        """Merge another camera's point cloud and boxes into this scene (returns `self` for chaining)."""
        self.points.extend(other.points)
        self.boxes.extend(other.boxes)
        if self.place is None:
            self.place = other.place
        if self.time is None:
            self.time = other.time
        return self

    def add_boxes(
        self,
        source: Now | Frame | Iterable[YardObject | FrameObject | Box3D],
        *,
        ground_z: float = 0.0,
    ) -> Scene3D:
        """Add SDK 3-D boxes from `Now`, `Frame`, or objects onto this scene (returns `self` for chaining)."""
        if isinstance(source, Now):
            self.place = self.place or source.place
            self.time = source.time or self.time
        elif isinstance(source, Frame):
            self.time = source.time
        self.boxes.extend(boxes_3d(source, ground_z=ground_z))
        return self

    def write_ply(self, path: str | Path) -> Path:
        """Write the world point cloud (xyz + normals + albedo RGB) as a binary little-endian PLY file."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        header = (
            "ply\n"
            "format binary_little_endian 1.0\n"
            f"element vertex {len(self.points)}\n"
            "property float x\n"
            "property float y\n"
            "property float z\n"
            "property float nx\n"
            "property float ny\n"
            "property float nz\n"
            "property uchar red\n"
            "property uchar green\n"
            "property uchar blue\n"
            "end_header\n"
        ).encode("ascii")
        pack = struct.Struct("<ffffffBBB").pack
        with dest.open("wb") as fh:
            fh.write(header)
            for p in self.points:
                fh.write(pack(p.x, p.y, p.z, p.nx, p.ny, p.nz, p.r, p.g, p.b))
        return dest

    def to_dict(self) -> dict[str, Any]:
        """Export scene metadata and all annotated 3-D boxes as a JSON-ready dictionary."""
        return {
            "place": self.place,
            "time": _iso_or_none(self.time),
            "point_count": len(self.points),
            "boxes": [b.to_dict() for b in self.boxes],
        }

    def write_json(self, path: str | Path) -> Path:
        """Write the scene annotations (`to_dict()`) to JSON."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return dest


def moving_object_mask(
    width: int,
    height: int,
    boxes_2d: Iterable[tuple[float, float, float, float]],
    *,
    pad_px: int = 8,
) -> bytearray:
    """Build a static-scene training mask (`width * height` bytes: 255 = static background, 0 = masked moving part).

    `boxes_2d` holds normalized `[x0, y0, x1, y1]` boxes (0..1) from SDK `FrameObject.box` or `YardObject.boxes`.
    """
    mask = bytearray(b"\xff" * (width * height))
    for x0, y0, x1, y1 in boxes_2d:
        ix0 = max(0, math.floor(x0 * width) - pad_px)
        iy0 = max(0, math.floor(y0 * height) - pad_px)
        ix1 = min(width, math.ceil(x1 * width) + pad_px)
        iy1 = min(height, math.ceil(y1 * height) + pad_px)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        span = b"\x00" * (ix1 - ix0)
        for row in range(iy0, iy1):
            start = row * width + ix0
            mask[start : start + (ix1 - ix0)] = span
    return mask


@dataclass(frozen=True, kw_only=True)
class SplatFrame:
    """One camera observation paired with its calibration and SDK detections for splat-world export."""

    camera_id: str
    time: datetime
    image_path: str
    calibration: CameraCalibration
    boxes_3d: tuple[Box3D, ...] = ()
    moving_boxes_2d: tuple[tuple[float, float, float, float], ...] = ()


@dataclass(frozen=True, slots=True)
class GaussianSplat:
    """One 3-D Gaussian splat in object-local or world coordinates."""

    x: float
    y: float
    z: float
    sx: float
    sy: float
    sz: float
    opacity: float
    r: int
    g: int
    b: int
    qw: float = 1.0
    qx: float = 0.0
    qy: float = 0.0
    qz: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable Gaussian splat parameters."""
        return {
            "xyz": [self.x, self.y, self.z],
            "scale": [self.sx, self.sy, self.sz],
            "quat": [self.qw, self.qx, self.qy, self.qz],
            "opacity": round(self.opacity, 4),
            "rgb": [self.r, self.g, self.b],
        }


@dataclass(frozen=True, kw_only=True)
class CameraObservation:
    """One calibrated camera RGB frame observing the yard (single-view or multi-view)."""

    camera_id: str
    calibration: CameraCalibration
    image: Any
    """RGB image `(H, W, 3)` or `(3, H, W)` (nested sequences or NumPy array, 0..1 or 0..255)."""
    background: Any | None = None
    """Optional static background RGB image for fast foreground silhouette carving."""
    mask: Any | None = None
    """Optional 2-D foreground mask `(H, W)` (truthy / > 0.5 means foreground)."""
    box_2d: tuple[float, float, float, float] | None = None
    """Optional normalized `[x0, y0, x1, y1]` 2-D crop box in this camera."""


def _quat_mul(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


@dataclass
class MovingObjectSplat:
    """Live-estimated canonical 3-D Gaussian splats for one moving tracked object."""

    track_id: str
    kind: str | None = None
    type: str | None = None
    size: tuple[float, float, float] = (4.5, 1.8, 1.6)
    splats: list[GaussianSplat] = field(default_factory=list)
    observations: int = 0
    pose_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def world_splats(self, box: Box3D) -> list[GaussianSplat]:
        """Transform canonical object-local splats into world coordinates using `box` and `pose_offset`."""
        cx, cy, cz = box.center
        rad = math.radians(box.heading_deg)
        cos_h, sin_h = math.cos(rad), math.sin(rad)
        half = rad * 0.5
        q_yaw = (math.cos(half), 0.0, 0.0, math.sin(half))
        ox, oy, oz = self.pose_offset
        out: list[GaussianSplat] = []
        for s in self.splats:
            lx, ly, lz = s.x + ox, s.y + oy, s.z + oz
            wx = cx + lx * cos_h - ly * sin_h
            wy = cy + lx * sin_h + ly * cos_h
            wz = cz + lz
            qw, qx, qy, qz = _quat_mul(q_yaw, (s.qw, s.qx, s.qy, s.qz))
            out.append(
                GaussianSplat(
                    x=wx,
                    y=wy,
                    z=wz,
                    sx=s.sx,
                    sy=s.sy,
                    sz=s.sz,
                    opacity=s.opacity,
                    r=s.r,
                    g=s.g,
                    b=s.b,
                    qw=qw,
                    qx=qx,
                    qy=qy,
                    qz=qz,
                )
            )
        return out

    def write_ply(self, path: str | Path, *, box: Box3D | None = None) -> Path:
        """Write canonical (or world-posed when `box` is given) Gaussian splats to a binary little-endian PLY."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        items = self.splats if box is None else self.world_splats(box)
        header = (
            "ply\n"
            "format binary_little_endian 1.0\n"
            f"element vertex {len(items)}\n"
            "property float x\n"
            "property float y\n"
            "property float z\n"
            "property float scale_0\n"
            "property float scale_1\n"
            "property float scale_2\n"
            "property float rot_0\n"
            "property float rot_1\n"
            "property float rot_2\n"
            "property float rot_3\n"
            "property float opacity\n"
            "property uchar red\n"
            "property uchar green\n"
            "property uchar blue\n"
            "end_header\n"
        ).encode("ascii")
        pack = struct.Struct("<fffffffffffBBB").pack
        with dest.open("wb") as fh:
            fh.write(header)
            for s in items:
                fh.write(pack(s.x, s.y, s.z, s.sx, s.sy, s.sz, s.qw, s.qx, s.qy, s.qz, s.opacity, s.r, s.g, s.b))
        return dest

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable summary of this moving object's solved Gaussian splats."""
        return {
            "track_id": self.track_id,
            "kind": self.kind,
            "type": self.type,
            "size_m": list(self.size),
            "observations": self.observations,
            "pose_offset": list(self.pose_offset),
            "splat_count": len(self.splats),
            "splats": [s.to_dict() for s in self.splats],
        }


def _image_dims(image: Any) -> tuple[int, int, bool]:
    first_len = len(image)
    if first_len == 0:
        return (0, 0, False)
    if first_len == 3 and len(image[0]) > 0 and not isinstance(image[0][0], (int, float)):
        return (len(image[0]), len(image[0][0]), True)
    return (first_len, len(image[0]), False)


def _default_splat_grid(size: tuple[float, float, float]) -> tuple[int, int, int]:
    if size[0] >= 10.0:
        return (10, 4, 5)
    if size[0] >= 3.0:
        return (6, 4, 4)
    return (3, 3, 5)


def _init_canonical_splats(size: tuple[float, float, float], grid: tuple[int, int, int]) -> list[GaussianSplat]:
    nx, ny, nz = grid
    if nx < 1 or ny < 1 or nz < 1:
        raise ValueError("grid dimensions must be >= 1")
    length, width, height = size
    dx, dy, dz = length / nx, width / ny, height / nz
    sx, sy, sz = 0.62 * dx, 0.62 * dy, 0.62 * dz
    splats: list[GaussianSplat] = []
    for ix in range(nx):
        lx = -length * 0.5 + (ix + 0.5) * dx
        for iy in range(ny):
            ly = -width * 0.5 + (iy + 0.5) * dy
            for iz in range(nz):
                lz = -height * 0.5 + (iz + 0.5) * dz
                splats.append(GaussianSplat(lx, ly, lz, sx, sy, sz, 0.72, 128, 128, 128))
    return splats


def _is_foreground(
    obs: CameraObservation,
    row: int,
    col: int,
    rgb: tuple[int, int, int],
    u_norm: float,
    v_norm: float,
    bg_cf: bool,
    fg_threshold: float,
) -> bool:
    if obs.box_2d is not None:
        x0, y0, x1, y1 = obs.box_2d
        if not (x0 <= u_norm <= x1 and y0 <= v_norm <= y1):
            return False
    if obs.mask is not None:
        return float(obs.mask[row][col]) > 0.5
    if obs.background is not None:
        br, bg, bb = _albedo_at(obs.background, row, col, bg_cf)
        diff = (abs(rgb[0] - br) + abs(rgb[1] - bg) + abs(rgb[2] - bb)) / 3.0
        return diff >= fg_threshold
    return True


def _local_to_world(
    box: Box3D,
    lx: float,
    ly: float,
    lz: float,
    offset: tuple[float, float, float],
    cos_h: float,
    sin_h: float,
) -> tuple[float, float, float]:
    px, py, pz = lx + offset[0], ly + offset[1], lz + offset[2]
    return (
        box.center[0] + px * cos_h - py * sin_h,
        box.center[1] + px * sin_h + py * cos_h,
        box.center[2] + pz,
    )


def estimate_moving_splats(
    box: Box3D,
    observations: Sequence[CameraObservation],
    *,
    prior: MovingObjectSplat | None = None,
    grid: tuple[int, int, int] | None = None,
    iterations: int = 4,
    fg_threshold: float = 22.0,
    carve_decay: float = 0.45,
    color_alpha: float = 0.65,
    min_opacity: float = 0.12,
    refine_pose: bool = True,
) -> MovingObjectSplat:
    """Live-estimate projected 3-D Gaussian splat geometry and color for a moving track from 1+ calibrated frames.

    Given an approximate `Box3D` and one or more calibrated `CameraObservation`s, runs a few fast projective iterations:
    1. Optional local `(dx, dy)` pose-offset refinement maximizing multi-view foreground overlap.
    2. Visual-hull silhouette carving against background difference / foreground mask / 2-D box.
    3. Ray-front z-buffered RGB projection across cameras plus neighbor color fill for occluded splats.
    """
    if iterations < 1:
        raise ValueError("iterations must be >= 1")
    track_id = box.visit or box.id
    if prior is None:
        chosen_grid = _default_splat_grid(box.size) if grid is None else grid
        splats = _init_canonical_splats(box.size, chosen_grid)
        pose_offset = (0.0, 0.0, 0.0)
        obs_count = 0
        colored = [False] * len(splats)
    else:
        splats = list(prior.splats)
        pose_offset = prior.pose_offset
        obs_count = prior.observations
        colored = [True] * len(splats)

    prepared: list[tuple[CameraObservation, int, int, bool, bool]] = []
    for obs in observations:
        img_h, img_w, img_cf = _image_dims(obs.image)
        if img_h == 0 or img_w == 0:
            continue
        bg_cf = _image_dims(obs.background)[2] if obs.background is not None else False
        prepared.append((obs, img_h, img_w, img_cf, bg_cf))

    if not prepared or not splats:
        return MovingObjectSplat(
            track_id=track_id,
            kind=box.kind,
            type=box.type,
            size=box.size,
            splats=splats,
            observations=obs_count,
            pose_offset=pose_offset,
        )

    rad = math.radians(box.heading_deg)
    cos_h, sin_h = math.cos(rad), math.sin(rad)

    has_fg_cue = any(
        obs.mask is not None or obs.background is not None or obs.box_2d is not None for obs, *_ in prepared
    )
    if refine_pose and has_fg_cue:
        step_x = box.size[0] * 0.12
        step_y = box.size[1] * 0.15
        ox0, oy0, oz0 = pose_offset
        candidates = (
            (ox0, oy0, oz0),
            (ox0 - step_x, oy0, oz0),
            (ox0 + step_x, oy0, oz0),
            (ox0, oy0 - step_y, oz0),
            (ox0, oy0 + step_y, oz0),
        )
        best_score = -1.0
        best_off = pose_offset
        for cand in candidates:
            hits = 0
            tested = 0
            for obs, img_h, img_w, img_cf, bg_cf in prepared:
                cal = obs.calibration
                sx_img = img_w / float(cal.width)
                sy_img = img_h / float(cal.height)
                for sp in splats:
                    wx, wy, wz = _local_to_world(box, sp.x, sp.y, sp.z, cand, cos_h, sin_h)
                    proj = cal.project_with_depth(wx, wy, wz)
                    if proj is None:
                        continue
                    col = int(proj[0] * sx_img)
                    row = int(proj[1] * sy_img)
                    if not (0 <= col < img_w and 0 <= row < img_h):
                        continue
                    tested += 1
                    rgb = _albedo_at(obs.image, row, col, img_cf)
                    if _is_foreground(
                        obs, row, col, rgb, proj[0] / cal.width, proj[1] / cal.height, bg_cf, fg_threshold
                    ):
                        hits += 1
            score = hits / float(tested) if tested > 0 else 0.0
            if score > best_score:
                best_score = score
                best_off = cand
        pose_offset = best_off

    opacities = [s.opacity for s in splats]
    colors: list[tuple[float, float, float]] = [(float(s.r), float(s.g), float(s.b)) for s in splats]
    scales = [(s.sx, s.sy, s.sz) for s in splats]
    depth_margin = max(0.35, min(box.size) * 0.65)

    for _ in range(iterations):
        r_acc = [0.0] * len(splats)
        g_acc = [0.0] * len(splats)
        b_acc = [0.0] * len(splats)
        w_acc = [0.0] * len(splats)
        fg_hits = [0] * len(splats)
        bg_hits = [0] * len(splats)

        for obs, img_h, img_w, img_cf, bg_cf in prepared:
            cal = obs.calibration
            sx_img = img_w / float(cal.width)
            sy_img = img_h / float(cal.height)
            bin_px = max(2, min(img_w, img_h) // 32)
            projected: list[tuple[int, int, int, float, float, float]] = []
            z_front: dict[tuple[int, int], float] = {}

            for idx, sp in enumerate(splats):
                if opacities[idx] < min_opacity * 0.5:
                    continue
                wx, wy, wz = _local_to_world(box, sp.x, sp.y, sp.z, pose_offset, cos_h, sin_h)
                proj = cal.project_with_depth(wx, wy, wz)
                if proj is None:
                    continue
                col = int(proj[0] * sx_img)
                row = int(proj[1] * sy_img)
                if not (0 <= col < img_w and 0 <= row < img_h):
                    continue
                depth_m = proj[2]
                projected.append((idx, row, col, depth_m, proj[0] / cal.width, proj[1] / cal.height))
                bkey = (row // bin_px, col // bin_px)
                prev_z = z_front.get(bkey)
                if prev_z is None or depth_m < prev_z:
                    z_front[bkey] = depth_m

            for idx, row, col, depth_m, u_norm, v_norm in projected:
                rgb = _albedo_at(obs.image, row, col, img_cf)
                if _is_foreground(obs, row, col, rgb, u_norm, v_norm, bg_cf, fg_threshold):
                    fg_hits[idx] += 1
                    if depth_m <= z_front[(row // bin_px, col // bin_px)] + depth_margin:
                        weight = 1.0 / max(1.0, depth_m)
                        r_acc[idx] += rgb[0] * weight
                        g_acc[idx] += rgb[1] * weight
                        b_acc[idx] += rgb[2] * weight
                        w_acc[idx] += weight
                else:
                    bg_hits[idx] += 1

        for idx in range(len(splats)):
            if bg_hits[idx] > 0:
                opacities[idx] *= carve_decay ** bg_hits[idx]
                sx, sy, sz = scales[idx]
                scales[idx] = (sx * 0.94, sy * 0.94, sz * 0.94)
            elif fg_hits[idx] > 0:
                opacities[idx] = min(0.98, opacities[idx] + 0.14)
            if w_acc[idx] > 0.0:
                nr = r_acc[idx] / w_acc[idx]
                ng = g_acc[idx] / w_acc[idx]
                nb = b_acc[idx] / w_acc[idx]
                if not colored[idx]:
                    colors[idx] = (nr, ng, nb)
                    colored[idx] = True
                else:
                    cr, cg, cb = colors[idx]
                    colors[idx] = (
                        (1.0 - color_alpha) * cr + color_alpha * nr,
                        (1.0 - color_alpha) * cg + color_alpha * ng,
                        (1.0 - color_alpha) * cb + color_alpha * nb,
                    )

    # Fill any surviving occluded splats from their nearest colored surviving neighbor
    colored_indices = [i for i in range(len(splats)) if colored[i] and opacities[i] >= min_opacity]
    if colored_indices:
        for i in range(len(splats)):
            if not colored[i] and opacities[i] >= min_opacity:
                si = splats[i]
                nearest = min(
                    colored_indices,
                    key=lambda j: (splats[j].x - si.x) ** 2 + (splats[j].y - si.y) ** 2 + (splats[j].z - si.z) ** 2,
                )
                colors[i] = colors[nearest]

    out_splats: list[GaussianSplat] = []
    for i, sp in enumerate(splats):
        if opacities[i] < min_opacity:
            continue
        cr, cg, cb = colors[i]
        sx, sy, sz = scales[i]
        out_splats.append(
            GaussianSplat(
                x=sp.x,
                y=sp.y,
                z=sp.z,
                sx=sx,
                sy=sy,
                sz=sz,
                opacity=opacities[i],
                r=_to_u8(cr),
                g=_to_u8(cg),
                b=_to_u8(cb),
                qw=sp.qw,
                qx=sp.qx,
                qy=sp.qy,
                qz=sp.qz,
            )
        )
    if not out_splats:
        best_i = max(range(len(splats)), key=lambda i: opacities[i])
        sp = splats[best_i]
        cr, cg, cb = colors[best_i]
        out_splats.append(
            GaussianSplat(
                x=sp.x,
                y=sp.y,
                z=sp.z,
                sx=scales[best_i][0],
                sy=scales[best_i][1],
                sz=scales[best_i][2],
                opacity=max(min_opacity, opacities[best_i]),
                r=_to_u8(cr),
                g=_to_u8(cg),
                b=_to_u8(cb),
            )
        )

    return MovingObjectSplat(
        track_id=track_id,
        kind=box.kind,
        type=box.type,
        size=box.size,
        splats=out_splats,
        observations=obs_count + len(prepared),
        pose_offset=pose_offset,
    )


@dataclass
class MovingSplatTracker:
    """Stateful SDK-side live estimator accumulating 3-D Gaussian splats per moving track across frames."""

    grid: tuple[int, int, int] | None = None
    iterations: int = 3
    fg_threshold: float = 22.0
    carve_decay: float = 0.55
    color_alpha: float = 0.55
    min_opacity: float = 0.12
    refine_pose: bool = True
    tracks: dict[str, MovingObjectSplat] = field(default_factory=dict)

    def update(
        self,
        source: Now | Frame | Iterable[YardObject | FrameObject | Box3D],
        observations: Sequence[CameraObservation],
        *,
        ground_z: float = 0.0,
    ) -> dict[str, MovingObjectSplat]:
        """Update and return solved canonical splats for every positioned object in `source`."""
        active: dict[str, MovingObjectSplat] = {}
        for box in boxes_3d(source, ground_z=ground_z):
            tid = box.visit or box.id
            solved = estimate_moving_splats(
                box,
                observations,
                prior=self.tracks.get(tid),
                grid=self.grid,
                iterations=self.iterations,
                fg_threshold=self.fg_threshold,
                carve_decay=self.carve_decay,
                color_alpha=self.color_alpha,
                min_opacity=self.min_opacity,
                refine_pose=self.refine_pose,
            )
            self.tracks[tid] = solved
            active[tid] = solved
        return active

    def get(self, track_id: str) -> MovingObjectSplat | None:
        """Return the current estimated splat model for `track_id`, if present."""
        return self.tracks.get(track_id)

    def clear(self) -> None:
        """Clear all accumulated track splats."""
        self.tracks.clear()


def export_splat_world(
    out_dir: str | Path,
    *,
    static_scene: Scene3D,
    frames: Sequence[SplatFrame],
    dynamic_splats: Mapping[str, MovingObjectSplat] | MovingSplatTracker | None = None,
    pad_px: int = 8,
) -> dict[str, Path]:
    """Export an annotated dynamic Gaussian Splat world bundle ready for `gsplat` / 3DGS training and playback.

    Writes:
    - `points3d.ply`: static yard point cloud initialized from Marigold depth + normals + albedo
    - `masks/<idx>_<camera_id>.pgm`: static background masks (moving SDK parts zeroed out)
    - `transforms.json`: calibrated camera poses and intrinsics with per-frame static mask paths
    - `dynamic_parts.json`: moving-part trajectories (rigid 4x4 transforms + 3-D box sizes + optional solved splat PLYs)
    - `dynamic_splats/<track_id>.ply`: live-estimated moving-object Gaussian splats (when `dynamic_splats` is provided)
    - `annotations_3d.json`: frame-by-frame 3-D semantic annotations (boxes, types, loads, zones, speeds)
    """
    root = Path(out_dir)
    masks_dir = root / "masks"
    masks_dir.mkdir(parents=True, exist_ok=True)
    ply_path = static_scene.write_ply(root / "points3d.ply")

    tf_frames: list[dict[str, Any]] = []
    timeline: list[dict[str, Any]] = []
    dynamic_tracks: dict[str, list[dict[str, Any]]] = {}

    for idx, frame in enumerate(frames):
        cal = frame.calibration
        mask_rel = f"masks/{idx:04d}_{frame.camera_id}.pgm"
        mask_bytes = moving_object_mask(cal.width, cal.height, frame.moving_boxes_2d, pad_px=pad_px)
        (root / mask_rel).write_bytes(f"P5\n{cal.width} {cal.height}\n255\n".encode("ascii") + bytes(mask_bytes))
        tf_frames.append(
            {
                "camera_id": frame.camera_id,
                "time": _iso_or_none(frame.time),
                "file_path": frame.image_path,
                "mask_path": mask_rel,
                "w": cal.width,
                "h": cal.height,
                "fl_x": cal.fx,
                "fl_y": cal.fy,
                "cx": cal.cx,
                "cy": cal.cy,
                "k1": cal.k1,
                "k2": cal.k2,
                "transform_matrix": [list(row) for row in cal.world_to_gl_matrix()],
            }
        )
        t_iso = _iso_or_none(frame.time)
        timeline.append(
            {
                "frame_index": idx,
                "camera_id": frame.camera_id,
                "time": t_iso,
                "boxes": [b.to_dict() for b in frame.boxes_3d],
            }
        )
        for box in frame.boxes_3d:
            actor_key = box.visit or box.id
            dynamic_tracks.setdefault(actor_key, []).append(
                {
                    "frame_index": idx,
                    "time": t_iso,
                    "camera_id": frame.camera_id,
                    "state": box.state,
                    "speed_mps": box.speed_mps,
                    "size_m": list(box.size),
                    "transform_matrix": [list(row) for row in box.transform_matrix()],
                    "box_2d": list(box.boxes_2d[frame.camera_id]) if frame.camera_id in box.boxes_2d else None,
                }
            )

    splat_manifest: dict[str, dict[str, Any]] = {}
    splat_map = dynamic_splats.tracks if isinstance(dynamic_splats, MovingSplatTracker) else dynamic_splats
    if splat_map:
        for actor_id, obj_splat in splat_map.items():
            safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in actor_id)
            rel = f"dynamic_splats/{safe}.ply"
            obj_splat.write_ply(root / rel)
            splat_manifest[actor_id] = {
                "splat_ply": rel,
                "splat_count": len(obj_splat.splats),
                "observations": obj_splat.observations,
                "pose_offset": list(obj_splat.pose_offset),
            }

    transforms_path = root / "transforms.json"
    transforms_path.write_text(json.dumps({"frames": tf_frames}, indent=2) + "\n", encoding="utf-8")

    dynamic_payload: dict[str, Any] = {"place": static_scene.place, "actors": dynamic_tracks}
    if splat_manifest:
        dynamic_payload["dynamic_splats"] = splat_manifest
    dynamic_path = root / "dynamic_parts.json"
    dynamic_path.write_text(json.dumps(dynamic_payload, indent=2) + "\n", encoding="utf-8")

    annotations_path = root / "annotations_3d.json"
    annotations_path.write_text(
        json.dumps(
            {
                "place": static_scene.place,
                "static_point_count": len(static_scene.points),
                "frames": timeline,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    return {
        "points3d": ply_path,
        "transforms": transforms_path,
        "dynamic_parts": dynamic_path,
        "annotations": annotations_path,
    }
