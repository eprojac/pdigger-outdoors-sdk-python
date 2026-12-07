"""Add SDK 3-D boxes onto Marigold depth/normals/albedo, live-estimate moving track splats, and export a splat world."""

from __future__ import annotations

from pathlib import Path

from pdigger_outdoors_sdk import (
    CameraCalibration,
    CameraObservation,
    MovingSplatTracker,
    Scene3D,
    SplatFrame,
    Yard,
    boxes_3d,
    export_splat_world,
)


def main(out_dir: str = "splat_world") -> None:
    with Yard() as yard:
        now = yard.now("weighbridge")
    cal = CameraCalibration(
        camera_id="cam-a",
        width=8,
        height=4,
        fx=6.0,
        fy=6.0,
        cx=4.0,
        cy=2.0,
        rotation=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        translation=(0.0, 0.0, 4.0),
    )
    depth = [[2.0] * 8 for _ in range(4)]
    normals = [[(0.0, 0.0, 1.0)] * 8 for _ in range(4)]
    albedo = [[(0.6, 0.6, 0.6)] * 8 for _ in range(4)]
    frame_rgb = [[(0.15, 0.45, 0.85)] * 8 for _ in range(4)]

    scene = Scene3D.from_marigold(depth, normals, albedo, cal, place="weighbridge", log_depth=False, stride=2)
    scene.add_boxes(now)
    frame_boxes = boxes_3d(now)

    # Live-estimate moving track geometry & colorization from calibrated camera frames
    tracker = MovingSplatTracker(grid=(4, 2, 2), iterations=3)
    obs = CameraObservation(camera_id="cam-a", calibration=cal, image=frame_rgb, background=albedo)
    live_splats = tracker.update(now, [obs])

    moving_2d = tuple(b for obj in now.objects if "cam-a" in obj.boxes for b in (obj.boxes["cam-a"],))
    assert now.time is not None
    paths = export_splat_world(
        Path(out_dir),
        static_scene=scene,
        frames=[
            SplatFrame(
                camera_id="cam-a",
                time=now.time,
                image_path="images/cam-a.jpg",
                calibration=cal,
                boxes_3d=tuple(frame_boxes),
                moving_boxes_2d=moving_2d,
            )
        ],
        dynamic_splats=tracker,
    )
    n_splats = sum(len(s.splats) for s in live_splats.values())
    name = paths["annotations"].name
    print(f"{len(scene.points)} points, {len(scene.boxes)} 3-D boxes, {n_splats} live splats -> {name}")


if __name__ == "__main__":
    main()
