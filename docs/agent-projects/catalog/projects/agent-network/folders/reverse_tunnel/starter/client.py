"""Отправь файл учебному сервису на 127.0.0.1 и прочитай его ответ."""

import argparse
from pathlib import Path
import socket
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description="Клиент локального учебного сервиса")
    parser.add_argument("--port", type=int, default=9102)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    with args.file.open("rb") as source, socket.create_connection(("127.0.0.1", args.port), timeout=5) as connection:
        while chunk := source.read(4096):
            connection.sendall(chunk)
        connection.shutdown(socket.SHUT_WR)
        while chunk := connection.recv(4096):
            sys.stdout.buffer.write(chunk)


if __name__ == "__main__":
    main()
