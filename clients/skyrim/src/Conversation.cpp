#include "Conversation.h"

#include "Actions.h"
#include "Config.h"
#include "Forms.h"
#include "Game.h"
#include "Overlay.h"
#include "Voice.h"

namespace
{
	constexpr std::size_t kMaxPeople = 8;
	constexpr std::size_t kMaxInputs = 8;

	json Parse(const HttpResponse& reply)
	{
		auto body = json::parse(reply.body, nullptr, false);
		return body.is_object() ? std::move(body) : json::object();
	}

	void Notice(std::string text)
	{
		game::Later([text = std::move(text)] { game::Notify(text); });
	}
}

Conversation& Conversation::Get()
{
	// SKSE keeps the module loaded for the game's lifetime.
	static auto* instance = new Conversation;
	return *instance;
}

Http& Conversation::http()
{
	std::lock_guard lock(mutex_);
	if (!http_) {
		http_ = std::make_unique<Http>(Config::Get().host, Config::Get().port);
	}
	return *http_;
}

std::shared_ptr<Conversation::Run> Conversation::Current() const
{
	std::lock_guard lock(mutex_);
	return current_ && !current_->stop ? current_ : nullptr;
}

bool Conversation::Active() const
{
	return static_cast<bool>(Current());
}

bool Conversation::Contains(RE::FormID actor) const
{
	const auto run = Current();
	if (!run) {
		return false;
	}
	std::lock_guard lock(run->mutex);
	return std::ranges::find(run->participants, actor) != run->participants.end();
}

void Conversation::Start(RE::Actor* actor)
{
	const auto player = RE::PlayerCharacter::GetSingleton();
	if (!player || !game::CanTalkTo(actor) || Active()) {
		return;
	}
	auto run = std::make_shared<Run>();
	run->participants = { player->GetFormID(), actor->GetFormID() };
	const auto& config = Config::Get();
	json request = {
		{ "game", REL::Module::IsVR() ? "skyrimvr" : "skyrim" },
		{ "world_id", game::WorldId() },
		{ "actors", game::ActorsJson(run->participants) },
		{ "context", game::ContextJson(config.nearbyMeters, run->participants) },
		{ "options", { { "playback_ack", true }, { "listen", config.serverListens ? "ptt" : "" },
			{ "voice_handoff", true }, { "actions", actions::Supported() } } },
	};
	{
		std::lock_guard lock(mutex_);
		current_ = run;
	}
	forms::SetActive(true);
	forms::MarkParticipant(actor, true);
	UpdateListeners(run);
	std::thread([this, run, request = std::move(request)] {
		try {
			Work(run, request);
		} catch (const std::exception& error) {
			SKSE::log::error("conversation worker: {}", error.what());
		}
		Finish(run);
	}).detach();
}

void Conversation::UpdateListeners(const std::shared_ptr<Run>& run)
{
	std::lock_guard lock(run->mutex);
	voice::SetListeners(run->participants);
}

void Conversation::Join(RE::Actor* actor)
{
	const auto run = Current();
	if (!run || !game::CanTalkTo(actor)) {
		return;
	}
	const auto id = actor->GetFormID();
	{
		std::lock_guard lock(run->mutex);
		if (run->participants.size() >= kMaxPeople ||
			std::ranges::find(run->participants, id) != run->participants.end()) {
			return;
		}
		run->participants.push_back(id);
	}
	forms::MarkParticipant(actor, true);
	UpdateListeners(run);
}

void Conversation::Leave(RE::FormID actor)
{
	const auto run = Current();
	if (!run) {
		return;
	}
	bool alone = false;
	{
		std::lock_guard lock(run->mutex);
		if (run->participants.size() < 2 || actor == run->participants.front() ||
			!std::erase(run->participants, actor)) {
			return;
		}
		alone = run->participants.size() == 1;
	}
	forms::MarkParticipant(RE::TESForm::LookupByID<RE::Actor>(actor), false);
	if (alone) {
		Stop();
	} else {
		UpdateListeners(run);
	}
}

void Conversation::Submit(std::string text)
{
	const auto run = Current();
	if (!run || text.empty()) {
		return;
	}
	std::lock_guard lock(run->mutex);
	if (run->inputs.size() < kMaxInputs) {
		run->inputs.push_back({ std::format("text-{}", ++run->nextInput), std::move(text) });
	} else {
		Notice(Config::Get().Text("上一条还在发送，请稍等。", "Previous messages are still sending."));
	}
}

void Conversation::Stop()
{
	std::shared_ptr<Run> run;
	{
		std::lock_guard lock(mutex_);
		run = std::move(current_);
	}
	if (!run) {
		return;
	}
	run->stop = true;
	{
		std::lock_guard lock(run->mutex);
		if (run->playback) {
			voice::Stop(run->playback->clip);
			subtitles::Clear(run->playback->subtitle);
		}
		for (const auto id : run->participants) {
			forms::MarkParticipant(RE::TESForm::LookupByID<RE::Actor>(id), false);
		}
	}
	forms::SetActive(false);
	overlay::CloseInput();
	voice::SetListeners({});
}

void Conversation::Finish(const std::shared_ptr<Run>& run)
{
	game::Later([this, run] {
		{
			std::lock_guard lock(mutex_);
			if (current_ != run) {
				return;
			}
		}
		Stop();
	});
}

void Conversation::ApplyActions(const std::shared_ptr<Run>& run, json list)
{
	if (!list.is_array() || list.empty()) {
		return;
	}
	game::Later([this, run, list = std::move(list)] {
		if (Current() != run) {
			return;
		}
		actions::Context context;
		{
			std::lock_guard lock(run->mutex);
			context.participants = run->participants;
		}
		context.invite = [this](RE::Actor* actor) { Join(actor); };
		for (const auto& action : list) {
			if (action.is_object()) {
				try {
					auto note = actions::Run(action, context);
					if (!note.empty()) {
						Notice(std::move(note));
					}
				} catch (const json::exception& error) {
					SKSE::log::warn("skipping malformed game action: {}", error.what());
				}
			}
		}
	});
}

void Conversation::Work(const std::shared_ptr<Run>& run, const json& request)
{
	const auto& config = Config::Get();
	if (!EnsureServer(*run)) {
		if (!run->stop) {
			Notice(config.Text("连不上 Animacy 服务。", "Cannot reach the Animacy server."));
		}
		return;
	}
	const auto created = http().Post("/v1/sessions", request, 10000);
	const auto body = Parse(created);
	const auto id = body.value("session_id", "");
	if (!created.Ok() || id.empty() || id.size() > 64) {
		if (!run->stop) {
			Notice(body.value("error", std::string(config.Text("对话没能开始。", "The conversation could not start."))));
		}
		return;
	}
	const auto route = "/v1/sessions/" + id;
	if (run->stop) {
		http().Delete(route, 1500);
		return;
	}
	const auto key = body.value("listen_key", "");
	run->voiceHandoff = !key.empty();

	std::jthread controller([this, run, route](std::stop_token stop) {
		try {
			Control(run, route, stop);
		} catch (const std::exception& error) {
			SKSE::log::warn("conversation controls: {}", error.what());
			run->stop = true;
		}
	});
	int failures = 0;
	while (!run->stop) {
		const auto reply = http().Get(route + "/next?wait=2&hold_turn=1&replay=1", 4000);
		if (run->stop || reply.status == 404) {
			break;
		}
		if (!reply.Ok()) {
			if (++failures >= 4) {
				Notice(config.Text("和 Animacy 的连接断开了。", "The connection to Animacy ended."));
				break;
			}
			std::this_thread::sleep_for(200ms);
			continue;
		}
		failures = 0;
		const auto item = Parse(reply);
		const auto type = item.value("type", "");
		if (type == "line") {
			PlayLine(run, route, item);
		} else if (type == "action") {
			ApplyActions(run, item.value("actions", json::array()));
		} else if (type == "end") {
			break;
		}
	}
	run->stop = true;
	controller.request_stop();
	http().Delete(route, 1500);
}
