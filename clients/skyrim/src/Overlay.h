#pragma once

// One optional line of text entry, opened explicitly by the player.
namespace overlay
{
	void OnDeviceReady();  // the game created its window and Direct3D device
	void OnFrame();        // once a frame, before the game presents it

	[[nodiscard]] bool Ready();
	[[nodiscard]] bool Typing();  // while true, game input is held back so typing does not move the character
	void               OpenInput();
	void               CloseInput();
	void               HandleGameKey(std::uint32_t key);

	// Called on the render thread when the player sends a line; hand the work to another thread.
	void SetSubmit(std::function<void(std::string)> submit);

}
