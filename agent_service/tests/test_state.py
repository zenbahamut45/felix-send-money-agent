"""Deterministic tests for the transfer rules: no model, no network."""

from agents.send_money import state as st


def fresh():
    return st.TransferDraft()


def test_open_ended_start_asks_for_recipient_first():
    d = fresh()
    assert st.missing_fields(d) == ["beneficiary", "country", "amount", "delivery_method"]
    assert st.next_step(d)["action"] == "ask_beneficiary"


def test_saved_recipient_fills_country_and_suggests_method():
    d = fresh()
    r = st.apply_updates(d, beneficiary="Maria Lopez")
    assert r.errors == []
    assert d.beneficiary.id == "ben_003" and d.country == "MX"
    assert set(r.applied) == {"beneficiary", "country"}
    st.apply_updates(d, amount=100)
    step = st.next_step(d)
    assert step["action"] == "ask_delivery_method"
    assert step["suggestion"] == "Mobile wallet"


def test_multiple_fields_in_one_message():
    d = fresh()
    st.apply_updates(d, beneficiary="John Rivera", amount=200, delivery_method="cash")
    assert st.missing_fields(d) == []
    assert d.status == "ready_for_review"
    assert st.next_step(d)["action"] == "review_and_confirm"


def test_ambiguous_first_name_requires_clarification():
    d = fresh()
    st.apply_updates(d, beneficiary="John")
    assert d.beneficiary is None
    assert d.pending_clarification.field == "beneficiary"
    assert {o.id for o in d.pending_clarification.options} == {"ben_001", "ben_002"}
    assert st.next_step(d)["action"] == "clarify"
    # Resolving with the full name clears the clarification.
    st.apply_updates(d, beneficiary="John Rivera")
    assert d.pending_clarification is None and d.country == "HN"


def test_known_country_disambiguates_recipient():
    d = fresh()
    r = st.apply_updates(d, beneficiary="John", country="Honduras")
    assert d.beneficiary.full_name == "John Rivera"
    assert d.pending_clarification is None
    assert any("only 'John' in Honduras" in n for n in r.notes)


def test_accent_insensitive_match():
    d = fresh()
    st.apply_updates(d, beneficiary="maria fernanda")
    assert d.beneficiary.full_name == "María Fernanda Ruiz"


def test_unknown_single_name_asks_for_full_name():
    d = fresh()
    st.apply_updates(d, beneficiary="Pedro")
    assert d.beneficiary is None
    assert "full name" in d.pending_clarification.question


def test_new_recipient_with_full_name_is_accepted():
    d = fresh()
    r = st.apply_updates(d, beneficiary="pedro alvarez", country="Guatemala")
    assert d.beneficiary.full_name == "Pedro Alvarez" and not d.beneficiary.saved
    assert d.country == "GT"
    assert any("new recipient" in n for n in r.notes)


def test_country_correction_clears_incompatible_method_and_saved_recipient():
    d = fresh()
    st.apply_updates(d, beneficiary="Maria Lopez", amount=100, delivery_method="mobile wallet")
    r = st.apply_updates(d, country="Guatemala")
    assert d.country == "GT"
    assert d.beneficiary is None  # Maria Lopez is a saved Mexico recipient
    assert d.delivery_method is None  # no mobile wallet in Guatemala
    assert d.amount == 100  # USD amount survives
    assert len(r.notes) == 2
    assert d.corrections[-1].field == "country"
    assert d.status == "collecting"


def test_country_correction_keeps_new_recipient():
    d = fresh()
    st.apply_updates(d, beneficiary="Pedro Alvarez", country="Mexico")
    st.apply_updates(d, country="Honduras")
    assert d.beneficiary.full_name == "Pedro Alvarez"


def test_switching_saved_recipient_updates_country():
    d = fresh()
    st.apply_updates(d, beneficiary="Carlos Mendoza", amount=50, delivery_method="cash pickup")
    r = st.apply_updates(d, beneficiary="John Martinez")
    assert d.country == "MX"
    assert d.delivery_method == "cash_pickup"  # still available in Mexico
    assert any("country was updated" in n for n in r.notes)
    assert [c.field for c in d.corrections] == ["beneficiary", "country"]


def test_amount_correction_is_logged():
    d = fresh()
    st.apply_updates(d, amount=300)
    st.apply_updates(d, amount=450)
    assert d.amount == 450
    assert d.corrections[0].old == "300.00 USD" and d.corrections[0].new == "450.00 USD"


def test_local_currency_amount_converts_for_quote():
    d = fresh()
    st.apply_updates(d, country="Mexico", amount=3690, currency="pesos")
    assert d.amount_currency == "MXN"
    q = st.quote(d)
    assert q["send_amount"] == 200.0 and q["receive_amount"] == 3690.0


def test_pesos_without_country_is_rejected():
    d = fresh()
    r = st.apply_updates(d, amount=5000, currency="pesos")
    assert d.amount is None and "ambiguous" in r.errors[0]


def test_limits():
    d = fresh()
    assert st.apply_updates(d, amount=5000).errors  # over max
    assert st.apply_updates(d, amount=0).errors
    st.apply_updates(d, country="Mexico", amount=2000)
    r = st.apply_updates(d, delivery_method="cash pickup")
    assert d.delivery_method is None and "limited to 1,500.00" in r.errors[0]


def test_unsupported_country_and_method():
    d = fresh()
    assert "Supported countries" in st.apply_updates(d, country="France").errors[0]
    st.apply_updates(d, country="Colombia")
    assert "isn't available in Colombia" in st.apply_updates(d, delivery_method="cash pickup").errors[0]


def test_confirm_requires_complete_draft():
    d = fresh()
    conf, err = st.confirm(d)
    assert conf is None and "Still needed" in err


def test_confirm_produces_summary_and_locks_draft():
    d = fresh()
    st.apply_updates(d, beneficiary="John Martinez", amount=200, delivery_method="bank deposit")
    conf, err = st.confirm(d)
    assert err is None
    assert conf["reference"].startswith("FLX-")
    assert conf["amounts"] == {
        "send_amount": 200.0, "send_currency": "USD", "fee": 2.99, "total_charged": 202.99,
        "fx_rate": 18.45, "receive_amount": 3690.0, "receive_currency": "MXN",
    }
    assert d.status == "confirmed"
    assert st.apply_updates(d, amount=10).errors


def test_state_roundtrip_through_session_dict():
    session_state = {}
    d = fresh()
    st.apply_updates(d, beneficiary="John")
    st.save(session_state, d)
    loaded = st.load(session_state)
    assert loaded == d


def test_clarification_resolved_by_option_id():
    d = fresh()
    st.apply_updates(d, beneficiary="John")
    st.apply_updates(d, beneficiary="ben_002")
    assert d.beneficiary.full_name == "John Rivera" and d.beneficiary.saved
    assert d.pending_clarification is None and d.country == "HN"


def test_clarification_resolved_by_echoed_option_label():
    # Regression: the model echoed the option label "John Rivera (Honduras)",
    # which used to create a *new* recipient with that literal name.
    d = fresh()
    st.apply_updates(d, beneficiary="John")
    st.apply_updates(d, beneficiary="John Rivera (Honduras)")
    assert d.beneficiary.id == "ben_002" and d.country == "HN"


def test_country_hint_in_parentheses_disambiguates():
    d = fresh()
    st.apply_updates(d, beneficiary="John (Mexico)")
    assert d.beneficiary.id == "ben_001"


def test_new_recipient_name_must_look_like_a_name():
    d = fresh()
    st.apply_updates(d, beneficiary="Pedro Alvarez 2")
    assert d.beneficiary is None and d.pending_clarification is not None
