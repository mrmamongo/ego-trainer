from ego.testing import case


@case(target="relay.detach_generation", args=({"a": 1, "b": 2}, 1), expected=(["a"], {"b": 2}), description="Удаляется только поколение ушедшего агента")
@case(target="relay.detach_generation", args=({}, 1), expected=([], {}), description="Пустой реестр")
@case(target="relay.detach_generation", args=({"b": 2}, 1), expected=([], {"b": 2}), description="Позднее отключение старого агента")
@case(target="relay.detach_generation", args=({"z": 1, "b": 2, "a": 1}, 1), expected=(["a", "z"], {"b": 2}), check_inputs_unchanged=True, level="full", description="Стабильный порядок и сохранение входного реестра")
def task_tun_detach_generation():
    pass
