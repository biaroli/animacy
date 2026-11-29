#include <F4SE/F4SE.h>

F4SE_EXPORT constinit F4SE::PluginVersionData F4SEPlugin_Version = [] {
	F4SE::PluginVersionData version{};
	version.PluginName("AnimacyFallout4");
	version.PluginVersion({ 0, 1, 0, 0 });
	version.CompatibleVersions({ F4SE::RUNTIME_1_10_163 });
	return version;
}();
