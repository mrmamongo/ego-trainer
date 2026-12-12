"""Точка входа релея для этапа TUN02."""

import argparse


def claim_session(waiting: dict[str, int], session_id: str, generation: int) -> tuple[bool, dict[str, int]]:
    """Свяжи ожидающую сессию с её поколением агента и верни оставшиеся записи."""
    raise NotImplementedError


def detach_generation(sessions: dict[str, int], generation: int) -> tuple[list[str], dict[str, int]]:
    """Отдели подключения ушедшего агента, сохранив записи остальных."""
    raise NotImplementedError


def main() -> None:
    parser = argparse.ArgumentParser(description="Релей локального TCP-туннеля")
    parser.add_argument("--listen-port", type=int, default=9102)
    parser.add_argument("--agent-port", type=int, default=9101)
    parser.parse_args()
    raise SystemExit("Реализуй приём клиента и агента. См. этап TUN02.")


if __name__ == "__main__":
    main()
