# Simple mode

One object, plain calls, no asyncio. Every result has `describe()` and `to_dict()`.

## What is there

```python
from pdigger_outdoors_sdk import Yard

yard = Yard()
now = yard.now("weighbridge")
print(now.vehicles, now.people)
print(yard.at("2026-12-03T05:33:20Z", "weighbridge").describe())
```

```text
1 1
weighbridge, 2026-12-03 05:33:20Z, from history: 1 vehicle, 1 person
  person weighbridge-P000003, standing for 10 s, on Scale, seen by cam-a and cam-b
  semi-trailer weighbridge-V000017, standing for 1 min 40 s, on Scale, 50-75 % full, seen by cam-a and cam-b
```

With one place only, you need not name it. `at` takes a time, or words: `"-15m"` is 15 minutes before the newest data.

`watch` tells you about once a second, for as long as you read. This waits until a person is there:

```python
for now in yard.watch("weighbridge"):
    if now.people:
        print(now.describe())
        break
```

```text
weighbridge, 2026-12-03 07:00:00Z, live: 1 vehicle, 1 person
  semi-trailer weighbridge-V000027, standing for 7 min 38 s, on Scale, 25-50 % full, about 12 block trays, seen by cam-a and cam-b
  person weighbridge-P000005, standing for 50 s, seen by cam-b
```

## Visits

```python
for report in yard.visits("weighbridge", last="75m", kind="all", limit=3):
    print(report.describe())
```

```text
forklift weighbridge-V000026, 2026-12-03 06:40:00Z to 06:40:59Z (1 min), complete
  load: covered when it came, not known when it left
  cargo: other cargo
  seen by 1 camera: cam-b
semi-trailer weighbridge-V000027, since 2026-12-03 06:52:00Z (8 min so far), still here
  looks: white cab, silver body, 1 trailer
  load: 25-50 % full when it came (84 % sure)
  cargo: about 12 block trays
  standing since 06:52:22Z on Scale, whole vehicle on it
  seen by 2 cameras: cam-a, cam-b
  so far in doubt: a camera that saw it did not fit the others
person weighbridge-P000005, since 2026-12-03 06:58:30Z (1 min 25 s so far), still here
  looks: no hard hat
  standing since 06:59:10Z
  seen by 1 camera: cam-b
```

`visits` gives vehicles; ask for `kind="person"` or `kind="all"`. The stretch of time is one of these:

| Say | Means |
|---|---|
| `last="2h"` | the last two hours (`s`, `m`, `h`, `d`) |
| `day="2026-11-06"` | that day (UTC) |
| `since=...`, `until=...` | from a time, to a time: `"2026-11-06T09:00:00Z"`, `"2026-11-06"`, `"-2h"`, or a `datetime` |
| nothing | everything the unit has |

A `datetime` without a time zone counts as UTC. For the clock on your wall, use `datetime.now().astimezone()`.

More filters: `stream`, `type` (`"semi_trailer"`, `"wheel_loader"`, ...), `load` (`"loaded"`, `"empty"`, `"covered"`,
`"hidden"`), `zone` (only those that were in that zone, such as `"scale"`), `state` (`"open"`, `"closed"`, `"merged"`),
`complete`, `min_s` (at least so many seconds), and `limit` (only the newest so many). `type="none"` and `load="none"` mean:
not known. The visits come oldest first.

A report has the facts too:

```python
report = yard.visit("weighbridge-V000017")
print(report.noun, "|", report.start, "|", report.duration_s)
print(report.load_came, "->", report.load_left, "|", report.load_change, "|", report.load_sure)
print(report.cameras, report.complete, report.why)
```

```text
semi-trailer | 2026-12-03 05:31:20.250000+00:00 | 161.8
50-75 % full -> empty | unloaded_here | 0.81
['cam-a', 'cam-b'] True []
```

`to_dict()` is a flat row for a table; `report.visit` is all the unit sent.

## Complete, or not

A visit is **complete** when it has ended and nothing about it is in doubt. Otherwise the report says why not. A `note` is
only good to know: a complete visit can have one.

```python
for id in ("weighbridge-V000022", "weighbridge-V000019"):
    report = yard.visit(id)
    print(report.complete, report.describe().splitlines()[-1])
```

```text
False   not complete because: a camera that saw it did not fit the others; it was last seen inside, not at an edge of the view
True   note: only one camera saw it where two should
```

## Many in a few lines

```python
print(yard.visits("weighbridge").summary().describe())
```

```text
10 visits (10 vehicles), 2026-12-03 05:31:20Z to 06:59:05Z
9 finished (5 complete, 4 not complete), 1 still here
types: 4 semi-trailers, 1 car, 1 forklift, 1 pickup truck, 1 straight truck, 1 wheel loader, 1 not known
loads: 4 loaded, 1 covered, 1 not visible, 1 not known
load changes: 1 loaded here, 1 unloaded here, 1 no change, 3 not known
stay: 10 min 21 s on average, 54 min 5 s at most (weighbridge-V000021)
stops: 10, 31 min 5 s in all (6 on Scale, 2 on Queue)
cameras: cam-b 8, cam-a 6, cam-c 3
places: weighbridge 10
not complete: 2 because its type is not sure; 1 because a camera that saw it did not fit the others; 1 because it was already inside when it was first seen; 1 because it was out of sight for over 10 s; 1 because its load could not be read; 1 because it was last seen inside, not at an edge of the view; 1 because the stream ended while it was there
```

## Counts and events

```python
counts = yard.counts("weighbridge", since="2026-12-03T05:00:00Z", until="2026-12-03T07:00:00Z")
print(counts.describe())
print(yard.events(visit="weighbridge-V000017", limit=4).describe())
```

```text
weighbridge, vehicles, 2026-12-03 05:00:00Z to 07:00:00Z: 10 came, 9 left, stay 10 min 21 s on average, 54 min 5 s at most
  types: 4 semi-trailers, 1 car, 1 forklift, 1 pickup truck, 1 straight truck, 1 wheel loader, 1 not known
  loads: 4 loaded, 1 covered, 1 not visible, 1 not known
  2026-12-03 05:00:00Z to 06:00:00Z: 3 came, 2 left
  2026-12-03 06:00:00Z to 07:00:00Z: 7 came, 7 left
2026-12-03 05:33:50Z weighbridge-V000017 crossed Barrier (left to right)
2026-12-03 05:33:51Z weighbridge-V000017 crossed the line of cam-b (right to left)
2026-12-03 05:34:02Z weighbridge-V000017 was unloaded here
2026-12-03 05:34:02Z weighbridge-V000017 left after 2 min 42 s
```

`came` counts the visits that began in that time, `left` those that ended. That includes vehicles that were already there
at the start, were lost from view, or were still there when the recording or the unit stopped.

## One place, one camera

```python
scale = yard.place("weighbridge")
roof = yard.stream("cam-c")
print(len(scale.visits()), "visits at the place,", len(roof.visits()), "of them seen by cam-c")
```

```text
10 visits at the place, 3 of them seen by cam-c
```

## Pictures and files

```python
yard.picture("cam-a").save("now.jpg")
yard.picture(visit="weighbridge-V000017", when="arrived").save("truck.jpg")
print(yard.save("thursday.ndjson.gz", day="2026-12-03").describe())
```

```text
saved 59 messages to thursday.ndjson.gz (visit 31, event 21, alignment 5, stream 2)
```

`Replay.open("thursday.ndjson.gz")` answers the same questions from the file, without the unit.

Next: [advanced mode](02-advanced-mode.md), or [live and history](03-live-and-history.md).
