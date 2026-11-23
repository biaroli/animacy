#include "Http.h"

namespace
{
	std::wstring Widen(const std::string& text)
	{
		if (text.empty()) {
			return {};
		}
		const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
		std::wstring out(static_cast<std::size_t>(size), L'\0');
		MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size);
		return out;
	}

	struct Handle
	{
		HINTERNET value = nullptr;
		~Handle()
		{
			if (value) {
				WinHttpCloseHandle(value);
			}
		}
	};
}

Http::Http(std::wstring host, std::uint16_t port)
{
	session_ = WinHttpOpen(L"Animacy-Skyrim/0.2", WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_NO_PROXY_NAME,
		WINHTTP_NO_PROXY_BYPASS, 0);
	if (session_) {
		connection_ = WinHttpConnect(session_, host.c_str(), port, 0);
	}
}

Http::~Http()
{
	if (connection_) {
		WinHttpCloseHandle(connection_);
	}
	if (session_) {
		WinHttpCloseHandle(session_);
	}
}

HttpResponse Http::Get(const std::string& path, int timeoutMs)
{
	return Send(L"GET", path, {}, timeoutMs);
}

HttpResponse Http::Post(const std::string& path, const json& body, int timeoutMs)
{
	return Send(L"POST", path, body.dump(-1, ' ', false, json::error_handler_t::replace), timeoutMs);
}

HttpResponse Http::Delete(const std::string& path, int timeoutMs)
{
	return Send(L"DELETE", path, {}, timeoutMs);
}

HttpResponse Http::Send(const wchar_t* method, const std::string& path, const std::string& body, int timeoutMs)
{
	HttpResponse response;
	if (!connection_) {
		response.error = "no connection handle";
		return response;
	}
	Handle request{ WinHttpOpenRequest(connection_, method, Widen(path).c_str(), nullptr, WINHTTP_NO_REFERER,
		WINHTTP_DEFAULT_ACCEPT_TYPES, 0) };
	if (!request.value) {
		response.error = std::format("open request failed ({})", GetLastError());
		return response;
	}
	WinHttpSetTimeouts(request.value, timeoutMs, timeoutMs, timeoutMs, timeoutMs);
	DWORD disabled = WINHTTP_DISABLE_REDIRECTS;
	WinHttpSetOption(request.value, WINHTTP_OPTION_DISABLE_FEATURE, &disabled, sizeof(disabled));
	const wchar_t* headers = L"Content-Type: application/json\r\n";
	const BOOL     sent = WinHttpSendRequest(request.value, body.empty() ? WINHTTP_NO_ADDITIONAL_HEADERS : headers,
        body.empty() ? 0 : static_cast<DWORD>(-1L),
        body.empty() ? WINHTTP_NO_REQUEST_DATA : const_cast<char*>(body.data()),
        static_cast<DWORD>(body.size()), static_cast<DWORD>(body.size()), 0);
	if (!sent || !WinHttpReceiveResponse(request.value, nullptr)) {
		response.error = std::format("request failed ({})", GetLastError());
		return response;
	}
	DWORD status = 0;
	DWORD size = sizeof(status);
	WinHttpQueryHeaders(request.value, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
		&status, &size, WINHTTP_NO_HEADER_INDEX);
	response.status = static_cast<int>(status);
	for (;;) {
		DWORD available = 0;
		if (!WinHttpQueryDataAvailable(request.value, &available)) {
			response.error = std::format("read failed ({})", GetLastError());
			break;
		}
		if (available == 0) {
			break;
		}
		const std::size_t offset = response.body.size();
		if (available > 64u * 1024u * 1024u - offset) {
			response.error = "response too large";
			break;
		}
		response.body.resize(offset + available);
		DWORD read = 0;
		if (!WinHttpReadData(request.value, response.body.data() + offset, available, &read)) {
			response.body.resize(offset);
			response.error = std::format("read failed ({})", GetLastError());
			break;
		}
		response.body.resize(offset + read);
	}
	return response;
}
