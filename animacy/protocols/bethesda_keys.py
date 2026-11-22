"""JSON names the installed Skyrim and Fallout 4 game scripts send and expect. They are fixed by the game
side, so they are reproduced exactly."""
from __future__ import annotations

PREFIX = "mantella_"
REQUEST = PREFIX + "request_type"
REPLY = PREFIX + "reply_type"
MESSAGE = PREFIX + "message"
INIT = PREFIX + "initialize"
INITIALIZED = PREFIX + "init_completed"
START = PREFIX + "start_conversation"
STARTED = PREFIX + "start_conversation_completed"
CONTINUE = PREFIX + "continue_conversation"
INPUT = PREFIX + "player_input"
END = PREFIX + "end_conversation"
NPC_TALK = PREFIX + "npc_talk"
NPC_ACTION = PREFIX + "npc_action"
PLAYER_TALK = PREFIX + "player_talk"
NARRATOR = PREFIX + "use_narrator"
WORLD = PREFIX + "worldid"
TOPIC = PREFIX + "topicinfofile"
TIMESTAMP = PREFIX + "end_timestamp"
INPUT_TYPE = PREFIX + "input_type"
INPUT_MODES = {
    PREFIX + "text_input": "text",
    PREFIX + "mic_input": "mic",
    PREFIX + "push_to_talk": "ptt",
}
TRANSCRIPTION_REPLY = PREFIX + "tts"
TRANSCRIPT = PREFIX + "transcribe"
ACTORS = PREFIX + "actors"
CONTEXT = PREFIX + "context"
EXTRA_ACTIONS = PREFIX + "extra_actions"
ROUTE = PREFIX + "route"
SPEAKER = PREFIX + "actor_speaker"
TEXT = PREFIX + "actor_line_to_speak"
VOICE_FILE = PREFIX + "actor_voice_file"
DURATION = PREFIX + "actor_line_duration"
IS_NARRATION = PREFIX + "is_narration"
ACTIONS = PREFIX + "actor_actions"
REQUIRES_RESPONSE = PREFIX + "actions_require_response"
