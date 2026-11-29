#pragma once

#include "Wav.h"
#include <mmsystem.h>
#include <mmreg.h>

class Playback
{
public:
	explicit Playback(audio::Pcm pcm) : samples_(std::move(pcm.samples)), rate_(pcm.rate)
	{
		WAVEFORMATEX format{ WAVE_FORMAT_IEEE_FLOAT, 1, static_cast<DWORD>(pcm.rate),
			static_cast<DWORD>(pcm.rate * sizeof(float)), sizeof(float), 32, 0 };
		if (waveOutOpen(&device_, WAVE_MAPPER, &format, 0, 0, CALLBACK_NULL) != MMSYSERR_NOERROR)
			return;
		header_.lpData = reinterpret_cast<char*>(samples_.data());
		header_.dwBufferLength = static_cast<DWORD>(samples_.size() * sizeof(float));
		prepared_ = waveOutPrepareHeader(device_, &header_, sizeof(header_)) == MMSYSERR_NOERROR;
		// Queue paused so the worker can check menus before the first sample.
		waveOutPause(device_);
		queued_ = prepared_ && waveOutWrite(device_, &header_, sizeof(header_)) == MMSYSERR_NOERROR;
	}
	Playback(const Playback&) = delete;
	Playback& operator=(const Playback&) = delete;
	~Playback()
	{
		if (device_) {
			waveOutReset(device_);
			if (prepared_) waveOutUnprepareHeader(device_, &header_, sizeof(header_));
			waveOutClose(device_);
		}
	}
	bool Ready() const { return queued_; }
	bool Finished() const { return (header_.dwFlags & WHDR_DONE) != 0; }
	void Pause(bool paused)
	{
		if (paused != paused_) {
			if (paused) waveOutPause(device_);
			else waveOutRestart(device_);
			paused_ = paused;
		}
	}
	unsigned PlayedMs() const
	{
		MMTIME position{};
		position.wType = TIME_MS;
		if (waveOutGetPosition(device_, &position, sizeof(position)) != MMSYSERR_NOERROR) return 0;
		if (position.wType == TIME_MS) return position.u.ms;
		if (position.wType == TIME_SAMPLES) return static_cast<unsigned>(1000ULL * position.u.sample / rate_);
		if (position.wType == TIME_BYTES) return static_cast<unsigned>(1000ULL * position.u.cb / sizeof(float) / rate_);
		return 0;
	}

private:
	std::vector<float> samples_;
	unsigned rate_;
	HWAVEOUT device_ = nullptr;
	WAVEHDR header_{};
	bool prepared_ = false, queued_ = false, paused_ = true;
};
