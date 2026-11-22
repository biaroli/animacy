"""Settings for voice input (microphone, push-to-talk, barge-in) and for playing NPC voices on this PC."""
from __future__ import annotations

from animacy.core.settings import Setting, register

INPUT_MODES = ("text", "ptt", "mic")
PLAYBACK_MODES = ("game", "local_stream", "first_line_local")
DEFAULT_HOTKEY = "V"

register(
    Setting("input_mode", "choice", "text", "stt", "怎么跟 NPC 说话", "How you talk to NPCs",
            "text：在游戏里打字。ptt：按住按键说话，松开就发出去。mic：听到停顿就提交。"
            "旧版 Skyrim 游戏端请求麦克风时，选 ptt 可改用按键说话。",
            "text: type in the game. ptt: hold the push-to-talk key while you speak and release it to send. "
            "mic: a short pause ends what you said. Choose ptt to use push-to-talk with older Skyrim clients "
            "that request microphone input.",
            choices=INPUT_MODES),
    Setting("mic_device", "str", "", "stt", "麦克风", "Microphone",
            "麦克风名字的一部分（例如 USB、Headset）或编号。留空用 Windows 默认录音设备。",
            "Part of the microphone's name (for example USB or Headset) or its number. Empty: the Windows default "
            "recording device."),
    Setting("ptt_hotkey", "str", DEFAULT_HOTKEY, "stt", "按键说话的键", "Push-to-talk key",
            "按住这个键说话。可以写字母、数字、F1 到 F24、SPACE、CAPSLOCK、SHIFT、CTRL、ALT、BACKQUOTE（~ 键）、"
            "NUMPAD0 到 NUMPAD9、MOUSE4、MOUSE5（鼠标侧键）。游戏窗口不在最前面时按键不算数。",
            "Hold this key while you speak. Letters, digits, F1 to F24, SPACE, CAPSLOCK, SHIFT, CTRL, ALT, "
            "BACKQUOTE (the ~ key), NUMPAD0 to NUMPAD9, MOUSE4 and MOUSE5 (side buttons) all work. Presses do not "
            "count while the game window is not in front."),
    Setting("ptt_min_press_seconds", "float", 0.3, "stt", "最短按键时间（秒）", "Shortest key press (s)",
            "按键时间比这短就当作误触：不识别，只提示你按住再说。",
            "A press shorter than this counts as a slip: nothing is transcribed and you get a hint to hold the key.",
            minimum=0, maximum=3),
    Setting("vad_threshold", "float", 12.0, "stt", "说话要比背景声大多少（分贝）", "Speech above background (dB)",
            "麦克风模式下，声音比背景噪音大这么多分贝才算你在说话。收不到你的声音就调小；风扇、键盘声被当成说话就调大。",
            "Mic mode: sound must be this many decibels above the background noise to count as speech. Lower it "
            "when your voice is missed; raise it when fans or keyboards count as speech.",
            minimum=3, maximum=40),
    Setting("vad_silence_seconds", "float", 0.8, "stt", "停顿多久算说完（秒）", "Pause that ends speech (s)",
            "麦克风模式下，你停下这么久就算一句话说完，发去识别。调小回得更快，调大不容易在半句话时被切断。",
            "Mic mode: after a pause this long what you said is sent for transcription. Lower answers sooner; "
            "higher cuts you off mid-sentence less often.", minimum=0.2, maximum=5),
    Setting("vad_max_utterance_seconds", "float", 30.0, "stt", "一段话最长（秒）", "Longest stretch of speech (s)",
            "麦克风模式下，一直说超过这么久，先把已经说的部分发去识别，后面的接着听，一个字也不丢。",
            "Mic mode: when you talk longer than this without a pause, what you said so far is sent and listening "
            "goes on, so nothing is lost.", minimum=3, maximum=120, advanced=True),
    Setting("vad_no_speech_timeout", "float", 15.0, "stt", "多久没听到声音就提醒（秒）", "Warn after no speech (s)",
            "麦克风模式下，开始听之后这么久一直没听到你说话，就放一声提示音，方便发现麦克风没声音。0 表示不提醒。",
            "Mic mode: when nothing is heard for this long after listening starts, a short tone plays so a muted "
            "microphone is noticed. 0 turns it off.", minimum=0, maximum=600, advanced=True),
    Setting("barge_in_min_speech_ms", "int", 128, "stt", "声音持续多久才算开口（毫秒）", "Shortest speech that counts (ms)",
            "麦克风模式下，声音要持续这么久才算你开口说话，咳嗽、敲桌子不会打断 NPC。",
            "Mic mode: sound has to last this long to count as you speaking, so a cough or a knock does not "
            "interrupt the NPC.", minimum=0, maximum=2000, advanced=True),
    Setting("barge_in_backchannels", "list", ["嗯", "对", "好", "哦", "mm", "yeah", "ok"], "stt",
            "不打断 NPC 的应声词", "Acknowledgements that do not interrupt",
            "NPC 说话时你只说了这些词（例如「嗯」「对对」），NPC 接着说，不算插话。NPC 没在说话时照常发出去。",
            "While an NPC is talking, a reply made only of these words (such as \"mm\" or \"yeah yeah\") lets the "
            "NPC go on instead of interrupting. When no NPC is talking they are sent as usual."),
    Setting("cancel_phrases", "list", ["算了", "取消", "never mind"], "stt", "撤回刚说的话", "Phrases that take it back",
            "你说的话只有这一句，或者最后一句是它（例如「我想问一下，算了」），这段话就不发给 NPC。",
            "When what you said is only this phrase, or ends with it as a separate phrase (\"I wanted to ask, never "
            "mind\"), it is not sent to the NPC."),
    Setting("voice_playback", "choice", "game", "tts", "NPC 的声音在哪里放", "Where NPC voices play",
            "game：语音文件交给游戏，在 NPC 身上播放，有口型。local_stream：电脑扬声器空着时，每句边合成边在电脑上播，"
            "字幕照常进游戏。first_line_local：只有第一句在电脑上边合成边播，后面的交给游戏。",
            "game: voice files go to the game and play on the NPC, with lip sync. local_stream: while the PC "
            "speakers are free, each line plays there as it is synthesised; subtitles still go to the game. "
            "first_line_local: only the first line plays on the PC as it is synthesised; the rest go to the game.",
            choices=PLAYBACK_MODES),
    Setting("playback_device", "str", "", "tts", "电脑上的播放设备", "PC playback device",
            "local_stream 和 first_line_local 用的扬声器或耳机：名字的一部分或编号。留空用 Windows 默认播放设备。",
            "Speakers or headphones for local_stream and first_line_local: part of the name or its number. Empty: "
            "the Windows default playback device."),
    Setting("reply_filler_seconds", "float", 2.5, "tts", "等多久先应一声（秒）", "Acknowledge after (s)",
            "用语音说话时，你说完这么久还没有一句回答，NPC 先用自己的声音应一声（「嗯？」「让我想想。」），"
            "这一声不记进对话。0 表示不应声。",
            "With voice input, when no line is ready this long after you stop speaking, the NPC first says a short "
            "acknowledgement in its own voice (\"Hm?\", \"Let me think.\"), kept out of the conversation record. "
            "0 turns it off.", minimum=0, maximum=30),
)
