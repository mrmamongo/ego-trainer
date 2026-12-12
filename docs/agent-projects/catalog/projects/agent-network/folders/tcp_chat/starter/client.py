import argparse
import socket
import threading


def receive(connection):
    with connection.makefile("rb") as stream:
        for line in stream:
            print(line.decode("utf-8").rstrip("\n"), flush=True)


def main(port):
    with socket.create_connection(("127.0.0.1", port)) as connection:
        reader = threading.Thread(target=receive, args=(connection,), daemon=True)
        reader.start()
        try:
            while True:
                message = input()
                if message == "/quit":
                    break
                connection.sendall((message + "\n").encode())
        except (EOFError, KeyboardInterrupt):
            pass
        try:
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        reader.join(timeout=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    main(parser.parse_args().port)
