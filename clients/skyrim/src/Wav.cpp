#include "Wav.h"

#include <algorithm>
#include <cstring>

namespace
{
	std::uint32_t U32(const char* p)
	{
		std::uint32_t v;
		std::memcpy(&v, p, 4);
		return v;
	}

	std::uint16_t U16(const char* p)
	{
		std::uint16_t v;
		std::memcpy(&v, p, 2);
		return v;
	}

	float Sample(const char* p, int bits, bool isFloat)
	{
		switch (bits) {
		case 8:
			return (static_cast<std::uint8_t>(*p) - 128) / 128.0f;
		case 16:
			return static_cast<std::int16_t>(U16(p)) / 32768.0f;
		case 24:
			{
				std::int32_t v = (static_cast<std::uint8_t>(p[0])) | (static_cast<std::uint8_t>(p[1]) << 8) |
				                 (static_cast<std::int8_t>(p[2]) << 16);
				return v / 8388608.0f;
			}
		case 32:
			if (isFloat) {
				float f;
				std::memcpy(&f, p, 4);
				return f;
			}
			return static_cast<std::int32_t>(U32(p)) / 2147483648.0f;
		default:
			return 0.0f;
		}
	}
}

namespace audio
{
	std::optional<Pcm> ParseWav(std::string_view bytes)
	{
		if (bytes.size() < 12 || bytes.substr(0, 4) != "RIFF" || bytes.substr(8, 4) != "WAVE") {
			return std::nullopt;
		}
		int         channels = 0, rate = 0, bits = 0;
		bool        isFloat = false, haveFormat = false;
		const char* data = nullptr;
		std::size_t dataSize = 0;
		std::size_t pos = 12;
		while (pos + 8 <= bytes.size()) {
			const auto        id = bytes.substr(pos, 4);
			const std::size_t size = U32(bytes.data() + pos + 4);
			const std::size_t body = pos + 8;
			const std::size_t available = bytes.size() - body;
			if (id == "fmt " && size >= 16 && available >= 16) {
				const char* f = bytes.data() + body;
				const auto  tag = U16(f);
				channels = U16(f + 2);
				rate = static_cast<int>(U32(f + 4));
				bits = U16(f + 14);
				isFloat = tag == 3;
				if (tag == 0xFFFE && size >= 40 && available >= 40) {
					isFloat = U16(f + 24) == 3;  // sub-format GUID starts with the format tag
				} else if (tag != 1 && tag != 3) {
					return std::nullopt;
				}
				haveFormat = true;
			} else if (id == "data") {
				data = bytes.data() + body;
				dataSize = std::min(size, available);  // streamed files may carry a placeholder size
			}
			pos = body + size + (size & 1);
		}
		if (!haveFormat || !data || channels <= 0 || rate <= 0 || (bits != 8 && bits != 16 && bits != 24 && bits != 32)) {
			return std::nullopt;
		}
		const std::size_t frameBytes = static_cast<std::size_t>(channels) * (bits / 8);
		const std::size_t frames = dataSize / frameBytes;
		Pcm               pcm;
		pcm.rate = rate;
		pcm.samples.resize(frames);
		for (std::size_t i = 0; i < frames; ++i) {
			float sum = 0.0f;
			for (int c = 0; c < channels; ++c) {
				sum += Sample(data + i * frameBytes + static_cast<std::size_t>(c) * (bits / 8), bits, isFloat);
			}
			pcm.samples[i] = sum / static_cast<float>(channels);
		}
		return pcm;
	}
}
