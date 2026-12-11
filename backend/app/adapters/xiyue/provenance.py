"""Read immutable report evidence, not target names or the current registry, for A/B."""

from hashlib import sha256

from . import KEYS
from .protocol import checked, claim, expected_config, verify_effective
from . import protocol_v2

REPORT_FIELDS = protocol_v2.REPORT_FIELDS | frozenset(
    {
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
    }
)


def is_product(report):
    return report["snapshot"].get("target", {}).get("adapter") in KEYS


def comparison_facts(report, *, needs_generation):
    """Only grant causal eligibility to fully corroborated, comparable runs."""
    snap = report["snapshot"]
    target = snap["target"]
    binding = target.get("xiyue") or {}
    manifest = (protocol_v2.checked if binding.get("wire_version")=="xy-eval/2" else checked)(binding.get("manifest"), "manifest")
    mode = manifest["mode"]
    cfg = snap["request"].get("config", {})
    claim(
        report["run"]["source"] == "real"
        and manifest["load_verified"]
        and target["adapter"] == "xiyue." + mode
        and binding.get("environment")
    )
    expected = expected_config(manifest, cfg)
    claim(bool(report["cases"]))
    for case in report["cases"]:
        turns = case["turns"]
        claim(
            case["execution"] == "succeeded"
            and case["assessment"] in ("passed", "failed")
            and len(turns) == len(case["plan"]["turns"])
            and turns
        )
        for turn in turns:
            ext = turn.get("extensions", {}).get("xiyue", {})
            claim(turn["source"] == "real" and turn["execution"] == "succeeded")
            claim(
                ext.get("mode") == mode
                and ext.get("manifest_id") == manifest["manifest_id"]
                and ext.get("request_id")
                and ext.get("session_id")
                and ext.get("generation")
            )
            verify_effective(ext, expected)
            if needs_generation:
                spans = (turn.get("trace") or {}).get("spans", [])
                claim(
                    any(
                        sp["name"] == "xy.llm.generate"
                        and sp["state"] == "completed"
                        and sp["evidence"] == "observed"
                        for sp in spans
                    )
                )
    return {
        "model": manifest["weights_sha256"],
        "business": manifest["business_commit"],
        "prompt": sha256(cfg["system_prompt"].encode()).hexdigest()
        if "system_prompt" in cfg
        else manifest["prompt_sha256"],
        "inference": expected[1],
        "硬件、种子及部署条件": [
            binding["environment"],
            manifest["hw_profile_id"],
            manifest["seed_id"],
            manifest["profile_sha256"],
        ],
        "执行程序和运行库": [
            manifest["worker_sha256"],
            manifest["runtime_id"],
            manifest["runtime_sha256"],
        ],
    }
