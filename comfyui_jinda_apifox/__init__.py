import os
import io
import time
import uuid
import base64
import requests
import json
import re
from urllib.parse import urlparse
from typing import Any, Dict, Optional, Tuple

try:
    import torch
    import numpy as np
except Exception:
    torch = None
    np = None

from PIL import Image, ImageDraw, ImageFont

# ComfyUI helper path (available at runtime inside ComfyUI)
try:
    import folder_paths
except Exception:
    folder_paths = None


PLUGIN_SUBFOLDER = "apifox"
JsonDict = Dict[str, Any]
DEFAULT_SORA_SIZE = os.environ.get("SORA2_DEFAULT_SIZE", "720x1280")

# 可选：通过环境变量提供后端接口地址（不再依赖 JSON 文件）
ENDPOINT_T2I = os.environ.get("APIFOX_T2I_URL", "")
ENDPOINT_I2I = os.environ.get("APIFOX_I2I_URL", "")

# Sora2 视频接口（固定为 yijiarj 域名）
SORA2_BASE = "https://ai.yijiarj.cn"
# 支持通过环境变量覆盖视频端点（默认 https://ai.yijiarj.cn/v1/videos）
SORA2_VIDEOS_ENDPOINT = os.environ.get("SORA2_VIDEOS_URL", f"{SORA2_BASE}/v1/videos")

# 支持的 Sora2 模型（根据接口文档与截图）
SORA2_MODELS = [
    "sora-2",
    "sora-2-portrait",
    "sora-2-portrait-15s",
    "sora-2-landscape",
    "sora-2-landscape-15s",
    "sora-2-hd",
    "sora-2-yijia",
    "sora-2-15s-yijia",
]


def ensure_prompt_text(prompt: str) -> str:
    text = str(prompt or "").strip()
    if not text:
        raise RuntimeError("提示词为空，不能提交")
    return text


def comfy_output_dir() -> str:
    if folder_paths is not None:
        out_dir = folder_paths.get_output_directory()
    else:
        # fallback for development outside ComfyUI
        out_dir = os.path.join(os.getcwd(), "output")
    path = os.path.join(out_dir, PLUGIN_SUBFOLDER)
    os.makedirs(path, exist_ok=True)
    return path


def get_port() -> int:
    return int(os.environ.get("COMFYUI_PORT", "8188"))


def build_headers(api_key: str = "", json: bool = True) -> dict:
    headers = {
        "Accept": "application/json",
        "User-Agent": "ComfyUI-Jinda/1.0 (+ https://github.com/comfyui ) Python-requests",
    }
    if json:
        headers["Content-Type"] = "application/json"
    if api_key:
        # 主流做法：Bearer；同时兼容部分服务只识别 X-API-Key 的情况
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-API-Key"] = api_key
    return headers

def build_download_headers(api_key: str) -> dict:
    """下载视频专用 headers，不含 Content-Type 以避免部分网关 415 错误"""
    headers = {
        "Accept": "application/json",
        "User-Agent": "ComfyUI-Jinda/1.0 (+ https://github.com/comfyui ) Python-requests",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-API-Key"] = api_key
    return headers


def normalize_size(value: str) -> str:
    size = str(value or "").strip()
    return size or DEFAULT_SORA_SIZE


def infer_video_extension(url: str, default: str = "mp4") -> str:
    try:
        parsed = urlparse(url)
        path = parsed.path or ""
        if "." in path:
            ext = path.rsplit(".", 1)[1].split("/")[0]
            ext = ext.split("?")[0]
            ext = re.sub(r"[^a-zA-Z0-9]", "", ext)
            if 1 <= len(ext) <= 5:
                return ext.lower()
    except Exception:
        pass
    return default


def json_dumps_utf8(payload: Optional[JsonDict]) -> str:
    return json.dumps(payload or {}, ensure_ascii=False)


def get_status_url_from_response(data: JsonDict) -> str:
    if not isinstance(data, dict):
        return ""
    status_url = data.get("status_url")
    if isinstance(status_url, str):
        return status_url
    links = data.get("links")
    if isinstance(links, dict):
        linked = links.get("status")
        if isinstance(linked, str):
            return linked
    url_field = data.get("url")
    return url_field if isinstance(url_field, str) else ""


def submit_sora_job(
    api_key: str,
    *,
    payload: Optional[JsonDict] = None,
    files: Optional[dict] = None,
    timeout: int = 180,
    json_payload: bool = True,
) -> Tuple[str, str]:
    if files:
        headers = build_headers(api_key, json=False)
        data = payload or {}
    else:
        headers = build_headers(api_key, json=json_payload)
        data = json_dumps_utf8(payload)
    request_kwargs = {
        "headers": headers,
        "timeout": timeout,
    }
    if files:
        request_kwargs["data"] = data
        request_kwargs["files"] = files
    else:
        request_kwargs["data"] = data

    resp = requests.post(SORA2_VIDEOS_ENDPOINT, **request_kwargs)
    resp.raise_for_status()
    body = resp.json()
    vid = str(body.get("id") or body.get("video_id") or "")
    if not vid:
        raise RuntimeError(f"未返回任务ID: {body}")
    return vid, get_status_url_from_response(body)


def download_video_asset(prefer_url: str, api_key: str, filename_prefix: str) -> str:
    if not prefer_url:
        return ""
    try:
        resp = requests.get(prefer_url, headers=build_download_headers(api_key), timeout=300)
        resp.raise_for_status()
        ext = infer_video_extension(prefer_url)
        saved_path, _ = save_video(resp.content, prefix=filename_prefix, ext=ext)
        return saved_path
    except Exception as e:
        return f"下载失败: {safe_err(e, api_key)}"


def download_video_variants(
    raw_url: str,
    wm_url: str,
    api_key: str,
    filename_prefix: str,
) -> Tuple[str, str]:
    """Download no-watermark and watermark videos separately when available."""
    saved_raw = ""
    saved_wm = ""

    primary_target = raw_url or wm_url or ""
    if primary_target:
        try:
            print(f"[Sora2] 下载视频(优先无水印): {primary_target}")
        except Exception:
            pass
        saved_raw = download_video_asset(primary_target, api_key, filename_prefix)

    if wm_url:
        # Avoid duplicated download if both URLs are identical.
        if wm_url == primary_target and saved_raw:
            saved_wm = saved_raw
        else:
            try:
                print(f"[Sora2] 额外保存有水印版本: {wm_url}")
            except Exception:
                pass
            saved_wm = download_video_asset(wm_url, api_key, f"{filename_prefix}_wm")

    return saved_raw, saved_wm

def redact_key(text: str, api_key: str) -> str:
    """在错误信息中脱敏 API Key"""
    try:
        if api_key and isinstance(text, str) and api_key in text:
            return text.replace(api_key, "[REDACTED]")
        return text
    except Exception:
        return text

def safe_err(e: Exception, api_key: str) -> str:
    return redact_key(str(e), api_key)


def to_pil(image_tensor) -> Image.Image:
    # ComfyUI IMAGE tensor: shape [B,H,W,C], float32 in [0,1]
    if torch is None:
        raise RuntimeError("Torch not available for image conversion")
    if isinstance(image_tensor, torch.Tensor):
        arr = (image_tensor[0].cpu().numpy() * 255).astype("uint8")
    else:
        # already PIL or numpy
        if isinstance(image_tensor, Image.Image):
            return image_tensor.convert("RGB")
        arr = image_tensor
    return Image.fromarray(arr).convert("RGB")


def pil_to_tensor(img: Image.Image):
    if torch is None or np is None:
        # development fallback: return None
        return None
    arr = np.array(img).astype("float32") / 255.0
    t = torch.from_numpy(arr)[None, ...]
    return t

def image_to_base64_png(img: Image.Image) -> str:
    """将 PIL 图像编码为 PNG 格式 base64 字符串"""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def add_watermark(img: Image.Image, text: str = "© jindaniu", opacity: float = 0.6) -> Image.Image:
    wm = img.copy()
    draw = ImageDraw.Draw(wm)
    w, h = wm.size
    # font fallback
    try:
        font = ImageFont.truetype("arial.ttf", max(16, int(min(w, h) * 0.03)))
    except Exception:
        font = ImageFont.load_default()
    tw, th = draw.textsize(text, font=font)
    pad = int(min(w, h) * 0.02)
    x = w - tw - pad
    y = h - th - pad
    # semi-transparent black box
    box_pad = int(pad * 0.6)
    draw.rectangle([(x - box_pad, y - box_pad), (x + tw + box_pad, y + th + box_pad)], fill=(0, 0, 0, int(255 * opacity)))
    draw.text((x, y), text, fill=(255, 255, 255, int(255 * opacity)), font=font)
    return wm


def save_two_versions(img: Image.Image, prefix: str = "") -> Tuple[str, str, str, str]:
    out_dir = comfy_output_dir()
    ts = int(time.time())
    uid = uuid.uuid4().hex[:8]
    base = f"{ts}_{uid}"
    if prefix:
        base = f"{prefix}_{base}"
    plain_name = f"{base}.png"
    wm_name = f"{base}_wm.png"
    plain_path = os.path.join(out_dir, plain_name)
    wm_path = os.path.join(out_dir, wm_name)
    img.save(plain_path, format="PNG")
    add_watermark(img).save(wm_path, format="PNG")
    port = get_port()
    plain_url = f"http://127.0.0.1:{port}/view?filename={plain_name}&type=output&subfolder={PLUGIN_SUBFOLDER}"
    wm_url = f"http://127.0.0.1:{port}/view?filename={wm_name}&type=output&subfolder={PLUGIN_SUBFOLDER}"
    return plain_path, wm_path, plain_url, wm_url


def save_video(bytes_data: bytes, prefix: str = "", ext: str = "mp4") -> Tuple[str, str]:
    out_dir = comfy_output_dir()
    ts = int(time.time())
    uid = uuid.uuid4().hex[:8]
    base = f"{ts}_{uid}"
    if prefix:
        base = f"{prefix}_{base}"
    filename = f"{base}.{ext}"
    path = os.path.join(out_dir, filename)
    with open(path, "wb") as f:
        f.write(bytes_data)
    port = get_port()
    url = f"http://127.0.0.1:{port}/view?filename={filename}&type=output&subfolder={PLUGIN_SUBFOLDER}"
    return path, url


def parse_video_urls(status_json: dict) -> Tuple[str, str]:
    """返回 (with_watermark, no_watermark) 两个 URL。
    兼容多种 API 字段：url/urls/raw_url/no_watermark/download_url 等。
    对字符串做清洗：去除前后空白/反引号，并用正则提取第一个 http(s) 链接。
    """
    def clean_url(val: str) -> str:
        if not isinstance(val, str):
            return ""
        s = val.strip()
        # 去掉包裹的反引号或引号
        while s and s[0] in "`'\"":
            s = s[1:].lstrip()
        while s and s[-1] in "`'\"":
            s = s[:-1].rstrip()
        # 直接以 http 开头则使用
        if s.startswith("http://") or s.startswith("https://"):
            return s
        # 从字符串中提取第一个 URL 片段
        m = re.search(r"https?://[^\s'\"<>`]+", s)
        return m.group(0) if m else ""

    wm = None
    raw = None

    # 常见简单字段（可能含反引号/空格）
    if isinstance(status_json.get("url"), str):
        wm = clean_url(status_json["url"]) or wm
    if isinstance(status_json.get("raw_url"), str):
        raw = clean_url(status_json["raw_url"]) or raw

    # 复合字段结构
    urls = status_json.get("urls")
    if isinstance(urls, dict):
        cand_wm = urls.get("with_watermark") or urls.get("watermark") or urls.get("wm") or urls.get("url")
        cand_raw = urls.get("no_watermark") or urls.get("raw") or urls.get("original") or urls.get("download_url")
        if isinstance(cand_wm, str):
            u = clean_url(cand_wm)
            wm = wm or u
        if isinstance(cand_raw, str):
            u = clean_url(cand_raw)
            raw = raw or u

    # 其他可能命名（size 里偶尔直接给无水印地址，需检测为 URL 才使用）
    for k in ("no_watermark", "original_url", "source", "src", "download_url", "size"):
        v = status_json.get(k)
        if isinstance(v, str):
            u = clean_url(v)
            if u:
                raw = raw or u

    # 兜底：扫描所有字符串，正则提取 URL
    if not wm or not raw:
        all_urls = []
        def collect(obj):
            if isinstance(obj, dict):
                for vv in obj.values():
                    collect(vv)
            elif isinstance(obj, list):
                for vv in obj:
                    collect(vv)
            elif isinstance(obj, str):
                m = re.search(r"https?://[^\s'\"<>`]+", obj)
                if m:
                    all_urls.append(m.group(0))
        collect(status_json)
        # 去重
        seen = set()
        uniq = []
        for u in all_urls:
            if u not in seen:
                seen.add(u)
                uniq.append(u)
        # 选择逻辑
        raw_hint = [u for u in uniq if any(t in u.lower() for t in ("raw", "no", "original"))]
        wm_hint = [u for u in uniq if any(t in u.lower() for t in ("wm", "watermark"))]
        if not raw and raw_hint:
            raw = raw_hint[0]
        if not wm:
            if wm_hint:
                wm = wm_hint[0]
            elif uniq:
                wm = uniq[0]
                if not raw and len(uniq) > 1:
                    raw = uniq[1]

    # 最终兜底
    if not raw:
        raw = wm
    return wm or "", raw or ""


def poll_video_status(api_key: str, video_id: str, timeout_sec: int = 600, interval_sec: float = 2.0, status_url: str = None) -> dict:
    headers = build_headers(api_key)
    deadline = time.time() + timeout_sec
    last = None
    last_status = None
    last_progress = None
    # 允许使用服务返回的专用 status_url（可能携带签名或不同路径）
    base_url = status_url or f"{SORA2_VIDEOS_ENDPOINT}/{video_id}"
    def is_video_endpoint(u: str) -> bool:
        try:
            return "/videos/" in u
        except Exception:
            return False
    while time.time() < deadline:
        try:
            resp = requests.get(base_url, headers=headers, timeout=60)
            # 对 401/403 立即失败，避免误报为超时
            if resp.status_code in (401, 403):
                raise RuntimeError(
                    f"鉴权失败(HTTP {resp.status_code})，轮询地址: {base_url}"
                )
            if resp.status_code == 404:
                # 任务还未可读或尚未入库，稍后重试
                last = {"status": 404, "message": "not found yet"}
            else:
                resp.raise_for_status()
                j = resp.json()
                # 某些网关返回 200，但 body 内含 code=403/401/404 或 error/message，需即时失败
                body_code = j.get("code") or j.get("status_code") or j.get("http_status")
                body_err = (j.get("error") or j.get("message") or "").lower()
                if isinstance(body_code, int) and body_code in (401, 403):
                    raise RuntimeError(f"鉴权失败(code={body_code})，轮询地址: {base_url}，响应体: {j}")
                if isinstance(body_code, int) and body_code == 404:
                    last = {"status": 404, "message": "not found yet (body code)", "body": j}
                    time.sleep(interval_sec)
                    continue
                if any(t in body_err for t in ("forbidden", "unauthorized", "permission")):
                    raise RuntimeError(f"鉴权失败(body message)，轮询地址: {base_url}，响应体: {j}")

                # 两阶段轮询：若当前不是视频详情端点，但响应体里带有 video_id/links.video 等，则切换到 /v1/videos/{video_id}
                if not is_video_endpoint(base_url):
                    vid_hint = (
                        j.get("video_id")
                        or (j.get("video") or {}).get("id")
                        or (j.get("result") or {}).get("video_id")
                        or (j.get("links") or {}).get("video_id")
                    )
                    if vid_hint:
                        next_url = f"{SORA2_VIDEOS_ENDPOINT}/{vid_hint}"
                        print(f"[Sora2] 发现 video_id={vid_hint}，切换轮询地址为: {next_url}")
                        base_url = next_url
                        last = {"switch_to": next_url}
                        # 立即进入下一轮，无需等待完整间隔
                        time.sleep(0.1)
                        continue
                status = j.get("status")
                if status in ("completed", "success", "succeeded"):
                    return j
                if status in ("failed", "error"):
                    raise RuntimeError(f"视频任务失败: {j}")
                # 进度日志：仅在状态或进度变化时输出，避免刷屏
                prog = j.get("progress") or j.get("percentage") or j.get("percent")
                if status != last_status or prog != last_progress:
                    try:
                        msg = f"[Sora2] 状态: {status}"
                        if prog is not None:
                            msg += f"，进度: {prog}"
                        print(msg)
                    except Exception:
                        pass
                    last_status = status
                    last_progress = prog
                last = j
        except Exception as e:
            # 碰到鉴权相关直接抛出，避免等待超时
            msg = str(e).lower()
            if any(t in msg for t in ("鉴权失败", "unauthorized", "forbidden", "403", "401")):
                raise
            last = {"error": str(e)}
        time.sleep(interval_sec)
    if isinstance(last, dict):
        wm_tmp, raw_tmp = parse_video_urls(last)
        if wm_tmp or raw_tmp:
            try:
                print("[Sora2] 轮询超时但检测到可下载链接，返回最后状态供继续处理。")
            except Exception:
                pass
            return last
    raise RuntimeError(f"轮询超时，最后状态: {last}")


class Sora2TextToVideo:
    """文生视频：POST /v1/videos (JSON)，并轮询 GET /v1/videos/{id}，输出有/无水印链接与保存路径。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"default": "夏日阳光下的少女在花海中缓缓转身，高清梦幻写实风格", "multiline": True}),
                "model": (SORA2_MODELS, {"default": "sora-2-yijia"}),
                "api_key": ("STRING", {"default": "sk-xxxxx"}),
                "filename_prefix": ("STRING", {"default": "sora2_txt2vid"}),
            },
            "optional": {
                "status_url": ("STRING", {"default": ""}),
                "timeout_seconds": ("INT", {"default": 300}),
                "poll_interval_seconds": ("FLOAT", {"default": 5.0, "min": 0.5, "max": 600.0, "step": 0.5}),
            }
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "video_url_no_watermark",
        "video_url_with_watermark",
        "saved_path_with_watermark",
        "saved_path_no_watermark",
    )
    FUNCTION = "generate"
    CATEGORY = "Sora2/Video"

    def generate(self, prompt, model, api_key, filename_prefix, status_url="", timeout_seconds=300, poll_interval_seconds=5.0):
        prompt = ensure_prompt_text(prompt)
        payload = {"prompt": prompt, "model": model}
        try:
            vid, status_from_create = submit_sora_job(api_key, payload=payload)
        except Exception as e:
            raise RuntimeError(f"创建视频任务失败: {safe_err(e, api_key)}")

        print(f"[Sora2] 任务创建成功，id={vid}，开始轮询状态（最长{timeout_seconds}s）")
        status_final = status_url or status_from_create
        if status_final:
            print(f"[Sora2] 使用状态地址: {status_final}")
        status_json = poll_video_status(api_key, vid, timeout_sec=timeout_seconds, interval_sec=poll_interval_seconds, status_url=status_final)
        wm_url, raw_url = parse_video_urls(status_json)
        if not (wm_url or raw_url):
            try:
                print("[Sora2] 未解析到视频链接，响应体预览:", json.dumps(status_json, ensure_ascii=False)[:512])
            except Exception:
                pass
        saved_no_wm, saved_wm = download_video_variants(raw_url, wm_url, api_key, filename_prefix)
        return (raw_url or "", wm_url or "", saved_no_wm, saved_wm)


class Sora2ImageToVideo:
    """图生视频：POST /v1/videos (multipart/form-data)，并轮询 GET /v1/videos/{id}，输出有/无水印链接与保存路径。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"default": "镜头运动：45° 倾视角起步，以 15°/秒向正立面平移", "multiline": True}),
                "model": (SORA2_MODELS, {"default": "sora-2-yijia"}),
                "api_key": ("STRING", {"default": "sk-xxxxx"}),
                "filename_prefix": ("STRING", {"default": "sora2_img2vid"}),
            },
            "optional": {
                "image": ("IMAGE",),
                "image_url": ("STRING", {"default": ""}),
                "status_url": ("STRING", {"default": ""}),
                "timeout_seconds": ("INT", {"default": 300}),
                "poll_interval_seconds": ("FLOAT", {"default": 5.0, "min": 0.5, "max": 600.0, "step": 0.5}),
            }
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "video_url_no_watermark",
        "video_url_with_watermark",
        "saved_path_with_watermark",
        "saved_path_no_watermark",
    )
    FUNCTION = "generate"
    CATEGORY = "Sora2/Video"

    def generate(self, image=None, prompt="", model="", api_key="", filename_prefix="", image_url="", status_url="", timeout_seconds=300, poll_interval_seconds=5.0):
        prompt = ensure_prompt_text(prompt)
        size_value = normalize_size(None)
        base_payload = {"prompt": prompt, "model": model, "size": size_value}
        vid = ""
        status_from_create: Optional[str] = None
        first_error: Optional[str] = None

        image_url = (image_url or "").strip()
        if image_url.startswith("http"):
            json_payload = {**base_payload, "image_url": image_url}
            try:
                vid, status_from_create = submit_sora_job(api_key, payload=json_payload)
            except Exception as e:
                raise RuntimeError(f"创建图生视频任务失败: {safe_err(e, api_key)}")
        else:
            if image is None:
                raise RuntimeError("未提供图像输入，也未填写 image_url。请至少选择一种方式。")
            try:
                src = to_pil(image)
            except Exception as e:
                raise RuntimeError(f"图像处理失败: {safe_err(e, api_key)}")

            buf = io.BytesIO()
            src.save(buf, format="PNG")
            buf.seek(0)
            img_bytes = buf.getvalue()
            b64 = base64.b64encode(img_bytes).decode("utf-8")
            data_url = f"data:image/png;base64,{b64}"

            def file_tuple(field: str):
                return (f"{field}.png", io.BytesIO(img_bytes), "image/png")

            files = {
                "image": file_tuple("image"),
                "input_reference": file_tuple("input_reference"),
                "reference_image": file_tuple("reference_image"),
            }
            mp_data = {**base_payload, "image_base64": b64, "image_data_url": data_url}

            try:
                vid, status_from_create = submit_sora_job(
                    api_key, payload=mp_data, files=files, json_payload=False
                )
            except Exception as e:
                first_error = safe_err(e, api_key)

            if not vid:
                json_payload = {
                    **base_payload,
                    "image": data_url,
                    "image_base64": b64,
                    "input_reference": data_url,
                    "reference_image": data_url,
                }
                try:
                    vid, status_from_create = submit_sora_job(api_key, payload=json_payload)
                except Exception as e:
                    err_msg = f"创建图生视频任务失败: {safe_err(e, api_key)}"
                    if first_error:
                        err_msg += f"；先前 multipart 失败原因：{first_error}"
                    raise RuntimeError(err_msg)

        print(f"[Sora2] 图生视频任务创建成功，id={vid}，开始轮询（最长{timeout_seconds}s）")
        status_final = status_url or status_from_create
        if status_final:
            print(f"[Sora2] 使用状态地址: {status_final}")
        status_json = poll_video_status(api_key, vid, timeout_sec=timeout_seconds, interval_sec=poll_interval_seconds, status_url=status_final)
        wm_url, raw_url = parse_video_urls(status_json)
        if not (wm_url or raw_url):
            try:
                print("[Sora2] 未解析到视频链接，响应体预览:", json.dumps(status_json, ensure_ascii=False)[:512])
            except Exception:
                pass
        saved_no_wm, saved_wm = download_video_variants(raw_url, wm_url, api_key, filename_prefix)
        return (raw_url or "", wm_url or "", saved_no_wm, saved_wm)


class Sora2VideoUnified:
    """统一节点：可通过模式选择文生视频或图生视频。"""

    @classmethod
    def INPUT_TYPES(cls):
        base_required = {
            "mode": (["text", "image"], {"default": "text"}),
            "prompt": ("STRING", {"default": "高清梦幻写实风格", "multiline": True}),
            "model": (SORA2_MODELS, {"default": "sora-2-yijia"}),
            "api_key": ("STRING", {"default": "sk-xxxxx"}),
            "filename_prefix": ("STRING", {"default": "sora2_video"}),
        }
        base_optional = {
            "image": ("IMAGE",),
            "status_url": ("STRING", {"default": ""}),
            "timeout_seconds": ("INT", {"default": 300}),
            "poll_interval_seconds": ("FLOAT", {"default": 5.0, "min": 0.5, "max": 600.0, "step": 0.5}),
        }
        return {"required": base_required, "optional": base_optional}

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "video_url_no_watermark",
        "video_url_with_watermark",
        "saved_path_with_watermark",
        "saved_path_no_watermark",
    )
    FUNCTION = "generate"
    CATEGORY = "Sora2/Video"

    def generate(
        self,
        mode,
        prompt,
        model,
        api_key,
        filename_prefix,
        image=None,
        status_url="",
        timeout_seconds=300,
        poll_interval_seconds=5.0,
    ):
        mode = (mode or "text").lower()
        if mode == "image":
            if image is None:
                raise RuntimeError("图生视频模式必须提供 image 输入。")
            node = Sora2ImageToVideo()
            return node.generate(
                image,
                prompt,
                model,
                api_key,
                filename_prefix,
                status_url=status_url,
                timeout_seconds=timeout_seconds,
                poll_interval_seconds=poll_interval_seconds,
            )
        # 默认走文生视频
        node = Sora2TextToVideo()
        return node.generate(
            prompt,
            model,
            api_key,
            filename_prefix,
            status_url=status_url,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )


def decode_image_from_response(resp: requests.Response) -> Image.Image:
    # try JSON first
    content = resp.content
    try:
        j = resp.json()
        # data URL or base64 field
        if "image" in j and isinstance(j["image"], str):
            s = j["image"]
            if "," in s:
                s = s.split(",", 1)[1]
            img_bytes = base64.b64decode(s)
            return Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if "image_base64" in j and isinstance(j["image_base64"], str):
            s = j["image_base64"]
            img_bytes = base64.b64decode(s)
            return Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if "image_url" in j and isinstance(j["image_url"], str):
            url = j["image_url"]
            r = requests.get(url, timeout=60)
            r.raise_for_status()
            return Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:
        pass
    # fallback: treat as binary image
    try:
        return Image.open(io.BytesIO(content)).convert("RGB")
    except Exception as e:
        raise RuntimeError(f"无法解析图片响应: {e}")
class ApifoxTextToImage:
    """文生图：调用配置的 Apifox T2I 接口，返回生成图像与下载链接（无水印/有水印）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"default": "jindaniu mascot, smiling, thumbs up"}),
                "width": ("INT", {"default": 512, "min": 64, "max": 2048, "step": 64}),
                "height": ("INT", {"default": 512, "min": 64, "max": 2048, "step": 64}),
                "steps": ("INT", {"default": 20, "min": 1, "max": 200}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 2 ** 31 - 1}),
                "guidance": ("FLOAT", {"default": 7.5, "min": 0.0, "max": 50.0, "step": 0.1}),
                "api_key": ("STRING", {"default": ""}),
                "filename_prefix": ("STRING", {"default": "apifox_t2i"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("image", "url_with_watermark", "url_no_watermark", "saved_path")
    FUNCTION = "generate"
    CATEGORY = "Jinda/Apifox"

    def generate(self, prompt, width, height, steps, seed, guidance, api_key, filename_prefix):
        prompt = ensure_prompt_text(prompt)
        dry = os.environ.get("APIFOX_DRY_RUN", "0") == "1"
        if dry:
            img = Image.new("RGB", (width, height), (240, 240, 240))
            draw = ImageDraw.Draw(img)
            msg = f"DRY RUN\nT2I\n{prompt[:64]}"
            draw.text((10, 10), msg, fill=(0, 0, 0))
        else:
            url = ENDPOINT_T2I
            if not url:
                raise RuntimeError("未配置后端 T2I 接口地址。请设置环境变量 APIFOX_T2I_URL 或在代码常量 ENDPOINT_T2I 中填入。")
            payload = {
                "prompt": prompt,
                "width": width,
                "height": height,
                "steps": steps,
                "seed": seed,
                "guidance": guidance,
            }
            headers = build_headers(api_key)
            last_err = None
            for i in range(3):
                try:
                    resp = requests.post(url, json=payload, headers=headers, timeout=120)
                    resp.raise_for_status()
                    img = decode_image_from_response(resp)
                    break
                except Exception as e:
                    last_err = e
                    time.sleep(1.5 * (i + 1))
            if last_err and 'img' not in locals():
                raise RuntimeError(f"T2I 调用失败: {last_err}")

        plain_path, wm_path, plain_url, wm_url = save_two_versions(img, prefix=filename_prefix)
        tensor = pil_to_tensor(img)
        # 输出顺序：有水印链接、无水印链接、保存路径（无水印）
        return (tensor, wm_url, plain_url, plain_path)


class ApifoxImageToImage:
    """图生图：调用配置的 Apifox I2I 接口，从输入图像和提示生成新图像，并返回下载链接（无水印/有水印）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE", {}),
                "prompt": ("STRING", {"default": "enhance style, keep character"}),
                "strength": ("FLOAT", {"default": 0.6, "min": 0.0, "max": 1.0, "step": 0.05}),
                "api_key": ("STRING", {"default": ""}),
                "filename_prefix": ("STRING", {"default": "apifox_i2i"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("image", "url_with_watermark", "url_no_watermark", "saved_path")
    FUNCTION = "transform"
    CATEGORY = "Jinda/Apifox"

    def transform(self, image, prompt, strength, api_key, filename_prefix):
        prompt = ensure_prompt_text(prompt)
        src = to_pil(image)
        dry = os.environ.get("APIFOX_DRY_RUN", "0") == "1"
        if dry:
            img = add_watermark(src)
        else:
            url = ENDPOINT_I2I
            if not url:
                raise RuntimeError("未配置后端 I2I 接口地址。请设置环境变量 APIFOX_I2I_URL 或在代码常量 ENDPOINT_I2I 中填入。")
            b64 = image_to_base64_png(src)
            payload = {
                "prompt": prompt,
                "image": b64,
                "strength": strength,
            }
            headers = build_headers(api_key)
            last_err = None
            for i in range(3):
                try:
                    resp = requests.post(url, json=payload, headers=headers, timeout=120)
                    resp.raise_for_status()
                    img = decode_image_from_response(resp)
                    break
                except Exception as e:
                    last_err = e
                    time.sleep(1.5 * (i + 1))
            if last_err and 'img' not in locals():
                raise RuntimeError(f"I2I 调用失败: {last_err}")

        plain_path, wm_path, plain_url, wm_url = save_two_versions(img, prefix=filename_prefix)
        tensor = pil_to_tensor(img)
        return (tensor, wm_url, plain_url, plain_path)


NODE_CLASS_MAPPINGS = {
    "ApifoxTextToImage": ApifoxTextToImage,
    "ApifoxImageToImage": ApifoxImageToImage,
    "Sora2TextToVideo": Sora2TextToVideo,
    "Sora2ImageToVideo": Sora2ImageToVideo,
    "Sora2VideoUnified": Sora2VideoUnified,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "ApifoxTextToImage": "Apifox Text to Image (T2I)",
    "ApifoxImageToImage": "Apifox Image to Image (I2I)",
    "Sora2TextToVideo": "Sora2 文生视频",
    "Sora2ImageToVideo": "Sora2 图生视频",
    "Sora2VideoUnified": "Sora2 文/图生视频 (切换)",
}
