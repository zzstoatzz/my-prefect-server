from flows.mcp_fleet_health import REMIND_AFTER, page_decision

NOW = 1_796_000_000.0


def test_pages_once_per_failing_set_then_daily():
    page, state = page_decision({}, ["Atmosphere MCP"], NOW)
    assert page
    page, state = page_decision(state, ["Atmosphere MCP"], NOW + 3600)
    assert not page
    page, state = page_decision(state, ["Atmosphere MCP"], NOW + REMIND_AFTER)
    assert page
    assert state["paged"] == NOW + REMIND_AFTER


def test_a_change_in_the_failing_set_pages_and_recovery_resets():
    _, state = page_decision({}, ["a"], NOW)
    page, state = page_decision(state, ["b", "a"], NOW + 60)
    assert page
    page, state = page_decision(state, ["a", "b"], NOW + 120)
    assert not page
    page, state = page_decision(state, [], NOW + 180)
    assert not page and state == {}
    page, _ = page_decision(state, ["a"], NOW + 240)
    assert page


def test_atmosphere_is_quiet_by_default():
    from flows.mcp_fleet_health import QUIET

    assert "Atmosphere MCP" in QUIET
