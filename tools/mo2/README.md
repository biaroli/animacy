# 在 MO2 里用 Animacy

在 MO2 中启用原有的 Mantella 游戏模组。在 Animacy 源码目录运行下方命令，改成自己的模组路径。`-Python` 可以指定你安装 Animacy 时使用的 `python.exe`。

```powershell
& .\tools\mo2\Install-AnimacyBridge.ps1 `
    -MantellaModDirectory "D:\MO2\mods\Mantella" `
    -ModDirectory "D:\MO2\mods\Animacy Bridge"
```

在 MO2 刷新模组列表，勾选 **Animacy Bridge**，给它比 Mantella 更高的左栏优先级。它会接管游戏启动服务时使用的入口和两组对话音频文件。

退出原先占用 4999 的 Mantella 桌面服务。启动 Animacy 后，打开[设置页](http://127.0.0.1:4999/ui/)，在「游戏与画面」选择实际游戏版本，把「模组语音文件夹」填成脚本输出的 `Animacy voice folder`。保存后重启服务，再从 MO2 用 SKSE 进游戏。游戏端和启动桥默认用 4999。如果改过 MCM 里的 HTTP 端口，给脚本传入相同的 `-Port`。

在「语音」把输入方式设为 `ptt` 并选好按键。游戏端使用麦克风输入时，按住该键说话，松开提交。用游戏内的文字输入功能时，仍然可以打字。

要切回 Mantella，退出 Animacy 并在 MO2 取消勾选 **Animacy Bridge**。

## MO2 setup

Keep the Mantella game mod enabled. Run the script above from the Animacy checkout and use your own mod paths. Pass `-Python` if you installed Animacy into a Python environment outside `PATH`.

Refresh MO2 and enable **Animacy Bridge** at a higher left-pane priority than Mantella. Exit the old Mantella desktop service to free port 4999. Start Animacy, open its settings, select your game version and set **Mod voice folder** to `Animacy voice folder` from the installer output. Restart the server, then run SKSE through MO2. If you changed the port in the in-game MCM, pass that port to the installer with `-Port`.

Choose `ptt` and a key under **Voice** to hold the key when talking and release it to send. To switch back, exit Animacy and disable **Animacy Bridge** in MO2.
