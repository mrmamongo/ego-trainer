from ego.testing import case


@case(target="relay.claim_session", args=({"a": 1}, "a", 1), expected=(True, {}), description="Канал связывается один раз")
@case(target="relay.claim_session", args=({"a": 1}, "b", 1), expected=(False, {"a": 1}), description="Неизвестный канал не расходует сессию")
@case(target="relay.claim_session", args=({"a": 1}, "a", 2), expected=(False, {"a": 1}), description="Чужое поколение не расходует сессию")
@case(target="relay.claim_session", args=({"a": 2, "b": 2, "c": 1}, "b", 2), expected=(True, {"a": 2, "c": 1}), check_inputs_unchanged=True, level="full", description="Удаляется ровно одна запись без мутации входа")
def task_tun_claim_session():
    pass
