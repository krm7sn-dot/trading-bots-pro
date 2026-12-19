import asyncio
from types import SimpleNamespace
import pytest
from unified_bot.application import _start_engines


class PartialEngine:
    def __init__(self, label, events, should_fail=False):
        self.label = label
        self.events = events
        self.should_fail = should_fail
        self.allocated = False

    async def post_init(self, app):
        self.allocated = True
        self.events.append(f'{self.label}:init')
        if self.should_fail:
            raise RuntimeError('synthetic setup failure')

    async def post_shutdown(self, app):
        self.allocated = False
        self.events.append(f'{self.label}:shutdown')


def test_partial_second_engine_startup_is_fully_rolled_back():
    events = []
    gold = PartialEngine('gold', events)
    forex = PartialEngine('forex', events, should_fail=True)

    with pytest.raises(RuntimeError, match='synthetic setup failure'):
        asyncio.run(_start_engines(object(), SimpleNamespace(gold=gold, forex=forex)))

    assert not gold.allocated and not forex.allocated
    assert events == [
        'gold:init', 'forex:init', 'forex:shutdown', 'gold:shutdown',
    ]
