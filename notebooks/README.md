# Yard reports

[![A weighbridge from above: the scale, three cameras with their views, and the ways vehicles and people took](demo/weighbridge.png)](demo/weighbridge.html)

A notebook that asks a yard unit, or a file, what is in the yard now and what was there before, and draws it with
matplotlib: the place from above with its zones and cameras, the ways the visits took, the same in 3-D, the counts as a
chart, and one visit's report with its best picture and the boxes the unit found in it.

Without a unit it replays [five minutes of a weighbridge](data/weighbridge.ndjson.gz) with three cameras, recorded from
a unit with `OutdoorsClient.record()`: 55 visits, 25 of them on the move. Its [exported page](demo/weighbridge.html)
holds every figure and text; download it and open it in a browser. A recording holds no pictures, so there the chosen
visit has its way and its stops, and no picture.

## Run it

Open the notebook in Colab or Jupyter and run all its cells. The first cell installs what is missing: the SDK,
matplotlib and pandas.

- To ask a unit, set `PDIGGER_OUTDOORS_URL` before you start, or set `SOURCE` to `unit` and `URL` to its address.
- To replay a file of your own, set `SOURCE` to `file` and `RECORDING` to its path or address. The maps need positions:
  a file made with `record()` has them, one made with `yard.save()` has the visits and events only.
- `PLACE`, `SINCE`, `UNTIL` and `VISIT` choose what is shown, `ELEV` and `AZIM` where the 3-D view looks from.
- `EXPORT` saves the figures and texts as one page. A unit's pictures can show number plates and faces: keep a page
  made from a unit private.

[Open in Colab](https://colab.research.google.com/github/eprojac/pdigger-outdoors-sdk-python/blob/main/notebooks/pDigger_Outdoors_Yard_Reports.ipynb) · [View the notebook](pDigger_Outdoors_Yard_Reports.ipynb)

## 3-D splat world

[![Four views of the weighbridge as splats: wide, close-up, vans and workers, from above](demo/splats_world_beauty4.jpg)](pDigger_Outdoors_3D_Splat_World.ipynb)

A second notebook turns a moment of the yard into metric 3-D boxes (`pdigger_outdoors_sdk.scene3d`, in Python only),
then into 3-D Gaussian splats in each vehicle's and person's shape, draws them from two viewpoints and exports the
world for splat viewers.

The splats and their pictures need a CUDA GPU with `torch` and `gsplat` (in Colab, a GPU runtime). Without one the
notebook still builds the boxes and the export, and shows [two pictures rendered earlier](demo/splats_world_hero.jpg);
the camera frames in the corner of the first are blurred.

[Open in Colab](https://colab.research.google.com/github/eprojac/pdigger-outdoors-sdk-python/blob/main/notebooks/pDigger_Outdoors_3D_Splat_World.ipynb) · [View the notebook](pDigger_Outdoors_3D_Splat_World.ipynb)
