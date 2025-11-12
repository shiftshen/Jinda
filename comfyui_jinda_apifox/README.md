# comfyui_jinda_apifox 插件使用说明（简化版）

本插件提供两个节点：`Sora2TextToVideo`（文生视频）与 `Sora2ImageToVideo`（图生视频）。我们已移除 `timeout_seconds` 的 min/max 校验，并删除 `size` 参数以避免混淆。

## 安装

- 将 `comfyui_jinda_apifox` 文件夹放入你的 `ComfyUI/custom_nodes/`。
- 重启 ComfyUI。

## 节点与参数

- 通用参数：
  - `model`: 选择一个 Sora2 模型（默认 `sora-2-yijia`）。
  - `api_key`: 服务端 API Key。
  - `filename_prefix`: 下载保存的文件名前缀。
  - `status_url`: （可选）服务端返回的任务查询地址。
  - `timeout_seconds`: 轮询总时长（秒），无范围限制。
  - `poll_interval_seconds`: 轮询间隔（秒），默认 5.0。

- `Sora2TextToVideo`: 输入 `prompt`。
- `Sora2ImageToVideo`: 输入 `image` 与 `prompt`。

## 使用

1. 拖入节点，填好参数。
2. 运行后自动创建任务并轮询状态。
3. 完成后返回 `video_url_with_watermark`、`video_url_no_watermark` 和本地 `saved_path`。

## 常见问题

- 如果仍出现 `Value X smaller than min of 30: timeout_seconds`，说明旧节点仍在缓存。请完全重启 ComfyUI，并删除旧节点重新拖入。
- 下载错误 415：我们已避免发送 `Content-Type`；若仍失败请检查你的授权方式。

## 目录结构（示例）

```
comfyui_jinda_apifox/
├── __init__.py
└── README.md
```

如需更多完整说明，请阅读项目根目录的 `README.md`。