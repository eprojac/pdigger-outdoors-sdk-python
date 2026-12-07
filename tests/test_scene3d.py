"""Tests for 3-D boxes, Marigold point cloud composition, and annotated splat-world exports."""

from __future__ import annotations

import json
import math
import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pdigger_outdoors_sdk import (
    Box3D,
    CameraCalibration,
    CameraObservation,
    Frame,
    FrameObject,
    GaussianSplat,
    Load,
    MovingObjectSplat,
    MovingSplatTracker,
    Now,
    Point3D,
    Scene3D,
    SplatFrame,
    YardObject,
    boxes_3d,
    estimate_moving_splats,
    export_splat_world,
    moving_object_mask,
)


def _identity_cal(
    *,
    camera_id: str = "cam-a",
    k1: float = 0.0,
    k2: float = 0.0,
    scale: float = 1.0,
    tz: float = 4.0,
) -> CameraCalibration:
    return CameraCalibration(
        camera_id=camera_id,
        width=100,
        height=80,
        fx=100.0,
        fy=100.0,
        cx=50.0,
        cy=40.0,
        rotation=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        translation=(0.0, 0.0, tz),
        k1=k1,
        k2=k2,
        scale=scale,
    )


def test_box3d_from_yard_and_frame_objects() -> None:
    t = datetime(2026, 11, 12, 5, 23, 37, tzinfo=timezone.utc)
    truck = YardObject(
        id="weighbridge-V1",
        visit="weighbridge-V1",
        kind="vehicle",
        type="semi_trailer",
        label="Semi",
        x=10.0,
        y=-1.5,
        heading_deg=90.0,
        size_m=(16.0, 2.5, 4.0),
        speed_mps=1.5,
        state="moving",
        cameras=("gatehouse",),
        boxes={"gatehouse": (0.1, 0.2, 0.6, 0.8)},
        zones=("scale",),
        load=Load(state="loaded", band=(75.0, 100.0)),
    )
    person = YardObject(id="p1", kind="person", x=2.0, y=3.0)
    unknown = YardObject(id="u1", kind="vehicle", x=0.0, y=0.0)
    missing = YardObject(id="m1", kind="vehicle")

    now = Now(place="weighbridge", time=t, vehicles=3, people=1, objects=(truck, person, unknown, missing))
    boxes = boxes_3d(now, ground_z=0.4)
    assert len(boxes) == 3

    tb = boxes[0]
    assert tb.center == (10.0, -1.5, 2.4)
    assert tb.load == "75-100 % full"
    assert tb.has_heading is True
    corners = tb.corners()
    assert len(corners) == 8
    # At heading 90 deg, +length/2 points along +Y
    assert math.isclose(corners[0][1], -1.5 + 8.0, abs_tol=1e-6)
    assert len(tb.edges()) == 12
    mat = tb.transform_matrix()
    assert math.isclose(mat[0][3], 10.0)
    assert math.isclose(mat[2][3], 2.4)
    as_dict = tb.to_dict()
    assert as_dict["visit"] == "weighbridge-V1"
    assert len(as_dict["corners"]) == 8

    # Person default size and missing heading
    assert boxes[1].size == (0.65, 0.65, 1.75)
    assert boxes[1].has_heading is False
    assert boxes[2].size == (4.5, 1.8, 1.6)
    assert Box3D.from_object(missing) is None

    # FrameObject variants (with text load, state-only load, empty load, missing position)
    f_objs = (
        FrameObject(
            id="v1",
            object="weighbridge-V1",
            kind="vehicle",
            type="car",
            x=1.0,
            y=2.0,
            heading_deg=0.0,
            box=(0.2, 0.3, 0.4, 0.5),
            action="moving",
            load={"text": "covered"},
        ),
        FrameObject(
            id="v2",
            kind="vehicle",
            type="utv",
            x=3.0,
            y=4.0,
            load={"state": "empty"},
        ),
        FrameObject(id="v3", kind="vehicle", x=5.0, y=6.0, load={}),
        FrameObject(id="v4", kind="vehicle"),
    )
    frame = Frame(stream="gatehouse", g=1, run=1, time=t, objects=f_objs)
    f_boxes = boxes_3d(frame)
    assert len(f_boxes) == 3
    assert f_boxes[0].load == "covered"
    assert f_boxes[0].boxes_2d == {"gatehouse": (0.2, 0.3, 0.4, 0.5)}
    assert f_boxes[1].load == "empty"
    assert f_boxes[2].load is None
    assert f_boxes[2].cameras == ("gatehouse",)

    # Direct iterable mixing Box3D and YardObject
    mixed = boxes_3d([tb, person])
    assert len(mixed) == 2
    assert mixed[0] is tb


def test_camera_calibration_projection_and_scene_dict() -> None:
    scene_dict = {
        "image_width": 1280,
        "image_height": 720,
        "fx": 734.7,
        "fy": 734.7,
        "cx": 640.5,
        "cy": 360.5,
        "meters_per_unit": 1.0,
        "distortion": {"model": "radial_k1k2", "k1": -0.2, "k2": 0.05},
        "calibration": {"camera": "cam_91"},
        "site": {
            "name": "weighbridge",
            "R": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            "t": [4.0, -7.0, 4.5],
        },
    }
    cal = CameraCalibration.from_scene_dict(scene_dict)
    assert cal.camera_id == "cam_91"
    assert cal.k1 == -0.2
    assert cal.k2 == 0.05

    # Round-trip unproject -> project with radial distortion
    pt = cal.unproject(720.0, 420.0, 10.0)
    uv = cal.project(*pt)
    assert uv is not None
    assert math.isclose(uv[0], 720.0, abs_tol=1e-3)
    assert math.isclose(uv[1], 420.0, abs_tol=1e-3)

    # Along-ray unprojection
    pt_ray = cal.unproject(720.0, 420.0, 10.0, along_ray=True)
    dist = math.dist(pt_ray, cal.translation)
    assert math.isclose(dist, 10.0, abs_tol=1e-6)

    # Behind camera returns None
    assert cal.project(4.0, -7.0, 6.0) is None

    # Normals rotation (including zero-vector fallback)
    assert cal.camera_normal_to_world(0.0, 0.0, 1.0) == (0.0, 0.0, 1.0)
    assert cal.camera_normal_to_world(0.0, 0.0, 0.0) == (0.0, 0.0, 1.0)

    # OpenGL 4x4 matrix
    gl = cal.world_to_gl_matrix()
    assert gl[0][3] == 4.0
    assert gl[3] == (0.0, 0.0, 0.0, 1.0)

    # Undistort early-break guard when distortion factor hits 0
    extreme = _identity_cal(k1=-1.0, k2=0.0)
    assert extreme._undistort_norm(1.0, 0.0) == (1.0, 0.0)

    # No-distortion / non-radial calibration fallback and missing-site error
    plain_dict = {
        "image_width": 640,
        "image_height": 480,
        "fx": 500.0,
        "fy": 500.0,
        "cx": 320.0,
        "cy": 240.0,
        "meters_per_unit": True,
        "site": {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "t": [0, 0, 2]},
    }
    plain = CameraCalibration.from_scene_dict(plain_dict)
    assert plain.camera_id == "camera"
    assert plain.k1 == 0.0
    assert plain.scale == 1.0
    assert plain.unproject(320.0, 240.0, 5.0) == (0.0, 0.0, -3.0)

    with pytest.raises(ValueError, match=r"site\.R"):
        CameraCalibration.from_scene_dict({"image_width": 10})


def test_marigold_scene_ply_json_and_merge(tmp_path: Path) -> None:
    cal = _identity_cal()
    # HWC layout, log depth, float albedo 0..1, with one masked pixel and one out-of-range depth
    depth = [[math.log(5.0), math.log(5.0)], [math.log(200.0), math.log(4.0)]]
    normals = [[(0.0, 0.0, 1.0), (0.0, 1.0, 0.0)], [(0.0, 0.0, 1.0), (1.0, 0.0, 0.0)]]
    albedo = [[(0.5, 0.25, 1.0), (200.0, 100.0, 50.0)], [(0.0, 0.0, 0.0), (0.1, 0.2, 0.3)]]
    mask = [[True, False], [True, True]]

    scene = Scene3D.from_marigold(
        depth,
        normals,
        albedo,
        cal,
        place="weighbridge",
        log_depth=True,
        stride=1,
        min_depth=1.0,
        max_depth=50.0,
        mask=mask,
    )
    assert len(scene.points) == 2
    assert scene.points[0].r == 128
    assert scene.points[0].b == 255

    # Channels-first (3, H, W) layout and linear depth + empty depth edge case
    depth_lin = [[5.0, 6.0], [7.0, 8.0]]
    normals_cf = [[[0.0, 0.0], [0.0, 0.0]], [[0.0, 0.0], [0.0, 0.0]], [[1.0, 1.0], [1.0, 1.0]]]
    albedo_cf = [[[10, 20], [30, 40]], [[50, 60], [70, 80]], [[90, 100], [110, 120]]]
    scene_cf = Scene3D.from_marigold(depth_lin, normals_cf, albedo_cf, cal, log_depth=False, stride=1)
    assert len(scene_cf.points) == 4
    assert scene_cf.points[0].r == 10
    assert scene_cf.points[0].b == 90

    empty_scene = Scene3D.from_marigold([], [], [], cal, log_depth=False, stride=1)
    assert empty_scene.points == []

    with pytest.raises(ValueError, match="stride"):
        Scene3D.from_marigold(depth_lin, normals_cf, albedo_cf, cal, stride=0)

    # Merge + add_boxes from Frame and Now + write PLY and JSON
    t = datetime(2026, 11, 12, 5, 24, 0, tzinfo=timezone.utc)
    frame = Frame(
        stream="cam-a",
        g=1,
        run=1,
        time=t,
        objects=(FrameObject(id="v1", kind="vehicle", type="car", x=1.0, y=2.0),),
    )
    scene_cf.add_boxes(frame)
    empty_scene = empty_scene.merge(scene_cf)
    assert empty_scene.time == t
    assert empty_scene.place is None
    empty_scene = empty_scene.merge(scene)
    assert empty_scene.place == "weighbridge"
    # Merging when place & time already set preserves existing values
    scene.add_boxes([])
    empty_scene = empty_scene.merge(Scene3D(place="other", time=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert empty_scene.place == "weighbridge"
    assert empty_scene.time == t

    ply_path = empty_scene.write_ply(tmp_path / "cloud.ply")
    raw = ply_path.read_bytes()
    header_end = raw.index(b"end_header\n") + len(b"end_header\n")
    assert len(raw) - header_end == len(empty_scene.points) * struct.calcsize("<ffffffBBB")

    json_path = empty_scene.write_json(tmp_path / "scene.json")
    data = json.loads(json_path.read_text("utf-8"))
    assert data["point_count"] == len(empty_scene.points)
    assert len(data["boxes"]) == 1
    assert data["time"] == "2026-11-12T05:24:00Z"
    assert Scene3D().to_dict()["time"] is None


def test_moving_mask_and_export_splat_world(tmp_path: Path) -> None:
    # Include both normal box and degenerate empty box
    mask = moving_object_mask(10, 10, [(0.2, 0.2, 0.5, 0.5), (0.9, 0.9, 0.1, 0.1)], pad_px=0)
    assert len(mask) == 100
    assert mask[3 * 10 + 3] == 0
    assert mask[0] == 255

    cal = _identity_cal(camera_id="gatehouse")
    t = datetime(2026, 11, 12, 5, 25, 0, tzinfo=timezone.utc)
    scene = Scene3D(place="weighbridge", points=[Point3D(1.0, 2.0, 0.5, 0.0, 0.0, 1.0, 120, 130, 140)])
    box_with_2d = Box3D(
        id="v1",
        visit="weighbridge-V1",
        kind="vehicle",
        type="semi_trailer",
        center=(5.0, -1.0, 2.0),
        size=(16.0, 2.5, 4.0),
        heading_deg=0.0,
        speed_mps=2.0,
        state="moving",
        boxes_2d={"gatehouse": (0.1, 0.1, 0.4, 0.4)},
    )
    box_no_2d = Box3D(
        id="v2",
        kind="vehicle",
        type="car",
        center=(8.0, 2.0, 0.75),
        size=(4.5, 1.8, 1.5),
    )
    splat_frame = SplatFrame(
        camera_id="gatehouse",
        time=t,
        image_path="images/0000_gatehouse.jpg",
        calibration=cal,
        boxes_3d=(box_with_2d, box_no_2d),
        moving_boxes_2d=((0.1, 0.1, 0.4, 0.4),),
    )
    out = export_splat_world(tmp_path / "splat", static_scene=scene, frames=[splat_frame], pad_px=2)
    assert all(p.is_file() for p in out.values())
    tf = json.loads(out["transforms"].read_text("utf-8"))
    assert len(tf["frames"]) == 1
    assert (tmp_path / "splat" / tf["frames"][0]["mask_path"]).is_file()
    dyn = json.loads(out["dynamic_parts"].read_text("utf-8"))
    assert dyn["actors"]["weighbridge-V1"][0]["box_2d"] == [0.1, 0.1, 0.4, 0.4]
    assert dyn["actors"]["v2"][0]["box_2d"] is None
    ann = json.loads(out["annotations"].read_text("utf-8"))
    assert ann["static_point_count"] == 1
    assert len(ann["frames"][0]["boxes"]) == 2


def test_estimate_moving_splats_multiview_carving_and_pose(tmp_path: Path) -> None:
    # Camera at (0, 0, 12) looking down (-Z) onto ground z=0..4; object at (0, 0, 2)
    cal_top = CameraCalibration(
        camera_id="top",
        width=60,
        height=60,
        fx=60.0,
        fy=60.0,
        cx=30.0,
        cy=30.0,
        rotation=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        translation=(0.0, 0.0, 12.0),
    )
    # Second camera slightly shifted in +X
    cal_side = CameraCalibration(
        camera_id="side",
        width=60,
        height=60,
        fx=60.0,
        fy=60.0,
        cx=30.0,
        cy=30.0,
        rotation=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        translation=(3.0, 0.0, 12.0),
    )
    # Synthetic background = grey (100, 100, 100); foreground vehicle = bright blue (20, 110, 220) shifted slightly +X
    bg = [[(100, 100, 100) for _ in range(60)] for _ in range(60)]
    img_top = [
        [(20, 110, 220) if (24 <= col <= 46 and 24 <= row <= 36) else (100, 100, 100) for col in range(60)]
        for row in range(60)
    ]
    # Channels-first (3, H, W) image + explicit foreground mask for second view
    img_side_cf = [
        [[200 if (15 <= col <= 38 and 24 <= row <= 36) else 100 for col in range(60)] for row in range(60)],
        [[60 if (15 <= col <= 38 and 24 <= row <= 36) else 100 for col in range(60)] for row in range(60)],
        [[40 if (15 <= col <= 38 and 24 <= row <= 36) else 100 for col in range(60)] for row in range(60)],
    ]
    mask_side = [[1 if (15 <= col <= 38 and 24 <= row <= 36) else 0 for col in range(60)] for row in range(60)]

    # Approximate box slightly shifted left of the real blue foreground region so pose_offset refines +X
    truck_box = Box3D(
        id="v1",
        visit="weighbridge-V1",
        kind="vehicle",
        type="semi_trailer",
        center=(-0.6, 0.0, 2.0),
        size=(4.0, 2.0, 2.0),
        heading_deg=0.0,
    )
    obs_top = CameraObservation(
        camera_id="top",
        calibration=cal_top,
        image=img_top,
        background=bg,
        box_2d=(0.35, 0.35, 0.85, 0.65),
    )
    obs_side = CameraObservation(camera_id="side", calibration=cal_side, image=img_side_cf, mask=mask_side)

    solved = estimate_moving_splats(truck_box, [obs_top, obs_side], grid=(6, 4, 4), iterations=4)
    assert solved.track_id == "weighbridge-V1"
    assert solved.observations == 2
    assert solved.pose_offset[0] > 0.0
    assert 1 <= len(solved.splats) < 6 * 4 * 4
    # Multi-view surviving splats picked up real foreground colors (not default 128 grey)
    assert any(abs(s.r - 128) > 10 or abs(s.b - 128) > 10 for s in solved.splats)

    # Incremental second frame update using `prior`
    updated = estimate_moving_splats(truck_box, [obs_top], prior=solved, iterations=2)
    assert updated.observations == 3
    assert updated.to_dict()["splat_count"] == len(updated.splats)
    assert "xyz" in updated.splats[0].to_dict()

    # World transform + PLY export (canonical & world-posed)
    world_s = updated.world_splats(truck_box)
    assert len(world_s) == len(updated.splats)
    ply_canon = updated.write_ply(tmp_path / "canon.ply")
    ply_world = updated.write_ply(tmp_path / "world.ply", box=truck_box)
    for ply_p in (ply_canon, ply_world):
        raw = ply_p.read_bytes()
        header_end = raw.index(b"end_header\n") + len(b"end_header\n")
        assert len(raw) - header_end == len(updated.splats) * struct.calcsize("<fffffffffffBBB")


def test_estimate_moving_splats_edge_cases_and_tracker(tmp_path: Path) -> None:
    cal = _identity_cal(tz=6.0)
    # Default grids across all three size brackets (semi >= 10m, car >= 3m, person < 3m)
    semi = Box3D(id="s1", kind="vehicle", type="semi_trailer", center=(0.0, 0.0, 2.0), size=(12.0, 2.5, 3.8))
    car = Box3D(id="c1", kind="vehicle", type="car", center=(0.0, 0.0, 0.8), size=(4.0, 1.8, 1.5))
    person = Box3D(id="p1", kind="person", center=(0.0, 0.0, 0.9), size=(0.7, 0.7, 1.75))

    # Validation errors
    with pytest.raises(ValueError, match="iterations"):
        estimate_moving_splats(car, [], iterations=0)
    with pytest.raises(ValueError, match="grid"):
        estimate_moving_splats(car, [], grid=(0, 2, 2))

    # Empty observations / empty image / empty prior splats early return
    res_empty = estimate_moving_splats(semi, [])
    assert len(res_empty.splats) == 10 * 4 * 5
    empty_img_obs = CameraObservation(camera_id="e", calibration=cal, image=[])
    assert estimate_moving_splats(person, [empty_img_obs]).observations == 0
    zero_prior = MovingObjectSplat(track_id="p1", splats=[])
    assert estimate_moving_splats(person, [empty_img_obs], prior=zero_prior).splats == []

    # Plain image without mask/bg/box_2d (has_fg_cue=False), plus one splat behind camera & one out-of-frame
    img_plain = [[(0.2, 0.6, 0.9) for _ in range(10)] for _ in range(8)]
    obs_plain = CameraObservation(camera_id="cam-a", calibration=cal, image=img_plain)
    res_plain = estimate_moving_splats(car, [obs_plain], refine_pose=False, iterations=1)
    assert len(res_plain.splats) == 6 * 4 * 4

    # All splats behind camera or out of frame (tests tested==0 in pose refinement and colored_indices empty)
    behind_box = Box3D(id="b1", center=(0.0, 0.0, 20.0), size=(2.0, 2.0, 2.0))
    offscreen_box = Box3D(id="o1", center=(200.0, 200.0, 0.0), size=(2.0, 2.0, 2.0))
    obs_masked_off = CameraObservation(
        camera_id="cam-a",
        calibration=cal,
        image=img_plain,
        mask=[[0] * 10 for _ in range(8)],
    )
    res_behind = estimate_moving_splats(behind_box, [obs_masked_off], grid=(2, 2, 2), iterations=1)
    assert len(res_behind.splats) == 8
    res_off = estimate_moving_splats(offscreen_box, [obs_masked_off], grid=(2, 2, 2), iterations=1)
    assert len(res_off.splats) == 8

    # All splats carved below min_opacity -> fallback retains single best splat + tests skip below min_opacity*0.5
    in_view_box = Box3D(id="v_carve", center=(0.0, 0.0, 1.0), size=(2.0, 2.0, 2.0))
    res_carved = estimate_moving_splats(
        in_view_box,
        [obs_masked_off],
        grid=(2, 2, 2),
        iterations=6,
        carve_decay=0.2,
        min_opacity=0.2,
    )
    assert len(res_carved.splats) == 1

    # Occluded back splat inherits nearest colored front splat (tall box along camera Z with tight depth_margin)
    deep_box = Box3D(id="deep", center=(0.0, 0.0, 2.0), size=(0.5, 0.5, 5.0))
    obs_fg_only = CameraObservation(
        camera_id="cam-a",
        calibration=cal,
        image=[[(10, 200, 30) for _ in range(100)] for _ in range(80)],
        mask=[[1] * 100 for _ in range(80)],
    )
    res_deep = estimate_moving_splats(deep_box, [obs_fg_only], grid=(1, 1, 6), iterations=1, refine_pose=False)
    assert all(s.g == 200 for s in res_deep.splats)

    # MovingSplatTracker + export_splat_world with both tracker and explicit mapping
    tracker = MovingSplatTracker(grid=(2, 2, 2), iterations=2)
    active = tracker.update([person], [obs_fg_only])
    assert "p1" in active
    assert tracker.get("p1") is active["p1"]
    tracker.update([person], [obs_fg_only])
    assert active["p1"].observations == 1
    p1 = tracker.get("p1")
    assert p1 is not None
    assert p1.observations == 2

    t = datetime(2026, 11, 12, 5, 25, 0, tzinfo=timezone.utc)
    scene = Scene3D(place="weighbridge", points=[Point3D(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 80, 90, 100)])
    frame = SplatFrame(camera_id="cam-a", time=t, image_path="img.jpg", calibration=cal, boxes_3d=(person,))
    out1 = export_splat_world(tmp_path / "exp1", static_scene=scene, frames=[frame], dynamic_splats=tracker)
    dyn1 = json.loads(out1["dynamic_parts"].read_text("utf-8"))
    assert "p1" in dyn1["dynamic_splats"]
    assert (tmp_path / "exp1" / dyn1["dynamic_splats"]["p1"]["splat_ply"]).is_file()

    # Explicit dict with non-alphanumeric track ID sanitization + GaussianSplat sanity check
    custom_splat = MovingObjectSplat(
        track_id="site/truck:1",
        splats=[GaussianSplat(0.0, 0.0, 0.0, 0.2, 0.2, 0.2, 0.9, 255, 0, 0)],
    )
    out2 = export_splat_world(
        tmp_path / "exp2",
        static_scene=scene,
        frames=[frame],
        dynamic_splats={"site/truck:1": custom_splat},
    )
    dyn2 = json.loads(out2["dynamic_parts"].read_text("utf-8"))
    assert dyn2["dynamic_splats"]["site/truck:1"]["splat_ply"] == "dynamic_splats/site_truck_1.ply"
    tracker.clear()
    assert tracker.get("p1") is None
