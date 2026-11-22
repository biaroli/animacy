cmake_minimum_required(VERSION 3.21)
project(Animacy VERSION 0.1.0 LANGUAGES CXX)

find_package(spdlog CONFIG REQUIRED)
find_package(nlohmann_json CONFIG REQUIRED)
find_package(CommonLibSSE CONFIG REQUIRED)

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
)
target_compile_features(${PROJECT_NAME} PRIVATE cxx_std_23)
target_precompile_headers(${PROJECT_NAME} PRIVATE include/PCH.h)
target_include_directories(${PROJECT_NAME} PRIVATE include src)
target_link_libraries(${PROJECT_NAME} PRIVATE nlohmann_json::nlohmann_json winhttp winmm)

# Optional: copy the DLL into an MO2 mod folder after each build (set ANIMACY_MOD_FOLDER).
if(DEFINED ENV{ANIMACY_MOD_FOLDER} AND IS_DIRECTORY "$ENV{ANIMACY_MOD_FOLDER}")
    add_custom_command(TARGET ${PROJECT_NAME} POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E make_directory "$ENV{ANIMACY_MOD_FOLDER}/SKSE/Plugins"
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different "$<TARGET_FILE:${PROJECT_NAME}>" "$ENV{ANIMACY_MOD_FOLDER}/SKSE/Plugins/"
        VERBATIM)
endif()
