# IRCTC Enquiry IVR

A phone menu (FastAPI + Twilio) for PNR status, train status, train schedule,
ticket booking and cancellation. It is a demo: train status and schedule are
fixed sample values (`api.py`), PNR data comes from `irctc.json`, and no real
IRCTC booking is made.

## Run locally

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn main:app --reload
```

Open http://127.0.0.1:8000 (health check) or http://127.0.0.1:8000/docs.
Run tests with `pytest`.

## Deploy

**Render:** New > Blueprint, pick this repository (`render.yaml`), then enter the
environment variables.

**Docker:** `docker build -t irctc-ivr . && docker run -p 8000:8000 --env-file .env irctc-ivr`

**Vercel:** it can serve `main.py`, but cancellations and bookings are not kept
(read-only disk, short-lived instances).

## Connect Twilio

In the Twilio console, open your phone number and set **A call comes in** to
Webhook, `https://YOUR-APP-URL/voice`, HTTP POST.

## Outbound call (optional)

Copy `.env.example` to `.env` and set the variables in `.env`, then:

```bash
curl -H "X-Trigger-Token: YOUR_TRIGGER_TOKEN" https://YOUR-APP-URL/trigger-call
```

## Limitations

- Bookings are kept in memory and cancellations in a local file. Both can be lost
  on redeploy; use a database for real data.
- Webhooks do not verify Twilio's request signature, so anyone who knows the URL
  can call them, including cancelling a PNR. Add verification before using real data.
- The Hindi menu is not implemented.
