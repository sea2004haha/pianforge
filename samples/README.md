# 样例产物索引

这个目录同时归档【模板换背景工坊】与【原拆解重炼台】的真实测试产出，可脱离运行环境直接打开查看。

## 1. 模板换背景工坊（主交付）

| 你想看什么 | 打开这里 |
| --- | --- |
| 5 条真实成片的哈希、规格、来源与音轨校验清单 | [`workshop/outputs/manifest.json`](workshop/outputs/manifest.json) |
| 成片 01 · 狗狗 · 撒娇小心思 → 森林晨雾 | [`example_01.mp4`](workshop/outputs/example_01.mp4)（8.233s，720×1080，1.5MB）· [封面](workshop/outputs/example_01_poster.jpg) · [三联对照](workshop/outputs/example_01_compare.jpg) |
| 成片 02 · 狗狗 · 大特写 → 花海草甸 | [`example_02.mp4`](workshop/outputs/example_02.mp4)（9.767s，720×1080，1.9MB）· [封面](workshop/outputs/example_02_poster.jpg) · [三联对照](workshop/outputs/example_02_compare.jpg) |
| 成片 03 · 水果 · 夏日元气 → 雪山湖泊 | [`example_03.mp4`](workshop/outputs/example_03.mp4)（8.233s，720×1080，1.2MB）· [封面](workshop/outputs/example_03_poster.jpg) · [三联对照](workshop/outputs/example_03_compare.jpg) |
| 成片 04 · 绿植 · 治愈日常 → 城市夜色 | [`example_04.mp4`](workshop/outputs/example_04.mp4)（8.233s，720×1080，1.2MB）· [封面](workshop/outputs/example_04_poster.jpg) · [三联对照](workshop/outputs/example_04_compare.jpg) |
| 成片 05 · 多肉盆栽 · 萌趣 → 温暖咖啡馆 | [`example_05.mp4`](workshop/outputs/example_05.mp4)（8.233s，720×1080，1.2MB）· [封面](workshop/outputs/example_05_poster.jpg) · [三联对照](workshop/outputs/example_05_compare.jpg) |
| 工坊真实界面截图 | [模板库](workshop/screenshots/01_templates.png)· [生成配置](workshop/screenshots/02_generate.png)· [成片库播放态](workshop/screenshots/03_outputs_playing.png)· [成片网格](workshop/screenshots/04_output_grid.png) |
| 浏览器 E2E 与最终验证结果 | [`workshop/ui_verify_result.json`](workshop/ui_verify_result.json)· [`workshop/verification.json`](workshop/verification.json) |
| 复核用的 6 条源模板 | [`workshop/templates/`](workshop/templates/)（dog/dogbig/fruit/plant/pot/publish.mp4；服务运行需要，勿删） |
| 工坊用的 6 张新背景 | [`backgrounds/`](backgrounds/)（01–06 与生成缩略图） |

说明：模板名来自最初素材标注，与真实画面有两个不一致——「水果 · 夏日元气」实际主体是带水滴的紫茄子，「狗狗 · 大特写」实际是草地上的长耳兔抱纸箱；对应成片与三联图仍来自真实模板，不影响换背景效果。所有 5 条样例的成片音轨与源模板音轨 MD5 一致（`audio_ok=true`），视频编码 H.264、带 `faststart`，详见 manifest。

## 2. 原拆解重炼台（芒果保鲜样例）

这个子集是 `p_34ea3b86`（芒果保鲜参考片）的完整验收归档。

| 你想看什么 | 打开这里 |
| --- | --- |
| 先看最终成片 | [`new_mango_tips.mp4`](new_mango_tips.mp4)（720×1080，15.288s，854KB） |
| 成片分镜速览 | [`storyboard.jpg`](storyboard.jpg)（6 个关键时刻拼图） |
| 成片封面 | [`new_mango_tips_poster.jpg`](new_mango_tips_poster.jpg) |
| 看拆解与重炼用了哪些数字 | [`analysis_report.md`](analysis_report.md) |
| 看原片分镜 | [`original/frames_storyboard.jpg`](original/frames_storyboard.jpg) |
| 看原片拆出的干净底图/透明贴纸/人声/BGM | [`original/extracted/`](original/extracted/) |
| 看拆解 JSON（OCR、样式、贴纸、轨迹、事件、音轨、特效） | [`original/analysis.json`](original/analysis.json) |
| 看这次重炼的完整请求（新文案/新标签/新素材/新配音参数） | [`inputs/recipe_request.json`](inputs/recipe_request.json) |
| 看工作台与输出区界面 | [`screenshots/ui_workbench.png`](screenshots/ui_workbench.png)、[`screenshots/ui_output.png`](screenshots/ui_output.png) |

### 原始素材与说明

- [`original/reference.mp4`](original/reference.mp4)：导入的参考竖屏短视频。
- [`inputs/new_background.png`](inputs/new_background.png)：`scripts/make_demo_background.py` 生成的深青风格新底图。
- [`inputs/new_copy.txt`](inputs/new_copy.txt)：本次使用的新标题、新口播与新标签。
- [`inputs/new_voiceover.wav`](inputs/new_voiceover.wav)：Edge TTS 云希音色，语速 +8%，生成的新口播（13.85s）。
- 参考片里的原人声转写为 `original/extracted/audio/voice_01.wav`，原尾段配乐为 `original/extracted/audio/bgm_tail.wav`，只用于核对拆解，不进入新成片的人声轨。
- 运行 `/api/projects/p_34ea3b86/generate` 时，`data/projects/p_34ea3b86/project.json` 中引用的素材 ID `a_23a68ab9ee` 等来自当前运行态工程；样例归档是复制品，不会随重新生成变化。
- 参考片的 OCR 采样与时间点是自动拆解结果（如原人声转写文本存在识别噪声）；最终新片使用的是 `inputs/new_copy.txt` 的新口播，不沿用转写噪声。
- 详细的逐项核验（时长/尺寸/编码/音频电平/音轨转写/6 帧目视）见 [`analysis_report.md`](analysis_report.md)。

## 3. 回归测试截图（可再生成）

`tests/e2e_shots/` 保存最近一次浏览器验收的截图与结果（工坊 4 张 + 旧工作台 2 张 `ui_upload_ready.png` / `ui_upload_generated.png`、`ui_verify_result.json`）；可分别用 `python tests/e2e_workshop_ui.py --base http://127.0.0.1:8765` 与 `python tests/e2e_ui.py` 重新生成，不属于必须保留的最终成片归档。
