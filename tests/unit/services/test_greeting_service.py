"""Greeting text/icons, name formatting and actual local cache behavior."""

from unittest.mock import patch

import pytest

from app.extensions import cache
from app.services.greeting_service import GreetingService


@pytest.fixture
def greeting_cache(app):
    cache.init_app(app, config={"CACHE_TYPE": "SimpleCache"})
    yield
    cache.clear()


def test_all_hours_select_exact_greeting_and_icon(app):
    # Cover period boundaries and the wrap past midnight through public methods.
    with app.test_request_context():
        for hour in range(24):
            if 6 <= hour < 12:
                period, text, image, alt = (
                    "morning",
                    "Bom dia",
                    "sun-icon.png",
                    "Sun Icon",
                )
            elif 12 <= hour < 18:
                period, text, image, alt = (
                    "afternoon",
                    "Boa tarde",
                    "sun-clouds-icon.png",
                    "Sun with Clouds Icon",
                )
            else:
                period, text, image, alt = (
                    "night",
                    "Boa noite",
                    "moon-icon.png",
                    "Moon Icon",
                )
            with patch("app.services.greeting_service.datetime") as clock:
                clock.now.return_value.hour = hour
                assert GreetingService.get_current_time_period() == period, hour
                assert GreetingService.get_time_based_greeting() == text, hour
                assert GreetingService.get_time_based_icon() == {
                    "src": f"/static/images/greetings/{image}",
                    "alt": alt,
                }, hour


def test_first_name_is_the_stored_first_word_and_is_not_capitalized_again():
    for name, expected in [
        (None, "Usuário"),
        ("", "Usuário"),
        ("   ", "Usuário"),
        ("João Silva", "João"),
        ("  Maria Santos ", "Maria"),
        ("D'Ávila Souza", "D'Ávila"),
        ("D\u2019Ávila Souza", "D\u2019Ávila"),
        ("Ana-Maria da Silva", "Ana-Maria"),
        ("Ângela", "Ângela"),
    ]:
        assert GreetingService.format_first_name(name) == expected


def test_cache_reuses_the_same_name_without_mixing_users(greeting_cache):
    with patch.object(
        GreetingService, "get_current_time_period", return_value="morning"
    ):
        with patch.object(
            GreetingService,
            "get_time_based_greeting",
            wraps=GreetingService.get_time_based_greeting,
        ) as calculate:
            with patch.object(
                GreetingService,
                "get_time_based_icon",
                wraps=GreetingService.get_time_based_icon,
            ) as calculate_icon:
                for _ in range(2):
                    assert (
                        GreetingService.get_cached_greeting("Maria Santos")
                        == "Bom dia, Maria!"
                    )
                    assert GreetingService.get_cached_icon() == {
                        "src": "/static/images/greetings/sun-icon.png",
                        "alt": "Sun Icon",
                    }
                assert calculate.call_count == 1
                assert calculate_icon.call_count == 1
                assert (
                    GreetingService.get_cached_greeting("João Silva")
                    == "Bom dia, João!"
                )
                assert calculate.call_count == 2


def test_cache_failure_falls_back_to_real_greeting_and_icon():
    with patch.object(
        GreetingService,
        "_get_cached_greeting_impl",
        side_effect=RuntimeError("Cache unavailable"),
    ):
        with patch.object(
            GreetingService,
            "_get_cached_icon_impl",
            side_effect=RuntimeError("Cache unavailable"),
        ):
            with patch.object(
                GreetingService, "get_current_time_period", return_value="night"
            ):
                assert GreetingService.get_cached_greeting("João Silva") == "Boa noite, João!"
                assert GreetingService.get_cached_icon() == {
                    "src": "/static/images/greetings/moon-icon.png",
                    "alt": "Moon Icon",
                }
