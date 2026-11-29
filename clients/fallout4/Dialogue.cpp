#include "Http.h"
#include "Dialogue.h"
#include "Playback.h"

namespace
{
	using namespace std::chrono_literals;
	using Clock = std::chrono::steady_clock;

	json Body(const HttpResponse& response)
	{
		if (!response.Ok()) throw std::runtime_error(std::format("HTTP {} {}", response.status, response.error));
		return json::parse(response.body);
	}

	struct SessionRoute
	{
		Http& http;
		std::string path;
		~SessionRoute() { if (!path.empty()) http.Delete(path, 1500); }
		HttpResponse Read(const std::string& suffix)
		{
			auto response = http.Get(path + suffix, 1500);
			return response.Ok() || response.status ? response : http.Get(path + suffix, 1500);
		}
		// Called for replaceable snapshots and voice inputs which carry a deduplication id.
		HttpResponse Update(const std::string& suffix, const json& payload)
		{
			auto response = http.Post(path + suffix, payload, 3000);
			return response.Ok() || response.status ? response : http.Post(path + suffix, payload, 3000);
		}
		bool Acknowledge(const json& id)
		{
			json ack{ { "line_id", id } };
			auto response = http.Post(path + "/playback", ack, 1500);
			if (!response.status) {
				response = http.Post(path + "/playback", ack, 1500);
			}
			if (response.status == 409) return false;
			Body(response);
			return true;
		}
	};
}

void RunDialogue(Http& http, const json& request, const DialogueGame& game)
{
	SessionRoute session{ http };
	if (!game.stopped) {
		const auto created = Body(http.Post("/v1/sessions", request, 5000));
		const auto id = created.at("session_id").get<std::string>();
		if (id.size() != 32 || id.find_first_not_of("0123456789abcdef") != std::string::npos)
			throw std::runtime_error("invalid session id");
		session.path = "/v1/sessions/" + id;
		if (!created.contains("listen_key")) throw std::runtime_error("configure speech recognition in Animacy settings");
		game.notice("退出原版对话菜单，按住 " + created.at("listen_key").get<std::string>() + " 说话");
	}
	Clock::time_point nextScene{}, nextBeat{};
	json sent, line;
	std::unique_ptr<Playback> audio;
	double silentLeft = 0;
	bool shown = false, menuPaused = true, wasPaused = true;
	auto tick = Clock::now();
	while (!game.stopped) {
		const auto now = Clock::now();
		const auto delta = std::chrono::duration<double>(now - tick).count();
		tick = now;
		if (now >= nextScene) {
			auto snapshot = game.scene();
			if (menuPaused != snapshot.paused) nextBeat = now;
			menuPaused = snapshot.paused;
			json scene = std::move(snapshot.update);
			if (scene.is_object() && scene != sent) {
				Body(session.Update("/context", scene));
				sent = std::move(scene);
			}
			nextScene = now + 250ms;
		}
		if (now >= nextBeat) {
			Body(session.Update("/heartbeat", { { "paused", menuPaused } }));
			nextBeat = now + 3s;
		}
		auto voice = Body(session.Read("/voice"));
		const bool paused = menuPaused || voice.value("paused", false);
		if (audio) audio->Pause(paused);
		if (voice.at("input").is_object()) {
			json packet{ { "voice_input_id", voice["input"].at("id") } };
			if (line.is_object()) packet["playback"] = { { "line_id", line.at("line_id") },
				{ "played_ms", audio ? audio->PlayedMs() : 0 } };
			auto reply = session.Update("/input", packet);
			if (reply.status == 409 && packet.erase("playback")) reply = session.Update("/input", packet);
			Body(reply);
			audio.reset();
			line = nullptr;
		} else if (!paused && line.is_object()) {
			if (!shown) {
				game.notice(line.value("speaker", "") + "： " + line.value("text", ""));
				shown = true;
			}
			if (!wasPaused) silentLeft -= delta;
			if (audio ? audio->Finished() : silentLeft <= 0) {
				if (session.Acknowledge(line.at("line_id"))) game.actions(line.at("actions"));
				audio.reset();
				line = nullptr;
			}
		} else if (!paused) {
			auto event = Body(session.Read("/next?wait=0.15&hold_turn=1&replay=1"));
			const auto type = event.at("type");
			if (type == "end") break;
			if (type == "action") game.actions(event.at("actions"));
			if (type == "line") {
				line = std::move(event);
				shown = false;
				silentLeft = std::clamp(line.value("duration", 2.0), 0.2, 120.0);
				if (!line.value("silent", false) && line.contains("audio_url") && line["audio_url"].is_string()) {
					const auto& url = line["audio_url"].get_ref<const std::string&>();
					if (url.starts_with("/v1/audio/")) {
						auto wav = http.Get(url, 5000);
						if (auto pcm = wav.Ok() ? audio::ParseWav(wav.body) : std::nullopt) {
							audio = std::make_unique<Playback>(std::move(*pcm));
							if (!audio->Ready()) audio.reset();
						}
					}
					// Lost audio or a disconnected sound device still allows subtitles, PTT and line actions.
				}
				// Poll the voice state and start this queued line without an extra idle tick.
				continue;
			}
		}
		wasPaused = paused;
		std::this_thread::sleep_for(70ms);
	}
}
