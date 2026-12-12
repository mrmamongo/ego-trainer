"""Run from the starter folder: python local_check.py 2 (or 3)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import socket
import subprocess
import sys
import time


class Client:
    def __init__(self, resources, port, process):
        deadline = time.monotonic() + 5
        while True:
            try:
                connection = socket.create_connection(("127.0.0.1", port), timeout=3)
                break
            except ConnectionRefusedError:
                if process.poll() is not None:
                    raise RuntimeError("Сервер завершился до подключения.")
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        self.connection = resources.enter_context(connection)
        self.reader = resources.enter_context(connection.makefile("rb"))
        hello = self.line().split(" ")
        assert len(hello) == 2 and hello[0] == "READY", hello
        self.id = int(hello[1])

    def line(self):
        raw = self.reader.readline(65536)
        assert raw.endswith(b"\n"), f"Ожидалась строка с LF, получено {raw!r}"
        return raw[:-1].decode()

    def send(self, data):
        self.connection.sendall(data.encode())

    def frame(self, text):
        return f"MSG {self.id} {text}"


def check(stage, port, process):
    with ExitStack() as resources:
        clients = [Client(resources, port, process) for _ in range(3)]
        first, second, leaving = clients
        assert len({client.id for client in clients}) == 3, "ID повторяются"
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(client.send, "один\nдва\n") for client in clients[:2]]
            for write in writes:
                write.result()
        for client in clients:
            received = [client.line() for _ in range(4)]
            expected = [[author.frame("один"), author.frame("два")] for author in clients[:2]]
            assert sorted(received) == sorted(expected[0] + expected[1]), received
            for pair in expected:
                assert received.index(pair[0]) < received.index(pair[1]), received
        if stage == 2:
            return

        leaving.send("пока\nхвост")
        leaving.connection.shutdown(socket.SHUT_WR)
        for client in (first, second):
            assert client.line() == leaving.frame("пока")
        # A server may deliver the final broadcast to its author before observing EOF.
        remaining = leaving.reader.readline(65536)
        if remaining:
            assert remaining == (leaving.frame("пока") + "\n").encode()
            assert leaving.reader.readline(65536) == b""
        first.send("контроль\n")
        for client in (first, second):
            assert client.line() == first.frame("контроль")
        new = Client(resources, port, process)
        assert new.id not in {client.id for client in clients}
        new.send("снова\n")
        for client in (first, second, new):
            assert client.line() == new.frame("снова")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", type=int, choices=[2, 3])
    args = parser.parse_args()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    command = [sys.executable, str(Path(__file__).with_name("server.py")), "--port", str(port)]
    with subprocess.Popen(command) as process:
        try:
            check(args.stage, port, process)
            print(f"Этап {args.stage} пройден")
        finally:
            process.kill()


if __name__ == "__main__":
    main()
