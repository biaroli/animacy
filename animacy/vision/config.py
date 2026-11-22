"""Settings for game-window screenshots sent to models that can see images."""
from __future__ import annotations

from animacy.core.settings import Setting, register

VISION_MODES = ("off", "on_request", "every_turn")

register(
    Setting("vision_mode", "choice", "off", "vision", "让 NPC 看见游戏画面", "Let NPCs see the game",
            "off：不截图。on_request：你说「看看」这类话、或 NPC 要看时，截一张游戏画面给它。every_turn：你每说一句都带一张。"
            "所用模型要能看图。",
            "off: no screenshots. on_request: a screenshot of the game goes along when you say something like "
            "\"take a look\" or the NPC asks to look. every_turn: one goes along with everything you say. The model "
            "has to accept images.", choices=VISION_MODES),
    Setting("vision_max_size", "int", 1024, "vision", "截图最长边（像素）", "Screenshot size, longest side (px)",
            "截图缩到这个大小再发给模型。小一些更快、更省钱，大一些细节更多。",
            "Screenshots are scaled down to this size before they are sent. Smaller is faster and cheaper, larger "
            "shows more detail.", minimum=256, maximum=4096),
    Setting("vision_window_title", "str", "", "vision", "游戏窗口标题", "Game window title",
            "截哪个窗口：窗口标题或其中一部分。留空用游戏配置里的标题（例如 Skyrim Special Edition）。",
            "Which window to capture: its title or part of it. Empty: the title from the game profile (for example "
            "Skyrim Special Edition).", advanced=True),
    Setting("vision_phrases", "list", ["看看", "看一下", "look at", "take a look"], "vision",
            "让 NPC 看一眼的话", "Phrases that ask NPCs to look",
            "on_request 模式下，你说的话里有这些词，就截一张游戏画面给 NPC 看。",
            "In on_request mode, a screenshot goes along when what you say contains one of these."),
)
