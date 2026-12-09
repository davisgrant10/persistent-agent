"""Exercise automatic personal background schedules and delivery."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableLambda

from dreaming import DREAM_PROMPT, DREAMING
from heartbeat import HEARTBEAT, HEARTBEAT_PROMPT
from middleware.per_user_schedules import PerUserSchedulesMiddleware

ensure_personal_schedules = PerUserSchedulesMiddleware(schedules=[HEARTBEAT, DREAMING])


class Schedules:
    def __init__(self):
        self.items = {}

    async def create(self, *, key, if_exists, **kwargs):
        assert if_exists == "do_nothing"
        await asyncio.sleep(0)
        return self.items.setdefault(key, {"id": key, **kwargs})


def runtime(channel=None, *, kind="person", user="alice", schedules=None):
    return SimpleNamespace(
        server_info=SimpleNamespace(principal=SimpleNamespace(kind=kind, id=user)),
        thread=SimpleNamespace(origin=channel),
        schedules=schedules if schedules is not None else Schedules(),
    )


DM = {
    "name": "slack",
    "provider": "slack",
    "transport": "trigger_server",
    "source_thread_key": "slack:v1:T123:A123:D123:0",
    "raw_event": {"channel_type": "im"},
    "target": {"address": {"conversation_id": "D123", "thread_id": "1.0"}},
}


class HeartbeatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.route = patch(
            "tools.owner.current_run_thread", side_effect=lambda r, _: r.thread
        )
        self.route.start()
        self.addCleanup(self.route.stop)

    async def run_hook(self, value, *, scheduled=False):
        async def invoke(state):
            return await ensure_personal_schedules.abefore_agent(state, value)

        return await RunnableLambda(invoke).ainvoke(
            {"messages": []},
            config={
                "configurable": {
                    "thread_id": "alice-dm-thread",
                    "langgraph_auth_user": {"mda_scheduled_run": scheduled},
                },
                "metadata": {"mda_managed": scheduled},
            },
        )

    async def test_first_dm_and_concurrent_repeats_create_one_of_each_schedule(self):
        value = runtime(DM)
        await asyncio.gather(*(self.run_hook(value) for _ in range(8)))
        self.assertEqual(
            value.schedules.items,
            {
                key: {
                    "id": key,
                    "owner": {"type": "user"},
                    "cron": cron,
                    "timezone": timezone,
                    "new_thread": key != "heartbeat",
                    "prompt": prompt,
                }
                for key, cron, timezone, prompt in [
                    ("heartbeat", "0 * * * *", "UTC", HEARTBEAT_PROMPT),
                    ("dreaming", "0 2 * * *", "America/Los_Angeles", DREAM_PROMPT),
                ]
            },
        )

    async def test_shared_missing_and_service_contexts_do_not_access_schedules(self):
        for channel, kind in [
            (None, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "channel"}}, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "group"}}, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "mpim"}}, "person"),
            ({"provider": "slack"}, "person"),
            (DM, "service"),
        ]:
            with self.subTest(channel=channel, kind=kind):
                schedules = SimpleNamespace(create=AsyncMock())
                await self.run_hook(runtime(channel, kind=kind, schedules=schedules))
                schedules.create.assert_not_awaited()
        value = runtime(DM)
        value.server_info = None
        await self.run_hook(value)
        self.assertEqual(value.schedules.items, {})

    async def test_scheduled_or_noncanonical_dm_cannot_create_schedules(self):
        for channel, scheduled in [
            (DM, True),
            ({**DM, "source_thread_key": "slack:v1:T123:A123:D123:1.0"}, True),
            ({**DM, "source_thread_key": "slack:v1:T123:A123:D123:1.0"}, False),
        ]:
            with self.subTest(channel=channel, scheduled=scheduled):
                schedules = SimpleNamespace(create=AsyncMock())
                await self.run_hook(
                    runtime(channel, schedules=schedules), scheduled=scheduled
                )
                schedules.create.assert_not_awaited()

    async def test_each_person_gets_their_own_schedules(self):
        alice, bob = runtime(DM), runtime(DM, user="bob")
        await asyncio.gather(self.run_hook(alice), self.run_hook(bob))
        self.assertEqual(len(alice.schedules.items), 2)
        self.assertEqual(len(bob.schedules.items), 2)
