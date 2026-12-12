"""Двунаправленная передача внутри локального учебного стенда."""

import argparse
import asyncio


LOOPBACK = "127.0.0.1"
CHUNK_SIZE = 4096


def write_action(chunk: bytes) -> tuple[bytes, bool]:
    return chunk, not chunk


async def close_writer(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


async def copy_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    writer.transport.set_write_buffer_limits(high=65536, low=32768)
    while True:
        payload, eof = write_action(await reader.read(CHUNK_SIZE))
        if eof:
            writer.write_eof()
            await writer.drain()
            return
        writer.write(payload)
        await writer.drain()


async def duplex(
    left_reader: asyncio.StreamReader,
    left_writer: asyncio.StreamWriter,
    right_reader: asyncio.StreamReader,
    right_writer: asyncio.StreamWriter,
) -> None:
    copies = (
        asyncio.create_task(copy_stream(left_reader, right_writer)),
        asyncio.create_task(copy_stream(right_reader, left_writer)),
    )
    try:
        await asyncio.gather(*copies)
    except OSError:
        pass
    finally:
        for task in copies:
            task.cancel()
        await asyncio.gather(*copies, return_exceptions=True)
        await asyncio.gather(close_writer(left_writer), close_writer(right_writer))


async def serve(port: int, service_port: int) -> None:
    async def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            upstream_reader, upstream_writer = await asyncio.open_connection(LOOPBACK, service_port)
        except OSError:
            await close_writer(writer)
            return
        await duplex(reader, writer, upstream_reader, upstream_writer)

    server = await asyncio.start_server(connected, LOOPBACK, port)
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Прямой локальный TCP-прокси")
    parser.add_argument("--listen-port", type=int, default=9102)
    parser.add_argument("--service-port", type=int, default=9100)
    args = parser.parse_args()
    asyncio.run(serve(args.listen_port, args.service_port))


if __name__ == "__main__":
    main()
