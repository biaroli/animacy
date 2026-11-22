@echo off
rem Build Animacy.dll. Needs Visual Studio 2022 Build Tools (C++), CMake, Ninja and vcpkg.
rem Set VCPKG_ROOT to your vcpkg folder and VS_BUILD_TOOLS to the Build Tools folder if they differ from below.
setlocal
if "%VS_BUILD_TOOLS%"=="" set "VS_BUILD_TOOLS=C:\BuildTools"
if "%VCPKG_ROOT%"=="" set "VCPKG_ROOT=%~dp0..\..\.build\vcpkg"
call "%VS_BUILD_TOOLS%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cd /d "%~dp0"
cmake --preset release || exit /b 1
cmake --build --preset release || exit /b 1
echo Built: %~dp0build\release\Animacy.dll
