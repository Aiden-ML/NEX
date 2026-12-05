"""Local TCP fault link for disposable Redis and HTTP dependency verifiers."""

import asyncio
from urllib.parse import urlsplit, urlunsplit


class LocalTcpLink:
    """Relay a loopback endpoint and cut client access while it stays running."""

    def __init__(self, url: str) -> None:
        self.target = urlsplit(url)
        self.default_port = {"http": 80, "redis": 6379}.get(self.target.scheme)
        if self.default_port is None or self.target.hostname not in {
            "127.0.0.1",
            "localhost",
        }:
            raise ValueError("A disposable loopback HTTP or Redis link is required")
        self.clients: set[asyncio.StreamWriter] = set()
        self.is_connected = True

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        netloc = self.target.netloc.rsplit("@", 1)
        netloc[-1] = f"127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        self.url = urlunsplit(self.target._replace(netloc="@".join(netloc)))
        return self

    async def __aexit__(self, *_):
        self.disconnect()
        self.server.close()
        await self.server.wait_closed()

    def disconnect(self) -> None:
        """Close active sockets and reject new connections on this loop."""
        self.is_connected = False
        for client in self.clients:
            client.close()

    def reconnect(self) -> None:
        """Allow new connections to the same dependency."""
        self.is_connected = True

    async def _accept(self, reader, client):
        self.clients.add(client)
        try:
            if not self.is_connected:
                return
            remote_reader, remote_writer = await asyncio.open_connection(
                self.target.hostname, self.target.port or self.default_port
            )
            try:
                async with asyncio.TaskGroup() as pipes:
                    pipes.create_task(self._pipe(reader, remote_writer))
                    pipes.create_task(self._pipe(remote_reader, client))
            finally:
                remote_writer.close()
        except OSError:
            pass
        finally:
            self.clients.discard(client)
            client.close()

    @staticmethod
    async def _pipe(reader, writer):
        try:
            while block := await reader.read(32_768):
                writer.write(block)
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
