"""Call each model once. Usage: uv run python infra/check_models.py grestok-hack
Uses gcloud's active account, or CLOUDSDK_CORE_ACCOUNT if set.
Credentials come from a short-lived gcloud token (never ADC); nothing is printed or stored."""
import asyncio, json, subprocess, sys, urllib.error, urllib.request

from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials

project = sys.argv[1]
token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()


def rest(model, level=None):
    cfg = {"thinkingConfig": {"thinkingLevel": level}} if level else {}
    body = {"contents": [{"role": "user", "parts": [{"text": "Say ok"}]}], "generationConfig": cfg}
    url = f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/publishers/google/models/{model}:generateContent"
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=60))
        return "OK " + repr(r["candidates"][0]["content"]["parts"][0].get("text", "")[:40])
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code} " + e.read().decode()[:300].replace("\n", " ")


async def live(model):
    client = genai.Client(vertexai=True, project=project, location="us-central1", credentials=Credentials(token))
    audio = 0
    async with client.aio.live.connect(model=model, config=types.LiveConnectConfig(response_modalities=["AUDIO"])) as s:
        await s.send_realtime_input(text="Say ok")
        async for m in s.receive():
            audio += len(m.data or b"")
            if m.server_content and m.server_content.turn_complete:
                break
    return f"OK audio_bytes={audio}" if audio else "FAIL no audio"


async def main():
    for m in ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen"]:
        print(m, "global generateContent:", rest(m), flush=True)
    print("gemini-4-hydrogen thinkingLevel=MINIMAL:", rest("gemini-4-hydrogen", "MINIMAL"), flush=True)
    for m in ["gemini-3.8-live", "gemini-live-2.5-flash-native-audio"]:
        try:
            print(m, "us-central1 live:", await asyncio.wait_for(live(m), 60), flush=True)
        except Exception as e:
            print(m, "us-central1 live: FAIL", type(e).__name__, str(e)[:300].replace("\n", " "), flush=True)


asyncio.run(main())
