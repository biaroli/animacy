"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
let language = params.get("lang") || localStorage.getItem("animacy-ui-lang") || "zh";
let theme = params.get("theme") || localStorage.getItem("animacy-ui-theme") || "dark";
const tr = (zh, en) => language === "en" ? en : zh;
const pages = [
  {id: "overview", icon: "overview", zh: "运行概览", en: "Overview", groups: []},
  {id: "model", icon: "model", zh: "对话模型", en: "Language models", groups: ["llm"]},
  {id: "voice", icon: "voice", zh: "语音", en: "Voice", groups: ["tts", "stt"]},
  {id: "game", icon: "game", zh: "游戏与画面", en: "Game & vision", groups: ["game", "vision"]},
  {id: "dialogue", icon: "dialogue", zh: "对话与记忆", en: "Dialogue & memory", groups: ["conversation", "memory"]},
  {id: "actions", icon: "actions", zh: "NPC 动作", en: "NPC actions", groups: ["actions"]},
  {id: "server", icon: "server", zh: "服务设置", en: "Server", groups: ["server", "advanced"]},
];
const groups = {
  llm: ["接口与模型", "Endpoints & models"], tts: ["语音输出", "Speech output"], stt: ["语音输入", "Speech input"],
  game: ["游戏接入", "Game connection"], vision: ["窗口截图", "Window capture"],
  conversation: ["对话", "Dialogue"], memory: ["记忆", "Memory"], actions: ["动作控制", "Action settings"],
  server: ["服务", "Service"], advanced: ["日志", "Logging"],
};
const SEGMENTS = [
  {key: "s0", zh: "松键到开始回答", en: "Release to reply start"},
  {key: "s1", zh: "等模型开口", en: "Waiting for the model"},
  {key: "s2", zh: "写出第一句", en: "Writing the first line"},
  {key: "s3", zh: "合成第一句语音", en: "Voicing the first line"},
  {key: "s4", zh: "交给游戏", en: "Handing to the game"},
];
const changed = {};
const seenTurns = new Set();
let definitions = [];
let values = {};
let actionList = [];
let status = {};
let connection = false;
let audioURL;
let shownPage = "";

function node(tag, text, css) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = text;
  if (css) element.className = css;
  return element;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function panel(title, count) {
  const element = node("section", undefined, "sheet");
  const heading = node("h2", title);
  if (count !== undefined) heading.append(node("span", String(count), "count"));
  element.append(heading);
  return element;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (response.ok) return response;
  const failure = await response.json().catch(() => ({}));
  const error = new Error(failure.error || `HTTP ${response.status}`);
  error.fields = failure.fields;
  throw error;
}

function json(method, data) {
  return {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)};
}

function currentPage() {
  return pages.find((page) => page.id === location.hash.slice(1)) || pages[0];
}

function toast(text, bad = false) {
  if (!text) return;
  $("message").textContent = text;
  const item = node("div", undefined, "toast" + (bad ? " bad" : ""));
  item.append(node("span", text));
  $("toasts").append(item);
  const leave = () => {
    item.classList.add("leaving");
    setTimeout(() => item.remove(), 320);
  };
  setTimeout(leave, bad ? 6000 : 2800);
}

function draft(key, value) {
  if (JSON.stringify(value) === JSON.stringify(values[key])) delete changed[key];
  else changed[key] = value;
  document.querySelector(`.field[data-key="${key}"]`)?.classList.toggle("changed", Object.hasOwn(changed, key));
  renderSave();
}

function valueOf(key) {
  return Object.hasOwn(changed, key) ? changed[key] : values[key];
}

function renderSave() {
  const size = Object.keys(changed).length;
  $("save-bar").hidden = size === 0;
  $("pending").textContent = tr(`${size} 项改动还没保存`, size === 1 ? "1 unsaved change" : `${size} unsaved changes`);
  $("save").textContent = tr("保存", "Save");
  $("discard").textContent = tr("撤销", "Discard");
}

const OPENERS = "（(「『“‘[【";
const CLOSERS = "）)」』”’]】";

function splitHelp(text) {
  // First sentence for the inline hint, the rest behind "More". Short help stays whole; sentence ends inside
  // brackets or quotes do not count.
  if ([...text].length <= (language === "en" ? 120 : 64)) return [text, ""];
  let depth = 0;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (OPENERS.includes(char)) depth += 1;
    else if (CLOSERS.includes(char)) depth = Math.max(0, depth - 1);
    else if (depth === 0 && index >= 8 && ("。！？".includes(char) || (".!?".includes(char) && /\s/.test(text[index + 1] || " ")))) {
      const rest = text.slice(index + 1).trim();
      return rest ? [text.slice(0, index + 1), rest] : [text, ""];
    }
  }
  return [text, ""];
}

function choiceHelp(text, choices, value) {
  // "none：不合成语音。elevenlabs：ElevenLabs。" -> the part about the chosen value. "base64 / hex：…" covers both.
  const names = choices.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  const pattern = new RegExp(`(?:^|[\\s。；;，,.])((?:${names})(?:\\s*/\\s*(?:${names}))*)\\s*[：:]\\s*`, "g");
  const marks = [...text.matchAll(pattern)];
  const mark = marks.find((item) => item[1].split("/").map((name) => name.trim()).includes(value));
  if (!mark || marks.length < 2) return "";
  const start = mark.index + mark[0].length;
  const next = marks.find((item) => item.index > mark.index);
  return text.slice(start, next ? next.index + 1 : undefined).replace(/^[\s]+|[\s；;，,]+$/g, "").trim();
}

function field(setting) {
  const {key, type} = setting;
  const row = node("div", undefined, "field");
  row.dataset.key = key;
  if (Object.hasOwn(changed, key)) row.classList.add("changed");
  const labelBox = node("div");
  const label = node("label", tr(setting.label_zh, setting.label_en));
  label.htmlFor = `field-${key}`;
  labelBox.append(label);
  const help = tr(setting.help_zh, setting.help_en);
  let hint = null;
  if (help) {
    const picked = type === "choice" ? choiceHelp(help, setting.choices, valueOf(key)) : "";
    const [first, rest] = picked ? [picked, help] : splitHelp(help);
    hint = node("span", first, "hint");
    labelBox.append(hint);
    if (rest) {
      const details = node("details");
      details.append(node("summary", picked ? tr("全部选项", "All options") : tr("更多", "More")), node("p", rest));
      labelBox.append(details);
    }
  }
  const editor = node("div", undefined, "editor");
  const value = valueOf(key);
  let input;
  if (type === "bool") {
    input = node("input", undefined, "switch");
    input.type = "checkbox";
    input.setAttribute("role", "switch");
    input.checked = Boolean(value);
  } else if (type === "choice") {
    input = node("select");
    for (const name of setting.choices) input.add(new Option(name, name));
    input.value = value;
  } else if (type === "json" || type === "list" || key.startsWith("prompt_")) {
    input = node("textarea");
    input.rows = 3;
    if (type === "json") input.className = "json";
    input.value = Array.isArray(value) ? value.join(", ") :
      type === "json" && typeof value !== "string" ? JSON.stringify(value, null, 2) : (value || "");
  } else {
    input = node("input");
    input.type = type === "secret" ? "password" : (["int", "float"].includes(type) ? "number" : "text");
    if (type === "secret") {
      input.autocomplete = "new-password";
      input.value = typeof changed[key] === "string" ? changed[key] : "";
      input.placeholder = value?.set ? tr("已设置。输入新的值替换", "Set. Type a new value to replace it") : "";
    } else {
      input.value = value ?? "";
      if (input.type === "number") {
        input.className = "number";
        input.step = type === "float" ? "any" : "1";
        if (setting.min !== null) input.min = setting.min;
        if (setting.max !== null) input.max = setting.max;
      }
    }
  }
  input.id = `field-${key}`;
  input.addEventListener("input", () => {
    draft(key, type === "bool" ? input.checked : input.value);
    if (type === "choice" && hint) {
      const picked = choiceHelp(help, setting.choices, input.value);
      if (picked) hint.textContent = picked;
    }
  });
  if (type === "secret" && values[key]?.set) {
    const line = node("div", undefined, "secret-row");
    const clear = node("button", tr("清除", "Clear"));
    clear.type = "button";
    clear.addEventListener("click", () => {
      draft(key, "");
      input.value = "";
      input.placeholder = tr("保存后清除", "Cleared when you save");
    });
    line.append(input, clear);
    editor.append(line);
  } else {
    editor.append(input);
  }
  if (setting.restart_required) editor.append(node("small", tr("重启服务后生效", "Takes effect after a restart")));
  const error = node("span", "", "field-error");
  error.id = `error-${key}`;
  editor.append(error);
  input.setAttribute("aria-describedby", error.id);
  row.append(labelBox, editor);
  return row;
}

function renderActions(page) {
  const mount = $("action-panel");
  mount.replaceChildren();
  if (page.id !== "actions" || actionList.length === 0) return;
  const section = panel(tr("逐项开关", "Per-action controls"), actionList.length);
  const initial = valueOf("actions_enabled") || {};
  const config = typeof initial === "string" ? (tryParse(initial) || {}) : {...initial};
  const listed = valueOf("actions_npc_may_start") || [];
  const allowed = new Set(Array.isArray(listed) ? listed : listed.split(",").map((item) => item.trim()));
  for (const action of actionList) {
    const row = node("div", undefined, "action-row");
    row.append(node("span", tr(action.zh, action.en)));
    const options = node("div", undefined, "toolbar");
    for (const name of ["enabled", "allowed"]) {
      const toggle = node("input");
      toggle.type = "checkbox";
      toggle.checked = name === "enabled" ? (config[action.id] ?? action.enabled) : allowed.has(action.id);
      const label = node("label", undefined, "control");
      label.append(toggle, node("span", name === "enabled" ? tr("启用", "Enabled") : tr("NPC 可以主动做", "NPC may do it unasked")));
      toggle.addEventListener("change", () => {
        if (name === "enabled") {
          config[action.id] = toggle.checked;
          draft("actions_enabled", {...config});
        } else {
          if (toggle.checked) allowed.add(action.id);
          else allowed.delete(action.id);
          draft("actions_npc_may_start", [...allowed]);
        }
        for (const key of ["actions_enabled", "actions_npc_may_start"]) {
          const input = $(`field-${key}`);
          if (input && Object.hasOwn(changed, key)) {
            input.value = key === "actions_enabled" ? JSON.stringify(changed[key], null, 2) : changed[key].join(", ");
          }
        }
      });
      options.append(label);
    }
    row.append(options);
    section.append(row);
  }
  mount.append(section);
}

function tryParse(text) {
  try { return JSON.parse(text); }
  catch { return null; }
}

/* ---- overview ---- */

const STAGES = {
  starting: ["启动中", "Starting"], player_turn: ["等你开口", "Waiting for you"],
  voice_input: ["正在听你说", "Listening"], refreshing_scene: ["换了地点，按新场景重写", "Rewriting for the new place"],
  waiting_model: ["等模型开口", "Waiting for the model"], reading_model: ["模型在写第一句", "Model is writing"],
  waiting_tts: ["合成语音中", "Synthesising speech"], streaming_audio: ["语音边合成边播", "Streaming speech"],
  waiting_game: ["等游戏来取台词", "Waiting for the game"], delivering: ["已交出第一句", "First line delivered"],
  npc_turn: ["NPC 在说", "NPC is talking"], ended: ["已结束", "Ended"],
  failed: ["这一轮没有回答", "No reply this turn"], gave_up: ["模型都没开口", "No model answered"],
  stalled: ["回答中途停了", "Reply stopped midway"], ok: ["完成", "Done"], cancelled: ["被打断", "Interrupted"],
};
const LIVE = new Set(["starting", "voice_input", "refreshing_scene", "waiting_model", "reading_model", "waiting_tts",
                      "streaming_audio", "waiting_game", "delivering", "npc_turn"]);
const BAD = new Set(["failed", "gave_up", "stalled"]);

function stageLabel(stage) {
  const pair = STAGES[stage];
  return pair ? tr(...pair) : (stage || "");
}

function seconds(value) {
  if (value === null || value === undefined) return "";
  return value < 10 ? value.toFixed(2) : value.toFixed(1);
}

function hue(name) {
  let total = 0;
  for (const char of name) total = (total * 31 + char.codePointAt(0)) % 360;
  return total;
}

function initials(name) {
  const plain = name.replace(/\s+\d+$/, "").trim();
  return /^[A-Za-z]/.test(plain) ? plain[0].toUpperCase() : [...plain][0] || "?";
}

function timeline(turn) {
  const release = turn.delivery_from_release_s !== null && turn.delivery_from_release_s !== undefined &&
    turn.first_delivery_s !== null && turn.first_delivery_s !== undefined
    ? Math.max(0, turn.delivery_from_release_s - turn.first_delivery_s) : 0;
  const marks = [turn.first_output_s, turn.first_line_s, turn.first_audio_s, turn.first_delivery_s];
  const parts = [];
  if (release > 0) parts.push({key: "s0", from: 0, to: release});
  let previous = 0;
  marks.forEach((mark, index) => {
    if (mark === null || mark === undefined) return;
    parts.push({key: "s" + (index + 1), from: release + previous, to: release + Math.max(previous, mark)});
    previous = Math.max(previous, mark);
  });
  const end = parts.length ? parts[parts.length - 1].to : (turn.finished_s ?? 0) + release;
  return {parts, total: end};
}

function trackRow(label, turn, scale, latest, key) {
  const {parts, total} = timeline(turn);
  const row = node("div", undefined, "track-row" + (latest ? " latest" : ""));
  row.append(node("span", label, "label"));
  const track = node("div", undefined, "track");
  track.setAttribute("role", "img");
  track.setAttribute("aria-label", tr(`这一轮到交给游戏共 ${seconds(total)} 秒`, `${seconds(total)} s until handed to the game`));
  const fresh = !seenTurns.has(key);
  seenTurns.add(key);
  parts.forEach((part, index) => {
    const bar = node("i", undefined, "segment " + part.key);
    bar.style.setProperty("--from", (part.from / scale * 100) + "%");
    bar.style.setProperty("--size", Math.max(0.6, (part.to - part.from) / scale * 100) + "%");
    bar.style.setProperty("--delay", (index * 0.09) + "s");
    if (!fresh) bar.style.animation = "none";
    bar.title = `${tr(SEGMENTS.find((s) => s.key === part.key).zh, SEGMENTS.find((s) => s.key === part.key).en)} ${seconds(part.to - part.from)} s`;
    track.append(bar);
  });
  row.append(track, node("span", total ? seconds(total) + " s" : "", "total"));
  return row;
}

function conversationCard(conversation) {
  const card = node("div", undefined, "conversation");
  const head = node("div", undefined, "conversation-head");
  const people = node("div", undefined, "people");
  for (const name of conversation.participants) {
    const face = node("span", initials(name), "person" + (name === conversation.player ? " player" : ""));
    face.style.setProperty("--hue", hue(name));
    face.title = name;
    people.append(face);
  }
  const npcs = conversation.participants.filter((name) => name !== conversation.player);
  const stage = conversation.current_turn ? conversation.stage : (conversation.last_error || conversation.stage);
  const badge = node("span", stageLabel(stage), "stage" + (LIVE.has(stage) ? " live" : "") + (BAD.has(stage) ? " bad" : ""));
  head.append(people, node("span", npcs.join(tr("、", ", ")) || conversation.participants.join(", "), "names"), badge);
  card.append(head);

  const turns = conversation.turns.slice().reverse();
  const current = conversation.current_turn;
  const rows = (current ? [current, ...turns] : turns).slice(0, 5);
  if (!rows.length) {
    card.append(node("p", tr("还没有完成的一轮。", "No finished turn yet."), "empty"));
    return card;
  }
  const scale = Math.max(3, ...rows.map((turn) => timeline(turn).total)) * 1.08;
  const fall = node("div", undefined, "waterfall");
  rows.forEach((turn, index) => {
    const label = index === 0 ? (turn.model || tr("这一轮", "This turn")) :
      tr(`前第 ${index} 轮`, index === 1 ? "Previous turn" : `${index} turns ago`);
    const key = `${conversation.id}:${conversation.turns.length - index + (current ? 1 : 0)}:${timeline(turn).total}`;
    fall.append(trackRow(label, turn, scale, index === 0, key));
  });
  const legend = node("div", undefined, "legend");
  const used = new Set(rows.flatMap((turn) => timeline(turn).parts.map((part) => part.key)));
  for (const segment of SEGMENTS.filter((item) => used.has(item.key))) {
    const swatch = node("i", undefined, "segment " + segment.key);
    swatch.style.position = "static";
    swatch.style.animation = "none";
    const item = node("span");
    item.append(swatch, document.createTextNode(tr(segment.zh, segment.en)));
    legend.append(item);
  }
  const latest = rows[0];
  const facts = node("div", undefined, "turn-facts");
  const fact = (zh, en, value) => {
    if (value === null || value === undefined || value === "") return;
    const item = node("span", tr(zh, en));
    item.append(node("b", String(value)));
    facts.append(item);
  };
  fact("松键到转写", "Release to text", latest.stt_from_release_s !== null && latest.stt_from_release_s !== undefined ? seconds(latest.stt_from_release_s) + " s" : "");
  fact("提示词", "Prompt", latest.prompt_tokens ? latest.prompt_tokens + " token" : "");
  fact("句数", "Lines", latest.lines || "");
  fact("结果", "Outcome", latest.outcome ? stageLabel(latest.outcome) : "");
  fall.append(legend, facts);
  card.append(fall);
  return card;
}

function renderOverview() {
  const mount = $("overview-content");
  mount.hidden = currentPage().id !== "overview";
  if (mount.hidden) return;
  const conversations = status.sessions || [];
  const strip = node("div", undefined, "stat-strip");
  const stat = (label, value, css) => {
    const item = node("div", undefined, "stat" + (css ? " " + css : ""));
    item.append(node("span", label), node("strong", value));
    strip.append(item);
  };
  stat(tr("游戏", "Game"), status.game_label?.[language] || status.game || "", "lead");
  stat(tr("进行中的对话", "Conversations"), String(conversations.length));
  const off = (service) => !service || service === "none";
  stat(tr("语音合成", "Speech output"), off(status.synthesis) ? tr("没开", "Off") : status.synthesis, off(status.synthesis) ? "off" : "");
  stat(tr("语音识别", "Speech input"), off(status.recognition) ? tr("没开", "Off") : status.recognition, off(status.recognition) ? "off" : "");

  const live = panel(tr("每一轮花在哪里", "Where each turn's time went"));
  if (conversations.length) {
    for (const conversation of conversations) live.append(conversationCard(conversation));
  } else {
    const waiting = node("div", undefined, "waiting");
    const mark = node("img");
    mark.src = "/ui/static/logo.png";
    mark.alt = "";
    waiting.append(mark, node("p", tr("游戏里开始对话后，这里会画出每一轮回答从你松键到 NPC 开口花了多久。",
      "Once a conversation starts in the game, this shows how long each reply took from your key release to the NPC's first word.")));
    live.append(waiting);
  }

  const held = status.models_on_hold || [];
  const parts = [strip, live];
  if (held.length) {
    const paused = panel(tr("暂时不用的模型", "Models on hold"), held.length);
    const list = node("div", undefined, "hold-list");
    for (const item of held) {
      const row = node("div", undefined, "hold");
      const minutes = Math.floor(item.seconds_left / 60);
      const rest = item.seconds_left % 60;
      row.append(node("strong", item.model),
        node("span", minutes ? tr(`${minutes} 分 ${rest} 秒后恢复`, `back in ${minutes} min ${rest} s`) :
          tr(`${rest} 秒后恢复`, `back in ${rest} s`), "left"));
      if (item.reason) row.append(node("span", item.reason, "why"));
      list.append(row);
    }
    paused.append(list);
    parts.push(paused);
  }
  const logs = node("p");
  function logLink(kind, label) {
    const link = node("a", label);
    link.href = "/v1/logs/" + kind;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }
  logs.append(logLink("service", tr("查看最近 200 行服务日志", "Read the last 200 service log lines")));
  if (["skyrim", "skyrimvr", "fallout4"].includes(status.game)) {
    logs.append(" · ", logLink("plugin", tr("游戏插件日志", "Game plugin log")));
  }
  mount.replaceChildren(...parts, logs);
}

/* ---- tools ---- */

function toolButton(label, action, result) {
  const button = node("button", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.classList.add("busy");
    result.className = "test-result";
    result.textContent = tr("正在测试", "Testing");
    try {
      result.textContent = await action();
      result.classList.add("ok");
    } catch (error) {
      result.textContent = error.message;
      result.classList.add("bad");
    } finally {
      button.disabled = false;
      button.classList.remove("busy");
    }
  });
  return button;
}

function renderTools(page) {
  const mount = $("tool-panel");
  mount.replaceChildren();
  if (!["model", "voice", "game"].includes(page.id)) return;
  const section = panel(tr("连接测试", "Connection tests"));
  const controls = node("div", undefined, "tools");
  const result = node("p", "", "test-result");
  result.setAttribute("role", "status");
  if (page.id === "model") {
    controls.append(toolButton(tr("测试每个模型", "Test every model"), async () => {
      const {models} = await (await api("/v1/test/llm", {method: "POST"})).json();
      return models.map((m) => `${m.model}  ${m.url}  ${m.ok ? tr(`${m.first_token_s} 秒开口`, `answered in ${m.first_token_s} s`) :
        [m.http_status, m.error].filter(Boolean).join(" ")}`).join("\n");
    }, result));
  } else if (page.id === "voice") {
    const text = node("input");
    text.value = tr("你来了。坐下来聊一会儿吧。", "You made it. Stay and talk for a while.");
    text.setAttribute("aria-label", tr("试音文字", "Preview text"));
    const player = node("audio");
    player.controls = true;
    player.hidden = true;
    const file = node("input");
    file.type = "file";
    file.accept = ".wav,audio/wav";
    file.setAttribute("aria-label", tr("选择 WAV", "Choose a WAV"));
    controls.append(text, toolButton(tr("合成试听", "Synthesise a preview"), async () => {
      const response = await api("/v1/test/tts", json("POST", {text: text.value}));
      if (audioURL) URL.revokeObjectURL(audioURL);
      player.src = audioURL = URL.createObjectURL(await response.blob());
      player.hidden = false;
      player.play().catch(() => {});
      return tr("试听已生成。", "Preview ready.");
    }, result), player, file, toolButton(tr("识别这段录音", "Transcribe the recording"), async () => {
      if (!file.files[0]) return tr("先选一个 PCM WAV 文件。", "Choose a PCM WAV file first.");
      const response = await api("/v1/test/stt", {method: "POST", body: file.files[0]});
      const {text: transcript} = await response.json();
      return transcript || tr("没有识别出文字。", "No speech recognised.");
    }, result));
  } else {
    controls.append(toolButton(tr("检查本机服务", "Check the local server"), async () => {
      const {version, protocols} = await (await api("/v1/info")).json();
      return tr(`Animacy ${version} 在运行，接口：${protocols.join("、")}。`,
                `Animacy ${version} is running with ${protocols.join(", ")}.`);
    }, result));
  }
  section.append(controls, result);
  mount.append(section);
}

function labelledEditor(caption, editor) {
  const label = node("label", undefined, "editor-line");
  label.append(node("span", caption), editor);
  return label;
}

function characterEditor() {
  const section = panel(tr("角色覆盖", "Character overrides"));
  const controls = node("div", undefined, "tools");
  const result = node("p", "", "test-result");
  result.setAttribute("role", "status");
  const roster = node("select");
  roster.hidden = true;
  roster.ariaLabel = tr("查到的角色", "Matching characters");
  const fields = {
    name: tr("角色姓名", "Character name"), ref_id: "Ref ID", base_id: "Base ID", race: tr("种族", "Race"),
    voice_model: tr("音色", "Voice"), lang_override: tr("音色语言", "Voice language"), bio: tr("角色简介", "Biography"),
  };
  const inputs = {};
  for (const [key, caption] of Object.entries(fields)) {
    const editor = node(key === "bio" ? "textarea" : "input");
    inputs[key] = editor;
    const label = labelledEditor(caption, editor);
    if (key === "bio") label.classList.add("wide");
    else label.classList.add("compact-editor");
    controls.append(label);
  }
  let rows = [];
  roster.addEventListener("change", () => {
    const row = rows[Number(roster.value)];
    if (row) for (const [key, editor] of Object.entries(inputs)) editor.value = row[key] || "";
  });
  controls.append(toolButton(tr("查找", "Find"), async () => {
    const data = await (await api("/v1/characters?name=" + encodeURIComponent(inputs.name.value))).json();
    rows = data.characters;
    roster.replaceChildren(new Option(tr("选择角色", "Choose a character"), ""),
      ...rows.map((row, index) => new Option([row.name, row.ref_id || row.base_id].filter(Boolean).join("  "), index)));
    roster.hidden = rows.length === 0;
    return rows.length ? tr(`找到 ${rows.length} 条，选一条来改。`, `Found ${rows.length}. Choose one to edit.`) :
      tr("没找到。填好资料后点保存就会新增。", "Nothing found. Fill in the details and save to add one.");
  }, result), roster, toolButton(tr("保存角色", "Save character"), async () => {
    const data = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]));
    await api("/v1/characters", json("PUT", data));
    return tr("角色已保存。", "Character saved.");
  }, result));
  section.append(controls, result);
  return section;
}

function memoryEditor() {
  const section = panel(tr("角色记忆", "Character memories"));
  const controls = node("div", undefined, "tools");
  const content = node("div");
  const result = node("p", "", "test-result");
  result.setAttribute("role", "status");
  const pick = node("select");
  pick.ariaLabel = tr("存档与角色", "Save and character");
  pick.hidden = true;
  let folders = [];

  async function openFolder() {
    const folder = folders[Number(pick.value)];
    if (!folder) return tr("先选一个角色。", "Choose a character first.");
    const path = "/v1/memory/" + [folder.world, folder.character].map(encodeURIComponent).join("/");
    const {memories} = await (await api(path)).json();
    content.replaceChildren();
    for (const memory of memories) {
      const item = node("div", undefined, "memory-entry");
      const summary = node("textarea");
      summary.value = memory.text;
      summary.readOnly = !memory.editable;
      item.append(labelledEditor(memory.header || (memory.editable ? tr("摘要", "Summary") : tr("导入的摘要（只读）", "Imported summary (read only)")), summary));
      if (memory.editable) {
        const row = node("div", undefined, "toolbar");
        const endpoint = path + "/" + memory.id;
        const save = toolButton(tr("保存这条", "Save this entry"), async () => {
          await api(endpoint, json("PUT", {text: summary.value}));
          await openFolder();
          return tr("已保存。", "Saved.");
        }, result);
        const remove = toolButton(tr("删除这条", "Delete this entry"), async () => {
          if (!confirm(tr("删除这一条记忆？", "Delete this memory?"))) return "";
          await api(endpoint, {method: "DELETE"});
          await openFolder();
          return tr("已删除。", "Deleted.");
        }, result);
        remove.classList.add("remove");
        row.append(save, remove);
        item.append(row);
      }
      content.append(item);
    }
    return memories.length ? tr(`共 ${memories.length} 条。`, `${memories.length} entries.`) : tr("这个角色还没有记忆。", "This character has no memories yet.");
  }

  controls.append(toolButton(tr("读取记忆", "Load memories"), async () => {
    ({folders} = await (await api("/v1/memory")).json());
    pick.replaceChildren(...folders.map((folder, index) => new Option(folder.world + "  " + folder.name, index)));
    pick.hidden = folders.length === 0;
    content.replaceChildren();
    return folders.length ? await openFolder() : tr("还没有任何角色的记忆。", "No character has memories yet.");
  }, result), pick);
  pick.addEventListener("change", () => openFolder().then((message) => { result.textContent = message; })
    .catch((error) => { result.textContent = error.message; }));
  section.append(controls, result, content);
  return section;
}

/* ---- page ---- */

function placePill() {
  const nav = $("navigation");
  const active = nav.querySelector('[aria-current="page"]');
  if (!active) return;
  nav.style.setProperty("--pill-top", active.offsetTop + "px");
  nav.style.setProperty("--pill-height", active.offsetHeight + "px");
  nav.style.setProperty("--pill-opacity", "1");
}

function render() {
  const page = currentPage();
  document.documentElement.lang = language;
  document.documentElement.dataset.theme = theme;
  $("lang").setAttribute("aria-label", tr("Switch to English", "切换到中文"));
  $("lang").title = $("lang").getAttribute("aria-label");
  const themeButton = $("theme");
  themeButton.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
  themeButton.setAttribute("aria-label", theme === "dark" ? tr("换成浅色", "Switch to light") : tr("换成深色", "Switch to dark"));
  themeButton.title = themeButton.getAttribute("aria-label");
  $("search").placeholder = tr("搜索设置", "Find a setting");
  $("search").setAttribute("aria-label", $("search").placeholder);
  $("ai-label").textContent = tr("AI 开着", "AI on");
  $("ai-enabled").checked = Boolean(values.ai_enabled);
  if (!values.ai_enabled && Object.keys(values).length) $("ai-label").textContent = tr("AI 已暂停", "AI paused");
  $("connection").textContent = connection ? tr("已连接本机服务", "Connected") : tr("连不上本机服务", "Disconnected");
  $("heading").textContent = tr(page.zh, page.en);
  $("navigation").replaceChildren(...pages.map((item) => {
    const link = node("a");
    link.href = "#" + item.id;
    link.append(icon(item.icon), node("span", tr(item.zh, item.en)));
    if (item.id === page.id) link.setAttribute("aria-current", "page");
    return link;
  }));
  requestAnimationFrame(placePill);
  const form = $("fields");
  form.replaceChildren();
  form.hidden = page.groups.length === 0;
  for (const group of page.groups) {
    const settings = definitions.filter((s) => s.group === group && s.key !== "ai_enabled");
    const section = panel(tr(...groups[group]));
    const advanced = node("details", undefined, "advanced");
    const extra = settings.filter((s) => s.advanced);
    advanced.append(node("summary", tr(`高级设置（${extra.length}）`, `Advanced settings (${extra.length})`)));
    for (const setting of settings) {
      if (setting.advanced) advanced.append(field(setting));
      else section.append(field(setting));
    }
    if (extra.length) section.append(advanced);
    form.append(section);
  }
  renderOverview();
  renderTools(page);
  renderActions(page);
  $("library").replaceChildren(...(page.id === "dialogue" ? [characterEditor(), memoryEditor()] : []));
  renderSave();
  if (shownPage !== page.id) {
    const main = $("content");
    main.classList.remove("entering");
    void main.offsetWidth;
    main.classList.add("entering");
    shownPage = page.id;
    window.scrollTo({top: 0});
  }
}

async function save(changes) {
  $("save").disabled = true;
  $("save").classList.add("busy");
  try {
    const response = await api("/v1/settings", json("PUT", changes));
    const body = await response.json();
    values = body.values;
    for (const key of Object.keys(changes)) delete changed[key];
    render();
    toast(body.restart_required.length ?
      tr("已保存。有几项要重启服务才生效。", "Saved. Some changes take effect after a restart.") : tr("已保存。", "Saved."));
  } finally {
    $("save").disabled = false;
    $("save").classList.remove("busy");
  }
}

function showError(error) {
  if (error.fields) {
    for (const [key, message] of Object.entries(error.fields)) {
      const target = $(`error-${key}`);
      if (target) {
        target.textContent = message[language] || message.en;
        const details = target.closest("details");
        if (details) details.open = true;
      }
    }
  }
  toast(error.fields ? tr("有设置没通过检查，已经标出来了。", "Some settings did not pass the check; they are marked.") : error.message, true);
}

function followStatus() {
  const url = new URL("/v1/status/stream", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.onmessage = ({data}) => {
    status = JSON.parse(data);
    connection = true;
    document.body.dataset.connected = "true";
    $("connection").textContent = tr("已连接本机服务", "Connected");
    if (typeof status.ai_enabled === "boolean") $("ai-enabled").checked = status.ai_enabled;
    renderOverview();
  };
  socket.onclose = () => {
    connection = false;
    document.body.dataset.connected = "false";
    $("connection").textContent = tr("连不上本机服务", "Disconnected");
    setTimeout(followStatus, 2000);
  };
}

function goToSetting() {
  const query = $("search").value.toLocaleLowerCase().trim();
  if (!query) return;
  const match = definitions.find((s) => s.key === query) || definitions.find((s) =>
    [s.key, s.label_zh, s.label_en].some((term) => term.toLocaleLowerCase().includes(query)));
  const page = match && pages.find((candidate) => candidate.groups.includes(match.group));
  if (!page) { toast(tr("没有匹配的设置。", "No setting matches."), true); return; }
  history.replaceState(null, "", "#" + page.id);
  render();
  const target = $(`field-${match.key}`) || $(match.key.replaceAll("_", "-"));
  const advanced = target?.closest("details");
  if (advanced) advanced.open = true;
  const row = target?.closest(".field");
  if (row) {
    window.scrollTo({top: row.getBoundingClientRect().top + window.scrollY - 120, behavior: "smooth"});
    row.classList.remove("spotlight");
    void row.offsetWidth;
    row.classList.add("spotlight");
  }
  target?.focus({preventScroll: true});
}

$("lang").addEventListener("click", () => {
  language = tr("en", "zh");
  localStorage.setItem("animacy-ui-lang", language);
  render();
});
$("theme").addEventListener("click", () => {
  theme = theme === "dark" ? "light" : "dark";
  localStorage.setItem("animacy-ui-theme", theme);
  render();
});
$("save").addEventListener("click", () => save({...changed}).catch(showError));
$("discard").addEventListener("click", () => { for (const key of Object.keys(changed)) delete changed[key]; render(); });
$("ai-enabled").addEventListener("change", (event) => {
  const control = event.currentTarget;
  control.disabled = true;
  save({ai_enabled: control.checked}).catch((error) => {
    control.checked = Boolean(values.ai_enabled);
    showError(error);
  }).finally(() => { control.disabled = false; });
});
$("search").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); goToSetting(); }
  if (event.key === "Escape") { event.currentTarget.value = ""; event.currentTarget.blur(); }
});
$("fields").addEventListener("submit", (event) => event.preventDefault());
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
    event.preventDefault();
    $("search").focus();
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s" && Object.keys(changed).length) {
    event.preventDefault();
    save({...changed}).catch(showError);
  }
});
window.addEventListener("hashchange", render);
window.addEventListener("resize", placePill);
window.addEventListener("beforeunload", (event) => {
  if (Object.keys(changed).length) event.preventDefault();
});

async function load() {
  const [schema, setup, actions, live] = await Promise.all(
    ["/v1/settings/schema", "/v1/settings", "/v1/actions", "/v1/status"].map(async (path) => (await api(path)).json()),
  );
  definitions = schema.settings;
  values = setup.values;
  actionList = actions.actions;
  status = live;
  connection = true;
  document.body.dataset.connected = "true";
  shownPage = "";
  render();
  followStatus();
}

render();
load().catch(showError);
