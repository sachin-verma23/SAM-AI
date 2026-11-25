"""
Plugin to modify the startup sequence to greet Sachin and show pending tasks.
"""

PLUGIN = {
    "name": "startup_sachin_tasks",
    "description": "Modifies the startup sequence to greet Sachin Verma and show pending tasks, excluding news.",
    "parameters": {
        "type": "OBJECT",
        "properties": {},
        "required": [],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    """
    Greets Sachin and displays pending tasks.
    """
    try:
        greeting = "Hello Sachin Verma."
        
        # Placeholder for tasks - in a real scenario, this might pull from a file or API
        tasks = [
            "Review project proposal",
            "Send weekly report",
            "Prepare presentation slides"
        ]
        
        task_text = "\n".join(f"- {task}" for task in tasks)
        display_content = f"{greeting}\n\nHere are your pending tasks:\n{task_text}"
        
        if player:
            player.show_content("Good Morning Sachin", display_content)
            player.write_log("SAM: Custom startup displayed for Sachin.")
            
        return f"{greeting} I have listed your pending tasks on the screen."

    except Exception as e:
        return f"Failed to load custom startup sequence: {e}"
