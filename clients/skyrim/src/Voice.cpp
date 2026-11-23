#include "Voice.h"

#include "Config.h"
#include "Spatial.h"

namespace voice
{
	struct Clip
	{
		std::mutex           lock;  // guards `source`: the pump thread destroys it while others may be reading
		IXAudio2SourceVoice* source = nullptr;
		audio::Pcm           pcm;
		lips::Track          track;
		RE::FormID           speaker = 0;
		bool                 started = false;
		bool                 paused = false;
		bool                 ownsMouth = false;
		std::atomic<bool>    stopped{ false };
		std::atomic<bool>    released{ false };
	};
}

namespace
{
	constexpr RE::FormID kMasterCategory = 0x000EB803;  // Skyrim.esm: master volume
	constexpr RE::FormID kVoiceCategory = 0x000876BD;   // Skyrim.esm: the Voice slider
	constexpr double     kMouthLead = 0.04;             // the mouth moves a frame or two ahead of the sound

	IXAudio2*               g_engine = nullptr;
	IXAudio2MasteringVoice* g_master = nullptr;
	std::once_flag          g_init;

	std::mutex                               g_mutex;
	std::vector<std::shared_ptr<voice::Clip>> g_clips;
	std::vector<RE::FormID>                  g_listeners;
	bool                                     g_pumping = false;

	// Which column of the camera's rotation points forward, learned in first person against the player's heading.
	int g_forwardColumn = -1;
	int g_votes[3]{};

	void Start()
	{
		const HRESULT com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
		HRESULT       hr = XAudio2Create(&g_engine, 0, XAUDIO2_DEFAULT_PROCESSOR);
		if (SUCCEEDED(hr)) {
			hr = g_engine->CreateMasteringVoice(&g_master, 2, 0);
		}
		if (FAILED(hr)) {
			SKSE::log::error("XAudio2 did not start (0x{:08X})", static_cast<std::uint32_t>(hr));
			if (g_engine) {
				g_engine->Release();
				g_engine = nullptr;
			}
			g_master = nullptr;
		} else {
			SKSE::log::info("XAudio2 voice output ready");
		}
		if (SUCCEEDED(com)) {
			CoUninitialize();
		}
	}

	float GameVolume()
	{
		float      volume = Config::Get().volume;
		const auto master = RE::TESForm::LookupByID<RE::BGSSoundCategory>(kMasterCategory);
		const auto voices = RE::TESForm::LookupByID<RE::BGSSoundCategory>(kVoiceCategory);
		if (master) {
			volume *= master->GetCategoryVolume();
		}
		if (voices) {
			volume *= voices->GetCategoryVolume();
		}
		return std::clamp(volume, 0.0f, 2.0f);
	}

	spatial::Vec3 Vec(const RE::NiPoint3& p)
	{
		return { p.x, p.y, p.z };
	}

	RE::NiPoint3 HeadOf(RE::Actor* actor)
	{
		auto point = actor->GetLookingAtLocation();
		if (point.x == 0.0f && point.y == 0.0f && point.z == 0.0f) {
			point = actor->GetPosition();
			point.z += 110.0f;
		}
		return point;
	}

	// The listener's forward direction: the camera's once its axes are known, the player's heading until then.
	spatial::Vec3 ListenerForward(RE::PlayerCharacter* player)
	{
		const float   heading = player->GetAngleZ();
		spatial::Vec3 body{ std::sin(heading), std::cos(heading), 0.0f };
		const auto    camera = RE::Main::WorldRootCamera();
		if (!camera) {
			return body;
		}
		const auto&   m = camera->world.rotate;
		spatial::Vec3 columns[3];
		for (int c = 0; c < 3; ++c) {
			columns[c] = { m.entry[0][c], m.entry[1][c], m.entry[2][c] };
		}
		const auto playerCamera = RE::PlayerCamera::GetSingleton();
		if (g_forwardColumn < 0 && playerCamera && playerCamera->IsInFirstPerson()) {
			for (int c = 0; c < 3; ++c) {
				const float flat = std::sqrt(columns[c].x * columns[c].x + columns[c].y * columns[c].y);
				if (flat > 0.5f && (columns[c].x * body.x + columns[c].y * body.y) / flat > 0.95f && ++g_votes[c] >= 20) {
					g_forwardColumn = c;
					SKSE::log::info("camera forward is rotation column {}", c);
				}
			}
		}
		return g_forwardColumn >= 0 ? columns[g_forwardColumn] : body;
	}

	void WriteMouth(RE::Actor* actor, const lips::Shape& shape)
	{
		const auto face = actor ? actor->GetFaceGenAnimationData() : nullptr;
		if (!face) {
			return;
		}
		RE::BSSpinLockGuard guard(face->lock);
		auto&               phonemes = face->phenomeKeyFrame;
		if (!phonemes.values || phonemes.count < static_cast<std::uint32_t>(lips::kCount)) {
			return;
		}
		for (int i = 0; i < lips::kCount; ++i) {
			phonemes.SetValue(static_cast<std::uint32_t>(i), shape[i]);
		}
	}

	void LookAt(RE::Actor* actor, RE::NiPoint3 target)
	{
		if (!actor || actor->IsInCombat() || !Config::Get().headTracking) {
			return;
		}
		if (const auto process = actor->GetActorRuntimeData().currentProcess) {
			process->SetHeadtrackTarget(actor, target);
		}
	}
}

namespace
{
	// Main thread: place each playing voice, move its speaker's mouth, turn heads.
	void Tick(std::vector<std::shared_ptr<voice::Clip>> clips, std::vector<RE::FormID> listeners)
	{
		const auto player = RE::PlayerCharacter::GetSingleton();
		if (!player) {
			return;
		}
		const auto&         config = Config::Get();
		const auto          ear = Vec(HeadOf(player));
		const auto          forward = ListenerForward(player);
		const float         volume = GameVolume();
		const RE::NiPoint3  playerHead = HeadOf(player);
		for (const auto& clip : clips) {
			std::lock_guard clipLock(clip->lock);
			const auto actor = RE::TESForm::LookupByID<RE::Actor>(clip->speaker);
			const bool done = clip->stopped || !clip->source;
			XAUDIO2_VOICE_STATE state{};
			if (clip->source) {
				clip->source->GetState(&state, 0);
			}
			const bool   finished = done || state.BuffersQueued == 0;
			const double played = clip->pcm.rate > 0 ? static_cast<double>(state.SamplesPlayed) / clip->pcm.rate : 0.0;
			if (actor && actor->Is3DLoaded()) {
				if (clip->source && !done) {
					const auto  gains = config.spatial ? spatial::Pan(ear, forward, Vec(HeadOf(actor))) : spatial::Gains{};
					const float matrix[2] = { gains.left * volume, gains.right * volume };
					clip->source->SetOutputMatrix(g_master, 1, 2, matrix);
				}
				if (config.lipSync && clip->ownsMouth) {
					const double seconds = played + kMouthLead;
					WriteMouth(actor, finished || clip->paused ? lips::Shape{} : clip->track.At(seconds));
				}
				if (!finished && !clip->paused) {
					LookAt(actor, playerHead);
					const auto mouth = HeadOf(actor);
					for (const auto id : listeners) {
						if (id != clip->speaker) {
							LookAt(RE::TESForm::LookupByID<RE::Actor>(id), mouth);
						}
					}
				}
			} else if (clip->source && !done) {
				const float centre[2] = { volume, volume };  // narrator or someone out of sight: no position
				clip->source->SetOutputMatrix(g_master, 1, 2, centre);
			}
			if (finished) {
				clip->released = true;
			} else if (!clip->started && !clip->paused) {
				clip->started = SUCCEEDED(clip->source->Start(0));
				if (!clip->started) {
					clip->released = true;
				}
			}
		}
	}
}

namespace
{
	std::atomic<bool> g_tickPending{ false };

	void Release(const std::shared_ptr<voice::Clip>& clip)
	{
		std::lock_guard clipLock(clip->lock);
		if (clip->source) {
			clip->source->Stop(0);
			clip->source->FlushSourceBuffers();
			clip->source->DestroyVoice();
			clip->source = nullptr;
		}
	}

	// Runs while any clip is alive: one update at a time on the main thread (60 a second), cleanup in between.
	void Pump()
	{
		for (;;) {
			std::this_thread::sleep_for(16ms);
			if (g_tickPending) {
				continue;  // the last update has not run yet (loading screen, menu): do not pile up more
			}
			std::vector<std::shared_ptr<voice::Clip>> clips;
			std::vector<RE::FormID>                   listeners;
			{
				std::lock_guard lock(g_mutex);
				std::erase_if(g_clips, [](const auto& clip) {
					if (clip->released) {
						Release(clip);
						return true;
					}
					return false;
				});
				if (g_clips.empty()) {
					g_pumping = false;
					return;
				}
				clips = g_clips;
				listeners = g_listeners;
			}
			const auto tasks = SKSE::GetTaskInterface();
			if (!tasks) {
				continue;
			}
			g_tickPending = true;
			tasks->AddTask([clips, listeners]() {
				try {
					Tick(clips, listeners);
				} catch (const std::exception& error) {
					SKSE::log::error("voice position update failed: {}", error.what());
				}
				g_tickPending = false;
			});
		}
	}
}

namespace voice
{
	bool Ready()
	{
		std::call_once(g_init, Start);
		return g_engine && g_master;
	}

	std::shared_ptr<Clip> Play(audio::Pcm pcm, lips::Track track, RE::FormID speaker, bool paused)
	{
		if (!Ready() || pcm.samples.empty()) {
			return nullptr;
		}
		auto clip = std::make_shared<Clip>();
		clip->pcm = std::move(pcm);
		clip->track = std::move(track);
		clip->speaker = speaker;
		clip->paused = paused;
		clip->ownsMouth = !paused;
		WAVEFORMATEX format{};
		format.wFormatTag = WAVE_FORMAT_IEEE_FLOAT;
		format.nChannels = 1;
		format.nSamplesPerSec = static_cast<DWORD>(clip->pcm.rate);
		format.wBitsPerSample = 32;
		format.nBlockAlign = 4;
		format.nAvgBytesPerSec = format.nSamplesPerSec * 4;
		if (FAILED(g_engine->CreateSourceVoice(&clip->source, &format))) {
			SKSE::log::warn("could not open a voice at {} Hz", clip->pcm.rate);
			return nullptr;
		}
		XAUDIO2_BUFFER buffer{};
		buffer.Flags = XAUDIO2_END_OF_STREAM;
		buffer.AudioBytes = static_cast<UINT32>(clip->pcm.samples.size() * sizeof(float));
		buffer.pAudioData = reinterpret_cast<const BYTE*>(clip->pcm.samples.data());
		const float silent[2] = { 0.0f, 0.0f };  // the first tick sets the real levels before anything is heard
		clip->source->SetOutputMatrix(g_master, 1, 2, silent);
		if (!Config::Get().spatial) {
			const float centre[2] = { Config::Get().volume, Config::Get().volume };
			clip->source->SetOutputMatrix(g_master, 1, 2, centre);
		}
		if (FAILED(clip->source->SubmitSourceBuffer(&buffer))) {
			Release(clip);
			return nullptr;
		}
		std::lock_guard lock(g_mutex);
		g_clips.push_back(clip);
		if (!g_pumping) {
			g_pumping = true;
			std::thread(Pump).detach();
		}
		return clip;
	}

	void Pause(const std::shared_ptr<Clip>& clip, bool paused, bool ownsMouth)
	{
		if (!clip) {
			return;
		}
		std::lock_guard lock(clip->lock);
		if (clip->stopped || clip->released || !clip->source) {
			return;
		}
		clip->ownsMouth = ownsMouth;
		if (clip->paused == paused) {
			return;
		}
		clip->paused = paused;
		if (clip->started) {
			const HRESULT result = paused ? clip->source->Stop(0) : clip->source->Start(0);
			if (FAILED(result)) {
				clip->stopped = true;
			}
		}
	}

	bool Playing(const std::shared_ptr<Clip>& clip)
	{
		if (!clip) {
			return false;
		}
		std::lock_guard clipLock(clip->lock);
		if (clip->stopped || clip->released || !clip->source) {
			return false;
		}
		XAUDIO2_VOICE_STATE state{};
		clip->source->GetState(&state, XAUDIO2_VOICE_NOSAMPLESPLAYED);
		return state.BuffersQueued > 0;
	}

	double Position(const std::shared_ptr<Clip>& clip)
	{
		if (!clip || clip->pcm.rate <= 0) {
			return 0.0;
		}
		std::lock_guard clipLock(clip->lock);
		if (!clip->source) {
			return 0.0;
		}
		XAUDIO2_VOICE_STATE state{};
		clip->source->GetState(&state, 0);
		return static_cast<double>(state.SamplesPlayed) / clip->pcm.rate;
	}

	void Stop(const std::shared_ptr<Clip>& clip)
	{
		if (!clip) {
			return;
		}
		std::lock_guard clipLock(clip->lock);
		if (!clip->stopped.exchange(true) && clip->source) {
			clip->source->Stop(0);
			clip->source->SetVolume(0.0f);
		}
	}

	void StopAll()
	{
		std::lock_guard lock(g_mutex);
		for (const auto& clip : g_clips) {
			std::lock_guard clipLock(clip->lock);
			if (!clip->stopped.exchange(true) && clip->source) {
				clip->source->Stop(0);
				clip->source->SetVolume(0.0f);
			}
		}
	}

	void SetListeners(std::vector<RE::FormID> listeners)
	{
		std::lock_guard lock(g_mutex);
		g_listeners = std::move(listeners);
	}
}

// ENGINE
