#include "Overlay.h"

#include "Config.h"
#include "Game.h"

#include <imgui.h>
#include <imgui_impl_dx11.h>
#include <imgui_impl_win32.h>

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam);

namespace
{
	// Colors from the Animacy logo: ember amber on warm near-black.
	constexpr ImU32 kPanel = IM_COL32(16, 13, 11, 200);
	constexpr ImU32 kEdge = IM_COL32(232, 164, 74, 60);
	constexpr ImU32 kText = IM_COL32(237, 230, 218, 255);
	constexpr ImU32 kDim = IM_COL32(168, 159, 146, 255);

	std::atomic<bool> g_ready{ false };
	std::atomic<bool> g_typing{ false };
	std::atomic<bool> g_focusInput{ false };
	std::atomic<bool> g_clearInput{ false };
	std::atomic<bool> g_submitKey{ false };
	std::atomic<bool> g_cancelKey{ false };
	std::atomic<bool> g_imeComposing{ false };
	std::atomic<double> g_imeEndedAt{ -1.0 };
	std::atomic<double> g_openedAt{ 0.0 };
	std::atomic<double> g_closedAt{ -1.0 };
	HWND              g_window = nullptr;
	WNDPROC           g_gameProc = nullptr;
	bool              g_imeWasOff = false;
	std::recursive_mutex g_uiMutex;
	constexpr UINT kSyncIme = WM_APP + 0x425;
	bool g_gameTextInput = false;  // accessed on the game thread only
	ImFont*           g_font = nullptr;
	char              g_buffer[1024]{};

	std::mutex                        g_submitMutex;
	std::function<void(std::string)> g_submit;
	using Present = HRESULT(STDMETHODCALLTYPE*)(IDXGISwapChain*, UINT, UINT);
	Present              g_present = nullptr;
	IDXGISwapChain*       g_swapChain = nullptr;
	ID3D11Device*         g_device = nullptr;
	ID3D11DeviceContext*  g_context = nullptr;

	double Now()
	{
		static const auto first = std::chrono::steady_clock::now();
		return std::chrono::duration<double>(std::chrono::steady_clock::now() - first).count();
	}

	void SyncInput()
	{
		PostMessageW(g_window, kSyncIme, 0, 0);
		game::Later([] {
			const bool wanted = g_typing;
			if (const auto map = RE::ControlMap::GetSingleton(); map && wanted != g_gameTextInput) {
				map->AllowTextInput(wanted);
				g_gameTextInput = wanted;
			}
		});
	}

	void Draw(IDXGISwapChain* chain)
	{
		if (!g_ready || chain != g_swapChain || !g_typing) {
			return;
		}
		Microsoft::WRL::ComPtr<ID3D11Texture2D> buffer;
		Microsoft::WRL::ComPtr<ID3D11RenderTargetView> target;
		if (FAILED(chain->GetBuffer(0, IID_PPV_ARGS(buffer.GetAddressOf()))) ||
			FAILED(g_device->CreateRenderTargetView(buffer.Get(), nullptr, target.GetAddressOf()))) {
			return;
		}
		Microsoft::WRL::ComPtr<ID3D11RenderTargetView> previous;
		Microsoft::WRL::ComPtr<ID3D11DepthStencilView> depth;
		g_context->OMGetRenderTargets(1, previous.GetAddressOf(), depth.GetAddressOf());
		g_context->OMSetRenderTargets(1, target.GetAddressOf(), nullptr);
		try {
			overlay::OnFrame();
		} catch (const std::exception& error) {
			SKSE::log::error("Animacy overlay: {}", error.what());
			overlay::CloseInput();
			g_ready = false;
		}
		g_context->OMSetRenderTargets(1, previous.GetAddressOf(), depth.Get());
	}

	HRESULT STDMETHODCALLTYPE PresentFrame(IDXGISwapChain* chain, UINT interval, UINT flags)
	{
		if (!(flags & DXGI_PRESENT_TEST)) {
			Draw(chain);
		}
		return g_present(chain, interval, flags);
	}

	bool AttachPresent(IDXGISwapChain* chain)
	{
		// Present is slot 8 after IUnknown, IDXGIObject and IDXGIDeviceSubObject.
		auto* slot = (*reinterpret_cast<void***>(chain)) + 8;
		void* previous = *slot;
		DWORD protection{};
		if (!previous || !VirtualProtect(slot, sizeof(*slot), PAGE_READWRITE, &protection)) {
			return false;
		}
		g_present = reinterpret_cast<Present>(previous);
		const bool attached = InterlockedCompareExchangePointer(slot,
			reinterpret_cast<void*>(&PresentFrame), previous) == previous;
		DWORD ignored{};
		VirtualProtect(slot, sizeof(*slot), protection, &ignored);
		return attached;
	}

	bool KeyboardMessage(UINT msg)
	{
		return (msg >= WM_KEYFIRST && msg <= WM_KEYLAST) || msg == WM_SYSKEYDOWN || msg == WM_SYSKEYUP;
	}

	LRESULT CALLBACK WindowProc(HWND window, UINT msg, WPARAM wParam, LPARAM lParam)
	{
		if (msg == kSyncIme) {
			if (g_typing) {
				const HIMC context = ImmGetContext(window);
				if (context) {
					ImmReleaseContext(window, context);
				} else {
					g_imeWasOff = ImmAssociateContextEx(window, nullptr, IACE_DEFAULT) != 0;
				}
			} else if (std::exchange(g_imeWasOff, false)) {
				ImmAssociateContextEx(window, nullptr, 0);
			}
			return 0;
		}
		if (g_ready) {
			if (msg == WM_KILLFOCUS || (msg == WM_ACTIVATE && LOWORD(wParam) == WA_INACTIVE)) {
				overlay::CloseInput();
			}
			if (g_typing) {
				if (msg == WM_IME_STARTCOMPOSITION) {
					g_imeComposing = true;
				} else if (msg == WM_IME_ENDCOMPOSITION) {
					g_imeEndedAt = Now();
					g_imeComposing = false;
				}
				std::lock_guard lock(g_uiMutex);
				ImGui_ImplWin32_WndProcHandler(window, msg, wParam, lParam);
				if (KeyboardMessage(msg)) {
					return 0;  // typed keys are ours; the input method messages still reach the game's handler
				}
			}
		}
		return g_gameProc ? CallWindowProcW(g_gameProc, window, msg, wParam, lParam)
		                  : DefWindowProcW(window, msg, wParam, lParam);
	}
}

namespace
{
	std::string Narrow(const std::wstring& text)
	{
		if (text.empty()) {
			return {};
		}
		const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
		std::string out(static_cast<std::size_t>(size), '\0');
		WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size, nullptr, nullptr);
		return out;
	}

	ImFont* LoadFont(ImGuiIO& io)
	{
		std::vector<std::wstring> paths;
		if (!Config::Get().fontPath.empty()) {
			paths.push_back(Config::Get().fontPath);
		}
		wchar_t fonts[MAX_PATH]{};
		GetWindowsDirectoryW(fonts, MAX_PATH);
		const std::wstring folder = std::wstring(fonts) + L"\\Fonts\\";
		for (const auto* name : { L"msyh.ttc", L"msyhbd.ttc", L"simhei.ttf", L"simsun.ttc", L"segoeui.ttf", L"arial.ttf" }) {
			paths.push_back(folder + name);
		}
		for (const auto& path : paths) {
			if (GetFileAttributesW(path.c_str()) == INVALID_FILE_ATTRIBUTES) {
				continue;
			}
			ImFontConfig config;
			config.OversampleH = 2;
			if (const auto font = io.Fonts->AddFontFromFileTTF(Narrow(path).c_str(), 20.0f, &config)) {
				SKSE::log::info("overlay font: {}", Narrow(path));
				return font;
			}
		}
		SKSE::log::warn("no system font found; the overlay uses ImGui's built-in font, which has no Chinese");
		return io.Fonts->AddFontDefault();
	}

	void Style()
	{
		auto& style = ImGui::GetStyle();
		style.WindowRounding = 4.0f;
		style.FrameRounding = 3.0f;
		style.WindowBorderSize = 1.0f;
		style.FrameBorderSize = 0.0f;
		style.WindowPadding = ImVec2(5.0f, 5.0f);
		style.FramePadding = ImVec2(10.0f, 7.0f);
		style.ItemSpacing = ImVec2(8.0f, 6.0f);
		auto* colors = style.Colors;
		colors[ImGuiCol_WindowBg] = ImColor(kPanel);
		colors[ImGuiCol_Border] = ImColor(kEdge);
		colors[ImGuiCol_Text] = ImColor(kText);
		colors[ImGuiCol_TextDisabled] = ImColor(kDim);
		colors[ImGuiCol_FrameBg] = ImColor(IM_COL32(255, 255, 255, 18));
		colors[ImGuiCol_FrameBgActive] = ImColor(IM_COL32(255, 255, 255, 26));
		colors[ImGuiCol_TextSelectedBg] = ImColor(IM_COL32(232, 164, 74, 90));
		colors[ImGuiCol_NavCursor] = ImColor(IM_COL32(0, 0, 0, 0));
	}
}

namespace overlay
{
	bool Ready()
	{
		return g_ready;
	}

	bool Typing()
	{
		return g_typing;
	}

	void SetSubmit(std::function<void(std::string)> submit)
	{
		std::lock_guard lock(g_submitMutex);
		g_submit = std::move(submit);
	}

	void OpenInput()
	{
		const double now = Now();
		if (!g_ready || now - g_closedAt.load() < 0.16 || g_typing.exchange(true)) {
			return;
		}
		g_clearInput = true;
		g_focusInput = true;
		g_submitKey = false;
		g_cancelKey = false;
		g_openedAt = now;
		SyncInput();
	}

	void CloseInput()
	{
		if (!g_typing.exchange(false)) {
			return;
		}
		g_imeComposing = false;
		g_closedAt = Now();
		SyncInput();
	}

	void HandleGameKey(std::uint32_t key)
	{
		// DirectInput can see Enter without a corresponding Windows key message in the game window.
		if (g_imeComposing || Now() - g_imeEndedAt.load() < 0.12) {
			return;
		}
		if (key == 0x1C || key == 0x9C) {
			g_submitKey = true;
		} else if (key == 0x01) {
			g_cancelKey = true;
		}
	}

	void OnDeviceReady()
	{
		if (g_ready || !Config::Get().textInput || !Config::Get().chatKey || REL::Module::IsVR()) {
			return;
		}
		const auto data = RE::BSGraphics::Renderer::GetRendererDataSingleton();
		if (!data || !data->forwarder || !data->context || !data->renderWindows[0].swapChain) {
			SKSE::log::warn("overlay: the game's Direct3D device is not available");
			return;
		}
		const auto swapChain = reinterpret_cast<IDXGISwapChain*>(data->renderWindows[0].swapChain);
		DXGI_SWAP_CHAIN_DESC desc{};
		if (FAILED(swapChain->GetDesc(&desc)) || !desc.OutputWindow) {
			SKSE::log::warn("overlay: no game window");
			return;
		}
		g_window = desc.OutputWindow;
		g_swapChain = swapChain;
		g_device = reinterpret_cast<ID3D11Device*>(data->forwarder);
		g_context = reinterpret_cast<ID3D11DeviceContext*>(data->context);
		ImGui::CreateContext();
		auto& io = ImGui::GetIO();
		io.IniFilename = nullptr;
		io.LogFilename = nullptr;
		io.ConfigFlags |= ImGuiConfigFlags_NoMouseCursorChange | ImGuiConfigFlags_NoMouse;
		g_font = LoadFont(io);
		Style();
		if (!ImGui_ImplWin32_Init(g_window) || !ImGui_ImplDX11_Init(g_device, g_context)) {
			SKSE::log::error("overlay: ImGui did not start");
			return;
		}
		g_gameProc = reinterpret_cast<WNDPROC>(SetWindowLongPtrW(g_window, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(WindowProc)));
		if (!g_gameProc) {
			SKSE::log::warn("overlay: could not attach to the game window");
			return;
		}
		if (!AttachPresent(swapChain)) {
			SetWindowLongPtrW(g_window, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(g_gameProc));
			SKSE::log::warn("overlay: could not attach to the game's swap chain");
			return;
		}
		g_ready = true;
		SKSE::log::info("overlay ready ({}x{})", desc.BufferDesc.Width, desc.BufferDesc.Height);
	}
}

namespace
{
	void Input()
	{
		const auto& config = Config::Get();
		ImGui::SetNextItemWidth(-1.0f);
		if (g_focusInput.exchange(false)) {
			ImGui::SetKeyboardFocusHere();
		}
		const bool entered = ImGui::InputTextWithHint("##say", config.Text("说点什么…", "Say something..."), g_buffer,
			sizeof(g_buffer), ImGuiInputTextFlags_EnterReturnsTrue);
		const bool sent = g_submitKey.exchange(false) || entered;
		const bool cancelled = g_cancelKey.exchange(false) || ImGui::IsKeyPressed(ImGuiKey_Escape, false);
		const double now = Now();
		if (g_imeComposing || now - g_imeEndedAt.load() < 0.12) {
			return;
		}
		if (cancelled) {
			overlay::CloseInput();
			return;
		}
		if (!sent) {
			return;
		}
		if (now - g_openedAt.load() < 0.25) {
			g_focusInput = true;
			return;
		}
		const std::string text = g_buffer;
		g_buffer[0] = '\0';
		overlay::CloseInput();
		const auto begin = text.find_first_not_of(" \t");
		if (begin != std::string::npos) {
			std::function<void(std::string)> submit;
			{
				std::lock_guard lock(g_submitMutex);
				submit = g_submit;
			}
			if (submit) {
				submit(text.substr(begin));
			}
		}
	}
}

namespace overlay
{
	void OnFrame()
	{
		std::lock_guard lock(g_uiMutex);
		if (!g_ready || !g_typing) {
			return;
		}
		if (g_clearInput.exchange(false)) {
			g_buffer[0] = '\0';
		}
		ImGui_ImplDX11_NewFrame();
		ImGui_ImplWin32_NewFrame();
		ImGui::NewFrame();
		const auto& io = ImGui::GetIO();
		const auto scale = std::max(0.6f, io.DisplaySize.y / 1080.0f) * Config::Get().overlayScale;
		const float width = std::min(io.DisplaySize.x * 0.82f, 630.0f * scale);
		ImGui::SetNextWindowPos(ImVec2(io.DisplaySize.x * 0.5f, io.DisplaySize.y * 0.72f),
			ImGuiCond_Always, ImVec2(0.5f, 1.0f));
		ImGui::SetNextWindowSize(ImVec2(width, 0.0f), ImGuiCond_Always);
		constexpr auto flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoSavedSettings |
			ImGuiWindowFlags_NoFocusOnAppearing | ImGuiWindowFlags_AlwaysAutoResize;
		ImGui::PushFont(g_font, std::max(14.0f, 20.0f * scale));
		if (ImGui::Begin("##animacy-input", nullptr, flags)) {
			Input();
		}
		ImGui::End();
		ImGui::PopFont();
		ImGui::Render();
		ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
	}
}
