#pragma once

namespace subtitles
{
	using Token = std::uint64_t;

	Token NextToken();
	// Called on the game thread. False while a game subtitle owns the screen.
	bool Show(Token token, RE::FormID speaker, const std::string& text);
	void Clear(Token token);
}
