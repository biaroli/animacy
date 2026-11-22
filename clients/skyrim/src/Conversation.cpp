#include "Conversation.h"

#include "Config.h"
#include "Game.h"

namespace
{
	json Parse(const std::string& body)
	{
		auto value = json::parse(body, nullptr, false);
		return value.is_discarded() ? json::object() : value;
	}

	void NotifyLater(std::string text)
	{
		SKSE::GetTaskInterface()->AddTask([text = std::move(text)]() { game::Notify(text); });
	}
}

Conversation& Conversation::Get()
{
	static Conversation instance;
	return instance;
}

Http& Conversation::http()
{
	std::lock_guard lock(mutex_);
	if (!http_) {
		http_ = std::make_unique<Http>(Config::Get().host, Config::Get().port);
	}
	return *http_;
}

bool Conversation::Active() const
{
	std::lock_guard lock(mutex_);
	return current_ && !current_->finished.load() && !current_->stop.load();
}

void Conversation::Start(json request, std::vector<RE::FormID> participants)
{
	auto run = std::make_shared<Run>();
	run->participants = std::move(participants);
	{
		std::lock_guard lock(mutex_);
		if (current_ && !current_->finished.load() && !current_->stop.load()) {
			return;
		}
		current_ = run;
	}
	std::thread([this, run, request = std::move(request)]() mutable {
		try {
			Work(run, std::move(request));
		} catch (const std::exception& error) {
			SKSE::log::error("conversation worker stopped: {}", error.what());
		} catch (...) {
			SKSE::log::error("conversation worker stopped by an unknown error");
		}
		run->finished = true;
	}).detach();
}

void Conversation::Stop()
{
	std::shared_ptr<Run> run;
	{
		std::lock_guard lock(mutex_);
		run = current_;
	}
	if (!run || run->stop.exchange(true)) {
		return;
	}
	PlaySoundW(nullptr, nullptr, 0);
	std::string session;
	{
		std::lock_guard lock(run->mutex);
		session = run->session;
	}
	if (!session.empty()) {
		std::thread([this, session]() { http().Delete("/v1/sessions/" + session, 3000); }).detach();
	}
}

void Conversation::Work(std::shared_ptr<Run> run, json request)
{
	const auto& config = Config::Get();
	if (!EnsureServer(*run)) {
		NotifyLater(config.Text("连不上 Animacy 服务，先启动它再对话", "Cannot reach the Animacy server; start it first"));
		return;
	}
	const auto created = http().Post("/v1/sessions", request, 15000);
	const auto body = Parse(created.body);
	if (!created.Ok() || !body.contains("session_id")) {
		SKSE::log::warn("start failed: HTTP {} {} {}", created.status, created.error, created.body.substr(0, 300));
		NotifyLater(std::string(config.Text("对话没能开始：", "The conversation could not start: ")) +
			body.value("error", created.error.empty() ? std::format("HTTP {}", created.status) : created.error));
		return;
	}
	const std::string session = body["session_id"].get<std::string>();
	{
		std::lock_guard lock(run->mutex);
		run->session = session;
	}
	if (run->stop) {
		http().Delete("/v1/sessions/" + session, 3000);
		return;
	}
	std::thread([this, run, session]() { Heartbeat(run, session); }).detach();

	int failures = 0;
	while (!run->stop) {
		const auto reply = http().Get("/v1/sessions/" + session + "/next?wait=20&hold_turn=1", 30000);
		if (run->stop) {
			break;
		}
		if (reply.status == 404 || (reply.status == 409 && Parse(reply.body).value("code", "") == "ended")) {
			NotifyLater(config.Text("对话结束了", "The conversation ended"));
			break;
		}
		if (!reply.Ok()) {
			SKSE::log::warn("poll failed: HTTP {} {}", reply.status, reply.error);
			if (++failures >= 5) {
				NotifyLater(config.Text("和 Animacy 服务的连接断了，对话结束", "Lost the Animacy server; the conversation ended"));
				break;
			}
			std::this_thread::sleep_for(1s);
			continue;
		}
		failures = 0;
		const auto item = Parse(reply.body);
		const auto type = item.value("type", "");
		if (type == "line") {
			PlayLine(*run, session, item);
		} else if (type == "player_turn") {
			RefreshContext(*run, session);
		} else if (type == "action") {
			SKSE::log::info("action not carried out by this client yet: {}", item.dump().substr(0, 300));
		} else if (type == "end") {
			NotifyLater(config.Text("对话结束了", "The conversation ended"));
			break;
		}
	}
	run->stop = true;
}
