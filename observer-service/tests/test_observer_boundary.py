"""Enforce skufaddon -> observer dependency boundary on Java observer packages.

Allows standalone extraction of observer/ + client/observer/ onto any 1.20.1 Forge pack
without new direct couplings to SkufAddon content classes.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?(com\.arturgpt\.skufaddon\.[^;\s]+);", re.MULTILINE)

_GLOBAL_ALLOWED_EXACT = {
    "com.arturgpt.skufaddon.SkufAddon",
    "com.arturgpt.skufaddon.client.render.OreRevealRenderer",
}
_GLOBAL_ALLOWED_PREFIXES = (
    "com.arturgpt.skufaddon.observer.",
    "com.arturgpt.skufaddon.client.observer.",
)
_LEGACY_ALLOWLIST: dict[str, set[str]] = {
    "observer/ObserverGuideContext.java": {
        "com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic",
    },
    "observer/SkyExecutor.java": {
        "com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic",
    },
    "client/observer/VoiceClient.java": {
        "com.arturgpt.skufaddon.common.data.SkufSounds",
    },
}


def find_boundary_violations(java_root: Path) -> list[str]:
    """Return human-readable violations for non-allowlisted imports inside observer packages."""
    violations: list[str] = []
    for sub in ("observer", "client/observer"):
        sub_dir = java_root / sub
        if not sub_dir.exists():
            continue
        for path in sorted(sub_dir.rglob("*.java")):
            rel = path.relative_to(java_root).as_posix()
            legacy_ok = _LEGACY_ALLOWLIST.get(rel, set())
            text = path.read_text(encoding="utf-8")
            for match in _IMPORT_RE.finditer(text):
                imp = match.group(1)
                if imp in _GLOBAL_ALLOWED_EXACT or imp in legacy_ok:
                    continue
                if imp.startswith(_GLOBAL_ALLOWED_PREFIXES):
                    continue
                violations.append(f"{rel}: forbidden import '{imp}'")
    return violations


def test_observer_boundary_on_repo_sources() -> None:
    java_root = Path(__file__).resolve().parents[2] / "src" / "main" / "java" / "com" / "arturgpt" / "skufaddon"
    if not java_root.exists():
        pytest.skip("Java sources not present (standalone observer-service image)")
    violations = find_boundary_violations(java_root)
    assert not violations, (
        "Dependency direction must stay skufaddon -> observer (pass hooks/events instead of importing "
        "common.* inside observer/ or client/observer/):\n" + "\n".join(violations)
    )


def test_observer_boundary_detector_flags_new_common_imports(tmp_path: Path) -> None:
    obs = tmp_path / "observer"
    obs.mkdir(parents=True)
    (obs / "Clean.java").write_text(
        "import com.arturgpt.skufaddon.SkufAddon;\n"
        "import com.arturgpt.skufaddon.observer.ObserverEvents;\n"
        "import com.arturgpt.skufaddon.client.observer.VoiceClient;\n"
        "import com.arturgpt.skufaddon.client.render.OreRevealRenderer;\n",
        encoding="utf-8",
    )
    (obs / "Leaky.java").write_text(
        "import com.arturgpt.skufaddon.common.machine.SomeNewMachine;\n"
        "import static com.arturgpt.skufaddon.common.data.SkufSounds.BOGA_VOICE;\n",
        encoding="utf-8",
    )
    (obs / "SkyExecutor.java").write_text(
        "import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;\n",
        encoding="utf-8",
    )
    violations = find_boundary_violations(tmp_path)
    assert len(violations) == 2
    assert "SomeNewMachine" in violations[0]
    assert "SkufSounds.BOGA_VOICE" in violations[1]
