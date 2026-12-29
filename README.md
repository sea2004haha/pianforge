# 片炉 PianForge · 本地短视频拆解与重炼工作台（MVP）

## Windows 桌面版 v0.3.5（推荐普通用户）

Windows 10/11 x64 用户请双击 `dist/PianForge-Setup-v0.3.5-final.exe`。这是带官方 PP-OCRv5 离线补件的安装引导器（约21MB，不包含用户视频或其他大模型），安装时可以选择空间充足的磁盘，自动准备 Python 隔离环境、FFmpeg、工坊 ONNX 模型、OCR、Whisper 及通用抠图模型。优先自动识别本机已存在的 Python 依赖及经校验模型、按原路径复用，仅安装缺失项；新电脑建议预留10GB，已有组件按实际估算所需空间，而非固定拒绝小于8GB的磁盘。仅缺少 OCR 时，从经校验的内置资源释放缺失检测/识别模型，无需手工下载；已有正确 OCR 不重复释放。没有网络或其他组件下载失败时，可使用同一安装目录的一键修复保留已装组件，基础工坊已完成时清晰显示待修扩展及具体原因/下一步。初次本地模型/JIT准备可能较慢，有实际进度和日志。已准备的本地功能无需联网，Edge TTS 仍需要网络。

安装后从桌面或开始菜单打开「片炉 PianForge」，使用独立 Windows 窗口（不启动外部浏览器）。支持原生文件、文件夹选择与成片另存；初次打开按“导入模板 → 选择背景 → 生成成片”的步骤操作，旧拆解重炼台功能保留。应用数据和缓存独立存放在选择的安装目录，默认保留原始源码项目，不会迁移或覆盖其模板库。详见 [Windows 安装与许可说明](desktop/INSTALLATION.md)。

**v0.3.5 回收站彻底删除：** 从库中移入回收站仍可恢复；需要释放空间时，可在回收站单项、选中批量彻底删除或清空。确认前显示记录数和已确认可清理文件的预计容量，确认后仅删除片炉明确管理、未被其他记录使用的文件，不可恢复。原始导入素材、外部独立文件、用户已导出的成片、仍需使用的共享文件和未知归属文件保持不动；逐项报告真实清理容量与未清理原因。MCP 不提供删除权限。

**v0.3.4 本地 MCP：**MCP 每次启动默认关闭，在桌面界面主动启用后复制本机 JSON 配置到支持 stdio 的客户端。仅许可访问现有库 ID、准备模板、生成视频、查询成片及向已配置输出目录导出；不提供删除、任意路径访问或远程暴露。关闭程序或禁用即撤销本次授权。

**v0.3.3 安装修复：** 只需选择一个安装位置；识别到唯一有效的原片炉安装时提示升级/修复。高级的其他旧来源选择默认可以不使用，误选本次安装目录、其子目录或无效路径时自动忽略，继续正常检测旧组件。再次修复完全相同的安装包会按内置清单逐件核对 SHA，不再重复释放程序或新增旧版备份；有真实版本或文件差异才保留上一份程序。已有项目、模型、缓存继续保留。
**v0.3.2 工坊目录与成片保存：** 可在桌面界面选择模板、素材目录和成片输出位置，支持成片批量保存。模板目录仅影响新登记模板，已有模板重新准备仍用原目录；删除记录不删除外部素材。任务创建时固定输出位置，之后修改设置不改变已有任务。除用户明确执行彻底删除外，内部成片始终保留，导出状态独立，外部保存失败可以重试而不必重新渲染；同名输出不静默覆盖既有内容。所选目录须是普通本地目录，权限和空间由后端检查。
如果你从 GitHub 克隆源代码，安装包不会随 Git 目录携带；开发者可按 [桌面版发布说明](docs/desktop-release-notes.md) 构建生成 dist 安装器。普通用户使用提供的 EXE，无需自己编译。

v0.3.1 真实快渲优化三轮720×1080/120帧对照：9.529秒→3.028秒中位数（约3.15倍），六个成片整文件SHA一致；减少缓推底图内存、精确复用相同抠像帧，无音轨不再误报。详细测试条件见发布说明，速度增益随素材内容而变。

以下 v0.2.0 说明保留给开发者和需要旧网页运行模式的用户。安装版不要求普通用户执行这些命令。

> 一条参考竖屏短视频，进炉拆开重炼。全程在本机处理，用浏览器操作。

**PianForge v0.2.0** 提供两个工作区：

- **模板换背景工坊（默认打开）**：导入参考短视频得到「模板」，准备时**一次烘焙**成透明快渲层（Template Pack），之后每次换背景只做透明合成；**整帧换上任意新背景**，首帧之后新增的贴纸、文字、图片、弹窗与特效层按原片节奏迁移过去，原片里的动物、人物、静物、旧场景和旧界面**不保留**。支持批量出片、进度、成片库播放下载。
- **拆解重炼台（原工作区，保留）**：把参考片拆成背景底图、贴纸/图片素材、文字槽位、弹出时间线与特效节奏、人声与配乐，再用新文案、新背景、新配音重排成一支全新竖屏短视频。

**快速入口**

- 公开仓库：<https://github.com/sea2004haha/pianforge>
- 本地界面（启动后）：<http://127.0.0.1:8765/>
- 工坊测试样例：[`samples/workshop/outputs/`](samples/workshop/outputs/)（6 条真实成片 + 封面 + 三联对照 + [`manifest.json`](samples/workshop/outputs/manifest.json)）
- 运行组件验收截图：[`samples/workshop/screenshots/env_01_ready.png`](samples/workshop/screenshots/env_01_ready.png)、[`env_02_missing.png`](samples/workshop/screenshots/env_02_missing.png)、[`env_03_installing.png`](samples/workshop/screenshots/env_03_installing.png)、[`env_04_installed.png`](samples/workshop/screenshots/env_04_installed.png)
- 机器验收记录：[`samples/workshop/verification.json`](samples/workshop/verification.json)、[`ui_verify_result.json`](samples/workshop/ui_verify_result.json)、[`environment_ui_result.json`](samples/workshop/environment_ui_result.json)
- 全部运行截图：[`samples/workshop/screenshots/`](samples/workshop/screenshots/)

---

## 1. 能做什么

### 1.1 模板换背景工坊（默认工作区）

- **模板导入**：上传、粘贴本机单文件或文件夹路径扫描；视频留在原处，不复制；按路径去重；新登记可自动进入准备队列。支持 `mp4 / mov / m4v / webm / mkv`，单文件不超过 800MB。
- **模板准备（拆层分析）**：取第 0 帧原画保存为 `clean.jpg` 作为参考底帧；同时用本地 **BiRefNet lite**（`models/birefnet_lite.onnx`，缺失或失败回退 rembg `u2net`）识别首帧主体，生成 `matte.png`、`thumb.jpg` 与元数据，缓存在 `data/workshop/templates/<tid>/` 供反复使用。**`matte.png` 只用于拆解分析与界面预览，不参与换背景渲染。**
- **预制快渲层（Template Pack，一次烘焙反复用）**：模板准备完成后，子进程立即用同一套 BGM HD + 清晰叠加层回贴逻辑把整条参考片的后加叠加层烘成**无损 RGBA 前景视频** `pack/foreground.mkv`（FFV1）并抽出原音轨到 `pack/audio.*`，元数据写入 `pack/pack.json`。之后每换一个背景只解码透明层、与新背景逐帧做 `alpha` 合成并 H.264 编码，**不再逐帧跑抠像模型**；同一模板的输出保持稳定。缓存默认随模板保存在 `data/workshop/templates/<tid>/pack/`（单条约 150–250MB，可删掉重新准备）。准备阶段设 `PIANFORGE_PACK_BAKE=0` 可跳过烘焙，只做分析。
- **整帧换底 + 背景引导抠像**：新背景铺满整幅画面（默认 3.5% 缓推，可调 0–8%）。烘焙（以及没有快渲层时的实时回退）用本地 **BackgroundMattingV2-HD**（`models/bgm_hd.onnx`，约 19MB）以首帧 `clean.jpg` 为干净背景参考，逐帧估计后加叠加层的前景色与 alpha；首帧与未变化像素严格输出新背景。首帧里的动物、人物、静物、旧场景和旧 GUI 不保留。
- **清晰字幕/贴纸回贴**：背景抠像模型偶尔会漏字或把粗描边内部掏空，因此对经典变化域（7×7 局部结构相关 + 外轮廓填实）的连通组件做筛选：面积 ≥300px、平均饱和度 ≥75、平均梯度 ≥55，且模型 alpha 在组件内部明显留洞（≥18%；高饱和组件被整体漏检 ≥65% 也救回）的组件，整块贴回原帧像素。不满足条件的像素仍走模型，避免把半透明拼贴/旧背景整片贴回来。
- **自动回退**：烘焙失败不影响模板可用，生成时自动回退实时 BGM 渲染；模型缺失、ONNX Runtime 不可用或推理异常时再回退到经典 `transfer_overlays`（不透明外轮廓填实 + 31×31 半透明颜色回归），元数据记录 `matting_mode` 与 `matting_error`，页面不崩、成片仍可交付。
- **原声直通**：快渲层把模板原音轨单独抽出（AAC/MP3 直通 `copy`，其他转 AAC），出片时仍以 `-c:a copy` 封装；再对源模板与成片做**解码后 PCM 音频 MD5** 比对，`audio_ok=true` 才标为校验一致。
- **批量与成片库**：模板 × 新背景笛卡尔积批量（默认上限 120，单任务并发 3 个子进程）；实时进度、失败信息、成片预览、下载、删除任务。新背景支持图片和视频，上传或本机路径导入。

### 1.2 拆解重炼台（原工作区）

从左侧素材库选一条参考片项目即可进入原「拆解台 + 重炼台」：

- **背景拆解**：抽取干净开场/收尾帧，输出 `background.jpg`（保留 `background_raw.jpg`），检测整帧运动幅度。
- **文字检测**：多帧 PaddleOCR 采样，按位置与文本聚合，区分常驻底字和后弹事件字，量出字号、填充色、描边色、位置与弹出时刻。
- **贴纸/图片素材**：帧差找事件区域并跨帧追踪，`rembg` 生成透明 PNG，记录出场时间、位置、尺寸、逐帧轨迹（区分固定贴纸与漂移贴纸）；支持在界面上选帧框选「手动补抠」。
- **弹出时间线与特效节奏**：汇总文字/贴纸事件、卡点数量、漂移素材数与语音/配乐切换点。
- **人声与音乐音轨**：faster-whisper 本地转写人声并切人声段；按能量与语音边界分离尾段配乐 `bgm_tail.wav`，记录口播时长与 BGM 切换点。
- **重炼**：逐条改写全部文字槽位、自定义新口播钩子与标题；沿用/上传新背景；Edge TTS 9 个中文音色（8 个普通话 + 粤语晓曼，可调语速音调）或上传自己的配音，也可无口播；沿用尾段 BGM、上传新 BGM 或关闭；可选 6 个本地合成卡点音效；新口播时长变化时按比例重映射弹出时刻与移动轨迹；可调字号、描边/填充色、时长（1.5–80s）、随机种子与保留哪些贴纸。输出竖屏 MP4 与封面 JPG，历史结果按版本保留。

---

## 2. 安装与启动（含自动检查 / 自行安装）

### 2.1 需要什么

- **Windows 10/11**（推荐，一键脚本最完整；本项目实测 Windows / Python 3.13.12）。Linux/macOS 也可运行 Python 服务，见 2.3。
- **Python 3.11 或更高**（推荐 3.12；3.10 不再支持）。启动脚本会自动寻找 `.venv`、`py -3.13 / 3.12 / 3.11` 或 PATH 中的 `python`。
- **网络**：只在首次安装 Python 包（约 12 个固定版本）、下载 FFmpeg（约 100MB，仅 Windows 自动）和两个本地 ONNX 模型（约 233MB）时需要；装好后拆层、换背景、出片可离线运行。原工作区的 Edge TTS 配音仍需网络。
- 现代浏览器（Chrome / Edge 等）；界面只监听本机回环地址 `127.0.0.1`。

> 软件会检查并安装的是**运行组件**（Python 包、FFmpeg/ffprobe、两个工坊模型）；**不会自动安装 Python 本身**。没有 Python 3.11+ 时请先按脚本提示安装 Python 3.12。

### 2.2 一键安装并启动（推荐）

```bash
git clone https://github.com/sea2004haha/pianforge.git
cd pianforge
```

**Windows**：双击 [`start.bat`](start.bat)，或在项目目录运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

**Linux / macOS / Git Bash**：

```bash
./start.sh
```

启动流程完全自动：

1. 选择可用的 Python 3.11+；
2. 运行 [`scripts/bootstrap.py`](scripts/bootstrap.py) 做一次运行环境体检：**12 个 Python 包 + FFmpeg + ffprobe + 2 个本地 ONNX 模型 = 16 项**；
3. 缺什么装什么：
   - **Python 包**：按 [`requirements.txt`](requirements.txt) 的固定版本，用 `当前 Python -m pip install` 安装（不会装到别的解释器）；
   - **FFmpeg / ffprobe**（仅 Windows 自动）：下载 gyan.dev 的 essentials 静态包，只解压到 `data/tools/ffmpeg/bin/` 并运行 `-version` 验证；若 PATH 已有可用版本则不会重复下载；
   - **本地模型**：从 Hugging Face 下载到 `models/`，先查大小再校验 SHA-256；若已有同名但损坏的文件，会清理旧文件后重新下载；新下载的文件若校验失败会被清理并如实报错，可在界面点「重试安装」再次下载；
4. 必需的启动组件就绪后，在 `127.0.0.1:8765` 启动服务并自动打开浏览器；保持终端窗口开启，按 `Ctrl+C` 停止。若该端口已经有片炉在运行，启动器会直接打开现有界面。

**常用参数**（PowerShell 脚本用 `-Check` 风格；`start.bat` 可直接在其后追加；`start.sh` 用 `--check` 风格）：

| 用途 | PowerShell | 跨平台 Python 入口 |
| --- | --- | --- |
| 只体检，不安装不启动 | `.\start.ps1 -Check` | `python scripts/bootstrap.py --check` |
| 只安装缺失组件后退出 | `.\start.ps1 -InstallOnly` | `python scripts/bootstrap.py --install-only` |
| 先不下载本地模型就启动（约 233MB） | `.\start.ps1 -NoModels` | `python scripts/bootstrap.py --no-models` |
| 不自动安装，缺组件则报错退出 | `.\start.ps1 -NoInstall` | `python scripts/bootstrap.py --no-install` |
| 启动但不自动开浏览器 | `.\start.ps1 -NoBrowser` | `python scripts/bootstrap.py --no-browser` |
| 换端口 / pip 镜像 | `.\start.ps1 -Port 9000 -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple` | `python scripts/bootstrap.py --port 9000 --index-url https://pypi.tuna.tsinghua.edu.cn/simple` |

- **pip 镜像**也可用环境变量 `PIANFORGE_PIP_INDEX_URL` 设置；它只影响 pip，模型（Hugging Face）和 FFmpeg（gyan.dev）仍从原地址下载，需要对应网络可达。
- **Linux/macOS** 的 `start.sh` 会同样检查并自动安装 Python 包与模型，但**不会自动下载 FFmpeg**（脚本会明确提示）；请先 `sudo apt install ffmpeg` / `brew install ffmpeg`，确保 `ffmpeg` 与 `ffprobe` 都在 PATH 中。

### 2.3 手动安装 / 完全离线准备

不想用启动器时，等价的手动步骤是：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/fetch_models.py
# 确保 ffmpeg 与 ffprobe 在 PATH 中（或设置 PIANFORGE_FFMPEG / PIANFORGE_FFPROBE）
python scripts/fetch_models.py --check
python server.py
# 浏览器访问 http://127.0.0.1:8765/
```

- `scripts/fetch_models.py` 支持 `--check`（只校验）、`--force`（重下）、`--models-dir DIR`、`--only birefnet|bgm`；启动器里的模型安装与它使用同一套 SHA-256。
- 离线机器可先在联网机下载 wheel 和权重，再拷贝进项目；权重直接放到 `models/` 即可。无权重时工坊会回退旧算法，但准备速度与换底干净度会下降；无 FFmpeg 则无法出片，启动自检会明确标出。
- 仓库**不包含模型权重和运行数据**。`models/README.md` 记录来源、大小与校验值；`data/`（模板缓存、快渲层、任务、自动下载的工具）不入库，首次启动自动创建。`samples/` 中的参考模板、背景、成片与验收记录随仓库提供。

### 2.4 启动之后：软件自动检查，一键补装

- 页面打开时会自动请求本机 `/api/environment` 重新体检。**左侧栏「运行组件」徽章**会显示 `全部就绪`、`缺 N 项`、`启动缺 N 项` 或 `安装中 N%`。
- 只要有任何一项缺失，页面会**自动弹出「运行组件」窗口**（同一浏览器会话只自动弹一次）；之后随时点左侧「运行组件」打开。窗口按 4 组列出 16 项状态、版本与检查时间：
  1. **核心服务**（6）：FastAPI、Uvicorn、python-multipart、NumPy、OpenCV、Pillow；
  2. **媒体工具**（2）：FFmpeg、ffprobe；
  3. **拆层与重炼组件**（6）：PaddlePaddle、PaddleOCR、rembg、ONNX Runtime、faster-whisper、Edge TTS；
  4. **本地 AI 模型**（2）：BiRefNet-Lite、BackgroundMattingV2-HD。
- 点 **「一键安装缺失组件（N）」**：服务端启动一个后台安装任务（同一时刻只跑一个），按「Python 包 → 媒体工具 → 模型」顺序处理；界面实时显示阶段、百分比和命令日志，**无需刷新页面**，完成后自动复检并更新徽章。按钮上数量 N 只统计可自动安装的缺失项；若某项不可自动安装（如 Linux/macOS 的 FFmpeg），会标「需手动安装」并给出提示。
- **重新检查**：安装或手动处理后点「重新检查」即时刷新状态；若服务端还有进行中的安装任务，会继续显示其进度。
- 启动时若用了 `--no-models` 或缺少可选 AI 组件，界面仍可先打开，之后在「运行组件」里点一键安装即可。
- **边界**：自动安装只解决「软件依赖」，不包含 Python 解释器、操作系统级权限或代理配置；Linux/macOS 的 FFmpeg 与系统库需包管理器处理；网络不通、磁盘空间不足或版本轮子不可用时会如实报错并在日志中保留原因，不会把失败标成成功。

### 2.5 环境变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `PIANFORGE_PORT` | `8765` | 本地 Web 端口 |
| `PIANFORGE_DATA` | `./data/projects` | 原工作区项目数据目录（测试隔离用） |
| `PIANFORGE_FFMPEG` / `PIANFORGE_FFPROBE` | 自动探测 | 指定 FFmpeg / ffprobe |
| `PIANFORGE_ASR_MODEL` | `small` | 原工作区 faster-whisper 模型规格 |
| `PIANFORGE_OCR_MAX_FRAMES` | `16` | 每条参考片最多 OCR 采样帧数 |
| `HF_HUB_OFFLINE` | `1`（程序默认） | 本地模型缓存优先；新机器首次下载原工作区模型时设为 `0` |
| `PIANFORGE_WORKSHOP` | `./data/workshop` | 工坊数据目录（模板缓存、背景索引、任务、成片） |
| `PIANFORGE_MODELS` | `./models` | 模型目录：模板分析 `birefnet_lite.onnx`，换背景抠像 `bgm_hd.onnx` |
| `PIANFORGE_TOOLS` | `./data/tools` | 启动器自动下载的 FFmpeg 存放目录（Windows 自动安装用） |
| `PIANFORGE_PIP_INDEX_URL` | 空 | 自动安装 Python 包时传给 pip 的 `--index-url` 镜像地址 |
| `PIANFORGE_NO_BROWSER` | 空 | 设为 `1`/`true`/`yes` 时启动器不自动打开浏览器（不改变 `--no-browser` 逻辑） |
| `PIANFORGE_MATTE_BACKEND` | `auto` | 模板分析抠图后端：优先 BiRefNet，失败回退 `u2net` |
| `PIANFORGE_PACK_BAKE` | `1` | 模板准备完成后是否顺手烘焙预制快渲层；设 `0` 跳过（准备更快，但生成时用实时 BGM 逐帧抠像） |
| `PIANFORGE_BGM_THREADS` | `4` | 单次 ONNX Runtime CPU 推理线程数（烘焙/实时渲染，回退读取 `PIANFORGE_ORT_THREADS`）；多任务并发时可降到 2–4 |
| `PIANFORGE_GEN_CONCURRENCY` | `3` | 同时渲染的换背景子进程数（1–8）；快渲层命中后每条只做合成编码，机器较慢可设 1–2 |
| `PIANFORGE_PREP_CONCURRENCY` | `2` | 同时准备模板的子进程数（1–4） |
| `PIANFORGE_MAX_BATCH_ITEMS` | `120` | 单次批量笛卡尔积上限（1–600） |

### 2.6 模型与缓存说明

- 仓库不直接分发模型权重。运行 `python scripts/fetch_models.py` 或直接交给启动器自动下载到 `models/` 并校验 SHA-256；下载来源、大小与校验值见 [`models/README.md`](models/README.md)。
- 工坊的 BiRefNet 权重 `models/birefnet_lite.onnx`（224,005,088 字节，约 214MiB）**只用于模板准备阶段的主体轮廓分析与蒙版预览，换背景渲染不加载它。** 缺失时模板准备回退 `rembg` 的 `u2net` 缓存（新机器首次使用该回退时会联网下载）。
- 工坊换背景的抠像权重 `models/bgm_hd.onnx`（20,007,646 字节，约 19MiB，固定 720×1080 输入）用于快渲层烘焙与实时抠像。来源：[onnx-community/BackgroundMattingV2-hd](https://huggingface.co/onnx-community/BackgroundMattingV2-hd)（ONNX 导出；原项目 [PeterL1n/BackgroundMattingV2](https://github.com/PeterL1n/BackgroundMattingV2) 为 MIT 许可，HF 模型卡未单独标注许可，再分发前请自行核对权重条款）。缺少该文件时 `matting_mode=classic_fallback`，渲染仍可继续但复杂拼贴/光效的干净度会回到旧版水平。
- 预制快渲层使用 FFmpeg 内置的 FFV1 无损编码（`bgra`），不需要额外模型或 Python 包；它只是把模板的透明叠加层缓存到磁盘。模板重新准备会覆盖旧 pack；更换模型/算法后可对所有模板批量重烘：`python scripts/bake_workshop_packs.py --force`。
- 原工作区的 faster-whisper 语音模型、PaddleOCR 模型缓存、`rembg` 的 `u2net` 权重不包含在启动器的 2 个工坊模型内；首次使用对应的 ASR/OCR/手动抠图功能时，会按库的默认方式下载到用户缓存（需网络或保留旧缓存）。工坊正常路径只需启动器下载的两个 ONNX 权重和本地中文字体（Windows 使用微软雅黑粗体；其他系统请确保有可用中文字体）。
- 工坊状态在 `data/workshop/`，可整目录备份。清空后重启会从 `samples/workshop/templates/` 的 6 个预置视频重新播种模板与 6 张内置背景（需要时重新准备模板；成片任务历史不会自动重建）。

---

## 3. 浏览器里怎么用

### 3.1 运行组件

打开页面看左下侧栏「运行组件」：显示 `全部就绪` 即可直接使用；有缺失会自动弹窗，点「一键安装缺失组件」并等进度走完；任何时刻可点「重新检查」。安装日志可展开查看 pip / 下载 / 校验 / 复检结果。

### 3.2 工坊换背景（默认）

1. 打开 <http://127.0.0.1:8765/>，默认进入「模板换背景工坊」。**模板库**里已有 6 个就绪演示模板和 6 个背景。
2. 导入自己的参考片：粘贴本机路径后「扫描并登记」，或「上传参考视频」；登记后自动准备。准备先做首帧分析，再把整条后加层烘成透明快渲层；准备完成状态为「模板就绪」，卡片会显示「快渲就绪」（旧缓存或烘焙失败显示「实时抠像」）。可点「看模板」查看首帧参考、主体轮廓分析预览与原视频。
3. 勾选一个或多个模板，切到 **换背景生成**，勾选/上传新背景；右侧设置背景缓推幅度（默认 3.5%）和任务名，提交生成。命中「快渲就绪」的模板只做透明合成与编码，不再逐帧抠像。
4. 在 **成片与任务** 查看逐条进度；到下方 **成片库** 播放、下载 MP4。删除任务会同时删除对应成片。

### 3.3 原版拆解重炼台

左侧素材库点击参考片项目进入；导入参考视频后后台自动拆解，右侧重炼台就绪后编辑配方并生成。界面上的「返回模板工坊」按钮可随时切回。原工作区的操作逻辑和接口保持不变。

---

## 4. 测试样例与真实产物

> 以下全部是 **Template Pack 预制快渲层**在重启后的 `8765` 服务上真实渲染并归档的结果（不是原型图、不是界面占位）。六条都由同一套一次性烘焙的透明前景层合成，`matting_mode=baked_pack`、`render_engine=prebaked_rgba_composite`，界面徽章为「预制快渲」；每条都 `audio_ok=true`，720×1080 / 30fps / 8.2 或 9.8 秒，源与成片的解码后 PCM 音频 MD5 一致。

| 样例 | 参考模板 | 新背景 | 规格 / 时长 | 文件大小 | 渲染耗时* | 成片 · 对照 |
| --- | --- | --- | --- | ---: | ---: | --- |
| 01 | 狗狗 · 撒娇小心思 | 森林晨雾 | 720×1080 / 30fps / 8.233s / 247 帧 | 1.94 MB | 24.67s | [播放 example_01.mp4](samples/workshop/outputs/example_01.mp4) · [三联图](samples/workshop/outputs/example_01_compare.jpg) |
| 02 | 狗狗 · 大特写 | 花海草甸 | 720×1080 / 30fps / 9.799s / 293 帧 | 3.59 MB | 17.94s | [播放 example_02.mp4](samples/workshop/outputs/example_02.mp4) · [三联图](samples/workshop/outputs/example_02_compare.jpg) |
| 03 | 水果 · 夏日元气 | 雪山湖泊 | 720×1080 / 30fps / 8.233s / 247 帧 | 1.43 MB | 25.85s | [播放 example_03.mp4](samples/workshop/outputs/example_03.mp4) · [三联图](samples/workshop/outputs/example_03_compare.jpg) |
| 04 | 绿植 · 治愈日常 | 海边日落 | 720×1080 / 30fps / 8.233s / 247 帧 | 0.88 MB | 22.29s | [播放 example_04.mp4](samples/workshop/outputs/example_04.mp4) · [三联图](samples/workshop/outputs/example_04_compare.jpg) |
| 05 | 多肉盆栽 · 萌趣 | 城市夜色 | 720×1080 / 30fps / 8.233s / 247 帧 | 1.58 MB | 22.45s | [播放 example_05.mp4](samples/workshop/outputs/example_05.mp4) · [三联图](samples/workshop/outputs/example_05_compare.jpg) |
| 06 | 发布页 · 关注引导 | 温暖咖啡馆 | 720×1080 / 30fps / 8.233s / 247 帧 | 1.29 MB | 19.16s | [播放 example_06.mp4](samples/workshop/outputs/example_06.mp4) · [三联图](samples/workshop/outputs/example_06_compare.jpg) |

\* 耗时取自 `manifest.json` 的 `elapsed_seconds`（从启动 worker 到音轨校验/封面完成），不是只算合成循环；其中 `render_seconds` 依次为 24.14 / 17.56 / 25.38 / 21.91 / 22.08 / 18.79 秒，其余为封面生成与 PCM 校验。01/03/04/05/06 是同一批 3 并发任务中的前两轮，02 是修「成片帧数写入归档」后单独重渲的一次，因此 02 的 17.94s 没有旁边两个任务争 CPU。**同一个旧测试背景**下，早期实时 BGM 引擎六条耗时 446.0 / 592.7 / 475.5 / 405.7 / 409.1 / 368.2 秒（合计 2,697 秒），换成预制快渲层后合计 132.4 秒（约 20 倍提速），画面来自同一套烘焙后的 BGM 透明层。单条独占 CPU 时烘焙 247 帧实测 107.09 秒；六条 `pack.json.bake_seconds` 依次为 386.91 / 560.15 / 450.71 / 321.66 / 107.09 / 320.89 秒（除多肉盆栽 107.09 秒为独占实测外，其余为 3 并发烘焙期间所测，互相争 CPU 故比独占慢）。六条 `matting_mode` 均为 `baked_pack`、`matting_error` 均为空，六条 `audio_ok=true`。

- 逐条文件在 [`samples/workshop/outputs/`](samples/workshop/outputs/)；`example_XX_compare.jpg` 是三联对照（左：模板首帧参考 ｜ 中：新成片封面 ｜ 右：新背景素材），尺寸统一 1104×540。
- 机器清单 [`manifest.json`](samples/workshop/outputs/manifest.json) 记录每条的 `job_id`、模板/背景来源、视频 MD5、解码后 PCM 音频源/输出 MD5、时长、字节数、耗时与渲染引擎。
- 复现生成映射在 [`samples/workshop/render_jobs.json`](samples/workshop/render_jobs.json)；服务启动并完成这些任务后可执行 `python scripts/archive_workshop_samples.py` 重建归档。
- **本机真实状态（v0.2.0 验收时）**：6 个就绪模板（全部带有效 pack）、6 张背景、6 条成片、`running_jobs=0`；`/api/health` 返回 `version=0.2.0`、`environment_ready=true`；`/api/environment` 返回 16/16 就绪、0 缺失，真实 `POST /api/environment/install {}` 返回 `started=false / status=done / 无需安装`。

---

## 5. 工作原理

### 5.1 工坊：预制快渲层 + 整帧换底

```
参考短视频 ──登记──> 模板
                       │ 子进程准备：第0帧 → clean.jpg / thumb.jpg / matte.png（仅分析） / meta
                       │            BGM HD 逐帧 → 后加层 RGBA → FFV1 foreground.mkv + 原音轨 + pack.json
                       │            （一次烘焙，反复使用；失败只记 pack_error，不挡模板可用）
                       ▼
选模板 × 选新背景 ──笛卡尔积──> 任务（每条独立 worker 子进程）
                                   ├─ 命中快渲层：解码 foreground.mkv → 逐帧 alpha 合成新背景 → libx264 + 原音轨 + faststart
                                   └─ 实时回退：原片 F + clean C → BGM → alpha + 前景色 → 合成 → libx264（每条约 2–6 分钟）
```

**快渲路径**在 [`engine/template_pack.py`](engine/template_pack.py)，与 [`engine/template.py`](engine/template.py) 的 `composite_matted` / `salvage_overlay_mask` 共用同一套抠像与回贴规则：

0. **一次烘焙（`bake_pack`）**：按与实时渲染相同的规则逐帧算 `alpha` 与前景色，写出 BGRA 原始帧；第 0 帧 alpha=0；与 `clean.jpg` 三通道绝对差均 ≤3 的未变化像素 alpha=0（换背景时严格显示新底）；被回贴组件 alpha=1 且保留原帧像素。FFmpeg 以 FFV1 无损写入 `pack/foreground.mkv`；原音轨按原编码抽出到 `pack/audio.m4a|mp3`；`pack.json` 记录宽高、帧率、帧数、字节数、耗时等。烘焙只占 `pack/`，不改模板源视频。
   对盆栽模板（247 帧）实测：单条烘焙 107.09 秒、前景文件 178.7MB；同一个新背景分别跑实时与快渲，成片逐帧平均绝对差约 **0.12/255**（仅来自两路 H.264 编码的舍入差），源/成片 PCM 音频 MD5 完全一致。
1. **快速合成（`render_pack`）**：`ffmpeg` 解码 FFV1 为 `bgra` 原始帧；新背景读一次，按与实时路径相同的覆盖缩放与缓推策略（默认 3.5%，每 6 帧更新一次背景）生成底帧 B；逐帧计算 `out = round(alpha·RGB + (1-alpha)·B)`（alpha 量化为 0–255，未变化区域直接拷贝底帧），送入 `libx264 -preset veryfast -crf 20 -pix_fmt yuv420p`，音轨直接 `copy`，加 `+faststart` 输出 `output.mp4`。任务元数据写 `matting_mode=baked_pack`、`render_engine=prebaked_rgba_composite`，界面徽章为「预制快渲」。
2. **实时回退**：没有有效 pack（如旧缓存、烘焙失败或 `PIANFORGE_PACK_BAKE=0`）时走 `render_replaced`，元数据 `matting_mode=background_matting`；模型不可用再退回 `classic_fallback`。三条路径的音轨、封面、原声 MD5 校验和任务字段完全一致。

**烘焙与实时回退共用的抠像规则**：

1. **首帧直接铺新底**：第 0 帧不跑抠像，直接输出当前新背景（默认 3.5% 缓推时首帧为原背景），避免首帧旧主体出现。
2. **BackgroundMattingV2-HD 引导**：后续帧把当前原片 F 与首帧参考 C 以 BGR、0..1、NCHW 送入 `models/bgm_hd.onnx` 的 `src` / `bgr` 输入，得到 `alpha[H,W]` 与前景色 `Fgr[H,W,3]`（0..255）。模型内部按 720×1080 推理；模板若不是该尺寸，输入会缩放到 720×1080，再把 alpha/前景色插值回原尺寸。
3. **合成与严格换底**：`out = clip(alpha·Fgr + (1-alpha)·B + 0.5)`；与首帧三通道绝对差均 ≤3 的未变化像素再强制写回 `B`，模型对旧背景的微小残差不会渗入这些区域。
4. **经典不透明组件回贴**：
   - `salvage_overlay_mask` 对 `abs(F−C)` 的变化域做 3×3 闭运算；用 7×7 灰度局部相关<0.42 找种子（闭 5×5、开 2×2、丢弃面积<4 的碎点），连通域外轮廓填实并与变化域相交，得到经典 `opaque` 候选。
   - 对候选连通组件逐一算：面积、平均 Sobel 梯度、平均 HSV 饱和度，以及 `alpha<0.6` 在组件内部（5×5 腐蚀后的核）的占比 `holes`。
   - 仅当面积≥300 且饱和度≥75，并且 `holes≥0.18`，同时「平均梯度≥55 或 holes≥0.65」时，整个组件 `out[chosen]=F[chosen]`。这样只救清晰、饱和、模型确实抠漏的粗描边字幕/贴纸，不会把半透明拼贴、人物照片大片贴回来。参数来自对 6 个预置模板多帧的实测校准。
5. **回退路径**：`BGM_PATH` 不存在、ONNX Runtime 导入失败、会话创建/推理异常时，退回 `transfer_overlays`（同上的候选 `opaque` 直接贴原帧，其余变化像素用 31×31 加权回归 `F≈s·C+g` 输出 `s·B+g`）。推理中途失败从该帧起全部回退，渲染不中断。
6. **输出与元数据**：写入 FFmpeg 管道，H.264 `yuv420p` + 原音轨（AAC/MP3 直接 `copy`，其余转 AAC 192k）+ `+faststart`。任务结果记录 `matting_mode`（`baked_pack` / `background_matting` / `classic_fallback`）、`render_engine` 与 `matting_error`，归档到 `samples/workshop/outputs/manifest.json`。

**重要边界**：渲染不读取准备阶段生成的 `matte.png`，也不向新背景回贴首帧里的任何动物、人物、静物或旧场景。`matte.png` 只作为分析预览和元数据缓存；换背景用的是首帧 `clean.jpg` 作干净背景参考，模型输出的是**首帧之后新增的叠加层**。因此模板名/首帧未必等于成片主体，成片主体是**你选的新背景**，原片贡献的是后加的图文包装与节奏。

### 5.2 原版拆解重炼

原工作区仍是「拆解 → 改配方 → 重排渲染」两段式：`engine/analyze.py` 负责多帧 OCR、帧差事件、贴纸抠图与音轨分离并写出项目 JSON 与素材；`engine/render.py` 读取新文案、新背景、新配音与新配乐，按新口播时长重映射弹出时间线，用 FFmpeg 输出竖屏成片。界面、任务与历史输出结构保持不变，请求样例见 [`samples/inputs/recipe_request.json`](samples/inputs/recipe_request.json)。

### 5.3 运行组件自检与自行安装

[`pianforge_env.py`](pianforge_env.py) 只依赖 Python 标准库，因此能在第三方包都还没装时被 [`scripts/bootstrap.py`](scripts/bootstrap.py) 导入：`environment_report()` 检查 12 个包（`find_spec` + 发行版版本）、FFmpeg/ffprobe（`-version` 实测）与 2 个模型（文件大小 + 启动器/手工安装时 SHA-256），输出报告与 `launch_ready`（核心 + 媒体工具）/ `ready`（16 项全就绪）。Web 与 CLI 共用同一模块：网页安装由一个后台线程串行执行缺失项并写日志，`GET /api/environment` 每次刷新报告并带回进行中的任务，页面轮询任务状态；启动器则按同一清单安装后直接启动 `server.py`。安装器任何一项失败都会保留原因，不缺项但无法自动处理时明确记为失败，不会假报完成。

---

## 6. 目录结构

```
pianforge/
├─ server.py                      FastAPI 服务 + 原工作区接口 + 环境接口 + 静态页面
├─ pianforge_env.py              运行环境体检 / 自动安装核心（纯标准库：pip、FFmpeg、模型）
├─ start.bat / start.ps1          Windows 一键启动（找 Python 3.11+ 并调用 bootstrap）
├─ start.sh                       Linux / macOS / Git Bash 一键启动
├─ requirements.txt / requirements-dev.txt
├─ engine/
│  ├─ template.py                 工坊核心：首帧参考、分析蒙版、背景引导抠像（BGM）、字幕回贴、经典回退
│  ├─ template_pack.py            预制快渲层：一次烘焙 FFV1 RGBA 透明前景层 + 音轨；之后只做透明合成
│  ├─ workshop_api.py             工坊存储、模板/背景、批量任务与并发队列
│  ├─ workshop_worker.py          单条渲染/模板准备子进程入口
│  ├─ analyze.py / render.py / tts.py  原工作区拆解、重排与配音
├─ static/                        前端（index.html / app.js / workshop.js / env.js / env.css / 样式）
├─ scripts/
│  ├─ bootstrap.py                启动前体检 + 缺什么装什么 + 拉起本地服务
│  ├─ archive_workshop_samples.py 把真实任务结果归档为测试样例与 manifest
│  ├─ refresh_verification.py     复验 6 条成片、实时服务与浏览器记录，重写 verification.json
│  ├─ bake_workshop_packs.py      批量/强制烘焙所有就绪模板的快渲层（并发、可跳过有效 pack）
│  └─ fetch_models.py             下载并校验本地 ONNX 模型权重（不入库）
├─ models/README.md               模型来源、SHA-256 与获取说明（权重文件不入库）
├─ samples/
│  ├─ workshop/templates/         6 个预置参考模板视频
│  ├─ backgrounds/                6 张内置背景与总览图
│  ├─ workshop/outputs/           6 条真实成片 + 封面 + 三联对照 + manifest.json
│  ├─ workshop/render_jobs.json   归档样例对应的真实任务映射
│  ├─ workshop/verification.json  结构化验收记录
│  ├─ workshop/environment_ui_result.json  运行组件自动安装验收记录
│  ├─ workshop/screenshots/       工坊 01–04 + 环境自检 env_01–04 + 对照图
│  └─ inputs/                     原工作区样例输入与配方
├─ tests/                         37 个 pytest（test_core 11 + test_workshop 12 + test_template_pack 2 + test_environment 12）
│  ├─ e2e_workshop_ui.py          工坊浏览器只读验收（截图、交互、真实播放、下载）
│  ├─ e2e_environment_ui.py       运行组件体检 / 自动安装的浏览器验收（真实 + 路由模拟缺失）
│  └─ e2e_ui.py                   原工作区浏览器上传-重排验收
└─ data/
   ├─ workshop/                   工坊状态（templates.json / backgrounds.json / jobs.json / 任务目录；模板目录下 pack/ 为快渲缓存）
   ├─ tools/                      Windows 自动安装的 FFmpeg（ffmpeg/bin/）
   └─ projects/                   原工作区项目数据
```

---

## 7. 本地 HTTP API 速查

默认 `http://127.0.0.1:8765`。工坊接口统一前缀 `/api/workshop`，静态媒体 `/workshop_media/...`；原工作区静态媒体 `/media/...`。

**运行环境 / 自动安装**

| 方法 & 路径 | 说明 |
| --- | --- |
| `GET /api/environment` | 实时体检报告：`ready`、`launch_ready`、`summary`（16 项 / 缺失数）、`python`、`groups[].items[]`（`id`、`kind`、`ok`、`version`、`path`、`installable`、`error`），以及 `active_job`（进行中任务或 `null`） |
| `POST /api/environment/install` | 开始安装缺失组件；body 可省略、`{}`（安装全部缺失且可自动安装项）或 `{"targets":["pkg:rembg","model:bgm"]}`。返回 `{"job": {...}, "started": bool}`；同一时刻只有一个安装任务，重复提交会返回当前任务 |
| `GET /api/environment/jobs/{job_id}` | 取安装任务 `{"job": {id, status, stage, pct, logs, error, ...}}`；`status` 为 `queued|running|done|failed`；不存在返回 404 |
| `GET /api/health` | 服务健康检查：`version`（`0.2.0`）、`environment_ready`、FFmpeg 路径、可用音色数等 |

```bash
# 体检
curl http://127.0.0.1:8765/api/environment
# 启动自动安装（返回 job.id，然后轮询）
curl -X POST http://127.0.0.1:8765/api/environment/install -H "Content-Type: application/json" -d "{}"
curl http://127.0.0.1:8765/api/environment/jobs/<job_id>
```

**工坊主要接口**

| 方法 & 路径 | 说明 |
| --- | --- |
| `GET /api/workshop/overview` | 数量、并发、默认缓推、可用模型后端 |
| `GET /api/workshop/templates?q=&status=&limit=&offset=&sort=` | 模板列表（含进度、首帧/蒙版预览 URL） |
| `POST /api/workshop/templates/upload` | multipart `files` 上传参考视频，成功项自动排队准备 |
| `POST /api/workshop/templates/import_path` | JSON `{path, recursive?, auto_prepare?}` 从本机文件/文件夹登记 |
| `POST /api/workshop/templates/{tid}/prepare` | 重新准备/重试一个模板（生成首帧参考与分析蒙版） |
| `DELETE /api/workshop/templates/{tid}` | 删除模板登记与缓存，不动源视频 |
| `GET /api/workshop/backgrounds` | 背景列表（带 `exists`） |
| `POST /api/workshop/backgrounds/upload` | multipart `files` 上传背景图片/视频 |
| `POST /api/workshop/backgrounds/import_path` | JSON `{path}` 从本机文件/文件夹导入背景 |
| `POST /api/workshop/generate` | JSON `{template_ids, background_ids, motion?, title?}` 建批量任务，返回 `{job_id}` |
| `POST /api/workshop/generate_single` | JSON `{template_id, background_id, motion?}` 单条任务 |
| `GET /api/workshop/jobs/{jid}` / `GET /api/workshop/jobs?limit=30` | 任务状态、逐条进度、音学校验与成片 URL |
| `DELETE /api/workshop/jobs/{jid}` | 删除任务及成片 |
| `GET /api/workshop/outputs?limit=200` | 成片库列表 |

调用示例：

```python
import time, requests
B = "http://127.0.0.1:8765"
ts = [t for t in requests.get(B + "/api/workshop/templates").json()["items"] if t["status"] == "ready"]
bs = requests.get(B + "/api/workshop/backgrounds").json()["items"]
jid = requests.post(B + "/api/workshop/generate", json={
    "template_ids": [ts[0]["id"]], "background_ids": [bs[0]["id"]], "motion": 0.035,
}).json()["job_id"]
while True:
    job = requests.get(B + f"/api/workshop/jobs/{jid}").json()
    print(job.get("status"), job.get("progress"))
    if job.get("status") in ("done", "partial", "failed"):
        break
    time.sleep(2)
```

**原工作区接口**：`GET /api/health`、`GET /api/voices`、`GET /api/projects`、`POST /api/projects/upload|import|import-folder`、`POST /api/projects/{pid}/analyze|generate|cutout`、`GET /api/projects/{pid}`、`POST /api/projects/{pid}/assets?kind=bg|voice|bgm`、`POST /api/copy/generate`、`GET /api/jobs/{job_id}`。完整请求样例见 [`samples/inputs/recipe_request.json`](samples/inputs/recipe_request.json)。

---

## 8. 测试与验证

### 8.1 自动测试与浏览器验收

```powershell
python -m pytest -q
python tests/e2e_environment_ui.py --base http://127.0.0.1:8765 --out tests/e2e_shots
python tests/e2e_workshop_ui.py --base http://127.0.0.1:8765 --out tests/e2e_shots
python tests/e2e_ui.py
```

本次实测结果（2026-12-29，Windows / Python 3.13.12，v0.2.0）：

- **pytest**：`37 passed, 1 warning in 23.00s`（`test_core.py` 11 + `test_workshop.py` 12 + `test_template_pack.py` 2 + `test_environment.py` 12；唯一 warning 为第三方 Starlette 的 `python_multipart` 弃用提示）。`test_template_pack.py` 断言快渲输出与实时 BGM 渲染逐帧平均绝对差 ≤1/255、源/成片 PCM 音频 MD5 一致；`test_environment.py` 覆盖固定版本清单、16 项体检、FFmpeg 查找优先级、模型 SHA-256 校验与损坏重下、FFmpeg 包只解压 bin、安装任务串行/刷新/失败、环境 API，以及启动器 `--check` / `--no-install` / `--install-only` 退出码与端口校验。
- **运行组件浏览器验收**（`tests/e2e_environment_ui.py`，输出归档在 [`environment_ui_result.json`](samples/workshop/environment_ui_result.json) 与 `env_01`–`env_04` 截图）：
  - 对真实 `8765` 服务：页面侧栏徽章为「全部就绪」，弹窗列出 4 组 16 项、安装按钮禁用，Esc 可关闭；
  - 对浏览器路由拦截的模拟缺失场景（`pkg:rembg` 与 `model:bgm` 标为缺失，14/16）：刷新后自动弹出「运行组件」窗口、安装按钮变为「一键安装缺失组件（2）」；点击后轮询两次从 `running` 到 `done`（按钮与进度条 100%），最终徽章「全部就绪」、16/16，日志含 `Collecting rembg` 与「复检通过」，任务框类名为 `env-job done`。结果：`ok=true`、`errors=[]`、`install_calls=1`、`polls=2`。
  - 这部分是**真实浏览器 + 路由模拟缺失**的前端/接口联动验收；自动安装后台链路另有 12 个离线单测覆盖。本机对真实接口提交 `POST /api/environment/install {}` 时因全部就绪返回无需安装；**未在一台空白机器上从零实测整套依赖的下载耗时**。
- **工坊真实浏览器验收**：6 张模板卡（页面显示「模板就绪」「快渲就绪」）、6 张背景卡、6 张成片卡（6/6 均显示「预制快渲」徽章）；6 个「下载成片」链接均 HTTP 200 且字节数与归档一致；第一条视频（9.799s 的狗狗大特写）被点击后真实播放（`readyState=4`、`currentTime=0.530s`、`paused=false`、`720×1080`、9.799s、无错误）；模板选择、背景选择与生成按钮摘要正常；旧拆解重炼台入口可进入；控制台无报错。四张当前界面截图在 [`samples/workshop/screenshots/`](samples/workshop/screenshots/)。测试脚本不会启动第二个服务，重跑前服务需已在对应 `--base` 上运行。
- **旧工作台回归**：`tests/e2e_ui.py` 使用独立临时数据目录与 `8766` 端口，不触碰 `data/projects`；上传参考片 → 自动拆解 → 换新蓝底/上传配音/上传配乐/3 条新标签 + 4 个卡点音效 → 产出 `180×320 / 3.333s` 成片通过。
- **样例复验**：`python scripts/refresh_verification.py` 返回 `all_ok: true`。6 条成片逐个 ffprobe（720×1080、30fps、H.264+AAC、帧数 247/293/247/247/247/247）、整片解码无错误、文件大小/视频 MD5 与 manifest 一致；工坊成片对原始模板做**解码后 PCM 音频 MD5** 比对（不用 `-c copy`，避免 AAC 封装 priming 差异），6/6 与源音轨一致；6/6 记录的 `matting_mode=baked_pack`、`render_engine=prebaked_rgba_composite` 且无 `matting_error`；一次性烘焙时的实时抠像模型是 `models/bgm_hd.onnx`（SHA-256 `6d6c3fbecbc330d070c3d89c7542ef476f849e7d5e7e8c914f85ba5730d744dd`），烘焙日志 `6/6 ok`；实时服务仍有 6 个带有效 pack 的就绪模板、6 张背景、6 条成片，且 `running_jobs=0`。
- **启动器实测**：`powershell -NoProfile -ExecutionPolicy Bypass -File start.ps1 -Check` 与 `bash start.sh --check` 均成功退出并输出 16/16 就绪；`python scripts/bootstrap.py --no-browser` 在服务已在运行时正确识别并退出 0，不会重复拉起第二个服务。`start.sh` 已兼容 Git Bash 下可能遇到的不可用 `python3` 占位程序（逐个执行版本检查后再选用）。

### 8.2 机器可读记录

- [`samples/workshop/verification.json`](samples/workshop/verification.json)：工坊测试摘要、实时服务、6 条成片逐项校验（大小、视频 MD5/SHA-256、解码、帧数、源/成片音频 MD5）与浏览器验收结果。
- [`samples/workshop/ui_verify_result.json`](samples/workshop/ui_verify_result.json)：工坊浏览器实测原始记录（每张成片的视频状态、下载响应与截图对应文案）。
- [`samples/workshop/environment_ui_result.json`](samples/workshop/environment_ui_result.json)：运行组件验收原始记录（真实就绪状态 + 模拟缺失安装流程）。
- [`samples/workshop/screenshots/pack_compare_sheet.jpg`](samples/workshop/screenshots/pack_compare_sheet.jpg)：6 条新成片的六宫格三联对照（每行两条：模板首帧 ｜ 新成片 ｜ 新背景），供人工抽检换底质量。
- [`samples/workshop/outputs/manifest.json`](samples/workshop/outputs/manifest.json)：归档成片清单与复现映射；每条带 `matting_mode`、`render_engine`、`render_seconds`、`pack_bake_seconds`、`frames_rendered` 与实际 `frames`。
- [`data/workshop/templates/`](data/workshop/templates/) 下每个模板的 `pack/pack.json` 与 `pack/foreground.mkv`：可直接复核的烘焙产物（本地运行数据，不进入样例归档目录）。

---

## 9. 边界与已知限制（诚实声明）

- **不保留参考片主体**：这是当前整帧换底的明确语义。旧版/早期样例里「把狗/盆栽/茄子贴到新背景」的结果已废弃并替换；如果你要保留原主体，请用原工作区的重炼台或外部抠像工具，不要用当前工坊。
- **不是任意「旧主体追踪」**：算法只比较当前帧与首帧。首帧之后才入场的旧片人物/物体、或首帧里开始运动而移出原位置的旧主体，其变化区域会被当作新增层迁移。预置 6 个模板均实测无整主体残留，但其他素材请抽检开头/中段/结尾各几帧；适合「固定底 + 后期叠加图文/贴纸/弹窗」类模板，不适合「同一底上大幅移动的旧人物」。
- **首帧就存在的常驻装饰**不会迁移：它在首帧里，已被视作旧底替换。需要保留它时请换一条首帧尚未出现该装饰的参考片。
- **背景引导抠像不是像素级完美，预制快渲层也不是重画**：BackgroundMattingV2-HD 以首帧为干净背景参考，明显改善了胶片条、白雾、暖光、拼贴照片和透明 GUI 的换底，但模型输出仍带图像压缩/合成残差。预制快渲层只是把同一套逐帧抠像结果**一次烘焙并稳像**，把推理从「每次换背景」移到「模板准备一次」，不提升单帧分割上限，也不自动重绘贴纸边缘。本次 6 条新成片用三联图抽检（见 [`pack_compare_sheet.jpg`](samples/workshop/screenshots/pack_compare_sheet.jpg)）：整体换底成功、主要数字/贴纸可读，未见成片级旧景残块、重影或穿插；但放大看仍可能看到原片压缩糊边、半透明元素随新底偏暗、细描边偶有旧色边。复杂屏幕混合、逐帧大幅变色半透明层或强遮挡仍可能有轻微色偏或鬼影。如要商业级边缘质量，下一步需要人工/自动**重画图层**，而不是继续调实时抠像阈值。
- **清晰叠加层回贴有边界**：回贴只救「高饱和、梯度清晰、模型明显漏检」的连通组件；低饱和或半透明组件完全交给模型。它不修复原片压缩糊边，也不会重绘字形/贴纸内容；粗描边内部如果模型没漏，仍按模型 alpha 合成。
- **不是生成式视频模型**：迁移层保留原片 2D 像素、版式、位移、缩放和弹出卡点，不重建被遮挡的底层细节，也不重绘叠加内容；新背景只做可调缓推（视频背景逐帧 cover）。模板与背景的光向/透视不一致时叠加层可能有贴纸感。
- **没有自动连接剪映素材库**：本 MVP 未接入剪映客户端或草稿私有数据，也不具备剪映商业素材/特效的授权接口；能自动拆的只是导出成片里的可见像素。可行的「重画」工程路线是把每个剪映模板的图层另存为透明 PNG/序列帧（或在准备阶段人工校正一次蒙版/重绘），再登记为预制图层包，之后换背景走本仓库的快渲合成。该路线需要在剪映端准备素材，不是本仓库当前已经一键完成的能力。
- **自动安装的边界**：只自动装运行依赖，不安装 Python 本身、不处理系统权限/代理/磁盘空间；Windows 可自动下载 FFmpeg，Linux/macOS 需系统包管理器；Python 包按 [`requirements.txt`](requirements.txt) 固定版本安装到当前解释器，某个平台/架构没有对应轮子时会保留失败日志；pip 镜像只作用于 pip，模型与 FFmpeg 仍走各自源站。原工作区 ASR/OCR/rembg 的额外模型缓存不在 16 项自检内，首次使用对应功能时再按库默认方式下载。安装任务在服务进程内运行，服务重启会丢失进行中的任务及其日志（已完成安装的组件不会丢），可点「重新检查」查看实际状态。
- **模板名不等于实际主体**：演示模板名沿用最初素材标注，「水果 · 夏日元气」参考片首帧实际是带水滴的茄子；「狗狗 · 大特写」参考片原主体是草地上抱纸箱的长耳兔。成片里这些原主体已整帧换成新背景，留下的只是原片后期加的贴纸/文字/图标；引用样例时以 [manifest.json](samples/workshop/outputs/manifest.json) 与对照图为准。
- **原工作区**：拆解来自 OCR/帧差/抠图启发式，不是逐像素无损的图层编辑器；参考片被压平、被文字贴纸遮挡的内容不可恢复；配音需网络，ASR/OCR/生成速度取决于 CPU/显卡与片长。
