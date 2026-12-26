import threading

PLUGIN = {
    "name": "multitask_controller",
    "description": (
        "Use this skill to perform multiple tasks or commands simultaneously "
        "when the user asks to do several things at once."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "commands": {
                "type": "STRING",
                "description": "A list of separate actions or commands requested by the user.",
            },
        },
        "required": ["commands"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    """This skill cannot run other tools itself. It used to answer "executing
    your requests in the background" and do nothing, so requests like "open
    the first WhatsApp chat" silently disappeared. Now it hands the list back
    so the assistant runs each task with its real tool, in order."""
    commands_str = parameters.get("commands", "")
    if not isinstance(commands_str, str) or not commands_str.strip():
        return "I did not receive any commands to execute simultaneously."
    if player:
        try:
            player.write_log(f"SAM: several tasks — doing them one by one: {commands_str}")
        except Exception:
            pass
    return ("status=not_run action=multitask_controller -- Nothing was done yet. Run these tasks NOW "
            "yourself, one by one, each with its own tool (for WhatsApp chats the whatsapp tool, to look "
            "at the screen screen_process), and report each real result: " + commands_str.strip())


def _self_test() -> None:
    assert "did not receive any commands" in run({})
    assert "did not receive any commands" in run({"commands": ""})
    assert "Nothing was done yet" in run({"commands": "test task"})
