"""No sample teaches a service to name a person without sending that person's token.

Ruled 2026-12-13: anything acting for a signed-in person sends that person's own token; a service
that only names the person is refused. The samples had taught the refused form in seven places, and
samples are what gets copied.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_FILES = [
    _ROOT / "docs" / "dashboard_and_api_guide.md",
    _ROOT / "docs" / "jupyter_guide.md",
    *sorted((_ROOT / "iagent_mesh").glob("*.py")),
    *sorted((_ROOT / "templates").rglob("*.py")),
]
#: A call, allowing one level of nested parentheses in its arguments.
_CALL = re.compile(r"CortexDataClient\(((?:[^()]|\([^()]*\))*)\)")
#: Every argument that names a person. dag-tools accepts all three.
_NAMES = re.compile(r"\b(?:originator_email|on_behalf_of|caller)=\w")
#: The calls that show a wrong form on purpose, labelled as such where they stand.
_WARNED_AGAINST = {"originator_email=caller.authz_id", "caller=caller"}


def _naming_calls(text: str) -> list[str]:
    return [
        args for args in _CALL.findall(text)
        if _NAMES.search(args) and args.strip() not in _WARNED_AGAINST
    ]


def test_the_scan_finds_the_samples():
    """POSITIVE CONTROL, and the old form is recognised as the defect."""
    found = [a for f in _FILES for a in _naming_calls(f.read_text(encoding="utf-8"))]
    assert len(found) >= 8, found
    for name in ("originator_email", "on_behalf_of"):
        assert _naming_calls(f"CortexDataClient({name}=caller.require_authz_id())")
    assert _naming_calls("CortexDataClient(broker_url=URL, caller=caller)")


def test_caller_alone_appears_only_where_the_guide_warns_against_it():
    """`caller=caller` is allowed past the scan below, so pin the one place that may show it."""
    shown = [f.name for f in _FILES for a in _CALL.findall(f.read_text(encoding="utf-8"))
             if a.strip() == "caller=caller"]
    assert shown == ["jupyter_guide.md"]


@pytest.mark.parametrize("path", _FILES, ids=lambda p: str(p.relative_to(_ROOT)))
def test_a_sample_that_names_a_person_sends_their_token(path):
    for args in _naming_calls(path.read_text(encoding="utf-8")):
        assert "jwt_token=" in args and "require_bearer_for_relay()" in args, (
            f"{path.name} names a person without sending their token: CortexDataClient({args})"
        )
