#include "LipSync.h"

#include <algorithm>
#include <cmath>

namespace
{
	constexpr float kPi = 3.14159265f;

	float Clamp01(float v) { return std::clamp(v, 0.0f, 1.0f); }

	float Smoothstep(float edge0, float edge1, float v)
	{
		const float t = Clamp01((v - edge0) / (edge1 - edge0));
		return t * t * (3.0f - 2.0f * t);
	}

	struct Features
	{
		float rms = 0.0f;
		float zcr = 0.0f;  // sign changes per sample
		float low = 0.0f;  // share of energy below about 900 Hz
	};
}

namespace lips
{
	Shape Track::At(double seconds) const
	{
		Shape out{};
		if (frames.empty() || seconds < 0.0) {
			return out;
		}
		const double position = seconds / frameSeconds;
		const auto   index = static_cast<std::size_t>(position);
		if (index + 1 >= frames.size()) {
			return index < frames.size() ? frames[index] : out;
		}
		const float t = static_cast<float>(position - static_cast<double>(index));
		for (int i = 0; i < kCount; ++i) {
			out[i] = frames[index][i] * (1.0f - t) + frames[index + 1][i] * t;
		}
		return out;
	}

	float Track::Openness(double seconds) const
	{
		const auto shape = At(seconds);
		return std::max({ shape[kAah] + shape[kBigAah], shape[kOh] + shape[kOohQ], shape[kEh] + shape[kEee] });
	}

	Track Analyze(const std::vector<float>& mono, int rate, float strength)
	{
		Track track;
		if (mono.empty() || rate <= 0) {
			return track;
		}
		const std::size_t hop = static_cast<std::size_t>(rate) / 100;
		const std::size_t window = hop * 2;
		if (hop == 0) {
			return track;
		}
		std::vector<float> lowpass(mono.size());
		const float        a = 1.0f - std::exp(-2.0f * kPi * 900.0f / static_cast<float>(rate));
		float              state = 0.0f;
		for (std::size_t i = 0; i < mono.size(); ++i) {
			state += a * (mono[i] - state);
			lowpass[i] = state;
		}

		std::vector<Features> features;
		for (std::size_t start = 0; start < mono.size(); start += hop) {
			const std::size_t end = std::min(mono.size(), start + window);
			double            energy = 0.0, lowEnergy = 0.0;
			int               crossings = 0;
			for (std::size_t i = start; i < end; ++i) {
				energy += static_cast<double>(mono[i]) * mono[i];
				lowEnergy += static_cast<double>(lowpass[i]) * lowpass[i];
				if (i > start && (mono[i] >= 0.0f) != (mono[i - 1] >= 0.0f)) {
					++crossings;
				}
			}
			const double count = static_cast<double>(std::max<std::size_t>(1, end - start));
			Features     f;
			f.rms = static_cast<float>(std::sqrt(energy / count));
			f.zcr = static_cast<float>(crossings / count);
			f.low = energy > 1e-12 ? static_cast<float>(std::min(1.0, lowEnergy / energy)) : 0.0f;
			features.push_back(f);
		}

		// Loudness relative to this clip: its 95th percentile of voiced frames is "fully open".
		std::vector<float> levels;
		for (const auto& f : features) {
			if (f.rms > 0.003f) {
				levels.push_back(f.rms);
			}
		}
		float reference = 0.1f;
		if (!levels.empty()) {
			std::ranges::sort(levels);
			reference = std::max(0.01f, levels[std::min(levels.size() - 1, levels.size() * 95 / 100)]);
		}

		track.frames.resize(features.size());
		Shape smooth{};
		float previousLevel = 0.0f;
		for (std::size_t n = 0; n < features.size(); ++n) {
			const auto& f = features[n];
			const float level = std::min(1.2f, f.rms / reference);
			const float open = Smoothstep(0.10f, 0.85f, level);
			const float hiss = Clamp01((f.zcr - 0.16f) / 0.16f) * Clamp01(1.0f - f.low * 1.2f);
			const float round = Clamp01((f.low - 0.75f) / 0.18f);
			const float bright = Clamp01((0.55f - f.low) / 0.25f) * (1.0f - hiss);
			const float neutral = Clamp01(1.0f - round - bright);

			Shape target{};
			target[kBigAah] = open * 0.55f * neutral * (1.0f - hiss * 0.7f);
			target[kAah] = open * 0.45f * (0.4f + 0.6f * neutral);
			target[kOh] = open * 0.60f * round;
			target[kOohQ] = open * 0.35f * round;
			target[kW] = open * 0.15f * round;
			target[kEh] = open * 0.50f * bright;
			target[kEee] = open * 0.35f * bright;
			target[kI] = open * 0.20f * bright;
			target[kDST] = Clamp01(level) * 0.50f * hiss;
			target[kChJSh] = Clamp01(level) * 0.30f * hiss;
			if (previousLevel < 0.08f && level > 0.25f) {
				// lips meet for 30 ms just before a sound starts after silence, long enough to be seen at 60 fps
				for (std::size_t back = 1; back <= 3 && back <= n; ++back) {
					track.frames[n - back][kBMP] = std::max(track.frames[n - back][kBMP], 0.55f * strength);
				}
			}
			previousLevel = level;

			for (int i = 0; i < kCount; ++i) {
				const float tau = target[i] > smooth[i] ? 0.025f : 0.060f;
				smooth[i] += (target[i] - smooth[i]) * (1.0f - std::exp(-track.frameSeconds / tau));
				const float shaped = Clamp01(smooth[i] * strength);
				track.frames[n][i] = std::max(track.frames[n][i], shaped);
			}
		}
		return track;
	}
}
