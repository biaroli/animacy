"use strict";

const $ = (id) => document.getElementById(id);
let language = localStorage.getItem("animacy-ui-lang") || localStorage.getItem("mantella-ui-lang") || "zh";
let theme = localStorage.getItem("animacy-ui-theme") || "dark";
const tr = (zh, en) => language === "en" ? en : zh;
const pages = [
  {id: "overview", icon: "◫", zh: "运行概览", en: "Overview", groups: []},
  {id: "model", icon: "◇", zh: "对话模型", en: "Language models", groups: ["llm"]},
  {id: "voice", icon: "≋", zh: "语音", en: "Voice", groups: ["tts", "stt"]},
  {id: "game", icon: "⊞", zh: "游戏与画面", en: "Game & vision", groups: ["game", "vision"]},
  {id: "dialogue", icon: "▤", zh: "对话与记忆", en: "Dialogue & memory", groups: ["conversation", "memory"]},
  {id: "actions", icon: "↳", zh: "NPC 动作", en: "NPC actions", groups: ["actions"]},
  {id: "server", icon: "⊙", zh: "服务设置", en: "Server", groups: ["server", "advanced"]},
];
const groups = {
  llm: ["接口与模型", "Endpoints & models"], tts: ["语音输出", "Speech output"], stt: ["语音输入", "Speech input"],
  game: ["游戏接入", "Game connection"], vision: ["窗口截图", "Window capture"],
  conversation: ["对话", "Dialogue"], memory: ["记忆", "Memory"], actions: ["动作控制", "Action settings"],
  server: ["服务", "Service"], advanced: ["日志", "Logging"],
};
const changed = {};
let definitions = [];
let values = {};
let actionList = [];
let status = {};
let connection = false;
let audioURL;

function node(tag, text, css) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (css) element.className = css;
  return element;
}

function panel(title) {
  const element = node("section", undefined, "sheet");
  element.append(node("h2", title));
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

function draft(key, value) {
  if (JSON.stringify(value) === JSON.stringify(values[key])) delete changed[key];
  else changed[key] = value;
  renderSave();
}

function valueOf(key) {
  return Object.hasOwn(changed, key) ? changed[key] : values[key];
}

function renderSave() {
  const size = Object.keys(changed).length;
  $("save-bar").hidden = size === 0;
  $("pending").textContent = tr(`${size} 项待保存`, `${size} unsaved`);
  $("save").textContent = tr("保存", "Save");
  $("discard").textContent = tr("撤销更改", "Discard");
}

function field(setting) {
  const {key, type} = setting;
  const row = node("div", undefined, "field");
  row.dataset.key = key;
  const labelBox = node("div");
  const label = node("label", tr(setting.label_zh, setting.label_en));
  label.htmlFor = `field-${key}`;
  labelBox.append(label);
  const help = tr(setting.help_zh, setting.help_en);
  if (help) {
    const details = node("details");
    details.append(node("summary", tr("说明", "Details")), node("p", help));
    labelBox.append(details);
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
      input.placeholder = value?.set ? tr("已设置。输入以替换", "Set. Enter a replacement") : "";
      const clear = node("button", tr("清除", "Clear"));
      clear.type = "button";
      clear.addEventListener("click", () => { draft(key, ""); input.value = ""; input.placeholder = tr("待清除", "Will be cleared"); });
      if (values[key]?.set) editor.append(clear);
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
  input.addEventListener("input", () => draft(key, type === "bool" ? input.checked : input.value));
  editor.prepend(input);
  if (setting.restart_required) editor.append(node("small", tr("重启后生效", "Requires restart")));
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
  const section = panel(tr("逐项开关", "Per-action controls"));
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
      label.append(toggle, node("span", name === "enabled" ? tr("启用", "Enabled") : tr("NPC 可主动发起", "NPC may initiate")));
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

function table(headings, rows) {
  const shell = node("div", undefined, "table-scroll");
  const grid = node("table");
  const head = grid.createTHead().insertRow();
  for (const label of headings) head.append(node("th", label));
  const body = grid.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) line.insertCell().textContent = value ?? "—";
  }
  shell.append(grid);
  return shell;
}

function renderOverview() {
  const mount = $("overview-content");
  mount.hidden = currentPage().id !== "overview";
  if (mount.hidden) return;
  const metrics = node("div", undefined, "metrics");
  const conversations = status.sessions || [];
  const items = [
    [tr("游戏配置", "Game profile"), status.game_label?.[language] || status.game || "—"],
    [tr("活跃对话", "Active conversations"), conversations.length],
    [tr("语音合成", "Speech synthesis"), status.synthesis === "none" ? tr("未启用", "Off") : status.synthesis || "—"],
    [tr("语音识别", "Speech recognition"), status.recognition === "none" ? tr("未启用", "Off") : status.recognition || "—"],
  ];
  for (const [label, number] of items) {
    const item = node("div", undefined, "metric");
    item.append(node("span", label), node("strong", number));
    metrics.append(item);
  }
  const sessions = panel(tr("对话与延迟", "Conversations & timings"));
  const stages = {
    starting: tr("启动中", "Starting"), player_turn: tr("等待玩家", "Waiting for player"),
    voice_input: tr("收音或转写中", "Recording or transcribing"),
    refreshing_scene: tr("更新场景中", "Updating scene"),
    waiting_model: tr("等待模型开口", "Waiting for model"),
    reading_model: tr("等待完整首句", "Waiting for first sentence"),
    waiting_tts: tr("等待语音合成", "Waiting for speech synthesis"),
    streaming_audio: tr("语音流已开始", "Streaming audio"),
    waiting_game: tr("等待游戏取台词", "Waiting for game to pick up line"),
    delivering: tr("已交付首句", "First line delivered"),
    failed: tr("模型回复失败", "Model reply failed"), gave_up: tr("模型等待超时", "Model reply timed out"),
  };
  const rows = conversations.flatMap((conversation) => {
    const name = conversation.participants.join(", ");
    const turns = [conversation.current_turn || {}, ...conversation.turns.slice().reverse()];
    return turns.map((turn, index) => {
      const stage = index === 0
        ? (conversation.current_turn ? conversation.stage : conversation.last_error || conversation.stage)
        : turn.outcome;
      return [
        name, [turn.model, stages[stage]].filter(Boolean).join(" · ") || "—",
        turn.first_output_s, turn.first_line_s, turn.first_audio_s, turn.first_delivery_s,
        turn.stt_from_release_s, turn.delivery_from_release_s, turn.prompt_tokens,
      ];
    });
  });
  sessions.append(rows.length ? table([
    tr("参与者", "Participants"), tr("模型 / 状态", "Model / state"), tr("首个输出 · 秒", "First output · s"),
    tr("首句文本 · 秒", "First text · s"), tr("首句音频 · 秒", "First clip · s"),
    tr("交付 · 秒", "Delivery · s"), tr("松键到转写 · 秒", "Release to text · s"),
    tr("松键到交付 · 秒", "Release to delivery · s"), tr("提示词 token", "Prompt tokens"),
  ], rows) : node("p", tr("游戏或原生客户端发起对话后，这里会显示角色和各阶段耗时。",
                          "Participants and turn timings appear when a game or API client starts a conversation."), "empty"));
  const paused = panel(tr("暂时跳过的模型", "Models on hold"));
  const held = status.models_on_hold || [];
  paused.append(held.length ? table([tr("模型", "Model"), tr("剩余秒数", "Seconds left"), tr("原因", "Reason")],
    held.map((item) => [item.model, item.seconds_left, item.reason])) :
    node("p", tr("没有暂时跳过的模型。", "No models are on hold."), "empty"));
  mount.replaceChildren(metrics, sessions, paused);
}

function toolButton(label, action, result) {
  const button = node("button", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    result.textContent = tr("测试中…", "Testing…");
    try { result.textContent = await action(); }
    catch (error) { result.textContent = error.message; }
    finally { button.disabled = false; }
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
    controls.append(toolButton(tr("测试模型", "Test models"), async () => {
      const {models} = await (await api("/v1/test/llm", {method: "POST"})).json();
      return models.map((m) => `${m.model} · ${m.url} · ${m.ok ? m.first_token_s + " s" :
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
    controls.append(text, toolButton(tr("合成试音", "Synthesize"), async () => {
      const response = await api("/v1/test/tts", json("POST", {text: text.value}));
      if (audioURL) URL.revokeObjectURL(audioURL);
      player.src = audioURL = URL.createObjectURL(await response.blob());
      player.hidden = false;
      return tr("已生成音频。", "Audio ready.");
    }, result), player, file, toolButton(tr("测试识别", "Transcribe"), async () => {
      if (!file.files[0]) return tr("先选择 PCM WAV 文件。", "Choose a PCM WAV file first.");
      const response = await api("/v1/test/stt", {method: "POST", body: file.files[0]});
      const {text: transcript} = await response.json();
      return transcript || tr("未识别到文字。", "No speech recognized.");
    }, result));
  } else {
    controls.append(toolButton(tr("测试游戏协议", "Test game protocol"), async () => {
      const response = await api("/Mantella", json("POST", {mantella_request_type: "mantella_initialize"}));
      return (await response.json()).mantella_reply_type;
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
    roster.replaceChildren(new Option(tr("选择角色", "Select a character"), ""),
      ...rows.map((row, index) => new Option([row.name, row.ref_id || row.base_id].filter(Boolean).join(" · "), index)));
    roster.hidden = rows.length === 0;
    return rows.length ? tr("请选择要编辑的记录。", "Select a record to edit.") :
      tr("未找到记录。可以填写资料后新增。", "No record found. Enter the details to add one.");
  }, result), roster, toolButton(tr("保存角色", "Save character"), async () => {
    const data = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]));
    await api("/v1/characters", json("PUT", data));
    return tr("角色覆盖已保存。", "Character override saved.");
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
  pick.ariaLabel = tr("世界与角色", "World and character");
  pick.hidden = true;
  let folders = [];

  async function openFolder() {
    const folder = folders[Number(pick.value)];
    if (!folder) return tr("请先选角色。", "Select a character first.");
    const path = "/v1/memory/" + [folder.world, folder.character].map(encodeURIComponent).join("/");
    const {memories} = await (await api(path)).json();
    content.replaceChildren();
    for (const memory of memories) {
      const item = node("div", undefined, "memory-entry");
      const summary = node("textarea");
      summary.value = memory.text;
      summary.readOnly = !memory.editable;
      item.append(labelledEditor(memory.header || tr("摘要", "Summary"), summary));
      if (memory.editable) {
        const row = node("div", undefined, "toolbar");
        const endpoint = path + "/" + memory.id;
        const save = toolButton(tr("保存摘要", "Save summary"), async () => {
          await api(endpoint, json("PUT", {text: summary.value}));
          await openFolder();
          return tr("摘要已保存。", "Summary saved.");
        }, result);
        const remove = toolButton(tr("删除摘要", "Delete summary"), async () => {
          if (!confirm(tr("删除这一条摘要？", "Delete this summary?"))) return "";
          await api(endpoint, {method: "DELETE"});
          await openFolder();
          return tr("摘要已删除。", "Summary deleted.");
        }, result);
        remove.className = "remove";
        row.append(save, remove);
        item.append(row);
      }
      content.append(item);
    }
    return memories.length ? "" : tr("此角色没有摘要。", "This character has no summaries.");
  }

  controls.append(toolButton(tr("读取记忆目录", "Load memory index"), async () => {
    ({folders} = await (await api("/v1/memory")).json());
    pick.replaceChildren(...folders.map((folder, index) => new Option(folder.world + " · " + folder.name, index)));
    pick.hidden = folders.length === 0;
    content.replaceChildren();
    return folders.length ? await openFolder() : tr("还没有角色摘要。", "There are no character summaries yet.");
  }, result), pick);
  pick.addEventListener("change", () => openFolder().then((message) => { result.textContent = message; })
    .catch((error) => { result.textContent = error.message; }));
  section.append(controls, result, content);
  return section;
}

function render() {
  const page = currentPage();
  document.documentElement.lang = language;
  document.documentElement.dataset.theme = theme;
  $("lang").textContent = tr("English", "中文");
  $("theme").textContent = theme === "dark" ? tr("浅色", "Light") : tr("深色", "Dark");
  $("search").placeholder = $("search").ariaLabel = tr("搜索设置", "Find a setting");
  $("ai-label").textContent = tr("启用 AI", "Enable AI");
  $("ai-enabled").checked = Boolean(values.ai_enabled);
  $("connection").textContent = connection ? tr("已连接", "Connected") : tr("连接断开", "Disconnected");
  $("heading").textContent = tr(page.zh, page.en);
  $("description").textContent = "";
  $("navigation").replaceChildren(...pages.map((item) => {
    const link = node("a");
    link.href = "#" + item.id;
    const icon = node("span", item.icon, "nav-symbol");
    icon.setAttribute("aria-hidden", "true");
    link.append(icon, node("span", tr(item.zh, item.en)));
    if (item.id === page.id) link.setAttribute("aria-current", "page");
    return link;
  }));
  const form = $("fields");
  form.replaceChildren();
  form.hidden = page.groups.length === 0;
  for (const group of page.groups) {
    const section = panel(tr(...groups[group]));
    const advanced = node("details", undefined, "advanced");
    advanced.append(node("summary", tr("高级设置", "Advanced settings")));
    const settings = definitions.filter((s) => s.group === group && s.key !== "ai_enabled");
    for (const setting of settings) {
      if (setting.advanced) advanced.append(field(setting));
      else section.append(field(setting));
    }
    if (advanced.children.length > 1) section.append(advanced);
    form.append(section);
  }
  renderOverview();
  renderTools(page);
  renderActions(page);
  $("library").replaceChildren(...(page.id === "dialogue" ? [characterEditor(), memoryEditor()] : []));
  renderSave();
}

async function save(changes) {
  const response = await api("/v1/settings", json("PUT", changes));
  const body = await response.json();
  values = body.values;
  for (const key of Object.keys(changes)) delete changed[key];
  render();
  $("message").textContent = body.restart_required.length ?
    tr("已保存。部分设置需重启服务。", "Saved. Some changes require a server restart.") : tr("已保存。", "Saved.");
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
  $("message").textContent = error.fields ? tr("请检查标出的设置。", "Review the highlighted settings.") : error.message;
}

function followStatus() {
  const url = new URL("/v1/status/stream", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.onmessage = ({data}) => {
    status = JSON.parse(data);
    connection = true;
    document.body.dataset.connected = "true";
    $("connection").textContent = tr("已连接", "Connected");
    if (typeof status.ai_enabled === "boolean") $("ai-enabled").checked = status.ai_enabled;
    renderOverview();
  };
  socket.onclose = () => {
    connection = false;
    document.body.dataset.connected = "false";
    $("connection").textContent = tr("连接断开", "Disconnected");
    setTimeout(followStatus, 2000);
  };
}

function goToSetting() {
  const query = $("search").value.toLocaleLowerCase().trim();
  if (!query) return;
  const match = definitions.find((s) => s.key === query) || definitions.find((s) =>
    [s.key, s.label_zh, s.label_en].some((term) => term.toLocaleLowerCase().includes(query)));
  const page = match && pages.find((candidate) => candidate.groups.includes(match.group));
  if (!page) { $("message").textContent = tr("没有匹配的设置。", "No matching setting."); return; }
  history.replaceState(null, "", "#" + page.id);
  render();
  const target = $(`field-${match.key}`) || $(match.key.replaceAll("_", "-"));
  const advanced = target?.closest("details");
  if (advanced) advanced.open = true;
  target?.focus();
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
});
$("fields").addEventListener("submit", (event) => event.preventDefault());
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
    event.preventDefault();
    $("search").focus();
  }
});
window.addEventListener("hashchange", render);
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
  render();
  followStatus();
}

render();
load().catch(showError);
