# 片炉 PianForge Windows 安装与许可说明

## 普通用户安装

双击 PianForge-Setup-v0.3.0.exe。支持 Windows 10/11 x64（需 Microsoft .NET Framework 4.6.2 或更新版本；Windows 10/11 常见系统版本已包含）。安装向导自动选推荐磁盘、可浏览选择其他空目录。请准备至少 10 GB 可用空间和网络；实际占用随缓存和视频数量增长。首次安装需要下载 Python（仅缺失兼容版本时）、本地推理和视频工具、AI 模型。离线情况下可以保留已下载的完整文件，联网后点“重试完整安装”。只有完整模型检查通过才显示完整就绪；若核心检查通过，可先启动核心功能。没有核心依赖则不能启动。安装日志在安装目录 logs\setup.log。

已存在兼容 Python 3.13 x64 时仅用它创建隔离虚拟环境，不修改用户原 Python 的包或 PATH；无兼容版本才通过官网固定版本（3.13.12 x64，SHA-256 校验）安装用户级 Python。Windows 已有 WebView2 Runtime 时直接使用；缺失时安装微软官方签名 Evergreen 运行时。应用不打开外部浏览器，使用独立桌面窗口，内部本地服务仅回环地址。安装通过后桌面和开始菜单启动，必要时直接打开安装目录 app\PianForge.exe。应用关闭后应停止自身服务。不要求普通用户手工执行命令。

## 文件与卸载

应用文件 app；视频项目数据 data；模型 models；媒体工具 tools；私有 Python 环境 runtime；缓存 cache；日志 logs。所有工作内容和下载缓存集中到安装目录。不导入源项目中的已有视频、模板缓存、成片、环境变量、私有模型或密钥。升级重试保留上一 app 版本为 app.previous-*。Windows 设置的“应用”中卸载片炉，按安装文件清单删除未修改程序文件、移除本次快捷方式/注册项；用户数据、成片、模型、缓存、Python 环境、用户修改、旧版本、卸载器及标记均默认保留。要彻底释放空间，应先自行备份确认再清理保留文件；软件不会自动删除用户内容。

## 第三方组件

软件安装时从官方 PyPI、Python.org、指定模型发布仓库、FFmpeg Windows 构建来源和 Microsoft 下载所需组件。安装包不直接分发开发者已下载的模型或用户视频。第三方组件遵守各自的开源/模型许可；用户应根据用途查阅发布方条款。模型说明见 app\models\README.md。BackgroundMattingV2-HD ONNX 单独权重许可未注明，不作为本安装包内嵌再分发内容。需公开发行或商用时，在发行版本中核查各依赖与模型许可。Edge TTS 的网络在线配音仍须网络并遵守适用服务条款，其他已准备本地功能不依赖云端生成。未购买或调用任何付费 API。

- Python 3.13: https://www.python.org/downloads/release/python-31312/ （Python Software Foundation License；官方安装包附条款）。
- Windows Python安装参数和环境说明：https://docs.python.org/3.13/using/windows.html
- WebView2 SDK的许可证与NOTICE附在本目录（WebView2-LICENSE.txt、WebView2-NOTICE.txt），运行时分发：https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution
- FFmpeg许可：https://ffmpeg.org/legal.html （build具体组件许可由发布方标注，不随片炉本安装包再分发）。
- BiRefNet / BackgroundMattingV2-HD来源、SHA与上游许可参见 app\models\README.md。其他Python依赖的实际元数据和许可证随pip安装包提供。

开发测试说明：--verify-payload 检验内置ZIP白名单；--test-install --target PATH --reuse-tested-python PATH --test-models-source PATH --no-launch 是本机开发验收模式，仅以明确指定的已有Python及两项已校验权重验证核心可启动条件，不安装或修改用户原Python、不建快捷方式/注册项，不能等同于空白新机全联网安装验收。
