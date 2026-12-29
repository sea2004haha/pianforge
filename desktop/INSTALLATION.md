# 片炉 PianForge Windows 安装与许可说明

## 普通用户安装

双击 PianForge-Setup-v0.3.1-final.exe。支持 Windows 10/11 x64（需 Microsoft .NET Framework 4.6.2 或更新版本；Windows 10/11 常见系统版本已包含）。安装向导自动选推荐磁盘、可浏览选择其他空目录。初始准备仅检查 512 MB 空间；自动查找本机兼容 Python 及依赖、已有本地模型与缓存，校验可用的资源直接复用（不重复下载或复制），随后按实际缺失量和安全预留判断可用空间。全新电脑可能需要联网下载数 GB；实际占用随缓存和视频数量增长。若安装包与旧工程不在一起且自动未找到资源，可在“已有工程（可选）”选择旧工程根目录。离线情况下可以保留已下载的完整文件，联网后点“重试完整安装”。只有完整模型检查通过才显示完整就绪；若基础检查成功但扩展组件仍缺失，安装进度显示 100%（基础安装完成），可立即点击“启动片炉”，旁边明确展示未通过的具体组件和下一步。点击“修复缺失/失败组件”只重新核验并修复未就绪部分，已通过的模型不会重下。基础组件未就绪则不能启动，界面直接显示原因与建议。可点击“复制日志”或“打开日志”查看本次详细信息，日志文件为安装目录 logs\setup.log；每次核验使用独立状态报告，不沿用旧失败项。

### 旧版安装卡在扩展功能（尤其 OCR）时

1. 先关闭旧版片炉及旧安装窗口。无需卸载、不需要清空模型或重新下载安装全部组件。
2. 运行最新版安装包，安装位置选择原先的片炉安装目录（有片炉自己的安装标记），点击安装或“修复缺失/失败组件”。安装器会识别之前已装好的组件并保留项目、数据、模型、缓存和旧程序回退副本，只补缺失或复检失败的项目。不要选择无关的非空文件夹。
3. 官方 Apache-2.0 PP-OCRv5 mobile 检测、识别备用模型独立随包提供，校验有效现有模型优先复用；缺哪组才离线释放对应三文件至片炉私有目录 models\ocr-bundled，不会重复释放已有效的一组。若底层 Paddle 推理在中文模型路径上存在兼容限制，程序只对这组已固定 SHA 的公开 OCR 文件做安全、应用专用的 ASCII 路径兼容处理；项目视频、其他模型和用户文件不移动、不建立盘符映射。原路径可正常加载时不额外复制。
4. 如果基础组件已完成，进度显示 100% 并可立即启动；扩展功能仍待修时明确展示具体组件与下一步。若仍不通过，点击“复制日志”或“打开日志”保留本次错误信息，便于针对性处理。
已存在兼容 Python 3.13 x64 时创建可只读复用原 Python 已装兼容依赖的独立虚拟环境，缺失或不兼容依赖仅装入片炉自己的虚拟环境，不修改原 Python 的包或 PATH；无兼容版本才通过官网固定版本（3.13.12 x64，SHA-256 校验）安装用户级 Python。Windows 已有 WebView2 Runtime 时直接使用；缺失时安装微软官方签名 Evergreen 运行时。应用不打开外部浏览器，使用独立桌面窗口，内部本地服务仅回环地址。安装通过后桌面和开始菜单启动，必要时直接打开安装目录 app\PianForge.exe。应用关闭后应停止自身服务。不要求普通用户手工执行命令。

## 文件与卸载

应用文件 app；视频项目数据 data；模型 models；媒体工具 tools；私有 Python 环境 runtime；缓存 cache；日志 logs。所有工作内容和下载缓存集中到安装目录。不导入源项目中的已有视频、模板缓存、成片、环境变量、私有模型或密钥。升级或重试保留上一 app 版本为 app.previous-*；在已有片炉安装目录上升级会继续使用原项目、模型和缓存，而不是重新下载完整环境。v0.3.0 旧安装包与本次新版文件名不同，请保留以便需要时回退。Windows 设置的“应用”中卸载片炉，按安装文件清单删除未修改程序文件、移除本次快捷方式/注册项；用户数据、成片、模型、缓存、Python 环境、用户修改、旧版本、卸载器及标记均默认保留。要彻底释放空间，应先自行备份确认再清理保留文件；软件不会自动删除用户内容。

## 第三方组件

软件安装时从官方 PyPI、Python.org、指定模型发布仓库、FFmpeg Windows 构建来源和 Microsoft 下载所需组件。安装包不直接分发开发者私有模型、用户视频或其他权重。例外：附官方 Apache-2.0 PP-OCRv5 mobile 检测/识别备用资源（两组各三文件，独立嵌入，不随主程序释放）；仅在对应OCR模型确实缺失或无法校验且无可用现有替代时，离线释放该组至安装目录 models\ocr-bundled，原有效模型不重复复制。随包附官方许可证及署名说明。源码维护者：从干净仓库构建时，先安装 Python 3.13 x64 并准备官方 WebView2 SDK 1.0.4314.35（见发布说明）。构建脚本会在缺少 OCR 资源时自动调用仅供构建的下载工具，按固定官源、SHA-256 和 Apache-2.0 许可校验后生成资源；也可以先手动运行：

    python desktop/prepare_ocr_bundle.py
    powershell -NoProfile -ExecutionPolicy Bypass -File desktop/build.ps1

构建脚本默认读取 desktop/obj/ocr-offline-resources（或显式 -OCRBundlePath），固定验证已批准的清单及 8 项文件，不接受其他权重。实际模型和下载归档仅存 desktop/obj，不提交源码仓库。仍保留发行包内的官方许可证及署名说明。第三方组件遵守各自的开源/模型许可；用户应根据用途查阅发布方条款。模型说明见 app\models\README.md。BackgroundMattingV2-HD ONNX 单独权重许可未注明，不作为本安装包内嵌再分发内容。需公开发行或商用时，在发行版本中核查各依赖与模型许可。Edge TTS 的网络在线配音仍须网络并遵守适用服务条款，其他已准备本地功能不依赖云端生成。未购买或调用任何付费 API。

- Python 3.13: https://www.python.org/downloads/release/python-31312/ （Python Software Foundation License；官方安装包附条款）。
- Windows Python安装参数和环境说明：https://docs.python.org/3.13/using/windows.html
- WebView2 SDK的许可证与NOTICE附在本目录（WebView2-LICENSE.txt、WebView2-NOTICE.txt），运行时分发：https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution
- FFmpeg许可：https://ffmpeg.org/legal.html （build具体组件许可由发布方标注，不随片炉本安装包再分发）。
- BiRefNet / BackgroundMattingV2-HD来源、SHA与上游许可参见 app\models\README.md。其他Python依赖的实际元数据和许可证随pip安装包提供。

开发测试说明：--verify-payload 检验内置ZIP白名单；--test-install --target PATH --reuse-tested-python PATH --test-models-source PATH --no-launch 是本机开发验收模式，仅以明确指定的已有Python及两项已校验权重验证核心可启动条件，不安装或修改用户原Python、不建快捷方式/注册项，不能等同于空白新机全联网安装验收。另有 --test-install --target PATH --reuse-tested-python PATH --test-reuse-source PATH --no-launch，仅开发人员使用：真实建立专用虚拟环境，自动发现校验已有模型和缓存，完整离线检查，不复制或联网下载，并将复用路径写入该安装目录 runtime/reuse.json；该配置不随安装包发布。
