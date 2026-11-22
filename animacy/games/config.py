"""Settings for the game side: which game, where its voice files go, where character data comes from."""
from __future__ import annotations

from pathlib import Path

from animacy.core.settings import Setting, register

_KNOWN_ORDER = ("skyrim", "skyrimvr", "fallout4", "fallout4vr", "starfield", "generic")


def _bundled_game_ids() -> tuple[str, ...]:
    """Profile ids shipped in animacy/data/games, known games first. A new bundled JSON file shows up here."""
    folder = Path(__file__).resolve().parents[1] / "data" / "games"
    found = sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []
    ordered = [g for g in _KNOWN_ORDER if g in found or not found]
    ordered += [g for g in found if g not in ordered]
    return tuple(ordered)


GAME_IDS = _bundled_game_ids()

GENERIC_BIO_ZH = "{name}，{gender}，{race}。本地的普通人，没有名气，说话和见识都符合自己的身份。"
GENERIC_BIO_EN = ("{name} is a {gender} {race}, an ordinary local without any fame, who talks and knows only what "
                  "someone in their position would.")

register(
    Setting("game", "choice", "skyrimvr", "game", "游戏", "Game",
            "决定字幕长度、语音文件名、天气说法和可用的动作。skyrimvr 和 skyrim 用同一套语音文件。",
            "Sets the subtitle limit, voice file names, weather texts and available actions. skyrim and skyrimvr "
            "use the same voice files.",
            choices=GAME_IDS, restart_required=True),
    Setting("game_mod_voice_path", "str", "", "game", "模组语音文件夹", "Mod voice folder",
            "游戏读语音的文件夹，例如 D:\\Skyrim\\Data\\Sound\\Voice\\Mantella.esp。语音写到这里游戏才会播放。"
            "留空就不写文件，只把音频交给调用方（原生接口用）。",
            "Folder the game reads voice lines from, for example D:\\Skyrim\\Data\\Sound\\Voice\\Mantella.esp. "
            "The game plays only what is written here. Empty: no files are written and the audio goes back to "
            "the caller (native API)."),
    Setting("poll_keepalive_seconds", "float", 20.0, "game", "游戏轮询等待时间", "Game poll timeout (s)",
            "这段时间内没有台词就先回复，让游戏再问一次。", "When no line is ready by then, let the game poll again.",
            minimum=0.05, maximum=60, advanced=True),
    Setting("voice_per_character_folder", "bool", False, "game", "按声音类型分文件夹", "One folder per voice type",
            "语音写到 模组语音文件夹\\NPC的声音类型（例如 FemaleNord），不写到 MantellaVoice00。只在游戏里 NPC "
            "不出声时打开。新建的文件夹要重启游戏后才生效。",
            "Write voice lines to <mod voice folder>\\<the NPC's voice type> (for example FemaleNord) instead of "
            "MantellaVoice00. Turn on only when NPCs stay silent in game. A newly created folder works after the "
            "game restarts.", advanced=True),
    Setting("character_csv_paths", "list", [], "game", "角色表", "Character tables",
            "Mantella 格式的角色表 CSV 路径，可以写多个，用逗号隔开，例如 Mantella 自带的 skyrim_characters.csv。"
            "Animacy 不自带角色资料。",
            "Paths of character tables in Mantella's CSV format, separated by commas, for example the "
            "skyrim_characters.csv that comes with Mantella. Animacy ships no character data."),
    Setting("fuz_tools_path", "str", "", "game", "Fallout 4 语音打包工具文件夹", "Fallout 4 voice packing tools",
            "放 Fuz_extractor.exe 和 xWMAEncode.exe 的文件夹，例如 Fallout 4\\Data\\Sound\\Voice\\Processing。"
            "设置后会生成 Fallout 4 用的 .fuz 语音；不设置只写 .wav 和 .lip。",
            "Folder holding Fuz_extractor.exe and xWMAEncode.exe, for example Fallout 4\\Data\\Sound\\Voice\\"
            "Processing. With it, .fuz voice files are made for Fallout 4; without it only .wav and .lip are written.",
            advanced=True),
    Setting("xwma_encode_path", "str", "", "game", "xWMAEncode.exe 位置", "xWMAEncode.exe location",
            "xWMAEncode.exe 的完整路径或它所在的文件夹。留空就到上面的工具文件夹里找。",
            "Full path of xWMAEncode.exe or its folder. Empty: it is looked for in the tools folder above.",
            advanced=True),
    Setting("fo4vr_bridge_folder", "str", "", "game", "Fallout 4 VR 通信文件夹", "Fallout 4 VR exchange folder",
            "Fallout4VR.exe 所在的文件夹。Fallout 4 VR 通过这里的 _mantella_communication.txt 和 Animacy 传话。"
            "只在游戏选 fallout4vr 时使用。",
            "Folder of Fallout4VR.exe. Fallout 4 VR talks to Animacy through _mantella_communication.txt in this "
            "folder. Used only when the game is fallout4vr.", restart_required=True),
    Setting("generic_bio_zh", "str", GENERIC_BIO_ZH, "game", "无名 NPC 的简介（中文）", "Bio for unlisted NPCs (Chinese)",
            "角色表里找不到的 NPC 用这段简介。可用 {name} {race} {gender}。",
            "Bio for NPCs not found in any character table, in Chinese. Placeholders: {name} {race} {gender}.",
            advanced=True),
    Setting("generic_bio_en", "str", GENERIC_BIO_EN, "game", "无名 NPC 的简介（英文）", "Bio for unlisted NPCs (English)",
            "角色表里找不到的 NPC 用这段英文简介。可用 {name} {race} {gender}。",
            "Bio for NPCs not found in any character table, in English. Placeholders: {name} {race} {gender}.",
            advanced=True),
    Setting("weather_csv_path", "str", "", "game", "天气描述表", "Weather descriptions",
            "可选。按天气编号查描述的 CSV（列：id、description），例如 Mantella 的 skyrim_weather.csv。"
            "留空就只按晴、阴、雨、雪四类描述。",
            "Optional CSV mapping weather ids to descriptions (columns id, description), for example Mantella's "
            "skyrim_weather.csv. Empty: weather is described by its class only (clear, cloudy, rain, snow).",
            advanced=True),
)
