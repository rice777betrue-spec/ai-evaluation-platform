"""Offline synthetic vectors only; no device, service, credentials or judge access."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from app.adapters.xiyue import protocol_v2 as p
from app.adapters.xiyue import protocol as v1

FX = json.loads(
    (Path(__file__).parent / "fixtures/xiyue/examples-v2.json").read_text(
        encoding="utf8"
    )
)
MSG = FX["valid_messages"]


def test_joint_frozen_bytes():
    assert (
        sha256(
            Path(p.__file__).with_name("xy-eval-v2.schema.json").read_bytes()
        ).hexdigest()
        == "ec7ba9775040f8a3f96f0a6fa9a9c9510ad9a0cbf7743cabccd80a4e87e71a85"
    )
    assert (
        sha256(
            (Path(__file__).parent / "fixtures/xiyue/examples-v2.json").read_bytes()
        ).hexdigest()
        == "689a23124c48e5288532b54742800ade3d602b29191d5c342cca8221bbb674d7"
    )


@pytest.mark.parametrize("name", list(MSG))
def test_positive(name):
    value = MSG[name]
    assert p.checked(value, value["kind"]) == value
    with pytest.raises((ValueError, KeyError)):
        v1.checked(value, value["kind"])


@pytest.mark.parametrize("item", FX["invalid_schema"], ids=lambda x: x["id"])
def test_negative(item):
    with pytest.raises(ValueError):
        p.checked(item["message"], item["message"]["kind"])


@pytest.mark.parametrize("mode", ["model", "business"])
def test_discovery_and_busy(mode):
    p.discovery(
        MSG["caps-" + mode],
        MSG["ready-" + mode],
        MSG["mf-" + mode],
        MSG["profile-" + mode],
        mode,
    )
    p.discovery(
        MSG["caps-" + mode],
        {**MSG["ready-" + mode], "resource_state": "busy"},
        MSG["mf-" + mode],
        MSG["profile-" + mode],
        mode,
    )
    for key in ["prompt_sha256", "profile_sha256", "business_commit"]:
        mf = {**MSG["mf-" + mode], key: "0" * (40 if key == "business_commit" else 64)}
        with pytest.raises(ValueError):
            p.discovery(
                MSG["caps-" + mode],
                MSG["ready-" + mode],
                mf,
                MSG["profile-" + mode],
                mode,
            )


def unpack(result="business-off-result", chain="business-off-trace"):
    r = MSG[result]
    trace = p.decode_trace(MSG[chain], r, r["trace_id"]) if chain else None
    return p.decode_result(r, r, p.expected_config(MSG["mf-" + r["mode"]], {}), trace)


def test_real_evidence_required_and_standby_normalization():
    result = unpack()
    assert result.extensions["xiyue"]["speech"]["audibility"] == "not_verified"
    with pytest.raises(ValueError):
        unpack(chain=None)
    result = unpack("standby-result", "standby-trace")
    assert result.output == "" and result.extensions["xiyue"]["wire_output"] is None
    with pytest.raises(ValueError):
        unpack("standby-result", "business-off-trace")


def test_model_range_and_missing_audio_is_not_success():
    t = deepcopy(MSG["model-only-trace"])
    t["spans"] += deepcopy(MSG["business-off-trace"]["spans"][-3:])
    with pytest.raises(ValueError):
        p.decode_trace(t, t, t["trace_id"])
    t = deepcopy(MSG["business-off-trace"])
    t["spans"].pop()
    trace = p.decode_trace(t, t, t["trace_id"])
    with pytest.raises(ValueError):
        p.decode_result(
            MSG["business-off-result"],
            t,
            p.expected_config(MSG["mf-business"], {}),
            trace,
        )


def test_prefill_and_observation_point():
    trace = deepcopy(MSG["model-only-trace"])
    llm = next(x for x in trace["spans"] if x["name"] == "xy.llm.generate")
    llm["detail"]["sdk_prefill_tokens"] = 7
    p.checked(trace, "trace")
    llm["detail"]["sdk_prefill_tokens"] = 0
    with pytest.raises(ValueError):
        p.checked(trace, "trace")
    artifact = deepcopy(MSG["business-off-trace"]["spans"][-2])
    artifact["duration_ms"] = 0
    with pytest.raises(ValueError):
        p.checked(artifact, "span")


def test_canonical_numeric_vectors():
    for v in FX["canonical_vectors"]:
        assert p.canonical(v["value"]) == v["canonical"]


@pytest.mark.parametrize("mode", ["model", "business"])
def test_device_exported_offline_fixture(mode):
    folder = Path(__file__).parent / "fixtures/xiyue/device-offline-v2"
    raw = (folder / f"OFFLINE-{mode}.json").read_bytes()
    provenance = json.loads((folder / "PROVENANCE.json").read_text(encoding="utf8"))
    expected = next(
        x["sha256"] for x in provenance["files"] if x["name"] == f"OFFLINE-{mode}.json"
    )
    assert sha256(raw).hexdigest() == expected
    data = json.loads(raw)
    assert data["fixture_only"] is True and data["device_connected"] is False
    assert data["native_io"] == "DOUBLES"
    for key in ("profile", "manifest", "request", "result", "trace"):
        p.checked(data[key], "execute" if key == "request" else key)
    assert p.digest(data["profile"]) == data["manifest"]["profile_sha256"]
    trace = p.decode_trace(data["trace"], data["request"], data["result"]["trace_id"])
    result = p.decode_result(
        data["result"],
        data["request"],
        p.expected_config(data["manifest"], data["request"]["config"]),
        trace,
    )
    assert result.output == data["result"]["output"]
    assert result.extensions["xiyue"]["speech"]["audibility"] == "not_verified"


def test_partial_audio_summary_requires_observed_complete_segments():
    r = deepcopy(MSG["business-off-result"])
    r.update(
        status="failed",
        error={"code": "playback_error", "message": "fixture", "phase": "execute"},
    )
    r["speech"]["status"] = "failed"
    trace = p.decode_trace(MSG["business-off-trace"], r, r["trace_id"])
    p.decode_result(r, r, p.expected_config(MSG["mf-business"], {}), trace)
    incomplete = deepcopy(MSG["business-off-trace"])
    incomplete["spans"].pop()
    trace = p.decode_trace(incomplete, r, r["trace_id"])
    with pytest.raises(ValueError):
        p.decode_result(r, r, p.expected_config(MSG["mf-business"], {}), trace)


def test_resource_gate_is_independent_of_business_status(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.adapters.xiyue import ledger
    from app.adapters.xiyue.resident import ResidentLedger
    from app.adapters.xiyue.bindings import BindingError

    monkeypatch.setattr(
        ledger,
        "db_url",
        lambda: SimpleNamespace(database=str(tmp_path / "synthetic.sqlite")),
    )
    book = ResidentLedger(SimpleNamespace(owner="offline:fixture"))
    book.available()
    book.resource("failed-request", "recovering")
    with pytest.raises(BindingError):
        book.available()
    book.resource("failed-request", "released")
    book.available()
    # Rereading the original immutable unknown result cannot erase later cleanup evidence.
    book.resource("failed-request", "unknown")
    book.available()
