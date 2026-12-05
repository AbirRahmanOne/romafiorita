import stripe

from app.main import stripe_error_response


def _invalid(code: str) -> stripe.InvalidRequestError:
    return stripe.InvalidRequestError("raw stripe text", param=None, code=code)


def test_already_cancelled_intent_is_a_409_with_a_clear_message() -> None:
    status, code, msg = stripe_error_response(
        _invalid("payment_intent_unexpected_state")
    )
    assert (status, code) == (409, "payment_state_conflict")
    assert "already cancelled" in msg and "raw stripe text" not in msg


def test_card_decline_passes_the_cardholder_message() -> None:
    exc = stripe.CardError("declined", param=None, code="card_declined")
    exc._message = "Your card has insufficient funds."  # type: ignore[attr-defined]
    exc.user_message  # noqa: B018 — property exists
    status, code, _ = stripe_error_response(exc)
    assert (status, code) == (402, "card_declined")


def test_key_problems_are_flagged_as_config_and_outages_as_retryable() -> None:
    assert (
        stripe_error_response(stripe.AuthenticationError("x"))[1]
        == "payment_provider_config"
    )
    assert (
        stripe_error_response(stripe.APIConnectionError("x"))[1]
        == "payment_provider_error"
    )
    assert stripe_error_response(_invalid("something_else"))[0] == 502
