# 本地模型权重

模型权重不随 Git 仓库分发（BiRefNet 约 214MB，BackgroundMattingV2-HD 约 19MB）。
运行 `start.bat` / `start.ps1` / `start.sh` 时，启动器会自动把缺失的权重下载到 `models/` 并校验；已存在但校验失败的文件会被清理后重下。新下载的文件若校验失败会被清理并报错，可在启动器或网页「运行组件」中重试。也可以在项目根目录手动执行下面命令，从 Hugging Face 官方仓库下载并校验 SHA-256：

```bash
python scripts/fetch_models.py
```

脚本写入以下两个文件：

| 文件 | 大小（字节） | SHA-256 | 来源 |
| --- | ---: | --- | --- |
| `birefnet_lite.onnx` | 224005088 | `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333` | [onnx-community/BiRefNet_lite-ONNX](https://huggingface.co/onnx-community/BiRefNet_lite-ONNX)（上游权重 MIT） |
| `bgm_hd.onnx` | 20007646 | `6d6c3fbecbc330d070c3d89c7542ef476f849e7d5e7e8c914f85ba5730d744dd` | [onnx-community/BackgroundMattingV2-hd](https://huggingface.co/onnx-community/BackgroundMattingV2-hd)（上游 BackgroundMattingV2 为 MIT；HF 模型卡未单独标注权重许可，再分发前请自行核对） |

已有这两个文件时可离线校验：

```bash
python scripts/fetch_models.py --check
```

- 启动器与网页「运行组件」安装的是同一组权重，均写入 `models/`（可用 `PIANFORGE_MODELS` 改写目录）；镜像/手动下载时请保持文件名、字节数与 SHA-256 一致。
- `birefnet_lite.onnx` 只用于模板准备阶段的主体轮廓分析预览，不参与换背景渲染；缺失时准备阶段回退 `rembg` 的 `u2net`。
- `bgm_hd.onnx` 用于烘焙/实时换背景；缺失时自动回退到经典 `transfer_overlays`，质量会下降但服务仍可运行。
