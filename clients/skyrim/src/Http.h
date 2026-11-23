#pragma once

#include <winhttp.h>

struct HttpResponse
{
	int         status = 0;  // 0 when the request never got an answer
	std::string body;
	std::string error;

	[[nodiscard]] bool Ok() const { return status >= 200 && status < 300 && error.empty(); }
};

// A small blocking HTTP client for the local Animacy server. One instance can be used from several threads.
class Http
{
public:
	Http(std::wstring host, std::uint16_t port);
	~Http();
	Http(const Http&) = delete;
	Http& operator=(const Http&) = delete;

	HttpResponse Get(const std::string& path, int timeoutMs);
	HttpResponse Post(const std::string& path, const json& body, int timeoutMs);
	HttpResponse Delete(const std::string& path, int timeoutMs);

private:
	HttpResponse Send(const wchar_t* method, const std::string& path, const std::string& body, int timeoutMs);

	HINTERNET session_ = nullptr;
	HINTERNET connection_ = nullptr;
};
