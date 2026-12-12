"""Точка входа агента для этапа TUN02."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Агент локального TCP-туннеля")
    parser.add_argument("--relay-port", type=int, default=9101)
    parser.add_argument("--service-port", type=int, default=9100)
    parser.parse_args()
    raise SystemExit("Реализуй подключение к релею и сервису. См. этап TUN02.")


if __name__ == "__main__":
    main()
