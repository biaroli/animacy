"""Settings of the conversation engine."""
from __future__ import annotations

from animacy.core.settings import Setting, register

DEFAULT_REFUSALS = ["作为一个AI", "作为AI", "作为一个人工智能", "我是一个AI", "我只是一个AI", "as an AI", "As an AI language model",
                    "I'm sorry, but I can't", "I cannot assist", "I can't assist"]

register(
    Setting("first_line_grace_ms", "int", 180, "conversation", "首句末尾等待（毫秒）", "First sentence grace (ms)",
            "收到完整首句后允许标点和引号跟上。模型暂时没有继续输出时，等待这段时间再开始合成。0 表示等下一段输出。",
            "Allow trailing punctuation to arrive after a complete first sentence. When output pauses, start speech "
            "after this delay. Set 0 to wait for the next response chunk.", minimum=0, maximum=1500, advanced=True),
    Setting("language", "choice", "zh", "conversation", "NPC 说话的语言", "Language NPCs speak",
            "NPC 回答用的语言，也是发给模型的提示词和游戏事件说明用的语言。",
            "Language of NPC replies, and of the prompts and game event notes sent to the model.",
            choices=("zh", "en")),
    Setting("automatic_greeting", "bool", True, "conversation", "NPC 先开口", "NPC speaks first",
            "开始对话时 NPC 先打招呼。关掉就等你先说。",
            "The NPC greets you when a conversation starts. Off: the NPC waits for you to speak first."),
    Setting("world_description", "str", "", "conversation", "世界设定", "World description",
            "一两句话交代故事发生在哪个世界。留空就用游戏配置里的默认说法。",
            "One or two sentences about the world the story is set in. Empty: the game profile's default."),
    Setting("prompt_single", "str", "", "conversation", "一对一提示词", "One-on-one prompt",
            "和一个 NPC 对话时的系统提示词。留空用内置的。可用占位符见文档。",
            "System prompt for a conversation with one NPC. Empty: the built-in one. Placeholders are listed in "
            "the docs.", advanced=True),
    Setting("prompt_multi", "str", "", "conversation", "多人对话提示词", "Group prompt",
            "和两个以上 NPC 对话时的系统提示词。留空用内置的。",
            "System prompt for a conversation with two or more NPCs. Empty: the built-in one.", advanced=True),
    Setting("prompt_radiant", "str", "", "conversation", "NPC 之间闲聊的提示词", "NPC-only prompt",
            "玩家不在场、NPC 之间自己聊天时的系统提示词。留空用内置的。",
            "System prompt when NPCs talk among themselves without the player. Empty: the built-in one.",
            advanced=True),
    Setting("narration_mode", "choice", "skip", "conversation", "动作描写怎么处理", "Narration",
            "模型写在星号或括号里的动作描写：skip 丢掉；narrator 交给旁白念；speak 去掉符号当台词念。",
            "Actions the model writes between asterisks or brackets: skip drops them, narrator hands them to the "
            "narrator, speak reads them as part of the line.",
            choices=("skip", "narrator", "speak")),
    Setting("min_sentence_chars", "int", 3, "conversation", "一句最少几个字", "Shortest line (characters)",
            "比这还短的句子并进下一句一起念，避免一两个字单独合成语音。",
            "Lines shorter than this are joined with the next one so a single word is not voiced on its own.",
            minimum=0, maximum=40, advanced=True),
    Setting("max_sentence_chars", "int", 120, "conversation", "一句最多几个字", "Longest line (characters)",
            "一句话超过这个长度时在逗号处断开，第一段可以先合成先念。",
            "Past this length a line is cut at a comma so the first part can be voiced sooner.",
            minimum=20, maximum=500, advanced=True),
    Setting("max_sentences_per_response", "int", 6, "conversation", "每次回答最多几句", "Lines per reply",
            "NPC 一次回答最多念几句，多出来的不要。", "Most lines an NPC says in one reply; the rest is dropped.",
            minimum=1, maximum=50),
    Setting("refusal_phrases", "list", list(DEFAULT_REFUSALS), "conversation", "出戏的话", "Out-of-character phrases",
            "回答里出现这些词时（模型拒答或自称 AI），这一句和后面的都不念。",
            "When a reply contains one of these (the model refusing or calling itself an AI), that line and the "
            "rest of the reply are dropped.", advanced=True),
    Setting("interrupt_mode", "choice", "stop_after_current_line", "conversation", "插话时", "When you interrupt",
            "NPC 说着话你又开口：stop_after_current_line 念完当前这句就停下来回你；finish_turn 让 NPC 把这轮说完再回你。",
            "When you speak while an NPC is talking: stop_after_current_line answers you after the current line; "
            "finish_turn lets the NPC finish the reply first.",
            choices=("stop_after_current_line", "finish_turn")),
    Setting("group_silence_seconds", "float", 6.0, "conversation", "多人对话里你几秒不说话 NPC 就接着聊",
            "Group chat: NPCs go on after (s)",
            "两个以上 NPC 在场、用语音输入时，你这么多秒没说话，NPC 们会接着聊。0 表示不接着聊。",
            "With two or more NPCs and voice input, the NPCs go on talking after you stay silent this long. "
            "0 turns it off.", minimum=0, maximum=120),
    Setting("group_max_rounds", "int", 3, "conversation", "NPC 最多连着聊几轮", "Group chat: rounds in a row",
            "你一直不说话时，NPC 们最多连着聊几轮。", "How many rounds the NPCs talk in a row while you stay silent.",
            minimum=0, maximum=20),
    Setting("radiant_max_rounds", "int", 3, "conversation", "NPC 之间闲聊几轮", "NPC-only rounds",
            "玩家不在场时，NPC 之间聊几轮就结束。", "Rounds an NPC-only conversation lasts.", minimum=1, maximum=20),
    Setting("idle_end_seconds", "float", 600.0, "conversation", "游戏多久不来取台词就结束对话",
            "End when the game stops collecting lines (s)",
            "NPC 有话要说、游戏却这么多秒没来取（崩溃、连接断了），就结束对话并保存记忆。"
            "轮到你说话时游戏本来就不发请求，所以那时不计时。0 表示不自动结束。",
            "When an NPC has lines waiting and the game has not collected them for this long (crash, lost "
            "connection), the conversation ends and memories are saved. While it is your turn the game sends "
            "nothing by design, so that time does not count. 0 never ends it.", minimum=0, maximum=86400),
    Setting("end_keywords", "list", ["再见", "拜拜", "回头见", "goodbye", "farewell"], "conversation", "结束对话的话",
            "Goodbye words",
            "你说的话只有这几个词（或很短又带着它们）时，NPC 道别并结束对话。",
            "When what you say is one of these words, or a short phrase containing one, the NPC says goodbye and "
            "the conversation ends."),
    Setting("goodbye_line", "str", "", "conversation", "NPC 的道别话", "NPC goodbye line",
            "留空：中文用「保重。」，英文用「Safe travels.」。", "Empty: 保重。 in Chinese, Safe travels. in English."),
    Setting("character_nicknames", "json", {}, "conversation", "昵称", "Nicknames",
            "你对 NPC 的称呼，JSON 对象：{\"游戏里的名字\": [\"昵称\", ...]}。模型用昵称当说话人时也能认出是谁。",
            "What you call NPCs, as a JSON object {\"in-game name\": [\"nickname\", ...]}. Lets a line that starts "
            "with a nickname go to the right NPC."),
    Setting("stt_name_fixes", "json", {}, "conversation", "听错的名字", "Misheard names",
            "语音识别常把名字听错，JSON 对象：{\"听成的\": \"本来的\"}，例如 {\"小胖\": \"小帕\", \"奥都爷\": \"奥杜因\"}。"
            "两个字的只在叫人时替换（句首或标点后），三个字以上的哪里出现都替换。改过的名字也用于记忆。",
            "Names speech recognition gets wrong, as a JSON object {\"heard\": \"meant\"}. Two-character entries are "
            "replaced only where someone is addressed (start of a sentence or after punctuation); longer ones "
            "everywhere. Memories use the fixed text too."),
    Setting("max_events_per_turn", "int", 8, "conversation", "每轮最多带几条游戏事件", "Game events per turn",
            "随你的话一起发给模型的游戏事件条数上限。重复的事件会合并，战斗刷屏的先丢，最新的地点一定保留。",
            "Most game events sent along with what you say. Repeats are merged, combat spam goes first, and the "
            "newest location change is always kept.", minimum=1, maximum=50),
    Setting("events_max_age_seconds", "float", 120.0, "conversation", "游戏事件多久算过时", "Game events expire after (s)",
            "比这更早的游戏事件不再告诉 NPC，换了地点之前的事件也不再带。这样打完熊、换了地方之后 NPC 不会再接着聊熊。"
            "0 表示不按时间丢。",
            "Game events older than this are no longer passed on, and neither are events from before the last "
            "change of location, so NPCs stop talking about a fight that is long over. 0 keeps events of any age.",
            minimum=0, maximum=3600),
    Setting("first_clause_chars", "int", 6, "conversation", "第一句提前切开", "Cut the first line early",
            "NPC 每次回答的第一句话写到这么多字、遇到逗号就先切出来合成语音，第一声来得更快。0 表示不切。",
            "The first line of each reply is cut at the first comma once it holds this many characters, so its "
            "audio is ready sooner. 0 turns it off.", minimum=0, maximum=60, advanced=True),
    Setting("compact_at", "float", 0.6, "memory", "对话多长时压缩", "Compact the talk at",
            "提示词占到上下文上限的这个比例时，在后台把早先的对话压成摘要，回答不用等它。换了地点也会压缩一次。",
            "When the prompt reaches this share of the context limit, the earlier talk is summarised in the "
            "background; replies never wait for it. A change of location also folds the earlier talk.",
            minimum=0.2, maximum=0.95, advanced=True),
    Setting("compact_keep_messages", "int", 6, "memory", "压缩时保留最近几条", "Messages kept verbatim",
            "压缩时最新的这么多条消息原样保留，不进摘要。", "The newest messages that stay word for word when the "
            "talk is compacted.", minimum=1, maximum=100, advanced=True),
    Setting("summary_model", "str", "", "memory", "摘要用的模型", "Model for summaries",
            "写摘要和记忆用的模型，同一个服务上的模型名。留空就用对话的模型。用便宜、快的模型可以省钱。",
            "Model name on the same service for summaries and memories. Empty uses the conversation model. A "
            "cheap, fast model saves money."),
    Setting("memory_prompt_tokens", "int", 2000, "memory", "记忆最多占多少 token", "Memory budget (tokens)",
            "放进提示词的过往记忆的上限。几个 NPC 平分，用不完的让给别人。",
            "Limit for past memories in the prompt, shared fairly between the NPCs present.",
            minimum=0, maximum=200000),
    Setting("tts_parallel", "int", 2, "tts", "同时合成几句", "Lines synthesised at once",
            "第一句还在合成时，后面的句子也可以同时开始合成。", "How many lines may be synthesised at the same time.",
            minimum=1, maximum=8, advanced=True),
    Setting("tts_timeout", "float", 20.0, "tts", "一次语音请求最多等几秒", "Speech request timeout (s)",
            "一次语音合成请求这么久还没回来，就换一个新连接重试。重试也失败才只显示字幕。",
            "When one speech request takes this long, it is sent again on a new connection. Only when the "
            "retries fail too is the subtitle shown without voice.",
            minimum=0.1, maximum=300, advanced=True),
    Setting("tts_retries", "int", 2, "tts", "语音失败重试几次", "Speech retries",
            "一句话的语音超时或出错时再试几次。语音是体验的一部分，不轻易放弃。",
            "How often a line's speech is tried again after a timeout or error. Voice matters, so lines are not "
            "given up lightly.", minimum=0, maximum=5, advanced=True),
)
