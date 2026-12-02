"""Política incluída no executável para motores Google não oficiais."""

import json
from pathlib import Path
import sys

EXPERIMENTAL_GOOGLE = frozenset(("google", "deep-translator"))


def provider_enabled(provider):
    if provider not in EXPERIMENTAL_GOOGLE or not getattr(sys, "frozen", False):
        return True
    try:
        policy = json.loads(Path(__file__).with_name("_build_policy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    return (isinstance(policy, dict) and type(policy.get("version")) is int and
            policy["version"] == 1 and policy.get("experimental_google") is True)
