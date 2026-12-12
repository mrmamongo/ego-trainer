"""Релей учебного стенда. Все подключения остаются на loopback."""

import argparse
import asyncio
from dataclasses import dataclass
from secrets import token_hex

from proxy import LOOPBACK, close_writer, duplex


StreamPair = tuple[asyncio.StreamReader, asyncio.StreamWriter]


def claim_session(waiting: dict[str, int], session_id: str, generation: int) -> tuple[bool, dict[str, int]]:
    remaining = waiting.copy()
    if remaining.get(session_id) != generation:
        return False, remaining
    del remaining[session_id]
    return True, remaining


def detach_generation(sessions: dict[str, int], generation: int) -> tuple[list[str], dict[str, int]]:
    removed = sorted(key for key, owner in sessions.items() if owner == generation)
    remaining = {key: owner for key, owner in sessions.items() if owner != generation}
    return removed, remaining


@dataclass
class Session:
    generation: int
    client: asyncio.StreamWriter
    peer: asyncio.Future[StreamPair]


class Relay:
    def __init__(self) -> None:
        self.control: asyncio.StreamWriter | None = None
        self.generation = 0
        self.waiting: dict[str, int] = {}
        self.sessions: dict[str, Session] = {}

    async def connected_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        control = self.control
        if control is None or control.is_closing():
            await close_writer(writer)
            return
        session_id = token_hex(16)
        peer = asyncio.get_running_loop().create_future()
        self.sessions[session_id] = Session(self.generation, writer, peer)
        self.waiting[session_id] = self.generation
        try:
            control.write(f"OPEN {session_id}\n".encode("ascii"))
            await control.drain()
            other_reader, other_writer = await asyncio.wait_for(peer, timeout=5)
            await duplex(reader, writer, other_reader, other_writer)
        except (OSError, TimeoutError, asyncio.CancelledError):
            pass
        finally:
            self.waiting.pop(session_id, None)
            self.sessions.pop(session_id, None)
            await close_writer(writer)

    async def connected_agent(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        owns_writer = True
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=3)
            if line == b"HELLO\n" and self.control is None:
                await self.control_channel(reader, writer)
                return
            words = line.decode("ascii").split()
            if len(words) != 3 or words[0] != "DATA" or self.control is None:
                return
            generation, session_id = int(words[1]), words[2]
            session = self.sessions.get(session_id)
            if generation != self.generation or session is None or session.peer.done():
                return
            matched, self.waiting = claim_session(self.waiting, session_id, generation)
            if matched:
                session.peer.set_result((reader, writer))
                owns_writer = False
        except (OSError, ValueError, TimeoutError):
            pass
        finally:
            if owns_writer:
                await close_writer(writer)

    async def control_channel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.generation += 1
        generation = self.generation
        self.control = writer
        try:
            writer.write(f"READY {generation}\n".encode("ascii"))
            await writer.drain()
            while await reader.read(1024):
                pass
        finally:
            self.control = None
            owners = {key: session.generation for key, session in self.sessions.items()}
            removed, _ = detach_generation(owners, generation)
            for key in removed:
                self.waiting.pop(key, None)
                session = self.sessions.pop(key)
                if not session.peer.done():
                    session.peer.cancel()
                elif not session.peer.cancelled():
                    _, peer_writer = session.peer.result()
                    peer_writer.close()
                session.client.close()


async def serve(listen_port: int, agent_port: int) -> None:
    relay = Relay()
    client = await asyncio.start_server(relay.connected_client, LOOPBACK, listen_port)
    async with client:
        agent = await asyncio.start_server(relay.connected_agent, LOOPBACK, agent_port, limit=1024)
        async with agent:
            await asyncio.gather(client.serve_forever(), agent.serve_forever())


def main() -> None:
    parser = argparse.ArgumentParser(description="Релей локального TCP-туннеля")
    parser.add_argument("--listen-port", type=int, default=9102)
    parser.add_argument("--agent-port", type=int, default=9101)
    args = parser.parse_args()
    asyncio.run(serve(args.listen_port, args.agent_port))


if __name__ == "__main__":
    main()
