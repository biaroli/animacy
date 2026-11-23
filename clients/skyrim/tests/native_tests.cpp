// Checks for the parts of the game client that do not need the game: WAV reading, mouth shapes, voice panning.
// Built as animacy_native_tests; exits non-zero on the first failure.
#include "LipSync.h"
#include "Spatial.h"
#include "Wav.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace
{
	int g_failures = 0;

	void Check(bool ok, const char* what)
	{
		std::printf("%s %s\n", ok ? "ok  " : "FAIL", what);
		if (!ok) {
			++g_failures;
		}
	}
}

namespace
{
	void Put32(std::string& s, unsigned v)
	{
		for (int i = 0; i < 4; ++i) {
			s.push_back(static_cast<char>((v >> (8 * i)) & 0xFF));
		}
	}

	void Put16(std::string& s, unsigned v)
	{
		s.push_back(static_cast<char>(v & 0xFF));
		s.push_back(static_cast<char>((v >> 8) & 0xFF));
	}

	// A 16-bit PCM WAV with `channels` channels holding `mono` on every channel.
	std::string MakeWav(const std::vector<float>& mono, int rate, int channels)
	{
		std::string data;
		for (float v : mono) {
			for (int c = 0; c < channels; ++c) {
				Put16(data, static_cast<unsigned>(static_cast<short>(v * 32767.0f)) & 0xFFFF);
			}
		}
		std::string out = "RIFF";
		Put32(out, static_cast<unsigned>(36 + data.size()));
		out += "WAVEfmt ";
		Put32(out, 16);
		Put16(out, 1);
		Put16(out, static_cast<unsigned>(channels));
		Put32(out, static_cast<unsigned>(rate));
		Put32(out, static_cast<unsigned>(rate * channels * 2));
		Put16(out, static_cast<unsigned>(channels * 2));
		Put16(out, 16);
		out += "LIST";
		Put32(out, 4);
		out += "INFO";
		out += "data";
		Put32(out, static_cast<unsigned>(data.size()));
		return out + data;
	}

	std::vector<float> Tone(float hz, float seconds, int rate, float amplitude)
	{
		std::vector<float> out(static_cast<std::size_t>(seconds * rate));
		for (std::size_t i = 0; i < out.size(); ++i) {
			out[i] = amplitude * std::sin(6.2831853f * hz * static_cast<float>(i) / rate);
		}
		return out;
	}
}

void TestWav()
{
	const auto tone = Tone(220.0f, 0.5f, 24000, 0.5f);
	const auto stereo = audio::ParseWav(MakeWav(tone, 24000, 2));
	Check(stereo.has_value(), "a stereo 16-bit WAV with an extra chunk is read");
	Check(stereo && stereo->rate == 24000 && stereo->samples.size() == tone.size(), "rate and length survive");
	Check(stereo && std::fabs(stereo->samples[100] - tone[100]) < 0.001f, "channels mix down to the same mono signal");
	Check(!audio::ParseWav("not a wav file at all").has_value(), "garbage is rejected");
	Check(!audio::ParseWav(MakeWav({}, 24000, 1)).has_value() || audio::ParseWav(MakeWav({}, 24000, 1))->samples.empty(),
		"an empty clip has no samples");
}

void TestLips()
{
	const int          rate = 24000;
	std::vector<float> clip(rate / 2, 0.0f);  // 0.5 s silence
	const auto         vowel = Tone(180.0f, 0.5f, rate, 0.6f);
	clip.insert(clip.end(), vowel.begin(), vowel.end());
	clip.insert(clip.end(), rate / 2, 0.0f);
	const auto track = lips::Analyze(clip, rate);
	Check(track.frames.size() >= 140 && track.frames.size() <= 160, "100 frames a second");
	Check(track.Openness(0.25) < 0.02f, "the mouth stays shut in silence");
	Check(track.Openness(0.75) > 0.3f, "the jaw opens on a loud vowel");
	Check(track.Openness(1.4) < 0.05f, "the mouth closes again after the voice stops");
	const auto low = track.At(0.75);
	Check(low[lips::kOh] > low[lips::kEee], "a low voice rounds the lips more than it spreads them");
	Check(track.At(0.465)[lips::kBMP] > 0.2f, "lips meet just before the sound starts");
	Check(track.Openness(5.0) == 0.0f, "past the end the mouth is closed");

	std::vector<float> hiss(rate / 2);
	unsigned           seed = 7;
	for (auto& v : hiss) {
		seed = seed * 1103515245u + 12345u;
		v = (static_cast<float>((seed >> 16) & 0x7FFF) / 16384.0f - 1.0f) * 0.4f;
	}
	const auto noisy = lips::Analyze(hiss, rate).At(0.25);
	Check(noisy[lips::kDST] > noisy[lips::kOh], "noise reads as a hissing consonant, not a rounded vowel");
}

void TestPan()
{
	using spatial::Pan;
	const spatial::Vec3 me{ 0, 0, 0 }, north{ 0, 1, 0 };
	const auto          ahead = Pan(me, north, { 0, 140, 0 });
	Check(std::fabs(ahead.left - ahead.right) < 0.01f, "a voice straight ahead is centred");
	const auto east = Pan(me, north, { 140, 0, 0 });
	Check(east.right > east.left * 3.0f, "facing north, someone to the east is heard on the right");
	const auto turned = Pan(me, { 1, 0, 0 }, { 140, 0, 0 });
	Check(std::fabs(turned.left - turned.right) < 0.01f, "turning to face them centres the voice");
	const auto near = Pan(me, north, { 0, 70, 0 });
	const auto far = Pan(me, north, { 0, 70 * 20, 0 });
	Check(far.left < near.left * 0.5f && far.left > 0.1f, "farther is quieter but still audible");
	const auto onTop = Pan(me, north, { 5, 5, 0 });
	Check(std::fabs(onTop.left - onTop.right) < 0.01f, "someone standing on you is centred");
}

int main()
{
	TestWav();
	TestLips();
	TestPan();

	std::printf("%d failure(s)\n", g_failures);
	return g_failures == 0 ? 0 : 1;
}
