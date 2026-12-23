"""The form in which Fuseki stores typed literals.

The database of Fuseki, Jena TDB2, stores the value of numbers, booleans and dates and
not their text: ``"1.50"^^xsd:decimal`` comes back as ``"1.5"``. :func:`canonical`
returns the same text, so a triple reads back as it was added and the history shows what
Fuseki stores. A text that is not valid for its datatype, e.g. ``"abc"^^xsd:integer``,
stays as it is, in Fuseki too.

TDB2 keeps the text of a value that needs too many digits. :func:`canonical` shortens it
all the same, and Fuseki does not change it again. It rejects the few valid values that
TDB2 would change into others, e.g. an ``xsd:integer`` that needs more than 64 bits.

See ``docs/decisions/0001-triple-and-changeset-model.md`` for the reasoning.
"""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Callable
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_UP, Context, Decimal
from functools import lru_cache

from rdflib import XSD

__all__ = ["canonical"]

_SPACE = " \t\r\n"
# No "0*[0-9]+" for the leading zeros: that is slow for a long text that is not valid.
_INTEGER = re.compile(r"([+-]?)([0-9]+)")
_DECIMAL = re.compile(r"([+-]?)(?=\.?[0-9])([0-9]*)(?:\.([0-9]*))?")
_FLOAT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DATE = re.compile(
    r"(-?[0-9]{4,}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}:[0-9]{2})?)"
    r"(?:\.([0-9]+))?(Z|[+-][0-9]{2}:[0-9]{2})?"
)


@lru_cache(maxsize=4096)
def canonical(lexical: str, datatype: str) -> str:
    """Return the text Fuseki stores for the literal *lexical* of type *datatype*.

    Raises:
        ValueError: if Fuseki would store another value or datatype.
    """
    convert = _CONVERT.get(datatype)
    if convert is None:
        return lexical
    # None: not valid for the datatype.
    return convert(lexical.strip(_SPACE)) or lexical


def _integer(text: str) -> str | None:
    match = _INTEGER.fullmatch(text)
    return match and _signed(match[1], match[2].lstrip("0") or "0")


def _whole_number(text: str) -> str | None:
    number = _integer(text)
    if number and not _in_bits(number, 64):
        raise ValueError("Fuseki cannot store an xsd:integer of more than 64 bits")
    return number


def _long(text: str) -> str | None:
    number = _integer(text)
    # Fuseki takes an even larger number as text, because it is not a valid xsd:long.
    if number and _in_bits(number, 64) and not _in_bits(number, 56):
        raise ValueError("Fuseki stores an xsd:long of more than 56 bits as xsd:integer")
    return number


def _in_bits(number: str, bits: int) -> bool:
    # The length first: int() fails for thousands of digits.
    return len(number) <= 20 and -(2 ** (bits - 1)) <= int(number) < 2 ** (bits - 1)


def _decimal(text: str) -> str | None:
    match = _DECIMAL.fullmatch(text)
    if not match:
        return None
    sign, whole, fraction = match.groups(default="")
    return _signed(sign, f"{whole.lstrip('0') or 0}.{fraction.rstrip('0') or 0}")


def _signed(sign: str, number: str) -> str:
    return f"-{number}" if sign == "-" and number not in ("0", "0.0") else number


def _boolean(text: str) -> str | None:
    return {"1": "true", "0": "false", "true": "true", "false": "false"}.get(text)


def _double(text: str) -> str | None:
    number = _floating(text, float)
    # Fuseki adds the exponent, so that Turtle and SPARQL read the number as a double.
    return f"{number}e0" if number and number[-1].isdigit() and "E" not in number else number


def _float(text: str) -> str | None:
    return _floating(text, _to_float32)


def _floating(text: str, convert: Callable[[str], float]) -> str | None:
    """Write a floating point number like Java: ``10.0``, ``1.0E7``, ``1.0E-4``."""
    if text in ("INF", "+INF", "-INF", "NaN"):
        return text.removeprefix("+")
    if not _FLOAT.fullmatch(text):
        return None
    number = convert(text)
    if math.isinf(number):
        return "INF" if number > 0 else "-INF"
    shortest = _shortest(number, convert)
    if number == 0 or -3 <= shortest.adjusted() < 7:
        return _plain(shortest)
    exponent = shortest.adjusted()
    return f"{_plain(shortest.scaleb(-exponent))}E{exponent}"


def _plain(number: Decimal) -> str:
    whole, _, fraction = f"{number:f}".partition(".")
    return f"{whole}.{fraction.rstrip('0') or 0}"


def _shortest(number: float, convert: Callable[[str], float]) -> Decimal:
    """Return the fewest digits, but at least two, that give the same number again."""
    for digits in range(2, 17):
        for rounding in (ROUND_HALF_EVEN, ROUND_UP, ROUND_DOWN):
            short = Context(prec=digits, rounding=rounding).create_decimal(number)
            if convert(str(short)) == number:
                return short
    return Context(prec=17).create_decimal(number)


def _to_float32(text: str) -> float:
    number = float(text)
    try:
        return struct.unpack("f", struct.pack("f", number))[0]
    except OverflowError:
        return math.copysign(math.inf, number)


def _date(text: str) -> str | None:
    match = _DATE.fullmatch(text)
    if not match:
        return None
    moment, fraction, zone = match.groups(default="")
    if zone in ("-00:15", "-00:30"):
        raise ValueError(f"Fuseki loses the timezone {zone}")
    fraction = fraction.rstrip("0")
    return (
        moment.replace("-0000-", "0000-", 1)
        + (f".{fraction}" if fraction else "")
        + zone.replace("-00:00", "+00:00")
    )


def _date_time_stamp(text: str) -> str | None:
    match = _DATE.fullmatch(text)
    if match and not match[3]:
        raise ValueError("an xsd:dateTimeStamp needs a timezone")
    return _date(text)


_INTEGER_TYPES = (
    XSD.int,
    XSD.short,
    XSD.byte,
    XSD.unsignedLong,
    XSD.unsignedInt,
    XSD.unsignedShort,
    XSD.unsignedByte,
    XSD.positiveInteger,
    XSD.nonNegativeInteger,
    XSD.negativeInteger,
    XSD.nonPositiveInteger,
)

_CONVERT: dict[str, Callable[[str], str | None]] = {
    **{str(datatype): _integer for datatype in _INTEGER_TYPES},
    str(XSD.integer): _whole_number,
    str(XSD.long): _long,
    str(XSD.decimal): _decimal,
    str(XSD.double): _double,
    str(XSD.float): _float,
    str(XSD.boolean): _boolean,
    str(XSD.date): _date,
    str(XSD.dateTime): _date,
    str(XSD.dateTimeStamp): _date_time_stamp,
}
