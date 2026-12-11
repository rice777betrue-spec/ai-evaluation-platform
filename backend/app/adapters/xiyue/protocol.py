"""Frozen xy-eval/1 messages. Only the checked-in Draft 7 schema is resolved."""

import json
import math
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft7Validator

from app.adapters.contract import (
    VERSION,
    AdapterCapabilities,
    AdapterError,
    EvaluationResponse,
    Mode,
    Source,
    Span,
    Status,
    Trace,
)
from app.adapters.validation import check_caps

MAX_BYTES = 256 * 1024
WIRE = "xy-eval/1"
CORRELATION = (
    "spec_version",
    "mode",
    "request_id",
    "run_id",
    "case_id",
    "turn_id",
    "session_id",
    "generation",
    "manifest_id",
)


class ProtocolError(ValueError):
    """Never expose a remote body, validation input or an arbitrary upstream message."""


def claim(ok, message="小夜灯协议或关联标识不匹配"):
    if not ok:
        raise ProtocolError(message)


def loads(data, limit=MAX_BYTES):
    if len(data) > limit:
        raise ProtocolError("消息超出允许大小")

    def pairs(items):
        out = dict(items)
        claim(len(out) == len(items))
        return out

    def number(s):
        n = float(s)
        claim(math.isfinite(n))
        return n

    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_float=number,
            parse_constant=number,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise ProtocolError("无效的 UTF-8 JSON 消息") from None


def canonical(v):
    """Sorted compact UTF-8 JSON; decimal numbers without exponent / redundant zeros."""
    if isinstance(v, dict):
        return (
            "{"
            + ",".join(canonical(k) + ":" + canonical(v[k]) for k in sorted(v))
            + "}"
        )
    if isinstance(v, list):
        return "[" + ",".join(map(canonical, v)) + "]"
    if isinstance(v, float):
        claim(math.isfinite(v))
        s = format(Decimal(str(v)), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return "0" if s == "-0" else s
    return json.dumps(v, ensure_ascii=False, allow_nan=False)


def digest(v):
    return sha256(canonical(v).encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def validators():
    s = loads(Path(__file__).with_name("xy-eval-v1.schema.json").read_bytes())
    return {
        k: Draft7Validator(
            {"$ref": "#/definitions/" + k, "definitions": s["definitions"]}
        )
        for k in s["definitions"]
    }


def checked(v, kind):
    claim(validators()[kind].is_valid(v), "小夜灯字段未通过 xy-eval/1 校验：" + kind)
    return v


def associated(v, ids):
    claim(all(v[k] == ids[k] for k in CORRELATION))


def capabilities(c):
    d = {
        k: v
        for k, v in checked(c, "capabilities").items()
        if k not in ("wire_version", "kind")
    }
    d.update(
        mode=Mode(c["mode"]),
        source=Source(c["source"]),
        versions=tuple(c["versions"]),
        inference_parameters=frozenset(c["inference_parameters"]),
    )
    return check_caps(AdapterCapabilities(**d))


def validate_plan(caps, config, cases):
    """Admission checks before allocating a product session; no device I/O."""
    checked(config, "config")
    claim(caps["mode"] != "business" or not config, "完整业务不接受额外配置")
    claim(
        "system_prompt" not in config or caps["system_prompt"],
        "此目标不支持自定义 Prompt",
    )
    if "inference" in config:
        allowed = set(caps["inference_parameters"])
        claim(
            allowed and set(config["inference"]) <= allowed, "此目标不支持所选推理参数"
        )
    for case in cases:
        for text in case["turns"]:
            claim(
                isinstance(text, str)
                and text.strip()
                and "\x00" not in text
                and len(text) <= 65536,
                "测试文本为空、含 NUL 或过长",
            )
            # Reserve enough bytes for IDs and the envelope before opening a session.
            claim(
                len(canonical([text, config]).encode()) + 2048 <= MAX_BYTES,
                "测试内容超过协议字节预算",
            )


def verify_effective(result, expected):
    required, params, fingerprint = expected
    present = ("effective_parameters" in result, "effective_config_sha256" in result)
    if required or any(present):
        claim(
            all(present)
            and result["effective_parameters"] == params
            and result["effective_config_sha256"] == fingerprint,
            "无法核实本轮实际配置",
        )


def expected_config(manifest, config):
    params = {**manifest["parameters"], **config.get("inference", {})}
    prompt = (
        sha256(config["system_prompt"].encode("utf-8")).hexdigest()
        if "system_prompt" in config
        else manifest["prompt_sha256"]
    )
    return [
        bool(config),
        params,
        digest(
            {"mode": manifest["mode"], "prompt_sha256": prompt, "parameters": params}
        ),
    ]


def remote_error(d):
    # An upstream can accidentally put a prompt or stderr in its free-text message.
    return (
        AdapterError(d["code"], "小夜灯返回：" + d["code"], d["phase"]) if d else None
    )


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
            "非空追踪必须是以 xy.turn 为根的一棵树",
        )
        if ids["mode"] == "model":
            claim(
                not sp["name"].startswith(("xy.memory.", "xy.light.", "xy.route")),
                "独立模型 trace 包含业务节点",
            )
        seen.add(sp["span_id"])
        started = datetime.fromisoformat(sp["started_at"]) if sp["started_at"] else None
        spans.append(Span(**{**sp, "started_at": started}))
    return Trace(
        trace_id,
        ids["run_id"],
        ids["case_id"],
        ids["turn_id"],
        Source.REAL,
        tuple(spans),
        ids["session_id"],
    )


def decode_result(data, ids, expected):
    checked(data, "result")
    associated(data, ids)
    claim(
        data["source"] == "real"
        and not (ids["mode"] == "model" and data["effects"] == "confirmed")
    )
    if (
        data["effects"] != "not_dispatched"
        or "effective_parameters" in data
        or "effective_config_sha256" in data
    ):
        verify_effective(data, expected)
    ext = {
        k: data[k]
        for k in (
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
        )
        if k in data
    }
    return EvaluationResponse(
        VERSION,
        ids["turn_id"],
        Status(data["status"]),
        data["output"],
        None,
        Source.REAL,
        data["trace_id"],
        {"xiyue": ext},
        remote_error(data["error"]),
    )
