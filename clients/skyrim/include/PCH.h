#pragma once

#include "RE/Skyrim.h"
#include "SKSE/SKSE.h"

#include <Windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <imm.h>
#include <mmsystem.h>
#include <winhttp.h>
#include <wrl/client.h>
#include <xaudio2.h>

// <Windows.h> A/W macros shadow CommonLib member names; undo the ones that collide.
#undef GetObject
#undef GetClassName
#undef GetMessage
#undef PlaySound

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <deque>
#include <filesystem>
#include <format>
#include <functional>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>
#include <spdlog/sinks/basic_file_sink.h>

using namespace std::literals;
using json = nlohmann::json;
