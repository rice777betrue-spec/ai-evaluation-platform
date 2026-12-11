"""Exercise the actual generated stage guard, not the live runner or its authorization setup."""

import ast
import hashlib
from pathlib import Path

import pb01_window
import pytest


@pytest.mark.parametrize(
    "changed", [None, "manifest", "profile", "ready_receipt", "start", "end"]
)
def test_rendered_stage_matches_original_file_bytes_and_window(tmp_path: Path, changed):
    # Only evaluate the pure comparison and the renderer's actual SHA function.
    # No service, lease file, device state, permit or model is created by this test.
    tree = ast.parse(pb01_window.rendered()[0])
    (stage,) = (
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "stage"
    )
    guard = next(n for n in stage.body if not isinstance(n, ast.Expr))
    assert isinstance(guard, ast.If) and isinstance(guard.body[0], ast.Raise)
    (digest,) = (
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "sha" for t in n.targets)
    )
    scope = {"hashlib": hashlib}
    scope["sha"] = eval(
        compile(ast.Expression(digest.value), "<local digest>", "eval"), scope
    )
    fingerprints = {}
    for name, fingerprint in [
        ("manifest", "manifest_sha256"),
        ("profile", "profile_sha256"),
        ("ready_receipt", "ready_sha256"),
    ]:
        path = tmp_path / name
        raw = (name + " 中文\r\n").encode("utf-8")
        path.write_bytes(raw)
        scope[name] = path
        fingerprints[fingerprint] = hashlib.sha256(raw).hexdigest()
        if name == changed:
            path.write_bytes(raw.replace(b"\r\n", b"\n"))
    scope.update(
        start="a" if changed != "start" else "x",
        end="b" if changed != "end" else "x",
        NEW_LEASE={"not_before": "a", "not_after": "b"},
        NEW_APPROVAL=fingerprints,
    )
    differs = eval(
        compile(ast.Expression(guard.test), "<pure local stage guard>", "eval"), scope
    )
    assert differs is (changed is not None)
