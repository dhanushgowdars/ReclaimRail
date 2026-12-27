"""Starts one real process of the product with nobody outside reachable. For tests only.

Usage: SIMULATED_HOSTS='{"api.razorpay.com": 9001}' python -m tests.start_simulated MODULE ARGS

Requests to a listed host go to that port on this computer. Every other host is refused. The product
itself has no setting that sends Razorpay's requests somewhere else, and must not get one.
"""

import json
import os
import runpy
import sys
from typing import Any

import httpx2

HOSTS: dict[str, int] = json.loads(os.environ["SIMULATED_HOSTS"])
HERE = {"127.0.0.1", "localhost"}


class OnlyHere(httpx2.AsyncHTTPTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host in HOSTS:
            request.url = request.url.copy_with(
                scheme="http", host="127.0.0.1", port=HOSTS[request.url.host]
            )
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
