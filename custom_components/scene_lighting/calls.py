"""The one path for every service call the integration issues.

Paddle handlers and the bathroom remote treat a state change with no parent
context as a physical press (design rules 6 and 14). Each call therefore
carries a child context: the caller's context as parent when there is one,
otherwise a fresh root context minted for this call.

The integration remembers each context it minted for a short while, so its
own listeners can tell its paints from anyone else's change.
"""

from __future__ import annotations

import time
from typing import Any

from homeassistant.core import Context, HomeAssistant, ServiceResponse

from .decisions import note_call

DATA_ISSUED = "scene_lighting_issued_contexts"
ISSUED_TTL = 60.0


def child_context(parent: Context | None) -> Context:
    """A context whose `parent_id` is never empty. The user id carries over."""
    if parent is None:
        parent = Context()
    return Context(user_id=parent.user_id, parent_id=parent.id)


def _issued(hass: HomeAssistant) -> dict[str, float]:
    return hass.data.setdefault(DATA_ISSUED, {})


def remember(hass: HomeAssistant, context: Context) -> None:
    """Note a context the integration issued, and forget expired ones."""
    issued = _issued(hass)
    now = time.monotonic()
    for key in [k for k, t in issued.items() if now - t > ISSUED_TTL]:
        del issued[key]
    issued[context.id] = now


def is_ours(hass: HomeAssistant, context: Context | None) -> bool:
    """The context, or its parent, is one the integration issued."""
    if context is None:
        return False
    issued = _issued(hass)
    return context.id in issued or (context.parent_id is not None and context.parent_id in issued)


async def async_call(
    hass: HomeAssistant,
    domain: str,
    service: str,
    data: dict[str, Any] | None = None,
    *,
    parent: Context | None,
    target: dict[str, Any] | None = None,
    blocking: bool = True,
    return_response: bool = False,
) -> ServiceResponse:
    """Call a service under a child context of `parent`, and note it in the running decision."""
    note_call(domain, service, data, target)
    context = child_context(parent)
    remember(hass, context)
    return await hass.services.async_call(
        domain,
        service,
        data,
        blocking=blocking,
        context=context,
        target=target,
        return_response=return_response,
    )
