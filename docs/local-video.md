# 视频取帧与视觉分析

FFmpeg 在本机取样，所选视觉模型负责识图。报告从逐帧观察中选取代表内容，保留时间戳和取样覆盖率。本机同时保存逐帧文字记录。默认从视频开头到结尾每 2 秒取一帧，使用 `--interval 1` 可加密取样。

## Windows 本机使用

在项目根目录的 `.env` 选择服务商并填入对应的视觉 API Key。FFmpeg 和 FFprobe 需要在 PATH 上。默认 API 后端使用 DeepSeek V4.1 Flash。

    CHINA_SEARCH_VISION_BACKEND=api
    CHINA_SEARCH_VISION_API_PROVIDER=deepseek
    CHINA_SEARCH_VISION_API_KEY=

| 服务商设置 | 默认模型 ID | 默认 Base URL |
| --- | --- | --- |
| `deepseek` | `deepseek-flash` | `https://api.deepseek.com` |
| `bigmodel` | `glm-5.3-flash` | `https://open.bigmodel.cn/api/paas/v4` |
| `compatible` | 必须填写 | 必须填写 |

可以用 `CHINA_SEARCH_VISION_API_MODEL` 和 `CHINA_SEARCH_VISION_API_BASE_URL` 覆盖预设。兼容 API 需要 HTTPS Base URL 和支持 `image_url` 的 Chat Completions 模型。Base URL 填到 API 根路径，程序会追加 `chat/completions`。智谱的 `glm-5.3-flash` 和 `glm-5.3-flashx` 支持看图，普通 `glm-5.3` 支持文字。 [DeepSeek 视觉文档](https://api-docs.deepseek.com/guides/vision/) · [GLM Flash 视觉文档](https://docs.bigmodel.cn/cn/guide/models/vlm/glm-5.3-flash) · [GLM-5.3 文档](https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3)

    .\.venv\Scripts\python.exe -X utf8 .\scripts\china_search.py analyze-video "C:\Videos\demo.mp4"
    .\.venv\Scripts\python.exe -X utf8 .\scripts\china_search.py analyze-video "C:\Videos\demo.mp4" --interval 2 --end 10 --max-frames 5 --focus "记录界面操作"

API 模式会把采样帧和识图提示发送给所配的服务商，报告记录实际 API 请求数。首次测试可以用 `--end` 截取短片段，或用 `--max-frames` 在取样超出预算时提前停止。

支持 MP4、MKV、MOV 和 WebM 等本地视频文件。时间是相对视频开头的取样时间。报告基于静态取样画面。

## 可选本地模型

需要完全离线识图时，先运行 `scripts/setup-local-video.ps1` 安装校验过的 llama.cpp 和 Qwen3-VL-2B-Instruct 权重，再给分析命令加 `--vision-backend local`，或在 `.env` 设置 `CHINA_SEARCH_VISION_BACKEND=local`。默认文件在项目的 `local-output/video-vision`。如需移动，可配置 `CHINA_SEARCH_VISION_DIR`，安装时用 `-InstallDir` 指向同一目录。多 GPU 机器可用 `CHINA_SEARCH_VISION_DEVICE` 指定设备。

## 把报告交给 ChatGPT

命令结束后会给出 `report_id`、`report.md` 和 `timeline.jsonl`。把报告 ID 发给当前私有 China Search，要求调用 `local_video_report`。ChatGPT 只收到摘要、代表章节和覆盖率。也可以直接粘贴报告中的文字。

B 站链接仍可通过 `bilibili_video_frames` 在对话里查看最多 4 个时间点。使用视觉 API 或本地模型逐帧分析时，输入是已保存在本机的视频文件。

[Qwen 官方模型](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF) · [llama.cpp 多模态文档](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md)
