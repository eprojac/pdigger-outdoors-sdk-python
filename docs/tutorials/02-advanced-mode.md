# Advanced mode

`OutdoorsClient` is for asyncio programs. Use it for live messages, single cameras, raw data and recordings, or when
you do several things at once.

## Live messages

<!-- stored=63 -->
```python
import asyncio

from pdigger_outdoors_sdk import EventMessage, NowMessage, OutdoorsClient, VisitMessage


async def main():
    async with OutdoorsClient() as unit:
        async for message in unit.live(place="weighbridge"):
            if isinstance(message, VisitMessage):
                print(message.change, message.visit.id)
            elif isinstance(message, EventMessage):
                print(message.event.kind, message.event.visit)
            elif isinstance(message, NowMessage):
                print(message.now.vehicles, "vehicles,", message.now.people, "people")


asyncio.run(main())
```

```text
2 vehicles, 0 people
2 vehicles, 1 people
1 vehicles, 0 people
0 vehicles, 0 people
opened weighbridge-P000005
1 vehicles, 0 people
closed weighbridge-V000021
updated weighbridge-P000005
updated weighbridge-V000027
1 vehicles, 1 people
```

| Message | When |
|---|---|
| `VisitMessage` | a visit opened, changed, closed, or turned out to be part of another |
| `EventMessage` | something happened |
| `AlignmentMessage` | the cameras of a place fit together differently |
| `StreamMessage` | a stream came up, went down or changed |
| `NowMessage` | the newest picture of a place, about every second |
| `GapMessage` | the unit no longer holds messages you asked for |

`live` also takes `stream`, `kinds`, `since` (stored messages from then on come first) and `last_id` (the number of the
last message you have). When the connection ends, it is closed and opened again where it was; when the unit asks to wait
over 30 s first, its error is given at once.

## Wait for something

<!-- stored=20 -->
```python
async def main():
    async with OutdoorsClient() as unit:
        message = await unit.wait_for("left", place="weighbridge", timeout=60)
        print(message.describe())


asyncio.run(main())
```

```text
2026-12-03 05:34:02Z weighbridge-V000017 left after 2 min 42 s
```

`wait_for` takes a kind of event, a kind of message, or a function that says whether a message fits.

## One camera

```python
async def main():
    async with OutdoorsClient() as unit:
        async with unit.streams.frames("cam-a", since="2026-12-03T06:57:00Z", every=1.0) as frames:
            async for frame in frames:
                seen = ", ".join(f"{o.label} {o.mode}" for o in frame.objects)
                print(frame.g, frame.time.time(), seen)
                if frame.g > 26350:
                    break
        async for packet in unit.streams.packets("cam-a", since="2026-12-03T06:57:03.5Z"):
            print(packet["schema"], packet["g"])
            break


asyncio.run(main())
```

```text
26341 06:57:00.040000 Semi + trailer(s) held
26346 06:57:01.040000 Semi + trailer(s) observed
26351 06:57:02.040000 Semi + trailer(s) observed, Person observed
om1l1 26359
```

Stored frames come first, then the live ones. When the connection breaks, the frames in between are read from the
unit's history. Leave a stream early with `async with`, so that its connection is closed. `every` is 0 (every frame) to
86400 seconds; anything else is `invalid_param` before anything is asked.

## Every operation

`unit.api` has one method for each operation of the unit's API, with typed results:

```python
async def main():
    async with OutdoorsClient() as unit:
        page = await unit.api.list_visits(place="weighbridge", kind="vehicle", limit=2)
        print([v.id for v in page.items], page.next is not None)
        async for visit in unit.visits(place="weighbridge", complete=True, limit=2):  # all pages
            print(visit.id, visit.type, visit.duration_s)
        path = await unit.path("weighbridge-V000017")
        print(path.units, [(p.x, p.y) for p in path.points])


asyncio.run(main())
```

```text
['weighbridge-V000017', 'weighbridge-V000018'] True
weighbridge-V000017 semi_trailer 161.8
weighbridge-P000003 human 64.4
m [(0.0, 0.0), (1.0, 0.0)]
```

Every object keeps what the unit sent in `raw`, with fields this SDK does not know.

## Record

```python
async def main():
    async with OutdoorsClient() as unit:
        saved = await unit.record("live.ndjson", messages=5, since="-1h")
        print(saved.describe())


asyncio.run(main())
```

```text
saved 5 messages to live.ndjson (now 3, event 1, visit 1)
```

`record(path, seconds=60)` records for a minute. Unlike `save`, it keeps the `now` pictures too.

## Several things at once

```python
async def main():
    async with OutdoorsClient() as unit:
        places = await unit.api.list_places()
        nows = await asyncio.gather(*(unit.api.get_now(p.id) for p in places))
        for now in nows:
            print(now.place, now.vehicles)


asyncio.run(main())
```

```text
weighbridge 1
loading-yard 1
north-gate 0
```

Options of both clients: `token` (a bearer token), `timeout`, `stream_timeout`, `retries`, `headers`, `transport`.
Blanks and tabs at the ends of a token or a header's value are not sent, and a token of blanks is none. A header's name
is a token of RFC 9110 (letters, digits and ``!#$%&'*+-.^_`|~``), else `invalid_param`.

Next: [live and history](03-live-and-history.md).
