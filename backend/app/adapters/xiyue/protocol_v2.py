"""Joint C2 shared-resident contract. v1 parsing and frozen bytes remain separate."""

from datetime import datetime
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft7Validator, FormatChecker

from app.adapters.contract import (
    VERSION,
    AdapterCapabilities,
    EvaluationResponse,
    Mode,
    Source,
    Span,
    Status,
    Trace,
)
from app.adapters.validation import check_caps
from .protocol import (
    MAX_BYTES as MAX_BYTES,
    CORRELATION as CORRELATION,
    ProtocolError as ProtocolError,
    associated,
    canonical as canonical,
    claim,
    digest,
    expected_config as expected_config,
    loads,
    remote_error,
    validate_plan as validate_plan,
    verify_effective,
)

WIRE = "xy-eval/2"
AUDIO = ("xy.tts.synthesize", "xy.audio.artifact", "xy.audio.playback")
REPORT_FIELDS = frozenset(
    {
        "wire_version",
        "request_id",
        "session_id",
        "generation",
        "mode",
        "manifest_id",
        "reply_kind",
        "effects",
        "device_duration_ms",
        "effective_parameters",
        "effective_config_sha256",
        "speech",
        "resource_state",
        "wire_output",
    }
)


@lru_cache(maxsize=1)
def validators():
    schema = loads(Path(__file__).with_name("xy-eval-v2.schema.json").read_bytes())
    return {
        k: Draft7Validator(
            {"$ref": "#/definitions/" + k, "definitions": schema["definitions"]},
            format_checker=FormatChecker(),
        )
        for k in schema["definitions"]
    }


def checked(value, kind):
    claim(
        validators()[kind].is_valid(value), "小夜灯字段未通过 xy-eval/2 校验：" + kind
    )
    return value


def capabilities(value):
    checked(value, "capabilities")
    keys = AdapterCapabilities.__dataclass_fields__
    props = {k: v for k, v in value.items() if k in keys}
    props.update(
        mode=Mode(value["mode"]),
        source=Source(value["source"]),
        versions=tuple(value["versions"]),
        inference_parameters=frozenset(value["inference_parameters"]),
    )
    return check_caps(AdapterCapabilities(**props))


def discovery(caps, health, manifest, profile, mode):
    for value, kind in (
        (caps, "capabilities"),
        (health, "health"),
        (manifest, "manifest"),
        (profile, "profile"),
    ):
        checked(value, kind)
        claim(value["mode"] == mode, "设备身份与评测模式不匹配")
    capabilities(caps)
    claim(
        health["ready"] and manifest["load_verified"],
        "正常业务服务尚未就绪；未加载额外模型",
    )
    claim(
        health["manifest_id"] == manifest["manifest_id"],
        "设备运行版本已变化，请重新获取状态",
    )
    claim(
        digest(profile) == manifest["profile_sha256"], "实际执行配置与运行清单摘要不符"
    )
    claim(
        profile["prompt_sha256"] == manifest["prompt_sha256"]
        and profile["parameters"] == manifest["parameters"]
        and profile["source_revision"] == manifest["business_commit"],
        "运行清单与实际配置不一致",
    )
    return dict(capabilities=caps, health=health, manifest=manifest, profile=profile)


def decode_trace(data, ids, trace_id):
    checked(data, "trace")
    associated(data, ids)
    claim(data["trace_id"] == trace_id and data["source"] == "real")
    seen, spans = set(), []
    for sp in data["spans"]:
        claim(
            sp["span_id"] not in seen
            and (sp["parent_id"] is None or sp["parent_id"] in seen)
        )
        claim(
            (not seen) == (sp["parent_id"] is None) == (sp["name"] == "xy.turn"),
            "运行链必须是以 xy.turn 为根的一棵树",
        )
        if ids["mode"] == "model":
            claim(
                not sp["name"].startswith(
                    (
                        "xy.route",
                        "xy.memory.",
                        "xy.light.",
                        "xy.tts.",
                        "xy.audio.",
                        "xy.voice.",
                    )
                ),
                "模型入口不能包含业务或语音节点",
            )
        seen.add(sp["span_id"])
        spans.append(
            Span(
                **{
                    **sp,
                    "started_at": datetime.fromisoformat(sp["started_at"])
                    if sp["started_at"]
                    else None,
                }
            )
        )
    return Trace(
        trace_id,
        ids["run_id"],
        ids["case_id"],
        ids["turn_id"],
        Source.REAL,
        tuple(spans),
        ids["session_id"],
    )


def speech_evidence(result, trace):
    """Summaries never manufacture observations; physical audibility stays unverified."""
    speech = result["speech"]
    claim(speech["completed_segments"] <= speech["segments"])
    if result["mode"] == "model":
        return
    if speech["reason"] == "standby":
        claim(
            trace is not None
            and any(
                s.name == "xy.voice.standby"
                and s.evidence == "observed"
                and s.state == "completed"
                for s in trace.spans
            ),
            "没有待机分支的实际证据",
        )
    if trace is None:
        claim(
            speech["completed_segments"] == 0 and speech["status"] != "completed",
            "没有语音播放链路证据",
        )
        return
    groups = {name: {} for name in AUDIO}
    for sp in trace.spans:
        if sp.name not in groups:
            continue
        if sp.evidence != "observed" or sp.state != "completed":
            claim(speech["status"] != "completed", "语音节点并未确认完成")
            continue
        i = sp.detail["segment_index"]
        claim(i not in groups[sp.name], "重复的语音片段证据")
        groups[sp.name][i] = sp
    expected = set(range(speech["segments"]))
    completed = set.intersection(*(set(v) for v in groups.values()))
    claim(
        len(completed) == speech["completed_segments"]
        and all(set(v) <= expected for v in groups.values()),
        "已完成的语音片段数量与实际链路不一致",
    )
    if speech["status"] == "completed":
        claim(
            speech["completed_segments"] == speech["segments"]
            and all(set(v) == expected for v in groups.values()),
            "语音摘要与实际分段链路不一致",
        )
    for i, sp in groups["xy.audio.artifact"].items():
        claim(sp.detail["first_segment"] == (i == 0), "首段音频标识不符")


def decode_result(data, ids, expected, trace=None):
    checked(data, "result")
    associated(data, ids)
    claim(data["source"] == "real")
    if (
        data["effects"] != "not_dispatched"
        or "effective_parameters" in data
        or "effective_config_sha256" in data
    ):
        verify_effective(data, expected)
    speech_evidence(data, trace)
    ext = {k: data[k] for k in REPORT_FIELDS if k in data}
    output = data["output"]
    if data["status"] == "succeeded" and output is None:
        # Only a verified normal standby branch can be the empty 0.1 text value.
        claim(data["mode"] == "business" and data["speech"]["reason"] == "standby")
        ext["wire_output"] = None
        output = ""
    return EvaluationResponse(
        VERSION,
        ids["turn_id"],
        Status(data["status"]),
        output,
        None,
        Source.REAL,
        data["trace_id"],
        {"xiyue": ext},
        remote_error(data["error"]),
    )
