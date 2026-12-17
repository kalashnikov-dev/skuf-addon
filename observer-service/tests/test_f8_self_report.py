"""TDD tests for Slice 4: F8 self-reports on Bog A & custom_reason handling."""

from __future__ import annotations

from app.bog_a import format_game_event
from app.dossier import PlayerDossierStore
from app.persona_state import MoodEngine


def test_format_game_event_self_report_and_custom_reason() -> None:
    text, mentioned = format_game_event(
        "player_report",
        "Dev",
        {
            "reporter": "Dev",
            "target": "Бог А",
            "self_report": True,
            "reasons": ["Испортил вайб в сауне"],
            "custom_reason": "достал со снегом и дотой",
            "reporter_sent_total": 3,
            "target_received_total": 1,
        },
    )
    assert "ЖАЛОБА НА ТЕБЯ В F8" in text
    assert "Dev" in text
    assert "Испортил вайб в сауне" in text
    assert "достал со снегом и дотой" in text
    assert mentioned == ["Dev"]


def test_format_game_event_player_report_custom_only() -> None:
    text, mentioned = format_game_event(
        "player_report",
        "Dev",
        {
            "reporter": "Dev",
            "target": "Arsen",
            "self_report": False,
            "reasons": [],
            "custom_reason": "украл сталь из сундука",
        },
    )
    assert "Arsen" in text
    assert "украл сталь из сундука" in text
    assert "без причины" not in text
    assert set(mentioned) == {"Dev", "Arsen"}


def test_mood_engine_self_report_hits_harder_and_escalates() -> None:
    mood = MoodEngine(persist_path=None)
    mood.state.current = "ugar"
    mood.state.intensity = 0.50

    self_ev = [
        {
            "player": "Dev",
            "type": "player_report",
            "payload": {"reporter": "Dev", "target": "Бог А", "self_report": True},
        }
    ]
    mood.on_events(self_ev)
    assert mood.state.current == "no_sweat"
    assert mood.state.intensity >= 0.80

    # Repeated self-report pushes Arthur from 'no_sweat' denial into heated 'pot'
    mood.on_events(self_ev)
    assert mood.state.current == "pot"


def test_dossier_skips_bog_a_target_and_tracks_custom_reason() -> None:
    store = PlayerDossierStore(persist_path=None)
    store.record_events(
        [
            {
                "player": "Dev",
                "type": "player_report",
                "payload": {
                    "reporter": "Dev",
                    "target": "Бог А",
                    "self_report": True,
                    "custom_reason": "слишком душный",
                },
            },
            {
                "player": "Dev",
                "type": "player_report",
                "payload": {
                    "reporter": "Dev",
                    "target": "Arsen",
                    "self_report": False,
                    "reasons": [],
                    "custom_reason": "сломал кабель",
                },
            },
        ]
    )
    by_name = {row["name"]: row for row in store.summary(limit=10)}
    assert "Бог А" not in by_name
    assert by_name["Dev"]["reports_sent"] == 2
    assert by_name["Arsen"]["reports_received"] == 1
    assert store.format_for_players(["Arsen"])
    assert "сломал кабель" in store.format_for_players(["Arsen"])
