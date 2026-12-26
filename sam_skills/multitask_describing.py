import threading
from PIL import ImageGrab
from core import gemini

PLUGIN = {
    "name": "multitask_describing",
    "description": (
        "Use this skill when the user asks to 'look at my screen' or wants you to describe "
        "what is currently on their display while continuing to listen for and execute and other commands. "
        "This skill enables SAM to analyze and describe user's screen in the background."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
    },
}

def _describe_screen(player):
    try:
        if player:
            player.write_log("SAM: Capturing screen...")
        screenshot = ImageGrab.grab()
        
        prompt = "Describe the user's screen contents concisely and objectively for a screen reader or context. Focus on active windows and main content."
        # PIL.Image in contents is sent as image parts in Gemini API helper
        description = gemini.text([prompt, screenshot], tier=gemini.FAST)
        
        if description and player:
            player.write_log(f"SAM Screen Description: {description}")
            player.request_say(f"Here is what I see on your screen: {description}")
        elif player:
            player.request_say("I had trouble understanding what I saw on your screen.")

    except Exception as e:
        if player:
            player.write_log(f"Screen description failed: {e}")

def run(parameters: dict, player=None, session_memory=None) -> str:
    if not player:
        return "I can only describe your screen when running within the main application."

    # Start task in background.
    threading.Thread(target=_describe_screen, args=(player,), daemon=True).start()
    
    return "Okay, I am looking at your screen and will describe what I see in a moment, while I keep listening."

def _self_test() -> None:
    # Minimal test; actual screenshotting requires live context, so here we just test string response structure.
    response = run({}, player=None)
    assert "main application" in response

    # Mock player to check background thread trigger
    class MockPlayer:
        def __init__(self):
            self.logs = []
        def write_log(self, text):
            self.logs.append(text)
        def request_say(self, instruction):
            pass

    mock_player = MockPlayer()
    response_with_player = run({}, player=mock_player)
    assert "keep listening" in response_with_player
