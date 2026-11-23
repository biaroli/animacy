#pragma once

#include <algorithm>
#include <cmath>

// Pure code (no game headers): where a voice sits between the two ears, also built into the native test program.
// Coordinates are the game's: x east, y north, z up, 70 units to a meter.
namespace spatial
{
	struct Vec3
	{
		float x = 0.0f, y = 0.0f, z = 0.0f;
	};

	struct Gains
	{
		float left = 1.0f;
		float right = 1.0f;
	};

	struct Falloff
	{
		float fullMeters = 2.5f;   // full volume up to here
		float rolloff = 0.45f;     // how fast it fades past that
		float floor = 0.12f;       // never quieter than this, so someone across the room is still heard
		float width = 0.8f;        // 1 pans a voice fully into one ear; less keeps some in both
	};

	inline float Dot(const Vec3& a, const Vec3& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }

	// `forward` is the way the listener faces (camera direction); only its horizontal part is used.
	inline Gains Pan(const Vec3& listener, const Vec3& forward, const Vec3& emitter, const Falloff& f = {})
	{
		constexpr float kUnitsPerMeter = 70.0f;
		constexpr float kQuarterPi = 0.78539816f;
		Vec3        ahead{ forward.x, forward.y, 0.0f };
		const float aheadLength = std::sqrt(Dot(ahead, ahead));
		if (aheadLength < 1e-4f) {
			ahead = { 0.0f, 1.0f, 0.0f };
		} else {
			ahead = { ahead.x / aheadLength, ahead.y / aheadLength, 0.0f };
		}
		const Vec3  right{ ahead.y, -ahead.x, 0.0f };  // ahead x up
		const Vec3  d{ emitter.x - listener.x, emitter.y - listener.y, emitter.z - listener.z };
		const float meters = std::sqrt(Dot(d, d)) / kUnitsPerMeter;
		const float flat = std::sqrt(d.x * d.x + d.y * d.y);

		float side = 0.0f, front = 1.0f;
		if (flat > 0.3f * kUnitsPerMeter) {
			side = Dot(d, right) / flat;
			front = Dot(d, ahead) / flat;
		}
		const float pan = std::clamp(side * f.width, -1.0f, 1.0f);
		const float angle = (pan + 1.0f) * kQuarterPi;
		float       level = 1.0f;
		if (meters > f.fullMeters) {
			level = f.fullMeters / (f.fullMeters + f.rolloff * (meters - f.fullMeters));
		}
		if (front < 0.0f) {
			level *= 1.0f + 0.2f * front;  // a little quieter from behind
		}
		level = std::max(level, f.floor);
		const float boost = 1.41421356f * level;
		return { std::min(1.25f, std::cos(angle) * boost), std::min(1.25f, std::sin(angle) * boost) };
	}
}
