import argparse
import asyncio
from itertools import count

from protocol import feed


LOOPBACK = "127.0.0.1"
MAX_BUFFER_BYTES = 65536


def ready_frame(client_id: int) -> bytes:
    return f"READY {client_id}\n".encode("utf-8")


def receive_chunk(client_id: int, tail: bytes, chunk: bytes) -> tuple[list[bytes], bytes | None]:
    if not chunk:
        return [], None
    messages, remaining = feed(tail, chunk)
    return [f"MSG {client_id} {message}\n".encode("utf-8") for message in messages], remaining


async def run_server(port: int) -> None:
    clients: dict[int, asyncio.StreamWriter] = {}
    next_id = count(1)

    def disconnect(client_id: int) -> None:
        writer = clients.pop(client_id, None)
        if writer is not None:
            writer.close()

    async def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client_id = next(next_id)
        writer.write(ready_frame(client_id))
        clients[client_id] = writer
        tail = b""
        try:
            while client_id in clients:
                frames, remaining = receive_chunk(client_id, tail, await reader.read(4096))
                if remaining is None or len(remaining) > MAX_BUFFER_BYTES:
                    break
                tail = remaining
                payload = b"".join(frames)
                if not payload:
                    continue
                for recipient, stream in list(clients.items()):
                    if stream.transport.get_write_buffer_size() + len(payload) > MAX_BUFFER_BYTES:
                        disconnect(recipient)
                        continue
                    try:
                        stream.write(payload)
                    except (ConnectionError, OSError):
                        disconnect(recipient)
        except (ConnectionError, OSError, UnicodeDecodeError):
            pass
        finally:
            disconnect(client_id)
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass

    server = await asyncio.start_server(connected, LOOPBACK, port)
    async with server:
        await server.serve_forever()


def serve(port: int) -> None:
    asyncio.run(run_server(port))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    serve(parser.parse_args().port)
