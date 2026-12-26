import random

PLUGIN = {
    "name": "randomizer",
    "description": "Rolls a die with a specified number of sides (defaulting to 6) or flips a coin.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "type": {
                "type": "STRING",
                "description": "Whether to perform a 'dice' roll or a 'coin' flip.",
            },
            "sides": {
                "type": "INTEGER",
                "description": "The number of sides for the die roll. Defaults to 6 if not specified.",
            },
        },
        "required": ["type"],
    },
}

def _sides(value) -> int:
    """The model sends numbers as 20, 20.0 or "20"; anything unusable means 6."""
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return 6
    return n if n >= 2 else 6


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        params = parameters or {}
        action_type = str(params.get("type") or "").strip().lower()
        if action_type in ("coin", "toss", "flip", "sikka"):
            result = random.choice(["heads", "tails"])
            result_text = f"It's {result}."
        elif action_type in ("dice", "die", "roll", "") or "dice" in action_type:
            sides = _sides(params.get("sides", 6))
            roll = random.randint(1, sides)
            result_text = f"Rolled a {sides}-sided die and got {roll}."
        else:
            result_text = "I can only flip a coin or roll a die."
    except Exception:
        result_text = "Sorry, I encountered an error trying to do that."

    if player:
        try:
            player.write_log(f"SAM: {result_text}")
        except Exception:
            pass

    return result_text
