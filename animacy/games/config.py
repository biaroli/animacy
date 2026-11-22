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
            "Skyrim、Fallout 4 从这个文件夹读台词语音，填游戏端模组的语音目录，例如 <模组>\\Sound\\Voice\\<esp 名>。"
            "用 MO2 时填 mods 下那个模组里的路径。原生接口的客户端从 API 领取音频，可以留空。",
            "Skyrim and Fallout 4 read voice lines from this folder: the game-side mod's voice folder, such as "
            "<mod>\\Sound\\Voice\\<plugin name>. With MO2, use the path inside that mod under mods. Native API "
            "clients receive audio through the API and can leave it empty."),
    Setting("poll_keepalive_seconds", "float", 20.0, "game", "游戏轮询等待时间", "Game poll timeout (s)",
            "这段时间内没有台词就先回复，让游戏再问一次。", "When no line is ready by then, let the game poll again.",
            minimum=0.05, maximum=60, advanced=True),
    Setting("voice_per_character_folder", "bool", False, "game", "按声音类型分文件夹", "One folder per voice type",
            "用文件播放台词时，按 NPC 的声音类型分目录，例如 FemaleNord。新建目录后需重启游戏。",
            "Group voice files by NPC voice type, such as FemaleNord. Restart the game after creating new folders.",
            advanced=True),
    Setting("character_csv_paths", "list", [], "game", "角色表", "Character tables",
            "角色表 CSV 路径，用逗号隔开。可以填写角色名、人物简介、声音和游戏内的编号。",
            "Comma-separated paths to character CSVs. A table can provide names, biographies, voices and game IDs."),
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
            "通过文件接入 Fallout 4 VR 时，填写 Fallout4VR.exe 所在的文件夹。",
            "Folder containing Fallout4VR.exe for Fallout 4 VR clients that connect through a file.",
            restart_required=True),
    Setting("generic_bio_zh", "str", GENERIC_BIO_ZH, "game", "无名 NPC 的简介（中文）", "Bio for unlisted NPCs (Chinese)",
            "角色表里找不到的 NPC 用这段简介。可用 {name} {race} {gender}。",
            "Bio for NPCs not found in any character table, in Chinese. Placeholders: {name} {race} {gender}.",
            advanced=True),
    Setting("generic_bio_en", "str", GENERIC_BIO_EN, "game", "无名 NPC 的简介（英文）", "Bio for unlisted NPCs (English)",
            "角色表里找不到的 NPC 用这段英文简介。可用 {name} {race} {gender}。",
            "Bio for NPCs not found in any character table, in English. Placeholders: {name} {race} {gender}.",
            advanced=True),
    Setting("weather_csv_path", "str", "", "game", "天气描述表", "Weather descriptions",
            "按天气编号查描述的 CSV，使用 id 和 description 两列。默认使用晴、阴、雨、雪四类。",
            "Optional CSV with id and description columns. Defaults to clear, cloudy, rain and snow.",
            advanced=True),
)
