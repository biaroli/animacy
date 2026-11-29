#include <F4SE/F4SE.h>
#include <Windows.h>

// CommonLib's game bindings resolve addresses during DLL initialization.
// Load them only after F4SE confirms the host version.
F4SE_EXPORT bool F4SEPlugin_Query(const F4SE::QueryInterface* api, F4SE::PluginInfo* info)
{
	if (!api || !info) return false;
	*info = { F4SE::PluginInfo::kVersion, "AnimacyFallout4", 1 };
	return !api->IsEditor() && api->RuntimeVersion() == F4SE::RUNTIME_1_10_163;
}

F4SE_PLUGIN_LOAD(const F4SE::LoadInterface* api)
{
	F4SE::PluginInfo info{};
	if (!F4SEPlugin_Query(api, &info)) return false;
	HMODULE self = nullptr;
	if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
		reinterpret_cast<LPCWSTR>(&F4SEPlugin_Query), &self)) return false;
	std::wstring path(32768, L'\0');
	const auto length = GetModuleFileNameW(self, path.data(), static_cast<DWORD>(path.size()));
	if (!length || length >= path.size()) return false;
	path.resize(length);
	const auto library = std::filesystem::path(path).parent_path() / L"Animacy/AnimacyFallout4Runtime.dll";
	auto runtime = LoadLibraryExW(library.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
	if (!runtime) return false;
	const auto start = reinterpret_cast<bool (*)(const F4SE::LoadInterface*)>(GetProcAddress(runtime, "AnimacyStart"));
	if (start && start(api)) return true;
	FreeLibrary(runtime);
	return false;
}
