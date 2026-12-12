from ego.testing import case


@case(target="server.ready_frame", args=(4,), expected=b"READY 4\n", description="Первый кадр для клиента")
@case(target="server.receive_chunk", args=(4, b"", b"one\ntwo\n"), expected=([b"MSG 4 one\n", b"MSG 4 two\n"], b""), description="Кадры сохраняют порядок автора")
@case(target="server.receive_chunk", args=(8, b"part", b"ial"), expected=([], b"partial"), description="Незаконченная строка не рассылается")
@case(target="server.receive_chunk", args=(9, b"\xd1", b"\x8f\n\n text \nnext"), expected=(["MSG 9 я\n".encode(), b"MSG 9  text \n"], b"next"), level="full", description="Границы UTF-8, пустая строка и остаток")
def task_chat_author_order():
    ...
