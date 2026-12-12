"""Сетевые проверки этапов. Все процессы и сокеты принадлежат локальному стенду."""

import argparse
from contextlib import ExitStack
import hashlib
from pathlib import Path
import socket
import subprocess
import sys
import time

from fixture_service import LARGE_REQUEST, LOOPBACK


WORKSPACE = Path(__file__).parent
SAMPLE = b"Cogito\0\xff\n" * 4000
EXPECTED = f"{len(SAMPLE)} {hashlib.sha256(SAMPLE).hexdigest()}\n".encode("ascii")


def unused_ports(count: int) -> list[int]:
    with ExitStack() as stack:
        socks = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in socks:
            sock.bind((LOOPBACK, 0))
        return [sock.getsockname()[1] for sock in socks]


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def start(resources: ExitStack, file: str, *args: str) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, str(WORKSPACE / file), *args])
    resources.callback(stop, process)
    return process


def send_sample(port: int, timeout: float = 1.0) -> bytes:
    with socket.create_connection((LOOPBACK, port), timeout=timeout) as client:
        client.sendall(SAMPLE)
        client.shutdown(socket.SHUT_WR)
        chunks = []
        size = 0
        while chunk := client.recv(4096):
            chunks.append(chunk)
            size += len(chunk)
            assert size <= 1024, "Ожидался короткий ответ учебного сервиса"
        return b"".join(chunks)


def wait_for_project(port: int, processes: list[subprocess.Popen]) -> None:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise AssertionError("Один из учебных процессов завершился до проверки")
        try:
            answer = send_sample(port)
        except OSError:
            time.sleep(0.1)
            continue
        if answer == EXPECTED:
            return
        time.sleep(0.1)
    raise AssertionError("Стенд не вернул ожидаемые размер и SHA-256")


def check(stage: int) -> None:
    service_port, relay_port, listen_port = unused_ports(3)
    with ExitStack() as resources:
        service = start(resources, "fixture_service.py", "--port", str(service_port))
        wait_for_project(service_port, [service])
        if stage == 1:
            proxy = start(resources, "proxy.py", "--listen-port", str(listen_port), "--service-port", str(service_port))
            wait_for_project(listen_port, [service, proxy])
            return

        relay = start(resources, "relay.py", "--listen-port", str(listen_port), "--agent-port", str(relay_port))
        agent_command = ("agent.py", "--relay-port", str(relay_port), "--service-port", str(service_port))
        agent = start(resources, *agent_command)
        wait_for_project(listen_port, [service, relay, agent])
        if stage == 2:
            return

        with socket.socket() as slow:
            slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
            slow.settimeout(4)
            slow.connect((LOOPBACK, listen_port))
            slow.sendall(LARGE_REQUEST)
            slow.shutdown(socket.SHUT_WR)
            assert slow.recv(1) == b"x", "Не началась передача большого ответа"
            assert send_sample(listen_port, timeout=3) == EXPECTED, "Медленный клиент задержал другой ответ"
            stop(agent)
            try:
                while slow.recv(32768):
                    pass
            except ConnectionResetError:
                pass
        restarted = start(resources, *agent_command)
        wait_for_project(listen_port, [service, relay, restarted])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", type=int, choices=[1, 2, 3])
    stage = parser.parse_args().stage
    check(stage)
    print(f"Этап {stage} пройден")


if __name__ == "__main__":
    main()
