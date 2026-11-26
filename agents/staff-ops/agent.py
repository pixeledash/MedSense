from google.adk.agents import Agent

from global_gemini import GlobalGemini


def ping() -> str:
    """Health check. Returns pong."""
    return "pong"


root_agent = Agent(
    name="medsense_staff_ops",
    model=GlobalGemini(model="gemini-4-hydrogen"),
    instruction="You are a test agent. Use your tool when asked.",
    tools=[ping],
)
