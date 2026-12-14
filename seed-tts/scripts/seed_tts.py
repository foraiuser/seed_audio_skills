#!/usr/bin/env python3
"""Synthesize speech with the official Seed TTS 3.0 HTTP streaming API."""

import argparse
import base64
import csv
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import quote

BASE_URL = "https://voice.cn-beijing.volces.com/api/v3/text-to-speech"
MODEL = "doubao-seed-tts-3.0"
DEFAULT_VOICE = "multi_female_tuanzi_v3_uranus_bigtts"
REFERENCES = Path(__file__).resolve().parents[1] / "references"
MAX_REQUEST_CHARS = 10_000
MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_EVENT_BYTES = 4 * 1024 * 1024
MAX_AUDIO_BYTES = 128 * 1024 * 1024
CLOSED = "TTS_STREAM_FINAL_REASON_CLOSED"


class IncompleteStream(ValueError):
    """The response ended before a complete audio file was received."""


def load_key():
    for name in ("SEED_TTS_API_KEY", "SPEECH_API_KEY", "SEED_AUDIO_API_KEY", "MEDIA_SPEECH_TOKEN"):
        if value := os.environ.get(name):
            return value.strip()
    shared = Path(os.environ.get("MEDIA_AGENT_SKILLS_HOME") or Path.home() / ".media-agent-skills")
    for path, field in (
        (shared / "credentials.json", "speech_api_key"),
        (Path.home() / ".trae/state/seed-audio/config.json", "api_key"),
    ):
        try:
            with path.open(encoding="utf-8") as source:
                config = json.load(source)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise ValueError("无法读取本机语音凭据配置，请检查文件权限和 JSON 格式。") from None
        if isinstance(config, dict) and isinstance(config.get(field), str) and config[field].strip():
            return config[field].strip()
    return ""


def catalog(name):
    with (REFERENCES / f"{name}.tsv").open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source, delimiter="\t"))


def print_catalog(args):
    rows = catalog(args.command)
    terms = [term.casefold() for term in args.query]
    rows = [row for row in rows if all(term in " ".join(row.values()).casefold() for term in terms)]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            print("\t".join(row.values()))


def workspace_path(path):
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("文件路径须相对于当前工作区，且不能包含 ..。")
    resolved = Path.cwd()
    for part in path.parts:
        resolved /= part
        if resolved.is_symlink():
            raise ValueError("请选择不经过符号链接的文件路径。")
    return resolved


def get_text(args):
    if args.text_file:
        path = workspace_path(args.text_file)
        with path.open("rb") as source:
            data = source.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError("稿件文件超过 4 MiB，请拆成多个文件。")
        text = data.decode("utf-8-sig")
    else:
        text = args.text
    if not text.strip():
        raise ValueError("输入稿件为空。")
    return text.strip()


def split_text(text, limit=MAX_REQUEST_CHARS):
    tag = re.compile(r"\[[^\[\]\r\n]+\]")
    boundaries = (re.compile(r"\n\s*\n"), re.compile(r"[。！？!?；;]|\.(?=\s)"), re.compile(r"\s"))
    segments = []
    while len(text) > limit:
        cut = limit
        for pattern in boundaries:
            candidates = list(pattern.finditer(text, limit // 2, limit))
            if candidates:
                cut = candidates[-1].end()
                break
        # Keep bracketed inline tags intact when a request boundary crosses one.
        start = text.rfind("[", 0, cut)
        match = tag.match(text, start) if start >= 0 else None
        if match and match.end() > cut:
            cut = start
        if not cut:
            raise ValueError("单个方括号标签超过每次请求的字符限制。")
        segments.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    segments.append(text)
    return segments


def error_description(event):
    details = event.get("error")
    if not isinstance(details, dict):
        return "语音服务返回错误事件。"
    # Free-form server messages can include submitted text and account details.
    fields = []
    for field in ("type", "code", "param", "request_id"):
        value = details.get(field)
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", value):
            fields.append(f"{field}={value}")
    return "语音服务返回错误" + ("（" + "，".join(fields) + "）" if fields else "。")


def receive_stream(stream, audio, subtitle):
    ready = closed = False
    size = 0
    words = []
    while line := stream.readline(MAX_EVENT_BYTES + 1):
        if len(line) > MAX_EVENT_BYTES:
            raise ValueError("语音服务事件超过大小限制。")
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            raise ValueError("语音服务返回了无效的 JSONL 响应。") from None
        if not isinstance(event, dict):
            raise ValueError("语音服务返回了无效的 JSONL 事件。")
        kind = event.get("event")
        if kind == "error":
            raise ValueError(error_description(event))
        if closed:
            raise ValueError("语音服务在结束事件后又返回了数据。")
        if kind == "ready":
            ready = True
        elif kind == "audio":
            if not ready:
                raise ValueError("语音服务在 ready 之前发送了音频。")
            try:
                chunk = base64.b64decode(event["audio"], validate=True)
            except (KeyError, ValueError, TypeError):
                raise ValueError("语音服务返回的音频片段编码无效。") from None
            size += len(chunk)
            if size > MAX_AUDIO_BYTES:
                raise ValueError("单次返回的音频超过大小限制。")
            audio.write(chunk)
        elif kind == "alignment" and subtitle:
            entries = event.get("words")
            if not isinstance(entries, list):
                raise ValueError("语音服务返回的字幕对齐格式无效。")
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("word"), str):
                    raise ValueError("语音服务返回的字词字段无效。")
                start, end = entry.get("startTime"), entry.get("endTime")
                if not all(type(t) in (int, float) and math.isfinite(t) for t in (start, end)) or not 0 <= start <= end:
                    raise ValueError("语音服务返回的字幕时间戳无效。")
                words.append({"word": entry["word"], "start": start, "end": end})
        elif kind == "final":
            if event.get("is_final") is not True or event.get("reason") != CLOSED:
                raise ValueError("语音服务未正常结束合成。")
            closed = True
    if not closed or not size:
        raise IncompleteStream("未收到完整音频和正常结束事件。")
    return words


def fetch_audio(curl, url, key, payload, timeout, output):
    # Keep the key and input text out of the process arguments and on-disk files.
    header = json.dumps("X-Api-Key: " + key)
    data = json.dumps(json.dumps(payload, ensure_ascii=False), ensure_ascii=False)
    config = f"header = {header}\ndata-binary = {data}\n".encode("utf-8")
    command = [
        curl, "-q", "--config", "-", "--silent", "--no-buffer", "--fail-with-body",
        "--proto", "=https", "--connect-timeout", str(min(timeout, 10)), "--max-time", str(timeout),
        "--header", "Content-Type: application/json",
        "--header", f"X-Request-Id: {uuid.uuid4()}", url,
    ]
    with output.open("wb") as audio, subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as transport:
        try:
            transport.stdin.write(config)
            transport.stdin.close()
            words = receive_stream(transport.stdout, audio, payload["enable_subtitle"])
        except (BrokenPipeError, IncompleteStream):
            status = transport.wait()
            if status:
                raise ValueError(transport_error(status)) from None
            raise ValueError("未收到完整音频和正常结束事件。") from None
        except BaseException:
            if transport.poll() is None:
                transport.kill()
            raise
        status = transport.wait()
        if status:
            raise ValueError(transport_error(status))
    return words


def transport_error(status):
    messages = {
        22: "服务返回 HTTP 错误",
        28: "请求超时",
        35: "TLS 握手失败",
        60: "TLS 证书验证失败，请检查本机信任链",
    }
    return f"语音请求失败（curl {status}，{messages.get(status, '网络或传输错误')}）。"


def tool(name):
    binary = shutil.which(name)
    if not binary:
        raise ValueError(f"请安装可执行程序 {name} 并加入 PATH。")
    return binary


def duration_seconds(ffprobe, path):
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        raise ValueError("无法读取分段音频时长，无法合并字幕。")
    duration = float(result.stdout)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("分段音频时长无效。")
    return duration


def generate(args):
    segments = split_text(get_text(args))
    voice = args.voice
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,199}", voice):
        raise ValueError("音色 ID 格式无效，请查询官方 3.0 音色表。")
    languages = {row["code"]: row for row in catalog("languages")}
    language = args.language
    if language != "auto" and language not in languages:
        raise ValueError("语种代码未在列表中，请用 languages 查询，例如普通话填 zh。")
    if args.subtitle and language != "auto" and languages[language]["subtitle"] != "yes":
        raise ValueError("该语种不支持语音字幕时间戳。")

    url = f"{BASE_URL}/{quote(voice, safe='')}/streaming"
    payload = {
        "model_id": MODEL,
        "language_code": language,
        "output_format": {"format": "mp3", "sample_rate": args.sample_rate},
        "enable_subtitle": args.subtitle,
        "enable_inline_tag": not args.no_inline_tags,
    }
    settings = {name: getattr(args, name) for name in ("speed", "volume", "pitch")
                if getattr(args, name) is not None}
    if args.instruction:
        settings["instructions"] = args.instruction
    if settings:
        payload["voice_settings"] = settings

    output = workspace_path(args.output)
    if output.suffix.lower() != ".mp3":
        raise ValueError("输出文件须使用 .mp3 后缀。")
    subtitles = workspace_path(args.output.with_suffix(".subtitle.json")) if args.subtitle else None
    if args.dry_run:
        print(json.dumps({"endpoint": url, "segments": [len(s) for s in segments],
                          "request_options": payload}, ensure_ascii=False, indent=2))
        return
    if output.exists() or (subtitles and subtitles.exists()):
        raise ValueError("输出文件已存在，请指定新文件名。")
    key = load_key()
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise ValueError("未找到有效的语音 API Key，请在终端环境设置 SEED_TTS_API_KEY。")
    curl = tool("curl")
    multiple = len(segments) > 1
    ffmpeg = tool("ffmpeg") if multiple else None
    ffprobe = tool("ffprobe") if multiple and subtitles else None
    if multiple:
        payload["session_id"] = str(uuid.uuid4())

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".seed-tts-", dir=output.parent) as directory:
        temp = Path(directory)
        parts, words = [], []
        cursor = 0.0
        for index, segment in enumerate(segments, 1):
            part = temp / f"segment-{index}.mp3"
            alignment = fetch_audio(curl, url, key, dict(payload, text=segment), args.timeout, part)
            parts.append(f"file '{part.name}'\n")
            for word in alignment:
                words.append({"word": word["word"], "start": round(cursor + word["start"], 6),
                              "end": round(cursor + word["end"], 6)})
            if ffprobe:
                duration = duration_seconds(ffprobe, part)
                cursor += duration
                parts.append(f"duration {duration:.6f}\n")

        audio = part
        if multiple:
            listing = temp / "segments.txt"
            listing.write_text("".join(parts), encoding="utf-8")
            audio = temp / "joined.mp3"
            result = subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-f", "concat", "-safe", "1", "-i", str(listing),
                 "-map_metadata", "-1", "-c:a", "copy", str(audio)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
            )
            if result.returncode or not audio.is_file() or not audio.stat().st_size:
                raise ValueError("分段音频合并失败。")
        if subtitles:
            subtitle_file = temp / "subtitle.json"
            subtitle_file.write_text(json.dumps({"unit": "seconds", "words": words}, ensure_ascii=False,
                                                indent=2) + "\n", encoding="utf-8")
        # Atomically publish the completed audio and refuse races with other writers.
        os.link(audio, output)
        if subtitles:
            try:
                os.link(subtitle_file, subtitles)
            except OSError:
                if output.exists() and output.samefile(audio):
                    output.unlink()
                raise
    print(json.dumps({"output": str(args.output), "model": MODEL, "voice": voice, "language": language,
                      "segments": len(segments), "subtitles": str(subtitles.relative_to(Path.cwd()))
                      if subtitles else None}, ensure_ascii=False))


def bounded_number(name, value, minimum, maximum):
    if value is not None and not minimum <= value <= maximum:
        raise ValueError(f"{name} 取值范围为 {minimum}–{maximum}。")


def main():
    parser = argparse.ArgumentParser(description="豆包 Seed TTS 3.0 单向 HTTP 流式语音合成")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config", help="检查本机语音 API Key")
    config.add_argument("--show", action="store_true", required=True)
    for name, help_text in (("voices", "查询官方音色"), ("languages", "查询语种和方言代码")):
        query = sub.add_parser(name, help=help_text)
        query.add_argument("--query", nargs="+", default=[], help="关键词，全部命中")
        query.add_argument("--json", action="store_true")

    gen = sub.add_parser("generate", help="从文稿生成 MP3")
    source = gen.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--text-file", type=Path)
    gen.add_argument("--output", "-o", type=Path, default=Path("outputs/seed-tts.mp3"))
    gen.add_argument("--voice", default=DEFAULT_VOICE, help="3.0 音色 ID，默认团子 3.0")
    gen.add_argument("--language", default="auto", help="语种或方言代码，例如 zh 或 zh-CN-x-sichuan")
    gen.add_argument("--instruction", action="append", help="表达指令，可重复")
    gen.add_argument("--speed", type=float)
    gen.add_argument("--volume", type=float)
    gen.add_argument("--pitch", type=int)
    gen.add_argument("--sample-rate", type=int, choices=(8000, 16000, 22050, 24000, 32000, 44100, 48000),
                     default=24000)
    gen.add_argument("--subtitle", action="store_true", help="另存字词级字幕时间戳 JSON")
    gen.add_argument("--no-inline-tags", action="store_true", help="按文本处理方括号内容")
    gen.add_argument("--timeout", type=int, default=180, help="每个请求的超时秒数")
    gen.add_argument("--dry-run", action="store_true", help="预览请求参数和分段长度")
    args = parser.parse_args()

    try:
        if args.command == "config":
            print(json.dumps({"speech_api_key_configured": bool(load_key())}))
        elif args.command in ("voices", "languages"):
            print_catalog(args)
        else:
            bounded_number("语速", args.speed, 0.5, 2.0)
            bounded_number("音量", args.volume, 0.5, 2.0)
            bounded_number("音高", args.pitch, -12, 12)
            if args.timeout < 1:
                raise ValueError("请求超时必须为正数。")
            generate(args)
    except UnicodeError:
        parser.exit(1, "错误：请使用有效的 UTF-8 稿件。\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"错误：{exc}\n")


if __name__ == "__main__":
    main()
