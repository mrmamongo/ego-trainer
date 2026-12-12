from ego.testing import case


@case(target="protocol.feed", args=(b"", b"\xd1"), expected=([], b"\xd1"), description="Начало буквы без LF")
@case(target="protocol.feed", args=(b"\xd1", b"\x8f\nb\nc"), expected=(["я", "b"], b"c"), description="Конец буквы, две строки и хвост")
@case(target="protocol.feed", args=(b"", b"\n a  \n"), expected=([" a  "], b""), description="Пропуск пустой строки и сохранение пробелов")
@case(target="protocol.feed", args=(b"first", b"\n\n second\nthird"), expected=(["first", " second"], b"third"), level="full", description="Несколько границ сообщений после продолжения потока")
def task_chat_protocol():
    ...
