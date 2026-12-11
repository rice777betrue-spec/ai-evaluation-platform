"""DEV-004A frozen examples against the implementation (offline, never a device result)."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.adapters.contract import EvaluationRequest
from app.adapters.runner import AdapterRunner
from app.adapters.xiyue import protocol as p
from app.adapters.xiyue.adapter import XiyueAdapter
from app.adapters.xiyue.bindings import resolve
from app.evaluation.rules import score
from xiyue_fixture import CHAINS, FX, FXFILE, MSG
from xiyue_fixture import certs as certs  # noqa: PLC0414 -- re-export the pytest fixture
from xiyue_fixture import wire as wire  # noqa: PLC0414 -- re-export the pytest fixture


def test_frozen_bytes():
    assert (
        sha256(FXFILE.read_bytes()).hexdigest()
        == "fc519302ea59e75ebe0486373acac206a2e631a7d3be3f70d66d49d392271fd4"
    )
    assert (
        sha256(
            Path(p.__file__).with_name("xy-eval-v1.schema.json").read_bytes()
        ).hexdigest()
        == "de5ad0c7ddbe6a4ea6ecb39f48bab5c107783624c08a1b4734c26af994b5cb32"
    )


@pytest.mark.parametrize("name", list(MSG))
def test_positive(name):
    x = MSG[name]
    assert p.checked(x, x["kind"]) == x


@pytest.mark.parametrize("v", FX["invalid_schema"], ids=lambda x: x["id"])
def test_negative_schema(v):
    x = v["message"]
    with pytest.raises(ValueError):
        p.checked(x, x["kind"])


def unpack(chain, trace_fixture=None):
    q = MSG[chain["request"]]
    mf = MSG[chain["manifest"]]
    caps = MSG[chain["capabilities"]]
    ids = {k: q[k] for k in p.CORRELATION}
    p.validate_plan(caps, q["config"], [{"turns": [q["input"]]}])
    p.associated(MSG[chain["result"]], ids)
    result = p.decode_result(
        MSG[chain["result"]], ids, p.expected_config(mf, q["config"])
    )
    t = trace_fixture or chain["trace"]
    trace = p.decode_trace(MSG[t], ids, result.trace_id) if t else None
    reader = SimpleNamespace(
        get_trace=lambda _: trace, get_capabilities=lambda: p.capabilities(caps)
    )
    if trace:
        assert (
            AdapterRunner(reader).trace(
                trace.trace_id,
                request=EvaluationRequest(
                    q["run_id"], q["case_id"], q["turn_id"], q["input"], q["session_id"]
                ),
            )
            == trace
        )
    if "pending" in chain:
        p.associated(MSG[chain["pending"]], ids)
    return result, trace


@pytest.mark.parametrize("name", list(CHAINS))
def test_confirmed_chain(name):
    c = CHAINS[name]
    r, t = unpack(c)
    q = MSG[c["request"]]
    assert (
        r.extensions["xiyue"]["generation"] == q["generation"]
        and r.turn_id == q["turn_id"]
    )
    assert bool(r.trace_id) == bool(t)


@pytest.mark.parametrize(
    "v",
    FX["rule_checks"],
    ids=lambda x: x["chain"] + "-" + x["name"] + "-" + x["state"],
)
def test_rule_expectation(v):
    r, t = unpack(CHAINS[v["chain"]])
    if "trace_fixture" in v:
        # DEV-004A's gap is a standalone scoring vector, not part of business-off.
        gap = MSG[v["trace_fixture"]]
        base = MSG[CHAINS[v["chain"]]["request"]]
        with pytest.raises(ValueError):
            p.decode_trace(gap, base, r.trace_id)
        t = p.decode_trace(gap, gap, gap["trace_id"])
        r = SimpleNamespace(status=r.status, turn_id=t.turn_id, output=None)
    actual, _ = score(
        SimpleNamespace(kind="behavior", turn=None, value=v["name"], state=v["state"]),
        r,
        t,
    )
    assert actual == v["expect"]


@pytest.mark.parametrize("v", FX["invalid_semantic"], ids=lambda x: x["id"])
def test_negative_semantics(v, wire):
    c = CHAINS[v["chain"]]
    q = MSG[c["request"]]
    ids = {k: q[k] for k in p.CORRELATION}
    bad = v["message"]
    kind = v["replace"]
    p.checked(
        bad, bad["kind"]
    )  # Each is syntactically valid; exercises a relationship check.
    with pytest.raises(ValueError):
        if kind == "trace":
            p.decode_trace(bad, ids, MSG[c["result"]]["trace_id"])
        elif kind == "result":
            p.decode_result(bad, ids, p.expected_config(MSG[c["manifest"]], {}))
        elif kind == "pending":
            p.associated(bad, ids)
        elif kind == "request":
            p.validate_plan(
                MSG[c["capabilities"]], bad["config"], [{"turns": [bad["input"]]}]
            )
        else:
            b = wire.bind(uuid4().hex, q["mode"])
            a = XiyueAdapter(resolve(b["project_id"], b["target_id"], b["adapter"]))
            uri = "/manifest" if kind == "manifest" else "/capabilities"
            wire.filter = lambda _, path, value: (200, bad) if path == uri else value
            a.verify()


@pytest.mark.parametrize(
    "raw",
    [
        b'{"mode":"a","mode":"b"}',
        b'{"n":NaN}',
        b'{"n":1e999}',
        b"\xff",
        b" " * (p.MAX_BYTES + 1),
    ],
)
def test_bounded_wire(raw):
    with pytest.raises(ValueError):
        p.loads(raw)


def test_hash_and_boundary():
    assert (
        p.canonical({"z": -0.0, "a": [1e-8, 1.0, "中文"]})
        == '{"a":[0.00000001,1,"中文"],"z":0}'
    )
    manifest = MSG["mf-model"]
    config = {"system_prompt": "中文", "inference": {"temperature": 0.55}}
    _, params, digest = p.expected_config(manifest, config)
    m = deepcopy(MSG["model-only-result"])
    ids = {k: m[k] for k in p.CORRELATION}
    expected = p.expected_config(manifest, config)
    with pytest.raises(ValueError):
        p.decode_result(m, ids, expected)
    assert (
        p.decode_result(
            {**m, "effective_parameters": params, "effective_config_sha256": digest},
            ids,
            expected,
        ).status
        == "succeeded"
    )
    with pytest.raises(ValueError):
        p.decode_result(
            {
                **m,
                "effective_parameters": manifest["parameters"],
                "effective_config_sha256": digest,
            },
            ids,
            expected,
        )
    t = deepcopy(MSG["model-only-trace"])
    t["spans"] = MSG["business-off-trace"]["spans"]
    with pytest.raises(ValueError):
        p.decode_trace(t, ids, t["trace_id"])
