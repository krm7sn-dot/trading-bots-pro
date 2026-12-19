from unified_bot.safety_gate import SafetyGate


def test_denies_everything_without_configuration():
    gate = SafetyGate.from_environment({})
    assert gate.dry_run
    assert not gate.is_admin(1)
    assert not gate.can_invoke_api(1)
    assert not gate.can_emit_directional_signal(1)
    assert not gate.can_broadcast(1)


def test_dry_run_denies_network_and_directional_actions_for_admin():
    gate = SafetyGate.from_environment({
        'ADMIN_ID': '77', 'ZAQORA_DRY_RUN': '1',
        'ZAQORA_EXTERNAL_APIS_ENABLED': '1',
        'ZAQORA_DIRECTIONAL_SIGNALS_ENABLED': '1',
        'GOLD_BROADCAST_ENABLED': '1',
    })
    assert gate.is_admin(77)
    assert not gate.can_invoke_api(77)
    assert not gate.can_emit_directional_signal(77)
    assert not gate.can_broadcast(77)


def test_explicit_opt_in_rejects_non_admin():
    gate = SafetyGate.from_environment({
        'ADMIN_ID': '77', 'ZAQORA_DRY_RUN': '0',
        'ZAQORA_EXTERNAL_APIS_ENABLED': '1',
        'ZAQORA_DIRECTIONAL_SIGNALS_ENABLED': '1',
        'GOLD_BROADCAST_ENABLED': '1',
    })
    assert gate.can_invoke_api(77)
    assert gate.can_emit_directional_signal(77)
    assert gate.can_broadcast(77)
    assert not gate.can_invoke_api(88)
    assert not gate.can_emit_directional_signal(88)
    assert not gate.can_broadcast(88)


def test_admin_without_explicit_capabilities_denied():
    gate = SafetyGate.from_environment({'ADMIN_ID': '77', 'ZAQORA_DRY_RUN': '0'})
    assert not gate.can_invoke_api(77)
    assert not gate.can_emit_directional_signal(77)
    assert not gate.can_broadcast(77)
