#pragma once

#include "RE/Skyrim.h"
#include "SKSE/SKSE.h"

#include <Windows.h>
#include <mmsystem.h>
#include <winhttp.h>

// <Windows.h> A/W macros shadow CommonLib member names; undo the ones that collide.
#undef GetObject
#undef GetClassName
#undef GetMessage
#undef PlaySound

#include <atomic>
#include <chrono>
#include <format>
#include <functional>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>
#include <spdlog/sinks/basic_file_sink.h>

using namespace std::literals;
using json = nlohmann::json;
