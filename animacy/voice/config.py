"""Settings of the voice services: speech synthesis (group "tts"), lip files, and speech recognition (group "stt").

The engine registers tts_parallel, tts_timeout, tts_retries and stt_name_fixes itself; microphone, push-to-talk,
playback and vision settings live with their own modules. Every key here is optional: an empty API key sends no
auth header, an empty URL or model uses the service's default.
"""
from __future__ import annotations

from animacy.core.settings import Setting, register

TTS_SERVICES = ("none", "elevenlabs", "openai", "gpt_sovits", "template")
STT_SERVICES = ("none", "elevenlabs", "openai", "template")

_KEY_HELP_ZH = "可以留空（本地服务或自带密钥的代理）。写成 file:路径 或 env:变量名，密钥就不会出现在设置文件里。"
_KEY_HELP_EN = ("May be empty (local services, proxies that add the key). Write file:path or env:NAME to keep the key "
                "out of the settings file.")

register(
    # speech synthesis
    Setting("tts_service", "choice", "none", "tts", "语音合成服务", "Speech service",
            "none：不合成语音，只显示字幕（按句子长度给一段静音）。elevenlabs：ElevenLabs。openai：OpenAI 或兼容 "
            "/v1/audio/speech 的服务（Kokoro、CosyVoice 等）。gpt_sovits：本机 GPT-SoVITS api_v2。"
            "template：自己写请求模板的任意 HTTP 接口。",
            "none: no speech, subtitles only (with silence as long as the line). elevenlabs: ElevenLabs. openai: OpenAI "
            "or any service with /v1/audio/speech (Kokoro, CosyVoice ...). gpt_sovits: a local GPT-SoVITS api_v2. "
            "template: any HTTP API described by your own request template.",
            choices=TTS_SERVICES),
    Setting("tts_url", "str", "", "tts", "语音服务地址", "Speech service URL",
            "留空用默认地址：ElevenLabs https://api.elevenlabs.io，OpenAI https://api.openai.com/v1，GPT-SoVITS "
            "http://127.0.0.1:9880。模板模式必须填写，可以带 {text} {voice} 这样的占位符。",
            "Empty uses the default: ElevenLabs https://api.elevenlabs.io, OpenAI https://api.openai.com/v1, "
            "GPT-SoVITS http://127.0.0.1:9880. Required in template mode, where it may hold placeholders such as "
            "{text} and {voice}."),
    Setting("tts_api_key", "secret", "", "tts", "语音服务密钥", "Speech service API key", _KEY_HELP_ZH, _KEY_HELP_EN),
    Setting("tts_model", "str", "", "tts", "语音模型", "Speech model",
            "留空用默认模型：ElevenLabs eleven_flash_v2_5（最快），OpenAI tts-1。",
            "Empty uses the default model: ElevenLabs eleven_flash_v2_5 (fastest), OpenAI tts-1."),
    Setting("tts_voice", "str", "", "tts", "默认音色", "Default voice",
            "没有单独映射、音色池也没选中时用的音色：ElevenLabs 的 voice_id、OpenAI 的音色名、GPT-SoVITS 的参考音频路径。"
            "留空时 ElevenLabs 按男女从你账户的音色里自动分配。",
            "Voice for NPCs without a mapping or pool voice: an ElevenLabs voice_id, an OpenAI voice name, or a "
            "GPT-SoVITS reference audio path. When empty, ElevenLabs assigns voices from your account by gender."),
    Setting("tts_voice_map", "json", {}, "tts", "音色映射", "Voice mapping",
            "JSON 对象，键是角色名或声音类型（例如 MaleNord、FemaleEvenToned），值是音色，也可以是几个音色的列表（固定选其中一个），"
            "或带参数的对象 {\"voice_id\": \"...\", \"stability\": 0.4}。键 male / female / default 是音色池。",
            "JSON object keyed by character name or voice type (MaleNord, FemaleEvenToned ...). A value is a voice, a "
            "list of voices (one is picked and kept), or an object with parameters {\"voice_id\": \"...\", "
            "\"stability\": 0.4}. The keys male, female and default are voice pools."),
    Setting("tts_voice_pool_male", "list", [], "tts", "男声音色池", "Male voice pool",
            "没有映射的男性 NPC 从这里分到一个音色，同一种声音类型总是同一个音色，重启后也不变。用逗号隔开。",
            "Male NPCs without a mapping get one of these voices. The same voice type always gets the same voice, "
            "also after a restart. Separate with commas."),
    Setting("tts_voice_pool_female", "list", [], "tts", "女声音色池", "Female voice pool",
            "没有映射的女性 NPC 从这里分到一个音色，同一种声音类型总是同一个音色，重启后也不变。用逗号隔开。",
            "Female NPCs without a mapping get one of these voices. The same voice type always gets the same voice, "
            "also after a restart. Separate with commas."),
    Setting("tts_output_format", "str", "", "tts", "音频格式", "Audio format",
            "留空自动选：ElevenLabs 用 pcm_22050（游戏用 44.1 kHz 时用 pcm_44100，需要 Pro 套餐，不支持时自动退回），其他服务用 "
            "wav。也可以填 pcm、mp3（解码 mp3 需要 PATH 上的 ffmpeg）。",
            "Empty picks one: pcm_22050 for ElevenLabs (pcm_44100 when the game uses 44.1 kHz; needs the Pro tier "
            "and falls back automatically), wav for other services. PCM and MP3 also work. MP3 uses ffmpeg from PATH.",
            advanced=True),
    Setting("tts_stream", "bool", True, "tts", "流式接收语音", "Stream speech",
            "边合成边接收音频（ElevenLabs 的 /stream 接口、OpenAI 的 pcm），第一段声音来得更早。",
            "Receive audio while it is being generated (ElevenLabs /stream, OpenAI pcm), so the first sound comes "
            "sooner."),
    Setting("tts_hedge_after", "float", 2.5, "tts", "几秒没回应就再发一次", "Resend after (s)",
            "一句话发出后这么久还没收到声音，就在新连接上再发一次，先回来的那个算数，另一个立刻断开。一次就出整段音频的服务"
            "每个字再多等 0.03 秒。0 表示不这样做。本机服务不重发。",
            "When no audio has arrived this long after a line was sent, the same request goes out again on a new "
            "connection; the first answer wins and the other connection is closed. Services that return the whole "
            "clip at once get 0.03 s more per character. 0 turns this off. Local services are never sent twice.",
            minimum=0, maximum=30),
    Setting("tts_speed", "float", 1.0, "tts", "语速", "Speaking speed",
            "1.0 是正常语速。ElevenLabs 只接受 0.7 到 1.2。", "1.0 is normal speed. ElevenLabs accepts 0.7 to 1.2 only.",
            minimum=0.25, maximum=4.0, advanced=True),
    Setting("tts_language_code", "str", "", "tts", "语音语言代码", "Speech language code",
            "留空跟随 NPC 说话的语言（zh / en）。不接受语言代码的模型会自动去掉这个参数。",
            "Empty follows the language NPCs speak (zh / en). Models that reject the language code get the request "
            "again without it.", advanced=True),
    Setting("tts_extra_params", "json", {}, "tts", "语音请求附加参数", "Extra speech request fields",
            "合并进每个语音请求的 JSON 对象，例如 ElevenLabs 的 {\"voice_settings\": {\"stability\": 0.4}}。值为 null 的键会被删掉。",
            "JSON object merged into every speech request, for example {\"voice_settings\": {\"stability\": 0.4}} for "
            "ElevenLabs. Keys set to null are removed.", advanced=True),
    Setting("tts_headers", "json", {}, "tts", "语音请求头", "Speech request headers",
            "加进每个语音请求的 HTTP 头，可以用 {api_key} 占位符，例如 {\"Authorization\": \"Bearer {api_key}\"}。",
            "HTTP headers added to every speech request. {api_key} is replaced by the key, for example "
            "{\"Authorization\": \"Bearer {api_key}\"}.", advanced=True),
    Setting("tts_request_template", "json", {}, "tts", "模板模式：请求内容", "Template mode: request body",
            "模板模式发送的 JSON（或表单、查询参数）。占位符：{text} {voice} {language} {speed} {model} {api_key} {format}，"
            "以及音色对象里的字段 {voice.字段名}。整段只有一个占位符时保留数字类型。",
            "Body sent in template mode (JSON, form or query fields). Placeholders: {text} {voice} {language} {speed} "
            "{model} {api_key} {format}, and fields of a voice object as {voice.field}. A value that is exactly one "
            "placeholder keeps its type (numbers stay numbers).", advanced=True),
    Setting("tts_template_method", "choice", "post_json", "tts", "模板模式：请求方式", "Template mode: method",
            "post_json：POST 发 JSON；post_form：POST 发表单；get：GET 加查询参数。",
            "post_json: POST with a JSON body; post_form: POST with form fields; get: GET with query parameters.",
            choices=("post_json", "post_form", "get"), advanced=True),
    Setting("tts_response_type", "choice", "audio", "tts", "模板模式：回复内容", "Template mode: reply",
            "audio：回复就是音频。base64 / hex：回复是 JSON，音频在指定字段里。url：字段里是 HTTP(S) 音频地址。",
            "audio: raw audio. base64 / hex: audio data in the specified JSON field. url: an HTTP(S) audio address.",
            choices=("audio", "base64", "hex", "url"), advanced=True),
    Setting("tts_response_path", "str", "", "tts", "模板模式：音频字段路径", "Template mode: audio field path",
            "例如 data.audio 或 result[0].file。回复类型为 audio 时不用填。",
            "For example data.audio or result[0].file. Not needed when the reply is audio.", advanced=True),
    Setting("tts_backup_service", "choice", "none", "tts", "备用语音服务", "Backup speech service",
            "主语音服务出错或连不上时，这句改用备用服务合成，保证有声音。none 表示不用备用服务。",
            "When the main speech service fails or cannot be reached, the line is synthesised by this service so it "
            "is still voiced. none: no backup.", choices=TTS_SERVICES),
    Setting("tts_backup_url", "str", "", "tts", "备用服务地址", "Backup service URL",
            "留空用该服务的默认地址。", "Empty uses the service's default URL."),
    Setting("tts_backup_api_key", "secret", "", "tts", "备用服务密钥", "Backup service API key",
            _KEY_HELP_ZH, _KEY_HELP_EN),
    Setting("tts_backup_model", "str", "", "tts", "备用服务模型", "Backup service model",
            "留空用该服务的默认模型。", "Empty uses the service's default model.", advanced=True),
    Setting("tts_backup_voice", "str", "", "tts", "备用服务音色", "Backup service voice",
            "用备用服务时的音色。留空时，和主服务同一种服务就用同一个音色，否则用备用服务的默认音色。",
            "Voice used on the backup service. Empty: the same voice when both are the same kind of service, "
            "otherwise the backup service's default voice."),
    Setting("tts_elevenlabs_websocket", "bool", False, "tts", "ElevenLabs 用 WebSocket", "ElevenLabs over WebSocket",
            "每个 NPC 一条 WebSocket 连接，一句写完就推过去立刻生成（中文没有空格，每句都手动 flush），省掉每句建立连接的时间。"
            "几秒没声音或连接出错时这句自动改走普通接口，不会丢声音。",
            "One WebSocket per NPC voice: each finished sentence is pushed and generated at once (Chinese has no "
            "spaces, so every sentence is flushed by hand), which saves the connection set-up per line. When no audio "
            "comes within a few seconds or the socket fails, the line goes through the normal endpoint, so no line "
            "loses its voice.", advanced=True),
    # lip files
    Setting("lip_enabled", "bool", False, "tts", "生成口型文件", "Generate lip files",
            "用游戏自带的 FaceFXWrapper.exe 给每句生成 .lip 口型文件。生成不出来或超时就跳过，不会拖慢对话。",
            "Make a .lip file for each line with the game's FaceFXWrapper.exe. When it fails or takes too long the "
            "line goes out without one; the conversation is never held up."),
    Setting("lip_facefx_path", "str", "", "tts", "FaceFXWrapper 位置", "FaceFXWrapper location",
            "FaceFXWrapper.exe 的路径或所在文件夹（同一文件夹里要有 FonixData.cdf）。留空就找游戏 Data\\Sound\\Voice\\Processing。",
            "Path of FaceFXWrapper.exe or its folder (FonixData.cdf must be in the same folder). Empty: look in the "
            "game's Data\\Sound\\Voice\\Processing."),
    Setting("lip_timeout", "float", 3.0, "tts", "口型文件最多等几秒", "Lip file time limit (s)",
            "生成一个口型文件超过这么久就放弃，这句不带口型。", "A lip file that takes longer than this is given up; the line "
            "goes out without one.", minimum=0.2, maximum=60, advanced=True),
    # speech recognition
    Setting("stt_service", "choice", "none", "stt", "语音识别服务", "Speech recognition service",
            "none：不识别语音，只用打字输入。elevenlabs：ElevenLabs Scribe（支持按住说话时实时识别）。openai：OpenAI 或兼容 "
            "/v1/audio/transcriptions 的服务（Groq、SiliconFlow、本机 whisper 服务等）。"
            "template：自己写请求模板。",
            "none: no speech input, typed text only. elevenlabs: ElevenLabs Scribe (streams while the push-to-talk "
            "key is held). openai: OpenAI or any service with /v1/audio/transcriptions (Groq, SiliconFlow, a local "
            "whisper server ...). template: your own request template.",
            choices=STT_SERVICES),
    Setting("stt_url", "str", "", "stt", "识别服务地址", "Recognition service URL",
            "留空用默认地址：ElevenLabs https://api.elevenlabs.io，OpenAI https://api.openai.com/v1。模板模式必须填写。",
            "Empty uses the default: ElevenLabs https://api.elevenlabs.io, OpenAI https://api.openai.com/v1. Required "
            "in template mode."),
    Setting("stt_api_key", "secret", "", "stt", "识别服务密钥", "Recognition service API key",
            "可以留空。识别和合成都用 ElevenLabs 时，留空就共用语音合成的密钥。" + _KEY_HELP_ZH[4:],
            "May be empty. When both recognition and speech use ElevenLabs, an empty key shares the speech key. "
            + _KEY_HELP_EN[9:]),
    Setting("stt_model", "str", "", "stt", "识别模型", "Recognition model",
            "留空用默认模型：ElevenLabs scribe_v2，OpenAI whisper-1。",
            "Empty uses the default model: ElevenLabs scribe_v2, OpenAI whisper-1."),
    Setting("stt_timeout", "float", 8.0, "stt", "语音上传识别超时（秒）", "Upload recognition timeout (s)",
            "一次上传最多等这么久。超时后可用同一段录音调用备用服务。",
            "Maximum time for an upload. After a timeout the same recording can go to a backup service.",
            minimum=0.5, maximum=60),
    Setting("stt_backup_service", "choice", "none", "stt", "备用识别服务", "Backup recognition service",
            "主服务连接或识别失败时使用。默认关闭。", "Used if the main recognition service fails. Off by default.",
            choices=STT_SERVICES),
    Setting("stt_backup_url", "str", "", "stt", "备用识别服务地址", "Backup recognition URL",
            "可填另一个服务或本机接口。", "An alternate service or a local endpoint."),
    Setting("stt_backup_model", "str", "", "stt", "备用识别模型", "Backup recognition model",
            "留空时使用备用服务的默认模型。", "Empty uses the alternate provider's default model.", advanced=True),
    Setting("stt_backup_api_key", "secret", "", "stt", "备用识别密钥", "Backup recognition key",
            _KEY_HELP_ZH, _KEY_HELP_EN, advanced=True),
    Setting("stt_language", "str", "auto", "stt", "识别语言", "Recognition language",
            "auto：跟随 NPC 说话的语言。zh 识别成普通话并输出简体字。也可以填 en、ja 这样的语言代码。",
            "auto: follow the language NPCs speak. zh recognises Mandarin and writes simplified characters. Other "
            "codes such as en or ja work too."),
    Setting("stt_realtime", "bool", True, "stt", "按住说话时实时识别", "Recognise while the key is held",
            "服务支持时（ElevenLabs），按下按键就开始边说边识别，松开后马上出结果，不用等整段上传。连接出问题时自动改成松开后上传。",
            "Where the service supports it (ElevenLabs), recognition runs while the push-to-talk key is held and "
            "the text is ready right after release instead of uploading the whole recording. Falls back to an "
            "upload after release when the connection fails."),
    Setting("stt_realtime_model", "str", "", "stt", "实时识别模型", "Realtime recognition model",
            "留空用 scribe_v3_live（识别最准、出字最快）。", "Empty uses scribe_v3_live (most accurate, fastest final text).",
            advanced=True),
    Setting("stt_final_timeout", "float", 1.2, "stt", "松键后等实时转写（秒）", "Wait for final transcript after release (s)",
            "超过这段时间还没有最终文本，就关闭本次实时连接，用完整录音上传识别。",
            "If the final text has not arrived, close this stream and transcribe the complete recording by upload.",
            minimum=0.3, maximum=8, advanced=True),
    Setting("stt_prompt", "str", "", "stt", "识别提示词", "Recognition prompt",
            "发给 OpenAI 兼容服务的 prompt。留空时中文用“以下是普通话的句子，请使用简体中文。”并带上对话里的人名。",
            "Prompt for OpenAI-compatible services. Empty: for Chinese a sentence asking for Mandarin in simplified "
            "characters, plus the names of the people in the conversation.", advanced=True),
    Setting("stt_keyterms", "list", [], "stt", "识别关键词", "Key terms",
            "容易听错的词（地名、人名、咒语），帮识别服务认准。对话里的人名会自动加上。用逗号隔开。",
            "Words that are easy to mishear (places, names, shouts), so the service recognises them. Names of the "
            "people in the conversation are added automatically. Separate with commas."),
    Setting("stt_extra_params", "json", {}, "stt", "识别请求附加字段", "Extra recognition fields",
            "加进每个识别请求的表单字段（JSON 对象）。模板模式下这里就是要发的字段，可以用 {language} {model} {prompt} {api_key}。",
            "Form fields added to every recognition request (JSON object). In template mode these are the fields "
            "sent, with placeholders {language} {model} {prompt} {api_key}.", advanced=True),
    Setting("stt_headers", "json", {}, "stt", "识别请求头", "Recognition request headers",
            "加进每个识别请求的 HTTP 头，可以用 {api_key} 占位符。", "HTTP headers added to every recognition request; "
            "{api_key} is replaced by the key.", advanced=True),
    Setting("stt_file_field", "str", "file", "stt", "模板模式：音频字段名", "Template mode: audio field name",
            "上传音频用的表单字段名。", "Name of the form field that carries the audio.", advanced=True),
    Setting("stt_text_path", "str", "text", "stt", "模板模式：文字字段路径", "Template mode: text field path",
            "回复 JSON 里识别结果的位置，例如 text 或 result[0].text。留空表示整个回复就是文字。",
            "Where the transcript is in the reply JSON, for example text or result[0].text. Empty: the whole reply "
            "is the text.", advanced=True),
)
