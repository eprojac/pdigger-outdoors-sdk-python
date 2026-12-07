# pDigger Outdoors SDK: the contract of its four languages

Python, TypeScript, Go and Rust ask the same questions, send the same requests and write the same words, byte for byte.
The Python SDK is the reference. Where this document and the fixtures differ, the fixtures are right: tell us.

**How to port.** Read sections 1 to 3, build the models and the text (5, 6), and make `golden/` and `vectors/` pass
(9). Then build the streams (4), recordings (7) and the fake unit (8).

Words used here:

| Word | Meaning |
|---|---|
| Unit | The device in the yard. It interprets its cameras and answers the API `/api/v3`. |
| Stream | One camera's view over time: a live camera, or a recording gathered earlier. |
| Place | One location, seen by one or more streams. |
| Visit | One vehicle's or person's stay at a place, from first to last seen. |
| Event | Something that happened at a time: arrived, stopped, crossed a gate, ... |
| Alignment | How the streams of a place are tied together in time and space. The unit does this, never the SDK. |
| Names | What zones and gates are called, and which streams' clocks are not verified (6.2). |
| Log | The unit's numbered list of messages. Numbers only go up. |

## 1. Names and packages

| | Python | TypeScript | Go | Rust |
|---|---|---|---|---|
| Folder (and repository) | `pdigger-outdoors-sdk-python` | `pdigger-outdoors-sdk-ts` | `pdigger-outdoors-sdk-go` | `pdigger-outdoors-sdk-rust` |
| Package | PyPI `pdigger-outdoors-sdk` | npm `pdigger-outdoors-sdk` | module `github.com/eprojac/pdigger-outdoors-sdk-go` | crate `pdigger-outdoors-sdk` |
| Import | `pdigger_outdoors_sdk` | `"pdigger-outdoors-sdk"` | package `pdiggeroutdoors` | `pdigger_outdoors_sdk` |
| Test helpers | `pdigger_outdoors_sdk.testing` | `"pdigger-outdoors-sdk/testing"` | package `outdoorstest` | `pdigger_outdoors_sdk::testing` |
| Runs on | Python 3.10+, `httpx` | Node 18+, browsers; no dependency | Go 1.23+, standard library | stable Rust, tokio, reqwest, serde_json |
| User agent | `pdigger-outdoors-sdk-python/0.1.0` | `pdigger-outdoors-sdk-ts/0.1.0` | `pdigger-outdoors-sdk-go/0.1.0` | `pdigger-outdoors-sdk-rust/0.1.0` |

Names in this document are Python's. The other languages write them in their own case (`stream_timeout` is
`streamTimeout` in TypeScript and `StreamTimeout` in Go). Where a language reserves a word, it adds what is usual there.

| | Python | TypeScript | Go | Rust |
|---|---|---|---|---|
| Simple mode | blocking calls | promises | blocking calls, `ctx` first | `async fn` |
| What goes on (follow, watch, live) | iterator (simple), `async for` (advanced) | `AsyncIterable` | `iter.Seq2[T, error]` | `Stream<Item = Result<T, OutdoorsError>>` |
| Optional arguments | keyword arguments | one options object, last | one options struct, last | one options struct with `Default`, last |
| Stop early | leave the loop, `close()` | leave the loop, `AbortSignal` | leave the loop, cancel `ctx` | drop the stream |
| A time argument | `TimeLike`: text, `datetime`, `date`, epoch seconds | text, `Date`, epoch seconds | `When`: text, or `Time(t)` | `When`: `From<&str>`, `From<DateTime>` |
| Time limits | seconds | milliseconds (`timeoutMs`) | `time.Duration` | `Duration` |
| `describe()`, `to_dict()` | same | `describe()`, `toDict()` | `Describe()`, `ToMap()` | `describe()`, `to_value()` |
| Error | `OutdoorsError` | `OutdoorsError` | `*Error` | `OutdoorsError` |
| No value | `None` | `null` | nil pointer, or `ok == false` | `None` |

`from` and `to` of the API are `start` and `end` in models, `since` and `until` as arguments of the simple and the
advanced client, and `from_` and `to` in `api` (3.3). The API's `Object` is `YardObject`. `Frame.raw` (the model's
packet) is `Frame.packet`; `raw` is always the JSON the model was read from.

## 2. Simple mode

### 2.1 Yard and Replay

`Yard(url)` asks a unit, `Replay.open(path or address)` a recording (7.3). Both have the same calls.

| Call | Gives |
|---|---|
| `about()` (only Yard) | `Root`: what the unit is |
| `places()`, `streams()` | `Results` of `Place`, `Stream` |
| `alignment(place)` | `Alignment` |
| `now(place, kind)` | `Now`: what is there now (of a recording: at its end) |
| `at(time, place, kind)` | `Now`: what was there at a time |
| `watch(place, kind)` | a `Now` about every second, without end |
| `visits(place, stream, kind, since, until, last, day, type, load, zone, state, complete, min_s, limit)` | `Visits`: `VisitReport`s, oldest first |
| `visit(id)` | `VisitReport` |
| `follow(place, stream, kind, zone, since)` | a `VisitReport` for every visit as it closes, without end (of a recording: to its end) |
| `events(place, stream, visit, kind, since, until, last, day, limit)` | `Results` of `Event`, oldest first |
| `counts(place, kind, zone, min_s, since, until, last, day, bucket)` | `Counts` |
| `picture(stream, at)` or `picture(visit, when)` | `Picture` (of a recording: always a `no_data` error) |
| `save(path, place, since, until, last, day, kinds)` (only Yard) | `Saved` |
| `summary()` (only Replay) | the summary of `visits(kind="all")` |
| `place(id)`, `stream(id)` | the same object, narrowed |

Every result has `describe()` (plain English, section 6) and `to_dict()` (plain data). `Results` and `Visits` are lists (in
Python a slice of one is one too); they describe themselves line after line (`nothing` and `no visits` when empty) and are
`{"items": [...]}` as data.
`Visits.summary()` is 6.5. A narrowed object shares the connection; narrowing never asks the unit (a `Replay` does check
that the place or stream is there).

### 2.2 What the arguments mean

Checked before anything is sent; the error is `invalid_param`, and its `field` is the argument's name (`since`, `until`,
`at`; in `api` the parameter's, 3.3):

- `kind` (`field` `kind`): `vehicle`, `person` or `all`. The default is `vehicle` for `visits`, `follow` and `counts`,
  and all for `now`, `at` and `watch`. `all` (or none) sends no `kind`. The `kind` of `events` is a kind of event and is
  passed on as it is.
- `limit` (`field` `limit`): a whole number, 1 or more. It means the newest so many; they still come oldest first.
- `type` and `load` also take `none`: not known. The unit checks them, as it does `state`, `zone`, `min_s`, `bucket` and
  the ids. An empty text is not "none given": it is sent, and the unit refuses it (a recording too, below). Only in Go,
  whose options are plain texts, is an empty one "not given".
- `zone` is the id of a zone of the place: only the visits that were in it at some time (one of the visit's `zones`).
- `since`, `until`, `last`, `day`: section 5.1, "windows".
- `day` and `last` are for `visits`, `events`, `counts` and `save`.
- `kinds` of `save` and `record`: a list, or (in Python and TypeScript) one text with commas.
- `picture` is of a stream or of a visit (a recording has none and does not check this). What a yard is narrowed to does not
  count here. With `visit`, a `stream` (`give a stream or a visit, not both`, field `stream`) and an `at`
  (`at is for the picture of a stream`, field `at`) are errors; without it a `when` is
  (`when is for the picture of a visit`, field `when`).

Place and stream of a call: when the call names a place or a stream, they are the call's place (else the place it is
narrowed to) and the call's stream. Otherwise they are what it is narrowed to. Calls without a `stream` argument use the
stream it is narrowed to only when they name no place.

A place or a stream that filters a list (`visits`, `follow`, `events`, `counts`) and is not there is `invalid_param`:
`place is a, b, c, not 'x'` (the ids in their order; field `place`, and the same for `stream`). A stream of another place
is `invalid_param`, `stream 's' is not at place 'p'` (field `stream`). Where the place, the stream or the visit is what is
asked for (`now`, `at`, `watch`, `alignment`, `visit`, narrowing), one that is not there is `not_found`, `no place 'x'`.
A recording says the same as the unit.

What is checked first when several things are wrong, by a recording as by a yard and its unit: what needs no data, then
the place and the stream, then the times. A time in words (`soon`) is passed on as it is and found wrong only with the
times. One call after another:

| Call | Order |
|---|---|
| `now`, `watch` | kind, place |
| `at` | kind, a time that is no time at all (5.1), place, the time |
| `visits` | window (5.1), limit, kind, place and stream, the times |
| `follow` | a `since` that is no time at all, kind, place and stream, `since` |
| `events` | window, limit, place and stream, the times |
| `counts` | window, kind, place, the times |

The one place of `now`, `at`, `watch` and `alignment`: the place above; else the place of the stream above
(`getStream`, when it names one); else the only place there is (`listPlaces`). Several places are the error
`which_place`, `there are several places, say which one: a, b` (sorted by id, field `place`); none is `no_data`,
`there is no place`. In the same way `picture` takes the only stream: `invalid_param`,
`there are several streams, say which one: a, b` (field `stream`), or `no_data`, `there is no stream`.

### 2.3 What is asked

| Call | Requests, in order |
|---|---|
| `about` | `getRoot` |
| `places` | `listPlaces`; kept: the place it is narrowed to, the places that have the stream it is narrowed to |
| `streams` | `listStreams` with the place it is narrowed to; kept: the stream it is narrowed to |
| `alignment` | the one place, `getAlignment` |
| `now`, `at` | the one place, the names, `getNow` with `at` and `kind`; of a stream, narrowed (7.3) |
| `visits` | `listVisits`, all pages, with `order` `asc`, or `desc` when there is a `limit`; then the names. Without `state`, merged visits are left out |
| `visit` | `getVisit`, the names |
| `events` | the names, `listEvents`, all pages, as for `visits` |
| `counts` | `getCounts`. Of a stream: `listVisits` with `stream`, `kind`, `zone`, `min_s`, `from` and `to`, all pages, then the one place, then 7.4 from the first page's `from` to its `to` (`no_data` without them) |
| `picture` | `getVisitPicture`, or `getStreamPicture` (before it `listStreams` when no stream is known) |
| `follow`, `watch`, `save` | 4.5, 4.6, 7.5 |

Pages: `limit` is 200, or what is still wanted if that is less; the next page is asked with `cursor` until there is none
or enough is there. A `cursor` that was given before is a `decode` error.

The names are read once for a yard and all that is narrowed from it: `listPlaces`, then `listStreams`. When either fails
there are no names, and they are read again the next time. That is never an error.

## 3. The client (advanced mode)

`OutdoorsClient(url, ...)` has `api` (one method per operation), `streams`, and:

| Call | Gives |
|---|---|
| `names()` | the names, read once as in 2.3 |
| `live(place, stream, kinds, since, last_id, resume=True, max_reconnects)` | messages (4.3) |
| `follow(place, stream, kind, zone, since, max_reconnects)` | `VisitReport`s (4.5) |
| `watch(place, kind, stream)` | `Now`s (4.6) |
| `wait_for(what, place, stream, kinds, since, timeout)` | the first message that fits (4.6) |
| `visits(...)`, `events(...)` | the models, page by page: the parameters of `listVisits` and `listEvents` with `since` and `until`, and `limit` in all. `events` reads the names first |
| `path(visit, step)` | `Path` |
| `export(place, since, until, kinds)` | the lines of the unit's own recording |
| `save(path, place, since, until, kinds)`, `record(path, seconds, messages, place, stream, kinds, since)` | 7.5 |
| `streams.list(place, kind)` | `listStreams` |
| `streams.frames(stream, since, layers, every, resume=True, max_reconnects)` | `Frame`s (4.4) |
| `streams.history(stream, since, until, layers, every, limit)` | stored `Frame`s, page by page |
| `streams.packets(stream, since, resume=True, max_reconnects)` | raw packets (4.4) |
| `streams.picture(stream, at)` | `Picture` |

Here `kind` means all when it is not given, and `all` is taken too. Both clients use the same code for every flow.

### 3.1 Lenient reading

A field that is missing, null or of another type reads as "no value". Types:

| Type | What counts |
|---|---|
| text | a JSON string |
| number | a JSON number (not a boolean), finite, at most 1e12 in size |
| whole number | `5` or `5.0`, at most 2^53 - 1 in size |
| flag | `true` or `false` |
| time | a string that 5.1 reads |
| list | an array, else an empty one; of texts: its strings; of objects: those that decode, the others are left out |
| so many numbers | an array of exactly that many numbers |
| object | an object; a nested one that is missing is no value |

JSON is RFC 8259: `NaN` and `Infinity` are no JSON, nor is JSON nested more than 100 deep (arrays and objects inside each
other: `[[1]]` is 2 deep; what stands in strings does not count). This is checked before anything is read, in every
language alike. A number that no double holds (`1e400`) reads as null. Half of a surrogate pair reads as U+FFFD, in keys
too: written as an escape (`"\ud800"`), and also as itself in a text that is handed to the SDK as a string (a lone UTF-16
half in a JavaScript string, any surrogate code point in a Python `str`; Go and Rust read bytes, where it is no UTF-8).

Every model keeps the JSON object it was read from, with fields no SDK knows, and gives a copy of it (`to_dict()`).
Without one of these fields a model does not decode (error `decode`):

`Stream.id`, `Place.id`, `Zone.id`, `Gate.id`, `PlaceCamera.stream`, `YardObject.id`, `Now.place`, `Visit.id`,
`Visit.state`, `Visit.start`, `Stop.start`, `ZoneStay.zone`, `ZoneStay.start`, `GateCrossing.time`, `CameraView.stream`,
`Doubt.code`, `TrailerLoad.position`, `Event.time`, `Event.kind`, `Point.time`, `Path.visit`, `Alignment.place`,
`Alignment.state`, `AlignmentStream.stream`, `AlignmentPair.a`, `AlignmentPair.b`, `FrameObject.id`, `Frame.stream`,
`Frame.g`, `Frame.time`, `Page.items`, and `schema` of a recording's header.

Worked out when reading:

- `duration_s` of `Visit`, `Stop` and `ZoneStay`: what was sent, else the end minus the start; never below 0.
- `Visit.complete`: what was sent, else closed and without doubts other than notes (6.1). `Visit.model` and
  `Stream.model`: a string, or the `name` of an object.
- `Now.vehicles` and `Now.people`: what was sent, else counted in `objects`. `Now.live` is false when not sent.
- `Person.hi_vis`, `hard_hat`: a flag, or a number (0.5 and more is worn).
- `Event.id`: text, or a whole number as text. From `Event.data`: `seen`, `direction`, `type`, `load`, `load_change`,
  `cargo`, `state`, `reason`, and `duration_s`, which of a `moving` event is `stopped_s`.
- `Cargo.fixed`, `Stream.picture`, `Visit.picture` are false, `Frame.run`, `CountBucket.arrived` and `left` are 0 when
  not sent.
- `YardObject.x`, `y` and `FrameObject.x`, `y` come from `position`; there `position` is the pair of both, no value when
  one is missing. Boxes of another shape are left out.
- `FrameObject.load` is the JSON object as it was sent: the model's own words, not the `Load` of a visit.
- `Load.per_trailer`: a list of `TrailerLoad` (`position` `front` or `rear`, `state`, `band`, `text`), each trailer of a rig
  of two, front first, as sent; empty when not sent (an older unit, one trailer, or a load not established).

### 3.2 Address, requests, retries

- **Address**: the argument, else the environment variable `PDIGGER_OUTDOORS_URL`, else
  `http://outdoors-orin.local:8130`. Blanks at the ends go; without `://` it gets `http://` in front; slashes at the end
  go, then `/api/v3` at the end goes. A path stays as a prefix. With a `@` anywhere after `://` it is `invalid_param`
  (field `url`): `no user or password in the address: use token or headers`; the message does not show the address.
  Else it must be http or https, with a host (a blank or another sign no host has is none), without `?` and `#`; any other
  address is `invalid_param` (field `url`), `not an address like http://outdoors-orin.local:8130: 'the address'`.
- **Secrets in messages**: when a message names an address, it leaves out what may be a secret. Of what follows `://`
  (of all of it when there is no `://`) it shows only what lies between the last `@` and the first `?` or `#`: a user
  and a password go, and so does what follows a `?` or a `#`. When that `@` comes after the first `?` or `#`, nothing
  that follows `://` is shown (a `?` or a `#` may stand in a password, and a `@` in a query). A library's own words are
  repeated only with every address in them cut in this way: an address there is a scheme (a letter, then letters,
  digits, `+`, `-` and `.`) and `://`, up to the next blank (space, tab, CR, LF, FF, VT), `'`, `"`, `<` or `>`. An
  error keeps the library's error as its cause only when cutting changes nothing in its words nor in those of all it
  wraps; else it keeps none, or only an error further down whose words, and those of all below it, cutting leaves as
  they are (in Go so that `errors.Is` still finds `context.Canceled`). In Python a context that is shown counts as a
  cause. The vectors `inputs.json` `secrets` and `scrub` say what is shown.
- **Every request** is a `GET` of address + `/api/v3` + path. Path parameters are percent-encoded, `/` too. Query
  parameters are only those given: lists joined with commas, flags `true` and `false`, numbers as short as possible
  (`2.0` is `2`, `0.4` is `0.4`), times as in 5.1.
- **Headers**: `User-Agent`, `Accept` (table in 3.3), the caller's own headers (which may replace the user agent),
  `Authorization: Bearer <token>` when there is a token (it replaces the caller's `Authorization`), `Last-Event-ID`
  where a log goes on. A header's name is a token of RFC 9110 (one or more of the ASCII letters, digits and
  ``!#$%&'*+-.^_`|~``), else `invalid_param`, field `headers`, `headers: '{name}' is no name of a header` (the name as
  it is). A token or a header's value that is not printable ASCII (blanks and tabs count as such) is `invalid_param`,
  field `token` or `headers`, `{field}: a line end or a character no header takes`; the message does not show it.
  Blanks and tabs at the ends of a value are not sent; a token that is empty then is no token. The headers are checked
  in the caller's order, the name of each before its value, and the token after them, when the client is made. The
  vectors `inputs.json` `headers` say what a request carries.
- **Time limits**: 10 s for a request, at most 5 s of it to connect. A live stream that is silent for 15 s is broken (the
  unit sends a comment line every 5 s).
- **Retries**: 3 more tries after no reply (`transport`) and after HTTP 429, 502, 503 and 504. Before try k = 0, 1, 2 the
  SDK waits what the unit asks for (`retry_ms`, 3.4; else 0) plus a random time between 0 and `min(5, 0.25 * 2^k)`
  seconds. A unit that asks for over 30 s is not waited for: the error is given at once. Opening a stream is tried in the
  same way, and so is a stream that is opened again (4.2): no wait for the unit is longer than 35 s.
- **Injectable**: the transport (so that tests need no network), what waits, and the seed of the random waits.
- A reply below status 400 is read when its status is 200 or 203 and its type is the one of 3.3 (one without a type passes,
  and JSON is what reads as JSON, whatever its type). Anything else is a `decode` error and is not tried again, for a live
  stream too: a redirect (none is followed), or the page of a login that stands in front of the unit.

### 3.3 Operations

`client.api` has one method for each, named like the operation. Each sends one request (with retries).

| Operation | Path | Parameters | Result | `Accept` |
|---|---|---|---|---|
| getRoot | `/` | | Root | JSON |
| getOpenApi | `/openapi.json` | | the JSON object | JSON |
| getHealth | `/health` | | Health | JSON |
| getMetrics | `/metrics` | | Metrics: `text`, `items` of `name`, `labels`, `value` | `text/plain` |
| listStreams | `/streams` | `place`, `kind` | Streams | JSON |
| getStream | `/streams/{stream}` | | Stream | JSON |
| listStreamFrames | `/streams/{stream}/frames` | `from`, `to`, `limit`, `cursor`, `layers`, `every` | Page of Frame | JSON |
| getFrame | `/streams/{stream}/frames/{g}` (a number, or `latest`, the default) | `layers` | Frame | JSON |
| streamFrames | `/streams/{stream}/live` | `layers`, `max_s` | Frames of one connection | `text/event-stream` |
| getStreamPicture | `/streams/{stream}/picture` | `at` | Picture; its time is the header `X-OM3-Time` | `image/jpeg` |
| listPlaces | `/places` | | Places | JSON |
| getPlace | `/places/{place}` | | Place | JSON |
| getNow | `/places/{place}/now` | `at`, `kind` | Now | JSON |
| getAlignment | `/places/{place}/alignment` | | Alignment | JSON |
| listVisits | `/visits` | `place`, `stream`, `kind`, `type`, `load`, `state`, `zone`, `complete`, `min_s`, `from`, `to`, `order`, `limit`, `cursor` | Page of Visit | JSON |
| getVisit | `/visits/{visit}` | | Visit | JSON |
| getVisitPath | `/visits/{visit}/path` | `step` | Path | JSON |
| getVisitPicture | `/visits/{visit}/picture` | `when` | Picture | `image/jpeg` |
| listEvents | `/events` | `place`, `stream`, `visit`, `kind`, `from`, `to`, `order`, `limit`, `cursor` | Page of Event | JSON |
| getCounts | `/counts` | `place`, `kind`, `zone`, `min_s`, `from`, `to`, `bucket` | Counts | JSON |
| live | `/live` | `place`, `stream`, `kinds`, `since`, `max_s`; header `Last-Event-ID` | messages of one connection, `hello` and `bye` too | `text/event-stream` |
| exportLog | `/export` | `place`, `from`, `to`, `kinds` | the lines | `application/x-ndjson` |

JSON is `application/json`. A list reply is an object with the array `items` (else `decode`). An empty picture is a
`decode` error. The source of a picture is the stream's id, or `{visit} (best view)`, `(as it came)`, `(as it left)` for
`when` `best` (or none), `arrived`, `left`; any other `when` is put in as it is.

Metrics are the lines `name{label="value",...} number` (labels may be missing; `\"`, `\\` and `\n` in a value are
unescaped); every other line is left out.

### 3.4 Errors

One error type: `code`, `message`, `status` (no value without an HTTP reply), `field`, `retry_ms`, `body` (the JSON object
of the error reply), and `is_retryable` (code `transport`, or status 429, 502, 503 or 504). Its text is
`HTTP {status} {code}: {message} (field {field})`, without the parts that are not there.

| Code | From | Meaning |
|---|---|---|
| `invalid_param` | API, SDK | a parameter is missing, unknown, repeated or out of range |
| `not_found` | API, SDK | there is no such stream, place, visit or page |
| `no_data` | API, SDK | nothing is stored for what was asked |
| `method_not_allowed`, `too_many_requests`, `internal`, `not_ready` | API | as they say |
| `forbidden` | API | the unit does not answer this address or token |
| `transport` | SDK | no usable HTTP reply |
| `decode` | SDK | a reply that is not what the API documents |
| `stream_closed` | SDK | a live stream gave up, or a closed client was used |
| `timeout` | SDK | `wait_for` waited in vain |
| `which_place` | SDK | there are several places |

A code the SDK does not know is passed on. An error reply (status 400 and more) with the body
`{"error": {"code": text, ...}}` gives code, `message` (the code when it is missing or empty), `field` and `retry_ms`
(a number from 0 to under 1e12, cut to a whole one). Any other body: the code by status (400 `invalid_param`; 401 and 403
`forbidden`; 404 `not_found`; 405 `method_not_allowed`; 429 `too_many_requests`; 503 `not_ready`; other 5xx `internal`;
else `decode`), and as the message the body without blanks at the ends, its first 200 characters, or `HTTP {status}`.
Without a usable `retry_ms` the header `Retry-After` counts when it is 1 to 6 digits (seconds).

## 4. Live streams

### 4.1 The event-stream parser

The HTML standard's rules: UTF-8 (what is not reads as U+FFFD), a byte order mark at the very start is skipped; lines end
with LF, CR or CRLF, also when a CRLF is cut in two; `field: value` loses one blank after the colon; `data` lines are
joined with LF; a blank line ends an event; an event without `data` lines is dropped; one that is not ended is dropped.
Different from the standard: `id` counts only for the event that carries it (one with a zero byte is ignored), and
`retry` is ignored. The event's name is `message` when it has none. Lines that begin with a colon are counted (`comments`).
A line, or the data of one event, over 64 x 2^20 characters is a `decode` error.

### 4.2 Connecting again

```text
first = true, failed = 0
repeat:
    open the stream (the first time with the retries of 3.2, later once); first = false after it worked
    read events to the end of the body; an event `bye` is the end too (what came in the same piece is still given)
        an event that is not quiet, or a comment line:  failed = 0
    close the connection, whatever ended it (an error of the stream, or of what was done with an event, too)
    an error: first, or not `resume`, or not retryable, or its retry_ms is over 30 000 (3.2)  ->  give it
    not `resume`  ->  done
    max_reconnects is given and failed >= max_reconnects  ->  `stream_closed`,
        `gave up after {failed} reconnects: {the error's text, or: the unit ends every connection at once}`
    wait: the error's retry_ms (else 0) plus a random time between 0 and min(5, 0.25 * 2^failed) seconds; failed += 1
```

Quiet events are the ones every connection has: `hello` and `bye`, for frames `stream` and `bye`. So a unit that closes
every connection at once is asked less and less often, and one that works is asked again at once. No connection is open
while the SDK waits, and no wait is longer than 35 s. Any other stream that ends before its body does (only its first
message was wanted, an error, a line of an export that is refused, a cancellation, also while it is opened) is closed at
once too.

### 4.3 Messages

A message has `kind`, `id`, `time` (only in a recording) and `data`. The kinds:

| Kind | Type | In the log |
|---|---|---|
| `visit` | `VisitMessage`: `change`, `visit` | yes |
| `event` | `EventMessage`: `event` | yes |
| `alignment` | `AlignmentMessage`: `alignment` | yes |
| `stream` | `StreamMessage`: `stream` | yes |
| `now` | `NowMessage`: `now` | no |
| `hello` | `HelloMessage`: `boot`, `newest_id` (data `id`), `unit_time` (data `time`) | no |
| `gap` | `GapMessage`: `missed` | no |
| `bye` | `ByeMessage`: `reason` | no |
| any other | `OtherMessage` | |

`id` is the event's `id` when the kind is in the log and it is 1 to 18 digits. A message whose data does not decode is
skipped with a line in the log of the program; its id does not count.

`live` reads the names, then opens `live` and gives every message but `hello` and `bye`. Where it goes on:

- It keeps `last`, the number of the newest message given (at first `last_id`), and `top`, the highest number the unit
  told, in a `hello` or a message (at first `last_id`). With `last`, requests carry `Last-Event-ID` and no `since`;
  without it, `since`.
- A unit that supports resuming a time-bounded replay can include a nonempty opaque `replay_scope` string in its
  `hello` reply. The client copies this value on automatic reconnect, with `Last-Event-ID` if it already received a
  logged message. If the connection broke immediately after the hello, the scope alone restarts the original window.
  The client omits `since` on scoped retries. Each hello replaces the saved scope, including clearing it on a legacy
  or completed replay. The original window applies to messages that were already in the log at the first connection.
  Later appends are delivered in ID order even when their source timestamps are older.
- `hello` with a number: when it is below `top`, this is another log (the unit was wiped): the visits' versions are
  forgotten, and when the number is also below `last`, `last` becomes the number. When there is no `last` and no `since`,
  `last` becomes the number. Then `top` becomes the number. A `hello` without a number changes nothing.
- A message with `id` at or below `last` is dropped; else `last` becomes its `id`, and so does `top` when it is higher.
- A visit comes again only as a later version: by (`rev`, rank of the state: `closed` 1, `merged` 2, else 0). A visit
  without `rev` always comes. The last 100,000 visits are remembered.

### 4.4 Frames

`streams.frames` gives a stream's frames in the order of their times, none twice, and fills holes from the history.
`every`, when given, is a number of seconds from 0 to 86400, as at the unit (0: every frame); any other (below 0, over a
day, not a number, infinite) is `invalid_param` (field `every`), `every is a number of seconds from 0 to 86400`, before
anything is asked.

1. With `since`: all pages of `listStreamFrames` with `from` = since (and `layers`, `every`).
2. Open `streamFrames`. After every connection, before its frames: if a frame was taken or `since` is known, read the
   pages of `listStreamFrames` again, `from` the time of the newest frame taken (else since).
3. A frame is taken when its time is after the newest one's. A live frame over 60 s older than the newest starts a new
   timeline (the camera's clock was set back) and is taken.
4. With `every`, a frame is given when it is at least `every` seconds (less 1 ms) after the last one given.

An event that is no frame is skipped. `streams.packets` is the same with `layers` = `clean,raw`; it gives `packet` of the
frames that have one.

### 4.5 Follow

One report for every visit as it closes. `wants(visit)`: state `closed`, of the kind, of the place (or the visit names
none), seen by the stream (or the visit names no cameras), and in the zone at some time. Each id is reported once (the last
100,000 are remembered).

With `since`:

1. Open `live` with place, stream and `kinds=visit` (with retries), take its first message, close it. When that is
   `hello`: note its number (`last`) and its boot. When it is another, or the connection ends or breaks before: there is no
   `last`, and step 3 asks for `since`. Then read the names.
2. Read all pages of `listVisits` with place, stream, kind, zone, `state=closed`, `from` = since, `order=asc`; report the
   wanted ones ordered by (end, or start without one; id). `begin` is the first page's `from`.
3. Go on as `live` does (4.3, `kinds=visit`, `last`, `since`). What closes while the history is read comes in both and is
   reported once.

Without `since` only step 3; `begin` is then the first `hello`'s time less 60 s (a visit closes at most that long after it
was last seen).

While it goes on:

- `hello` with another boot than before, or while there are no names (they could not be read): the names are read again.
  When its number is below the highest number seen (of a `hello` or a message; after another log, counted from that
  `hello`), all ids are forgotten: another log tells of other visits under the same ids. (A unit never tells a smaller
  number than it told before, also after a crash, unless its history was wiped.)
- `gap`: the history is read as in step 2, from 600 s before the newest time any visit told of (the last time of a visit,
  7.3; before any visit the time of step 3's first `hello`), but not from before `begin`. Without any such time nothing is
  read.
- An error while the names or the history are read ends the connection like an error of the stream (4.2).

### 4.6 Watch and wait_for

`watch`: the names, then `live` with the place and `kinds=now`; every `now` message's `Now`, narrowed (7.3).

`wait_for(what)`: a function, a kind of message (`visit`, `event`, `alignment`, `stream`, `now`), or a kind of event
(anything else, such as `stopped`). `kinds` is then that kind, or `event`, unless given. After `timeout` seconds: error
`timeout`, `waited {timeout} s for {a message that fits | a visit message | a 'stopped' event}` (the number as short as
possible).

## 5. Times and numbers

### 5.1 Times

A time is a whole number of milliseconds of UTC. `iso(t)` is `2026-12-03T05:31:20.250Z` (four digits of the year).

**Read** (after blanks at both ends are cut): `YYYY-MM-DD`, then `T`, `t` or a blank, then `HH:MM`, maybe `:SS`, maybe with
`.` and 1 to 9 digits, maybe a blank, and maybe `Z`, `z`, or an offset `+HH:MM`, `-HHMM` (hours to 23, minutes to 59).
Digits are ASCII. No zone is UTC. Fractions are rounded to the millisecond by the fourth digit (5 and more up). A date that
does not exist, hour 24, second 60, and a result before year 1 or after year 9999 are no time. A time that the SDK works out
(a start plus a length) stays within those years: at most 9999-12-31T23:59:59.999Z.

**Sent**: text goes out as it is, without blanks at the ends (the unit checks it); a date and time as `iso`; a date as
`YYYY-MM-DD`; a number is UTC epoch seconds, rounded to the millisecond (halves up), and an error (`invalid_param`, the
argument's field) when it is not finite or over 1e11 in size.

**Windows**: `since` and/or `until`, or `last`, or `day`. More than one of the three is `invalid_param`, field `last`.
`last` is a number (1 to 9 digits, maybe `.` and 1 to 3 digits) and `s`, `m`, `h` or `d`, maybe with `-` in front, blanks
at the ends cut: `from` is `-` and that. `day` is a date that exists: it is both `from` and `to`. Errors: `invalid_param`,
field `last` or `day`. Otherwise `from` is since and `to` is until.

**What a parameter means** (the unit does this; `Replay` and the fake unit do it too), with `newest` the newest data of
what is asked and `start` its first (only of a stream):

| Text | Means |
|---|---|
| a date and time | that |
| a date | its first instant; for `to` the next day's |
| `now` | newest |
| `-90s`, `-1.5h` (as `last`) | that long before newest, milliseconds rounded half up |
| `+H:MM:SS`, `+HHHH:MM:SS.fff` (1 to 4 digits, minutes and seconds to 59, 1 to 9 decimals) | that long after start |
| anything else, `+` without a start, and what is before 0001-01-02 or after 9999-12-30 (their first instants) | `invalid_param`, field = the parameter |

`now` and `-...` without any data are `no_data`, field = the parameter. (The unit's own first time is 1000-01-02.)

### 5.2 Numbers

| Name | Rule |
|---|---|
| `fmt(x, d)` | `n = floor(abs(x) * 10^d + 0.5)` in doubles; its digits, at least `d + 1` of them (zeros in front), with a point before the last `d`; a `-` in front when `x < 0` and `n` is not 0 |
| `whole(x)` | `fmt(x, 0)` |
| `percent(x)` | `whole(x * 100)` and ` %` |
| `round3(x)` | `floor(x * 1000 + 0.5) / 1000` |
| `count(n, one, many)` | `{n} {one}` when n is 1, else `{n} {many}` |
| `join_and` | `a`; `a and b`; `a, b and c` |
| `words(code)` | the code with `_` as blanks |
| `duration(s)` | `n = floor(max(0, s) + 0.5)`; then the largest unit that fits and the next one, what is left is cut: `{d} d {h} h` from 86400, `{h} h {min} min` from 3600, `{min} min {s} s` from 60, else `{n} s`. A second part of 0 is left out: `2 min` |
| ranked | by number, largest first; equal numbers by key (Unicode code points) |

## 6. What results say

Every line ends without blanks. `T(t)` is `2026-12-03 05:31:20Z` (milliseconds cut). `C(t, beside)` is `05:34:02Z` when t is
on the same UTC day as `beside`, else `T(t)`. `span(a, b)` is `{T(a)} to {C(b, a)}`. `D(s)` is `duration(s)`.
In templates, `[ ]` is left out when it has nothing to say.

### 6.1 Words

| type | one | several | | type | one | several |
|---|---|---|---|---|---|---|
| `semi_trailer` | semi-trailer | semi-trailers | | `tractor` | tractor | tractors |
| `straight_truck` | straight truck | straight trucks | | `forklift` | forklift | forklifts |
| `pickup` | pickup truck | pickup trucks | | `other_machinery` | machine | machines |
| `car` | car | cars | | `freight_rail_wagon` | rail wagon | rail wagons |
| `utv` | UTV | UTVs | | `locomotive` | locomotive | locomotives |
| `skid_steer` | skid-steer | skid-steers | | `human` | person | people |
| `wheel_loader` | wheel loader | wheel loaders | | any other | `words(type)` | `words(type)` and `s` |

- `noun(type, kind)`: the type's word; without a type (or an empty one) `words(kind)`; without both `object`.
- `kinds(kind)`: `vehicles and people` without a kind; `people` for `person`; else `words(kind)` and `s`.
- `a(word)`: `an {word}` when it begins with a, e, i or o (either case), else `a {word}`.
- `named(id, name)`: `{id} ({name})` when there is a name other than the id, else `{id}`.
- `zone(z)`, `gate(g)`: the name in the place of the visit, event or now; else the id.
- **load words**: no value without a load or a state (or an empty one). `loaded` with a band: `{low}-{high} % full`, or
  `{high} % full` when both are the same (`whole`). `hidden`: `not visible`. Else `words(state)`. A `TrailerLoad` the same.
- **trailer words** (of a load): no value unless its `per_trailer` has two or more, and their load words are not all the
  same or one of them is `hidden`. Then for each, as sent: `{position} trailer {load words, or "not known"}`, joined with
  `; `, such as `front trailer 50-75 % full; rear trailer not visible` (as the unit names each trailer in a load's `text`).
- **cargo words**: no value without a kind (or an empty one), or with `no_cargo_area`. The kinds: `block_trays` block
  trays, `bulk` bulk load, `empty_bed` empty bed, `covered` covered load, `closed_body` closed body, `other_cargo` other
  cargo, else `words(kind)`. Block trays: `block trays, number not known` without a count, else
  `[about ]{count(n, block tray, block trays)}`, with `about` unless `fixed`. Other kinds: `{kind}[, {count}]`.
- **change words**: `loaded_here` loaded here, `unloaded_here` unloaded here, `none` no change, else `words`.
- **alignment words**: `single` one camera, nothing to align; `learning` still learning how they fit together; `aligned`
  aligned; `weak` only roughly aligned; `failed` not aligned; `off` not being aligned; else `words`.
- **doubt words** (the doubt's own `text` when it has one): `first_seen_inside` it was already inside when it was first
  seen; `still_here` it has not left yet; `lost_inside` it was last seen inside, not at an edge of the view;
  `stream_ended` the stream ended while it was there; `type_not_sure` its type is not sure; `load_not_sure` its load
  could not be read; `gap` it was out of sight for over 10 s; `mixed` the observed positions leave the object's identity
  uncertain; `split` it and another one were told as one for a while; `same_spot` another visit was in the same spot
  at the same time: the two may be one; `stitched` two stretches were joined by place and look; `one_camera` only one camera
  saw it where two should; `alignment` a camera that saw it did not fit the others; `merged` two objects turned out to be one;
  `pieces` near the camera it was boxed in pieces, and the pieces were joined to it.
  `camera_id_reused` a camera reused its track ID and the interpreter separated the two vehicle tracks.
  Otherwise use `words(code)`.
- **Notes**: the doubts `one_camera`, `stitched`, `merged`, `pieces` and `camera_id_reused` describe how the visit was
  assembled. A visit can carry these notes and be complete.
  `why` and `notes` of a visit are its doubts in two groups, in their order, without the `still_here` of an open visit.
  `why`: none when `complete`; else the doubts that are no notes; when there are none and the visit is not `open`, all.
  `notes`: the rest, and then the visit's own `notes` (objects like doubts) whose code is not among these doubts.

### 6.2 Visits

```text
semi-trailer weighbridge-V000017, 2026-12-03 05:31:20Z to 05:34:02Z (2 min 42 s), complete
  looks: white cab, silver body, 2 trailers
  load: 50-75 % full when it came, empty when it left (unloaded here, 81 % sure)
  stopped 1 min 58 s on Scale, whole vehicle on it
  on Queue for 7 s, no stop there
  crossed Barrier at 05:33:50Z (left to right)
  seen by 2 cameras: cam-a, cam-b
```

**First line**: `{noun} {id}, {when}, {status}`

- when, with an end and not `open`: `{span(start, end)}[ ({D(duration_s)})]`; else
  `since {T(start)}[ ({D(duration_s)} so far)]`.
- status: `closed` is `complete` or `not complete`; `open` is `still here`; `merged` is `part of {merged_into}`, or
  `part of another visit`; else `words(state)`.

**Further lines**, each with two blanks in front, in this order:

1. `looks: ` and, joined with `, `: `{words(cab)} cab`, `{words(body)} body`, the trailers (`no trailer`, `1 trailer`,
   `2 trailers`), `hi-vis vest` or `no hi-vis vest`, `hard hat` or `no hard hat`, `words(posture)`. Left out without any.
2. `load: ...` (below).
3. `load by trailer: {trailer words of load}`, only when they have a value.
4. `cargo: {cargo words}`.
5. The three longest stops (by `duration_s`, the earlier of equal ones) in the order they were sent:
   `stopped {D(duration_s or 0)}`, or `standing since {C(start, visit start)}` without an end; then, with a zone,
   ` on {zone}` and `, whole vehicle on it` or `, not the whole vehicle on it`. The latter is `whole` of the stay in that
   zone that overlaps the stop the longest (the first of equal ones; one without an end goes on; a touch counts); left out
   when there is none, when `whole` has no value, and for a person.
   More than three: `and {count(n - 3, more stop, more stops)}, {D(their seconds)} in all`.
6. Passes, the stays in a zone that overlap no stop in that zone (a touch is an overlap), the three longest as above:
   `on {zone} for {D(duration_s or 0)}, no stop there`, or `on {zone} since {C(start)}, no stop there` without an end.
   More: `and {count(n - 3, more pass, more passes)}, {D} in all`.
7. The first three crossings: `crossed {gate | a camera's line} at {C(time)}[ ({words(direction)})]`.
   More: `and {count(n - 3, more crossing, more crossings)}`.
8. `seen by {count(n, camera, cameras)}: {streams}` (each stream once, as sent, joined with `, `).
9. `not complete because: {doubt words of why, joined with "; "}`, of an open visit `so far in doubt: ...`; then
   `note: {doubt words of the notes, joined with "; "}`. Each only when there are any; both not for a merged visit.
10. `times are nominal: the clock of {stream} is not verified`, `the clocks of {join_and} are not verified`: the visit's
    streams whose `clock.verified` is false, by the names.

**The load line.** a and b are the load words of `arrived.load` and `left.load`. Nothing when there is neither and no
`load`. Notes begin with the change words when `load_change` has a value.

| Known | `said` | How sure |
|---|---|---|
| a and b | `{a}` when they are the same and the change is `none`; else `{a} when it came, {b} when it left`. Without a change the note is `change not known` | the smaller `sure`, when both have one |
| a | `{a} when it came`, and `, not known when it left` unless the visit is open | that load's |
| b | `not known when it came, {b} when it left` | that load's |
| the load's words | them | the load's |
| none | `not known` | |

The line is `load: {said}`, and the notes with `{percent(sure)} sure` last, joined with `, `, as ` (...)`.

**The row** (`to_dict()` of a `VisitReport`), the same keys in every language:

| Key | Value |
|---|---|
| `id`, `place`, `kind`, `type`, `state`, `duration_s`, `complete`, `load_change`, `trailers` | the visit's |
| `noun` | 6.1 |
| `start`, `end` | `iso`, or null |
| `doubts` | the codes |
| `why`, `notes` | the doubt words of both groups (6.1) |
| `load_came`, `load_left`, `load` | load words of `arrived.load`, `left.load`, `load` |
| `load_sure` | how sure, as above; null without a load line |
| `cargo`, `trays` | cargo words; the count when the kind is `block_trays` |
| `cab`, `body` | the colours |
| `hi_vis`, `hard_hat`, `posture` | of a person |
| `stops` | `start`, `end`, `duration_s`, `zone`, `zone_name`, `whole` (null without a zone) |
| `stopped_s` | `round3` of the sum |
| `passes` | `start`, `end`, `duration_s`, `zone`, `zone_name` |
| `gates` | `gate`, `gate_name`, `time`, `direction` |
| `cameras` | each stream once |
| `clock_verified` | false when one of them is not verified |
| `text` | `describe()` |

### 6.3 Events

`{T(time)} {sentence}`. `who` is the first of `visit`, `object`, `stream`, `place` that is there and not empty, else
`something`. `after` is ` after {D(duration_s)}` when there is one.

| Kind | Sentence |
|---|---|
| `arrived` | `{who} arrived`; with `seen` false `{who} first seen, already inside` |
| `left` | `{who} left{after}`; with `seen` false `{who} lost from view{after}` |
| `moving` | `{who} moved off[ from {zone}]{after}` |
| `stopped` | `{who} stopped[ on {zone}]` |
| `reversing` | `{who} is reversing` |
| `entered`, with a zone | `{who} entered {zone}` |
| `exited`, with a zone | `{who} left {zone}{after}` |
| `crossed`, with a gate or a stream | `{who} crossed {gate}`, or `the line of {stream}`; then `[ ({words(direction)})]` |
| `load`, change `loaded_here` or `unloaded_here` | `{who} was {change words}` |
| `load`, with load words | `{who}: load {load words}[ ({percent(sure)} sure)]` |
| `type`, with a type | `{who} is {a(noun(type))}` |
| `cargo`, with cargo words | `{who} carries {cargo words}` |
| `stream_up`, `stream_down` | `stream {stream or who} started` or `stopped`, then `[ ({reason})]` |
| `aligned`, `alignment_weak` | `{place or who}: cameras {alignment words of state}`; without a state `aligned` or `weak` |
| all else | `{who}: {text}`, or `{who}: {words(kind)}` without a text |

### 6.4 Everything else

**Now**: `{place}: no data yet` without a time. Else `{place}, {T(time)}, {mode}: {what}`. Mode: `from history` when not
`live`; `live, {D(age_s)} old` when `age_s` is over 10; else `live`. What: `{count(vehicles, vehicle, vehicles)}` and
`{count(people, person, people)}` (those that are not 0, joined with `, `), or `nothing there`. Then a line for every
object, two blanks in front, its parts joined with `, `:

1. `{noun} {id}`
2. `moving at {fmt(speed_mps, 1)} m/s` (state `moving`, with a speed that does not read `0.0`);
   `standing for {D(time - since)}` (state `standing`, with `since`); else `words(state)`, but nothing for `unknown` or none
3. `on {join_and(zones)}`
4. the load words, with `load ` in front unless they begin with a digit or are `loaded` or `empty`
5. the cargo words
6. `seen by {join_and(cameras)}`; without cameras `last seen {C(seen, time)}`

Last, when the alignment's state is `learning`, `weak`, `failed` or `off`: `  cameras {alignment words}`.

**Alignment**: `{place}: {alignment words}` when `single`; else
`{place}: [{count(streams, camera, cameras)}, ]{alignment words}[, measured against {reference}]`. Then, unless `single` or
`off`, for every stream whose role is not `reference`: `  {stream}: ` and, joined with `, `:

1. `roughly aligned` for `weak`, `still learning` for `learning`, else `words(state)` (`unknown` without one); then
   ` ({reason})` with a reason, in the words below
2. with `disagreement_m.after`: `typically {fmt(after, 2)} {u} apart[ ({fmt(before, 2)} {u} before)]`, then
   `9 in 10 under {fmt(p90, 2)} {u}`. u is `m` when `units` is `m` or not known, else `units`
3. `clock {offset} s` when `clock_state` is `measured` and there is an offset (`fmt(_, 2)`, with `+` unless it begins with
   `-`); `clock difference not measurable` when it is `not_identifiable`
4. `{count(shared_objects, shared object, shared objects)}[ in {D(shared_s)}]`, the time unless it reads `0 s`; nothing
   for a `learning` stream with 0 (they are counted once a position fits)

Reasons: `no_evidence` nothing seen by it and another camera yet; `few_objects` too few objects seen by it and another
camera so far; `no_fit` no position fits enough of the objects it and another camera saw so far; `one_line` all that two
cameras see goes along one line; `ambiguous` more than one position fits so far; `to_confirm` one position fits, more
objects must confirm it; `not_met` one position fits, but the others do not see what it sees; `disagree` it does not
agree with the others; `not_held` the position learned for it does not hold; else `words`.

**Stream**: `{named}: ` and, joined with `, `: `{words(kind) or stream}[ at {place}]`; the state (`no_signal` no signal,
`replaying` being replayed, else `words`); `{fmt(fps, 1)} pictures a second`; `data {span(start, end)}` when both are
known; `{count(visits, visit, visits)}`; `times are nominal` when `clock.verified` is false.

**Place**: `{named}: ` and, joined with `, `: `{count(n, stream, streams)}[ ({streams, joined with ", "})]`; the alignment
words unless `single` or none; `zone {name}` or `zones {join_and}`; `gate {name}` or `gates {join_and}` (names, else ids).

**Root**: `{named(unit id or "unit", unit name)}, {api or "API"}[ {version}][, model {name}[ {version}]]`; the model's
version only when it is not its name.

**Picture**: `picture of {source}[, {T(time)}], {count(size, byte, bytes)}`. As data: `source`, `time`, `bytes`.

**Saved**: `saved {count(messages, message, messages)} to {path}[ ({kind n, ... ranked})]` with `words(kind)`. As data:
`path`, `messages`, `kinds` (sorted by key).

**Recording**: `recording[ of {named(unit id, unit name)}]: {count(places, place, places)}, {streams}, {messages},
{visits}[, {span}]` in the same way, on one line. As data: `unit_id`, `unit_name`, `places`, `streams`, `messages`,
`visits`, `start`, `end`. Visits leave the merged ones out; the span is of all data (7.3).

**Messages** (one line each):

| Kind | Text |
|---|---|
| `visit` | `visit {words(change, else the visit's state)}: {first line of the visit}` |
| `event` | the event |
| `alignment` | `alignment: {first line of the alignment}` |
| `stream` | `stream: {the stream}` |
| `now` | `now: {first line of the now}` |
| `hello` | `connected[ at {T(unit_time)}]` |
| `gap` | `{count(missed, message, messages)} missed`, or `messages missed` |
| `bye` | `connection ended by the unit[ ({words(reason)})]` |
| other | `words(kind)` |

### 6.5 Summary

Of a list of reports, in their order; merged visits do not count ("kept" below).

| Field | Value |
|---|---|
| `visits`, `vehicles`, `people`, `open`, `closed` | how many kept, by kind and by state |
| `complete`, `not_complete` | of the closed ones |
| `first`, `last` | the earliest start; the latest end (the start of one without an end) |
| `types` | kept vehicles by type, `unknown` without one |
| `loads` | kept visits that have a load, or are a vehicle of type `semi_trailer`, `straight_truck` or `freight_rail_wagon`, by the load's state, `unknown` without one |
| `load_changes` | the closed ones of these, by change: `loaded_here`, `unloaded_here`, `none`, else `unknown` |
| `mean_s`, `longest_s`, `longest_id` | of closed ones with a duration: `round3(sum / n)`; the longest, the first of equal ones |
| `stops`, `stopped_s` | of kept ones; `round3` of the sum, in order |
| `stop_zones` | stops in a zone, by the zone's name |
| `cameras`, `places` | kept visits by stream (each once a visit), by place |
| `doubts` | closed visits that are not complete, by the codes of `why` (each once a visit) |

Text, line by line (`no visits` when there are none):

```text
{count(visits, visit, visits)} ({join_and of the vehicles and people that are not 0} | kind not known)[, {span(first, last)}]
{closed} finished ({complete} complete, {not_complete} not complete)[, {open} still here]
types: {type list}
loads: {load list of loads}                                                          (6.6)
load changes: {n} loaded here, {n} unloaded here, {n} no change, {n} not known       (in this order, those not 0)
stay: {D(mean_s)} on average, {D(longest_s)} at most ({longest_id})
stops: {stops}, {D(stopped_s)} in all[ ({n} on {zone}, ... ranked)]
cameras: {stream} {n}, ...                                                           (ranked)
places: {place} {n}, ...                                                             (ranked)
not complete: {n} because {doubt words of the code}; ...                             (ranked)
```

A line without anything to say is left out. **Type list**: ranked, those over 0, `{n} {one or several}`; last
`{n} not known`, the sum of the keys that mean so (an empty key, `null`, `none`, `None`, `unknown`) when it is over 0.

### 6.6 Counts

```text
{place | all places}, {kinds(kind)}[, {span(start, end)}]: {arrived} came, {left} left[, stay {D(mean_s)} on average,
{D(longest_s)} at most]
  types: {type list of by_type}
  loads: {load list of by_load}
  {span(start, end)}: {arrived} came, {left} left
```

Of the stay each half only when known, joined with `, `. The load list is like the type list, with `{n} {words(state)}`
(`hidden` is `not visible`). The last line comes for every bucket in which something came or left, when there is more than
one bucket and its times are known.

## 7. Recordings

### 7.1 The format `om3-record-1`

UTF-8 lines (NDJSON), plain or gzip. The first is a header, every other one a message.

```text
{"schema":"om3-record-1","unit":{"id":...,"name":...},"boot":...,"time":...,"place":...,"from":...,"to":...,"kinds":[...],
 "places":[Place],"streams":[Stream],"alignments":[Alignment],"recorded_from":"in words","notes":...}
{"id":5,"time":"2026-12-03T05:34:32.050Z","kind":"visit","data":{"change":"closed","visit":{...}}}
```

Only `schema` is needed. The unit's own `/export` has no `places`, `streams` and `alignments`; `save` adds them. `id` is the
log's number (null for a `now`, and for what was not in the log), `time` when the unit logged it.

### 7.2 Reading

- A path, or an address: a text that begins with `http://` or `https://`, in any case (redirects are followed, 5 s to
  connect, 30 s of silence). An address is checked before anything is asked. When what follows `://`, up to the first
  `/`, `?` or `#`, holds a `@`, it is `invalid_param` (field `url`), `no user or password in a recording's address`.
  Else that part is a host (ASCII letters, digits, `-`, `.`, `_` and `~`, or an IPv6 address in brackets: hex digits,
  `:` and `.`), maybe with `:` and a port (no digits, or 1 to 5 digits up to 65535), and the address holds no blank, no
  control character and no `\`; any other address is `invalid_param` (field `url`), `not an address: 'the address'`
  (as messages show it, 3.2). A redirect is followed only to an address that passes the same checks; another one is a
  `transport` error, and it is not asked. Of a reply with status 400 or more at most the first 2^20 bytes of the body
  are read (3.4 says what they give). The vectors `inputs.json` `recording_addresses` say what is refused and what is
  read. Messages call the file by its path, or by its address without secrets (3.2), and so does what a recording
  shows of itself when it is printed. Reading stops when it is cancelled, from a file, bytes or lines too; the error is
  then the cancellation's.
- gzip is told by its first two bytes; several members are one stream. After a member, the next must begin as gzip does
  (the bytes `1f 8b 08`, no flags that gzip does not know), as far as the bytes go. Data that breaks off inside a member
  (its head too) is a `decode` error, `<file>: the gzip data ends early (the file is cut off)`; anything else wrong with the
  gzip data is `<file>: bad gzip data`.
- Lines end with LF or CRLF; blanks and byte order marks at both ends go; blank lines do not count. Bytes that are no
  UTF-8 read as U+FFFD.
- The first line, when it is an object with `schema`: the header. Another schema is a `decode` error,
  `<file>: not an om3-record-1 recording (its schema is X)`: X is a text as JSON writes it (only `"`, `\` and the control
  characters escaped), `null`, `true` or `false`, else `a number`, `an array` or `an object`.
- A line that is no message is counted (`skipped`) and left out: no JSON object, no text `kind`, or data that its kind does
  not decode. A second header is such a line.
- Nothing at all (no header and no message) is a `decode` error.

### 7.3 Replay

Holds in memory what the messages say, and answers as the unit would, with one difference: a file knows when each camera
first and last saw a visit, not when it lost sight of it in between. So narrowed to one camera, a file can list a visit
at a moment when the unit says that camera did not see it.

- **Visits**: of every id the version with the highest (`rev` or 0, rank of the state: `closed` 1, `merged` 2, else 0);
  equal ones: the later message. Sorted by (start, id). A filter takes: `place` equal; `stream` one of the cameras; `kind`
  equal; `type` equal (`none`: without one, or with an empty one); `load` the state of the visit's load (`none`: it has a
  load without a state, or no load and is a vehicle of type `semi_trailer`, `straight_truck` or `freight_rail_wagon`);
  `state` equal, without it all but `merged`; `zone` one of the visit's `zones`; `complete` equal; `min_s` at most
  `duration_s` (0 without one); `from`: no end, or the end at or after; `to`: the start at or before, but before when `to`
  is midnight UTC. An `open` visit passes `from` only when its place is known of at or after it: up to the newest of all
  data when a stream of the place is a `camera`, else up to the newest data of the place (below). A `state` other than
  `open`, `closed` or `merged`, and a `min_s` that is not a number from 0 to 1e8, are `invalid_param` as at the unit (after
  the place and the stream, before the times); a zone that is not there is not checked: the list is empty.
- **follow**: every visit as it was when it first was `closed`, ordered by (end or start, id), filtered as above; with
  `since` those whose last time (below) is at or after it.
- **Events**: filtered by `place`, `stream`, `visit`, `kind`, `from` at or after, `to` as for visits. Sorted by (time, id;
  none is empty text).
- **limit**: the newest so many.
- **The last time** of a visit: its end, else its start plus `duration_s` (milliseconds, halves up).
- **Data of a place or a stream** (for times, 5.1): from the earliest to the latest of: start and last time of its visits
  (not merged), the times of its events and, unless of a stream, of its `now` messages. None is `no_data`.
- **A saved stretch** (the header has a `from` or a `to`; not in the fake unit): the `from` and `to` of the header's place
  or stream (without one of all places) count as times of its data too; then what is before the header's `from` or after
  its `to` is cut off. Nothing left is `no_data`.
- **Places**: the header's; then those only visits, alignments and `now` messages name, in this order of kinds, each as
  first met: name = id, its streams, not live. **Streams**: the header's, replaced by later `stream` messages in their
  place; new ones of `stream` messages; then those only visits name: kind `recording`, state `stored`, name = id, the
  visit's place. An id that is not there is `not_found` (field `place`, `stream` or `visit`); in a filter of a list it is
  `invalid_param` (2.2).
- **Saved without some kinds** (the header's `kinds` leave out `visit` or `event`, and the file holds no such message): a
  call that needs them (`visits`, `follow`, `summary`, `now`, `at` and `counts` need visits; `events` needs events) is
  `no_data`, `the recording holds no visits: it was saved without them` (or `events`). This comes after the place and
  the stream are checked and the times given are read, and before the data's own first and last times stand in for a
  `from` or a `to` that is not given; of `counts` also before its buckets and `min_s` are checked.
- **A place that only has recordings** (the recording names streams of the place, and none of them is a camera): its
  history ends with its data, as a unit's does when its recordings are over. "Now" there is the newest data, rounded down
  to the unit's step of 0.2 s (whole multiples of 200 ms since 1970).
- **at(place, t)**: t must be from the place's first data to 5 s after its newest (at a place that only has recordings:
  to its newest), but not after the header's `to` (of a saved stretch), else `no_data`. At a place that only has
  recordings, a t after the newest step is told as of that step: what follows is worked out for the step, and only `time`
  is t. The last `now` message at
  or before t and at most 5 s old, if any (of equal times the first): its objects and alignment. Else an object for every
  visit there (start at or before t, no end or the end at or after t, not merged), sorted by id, with: `id` and `visit` the
  visit's id; `kind`, `type`, `label`, `type_sure`, `description`, `load`, `cargo` the visit's; `state` `standing` and
  `since` the start of the first stop that holds t, else `unknown` and none; `cameras` those whose view holds t; `tracks`
  their last track; `seen` t when there are any, else the latest end at or before t of its cameras, else its start; `zones`
  those it is in, each once; no position, boxes, size, speed. "Holds t": begins at or before t, and no end or the end at or
  after t. The alignment is the one at t (below), or none. Then `time` = t, `live` false, no `age_s`. `now` is `at` the
  newest data; at a place that only has recordings, it is the picture of the newest step (`time` is the step).
- **narrowed** (kind, stream): only the objects of the kind that the stream sees (it is in `cameras` or `tracks`), counted
  again. Without both: as it is.
- **Alignment**: the last of the header's and then the messages' of the place. Without any, the brief one of the header's
  place when it has a state; else `no_data`. **At a time** it is the last of them that is not newer (by `updated`, else the
  line's time; one without either counts for all times), and never the brief one: that is how it was when the recording
  was made.
- **watch**: the `now` messages of the place, narrowed, in order.

### 7.4 Counts

`count(visits, from, to, bucket)`, `bucket` `hour` or `day`, else `invalid_param` (field `bucket`); without it `hour`, or
`day` when there would be over 1000 hours:

- `lo` = from, `hi` = the later of from and to, in milliseconds. `last` = `hi - 1` when `hi` is at the edge of a bucket
  (a whole hour or day of UTC) and after `lo`, else `hi`.
- The buckets are those from `lo`'s to `last`'s, the first beginning at `lo`, the last ending at `hi`. Over 1000 are
  `invalid_param` (field `bucket`): `more than 1000 buckets: ask for a shorter time`, and ` or bucket=day` unless it is.
- A visit that is not merged **came** when `lo <= start <= last`, and **left** when it is closed and `lo <= end <= last`.
- `by_type`: those that came by type, `none` without one. `by_load`: those that came and have a load, or are a vehicle of
  type `semi_trailer`, `straight_truck` or `freight_rail_wagon`, by the load's state, `none` without one. Keys sorted.
- `longest_s`, `mean_s`: of those that left, in whole milliseconds (halves up); null without any.

`Replay` takes the visits of the place, the kind, the stream, the zone and at least `min_s` long (`min_s` checked as for
visits, after the times and the buckets). Without from it is the
first time of the place's or the stream's data, or `to` when that is earlier; without to the newest, or `from` when that is
later.

### 7.5 Writing

`save`: the lines of `exportLog` (place, from, to, kinds: by default `visit,event,alignment,stream`), read as a file's
(7.2): LF or CRLF, blanks and byte order marks at both ends go, blank lines do not count, bytes that are no UTF-8 read as
U+FFFD. A line over 64 x 2^20 bytes is a `decode` error, `exportLog: a line is longer than 67108864 bytes`. The first
line, when it is an object with `schema`, is the header: another schema than `om3-record-1` is a `decode` error,
`exportLog: not an om3-record-1 recording (its schema is X)` (X as in 7.2). After its header was read, `listPlaces`,
`listStreams` and `getAlignment` of every place kept (only the place asked for; an error leaves that alignment out) are
added to it as `places`, `streams`, `alignments`. An export without a header, or without any line, gets
`{"schema":"om3-record-1", ...}` in front. A line that is no JSON object is a `decode` error. Later lines go into the
file as the JSON objects they are, also one with `schema`.

Then come, as lines with `id` null, what the unit has of that time and the export has not (days imported from earlier
analysis are in the unit's history but not in its log), and what has changed since (a visit that went on after that time):

The `from` and `to` of these lists are those of the export's header, as the unit worked them out (a relative time such
as `-1h` or `now`, sent again, would mean a later time); without a header, or without a time there, those given. Each
page is written before the next one is asked for.

1. When `visit` is among the kinds: all pages of `listVisits` (place, from, to, `order=asc`), then the same with
   `state=merged`. A visit is written when the export has no version of it (a line that decodes, 7.2), or only older ones:
   (`rev` or 0, rank of the state, 7.3) of the listed one is higher than the highest in the export. `time` is the visit's
   last time; `change` is its state, or for an open one `updated` when the export has a version of it, else `opened`.
2. In the same case `getVisit` for every visit whose highest version in the export has the rank 0 (neither closed nor
   merged) and that was in none of these lists, as it turned out to have ended before that time: in the order of their
   first lines, and written in the same way. `not_found` leaves it as it is.
3. When `event` is among the kinds: all pages of `listEvents` (place, from, to). An event is written when the export has
   none with its id. An event without an id (none, or an empty text) is written when the export has no event without an
   id with its time (to the millisecond), kind, place, stream and visit; an id is never taken for such a time, kind,
   place, stream and visit. `time` is the event's.

`record`: a header from `getRoot` (`unit`, `boot`, `time`), the place, the kinds, and what there is as above, with
`recorded_from` = `recorded from the live stream by {user agent}`; then every message of `live` (kinds by default
`visit,event,alignment,stream,now`) as it comes, with `time`: a visit's last time, an event's time, an alignment's
`updated`, a stream's `state_since`, a now's `time`, else null. It ends after `seconds`, after so many `messages` (0: none), or
when it is cancelled; what is written stays readable.

A file whose name ends in `.gz` is gzip. `save` writes `{path}.part` and renames it when it is whole; after an error
nothing is left. Only one save at a time writes `{path}.part`: when that file is there already (another save to the same
path is running, or one was killed), `save` fails at once and leaves the file alone. `record` writes to the file itself
and hands on every line at once. What was written (`Saved`) counts the lines that are no header (`schema`
`om3-record-1`), by their `kind`: a kind that is no text counts as `None`.

## 8. The fake unit

Every SDK has an in-process fake for tests, in its test helpers: `FakeUnit(recording, stored, frames, stored_frames,
paths, chunk)`, `make_visit` (a person's type is `human` when none is given), `make_event`. It answers all 22 operations
from a recording (7.3), checks parameters as
the unit does, needs no network, and takes no time (waits are only noted). Without a recording it has the place
`weighbridge`, the streams `cam-a` and `cam-b`, the zone `scale` (Scale) and the gate `barrier` (Barrier). `getNow` without
`at` is the newest moment; with the place's alignment when that moment has none; live, and 0.5 s old, when a stream of the
place is `live`. What a test can make it do:

| Call | Does |
|---|---|
| `advance()`, `publish(kind, data)`, `close_visit(visit)`, `add_visit(visit)`, `add_frame(stream, frame)` | lets something happen |
| `fail(operation, status, code, retry_ms, times)`, `reply(operation, response)`, `disconnect(operation, times)` | what the next requests get |
| `break_after(events, operation, times)`, `bye_after(events, operation, reason, times)`, `inject(text, after, operation)` | what happens to the next streams |
| `forget(messages)`, `restart(wiped)` | loses old messages of the log; starts anew |
| `requests`, `time.slept`, `open_streams`, `on_idle` | what came, what was waited, what is open, what is called when a stream has nothing left |

A live stream of the fake never ends by itself: with nothing left, and nothing new from `on_idle`, reading raises
`FakeExhausted`. `stored` messages of the recording are there from the start; the others come live, one by one.

It checks parameters in the unit's order: `listVisits` place, stream, `kind`, `type`, `load`, `state`, `zone`,
`complete`, `min_s`, `order`, `limit`, then the times; `listEvents` place, stream, `visit`, `kind`, `order`, `limit`,
then the times; `getCounts` place, `kind`, `bucket`, the times, no data (`no_data`), the number of buckets, `zone`,
`min_s`. Seconds (`min_s`, `every`, `step`) are 1 to 9 digits, maybe with a point and 1 to 20 more. A page's `from` and
`to` are those given, else the data's; when all the data lies beyond the one given, both are that one (and the page is
empty). A path that `step` thins keeps a point that is at least `step` seconds (rounded to whole milliseconds) after
the last one kept, the first point, and the last point always. The vectors `inputs.json` `fake` say what it answers.

## 9. Golden tests

The hub's `fixtures/` is copied into every SDK (`tools/sync.sh`); every file is listed in `MANIFEST.json` with its size and
sha256, and every SDK tests that its copy is the one listed. Text files are compared byte for byte. JSON files are
compared as JSON (numbers by value, the order of keys does not matter).

### 9.1 Recordings

For every file in `recordings/` (its name without `.ndjson` and `.gz`), `golden/{name}/` holds what `Replay` gives:

| File | What |
|---|---|
| `yard.txt` | the recording, its places, its streams (`describe()`), and `skipped lines: {n}` |
| `messages.txt` | every message, a line each |
| `versions.txt` | the report of every `visit` message |
| `reports.txt`, `reports.json` | `visits(kind="all")`: `describe()`, `to_dict()` |
| `follow.txt` | every report of `follow(kind="all")`; `no visits` without any |
| `events.txt` | `events()` |
| `now.txt` | for every place, `at` 11 moments: `first + (newest - first) * i // 10` in milliseconds, i from 0 to 10, or `{place}: {error code}`; then every `now` message's `Now`. `no places` without any |
| `counts.txt`, `counts.json` | for all places (null) and then every place; kind `vehicle`, `person`, `all`; bucket `hour`, `day`: `describe()` or `{place}, {kind}, {bucket}: {error code}`; as data without the empty buckets, and `bucket_count`, how many there are |
| `alignment.txt` | every place's `alignment()`, or `{place}: {error code}`; then every `alignment` message's. `no places` without any |
| `summary.txt`, `summary.json` | for `vehicle`, `person`, `all`: the kind, then the summary of `visits(kind)` |

Every text ends with a line end. In `counts.txt` the place of an error is `all places` when it is all.

### 9.2 Replies

`api/INDEX.json` lists requests (operation, path, query, headers) and replies (status, headers, file). `golden/api.json`
says what an SDK reads in each:

- `{"describe": ...}` of the model; `{"items": [...]}` of a list, with `next`, `from`, `to` of a page
- a frame: `frame` (g), `run`, `time`, `objects` (ids), `packet` (whether there is one); a path: `visit`, `units`, `points`
  as `[time, x, y, cameras, mode]`; a picture: `describe`, `to_dict`; health: `status`, `boot`, `uptime_s`; metrics:
  `[name, labels, value]` (null for what is not finite); the API's document: `operations`, how many paths; an export:
  `lines`
- a live stream: `events` (of `live` the id and text of every message, null for one that is skipped; of frames the frame,
  or the event's name) and `comments`
- `{"error": {code, status, field, retry_ms, retryable}}`

### 9.3 Vectors

| File | What |
|---|---|
| `numbers.json` | `fmt` `[x, d, text]`, `percent`, `duration`, `count`; `json`: JSON lines and what reading them gives; `made`: visits the fake unit makes |
| `words.json` | load, cargo, noun, plural, kind words, `join_and`, ranked |
| `times.json` | `parse`, `day_time`, `clock`, `span`, `window`, `param`, `resolve`, `resolve_without_data` |
| `sse.json` | pieces, the events `[name, data, id]` and the number of comments; also with the text cut into pieces of 1, 2, 3 and 5 bytes |
| `describe.json` | `[model, JSON, text]` |
| `recordings.json` | what reading every file of `damaged/` and `recordings/` gives: of an error its code and its text (`{path}` stands for the file's path); of `huge-numbers` the first messages as JSON (`raw`), compared as values |
| `flows.json` | 9.4 |
| `replay.json` | 9.5 |
| `inputs.json` | what is checked or cut before anything is sent: `secrets`, `[address, what a message shows of it]`, and `scrub`, `[a library's words, as a message repeats them]` (3.2); `recording_addresses`: a `source` and the error's `code`, `field` and `message`, or `read` when it is asked for and read (7.2); `headers`: `token` and `headers` (null: not given) and what a request carries (`sent`, by the name in lower case; null: no such header), or the error of making the client (3.2); `fake`: a request to the fake unit, after `/api/v3`, on a file of `recordings/` (null: none) and what it answers: `status`, then `code` and `field`, or how many `points` or `items` and the page's `from` and `to` (8) |

### 9.4 Flows

A flow is a script: a `call` with `args` and maybe `client` options, the `exchanges` it makes, and what is expected. Every
SDK plays it against a transport that answers from the script, with waits that are only noted and random waits that are
always the longest allowed.

- `request`: `path` (decoded), `query`, and `last_event_id`. `reply`: `status` and `json` (and `headers`); or `chunks` of
  text, then `end` `close` or `break` (the connection breaks); or `error` `connect` (no connection).
- A request after the last exchange ends the run (`end` is `script`).
- `expect`: `items` (the first line of `describe()`; a frame as `frame {g} {time}` with the time as sent; of `save` and
  `record` the file's lines as JSON, `recorded_from` cut before ` by `, then the text of `Saved` with `PATH` for the path),
  `waits` in seconds, `requests` (how many), `end` (`done`, `script`, or `{"code": ...}`), and `wrong`, which is empty.
- `frames` and `live` are the advanced client's; the rest are simple mode's. A `follow` without `kind` follows vehicles.
- `expect` is what the Python SDK gives, except in a flow that brings its own: there this spec decided it by hand.

### 9.5 Replays

A call on a recording: `recording`, maybe `place` or `stream` (narrowed to it), `call`, `args`, and `expect`: ids of
`visits`, `follow`, `places`, `streams`; the lines of `describe()` of all else (`summary` too); or
`{"error": code, "text": text}` (what the error says, 3.4). A `Yard` on a fake unit with the same recording gives the same
(of an error the code), except for `follow` and where `unit` is false. A `recording` of `../replay/` is a file of
`fixtures/replay/`: files that have no golden files (saved without some kinds of message, a place that is lost). As in
9.4, a case may bring its own `expect`.

### 9.6 Comparing the languages

Every SDK has a small program for this, not part of its package (Python's is `tools/parity.py`). `describe {recording}`
prints every text file of 9.1, in the order of that table: a line `== {file}` (such as `== yard.txt`), then the file. A
recording that cannot be read gives the line `error {code}` and the exit code 1. UTF-8, lines end with LF. (A place with
an empty id is the one difference: in Go it cannot be asked for, 2.2.) `tools/compare.sh` runs the four programs in their
test images and says where they differ; a program that fails (an exit code other than 0, or 1 with more than the line
`error {code}`) is a difference too. What they said is kept by the recording's place in the list.

### 9.7 Adding a recording

`python3 tools/fixtures/add_recording.py file --name name --rename old=new` checks a recording, gives it public names,
puts it into `recordings/`, makes its goldens and the manifest. Then `tools/sync.sh`, and every SDK must pass. It refuses
(exit code 1, and `fixtures/` stays as it was) a file that cannot be read, one whose first line is no `om3-record-1`
header (also when it is no JSON), and one with no line at all; it makes the goldens aside and puts nothing into
`fixtures/` before they are made.
`tools/fixtures/make_synthetic.py` makes the synthetic recordings, replies and vectors anew; with `--check` it compares.

## 10. Tests and releases

Each SDK has `make test`: a Docker image pinned by digest, everything it needs fetched while the image is built, and the
tests run with `docker run --network none`: format, lint, types, unit and golden tests with 100 % of the lines covered,
and every code block of the README and the tutorials run against the fake unit. The public files hold no addresses, no
account and no home folder (`tools/neutral.py`; customers' names it finds when it is given a list of them).
