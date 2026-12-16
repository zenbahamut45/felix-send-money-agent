"""Tool adapters against a stand-in ToolContext (tools only touch `.state`)."""

from types import SimpleNamespace

from agents.send_money import tools


def ctx():
    return SimpleNamespace(state={})


def test_update_transfer_returns_snapshot_and_persists():
    c = ctx()
    out = tools.update_transfer(c, beneficiary="Maria Lopez", amount=250)
    assert out["errors"] == []
    assert out["transfer"]["collected"]["country"] == "Mexico"
    assert out["transfer"]["next_step"]["action"] == "ask_delivery_method"
    assert c.state["transfer"]["beneficiary"]["id"] == "ben_003"


def test_full_flow_to_confirmation():
    c = ctx()
    tools.update_transfer(c, beneficiary="John")
    assert tools.get_transfer_status(c)["next_step"]["action"] == "clarify"
    tools.update_transfer(c, beneficiary="John Rivera")
    tools.update_transfer(c, amount=100, delivery_method="cash pickup")
    assert tools.get_transfer_status(c)["status"] == "ready_for_review"
    out = tools.confirm_transfer(c)
    assert out["confirmation"]["beneficiary"]["name"] == "John Rivera"
    # The snapshot the model and the judge see carries the receipt too.
    assert tools.get_transfer_status(c)["confirmation"]["reference"] == out["confirmation"]["reference"]
    assert out["confirmation"]["amounts"]["receive_currency"] == "HNL"


def test_confirm_too_early_is_refused():
    c = ctx()
    tools.update_transfer(c, amount=100)
    assert "error" in tools.confirm_transfer(c)


def test_new_details_after_confirmation_start_fresh_transfer():
    c = ctx()
    tools.update_transfer(c, beneficiary="John Martinez", amount=20, delivery_method="bank")
    tools.confirm_transfer(c)
    out = tools.update_transfer(c, beneficiary="Carlos Mendoza")
    assert out["transfer"]["status"] == "collecting"
    assert out["transfer"]["collected"]["amount"] is None


def test_cancel_and_start_new():
    c = ctx()
    tools.update_transfer(c, amount=20)
    assert tools.cancel_transfer(c) == {"status": "cancelled"}
    assert tools.start_new_transfer(c)["transfer"]["status"] == "collecting"


def test_corridor_info():
    assert "Mexico" in tools.get_corridor_info()["supported_countries"]
    info = tools.get_corridor_info("colombia")
    assert info["currency"] == "COP"
    assert [m["method"] for m in info["delivery_methods"]] == ["Bank deposit", "Mobile wallet"]
    assert "error" in tools.get_corridor_info("Narnia")
