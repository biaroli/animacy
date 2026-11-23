#pragma once

// NPC actions the server asks for ("follow_player", "teleport_to", ...), carried out with the game's own systems:
// following goes through the follower quest (so follower frameworks that replace it keep working), waiting
// through the WaitingForPlayer value every follower package reads, fights through the combat system.
namespace actions
{
	// The names this client carries out. Sent with every new session so the server offers only these.
	const std::vector<std::string>& Supported();

	struct Context
	{
		std::vector<RE::FormID>          participants;
		std::function<void(RE::Actor*)> invite;  // add someone to the conversation
	};

	// Main thread. Returns what happened in the player's language, for the overlay; empty when nothing did.
	std::string Run(const json& action, const Context& context);
}
