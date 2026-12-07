# pDigger Outdoors SDK for Python

Ask a yard unit what is in the yard now, and what was there before.

A yard unit is a small computer with one or more cameras. It sees vehicles and people, follows them, and keeps a record:
when each one came and left, where it stopped, how full it was. Several cameras that see the same place give one record.
It is a record of what the unit saw: a vehicle that it lost and found again can be in it as two visits.
This SDK reads that record. It needs Python 3.10 or newer and one package, `httpx`.

```sh
python -m pip install "pdigger-outdoors-sdk @ git+https://github.com/eprojac/pdigger-outdoors-sdk-python@v0.1.1"
```

It is not on PyPI: this installs version 0.1.1 from GitHub. The wheel is also attached to
[the release](https://github.com/eprojac/pdigger-outdoors-sdk-python/releases/tag/v0.1.1).

## First steps

```python
from pdigger_outdoors_sdk import Yard

yard = Yard()  # PDIGGER_OUTDOORS_URL, or http://outdoors-orin.local:8130
print(yard.now("weighbridge").describe())
print(yard.visit("weighbridge-V000017").describe())
```

```text
weighbridge, 2026-12-03 07:00:00Z, live: 1 vehicle, 1 person
  semi-trailer weighbridge-V000027, standing for 7 min 38 s, on Scale, 25-50 % full, about 12 block trays, seen by cam-a and cam-b
  person weighbridge-P000005, standing for 50 s, seen by cam-b
semi-trailer weighbridge-V000017, 2026-12-03 05:31:20Z to 05:34:02Z (2 min 42 s), complete
  looks: white cab, silver body, 2 trailers
  load: 50-75 % full when it came, empty when it left (unloaded here, 81 % sure)
  stopped 1 min 58 s on Scale, whole vehicle on it
  on Queue for 7 s, no stop there
  crossed Barrier at 05:33:50Z (left to right)
  seen by 2 cameras: cam-a, cam-b
```

Every result says what it is in plain English (`describe()`) and as data (`to_dict()`).

| Question | Call |
|---|---|
| What is there now? | `yard.now("weighbridge")` |
| What was there at 10:30? | `yard.at("2026-12-03T10:30:00Z", "weighbridge")` |
| Who came in the last two hours? | `yard.visits(last="2h")` |
| Who came that day? | `yard.visits(day="2026-11-06")` |
| Tell me of every visit as it ends | `for report in yard.follow(): ...` |
| How many came and left, hour by hour? | `yard.counts(day="2026-11-06")` |
| What happened, event by event? | `yard.events(last="1h")` |
| Do the cameras agree? | `yard.alignment("weighbridge")` |
| Show me | `yard.picture("cam-a")` |
| Keep it in a file | `yard.save("friday.ndjson.gz", day="2026-11-06")` |

`yard.place("weighbridge")` and `yard.stream("cam-a")` have the same calls, narrowed to one place or one camera.

## Without a unit

A saved file answers the same questions.

```python
from pdigger_outdoors_sdk import Replay

replay = Replay.open("yard.ndjson")
print(replay.describe())
print(replay.visits("weighbridge", type="semi_trailer").summary().describe())
```

```text
recording of yard-unit (Yard unit): 3 places, 6 streams, 72 messages, 19 visits, 2026-10-27 08:15:00Z to 2026-12-03 07:00:00Z
4 visits (4 vehicles), 2026-12-03 05:31:20Z to 06:52:00Z
3 finished (2 complete, 1 not complete), 1 still here
types: 4 semi-trailers
loads: 3 loaded, 1 not known
load changes: 1 unloaded here, 1 no change, 1 not known
stay: 4 min 50 s on average, 6 min 45 s at most (weighbridge-V000018)
stops: 4, 18 min 35 s in all (4 on Scale)
cameras: cam-a 4, cam-b 4, cam-c 1
places: weighbridge 4
not complete: 1 because its load could not be read
```

## Advanced mode

`OutdoorsClient` is the asyncio client: live messages, frames, raw packets, recordings, and one method for each
operation of the API.

<!-- stored=66 -->
```python
import asyncio

from pdigger_outdoors_sdk import OutdoorsClient


async def main():
    async with OutdoorsClient() as unit:
        async for message in unit.live(place="weighbridge", kinds=["visit", "event"], since="-20m"):
            print(message.describe())


asyncio.run(main())
```

```text
visit opened: forklift weighbridge-V000026, since 2026-12-03 06:40:00Z (1 s so far), still here
visit closed: forklift weighbridge-V000026, 2026-12-03 06:40:00Z to 06:40:59Z (1 min), complete
visit opened: semi-trailer weighbridge-V000027, since 2026-12-03 06:52:00Z (1 s so far), still here
visit opened: person weighbridge-P000005, since 2026-12-03 06:58:30Z (1 s so far), still here
visit closed: car weighbridge-V000021, 2026-12-03 06:05:00Z to 06:59:05Z (54 min 5 s), not complete
visit updated: person weighbridge-P000005, since 2026-12-03 06:58:30Z (1 min 25 s so far), still here
visit updated: semi-trailer weighbridge-V000027, since 2026-12-03 06:52:00Z (8 min so far), still here
```

When the connection breaks, it is opened again where it was: no message is missing and none comes twice.
When the unit itself no longer holds what came in between, a `gap` message says so.

## Draw it

[A Jupyter notebook](notebooks/README.md) draws a yard from these answers with matplotlib: the place from above with its
zones and cameras, the ways the visits took, the same in 3-D, the counts as a chart, and one visit's report with its best
picture and the boxes the unit found in it. It asks a unit or replays a file, and needs matplotlib and pandas besides
the SDK. [Its page of five minutes of a weighbridge](notebooks/demo/weighbridge.html) shows what it draws.

[![A weighbridge from above with the ways of 70 visits](notebooks/demo/weighbridge.png)](notebooks/demo/weighbridge.html)

## Tests without a unit

```python
from pdigger_outdoors_sdk import Yard
from pdigger_outdoors_sdk.testing import FakeUnit, make_visit

fake = FakeUnit()
fake.close_visit(make_visit("weighbridge-V000001", type="car"))
yard = Yard("http://fake", transport=fake)
assert yard.visits()[0].type == "car"
```

## Read on

| Page | What |
|---|---|
| [Start here](docs/tutorials/00-start-here.md) | the unit, its words, the first call |
| [Simple mode](docs/tutorials/01-simple-mode.md) | every call of `Yard` |
| [Advanced mode](docs/tutorials/02-advanced-mode.md) | the asyncio client |
| [Live and history](docs/tutorials/03-live-and-history.md) | none missing and none twice; files |
| [Several cameras](docs/tutorials/04-several-cameras.md) | one record from several views |
| [examples/](examples) | small programs to start from |
| [notebooks/](notebooks/README.md) | notebooks: a yard's maps, 3-D, counts and a visit's picture; the yard as 3-D splats |
| [spec/SDK-DESIGN.md](spec/SDK-DESIGN.md) | the contract of all four languages |
| [TESTING.md](TESTING.md) | how it is tested |

Apache-2.0 licence. The same SDK exists in TypeScript, Go and Rust, and writes the same words.
