#pragma once

#include <array>
#include <vector>

// Pure code (no game headers): mouth shapes from a voice clip, also built into the native test program.
//
// TTS gives no phoneme timing, so the shapes come from the sound itself, 100 times a second: loudness opens the
// jaw, the share of low frequencies rounds the lips (o, u), a bright spectrum spreads them (e, i), fast zero
// crossings mean hissing consonants (s, sh), and a sound starting after silence closes the lips first (b, m, p).
namespace lips
{
	// Skyrim's facegen phoneme slots, in the game's order.
	enum Phoneme : int
	{
		kAah = 0,
		kBigAah,
		kBMP,
		kChJSh,
		kDST,
		kEee,
		kEh,
		kFV,
		kI,
		kK,
		kN,
		kOh,
		kOohQ,
		kR,
		kTh,
		kW,
		kCount
	};

	using Shape = std::array<float, kCount>;

	struct Track
	{
		float              frameSeconds = 0.01f;
		std::vector<Shape> frames;

		// The mouth shape `seconds` into the clip, interpolated between frames; closed past the end.
		[[nodiscard]] Shape At(double seconds) const;
		[[nodiscard]] float Openness(double seconds) const;  // jaw opening 0..1, for tests and the overlay
	};

	// `strength` scales every shape (0.8 looks natural on most faces; 1.0 is wide open on loud vowels).
	Track Analyze(const std::vector<float>& mono, int rate, float strength = 0.8f);
}
