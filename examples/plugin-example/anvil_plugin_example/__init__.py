"""Example Anvil plugin — one grader and two alert channels.

Nothing here imports from `anvil_worker`. That is the point of the contract: a
plugin implements a duck-typed protocol (a `name`, and a `grade` or `send`
coroutine) and the worker discovers it through entry points, so a plugin does not
depend on Anvil's internals and cannot be broken by them being refactored.

See `PLUGINS.md` at the repo root for the author guide.
"""

from .channel import SlackChannel
from .discord import DiscordChannel
from .grader import WordCountBounds
from .pagerduty import PagerDutyChannel

__all__ = ["WordCountBounds", "SlackChannel", "DiscordChannel", "PagerDutyChannel"]
__version__ = "0.1.0"
