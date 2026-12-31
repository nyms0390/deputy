"""Names and classifications shared by desktop dispatch, tool schemas and the gate.

Implementations stay in Executor; these are the fixed actions the model can ask for.
"""

# Button, click count, and the name shown with the result.
CLICKS = {
    "left_click": ("left", 1, "Left click"),
    "right_click": ("right", 1, "Right click"),
    "middle_click": ("middle", 1, "Middle click"),
    "double_click": ("left", 2, "Double click"),
    "triple_click": ("left", 3, "Triple click"),
}

# Observations are separate calls; a batch returns only its final screenshot.
BATCHABLE = (
    *CLICKS, "left_click_drag", "mouse_move", "left_mouse_down", "left_mouse_up", "scroll", "type", "key", "hold_key",
    "wait",
)

# Keyboard input follows focus rather than a point that can be marked on the screen.
KEYBOARD = ("type", "key", "hold_key")

# Every action the model can ask for; the batch is a tool which dispatches them, rather than an action of its own.
ACTIONS = ("screenshot", "zoom", "cursor_position", *BATCHABLE)
