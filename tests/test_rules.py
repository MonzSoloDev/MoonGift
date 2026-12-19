from __future__ import annotations

from moon_gift.errors import CommandError, NotFoundError
from moon_gift.models import GiftEvent, Rule
from moon_gift.rules import RuleEngine, TokenBucket


def test_store_crud(rule_store):
    rule = rule_store.create(Rule(gift_name="Rose", command="give @p rose 1"))
    assert len(rule_store.list()) == 1
    updated = rule_store.update(rule.id, {"command": "give @p apple 2", "multiplier": 2})
    assert updated.multiplier == 2
    assert updated.id == rule.id
    assert rule_store.toggle(rule.id).enabled is False
    rule_store.delete(rule.id)
    assert rule_store.list() == []


def test_store_rejects_invalid_command(rule_store):
    with __import__("pytest").raises(CommandError):
        rule_store.create(Rule(gift_name="Rose", command="stop"))


def test_store_unknown_rule_raises(rule_store):
    with __import__("pytest").raises(NotFoundError):
        rule_store.delete("missing")


def test_match_by_name_and_placeholder_amount(rules):
    event = GiftEvent(gift_name="heart me", gift_id=999, diamond_count=5, repeat_count=2)
    assert rules.match(event) == ["give @p apple 10"]  # 5 * 1 * 2


def test_match_by_gift_id_when_name_differs(rule_store):
    rule_store.create(Rule(gift_id=123, command="say {gift} {diamond}"))
    engine = RuleEngine(rule_store)
    event = GiftEvent(gift_name="Other", gift_id=123, diamond_count=7)
    assert engine.match(event) == ["say Other 7"]


def test_disabled_rule_not_matched(rule_store):
    rule_store.create(Rule(gift_name="Rose", command="give @p rose 1", enabled=False))
    assert RuleEngine(rule_store).match(GiftEvent(gift_name="Rose")) == []


def test_cooldown_blocks_second_execution(rule_store):
    now = [0.0]
    rule_store.create(Rule(gift_name="Rose", command="give @p rose 1", cooldown_seconds=10))
    engine = RuleEngine(rule_store, clock=lambda: now[0])
    event = GiftEvent(gift_name="Rose")
    assert engine.match(event) == ["give @p rose 1"]
    now[0] = 5
    assert engine.match(event) == []
    now[0] = 11
    assert engine.match(event) == ["give @p rose 1"]


def test_min_quantity(rule_store):
    rule_store.create(Rule(gift_name="Rose", command="give @p rose 1", min_quantity=5))
    engine = RuleEngine(rule_store)
    assert engine.match(GiftEvent(gift_name="Rose", repeat_count=4)) == []
    assert engine.match(GiftEvent(gift_name="Rose", repeat_count=5)) == ["give @p rose 1"]


def test_rate_limit_blocks_commands(rule_store):
    now = [0.0]
    rule_store.create(Rule(gift_name="Rose", command="give @p rose 1"))
    engine = RuleEngine(
        rule_store,
        rate_limit_per_second=1,
        clock=lambda: now[0],
    )
    event = GiftEvent(gift_name="Rose")
    assert engine.match(event) == ["give @p rose 1"]
    assert engine.match(event) == []  # bucket empty at same time
    now[0] = 1.0
    assert engine.match(event) == ["give @p rose 1"]


def test_token_bucket():
    now = [0.0]
    bucket = TokenBucket(2, burst=2, clock=lambda: now[0])
    assert bucket.allow() is True
    assert bucket.allow() is True
    assert bucket.allow() is False
    now[0] = 0.5
    assert bucket.allow() is True
