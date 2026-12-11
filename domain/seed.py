"""Install stable fixtures and replay the actual command handlers."""
import json
from pathlib import Path

from domain import tours, instruments, cases, preferences, recommendations, shifts

DATA = Path(__file__).resolve().parents[1] / "fixtures" / "desk.json"
MODULES = {
    'tours': tours,
    'instruments': instruments,
    'cases': cases,
    'preferences': preferences,
    'recommendations': recommendations,
}


def samples():
    return json.loads(DATA.read_text(encoding="utf-8"))


def seed(conn):
    source = samples()
    for key, module in MODULES.items():
        record = source[key]
        if module.current(conn, record["ref"]) is None:
            module.apply(conn, record, "operator")
    shift_spec = source.get("shifts") or source.get("shift")
    shift_result = shifts.seed_fixture(conn, shift_spec) if shift_spec else None
    return {
        "examples": len(MODULES),
        "desk": 'rec-7',
        "shift": shift_result["shift"] if shift_result else None,
        "shift_allowance": shift_result["allowance"] if shift_result else None,
    }


def demo(conn):
    source = samples()
    target = source['recommendations']["ref"]
    clean = recommendations.inspect(conn, {"ref": target}, "viewer")
    changed = {**source['recommendations'], **{'approved': False}, "ref": "correction-example"}
    dirty = recommendations.apply(conn, changed, "operator")
    reference = source['tours']["ref"]
    stop = tours.withdraw(conn, {"ref": reference, "expected_revision": 1, "reason": "source change"}, "admin")
    now = recommendations.inspect(conn, {"ref": target}, "viewer")
    shift_story = shifts.story_replay(conn, source.get("shifts") or source.get("shift"))
    return {
        "result": clean,
        "dirty": dirty,
        "source_revision": stop,
        "current_view": now,
        "shift_story": shift_story,
    }
