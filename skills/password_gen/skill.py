"""CSPRNG Password & Passphrase Generator skill using Python's `secrets` module."""

from __future__ import annotations

import secrets
import string
from typing import Any

_WORDLIST = [
    "amber", "anchor", "arc", "atlas", "aurora", "beacon", "cipher", "cobalt",
    "comet", "coral", "crystal", "delta", "dynamo", "echo", "ember", "falcon",
    "forge", "glacier", "granite", "harbor", "helix", "horizon", "ion", "jade",
    "kestrel", "lantern", "lumen", "matrix", "nebula", "nexus", "obsidian", "omega",
    "onyx", "orbit", "orion", "photon", "pilot", "prism", "pulsar", "quartz",
    "quasar", "radar", "reactor", "ridge", "rocket", "sable", "sentry", "signal",
    "solar", "spark", "spectrum", "spire", "summit", "titan", "vector", "vertex",
    "vortex", "warden", "zenith", "zephyr",
]

_SYMBOLS = "!@#$%^&*()-_=+[]{}?"


def generate_password(
    length: int = 16,
    use_upper: bool = True,
    use_lower: bool = True,
    use_digits: bool = True,
    use_symbols: bool = True,
) -> str:
    n = max(8, min(128, int(length)))
    pools: list[str] = []
    if use_lower:
        pools.append(string.ascii_lowercase)
    if use_upper:
        pools.append(string.ascii_uppercase)
    if use_digits:
        pools.append(string.digits)
    if use_symbols:
        pools.append(_SYMBOLS)
    if not pools:
        pools.append(string.ascii_letters + string.digits)

    required = [secrets.choice(pool) for pool in pools[:n]]
    combined = "".join(pools)
    rest = [secrets.choice(combined) for _ in range(n - len(required))]
    chars = required + rest
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def generate_passphrase(words: int = 5, separator: str = "-") -> str:
    count = max(3, min(12, int(words)))
    chosen = [secrets.choice(_WORDLIST) for _ in range(count)]
    return separator.join(chosen)


def handle(intent: str, params: dict[str, Any], ctx: Any) -> dict[str, Any]:
    if intent == "password.generate":
        pwd = generate_password(
            length=int(params.get("length", 16)),
            use_upper=bool(params.get("uppercase", True)),
            use_lower=bool(params.get("lowercase", True)),
            use_digits=bool(params.get("digits", True)),
            use_symbols=bool(params.get("symbols", True)),
        )
        if params.get("notify", False):
            ctx.notify("Password Generated", f"Generated {len(pwd)}-char password")
        return {"password": pwd, "length": len(pwd)}

    if intent == "password.passphrase":
        phrase = generate_passphrase(
            words=int(params.get("words", 5)),
            separator=str(params.get("separator", "-")),
        )
        return {"passphrase": phrase, "words": len(phrase.split(str(params.get("separator", "-"))))}

    raise ValueError(f"Unsupported intent '{intent}' for password_gen")
