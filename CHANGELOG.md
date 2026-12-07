# Changelog

## 0.1.0 - 2026-12-07

The first version: simple mode (`Yard`, `Replay`), advanced mode (`OutdoorsClient`), and a fake unit for tests.

- Each trailer's load: `Load.per_trailer` is a tuple of `TrailerLoad` (`position` `front` or `rear`, `state`, `band`,
  `text`), front first, when the unit tells it of a rig of two; empty when it does not (a row without a position is left
  out). A visit's `describe()` then adds a line `load by trailer: front trailer 50-75 % full; rear trailer not visible`
  when the trailers are not loaded alike or one of them cannot be seen (`text.trailer_words`).
- The doubt `pieces` (near the camera it was boxed in pieces, and the pieces were joined to it) is a note, as
  `one_camera`, `stitched` and `merged` are: a visit with it can be complete, and `describe()` lists it under `note:`.
- The notebook's maps (`notebooks/`) draw each vehicle in the unit's own shape (its size, else its type's; an octagon as
  wide as it is when its heading is not known), and never two on one spot, as the unit checks its answers: of two whose
  shapes overlap by more than a quarter of the smaller one, or cross more than 0.75 m deep (two long vehicles that cross
  in a '+' or a 'V' share little of their area), the one not seen at that moment is left out, or moved out of the
  other's way by 0.4 m at most. A place whose coordinates are not metres is drawn as the unit tells it.
  What four rounds of moving still leave on one spot is left out (the less seen or sure one), and a place that has no
  data yet is drawn with `no data yet` in its titles.
- Secrets: a message shows of an address only what lies between the last `@` and the first `?` or `#` after `://`, and
  nothing after `://` when that `@` comes after them. An error keeps the HTTP library's error as its cause only when
  that names no secret (also further down). `Replay.source` shows an address without its secrets.
- Headers: blanks and tabs at the ends of a token or a header's value are not sent; a token of blanks sends no
  `Authorization` (the caller's own stays). A header's name that is no token of RFC 9110 is `invalid_param` (field
  `headers`) when the client is made.
- Recording addresses: `http://` and `https://` in any case; an address with a user or a password, a blank, a control
  character, a `\`, a host that is not plain ASCII (or an IPv6 address in brackets) or a port over 65535 is
  `invalid_param` before anything is asked. A redirect is followed only to an address that passes the same check, else
  `transport`. Of an error reply at most 1 MiB of the body is read; a reply that cannot be unpacked is `decode`.
- Streams: when the unit asks to wait over 30 s before a stream is opened again, the error is given at once; the
  connection is closed before any wait. `Streams.frames(every=...)` is a number of seconds from 0 to 86400 (of any type:
  numpy's, `Decimal` and `Fraction` too), else `invalid_param` before anything is asked. A request that is cancelled or
  interrupted while its reply is read gives its connection back at once, and so does `save` when a line cannot be
  written.
- Exports (`save`, `OutdoorsClient.export`, `Api.export_log`): the unit's export is read as a file is (CRLF, byte order
  marks and blank lines too), and a line of over 64 MiB is `decode`. `save` refuses an export of another schema
  (`decode`, with no file left); `Saved.kinds` counts a kind that is no text as `None`. Events without an id (or with an
  empty one) are told apart by their time, kind, place, stream and visit.
- Arguments: `limit=True` is `invalid_param`. A float of another class (numpy's `float64`) is sent as the number it is,
  not as `np.float64(2.5)`. A `Replay`'s `min_s` is read as the unit reads what a yard sends (`"10"` is 10 s; anything
  else that is no number of seconds is `invalid_param`), and `counts` looks at its buckets first. On a recording saved
  without visits, `counts` says so (`no_data`, `it was saved without them`).
- `OutdoorsError.from_reply` reads `Retry-After` in any case, and JSON texts handed to the SDK read half of a surrogate
  pair as U+FFFD.
- The fake unit answers as the unit does: seconds with up to 20 decimals, a page's `from` and `to` where all the data
  lies beyond the one given, a thinned path's last point, and the order in which parameters are checked.
