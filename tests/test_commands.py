from __future__ import annotations

import pytest

from moon_gift.commands import render_template, validate_command
from moon_gift.errors import CommandError


@pytest.mark.parametrize(
    "command",
    [
        "give @p apple 1",
        "summon cow 0 64 0",
        "say hello",
        "title @p title {\"text\":\"Hi\"}",
        "execute as @p run give @p diamond 1",
        "weather clear",
    ],
)
def test_safe_commands_pass(command):
    assert validate_command(command) == command


@pytest.mark.parametrize(
    "command",
    [
        "stop",
        "op player",
        "ban player",
        "give @p apple 1\nstop",
        "unknowncmd stuff",
        "execute as @p run stop",
        "execute as @p run op player",
        "give @p apple 1\x00",
        "/",
        "say " + "a" * 300,
    ],
)
def test_dangerous_or_invalid_commands_rejected(command):
    with pytest.raises(CommandError):
        validate_command(command)


def test_render_template_placeholders():
    rendered = render_template(
        "give {player} apple {amount}",
        {"player": "@p", "amount": 3},
    )
    assert rendered == "give @p apple 3"


def test_render_template_rejects_unknown_placeholder():
    with pytest.raises(CommandError):
        render_template("give @p apple {unknown}", {})


def test_render_template_rejects_injection_through_values():
    with pytest.raises(CommandError):
        render_template("say {username}", {"username": "user\nop hacker"})
