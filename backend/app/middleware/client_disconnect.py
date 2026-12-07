"""Stop the ClickHouse reads of a GET request whose client has gone away.

A search the browser has given up on (a newer one replaced it) would otherwise keep
ClickHouse busy to its end. uvicorn does not cancel a request whose client has gone: it only
answers the app's next ``receive`` with ``http.disconnect``, and a GET endpoint never calls
``receive``. So this middleware calls it on the request's behalf, beside the app, and hands
the messages on to the app one at a time. When the client goes before the response has been
sent, the request's ClickHouse reads are killed (``core.clickhouse.RequestReads``); the read
the endpoint waits on raises ``ClientGone``, answered 499 and audited as such.

Only GET requests are watched: a request that changes something runs to its end.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..core.clickhouse import RequestReads, request_reads


class _Messages:
    """The request's messages, read beside the app and handed on one at a time (a GET body
    is one message, so at most that one waits here)."""

    def __init__(self, receive: Receive, reads: RequestReads) -> None:
        self._receive = receive
        self._reads = reads
        self._waiting: asyncio.Queue[Message] = asyncio.Queue(maxsize=1)
        self._client_gone = False

    async def watch(self) -> None:
        while (message := await self._receive())["type"] != "http.disconnect":
            await self._waiting.put(message)
        self._client_gone = True
        await self._reads.client_left()
        await self._waiting.put(message)

    async def receive(self) -> Message:
        if self._client_gone and self._waiting.empty():
            return {"type": "http.disconnect"}
        return await self._waiting.get()


class ClientDisconnectMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "GET":
            await self.app(scope, receive, send)
            return
        with request_reads() as reads:
            messages = _Messages(receive, reads)
            watcher = asyncio.create_task(messages.watch())

            async def answer(message: Message) -> None:
                # Settled before it is sent: uvicorn answers ``receive`` with a disconnect
                # once the response is complete, and the background tasks run after it.
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    reads.settle()
                await send(message)

            try:
                await self.app(scope, messages.receive, answer)
            finally:
                reads.settle()
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
