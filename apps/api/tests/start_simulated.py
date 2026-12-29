"""Starts one real process of the product with nobody outside reachable. For tests only.

Usage: SIMULATED_HOSTS='{"api.razorpay.com": 9001}' python -m tests.start_simulated MODULE ARGS

Requests to a listed host go to that port on this computer, or to another container of the demo when
the value is a text like "razorpay:9001". Every other host is refused. The product itself has no
setting that sends Razorpay's requests somewhere else, and must not get one.
"""

import json
import os
import runpy
import sys
from typing import Any

import httpx2

HOSTS: dict[str, int | str] = json.loads(os.environ["SIMULATED_HOSTS"])
HERE = {"127.0.0.1", "localhost"}


def stand_in(name: str) -> tuple[str, int]:
    host, _, port = str(HOSTS[name]).rpartition(":")
    return host or "127.0.0.1", int(port)


class OnlyHere(httpx2.AsyncHTTPTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host in HOSTS:
            host, port = stand_in(request.url.host)
            request.url = request.url.copy_with(scheme="http", host=host, port=port)
        elif request.url.host not in HERE:
            raise httpx2.ConnectError("A simulated run reaches nobody outside", request=request)
        return await super().handle_async_request(request)


class Client(httpx2.AsyncClient):
    def __init__(self, **options: Any) -> None:
        if options.get("transport") is None:
            options["transport"] = OnlyHere()
        super().__init__(**options)


if __name__ == "__main__":
    httpx2.AsyncClient = Client  # type: ignore[misc]
    sys.argv = sys.argv[1:]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
