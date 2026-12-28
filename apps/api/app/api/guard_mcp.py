"""The guard for agents that speak MCP: POST /guard/mcp, one server for each shop.

The shop is the one whose secret stands in ``Authorization: Bearer ...``. No argument can name
another. Each request stands alone: there are no sessions, no streams and nothing to resume.
"""

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final

from fastapi import FastAPI
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    TextContent,
    Tool,
    ToolAnnotations,
)
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.core.config import Settings
from app.mcp_guard import TOOLS, GuardTools
from app.services.guard_runtime import GuardBusyError, GuardDoor, GuardRuntime, guard_door

MCP_PATH: Final = "/guard/mcp"
# A question is a few hundred bytes.
MOST_BYTES: Final = 64 * 1024
INSTRUCTIONS: Final = (
    "Ask may_i_collect right before you charge a customer or send a payment link or reminder. "
    "Go on only after 'allow', before valid_until, and on the order in safe_route. Everything "
    "else, also an error or no answer, means that you may not collect. An 'allow' does not "
    "replace the checks of your own payment system."
)


def _tools() -> list[Tool]:
    return [
        Tool(
            name=item.name,
            description=item.description,
            input_schema=item.input_schema,
            annotations=ToolAnnotations.model_validate(item.annotations),
        )
        for item in TOOLS
    ]


def server_of(
    tools: GuardTools,
    *,
    account_id: str,
    door: GuardDoor,
    over_the_limit: Callable[[], Awaitable[int | None]],
) -> Server[dict[str, Any]]:
    """The four tools of one shop."""

    async def result_of(params: CallToolRequestParams) -> dict[str, object]:
        try:
            async with door.enter(account_id):
                wait = await over_the_limit()
                if wait is None:
                    return await tools.call(params.name, params.arguments)
        except GuardBusyError:
            return {"available": False, "reason": "too_many_at_once", "try_again_in_seconds": 1}
        return {
            "available": False,
            "reason": "too_many_questions_today",
            "try_again_in_seconds": wait,
        }

    async def list_tools(_: object, __: object) -> ListToolsResult:
        return ListToolsResult(tools=_tools())

    async def call_tool(_: object, params: CallToolRequestParams) -> CallToolResult:
        result = await result_of(params)
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(result))],
            structured_content=result,
            # An agent that reads only this flag must not take a missing answer for a good one.
            is_error=result.get("available") is False,
        )

    return Server(
        "reclaimrail-collect-guard",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


class GuardMcp:
    """The address. It checks the secret first and hands the request to the server of that shop."""

    def __init__(
        self, settings: Settings, runtime: GuardRuntime, *, door: GuardDoor | None = None
    ) -> None:
        door = door or guard_door()
        self._tokens = {
            account: token.get_secret_value().encode()
            for account, token in settings.collect_guard_mcp_tokens.items()
        }
        security = TransportSecuritySettings(allowed_hosts=list(settings.collect_guard_mcp_hosts))
        self._shops: Mapping[str, StreamableHTTPSessionManager] = {
            account: StreamableHTTPSessionManager(
                server_of(
                    GuardTools(
                        account,
                        guard=runtime.guard,
                        facts=runtime.facts,
                        session_factory=runtime.session_factory,
                        clock=runtime.clock,
                    ),
                    account_id=account,
                    door=door,
                    over_the_limit=lambda account=account: runtime.over_the_limit(account),  # type: ignore[misc]
                ),
                json_response=True,
                stateless=True,
                security_settings=security,
                max_request_body_size=MOST_BYTES,
            )
            for account in self._tokens
        }

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for manager in self._shops.values():
                await stack.enter_async_context(manager.run())
            yield

    def shop_of(self, authorization: list[str]) -> str | None:
        """Every secret is compared, so the time says nothing about which one was close."""
        given = authorization[0].split(" ") if len(authorization) == 1 else []
        if len(given) != 2 or given[0].lower() != "bearer":
            return None
        token = given[1].encode()
        found = [name for name, own in self._tokens.items() if secrets.compare_digest(own, token)]
        return found[0] if len(found) == 1 else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        account = self.shop_of(request.headers.getlist("authorization"))
        if account is None:
            await JSONResponse(
                {"detail": "The secret of the shop is missing or wrong"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)
            return
        await self._shops[account].handle_request(scope, receive, send)


def guard_mcp(settings: Settings) -> GuardMcp:
    """Only made when the switch is on. Without it the address does not exist."""
    return GuardMcp(settings, GuardRuntime.of(settings))


def join(application: FastAPI, address: GuardMcp) -> None:
    application.router.routes.append(Route(MCP_PATH, endpoint=address, include_in_schema=False))
