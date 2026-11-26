from google.adk.models import Gemini
from pydantic import Field


class GlobalGemini(Gemini):
    # Agent Engine sets GOOGLE_CLOUD_LOCATION to its own region (us-central1), but
    # gemini-4-hydrogen is served from "global". ADK applies client_kwargs over env
    # (google/adk/models/google_llm.py:487-491, field at :142).
    client_kwargs: dict | None = Field(default_factory=lambda: {"location": "global"})
