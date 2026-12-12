import argparse


def ready_frame(client_id: int) -> bytes:
    """Подготовь первое сообщение сервера для нового клиента."""
    raise NotImplementedError


def receive_chunk(client_id: int, tail: bytes, chunk: bytes) -> tuple[list[bytes], bytes | None]:
    """Подготовь сообщения для рассылки и остаток байтов. None означает EOF."""
    raise NotImplementedError


def serve(port):
    """Запусти чат на 127.0.0.1 с заданным портом."""
    raise NotImplementedError


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    serve(parser.parse_args().port)
