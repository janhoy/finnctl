"""
Decoder for React Router's "turbo-stream" wire format.

finn.no's realestate pages are React Router apps. Every page route also answers
at ``<path>.data`` (e.g. ``/realestate/homes/ad.html.data?finnkode=…``) with the
route loaders' data, encoded as turbo-stream: a flat JSON array where values
reference each other by index, so shared values are stored once.

Encoding rules (turbo-stream v2):

* Line 1 is a JSON array. The decoded value is the one at index 0.
* A non-negative int in a reference position is an index into that array.
* Negative ints are constants: -5 = null, -7 = undefined, -1 = hole,
  -2 = NaN, -3 = -Infinity, -4 = -0, -6 = Infinity.
* An object is ``{"_<key index>": <value index>, …}``; keys are strings stored
  in the array.
* A list whose first item is a string is a typed value: ``["D", ms]`` Date,
  ``["P", id]`` promise, ``["S", …]`` Set, ``["M", k, v, …]`` Map, and so on.
  Other lists are lists of references.
* Later lines (``P<id>:…``) resolve deferred promises. finn.no's loaders
  return the data we need eagerly, so promises decode to ``None``.

Only what finn.no actually sends needs to work, so this is deliberately small.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

_CONSTANTS: dict[int, Any] = {
    -1: None,             # hole
    -2: float("nan"),
    -3: float("-inf"),
    -4: -0.0,
    -5: None,             # null
    -6: float("inf"),
    -7: None,             # undefined
}


class TurboStreamError(ValueError):
    """The payload is not a decodable turbo-stream."""


def decode(text: str) -> Any:
    """Decode a turbo-stream payload and return the root value."""
    first_line = text.split("\n", 1)[0].strip()
    try:
        values = json.loads(first_line)
    except json.JSONDecodeError as e:
        raise TurboStreamError(f"not a turbo-stream payload: {e}") from e
    if not isinstance(values, list) or not values:
        raise TurboStreamError("not a turbo-stream payload: expected a non-empty JSON array")
    return _Decoder(values).value(0)


class _Decoder:
    def __init__(self, values: list) -> None:
        self._values = values
        self._cache: dict[int, Any] = {}

    def value(self, ref: Any) -> Any:
        if not isinstance(ref, int) or isinstance(ref, bool):
            raise TurboStreamError(f"invalid reference {ref!r}")
        if ref < 0:
            return _CONSTANTS.get(ref)
        if ref in self._cache:
            return self._cache[ref]
        try:
            raw = self._values[ref]
        except IndexError:
            raise TurboStreamError(f"reference {ref} out of range") from None

        if isinstance(raw, dict):
            obj: dict[str, Any] = {}
            self._cache[ref] = obj  # before recursing: values may be cyclic
            for key, val_ref in raw.items():
                obj[self._key(key)] = self.value(val_ref)
            return obj

        if isinstance(raw, list):
            if raw and isinstance(raw[0], str):
                result = self._typed(raw)
                self._cache[ref] = result
                return result
            items: list[Any] = []
            self._cache[ref] = items
            items.extend(self.value(r) for r in raw)
            return items

        # Primitive (str, number, bool, null) stored inline.
        self._cache[ref] = raw
        return raw

    def _key(self, key: str) -> str:
        if key.startswith("_") and key[1:].isdigit():
            k = self.value(int(key[1:]))
            return k if isinstance(k, str) else str(k)
        return key

    def _typed(self, raw: list) -> Any:
        tag = raw[0]
        if tag == "D":    # Date (epoch milliseconds)
            return datetime.fromtimestamp(raw[1] / 1000, tz=UTC).isoformat()
        if tag == "S":    # Set
            return [self.value(r) for r in raw[1:]]
        if tag == "M":    # Map
            it = iter(raw[1:])
            return {str(self.value(k)): self.value(v) for k, v in zip(it, it, strict=False)}
        if tag in ("U", "Y", "B"):   # URL, Symbol, BigInt
            return raw[1]
        if tag == "R":    # RegExp
            return raw[1]
        if tag == "E":    # Error
            return {"error": raw[1] if len(raw) > 1 else None}
        if tag == "Z":    # previously resolved promise value
            return self.value(raw[1])
        if tag == "N":    # null-prototype object
            return self.value(raw[1]) if len(raw) > 1 else {}
        # "P" (deferred promise) and plugin types: not needed for finn.no data.
        return None
