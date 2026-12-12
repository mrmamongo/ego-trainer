def feed(tail: bytes, chunk: bytes) -> tuple[list[str], bytes]:
    """Верни непустые сообщения, завершённые LF, и необработанный хвост."""
    *lines, remaining = (tail + chunk).split(b"\n")
    return [line.decode("utf-8") for line in lines if line], remaining
