import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)

SETTINGS = ("TRIGGER_TOKEN", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
            "TWILIO_NUMBER", "TWILIO_TO_NUMBER", "PUBLIC_URL")


def action_of(response):
    return ET.fromstring(response.text).find("Gather").get("action")


def test_booking_keeps_details_through_the_whole_call():
    url = "/process-origin"
    for answer in ("Delhi", "Mumbai & Pune", "5th December", "sleeper"):
        res = client.post(url, data={"SpeechResult": answer})
        url = action_of(res)
    assert "from Delhi to Mumbai &amp; Pune on 5th December in sleeper class" in res.text
    res = client.post(url, data={"Digits": "1"})
    assert "confirm your ticket" in res.text
    [booking] = main.bookings.values()
    assert booking["destination"] == "Mumbai & Pune"


def test_booking_restarts_if_details_are_missing():
    res = client.post("/process-class", data={"SpeechResult": "sleeper"})
    assert "<Redirect>/ask-origin</Redirect>" in res.text


@pytest.mark.parametrize("path", ["/voice", "/ask-pnr", "/ask-origin", "/ask-cancel-pnr"])
def test_silence_does_not_drop_the_call_without_a_message(path):
    assert "did not receive any input" in client.post(path).text


def test_cancel_then_check_status():
    pnr = "1921173615"
    assert "cancelled successfully" in client.post("/cancel-ticket", data={"Digits": pnr}).text
    assert "Cancelled" in client.post("/ask-pnr", data={"Digits": pnr}).text


def test_cancel_reprompts_on_short_number():
    res = client.post("/cancel-ticket", data={"Digits": "123"})
    assert action_of(res) == "/cancel-ticket"


def test_trigger_call_needs_configuration(monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    response = client.get("/trigger-call")
    assert response.status_code == 503
    assert "TWILIO_ACCOUNT_SID" in response.json()["detail"]


def test_trigger_call_uses_named_settings(monkeypatch):
    for name in SETTINGS:
        monkeypatch.setenv(name, f"test-{name}")
    placed = {}

    class FakeClient:
        def __init__(self, sid, token):
            placed.update(sid=sid, token=token)
            self.calls = self

        def create(self, **kwargs):
            placed.update(kwargs)
            return type("Call", (), {"sid": "CA-test"})()

    monkeypatch.setattr(main, "Client", FakeClient)
    assert client.get("/trigger-call", headers={"X-Trigger-Token": "wrong"}).status_code == 401
    res = client.get("/trigger-call", headers={"X-Trigger-Token": "test-TRIGGER_TOKEN"})
    assert res.json()["call_sid"] == "CA-test"
    assert placed["sid"] == "test-TWILIO_ACCOUNT_SID"
    assert placed["url"] == "test-PUBLIC_URL/voice"
