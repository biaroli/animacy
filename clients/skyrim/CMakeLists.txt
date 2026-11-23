cmake_minimum_required(VERSION 3.21)
project(Animacy VERSION 0.2.0 LANGUAGES CXX)

find_package(spdlog CONFIG REQUIRED)
find_package(nlohmann_json CONFIG REQUIRED)
find_package(CommonLibSSE CONFIG REQUIRED)
find_package(imgui CONFIG REQUIRED)

add_commonlibsse_plugin(
    ${PROJECT_NAME}
    AUTHOR "Animacy"
    SOURCES
        src/main.cpp
        src/Config.cpp
        src/Http.cpp
        src/Game.cpp
        src/Conversation.cpp
        src/ConversationIO.cpp
        src/Events.cpp
        src/Actions.cpp
        src/Subtitles.cpp
        src/Forms.cpp
        src/LipSync.cpp
        src/Overlay.cpp
        src/Voice.cpp
        src/Wav.cpp
)
target_compile_features(${PROJECT_NAME} PRIVATE cxx_std_23)
target_compile_definitions(${PROJECT_NAME} PRIVATE _WIN32_WINNT=0x0A00 WINVER=0x0A00)
target_precompile_headers(${PROJECT_NAME} PRIVATE include/PCH.h)
target_include_directories(${PROJECT_NAME} PRIVATE include src)
target_link_libraries(${PROJECT_NAME} PRIVATE
    nlohmann_json::nlohmann_json imgui::imgui winhttp d3d11 dxgi imm32 xaudio2 ole32 delayimp)
target_link_options(${PROJECT_NAME} PRIVATE /DELAYLOAD:openvr_api.dll)

include(CTest)
if(BUILD_TESTING)
    add_executable(animacy_skyrim_tests tests/native_tests.cpp src/LipSync.cpp src/Wav.cpp)
    target_include_directories(animacy_skyrim_tests PRIVATE src)
    target_compile_features(animacy_skyrim_tests PRIVATE cxx_std_23)
    target_compile_options(animacy_skyrim_tests PRIVATE /UNDEBUG)
    add_test(NAME animacy_skyrim_tests COMMAND animacy_skyrim_tests)
endif()

# Optional: copy the DLL into an MO2 mod folder after each build (set ANIMACY_MOD_FOLDER).
if(DEFINED ENV{ANIMACY_MOD_FOLDER} AND IS_DIRECTORY "$ENV{ANIMACY_MOD_FOLDER}")
    add_custom_command(TARGET ${PROJECT_NAME} POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E make_directory "$ENV{ANIMACY_MOD_FOLDER}/SKSE/Plugins"
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different "$<TARGET_FILE:${PROJECT_NAME}>" "$ENV{ANIMACY_MOD_FOLDER}/SKSE/Plugins/"
        VERBATIM)
endif()
