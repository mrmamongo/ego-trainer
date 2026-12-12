"""Учебный сервис контрольной суммы. Слушает только на 127.0.0.1."""

import argparse
import asyncio
import hashlib


LOOPBACK = "127.0.0.1"
LARGE_REQUEST = b"cogito fixture large response"
BLOCK = b"x" * 32768
LARGE_BLOCKS = 512


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := await reader.read(4096):
            digest.update(chunk)
            size += len(chunk)
        if size == len(LARGE_REQUEST) and digest.digest() == hashlib.sha256(LARGE_REQUEST).digest():
            for _ in range(LARGE_BLOCKS):
                writer.write(BLOCK)
                await writer.drain()
        else:
            writer.write(f"{size} {digest.hexdigest()}\n".encode("ascii"))
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def serve(port: int) -> None:
    server = await asyncio.start_server(handle, LOOPBACK, port)
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Учебный сервис размера и SHA-256")
    parser.add_argument("--port", type=int, default=9100)
    asyncio.run(serve(parser.parse_args().port))


if __name__ == "__main__":
    main()
