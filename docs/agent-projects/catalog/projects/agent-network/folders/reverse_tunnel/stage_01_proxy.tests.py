from ego.testing import case


@case(target="proxy.write_action", args=(b"abc",), expected=(b"abc", False), description="Передача байтов")
@case(target="proxy.write_action", args=(b"",), expected=(b"", True), description="Конец записи одного направления")
@case(target="proxy.write_action", args=(b"\n",), expected=(b"\n", False), description="LF передаётся как любой байт")
@case(target="proxy.write_action", args=(b"\x00\xff\xd1",), expected=(b"\x00\xff\xd1", False), level="full", description="Двоичные данные сохраняются без декодирования")
def task_tun_write_action():
    pass
