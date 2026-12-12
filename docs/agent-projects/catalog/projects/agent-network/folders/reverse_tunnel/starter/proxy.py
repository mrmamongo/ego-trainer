"""Точка входа прямого прокси для этапа TUN01."""

import argparse


def write_action(chunk: bytes) -> tuple[bytes, bool]:
    """Верни байты для записи и признак EOF на этом направлении."""
    raise NotImplementedError


def main() -> None:
    parser = argparse.ArgumentParser(description="Прямой локальный TCP-прокси")
    parser.add_argument("--listen-port", type=int, default=9102)
    parser.add_argument("--service-port", type=int, default=9100)
    parser.parse_args()
    raise SystemExit("Реализуй передачу в обе стороны. См. этап TUN01.")


if __name__ == "__main__":
    main()
