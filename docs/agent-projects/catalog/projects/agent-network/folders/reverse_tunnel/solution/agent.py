"""Агент локального учебного стенда с одним фиксированным сервисом."""

import argparse
import asyncio

from proxy import LOOPBACK, close_writer, duplex


async def serve(relay_port: int, service_port: int) -> None:
    control_reader, control_writer = await asyncio.open_connection(LOOPBACK, relay_port, limit=1024)
    active: set[asyncio.Task] = set()

    async def open_session(session_id: str, generation: str) -> None:
        relay_writer = None
        service_writer = None
        try:
            service_reader, service_writer = await asyncio.open_connection(LOOPBACK, service_port)
            relay_reader, relay_writer = await asyncio.open_connection(LOOPBACK, relay_port)
            relay_writer.write(f"DATA {generation} {session_id}\n".encode("ascii"))
            await relay_writer.drain()
            await duplex(relay_reader, relay_writer, service_reader, service_writer)
        except OSError:
            pass
        finally:
            if relay_writer is not None:
                await close_writer(relay_writer)
            if service_writer is not None:
                await close_writer(service_writer)

    try:
        control_writer.write(b"HELLO\n")
        await control_writer.drain()
        ready = (await asyncio.wait_for(control_reader.readline(), timeout=3)).decode("ascii").split()
        if len(ready) != 2 or ready[0] != "READY" or not ready[1].isdigit():
            return
        while line := await control_reader.readline():
            command = line.decode("ascii").split()
            if len(command) != 2 or command[0] != "OPEN":
                continue
            task = asyncio.create_task(open_session(command[1], ready[1]))
            active.add(task)
            task.add_done_callback(active.discard)
    finally:
        tasks = list(active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close_writer(control_writer)


def main() -> None:
    parser = argparse.ArgumentParser(description="Агент локального TCP-туннеля")
    parser.add_argument("--relay-port", type=int, default=9101)
    parser.add_argument("--service-port", type=int, default=9100)
    args = parser.parse_args()
    asyncio.run(serve(args.relay_port, args.service_port))


if __name__ == "__main__":
    main()
