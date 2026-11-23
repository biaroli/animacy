#pragma once

#include <cstdint>
#include <optional>
#include <string_view>
#include <vector>

// Pure code (no game headers): also built into the native test program.
namespace audio
{
	// Mono samples in -1..1.
	struct Pcm
	{
		std::vector<float> samples;
		int                rate = 0;

		[[nodiscard]] double Seconds() const { return rate > 0 ? static_cast<double>(samples.size()) / rate : 0.0; }
	};

	// Reads a RIFF WAVE file: PCM 8/16/24/32-bit or 32-bit float, any channel count (mixed down to mono).
	std::optional<Pcm> ParseWav(std::string_view bytes);
}
