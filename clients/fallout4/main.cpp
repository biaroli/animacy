#include "Http.h"
#include "Dialogue.h"

namespace
{
	using namespace std::chrono_literals;
	using Clock = std::chrono::steady_clock;

	struct Talk
	{
		std::vector<RE::ObjectRefHandle> participants, nearby;
		Clock::time_point nextScene{};
		std::atomic_bool stop{ false }, paused{ true }, refreshPending{ false };
		std::mutex contextLock;
		json context;
	};

	// All access to active and to game objects is on the game thread.
	std::shared_ptr<Talk> active;
	constexpr auto ini = L".\\Data\\F4SE\\Plugins\\AnimacyFallout4.ini";
	unsigned talkKey = 0x42;
	unsigned port = 4997;
	const json supportedActions = { "stand_down", "wait_here", "follow_player", "stop_following",
		"open_inventory", "walk_to", "attack", "invite_to_talk" };

	void Notify(const std::string& message)
	{
		RE::SendHUDMessage::ShowHUDMessage(message.c_str(), nullptr, false, false);
	}

	void Notice(const std::shared_ptr<Talk>& talk, std::string message)
	{
		F4SE::GetTaskInterface()->AddTask([talk, message = std::move(message)] {
			if (active == talk && !talk->stop) Notify(message);
		});
	}

	json ActorRow(RE::Actor& actor)
	{
		const auto name = actor.GetDisplayFullName();
		const auto base = actor.GetObjectReference();
		json row{ { "name", name ? name : "" }, { "ref_id", std::format("{:08X}", actor.GetFormID()) },
			{ "base_id", base ? std::format("{:08X}", base->GetFormID()) : "" },
			{ "is_player", actor.IsPlayerRef() }, { "in_combat", actor.IsInCombat() } };
		if (auto npc = base ? base->As<RE::TESNPC>() : nullptr) {
			row["gender"] = npc->GetSex() == RE::SEX::kFemale ? 1 : 0;
			if (auto voice = npc->voiceType) {
				const auto id = voice->GetFormEditorID();
				row["voice_type"] = id && *id ? id : std::format("{:08X}", voice->GetFormID());
			}
		}
		if (actor.race) row["race"] = RE::TESFullName::GetFullName(*actor.race);
		if (!actor.IsPlayerRef()) {
			if (auto player = RE::PlayerCharacter::GetSingleton()) row["is_enemy"] = actor.GetHostileToActor(player);
		}
		if (auto process = actor.currentProcess ? actor.currentProcess->middleHigh : nullptr) {
			RE::BSAutoLock lock(process->equippedItemsLock);
			for (const auto& equipped : process->equippedItems) {
				const auto item = equipped.item.object;
				if (!item || !item->As<RE::TESObjectWEAP>()) continue;
				const auto weapon = RE::TESFullName::GetFullName(*item);
				if (!weapon.empty()) row["equipment"]["right_hand"] = weapon;
				break;
			}
		}
		return row;
	}

	json Surroundings(RE::PlayerCharacter& player, Talk& talk)
	{
		const auto location = player.GetCurrentLocation();
		const auto cell = player.GetParentCell();
		json scene{ { "nearby", json::array() }, { "weather", "" } };
		auto place = location ? RE::TESFullName::GetFullName(*location) : std::string_view{};
		if (cell && (place.empty() || cell->IsInterior())) {
			auto room = RE::TESFullName::GetFullName(*cell);
			if (!room.empty()) place = room;
		}
		scene["location"] = place;
		if (cell && (cell->IsInterior() || !location)) scene["scene_id"] = std::format("{:08X}", cell->GetFormID());
		else if (location) scene["scene_id"] = std::format("{:08X}", location->GetFormID());
		if (auto clock = RE::Calendar::GetSingleton()) {
			if (clock->gameHour) scene["hour"] = static_cast<int>(clock->gameHour->GetValue());
			if (clock->gameDaysPassed) scene["game_days"] = clock->gameDaysPassed->GetValue();
		}
		if (cell && cell->IsExterior()) {
			const auto sky = RE::Sky::GetSingleton();
			if (auto weather = sky ? sky->currentWeather : nullptr) {
				scene["weather_id"] = std::format("{:08X}", weather->GetFormID());
				// WTHR DATA's flags byte follows lightning frequency. Bits 0–3 are weather classes.
				const auto flags = static_cast<unsigned char>(weather->weatherData[11]);
				for (int kind = 3; kind >= 0; --kind) {
					if (flags & (1u << kind)) { scene["weather_classification"] = kind; break; }
				}
			}
		}
		talk.nearby.clear();
		if (auto lists = RE::ProcessLists::GetSingleton()) {
			for (const auto& handle : lists->highActorHandles) {
				auto actor = handle.get();
				if (!actor || actor.get() == &player || actor->IsDead(false) || actor->GetParentCell() != cell ||
					std::ranges::find(talk.participants, actor->GetHandle()) != talk.participants.end()) continue;
				const auto distance = actor->GetPosition().GetDistance(player.GetPosition()) / 70.0f;
				const auto name = actor->GetDisplayFullName();
				if (distance <= 25 && name && *name) {
					scene["nearby"].push_back({ { "name", name }, { "distance", std::round(distance) } });
					talk.nearby.push_back(actor->GetHandle());
				}
				if (scene["nearby"].size() == 12) break;
			}
		}
		return scene;
	}

	void Refresh(const std::shared_ptr<Talk>& talk, bool rosterChanged = false)
	{
		if (active != talk || talk->stop) return;
		const auto player = RE::PlayerCharacter::GetSingleton();
		const auto ui = RE::UI::GetSingleton();
		if (!player || !ui || ui->GetMenuOpen("MainMenu")) {
			talk->stop = true;
			return;
		}
		auto topic = RE::MenuTopicManager::GetSingleton();
		talk->paused = ui->menuMode != 0 || ui->GetMenuOpen("DialogueMenu") || (topic && topic->menuOpen);
		const auto now = Clock::now();
		if (!rosterChanged && now < talk->nextScene) return;
		talk->nextScene = now + 1s;
		json roster = json::array({ ActorRow(*player) });
		std::erase_if(talk->participants, [&](const auto& handle) {
			const auto ref = handle.get();
			const auto actor = ref ? ref->As<RE::Actor>() : nullptr;
			if (!actor || actor->IsDead(false) || !actor->Get3D()) return true;
			roster.push_back(ActorRow(*actor));
			return false;
		});
		if (talk->participants.empty()) { talk->stop = true; return; }
		auto scene = Surroundings(*player, *talk);
		std::lock_guard lock(talk->contextLock);
		talk->context = { { "actors", std::move(roster) }, { "context", std::move(scene) } };
	}

	// Resolve against the most recent scene on the game thread. Ambiguous names cannot select a target.
	using NamedActors = std::unordered_map<std::string, RE::ObjectRefHandle>;

	void Remember(NamedActors& named, RE::Actor& actor)
	{
		const auto name = actor.GetDisplayFullName();
		if (!name || !*name || actor.IsDead(false) || !actor.Get3D()) return;
		auto handle = actor.GetHandle();
		auto [found, added] = named.try_emplace(name, handle);
		if (!added && found->second != handle) found->second = RE::ObjectRefHandle{};
	}

	void Command(RE::Actor& actor, const std::string& command, RE::Actor* target)
	{
		F4SE::log::info("action {} requested for {:08X}", command, actor.GetFormID());
		if (command == "stand_down") { actor.StopCombat(); return; }
		const auto gameVM = RE::GameVM::GetSingleton();
		auto vm = gameVM ? gameVM->GetVM() : nullptr;
		if (!vm) return;
		auto& handles = vm->GetObjectHandlePolicy();
		auto handle = handles.GetHandleForObject(RE::BSScript::GetVMTypeID<RE::Actor>(), &actor);
		if (handle == handles.EmptyHandle()) return;
		bool sent = false;
		if (command == "attack" || command == "walk_to") {
			if (!target || target == &actor) { Notify("找不到唯一的行动目标"); return; }
			sent = command == "attack" ? vm->DispatchMethodCall(handle, "Actor", "StartCombat", nullptr, target, false) :
				vm->DispatchMethodCall(handle, "Actor", "PathToReference", nullptr, static_cast<RE::TESObjectREFR*>(target), 0.0f);
		} else if (command == "open_inventory") {
			sent = vm->DispatchMethodCall(handle, "Actor", "OpenInventory", nullptr, false);
		} else if (command == "wait_here" || command == "follow_player" || command == "stop_following") {
			const auto faction = RE::TESForm::GetFormByID<RE::TESFaction>(0x00023C01);  // Fallout4.esm CurrentCompanionFaction
			if (!faction || !actor.IsInFaction(faction)) { Notify("请先通过原版对话招募这位同伴"); return; }
			if (command == "stop_following") sent = vm->DispatchMethodCall(handle, "Actor", "SetCompanion", nullptr, false, true);
			else sent = vm->DispatchMethodCall(handle, "Actor", command == "wait_here" ? "FollowerWait" : "FollowerFollow", nullptr);
		} else return;
		if (!sent) F4SE::log::warn("Game script rejected {} for {:08X}", command, actor.GetFormID());
	}

	void Apply(const std::shared_ptr<Talk>& talk, json actions)
	{
		if (!actions.is_array() || actions.empty()) return;
		F4SE::GetTaskInterface()->AddTask([talk, actions = std::move(actions)] {
			if (active != talk || talk->stop) return;
			NamedActors named;
			if (const auto player = RE::PlayerCharacter::GetSingleton()) Remember(named, *player);
			for (auto list : { &talk->participants, &talk->nearby }) {
				for (const auto& handle : *list) {
					auto ref = handle.get();
					if (auto actor = ref ? ref->As<RE::Actor>() : nullptr) Remember(named, *actor);
				}
			}
			auto find = [&](const json& name) {
				auto entry = name.is_string() ? named.find(name.get_ref<const std::string&>()) : named.end();
				return entry == named.end() ? RE::ObjectRefHandle{} : entry->second;
			};
			for (const auto& action : actions) {
				if (!action.is_object() || !action.contains("name") || !action["name"].is_string()) continue;
				const auto args = action.find("arguments");
				if (args == action.end() || !args->is_object() || !args->contains("source")) continue;
				const auto& command = action["name"].get_ref<const std::string&>();
				const auto target = args->contains("target") ? find((*args)["target"]).get() : nullptr;
				const auto& source = (*args)["source"];
				auto apply = [&](const json& name) {
					const auto handle = find(name);
					auto ref = handle.get();
					auto actor = ref ? ref->As<RE::Actor>() : nullptr;
					if (!actor || actor->IsPlayerRef()) return;
					const bool member = std::ranges::find(talk->participants, handle) != talk->participants.end();
					if (command == "invite_to_talk" && !member) {
						talk->participants.push_back(handle);
						Notify("已邀请这位同伴加入交谈");
					} else if (member) Command(*actor, command, target ? target->As<RE::Actor>() : nullptr);
				};
				if (source.is_array()) { for (const auto& name : source) apply(name); }
				else apply(source);
			}
		});
	}

	json Body(const HttpResponse& response)
	{
		if (!response.Ok()) throw std::runtime_error(std::format("HTTP {} {}", response.status, response.error));
		return json::parse(response.body);
	}

	bool Ready(Http& http, const std::shared_ptr<Talk>& talk)
	{
		auto response = http.Get("/v1/info", 800);
		if (!response.status) {
			HMODULE module = nullptr;
			if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
				reinterpret_cast<LPCWSTR>(&Ready), &module)) return false;
			std::wstring path(32768, L'\0');
			const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
			if (!length || length >= path.size()) return false;
			path.resize(length);
			auto service = std::filesystem::path(path).parent_path() / L"Service/AnimacyService.exe";
			if (!std::filesystem::is_regular_file(service)) return false;
			auto command = std::format(L"\"{}\" serve --host 127.0.0.1 --port {} --game fallout4 --parent-pid {}",
				service.wstring(), port, GetCurrentProcessId());
			PROCESS_INFORMATION process{};
			STARTUPINFOW startup{ sizeof(startup) };
			if (!CreateProcessW(service.c_str(), command.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW,
				nullptr, nullptr, &startup, &process)) return false;
			CloseHandle(process.hThread);
			CloseHandle(process.hProcess);
			const auto deadline = Clock::now() + 20s;
			while (!talk->stop && !response.status && Clock::now() < deadline) {
				std::this_thread::sleep_for(250ms);
				response = http.Get("/v1/info", 800);
			}
		}
		if (!response.Ok()) return false;
		auto info = Body(response);
		return info.value("name", "") == "animacy" && info.value("capabilities", json::object()).value("voice_handoff", false);
	}

	void Session(const std::shared_ptr<Talk>& talk, json request)
	{
		Http http(L"127.0.0.1", static_cast<std::uint16_t>(port));
		std::string ending = "交谈结束";
		try {
			if (!Ready(http, talk)) throw std::runtime_error("Animacy service unavailable");
			RunDialogue(http, request, { talk->stop, [talk] {
				if (!talk->refreshPending.exchange(true)) F4SE::GetTaskInterface()->AddTask([talk] {
					Refresh(talk);
					talk->refreshPending = false;
				});
				std::lock_guard lock(talk->contextLock);
				return DialogueScene{ talk->context, talk->paused.load() };
			}, [talk](std::string message) { Notice(talk, std::move(message)); },
			[talk](json actions) { Apply(talk, std::move(actions)); } });
		} catch (const std::exception& error) {
			F4SE::log::warn("Fallout conversation: {}", error.what());
			ending = "交谈中断，请查看 AnimacyFallout4.log 和语音识别设置";
		}
		F4SE::GetTaskInterface()->AddTask([talk, ending] {
			if (active == talk) {
				active.reset();
				Notify(ending);
			}
		});
	}

	template <class Handler>
	class Input final : public Handler
	{
	public:
		using Handler::Handler;

	private:
		bool ShouldHandleEvent(const RE::InputEvent* event) override
		{
			return !event || event->device.get() == RE::INPUT_DEVICE::kKeyboard;
		}
		void OnButtonEvent(const RE::ButtonEvent* event) override
		{
			if (!event || event->device.get() != RE::INPUT_DEVICE::kKeyboard ||
				!event->QJustPressed() || event->QIDCode() != talkKey) return;
			const auto ui = RE::UI::GetSingleton();
			constexpr bool menuHandler = std::is_same_v<Handler, RE::BSInputEventUser>;
			if (!ui || (ui->menuMode != 0) != menuHandler) return;
			F4SE::GetTaskInterface()->AddTask([] {
				const auto topic = RE::MenuTopicManager::GetSingleton();
				const auto ref = topic && topic->menuOpen ? topic->speaker.get() : nullptr;
				const auto actor = ref ? ref->As<RE::Actor>() : nullptr;
				const auto player = RE::PlayerCharacter::GetSingleton();
				if (active) {
					if (active->stop) return;
					if (!actor || !player || actor == player || actor->IsDead(false)) { active->stop = true; return; }
					const auto handle = actor->GetHandle();
					if (std::erase(active->participants, handle)) {
						if (active->participants.empty()) active->stop = true;
						else Notify("已让这位同伴离开交谈");
					} else {
						const auto name = actor->GetDisplayFullName();
						if (!name || !*name) return;
						for (const auto& member : active->participants) {
							auto other = member.get();
							const auto otherName = other ? other->GetDisplayFullName() : nullptr;
							if (otherName && std::string_view(name) == otherName) {
								Notify("交谈中已有同名角色");
								return;
							}
						}
						active->participants.push_back(handle);
						Notify("已邀请这位同伴加入交谈");
					}
					Refresh(active, true);
					return;
				}
				if (!actor || !player || actor == player || actor->IsDead(false)) {
					Notify("先与要交谈的人打开对话菜单");
					return;
				}
				auto talk = std::make_shared<Talk>();
				talk->participants.push_back(ref->GetHandle());
				F4SE::log::info("Conversation opened with {:08X}", actor->GetFormID());
				active = talk;
				Refresh(talk);
				if (talk->stop) { active.reset(); return; }
				auto pc = ActorRow(*player);
				json request{ { "game", "fallout4" }, { "world_id", "fallout4-" + pc.at("name").get<std::string>() },
					{ "actors", json::array({ pc, ActorRow(*actor) }) }, { "context", talk->context.at("context") },
					{ "options", { { "listen", "ptt" }, { "voice_handoff", true }, { "playback_ack", true },
						{ "actions", supportedActions } } } };
				std::thread(Session, talk, std::move(request)).detach();
			});
		}
	};

	void Message(F4SE::MessagingInterface::Message* message)
	{
		if (message->type == F4SE::MessagingInterface::kInputLoaded) {
			static Input<RE::BSInputEventUser> menuInput;
			if (auto controls = RE::MenuControls::GetSingleton()) controls->handlers.push_back(&menuInput);
			if (auto controls = RE::PlayerControls::GetSingleton()) {
				static Input<RE::PlayerInputHandler> gameInput(controls->data);
				controls->RegisterHandler(&gameInput);
			}
		} else if (message->type == F4SE::MessagingInterface::kPreLoadGame || message->type == F4SE::MessagingInterface::kNewGame) {
			if (active) active->stop = true;
			active.reset();
		}
	}
}

F4SE_EXPORT bool AnimacyStart(const F4SE::LoadInterface* api)
{
	if (api->IsEditor() || api->RuntimeVersion() != F4SE::RUNTIME_1_10_163) return false;
	F4SE::Init(api);
	talkKey = GetPrivateProfileIntW(L"Input", L"TalkScanCode", talkKey, ini);
	port = GetPrivateProfileIntW(L"Service", L"Port", port, ini);
	if (port == 0 || port > 65535 || talkKey == 0 || talkKey > 255) return false;
	return F4SE::GetTaskInterface() && F4SE::GetMessagingInterface() && F4SE::GetMessagingInterface()->RegisterListener(Message);
}
