"""Settings of the LLM layer."""
from __future__ import annotations

from animacy.core.settings import Setting, register

register(
    Setting("llm_api_url", "str", "http://127.0.0.1:5001/v1", "llm", "LLM 服务地址", "LLM service URL",
            "OpenAI 兼容接口的地址，一般以 /v1 结尾，例如 http://127.0.0.1:2048/v1。",
            "Base URL of an OpenAI-compatible API, usually ending in /v1, for example http://127.0.0.1:2048/v1."),
    Setting("llm_api_key", "secret", "", "llm", "LLM 密钥", "LLM API key",
            "本地服务或不要密钥的代理可以留空。写成 file:路径 或 env:变量名，密钥就不会出现在设置文件里。",
            "Leave empty for local services and keyless proxies. Write file:path or env:NAME to keep the key "
            "out of the settings file."),
    Setting("llm_model", "str", "", "llm", "模型", "Model",
            "留空就用服务列出的第一个模型。", "Leave empty to use the first model the service lists."),
    Setting("llm_params", "json", {"temperature": 1.0}, "llm", "请求参数", "Request parameters",
            "原样加进每个请求的 JSON 对象，例如 {\"temperature\": 1.0, \"max_tokens\": 400}。",
            "JSON object merged into every request, for example {\"temperature\": 1.0, \"max_tokens\": 400}.",
            advanced=True),
    Setting("llm_backup_models", "str", "", "llm", "备用模型", "Backup models",
            "主模型额度用完、服务繁忙或出错时，这一句马上改问备用模型；主模型迟迟不开口时也会同时问它，谁先开口用谁。"
            "可以填好几个，用逗号隔开，按顺序往后换。别的服务上的模型写成 模型@网址，它的密钥放在数据文件夹的 "
            "secret_keys.json 里（以网址为名）。额度用完的模型等额度恢复再用（报错里写了几小时后恢复就按它），"
            "繁忙或连续两次比下一个慢的，10 分钟后再试。留空就不用备用模型。",
            "Comma-separated models tried in order when a model fails (quota, busy, error) or is slow to start "
            "answering. A model on another service is written model@URL; its key goes in secret_keys.json in the "
            "data folder, keyed by URL. Leave empty to use no backup."),
    Setting("llm_backup_after", "float", 6.0, "llm", "主模型几秒没开口就同时问备用", "Ask the backup after (s)",
            "主模型这么多秒还没开始回话（没有文字也没有动作），就把同一个请求也发给下一个备用模型，谁先开口用谁。"
            "之后每个备用模型最多等 5 秒。前面发出的请求不撤回，一个服务整个卡住时，另一个服务上的模型也能接上。"
            "0 表示只在出错时才换。",
            "Seconds before the same request also goes to the next backup model (at most 5 s for each backup after "
            "that). Earlier requests keep running, so a model on another service can answer when one service hangs. "
            "0 means switch only on errors.",
            minimum=0, maximum=300),
    Setting("llm_give_up_after", "float", 60.0, "llm", "多久没人开口就放弃这一句", "Give up after (s)",
            "链上的模型都问过了，最后一个请求发出这么多秒后还是没有一个开口，这一句就放弃：响一声出错提示，轮到你说话。"
            "0 表示一直等。",
            "When every model has been asked and none has started answering this many seconds after the last "
            "request, the line is dropped, an error tone plays and the turn goes back to you. 0 waits forever.",
            minimum=0, maximum=600),
    Setting("llm_connect_timeout", "float", 10.0, "llm", "连接超时（秒）", "Connect timeout (s)",
            "连不上服务时最多等多久。", "Longest wait for the connection to the service.",
            minimum=0.1, maximum=120, advanced=True),
    Setting("llm_first_token_timeout", "float", 90.0, "llm", "开口超时（秒）", "First output timeout (s)",
            "单个请求从发出到第一个字（或第一个动作）最多等多久，超过就算这个请求失败。",
            "Longest wait from sending one request to its first word or action. After that the request counts "
            "as failed.",
            minimum=0.1, maximum=900, advanced=True),
    Setting("llm_idle_timeout", "float", 20.0, "llm", "说到一半停住的超时（秒）", "Mid-answer stall timeout (s)",
            "回答开始以后，隔了这么久还没有下文，就用已经收到的部分结束这一句。",
            "Once an answer has started, a gap this long without new text ends it with what has arrived.",
            minimum=0.1, maximum=600, advanced=True),
    Setting("llm_total_timeout", "float", 180.0, "llm", "单个请求最长时间（秒）", "Request time limit (s)",
            "一个请求从发出到读完的上限。", "Upper limit for one request, from sending it to the last byte.",
            minimum=0.5, maximum=1800, advanced=True),
    Setting("llm_context_tokens", "int", 32000, "llm", "上下文长度（token）", "Context size (tokens)",
            "提示词加对话历史的上限。超出时最早的一半对话会压成一段摘要。",
            "Limit for the prompt plus conversation history. Past it, the oldest half of the conversation is "
            "folded into a short summary.",
            minimum=1000, maximum=2_000_000),
    Setting("llm_extra_headers", "json", {}, "llm", "额外请求头", "Extra headers",
            "每个 LLM 请求都带上的 HTTP 头，JSON 对象，例如 {\"HTTP-Referer\": \"https://example.com\"}。",
            "HTTP headers added to every LLM request, as a JSON object.", advanced=True),
    Setting("http_proxy", "str", "", "advanced", "HTTP 代理", "HTTP proxy",
            "留空就直连。填 http://127.0.0.1:7897 这样的地址，LLM 和语音请求都走这个代理。",
            "Leave empty to connect directly. With an address such as http://127.0.0.1:7897, LLM and voice "
            "requests go through that proxy.",
            advanced=True),
)
