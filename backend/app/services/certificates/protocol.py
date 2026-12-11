"""Frozen xy-cert/1 C2 wire; never routes to an evaluation endpoint."""

import json
import re
from pathlib import Path

from jsonschema import Draft7Validator, FormatChecker

from .pki import CertificateError, require

SCHEMA = json.loads(
    (Path(__file__).parent / "contract/xy-cert-v1.schema.json").read_text("utf-8")
)
VALIDATOR = Draft7Validator(SCHEMA, format_checker=FormatChecker())
MAX_BYTES = 256 * 1024


def no_floats(value):
    if isinstance(value, dict):
        return all(isinstance(k, str) and no_floats(v) for k, v in value.items())
    if isinstance(value, list):
        return all(no_floats(v) for v in value)
    return type(value) is not float


def canonical(value):
    require(no_floats(value), "floating point is not allowed in certificate wire")
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def loads(raw):
    require(len(raw) <= MAX_BYTES, "certificate response too large")

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result

    def invalid(_):
        raise CertificateError("non-finite JSON")

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=invalid,
            parse_float=invalid,
        )
    except (UnicodeError, ValueError):
        raise CertificateError("invalid certificate response") from None


def checked(value, kind=None):
    require(no_floats(value), "floating point is not allowed in certificate wire")
    require(VALIDATOR.is_valid(value), "invalid certificate protocol message")
    require(kind is None or value["kind"] == kind, "unexpected certificate message")
    if value["kind"] == "rotation":
        require(
            value["candidate_generation"] > value["expected_generation"],
            "generation must be monotonic",
        )
        if value["state"] in ("committed", "confirmed", "retired"):
            require(
                value["candidate_fingerprint"] is not None
                and value["overlap_until"] is not None
            )
    if value["kind"] == "status":
        slots = value["slots"]
        require(len({s["slot_id"] for s in slots}) == len(slots))
        for slot in slots:
            require(
                (slot["scope"] is None) == (slot["role"] in ("server", "maintenance"))
            )
            if slot["scope"]:
                require(slot["scope"]["mode"] == slot["role"])
    return value


def message(kind, deployment_id, **fields):
    return checked(
        dict(
            wire_version="xy-cert/1", kind=kind, deployment_id=deployment_id, **fields
        ),
        kind,
    )


def route(method, path):
    require(
        (
            method == "GET"
            and (
                path == "/status"
                or re.fullmatch(
                    r"/rotations/[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}(/proof)?", path
                )
            )
        )
        or (
            method == "POST"
            and (
                path in ("/rotations", "/revocations")
                or re.fullmatch(
                    r"/rotations/[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}/(commit|confirm|retire|abort)",
                    path,
                )
            )
        ),
        "management route not allowed",
    )
