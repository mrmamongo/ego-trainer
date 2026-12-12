from ego.testing import case


@case(target="server.receive_chunk", args=(4, b"partial", b""), expected=([], None), description="EOF отбрасывает хвост и завершает подключение")
@case(target="server.receive_chunk", args=(4, b"", b""), expected=([], None), description="EOF без незаконченного сообщения")
@case(target="server.receive_chunk", args=(4, b"", "пока\nхвост".encode()), expected=(["MSG 4 пока\n".encode()], "хвост".encode()), description="Перед EOF всё ещё приходит завершённое сообщение")
@case(target="server.receive_chunk", args=(4, b"unfinished\xd1", b""), expected=([], None), level="full", description="EOF посреди байтовой последовательности не требует декодирования")
def task_chat_last_line():
    ...
