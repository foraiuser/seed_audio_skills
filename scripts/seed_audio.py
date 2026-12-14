#!/usr/bin/env python3
"""Seed Audio 1.5 音频生成 CLI（火山引擎 豆包语音，纯标准库实现）。

功能：
    config    保存 / 查看 API Key（存到 ~/.trae/state/seed-audio/config.json）
    generate  一条 prompt 生成完整声音场景：对白 / 音效 / 环境声 / 配乐，同步返回并落地

音频创作是同步接口（不像视频要轮询）：一次请求，几秒~几十秒后直接返回音频（base64 和/或临时 URL）。

参考素材：
    --speaker    预置/复刻音色 ID（可重复，最多 3 个，计入参考数）
    --audio      参考音频文件（本地路径，自动转 base64；≤30s、≤10MB，最多 3 个）
    --audio-url  参考音频 URL（公网可达，最多 3 个）
    --image      参考图（本地路径，自动转 base64；定义音色特征，与音频参考互斥）
    --image-url  参考图 URL（与音频参考互斥）
在 prompt 里用 @音频1 / @音频2 / @音频3 引用参考音频（按加入顺序编号）。

依赖：仅 Python 标准库。API Key 从配置文件或环境变量读取。
"""

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import uuid
import urllib.request
import urllib.error
import urllib.parse

DEFAULT_BASE_URL = "https://openspeech.bytedance.com"
DEFAULT_CREATE_PATH = "/api/v3/tts/create"
DEFAULT_TTS_PATH = "/api/v3/tts/unidirectional"
DEFAULT_MODEL = "seed-audio-1.5"
AVAILABLE_MODELS = ("seed-audio-1.5", "seed-audio-1.0")
DEFAULT_DIALECT_SPEAKER = "zh_female_vv_uranus_bigtts"

MAX_TEXT_PROMPT_CHARS = 3000
MAX_REFERENCE_BYTES = 10 * 1024 * 1024
MAX_AUDIO_REFS = 3
MAX_AUDIO_REFERENCE_SECONDS = 30
VALID_SAMPLE_RATES = {8000, 16000, 24000, 32000, 44100, 48000}
SUPPORTED_LANGUAGES = [
    "中文", "英文", "日语", "韩语", "墨西哥-西班牙语", "西班牙语", "德语",
    "法语", "巴西-葡萄牙语", "泰语", "越南语", "马来语", "菲律宾语",
    "意大利语", "俄语", "荷兰语", "波兰语", "土耳其语",
]
DIALECTS = {
    "dongbei": "东北话",
    "shaanxi": "陕西话",
    "sichuan": "四川话",
}
DIALECT_ALIASES = {
    "东北": "dongbei",
    "东北话": "dongbei",
    "dongbei": "dongbei",
    "陕西": "shaanxi",
    "陕西话": "shaanxi",
    "shaanxi": "shaanxi",
    "四川": "sichuan",
    "四川话": "sichuan",
    "sichuan": "sichuan",
}

ALLOWED_AUDIO_SUFFIXES = {".wav", ".mp3", ".pcm", ".ogg", ".opus", ".ogg_opus"}
ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICES_TSV = os.path.join(SKILL_DIR, "references", "voices.tsv")

STATE_DIR = os.path.join(
    os.environ.get("TRAE_STATE_HOME", os.path.expanduser("~/.trae/state")),
    "seed-audio",
)
CONFIG_PATH = os.path.join(STATE_DIR, "config.json")


# --------------------------------------------------------------------------- #
# 配置管理
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_config(cfg: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.chmod(CONFIG_PATH, 0o600)


def find_api_key(cli_key=None):
    return (
        cli_key
        or os.environ.get("SEED_AUDIO_API_KEY")
        or os.environ.get("SPEECH_API_KEY")
        or load_config().get("api_key")
    )


def get_api_key(cli_key=None) -> str:
    key = find_api_key(cli_key)
    if not key:
        sys.exit(
            "❌ 未配置 API Key。请先运行：\n"
            "   python3 seed_audio.py config --api-key <你的语音技术 API Key>\n"
            "   或设置环境变量 SEED_AUDIO_API_KEY / SPEECH_API_KEY。\n"
            "   获取地址：https://console.volcengine.com/speech/app （语音技术控制台）\n"
            "   注意：这是「语音技术/豆包语音」的 Key，不是方舟 Ark 的 ARK_API_KEY。"
        )
    return key


def get_legacy_credentials(cli_app_id=None, cli_access_key=None):
    cfg = load_config()
    app_id = (
        cli_app_id
        or os.environ.get("SEED_AUDIO_APP_ID")
        or cfg.get("app_id")
    )
    access_key = (
        cli_access_key
        or os.environ.get("SEED_AUDIO_ACCESS_KEY")
        or cfg.get("access_key")
    )
    if bool(app_id) != bool(access_key):
        sys.exit("❌ 旧版鉴权必须同时提供 App ID 和 Access Key。")
    return app_id, access_key


def get_setting(cli_val, cfg_key, env_name, default):
    if cli_val:
        return cli_val
    env_val = os.environ.get(env_name)
    if env_val:
        return env_val
    cfg_val = load_config().get(cfg_key)
    if cfg_val:
        return cfg_val
    return default


# --------------------------------------------------------------------------- #
# HTTP（标准库）
# --------------------------------------------------------------------------- #
def _endpoint(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def call_create(payload: dict, api_key: str, base_url: str, path: str,
                resource_id=None, insecure: bool = True, timeout: int = 300,
                app_id=None, access_key=None) -> tuple:
    request_id = str(uuid.uuid4())
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "X-Api-Request-Id": request_id,
        "Content-Type": "application/json",
    }
    if api_key:
        headers["X-Api-Key"] = api_key
    elif app_id and access_key:
        headers["X-Api-App-Id"] = app_id
        headers["X-Api-Access-Key"] = access_key
    else:
        sys.exit("❌ 缺少鉴权信息：需要 API Key，或旧版 App ID + Access Key。")
    if resource_id:
        headers["X-Api-Resource-Id"] = resource_id
    req = urllib.request.Request(_endpoint(base_url, path), data=body,
                                 headers=headers, method="POST")
    ctx = ssl._create_unverified_context() if insecure else None
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            response_meta = {
                "request_id": request_id,
                "log_id": resp.headers.get("X-Tt-Logid"),
                "http_status": getattr(resp, "status", 200),
            }
            return result, response_meta
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        sys.exit(f"❌ HTTP {e.code} 请求失败：{detail}")
    except urllib.error.URLError as e:
        msg = str(e.reason)
        hint = "（可去掉 --secure 用默认的 --insecure 重试）" if "CERTIFICATE_VERIFY_FAILED" in msg else ""
        sys.exit(f"❌ 网络错误：{msg} {hint}")


def _download(url: str, out_path: str, insecure: bool = True, timeout: int = 300) -> None:
    ctx = ssl._create_unverified_context() if insecure else None
    with urllib.request.urlopen(url, context=ctx, timeout=timeout) as resp, \
            open(out_path, "wb") as f:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)


def call_tts_stream(payload: dict, api_key: str, base_url: str,
                    resource_id: str, insecure: bool, timeout: int,
                    out_path: str) -> dict:
    """豆包 TTS 2.0 单向流式 HTTP；响应为每行一个 JSON 音频块。"""
    request_id = str(uuid.uuid4())
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "X-Api-Key": api_key,
        "X-Api-Resource-Id": resource_id,
        "X-Api-Request-Id": request_id,
        "X-Control-Require-Usage-Tokens-Return": "*",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(
        _endpoint(base_url, DEFAULT_TTS_PATH),
        data=body,
        headers=headers,
        method="POST",
    )
    ctx = ssl._create_unverified_context() if insecure else None
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    last = {}
    usage = {}
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp, \
                open(out_path, "wb") as output:
            log_id = resp.headers.get("X-Tt-Logid")
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                last = event
                code = event.get("code")
                if code not in (None, 0, 20000000):
                    sys.exit(
                        f"❌ 方言 TTS 失败 code={code} "
                        f"message={event.get('message')}"
                    )
                audio_b64 = event.get("data")
                if audio_b64:
                    try:
                        output.write(base64.b64decode(audio_b64))
                    except (ValueError, binascii.Error) as exc:
                        sys.exit(f"❌ 方言 TTS 返回无效音频 Base64：{exc}")
                if event.get("usage"):
                    usage = event["usage"]
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        sys.exit(f"❌ HTTP {e.code} 方言 TTS 请求失败：{detail}")
    except urllib.error.URLError as e:
        sys.exit(f"❌ 方言 TTS 网络错误：{e.reason}")
    if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        sys.exit(f"❌ 方言 TTS 未返回音频。最后响应：{last}")
    return {
        "request_id": request_id,
        "log_id": log_id,
        "usage": usage,
        "last_response": last,
    }


# --------------------------------------------------------------------------- #
# 参考素材
# --------------------------------------------------------------------------- #
def _media_duration(path: str):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", path,
        ],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def _validate_url(url: str, kind: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        sys.exit(f"❌ 参考{kind} URL 必须是有效的 http(s) 地址：{url}")


def _validate_local(path: str, kind: str) -> None:
    if not os.path.isfile(path):
        sys.exit(f"❌ 参考{kind}文件不存在：{path}")
    ext = os.path.splitext(path)[1].lower()
    allowed = ALLOWED_AUDIO_SUFFIXES if kind == "音频" else ALLOWED_IMAGE_SUFFIXES
    allowed_text = "wav/mp3/pcm/ogg_opus" if kind == "音频" else "jpeg/png/webp"
    if ext not in allowed:
        sys.exit(f"❌ 不支持的参考{kind}格式：{os.path.basename(path)}，仅支持 {allowed_text}")
    if os.path.getsize(path) > MAX_REFERENCE_BYTES:
        sys.exit(f"❌ 参考{kind}超过 10MB：{path}")
    if kind == "音频":
        duration = _media_duration(path)
        if duration is not None and duration > MAX_AUDIO_REFERENCE_SECONDS:
            sys.exit(
                f"❌ 参考音频最长 {MAX_AUDIO_REFERENCE_SECONDS} 秒，"
                f"当前 {duration:.2f} 秒：{path}"
            )


def _b64_file(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def _validate_speaker_id(speaker: str) -> None:
    if not speaker:
        return
    if speaker.endswith("_bigtts") and not speaker.endswith("_uranus_bigtts"):
        sys.exit(
            "❌ Seed Audio 的 --speaker 只支持豆包语音合成模型 2.0 音色"
            "（voice_type 以 _uranus_bigtts 结尾）或声音复刻音色 ID（如 S_xxx）。\n"
            f"   当前传入的是 1.0/非 2.0 音色：{speaker}\n"
            "   可先运行：python3 scripts/seed_audio.py voices --query 关键词"
        )


def _parse_ordered_reference(value: str) -> dict:
    kind, separator, content = value.partition(":")
    if not separator or not content:
        sys.exit(
            f"❌ --reference 格式错误：{value}\n"
            "   使用 speaker:<音色ID> / audio:<本地路径> / url:<音频URL>"
        )
    if kind == "speaker":
        _validate_speaker_id(content)
        return {"speaker": content}
    if kind == "audio":
        _validate_local(content, "音频")
        return {"audio_data": _b64_file(content)}
    if kind == "url":
        _validate_url(content, "音频")
        return {"audio_url": content}
    sys.exit(f"❌ 未知参考类型：{kind}，仅支持 speaker/audio/url")


def build_references(speakers, audio_files, audio_urls, image, image_url,
                     ordered_references=None) -> list:
    refs = []
    if ordered_references:
        if speakers or audio_files or audio_urls:
            sys.exit(
                "❌ --reference 不能与 --speaker/--audio/--audio-url 混用；"
                "需要精确顺序时统一使用 --reference。"
            )
        refs.extend(_parse_ordered_reference(value) for value in ordered_references)
    for sp in speakers or []:
        _validate_speaker_id(sp)
        refs.append({"speaker": sp})
    for url in audio_urls or []:
        _validate_url(url, "音频")
        refs.append({"audio_url": url})
    for p in audio_files or []:
        _validate_local(p, "音频")
        refs.append({"audio_data": _b64_file(p)})
    if image_url:
        _validate_url(image_url, "图片")
        refs.append({"image_url": image_url})
    if image:
        _validate_local(image, "图片")
        refs.append({"image_data": _b64_file(image)})

    audio_like = [r for r in refs if {"speaker", "audio_url", "audio_data"} & set(r)]
    image_like = [r for r in refs if {"image_url", "image_data"} & set(r)]
    if audio_like and image_like:
        sys.exit("❌ 参考图不能与音频/音色参考同时使用（二者互斥）。")
    if len(audio_like) > MAX_AUDIO_REFS:
        sys.exit(f"❌ 音频/音色参考最多 {MAX_AUDIO_REFS} 个（含 --speaker）。")
    if len(image_like) > 1:
        sys.exit("❌ 参考图最多 1 张。")
    return refs


# --------------------------------------------------------------------------- #
# 预置音色列表（本地搜索）
# --------------------------------------------------------------------------- #
def load_voices() -> list:
    if not os.path.isfile(VOICES_TSV):
        sys.exit(f"❌ 找不到音色列表：{VOICES_TSV}")
    rows = []
    with open(VOICES_TSV, "r", encoding="utf-8-sig") as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            cells = line.split("\t")
            cells += [""] * (len(header) - len(cells))
            rows.append(dict(zip(header, cells)))
    return rows


def cmd_voices(args) -> None:
    rows = load_voices()
    # --query：所有关键词都要命中（AND），跨全部字段模糊匹配
    if args.query:
        for kw in args.query:
            kw = kw.lower()
            rows = [r for r in rows if kw in "\t".join(r.values()).lower()]
    if args.gender:
        rows = [r for r in rows if args.gender in r.get("gender", "")]
    if args.scene:
        rows = [r for r in rows if args.scene in r.get("scene", "")]
    if args.lang:
        rows = [r for r in rows if args.lang in r.get("language", "")]

    total = len(rows)
    rows = rows[: args.limit]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("（无匹配音色，换个关键词试试；不带参数可列出全部）")
        return

    import unicodedata

    def w(s: str) -> int:  # 显示宽度：CJK/全角算 2
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)

    def pad(s: str, width: int) -> str:
        return s + " " * max(1, width - w(s))

    print(f"匹配 {total} 个音色" + (f"，显示前 {len(rows)}：" if total > len(rows) else "："))
    print(pad("voice_type", 44) + pad("名称", 18) + pad("性别", 6)
          + pad("场景", 16) + pad("语种", 14) + "标签")
    print("-" * 120)
    for r in rows:
        print(pad(r["voice_type"], 44) + pad(r.get("name", ""), 18)
              + pad(r.get("gender", ""), 6) + pad(r.get("scene", ""), 16)
              + pad(r.get("language", ""), 14) + r.get("tags", ""))
    print(f"\n用法：generate --prompt \"用 @音频1 的音色…\" --speaker <voice_type>")
    print("完整/最新列表见 https://www.volcengine.com/docs/6561/1257544")


def cmd_capabilities(args) -> None:
    capabilities = {
        "model": DEFAULT_MODEL,
        "available_models": list(AVAILABLE_MODELS),
        "endpoint": _endpoint(DEFAULT_BASE_URL, DEFAULT_CREATE_PATH),
        "protocol": "HTTP 非流式，同步返回",
        "max_output_seconds": 120,
        "max_prompt_characters": MAX_TEXT_PROMPT_CHARS,
        "modes": [
            "纯文本生成",
            "文本 + 最多 3 条参考音频/音色",
            "文本 + 1 张参考图片",
        ],
        "content": ["语音/对白", "音效", "环境声", "配乐", "完整声音场景"],
        "timeline_control": "可在 text_prompt 中用自然语言描述总时长和具体进场时间",
        "languages": SUPPORTED_LANGUAGES,
        "reference_audio": {
            "count": "最多 3 条，speaker/audio_data/audio_url 每条互斥",
            "duration": "每条最长 30 秒",
            "size": "每条不超过 10MB",
            "formats": ["wav", "mp3", "pcm", "ogg_opus"],
        },
        "reference_image": {
            "count": "最多 1 张，与音频/音色参考互斥",
            "size": "不超过 10MB",
            "formats": ["jpeg", "png", "webp"],
        },
        "outputs": {
            "formats": ["wav", "mp3", "pcm", "ogg_opus"],
            "sample_rates": sorted(VALID_SAMPLE_RATES),
            "subtitle": "可返回文本、句级和词级毫秒时间戳",
            "watermark": ["显式节奏水印", "隐式 AIGC 元数据"],
        },
        "voice_selection": [
            "自然语言描述音色",
            "豆包语音合成模型 2.0 预置音色 speaker",
            "声音复刻音色 speaker",
            "本地/远端参考音频",
            "参考图片定义音色特征",
        ],
        "billing_duration_field": "original_duration",
        "temporary_url_ttl": "2 小时",
        "official_doc": "https://docs.volcengine.com/docs/6561/2550782?lang=zh",
    }
    if args.json:
        print(json.dumps(capabilities, ensure_ascii=False, indent=2))
        return
    print(f"Seed Audio 能力（默认模型 {DEFAULT_MODEL}）")
    print("- 完整声音场景：对白、音效、环境声、配乐一次生成")
    print("- 三种模式：纯文本 / 参考音频或音色 / 参考图片")
    print("- 18 种语言；自然语言时间轴控制；最长 120 秒")
    print("- 参考音频最多 3 条，每条 ≤30 秒、≤10MB")
    print("- 参考图片最多 1 张，与音频参考互斥")
    print("- 输出 wav/mp3/pcm/ogg_opus，可返回句级和词级字幕")
    print("- 支持语速、音量、音调、显式水印和隐式 AIGC 元数据")
    print("\n用 --json 查看结构化完整清单。")


def cmd_dialects(args) -> None:
    rows = [
        {
            "dialect": dialect,
            "name": name,
            "required_speaker": DEFAULT_DIALECT_SPEAKER,
            "api": "豆包 TTS 2.0 /api/v3/tts/unidirectional",
        }
        for dialect, name in DIALECTS.items()
    ]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print("可控方言（官方 explicit_dialect）：")
    for row in rows:
        print(
            f"- {row['name']} ({row['dialect']})："
            f"speaker={row['required_speaker']}"
        )
    print(
        "\n注意：河南话和粤语不在 explicit_dialect 支持列表；"
        "复刻音色也不能通过提示词可靠切换方言。"
    )


def cmd_dialect(args) -> None:
    dialect = DIALECT_ALIASES.get(args.dialect)
    if not dialect:
        sys.exit(
            "❌ 当前官方 explicit_dialect 仅支持："
            "东北话(dongbei)、陕西话(shaanxi)、四川话(sichuan)。"
        )
    text = args.text
    if args.text_file:
        if args.text:
            sys.exit("❌ --text 和 --text-file 互斥。")
        try:
            with open(args.text_file, "r", encoding="utf-8-sig") as f:
                text = f.read().strip()
        except OSError as exc:
            sys.exit(f"❌ 无法读取文本文件：{exc}")
    text = (text or "").strip()
    if not text:
        sys.exit("❌ 缺少文本，请使用 --text 或 --text-file。")
    speaker = args.speaker or DEFAULT_DIALECT_SPEAKER
    if speaker.startswith("S_") or speaker.startswith("Model_storage_"):
        sys.exit(
            "❌ explicit_dialect 不支持任意复刻音色。"
            f"{DIALECTS[dialect]}请使用官方支持方言的 "
            f"{DEFAULT_DIALECT_SPEAKER}。"
        )
    if dialect in DIALECTS and speaker != DEFAULT_DIALECT_SPEAKER:
        sys.exit(
            f"❌ 当前内置验证中，{DIALECTS[dialect]}只使用 "
            f"{DEFAULT_DIALECT_SPEAKER}；不要用 {speaker}。"
        )
    additions = {
        "explicit_language": "zh-cn",
        "explicit_dialect": dialect,
    }
    payload = {
        "req_params": {
            "text": text,
            "speaker": speaker,
            "audio_params": {
                "format": args.format,
                "sample_rate": args.sample_rate,
                "speech_rate": args.speech_rate,
                "loudness_rate": args.loudness_rate,
            },
            "additions": json.dumps(additions, ensure_ascii=False),
        }
    }
    if not -50 <= args.speech_rate <= 100:
        sys.exit("❌ --speech-rate 必须在 -50～100。")
    if not -50 <= args.loudness_rate <= 100:
        sys.exit("❌ --loudness-rate 必须在 -50～100。")
    extension = "ogg" if args.format == "ogg_opus" else args.format
    if args.output and (
        os.path.isabs(args.output)
        or os.sep in args.output
        or (os.altsep and os.altsep in args.output)
    ):
        out_path = os.path.expanduser(args.output)
    else:
        filename = args.output or (
            f"seed_audio_{dialect}_{time.strftime('%Y%m%d_%H%M%S')}.{extension}"
        )
        out_dir = get_setting(
            args.output_dir, "output_dir", "SEED_AUDIO_OUTPUT_DIR", ""
        )
        out_path = (
            os.path.join(os.path.expanduser(out_dir), filename)
            if out_dir else filename
        )
    if args.dry_run:
        print(json.dumps({
            "base_url": get_setting(
                args.base_url, "base_url", "SEED_AUDIO_BASE_URL", DEFAULT_BASE_URL
            ),
            "path": DEFAULT_TTS_PATH,
            "resource_id": "seed-tts-2.0",
            "payload": payload,
            "output": out_path,
        }, ensure_ascii=False, indent=2))
        return
    api_key = get_api_key(args.api_key)
    base_url = get_setting(
        args.base_url, "base_url", "SEED_AUDIO_BASE_URL", DEFAULT_BASE_URL
    )
    print(
        f"🗣️  方言 TTS | {DIALECTS[dialect]} | "
        f"speaker={speaker} | format={args.format}",
        flush=True,
    )
    result = call_tts_stream(
        payload, api_key, base_url, "seed-tts-2.0",
        args.insecure, args.timeout, out_path,
    )
    print(f"✅ 已保存：{out_path}")
    if result.get("usage"):
        print(f"计费字符：{result['usage']}")
    if result.get("log_id"):
        print(f"X-Tt-Logid: {result['log_id']}")


# --------------------------------------------------------------------------- #
# 组装请求体
# --------------------------------------------------------------------------- #
def build_payload(args) -> dict:
    if args.model not in AVAILABLE_MODELS:
        print(f"⚠️ 未登记的模型 ID：{args.model}；已登记：{', '.join(AVAILABLE_MODELS)}。仍按原样发送。",
              file=sys.stderr)
    if args.prompt and args.prompt_file:
        sys.exit("❌ --prompt 和 --prompt-file 互斥，只能提供一个。")
    prompt = args.prompt
    if args.prompt_file:
        try:
            with open(args.prompt_file, "r", encoding="utf-8-sig") as f:
                prompt = f.read().strip()
        except OSError as e:
            sys.exit(f"❌ 无法读取 prompt 文件：{e}")
    prompt = (prompt or "").strip()
    if not prompt:
        sys.exit("❌ 缺少提示词，请用 --prompt 或 --prompt-file 提供。")
    if args.strict_tts:
        prompt = f"请严格只朗读以下文本，不要续写、不要改写、不要添加任何内容：\n“{prompt}”"
    if len(prompt) > MAX_TEXT_PROMPT_CHARS:
        sys.exit(f"❌ text_prompt 超过 {MAX_TEXT_PROMPT_CHARS} 字。")
    dialect_words = ("河南话", "河南方言", "粤语", "广东话", "四川话",
                     "陕西话", "东北话", "方言")
    if any(word in prompt for word in dialect_words):
        speakers = args.speaker or []
        if args.reference:
            speakers += [
                value.split(":", 1)[1]
                for value in args.reference
                if value.startswith("speaker:")
            ]
        if any(value.startswith("S_") for value in speakers):
            sys.exit(
                "❌ Seed Audio 的 prompt 不能可靠地把固定复刻音色切换成方言。"
                "四川/陕西/东北请改用 `dialect` 命令和 Vivi 2.0；"
                "粤语/河南话需选择原生方言音色或提供真实方言参考音频。"
            )
    if not -50 <= args.speech_rate <= 100:
        sys.exit("❌ --speech-rate 必须在 -50～100。")
    if not -50 <= args.loudness_rate <= 100:
        sys.exit("❌ --loudness-rate 必须在 -50～100。")
    if not -12 <= args.pitch_rate <= 12:
        sys.exit("❌ --pitch-rate 必须在 -12～12。")
    if args.sample_rate is not None and args.sample_rate not in VALID_SAMPLE_RATES:
        sys.exit(f"❌ 不支持的采样率：{args.sample_rate}")

    audio_config = {
        "format": args.format,
        "speech_rate": args.speech_rate,
        "loudness_rate": args.loudness_rate,
        "pitch_rate": args.pitch_rate,
        "enable_subtitle": args.enable_subtitle,
    }
    if args.sample_rate is not None:
        audio_config["sample_rate"] = args.sample_rate
    payload = {
        "model": args.model,
        "text_prompt": prompt,
        "audio_config": audio_config,
    }
    refs = build_references(
        args.speaker, args.audio, args.audio_url,
        args.image, args.image_url, args.reference,
    )
    if refs:
        payload["references"] = refs
    audio_ref_count = len([
        ref for ref in refs
        if {"speaker", "audio_data", "audio_url"} & set(ref)
    ])
    for match in re.finditer(r"@音频(\d+)", prompt):
        index = int(match.group(1))
        if index < 1 or index > audio_ref_count:
            sys.exit(
                f"❌ Prompt 引用了 @音频{index}，但只提供了 "
                f"{audio_ref_count} 条音频/音色参考。"
            )

    watermark = {}
    if args.watermark:
        watermark["aigc_watermark"] = True
    if args.metadata:
        meta = {"enable": True}
        for k in ("content_producer", "produce_id", "content_propagator", "propagate_id"):
            v = getattr(args, k)
            if v:
                meta[k] = v
        watermark["aigc_metadata"] = meta
    if watermark:
        payload["watermark"] = watermark
    return payload


def _scrub(payload: dict) -> dict:
    cleaned = json.loads(json.dumps(payload, ensure_ascii=False))
    for ref in cleaned.get("references", []):
        for k in ("audio_data", "image_data"):
            if k in ref:
                ref[k] = f"<base64:{len(ref[k])} chars>"
    return cleaned


def resolve_output_path(args) -> str:
    """决定音频落地路径。
    - --output 是绝对路径或带目录分隔符 → 原样使用（完整路径优先）。
    - 否则 --output 视为纯文件名（不填则自动命名），存进输出目录：
      --output-dir > config 的 output_dir > 当前目录。
    """
    out = args.output
    if out and (os.path.isabs(out) or os.sep in out or (os.altsep and os.altsep in out)):
        return os.path.expanduser(out)
    extension = "ogg" if args.format == "ogg_opus" else args.format
    filename = out or f"seed_audio_{time.strftime('%Y%m%d_%H%M%S')}.{extension}"
    out_dir = get_setting(args.output_dir, "output_dir", "SEED_AUDIO_OUTPUT_DIR", "")
    if out_dir:
        return os.path.join(os.path.expanduser(out_dir), filename)
    return filename


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description="Seed Audio 1.5 音频生成 CLI（豆包语音）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # config
    pc = sub.add_parser("config", help="保存/查看 API Key")
    pc.add_argument("--api-key", help="要保存的语音技术 API Key")
    pc.add_argument("--app-id", help="旧版控制台 App ID（须配合 --access-key）")
    pc.add_argument("--access-key", help="旧版控制台 Access Key（须配合 --app-id）")
    pc.add_argument("--base-url", help="覆盖默认 Base URL（默认 openspeech.bytedance.com）")
    pc.add_argument("--resource-id", help="X-Api-Resource-Id（默认不发送；仅当接口要求时设置）")
    pc.add_argument("--output-dir", help="默认输出目录（generate 未指定完整路径时保存到这里）")
    pc.add_argument("--show", action="store_true", help="显示当前配置（脱敏）")

    # voices（本地搜索预置音色）
    pv = sub.add_parser("voices", help="搜索内置的预置音色列表（供 --speaker 用）")
    pv.add_argument("--query", nargs="*", default=[],
                    help="关键词（可多个，全部命中；跨名称/ID/场景/语种/标签模糊匹配）")
    pv.add_argument("--gender", default="", help="按性别过滤：女声 / 男声")
    pv.add_argument("--scene", default="", help="按场景过滤，如 通用/客服/角色扮演/视频配音/有声阅读")
    pv.add_argument("--lang", default="", help="按语种过滤，如 中文/英语/日/印尼/西班牙")
    pv.add_argument("--limit", type=int, default=40, help="最多显示条数，默认 40")
    pv.add_argument("--json", action="store_true", help="以 JSON 输出")

    # capabilities
    pcap = sub.add_parser("capabilities", help="查看 Seed Audio 完整能力和限制")
    pcap.add_argument("--json", action="store_true", help="以 JSON 输出")

    # dialects / dialect
    pds = sub.add_parser("dialects", help="查看官方可控方言及所需音色")
    pds.add_argument("--json", action="store_true", help="以 JSON 输出")

    pd = sub.add_parser(
        "dialect", help="用豆包 TTS 2.0 explicit_dialect 可靠生成四川/陕西/东北方言"
    )
    pd.add_argument("--dialect", required=True,
                    help="四川话/陕西话/东北话，或 sichuan/shaanxi/dongbei")
    pd.add_argument("--text", help="待朗读文本")
    pd.add_argument("--text-file", help="UTF-8 文本文件")
    pd.add_argument("--speaker", default=DEFAULT_DIALECT_SPEAKER,
                    help=f"支持方言的预置音色，默认 {DEFAULT_DIALECT_SPEAKER}")
    pd.add_argument("--format", choices=["mp3", "pcm", "ogg_opus", "wav"],
                    default="mp3")
    pd.add_argument("--sample-rate", type=int,
                    choices=[8000, 16000, 22050, 24000, 32000, 44100, 48000],
                    default=24000)
    pd.add_argument("--speech-rate", type=int, default=0)
    pd.add_argument("--loudness-rate", type=int, default=0)
    pd.add_argument("--output", "-o")
    pd.add_argument("--output-dir")
    pd.add_argument("--api-key")
    pd.add_argument("--base-url")
    pd.add_argument("--timeout", type=int, default=300)
    pd.add_argument("--dry-run", action="store_true")
    pd.add_argument("--insecure", dest="insecure", action="store_true",
                    default=True)
    pd.add_argument("--secure", dest="insecure", action="store_false")

    # generate
    pg = sub.add_parser("generate", help="一条 prompt 生成完整声音场景")
    pg.add_argument("--prompt", help="提示词（音频导演式描述 / 待朗读文本）")
    pg.add_argument("--prompt-file", help="从 UTF-8 文本文件读取提示词")
    pg.add_argument("--strict-tts", action="store_true",
                    help="包裹提示词，强制逐字朗读、不续写（纯 TTS 场景）")
    pg.add_argument("--speaker", action="append",
                    help="音色 ID（预置/复刻，可重复，最多 3 个，计入参考数）")
    pg.add_argument("--audio", action="append",
                    help="参考音频文件（本地路径，自动转 base64，可重复）")
    pg.add_argument("--audio-url", action="append",
                    help="参考音频 URL（公网可达，可重复）")
    pg.add_argument(
        "--reference", action="append",
        help="精确指定音频参考顺序：speaker:<ID> / audio:<本地路径> / url:<URL>；"
             "可重复，不能与 --speaker/--audio/--audio-url 混用",
    )
    pg.add_argument("--image", help="参考图文件（本地路径；与音频参考互斥）")
    pg.add_argument("--image-url", help="参考图 URL（与音频参考互斥）")
    pg.add_argument("--format", choices=["wav", "mp3", "pcm", "ogg_opus"],
                    default="mp3", help="输出格式，默认 mp3")
    pg.add_argument("--sample-rate", type=int,
                    choices=[8000, 16000, 24000, 32000, 44100, 48000],
                    default=None,
                    help="采样率 Hz；不传时由服务端选择，显式可选 8000/16000/24000/32000/44100/48000")
    pg.add_argument("--speech-rate", type=int, default=0, help="语速微调（0 为默认）")
    pg.add_argument("--loudness-rate", type=int, default=0, help="音量微调（0 为默认）")
    pg.add_argument("--pitch-rate", type=int, default=0, help="音调微调（0 为默认）")
    pg.add_argument("--enable-subtitle", action="store_true",
                    help="返回字幕/时间戳（含在响应 subtitle 字段）")
    pg.add_argument("--watermark", action="store_true", help="添加显式 AIGC 水印")
    pg.add_argument("--metadata", action="store_true", help="添加隐式 AIGC 元数据")
    pg.add_argument("--content-producer", default="")
    pg.add_argument("--produce-id", default="")
    pg.add_argument("--content-propagator", default="")
    pg.add_argument("--propagate-id", default="")
    pg.add_argument("--output", "-o", default=None,
                    help="保存路径或文件名（不填则自动命名 seed_audio_<时间>.<格式>）")
    pg.add_argument("--output-dir", default=None,
                    help="输出目录（临时覆盖 config 里的默认目录；--output 为纯文件名时存到这里）")
    pg.add_argument("--model", default=DEFAULT_MODEL,
                    help=f"模型 ID，默认 {DEFAULT_MODEL}；可选 {', '.join(AVAILABLE_MODELS)}")
    pg.add_argument("--api-key", help="临时指定 API Key")
    pg.add_argument("--app-id", help="旧版控制台 App ID（须配合 --access-key）")
    pg.add_argument("--access-key", help="旧版控制台 Access Key（须配合 --app-id）")
    pg.add_argument("--base-url", help="临时覆盖 Base URL")
    pg.add_argument("--resource-id", help="临时指定 X-Api-Resource-Id")
    pg.add_argument("--timeout", type=int, default=300, help="请求超时秒数，默认 300")
    pg.add_argument("--dry-run", action="store_true", help="只打印请求体，不真正调用")
    pg.add_argument(
        "--save-response", action="store_true",
        help="另存脱敏请求、响应和 X-Tt-Logid 到 <音频>.json（默认不保存）",
    )
    pg.add_argument("--insecure", dest="insecure", action="store_true",
                    default=True, help="跳过 TLS 证书校验（默认开启，本机证书有问题）")
    pg.add_argument("--secure", dest="insecure", action="store_false",
                    help="强制开启 TLS 证书校验（覆盖默认的 --insecure）")

    args = ap.parse_args()

    if args.cmd == "voices":
        cmd_voices(args)
        return

    if args.cmd == "capabilities":
        cmd_capabilities(args)
        return
    if args.cmd == "dialects":
        cmd_dialects(args)
        return
    if args.cmd == "dialect":
        cmd_dialect(args)
        return

    if args.cmd == "config":
        cfg = load_config()
        changed = False
        if bool(args.app_id) != bool(args.access_key):
            sys.exit("❌ config 旧版鉴权必须同时提供 --app-id 和 --access-key。")
        if args.api_key:
            cfg["api_key"] = args.api_key
            changed = True
        if args.app_id:
            cfg["app_id"] = args.app_id
            changed = True
        if args.access_key:
            cfg["access_key"] = args.access_key
            changed = True
        if args.base_url:
            cfg["base_url"] = args.base_url
            changed = True
        if args.resource_id:
            cfg["resource_id"] = args.resource_id
            changed = True
        if args.output_dir:
            cfg["output_dir"] = os.path.abspath(os.path.expanduser(args.output_dir))
            changed = True
        if changed:
            save_config(cfg)
            print(f"✅ 已保存到 {CONFIG_PATH}（权限 600）")
        if args.show or not changed:
            key = cfg.get("api_key", "")
            masked = (key[:4] + "…" + key[-4:]) if len(key) > 8 else ("(未配置)" if not key else "***")
            print(f"配置文件   : {CONFIG_PATH}")
            print(f"api_key    : {masked}")
            app_id = cfg.get("app_id", "")
            access_key = cfg.get("access_key", "")
            masked_access = (
                access_key[:4] + "…" + access_key[-4:]
                if len(access_key) > 8 else ("(未配置)" if not access_key else "***")
            )
            print(f"app_id     : {app_id or '(未配置)'}")
            print(f"access_key : {masked_access}")
            print(f"base_url   : {cfg.get('base_url', DEFAULT_BASE_URL)}")
            print(f"resource_id: {cfg.get('resource_id', '(不发送)')}")
            print(f"output_dir : {cfg.get('output_dir', '(当前目录)')}")
        return

    # generate
    payload = build_payload(args)
    base_url = get_setting(args.base_url, "base_url", "SEED_AUDIO_BASE_URL", DEFAULT_BASE_URL)
    resource_id = get_setting(args.resource_id, "resource_id", "SEED_AUDIO_RESOURCE_ID", None)
    if args.api_key and (args.app_id or args.access_key):
        sys.exit("❌ --api-key 不能与 --app-id/--access-key 同时使用。")
    app_id, access_key = get_legacy_credentials(args.app_id, args.access_key)
    explicit_legacy = bool(args.app_id and args.access_key)
    api_key = None if explicit_legacy else find_api_key(args.api_key)
    auth_mode = (
        "X-Api-Key" if api_key
        else ("X-Api-App-Id + X-Api-Access-Key" if app_id and access_key else "(未配置)")
    )

    if args.dry_run:
        print(json.dumps({"base_url": base_url, "path": DEFAULT_CREATE_PATH,
                          "auth_mode": auth_mode,
                          "resource_id": resource_id, "payload": _scrub(payload)},
                         ensure_ascii=False, indent=2))
        return

    if not api_key and not (app_id and access_key):
        get_api_key(args.api_key)

    n_ref = len(payload.get("references", []))
    mode = "文生音频" if n_ref == 0 else f"参考生成({n_ref}个参考)"
    sample_rate_label = args.sample_rate if args.sample_rate is not None else "server-selected"
    print(f"🎧 {mode} | 模型 {args.model} | format={args.format} sr={sample_rate_label}", flush=True)
    print(f"[{time.strftime('%H:%M:%S')}] 请求生成中…", flush=True)

    result, response_meta = call_create(
        payload, api_key, base_url, DEFAULT_CREATE_PATH,
        resource_id=resource_id, insecure=args.insecure,
        timeout=args.timeout, app_id=app_id, access_key=access_key,
    )

    code = result.get("code")
    if code not in (None, 0):
        sys.exit(f"❌ 生成失败 code={code} message={result.get('message')}\n"
                 f"完整响应：{json.dumps(result, ensure_ascii=False)[:1000]}")

    out_path = resolve_output_path(args)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)

    saved = False
    audio_b64 = result.get("audio")
    if audio_b64:
        with open(out_path, "wb") as f:
            f.write(base64.b64decode(audio_b64))
        saved = True
    elif result.get("url"):
        _download(result["url"], out_path, args.insecure, args.timeout)
        saved = True

    print("\n🎉 生成成功！", flush=True)
    dur = result.get("original_duration") or result.get("duration")
    if dur is not None:
        print(f"时长: {dur} 秒", flush=True)
    if result.get("url"):
        print(f"URL: {result['url']}（临时链接，约 2 小时有效）", flush=True)
    if saved:
        print(f"✅ 已保存：{out_path}", flush=True)
    else:
        sys.exit(f"❌ 响应未含 audio / url，无法落地。响应：{json.dumps(result, ensure_ascii=False)[:1000]}")

    if args.enable_subtitle and result.get("subtitle"):
        sub_path = os.path.splitext(out_path)[0] + ".subtitle.json"
        with open(sub_path, "w", encoding="utf-8") as f:
            json.dump(result["subtitle"], f, ensure_ascii=False, indent=2)
        print(f"✅ 字幕已保存：{sub_path}", flush=True)

    if args.save_response:
        metadata_path = out_path + ".json"
        audit = {
            "request": _scrub(payload),
            "response": {
                key: value for key, value in result.items()
                if key != "audio"
            },
            "trace": response_meta,
        }
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(audit, f, ensure_ascii=False, indent=2)
        print(f"✅ 请求审计已保存：{metadata_path}", flush=True)
    if response_meta.get("log_id"):
        print(f"X-Tt-Logid: {response_meta['log_id']}", flush=True)


if __name__ == "__main__":
    main()
