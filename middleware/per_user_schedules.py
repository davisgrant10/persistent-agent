"""Per-user schedules, created just in time on each person's Slack DM."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState
from langgraph.config import get_config
from managed_deepagents import ManagedRuntime
from typing_extensions import override

from slack_conversation import continuous_dm, is_trusted_schedule_delivery_run
from tools import owner as ownership

USER = {"type": "user"}


@dataclass(frozen=True)
class PersonalSchedule:
    """A schedule every person gets.

    Attributes:
        key: Identifies the schedule; each person has one per key.
        cron: Standard 5-field cron expression.
        timezone: IANA timezone the cron runs in.
        prompt: What each run is asked to do.
        new_thread: Start a new thread each run instead of continuing the DM.
    """

    key: str
    cron: str
    timezone: str
    prompt: str
    new_thread: bool = False


class PerUserSchedulesMiddleware(AgentMiddleware):
    """Gives each person their own copy of a set of schedules.

    Before the model runs on a person's one-on-one Slack DM, this middleware makes
    sure they have exactly one of each schedule: it creates any that are missing,
    owned by that person so each run has their memory and apps. Existing schedules
    are left as they are, including paused ones. Channels, group DMs, scheduled runs
    and runs without a person are skipped.

    Schedules are created just in time because they must run as their person, whose
    identity is only available on that person's own request.

    Async only: the schedules API is async.

    Example:
        ```python
        from managed_deepagents import define_deep_agent

        from middleware.per_user_schedules import (
            PersonalSchedule,
            PerUserSchedulesMiddleware,
        )

        heartbeat = PersonalSchedule("heartbeat", "0 * * * *", "UTC", "Check on goals.")

        agent = define_deep_agent(
            name="assistant",
            middleware=[PerUserSchedulesMiddleware(schedules=[heartbeat])],
        )
        ```
    """

    def __init__(self, *, schedules: Sequence[PersonalSchedule]) -> None:
        """Initialize the per-user schedules middleware.

        Args:
            schedules: The schedules every person gets. Keys must be unique.

        Raises:
            ValueError: If `schedules` is empty or two share a key.
        """
        super().__init__()
        if not schedules:
            msg = "At least one schedule must be specified"
            raise ValueError(msg)
        keys = [schedule.key for schedule in schedules]
        if len(set(keys)) != len(keys):
            msg = f"Schedule keys must be unique, got: {keys}"
            raise ValueError(msg)
        self.schedules = tuple(schedules)

    @override
    async def abefore_agent(
        self, state: AgentState, runtime: ManagedRuntime
    ) -> dict[str, Any] | None:
        """Create this person's missing schedules.

        Args:
            state: The current agent state. Unused.
            runtime: The managed runtime, for the caller and the schedules API.

        Returns:
            `None`: the agent state is unchanged.
        """
        if not _persons_dm(runtime):
            return None
        for schedule in self.schedules:
            await runtime.schedules.create(
                owner=USER,
                cron=schedule.cron,
                timezone=schedule.timezone,
                new_thread=schedule.new_thread,
                prompt=schedule.prompt,
                key=schedule.key,
                if_exists="do_nothing",
            )
        return None


def _persons_dm(runtime: ManagedRuntime) -> bool:
    """Whether this run is a person talking in their own DM."""
    person = runtime.server_info.principal if runtime.server_info else None
    if person is None or person.kind != "person" or not ownership.private(runtime):
        return False
    config = get_config()
    configurable = config.get("configurable") or {}
    if is_trusted_schedule_delivery_run(configurable, config.get("metadata")):
        return False  # a scheduled run, not the person
    if not configurable.get("thread_id"):
        return False
    origin = ownership.current_run_thread(runtime, configurable).origin
    return continuous_dm(origin) is not None
