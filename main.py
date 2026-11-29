"""IRCTC Enquiry IVR built with FastAPI and Twilio."""
import json
import os
import random
import re
import secrets
from pathlib import Path
from urllib.parse import urlencode

from dotenv import load_dotenv
from fastapi import FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import Response
import twilio.base.exceptions  # type: ignore[reportMissingImports]
import twilio.rest  # type: ignore[reportMissingImports]
import twilio.twiml.voice_response  # type: ignore[reportMissingImports]
from twilio.rest import Client

from api import get_train_schedule, get_train_status

load_dotenv()

app = FastAPI()

# Paths are relative to this file, so they work on Windows, Linux and Render.
BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "irctc.json"
BOOKING_FILE = BASE_DIR / "temp_booking.json"


# ---------------------------------------------------------------- helpers
def load_json(path):
    """Read a JSON file. Return {} if it is missing or invalid."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as error:
        if path.exists():
            print(f"Could not read {path.name}: {error}")
        return {}


def save_bookings(data):
    with open(BOOKING_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)


bookings = load_json(BOOKING_FILE)


def find_pnr(pnr):
    """Look in saved bookings first (they hold cancellations), then irctc.json."""
    return bookings.get(pnr) or load_json(DATA_FILE).get(pnr)


def get_train_timing(train_no):
    train = load_json(DATA_FILE).get(train_no)
    if train and "departure" in train:
        return f"Train departs at {train['departure']} and arrives at {train['arrival']}."
    return "Train not found."


def twiml(response):
    return Response(content=str(response), media_type="application/xml")


async def read_input(request):
    """Merge query parameters (browser testing) with form data (Twilio)."""
    values = dict(request.query_params)
    values.update(await request.form())
    return values


def read_number(values):
    """Digits typed on the keypad, or digits found in the spoken text."""
    raw = values.get("Digits") or values.get("SpeechResult") or ""
    return "".join(ch for ch in raw if ch.isdigit())


def has_word(text, *words):
    """Whole-word match, so that 'know' does not count as 'no'."""
    return any(re.search(rf"\b{re.escape(word)}\b", text) for word in words)


def speech_gather(action, prompt, input_type="speech dtmf", **options):
    gather = twilio.twiml.voice_response.Gather(
        input=input_type,
        action=action,
        method="POST",
        language="en-IN",
        speech_timeout="auto",
        **options,
    )
    gather.say(prompt)
    return gather


def listen(response, gather):
    """Add a Gather. Twilio only runs what follows it if the caller stays silent."""
    response.append(gather)
    response.say("We did not receive any input. Goodbye.")
    response.hangup()
    return twiml(response)


def ask(action, prompt, **options):
    return listen(twilio.twiml.voice_response.VoiceResponse(), speech_gather(action, prompt, **options))


def anything_else(response):
    return listen(response, speech_gather(
        "/process-intent", "Is there anything else I can help you with?", num_digits=1))


# ---------------------------------------------------------------- basic routes
@app.api_route("/", methods=["GET", "POST"])
async def root():
    """Health check."""
    return {"message": "Server Running"}


@app.api_route("/voice", methods=["GET", "POST"])
async def voice():
    response = twilio.twiml.voice_response.VoiceResponse()
    gather = twilio.twiml.voice_response.Gather(num_digits=1, action="/language", method="POST")
    gather.say(
        "Welcome to IRCTC Enquiry System. "
        "Press 1 for English. "
        "Press 2 for Hindi."
    )
    return listen(response, gather)


@app.post("/process")
async def process(simulated_text: str = Form("")):
    """Text simulation of a call, for testing without a phone."""
    text = simulated_text.lower()

    if "pnr" in text:
        data = find_pnr("PNR123")
        result = f"Your ticket is {data['status']}." if data else "PNR not found."
    elif "train" in text:
        result = get_train_timing("12345")
    else:
        result = "Sorry, I did not understand your request."

    response = twilio.twiml.voice_response.VoiceResponse()
    response.say(result)
    response.hangup()
    return twiml(response)


@app.get("/trigger-call")
def trigger_call(x_trigger_token: str = Header("")):
    """Place an outbound call. Protected, because every call costs money."""
    token = os.getenv("TRIGGER_TOKEN")
    account_sid = os.getenv("TWILIO_ACCOUNT_SID")
    auth_token = os.getenv("TWILIO_AUTH_TOKEN")
    from_number = os.getenv("TWILIO_NUMBER")
    to_number = os.getenv("TWILIO_TO_NUMBER")
    public_url = os.getenv("PUBLIC_URL", "").rstrip("/")

    settings = {
        "TRIGGER_TOKEN": token,
        "TWILIO_ACCOUNT_SID": account_sid,
        "TWILIO_AUTH_TOKEN": auth_token,
        "TWILIO_NUMBER": from_number,
        "TWILIO_TO_NUMBER": to_number,
        "PUBLIC_URL": public_url,
    }
    missing = [name for name, value in settings.items() if not value]
    if missing:
        raise HTTPException(
            503,
            "Outbound calling is not configured. Missing: " + ", ".join(missing)
            + ". See .env.example.",
        )
    if not secrets.compare_digest(x_trigger_token.encode(), token.encode()):
        raise HTTPException(401, "Invalid trigger token.")

    try:
        call = Client(account_sid, auth_token).calls.create(
            to=to_number, from_=from_number, url=f"{public_url}/voice"
        )
    except twilio.base.exceptions.TwilioException as error:
        print(f"Twilio call failed: {error}")
        raise HTTPException(502, "Twilio rejected the call. Check the server log.")

    return {"status": "calling...", "call_sid": call.sid}


# ---------------------------------------------------------------- menu
@app.api_route("/language", methods=["GET", "POST"])
async def language(request: Request):
    digit = (await read_input(request)).get("Digits")
    response = twilio.twiml.voice_response.VoiceResponse()

    if digit == "1":
        return listen(response, speech_gather(
            "/process-intent",
            "How can I help you today?",
            num_digits=1,
            hints="pnr status,train status,train schedule,book ticket,cancel ticket",
        ))
    elif digit == "2":
        response.say("Hindi option is under development.")
        response.hangup()
    else:
        response.say("Invalid selection.")
        response.redirect("/voice")

    return twiml(response)


@app.api_route("/process-intent", methods=["GET", "POST"])
async def process_intent(request: Request):
    values = await read_input(request)
    text = (values.get("SpeechResult") or "").lower()
    digits = values.get("Digits")
    response = twilio.twiml.voice_response.VoiceResponse()

    menu = {"1": "/ask-pnr", "2": "/ask-train", "3": "/ask-schedule",
            "4": "/ask-origin", "5": "/ask-cancel-pnr", "9": "/voice"}

    target = None
    goodbye = False

    if digits:
        goodbye = digits == "0"
        target = menu.get(digits)
    elif text:
        # "cancel" is checked first: "cancel my booking" also contains "book".
        if has_word(text, "cancel", "cancellation"):
            target = "/ask-cancel-pnr"
        elif has_word(text, "pnr"):
            target = "/ask-pnr"
        elif has_word(text, "schedule", "timing", "timings"):
            target = "/ask-schedule"
        elif has_word(text, "train") and has_word(text, "status", "running", "live"):
            target = "/ask-train"
        elif has_word(text, "book", "booking"):
            target = "/ask-origin"
        else:
            goodbye = has_word(text, "no", "thank you", "thanks", "exit",
                               "goodbye", "bye", "nothing")

    if goodbye:
        response.say("Thank you for calling IRCTC. Have a nice day.")
        response.hangup()
    elif target:
        response.redirect(target)
    else:
        return listen(response, speech_gather(
            "/process-intent",
            "Sorry, I did not understand. You can say PNR status, train status, "
            "train schedule, book ticket, or cancel ticket.",
            num_digits=1,
        ))

    return twiml(response)


# ---------------------------------------------------------------- PNR status
@app.api_route("/ask-pnr", methods=["GET", "POST"])
async def ask_pnr(request: Request):
    values = await read_input(request)

    # First visit: no input yet, so ask for the number.
    if not (values.get("Digits") or values.get("SpeechResult")):
        return ask("/ask-pnr", "Please say or enter your ten digit PNR number.", num_digits=10)

    pnr = read_number(values)
    if len(pnr) != 10:
        return ask("/ask-pnr", "Invalid PNR number. Please say or enter all ten digits.", num_digits=10)

    response = twilio.twiml.voice_response.VoiceResponse()
    data = find_pnr(pnr)
    if data:
        response.say(f"PNR number {' '.join(pnr)}. Your ticket is {data['status']}.")
    else:
        response.say(f"PNR number {' '.join(pnr)} was not found.")
    return anything_else(response)


# ---------------------------------------------------------------- train status
@app.api_route("/ask-train", methods=["GET", "POST"])
async def ask_train():
    return ask("/train-status", "Please say or enter your five digit train number.", num_digits=5)


@app.api_route("/train-status", methods=["GET", "POST"])
async def train_status(request: Request):
    train_number = read_number(await read_input(request))
    if len(train_number) != 5:
        return ask("/train-status", "Please say or enter a valid five digit train number.", num_digits=5)

    response = twilio.twiml.voice_response.VoiceResponse()
    data = get_train_status(train_number)
    if data:
        response.say(
            f"Train number {' '.join(train_number)} is currently at {data['current_station']} "
            f"and running {data['delay']} minutes late."
        )
    else:
        response.say("Unable to fetch train running status right now.")
    return anything_else(response)


# ---------------------------------------------------------------- train schedule
@app.api_route("/ask-schedule", methods=["GET", "POST"])
async def ask_schedule():
    return ask("/train-schedule", "Please say or enter the five digit train number.", num_digits=5)


@app.api_route("/train-schedule", methods=["GET", "POST"])
async def train_schedule(request: Request):
    train_number = read_number(await read_input(request))
    if len(train_number) != 5:
        return ask("/train-schedule", "Please say or enter a valid five digit train number.", num_digits=5)

    response = twilio.twiml.voice_response.VoiceResponse()
    data = get_train_schedule(train_number)
    if data:
        response.say(
            f"Train {' '.join(train_number)} starts from {data['source']} "
            f"and ends at {data['destination']}."
        )
    else:
        response.say("Unable to fetch train schedule.")
    return anything_else(response)


# ---------------------------------------------------------------- booking
# The answers travel in the callback URL, not in server memory, so a call keeps
# its details across restarts, multiple workers and serverless instances.
BOOKING_FIELDS = ("origin", "destination", "date", "class")


def with_details(path, details):
    return f"{path}?{urlencode(details)}" if details else path


async def booking_step(request, field, path, retry_prompt):
    """Add one spoken answer. Return (details, None) or (None, retry response)."""
    values = await read_input(request)
    details = {key: request.query_params[key]
               for key in BOOKING_FIELDS if key in request.query_params}
    answer = values.get("SpeechResult")
    if not answer:
        return None, ask(with_details(path, details), retry_prompt, input_type="speech")

    # Every earlier answer must be present before this one is accepted.
    if any(key not in details for key in BOOKING_FIELDS[:BOOKING_FIELDS.index(field)]):
        response = twilio.twiml.voice_response.VoiceResponse()
        response.say("Sorry, I lost your booking details. Let us start again.")
        response.redirect("/ask-origin")
        return None, twiml(response)

    details[field] = answer
    return details, None


@app.api_route("/ask-origin", methods=["GET", "POST"])
async def ask_origin():
    return ask("/process-origin", "From which station are you travelling?", input_type="speech")


@app.api_route("/process-origin", methods=["GET", "POST"])
async def process_origin(request: Request):
    details, retry = await booking_step(
        request, "origin", "/process-origin",
        "I did not hear anything. Please say the station name again.")
    return retry or ask(
        with_details("/process-destination", details),
        "Where do you want to travel?", input_type="speech")


@app.api_route("/process-destination", methods=["GET", "POST"])
async def process_destination(request: Request):
    details, retry = await booking_step(
        request, "destination", "/process-destination",
        "I did not hear anything. Please say your destination again.")
    return retry or ask(
        with_details("/process-date", details),
        "What date do you want to travel?", input_type="speech")


@app.api_route("/process-date", methods=["GET", "POST"])
async def process_date(request: Request):
    details, retry = await booking_step(
        request, "date", "/process-date",
        "I did not hear anything. Please say the travel date again.")
    return retry or ask(
        with_details("/process-class", details),
        "Which class would you like to travel? You can say sleeper, AC 3 tier, or AC 2 tier.",
        input_type="speech")


@app.api_route("/process-class", methods=["GET", "POST"])
async def process_class(request: Request):
    details, retry = await booking_step(
        request, "class", "/process-class",
        "I did not hear anything. Please say the class again.")
    return retry or ask(
        with_details("/confirm-booking", details),
        f"You want to travel from {details['origin']} to {details['destination']} "
        f"on {details['date']} in {details['class']} class. "
        "Say yes or press 1 to confirm booking.",
        num_digits=1,
        timeout=5)


@app.api_route("/confirm-booking", methods=["GET", "POST"])
async def confirm_booking(request: Request):
    values = await read_input(request)
    text = (values.get("SpeechResult") or "").lower()
    digits = values.get("Digits")
    details = {key: request.query_params.get(key) for key in BOOKING_FIELDS}
    complete = all(details.values())

    said_no = has_word(text, "no", "not", "don't", "cancel", "wrong")
    said_yes = has_word(text, "yes", "yeah", "yup", "confirm", "correct")
    confirmed = digits == "1" or (said_yes and not said_no)

    response = twilio.twiml.voice_response.VoiceResponse()
    if confirmed and complete:
        pnr = str(random.randint(1000000000, 9999999999))
        bookings[pnr] = {**details, "status": "Booked"}  # kept in memory only
        response.say("Please confirm your ticket on the IRCTC website.")
        response.say("Thank you for using IRCTC enquiry system.")
    elif confirmed:
        response.say("Sorry, I lost your booking details. Please start a new booking.")
    else:
        response.say("Your booking has been cancelled. You can start a new booking anytime.")
    return anything_else(response)


# ---------------------------------------------------------------- cancellation
@app.api_route("/ask-cancel-pnr", methods=["GET", "POST"])
async def ask_cancel_pnr():
    return ask("/cancel-ticket",
               "Please say or enter your ten digit PNR number to cancel your ticket.",
               num_digits=10)


@app.api_route("/cancel-ticket", methods=["GET", "POST"])
async def cancel_ticket(request: Request):
    pnr = read_number(await read_input(request))
    if len(pnr) != 10:
        return ask("/cancel-ticket",
                   "Invalid PNR number. Please say or enter all ten digits.", num_digits=10)
    data = find_pnr(pnr)

    response = twilio.twiml.voice_response.VoiceResponse()
    if data:
        bookings[pnr] = {**data, "status": "Cancelled"}
        try:
            save_bookings(bookings)
        except OSError as error:
            print(f"Could not save bookings: {error}")
        response.say(f"Your ticket with PNR {' '.join(pnr)} has been cancelled successfully.")
    else:
        response.say(f"PNR number {' '.join(pnr)} was not found.")
    response.hangup()
    return twiml(response)
