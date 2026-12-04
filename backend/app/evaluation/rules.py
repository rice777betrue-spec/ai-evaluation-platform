"""Pure rule evaluator. Unobserved behavior is never negative evidence."""

from typing import Protocol
import regex


class Judge(Protocol):
    def score(self, rule, response, trace) -> tuple[str, str]: ...


def pointer_exists(document, path):
    for component in path.split("/")[1:]:
        key = component.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and key in document:
            document = document[key]
        elif (
            isinstance(document, list)
            and regex.fullmatch(r"0|[1-9][0-9]*", key)
            and int(key) < len(document)
        ):
            document = document[int(key)]
        else:
            return False
    return True


def score(rule, response, trace):
    if response.status != "succeeded" or rule.turn not in (None, response.turn_id):
        return "not_applicable", "execution not successful or outside selected turn"
    try:
        k = rule.kind
        v = rule.value
        out = response.output
        if k == "behavior":
            observed = (
                [
                    s
                    for s in trace.spans
                    if s.name == v and s.evidence == "observed" and s.state != "unknown"
                ]
                if trace
                else []
            )
            if any(s.state == rule.state for s in observed):
                return "passed", "matching observed span"
            # Only decide mismatch if all matching, declared slots are observed.
            if not observed or any(
                s.name == v and (s.evidence == "missing" or s.state == "unknown")
                for s in trace.spans
            ):
                return (
                    "insufficient_evidence",
                    "no conclusive observation for selected node",
                )
            matched = False
        elif k == "field_exists":
            matched = pointer_exists(
                {"output": out, "extensions": response.extensions}, v
            )
        elif k == "exact":
            matched = out == v
        elif k == 'not_equal':
            if out is None: return 'insufficient_evidence','missing output'
            matched=out!=v
        elif k == 'boolean':
            token=(out or '').strip().lower()
            if token not in ('true','false'):return 'insufficient_evidence','expected boolean output'
            matched=token==v
        elif k in ('number_ge','number_le'):
            from decimal import Decimal, InvalidOperation
            try: number=Decimal((out or '').strip())
            except InvalidOperation:return 'insufficient_evidence','expected numeric output'
            if not number.is_finite():return 'insufficient_evidence','nonfinite output'
            matched=number>=Decimal(v) if k=='number_ge' else number<=Decimal(v)
        elif k == "contains":
            matched = v in out
        elif k == "not_contains":
            matched = v not in out
        elif k == "regex":
            matched = regex.search(v, out, timeout=0.05) is not None
        else:
            raise ValueError("unrecognized rule")
        return (
            ("passed", "rule matched") if matched else ("failed", "rule did not match")
        )
    except Exception:
        return "scoring_error", "rule evaluation error or regex deadline"


def aggregate(scores):
    """Sequence of (status, critical); never treat an execution error as bad text."""
    if any(status == "failed" and critical for status, critical in scores):
        return "failed"
    statuses = {s for s, _ in scores}
    for state in ("scoring_error", "judge_unknown", "judging", "unscored", "insufficient_evidence", "failed", "passed"):
        if state in statuses:
            return state
    return "not_applicable"
