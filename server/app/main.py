"""yt-clipper-server - backend FastAPI untuk YT Clipper Pro AI.

HP / klien hanya kirim link YouTube ke server. Semua kerja berat
(download yt-dlp, AI cari momen, potong, subtitle burn-in, ubah
rasio 9:16) dikerjakan di server ini, yang jalan 24 jam di cloud
(Render / Fly.io / VPS). Laptop mati pun tidak masalah.

FFmpeg di sini adalah FFmpeg SISTEM (apt install ffmpeg di
Dockerfile). Jangan bundle binary manual seperti di aplikasi
Kivy lama - itu akar masalah "ffmpeg is not installed".

API key AI TIDAK disimpan permanen dan TIDAK di-hardcode.
Key hanya dipakai di request yang mengirimkannya, di memori saja.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import yt_dlp
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from yt_dlp.networking import Request as YdlRequest
from yt_dlp.utils import download_range_func

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("yt-clipper-server")

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def _ffmpeg_works(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    try:
        proc = subprocess.run([path, "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=6)
        out = (proc.stdout + proc.stderr).decode("utf-8", errors="ignore")
        return proc.returncode == 0 and "ffmpeg version" in out.lower()
    except Exception as exc:
        log.warning("ffmpeg test gagal untuk %s: %s", path, exc)
        return False


def resolve_ffmpeg() -> Optional[str]:
    found = shutil.which("ffmpeg")
    if found and _ffmpeg_works(found):
        log.info("FFmpeg OK: %s", found)
        return found
    log.error("FFmpeg TIDAK ditemukan. Download fallback ke file tunggal, edit dilewati.")
    return None


FFMPEG_BIN = resolve_ffmpeg()
_ffmpeg_ass: Optional[bool] = None
_ffmpeg_drawtext: Optional[bool] = None


def _ffmpeg_filters() -> str:
    if not FFMPEG_BIN:
        return ""
    try:
        proc = subprocess.run([FFMPEG_BIN, "-hide_banner", "-filters"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        return (proc.stdout + proc.stderr).decode("utf-8", errors="ignore")
    except Exception as exc:
        log.warning("Gagal membaca daftar filter ffmpeg: %s", exc)
        return ""


def ffmpeg_has_ass() -> bool:
    global _ffmpeg_ass
    if _ffmpeg_ass is None:
        out = _ffmpeg_filters()
        _ffmpeg_ass = (" ass " in out) or (" subtitles " in out)
    return bool(_ffmpeg_ass)


def ffmpeg_has_drawtext() -> bool:
    global _ffmpeg_drawtext
    if _ffmpeg_drawtext is None:
        _ffmpeg_drawtext = " drawtext " in _ffmpeg_filters()
    return bool(_ffmpeg_drawtext)

jobs: dict[str, dict[str, Any]] = {}
jobs_lock = threading.Lock()


def _new_job(req: "ClipRequest") -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0,
        "message": "Antrean diterima",
        "url": req.url,
        "format": req.format,
        "ratio": req.ratio,
        "sub_style": req.sub_style,
        "ai_mode": req.ai_mode,
        "ai_clips": [],
        "error": None,
        "download_url": None,
        "filename": None,
        "srt_url": None,
        "created_at": time.time(),
    }
    with jobs_lock:
        jobs[job_id] = job
    return job


def _update_job(job_id: str, **fields: Any) -> None:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _set_progress(job_id: str, progress: float, message: str) -> None:
    _update_job(job_id, progress=progress, message=message)
    log.info("[%s] %s%% %s", job_id, progress, message)


def cleanup_old_outputs(max_age_seconds: int = 3600) -> None:
    now = time.time()
    try:
        for path in OUTPUT_DIR.iterdir():
            if path.is_file() and now - path.stat().st_mtime > max_age_seconds:
                try:
                    path.unlink()
                    log.info("Cleanup: hapus file lama %s", path.name)
                except Exception as exc:
                    log.warning("Cleanup gagal untuk %s: %s", path, exc)
    except Exception as exc:
        log.warning("Cleanup output gagal: %s", exc)


class ClipRequest(BaseModel):
    url: str = Field(..., description="Link youtube.com / youtu.be")
    start: Optional[str] = Field(None, description="MM:SS, opsional")
    end: Optional[str] = Field(None, description="MM:SS, opsional")
    format: str = Field("720p", description="720p | 1080p | 480p | m4a")
    ratio: str = Field("asli", description="asli | 9:16_crop | 9:16_blur | 16:9")
    sub_style: str = Field("none", description="none | viral_yellow | clean_white | box_dark | neon_cyber")
    ai_mode: bool = Field(False, description="True = AI cari momen dulu")
    api_key: Optional[str] = Field(None, description="API key provider AI, hanya dipakai di request ini")
    provider: str = Field("Google Gemini", description="Google Gemini | Groq (Super Cepat) | OpenAI (ChatGPT) | DeepSeek | OpenRouter")
    model: Optional[str] = Field(None, description="Model AI, kosong = default provider")


class JobStatus(BaseModel):
    job_id: str
    status: str
    progress: float
    message: str
    url: str
    format: str
    ratio: str
    sub_style: str
    ai_mode: bool
    ai_clips: list[dict[str, Any]] = []
    error: Optional[str] = None
    download_url: Optional[str] = None
    filename: Optional[str] = None
    srt_url: Optional[str] = None


def sec_to_mmss(seconds: float) -> str:
    sec = max(0, int(float(seconds)))
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def time_to_sec(t_str: str) -> int:
    parts = [int(float(p)) for p in t_str.strip().split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return int(parts[0])


def is_valid_youtube_url(url: str) -> bool:
    return bool(re.match(r"^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/.+", url.strip(), re.IGNORECASE))


def make_unique_path(directory: Path, filename: str) -> Path:
    base, ext = os.path.splitext(filename)
    candidate = directory / filename
    counter = 2
    while candidate.exists():
        candidate = directory / f"{base} ({counter}){ext}"
        counter += 1
    return candidate

class LiveLogger:
    def __init__(self, job_id: str):
        self.job_id = job_id

    def debug(self, msg: str) -> None:
        clean = re.sub(r"\x1b\[[0-9;]*m", "", msg).strip()
        if clean and ("[download]" in clean or "ffmpeg" in clean.lower()):
            log.info("[%s] yt-dlp: %s", self.job_id, clean)

    def info(self, msg: str) -> None:
        log.info("[%s] yt-dlp: %s", self.job_id, msg.strip())

    def warning(self, msg: str) -> None:
        log.warning("[%s] yt-dlp: %s", self.job_id, msg.strip())

    def error(self, msg: str) -> None:
        log.error("[%s] yt-dlp ERROR: %s", self.job_id, msg.strip())


def _extract_yt_info_safe(url: str):
    client_sets = [["tv_embedded", "ios"], ["visionos", "android"], ["mweb"]]
    last_err: Optional[Exception] = None
    for clients in client_sets:
        ydl_opts = {
            "skip_download": True, "ignore_no_formats_error": True, "check_formats": False,
            "quiet": True, "no_warnings": True, "socket_timeout": 25, "retries": 2,
            "extractor_args": {"youtube": {"player_client": clients}},
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if info:
                    return info
        except Exception as exc:
            last_err = exc
            time.sleep(1.0)
    if last_err:
        raise last_err
    raise RuntimeError("Gagal membaca info video YouTube.")


def _fetch_single_subtitle_track(track_url: str) -> str:
    ydl_net = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "socket_timeout": 20})
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    for attempt in range(2):
        try:
            req = YdlRequest(track_url, headers=headers)
            return ydl_net.urlopen(req).read().decode("utf-8", errors="ignore")
        except Exception as exc:
            if "429" in str(exc) and attempt == 0:
                time.sleep(2.5)
                continue
            raise


def _pick_best_track(info: dict) -> Optional[str]:
    subs = info.get("subtitles") or {}
    auto_subs = info.get("automatic_captions") or {}
    chosen = None
    for lang in ["id", "en"]:
        if lang in subs and subs[lang]:
            chosen = subs[lang]
            break
        if lang in auto_subs and auto_subs[lang]:
            chosen = auto_subs[lang]
            break
    if not chosen:
        for tracks in list(subs.values()) + list(auto_subs.values()):
            if tracks:
                chosen = tracks
                break
    if not chosen:
        return None
    for tr in chosen:
        if tr.get("ext") == "json3":
            return tr.get("url")
    return chosen[0].get("url")


def fetch_transcript_text(url: str) -> tuple[str, float, str, bool]:
    info = _extract_yt_info_safe(url)
    title = info.get("title", "Video YouTube")
    duration = info.get("duration", 0) or 0
    description = (info.get("description") or "")[:2500]
    chapters = info.get("chapters") or []
    track_url = _pick_best_track(info)
    if track_url:
        try:
            raw_data = _fetch_single_subtitle_track(track_url)
            lines: list[str] = []
            try:
                parsed = json.loads(raw_data)
                for ev in parsed.get("events", []):
                    t_ms = ev.get("tStartMs", 0)
                    segs = ev.get("segs", [])
                    txt = "".join(s.get("utf8", "") for s in segs).replace("\n", " ").strip()
                    if txt:
                        lines.append(f"[{sec_to_mmss(t_ms / 1000.0)}] {txt}")
            except Exception:
                lines.append(re.sub(r"<[^>]+>", " ", raw_data)[:15000])
            transcript = "\n".join(lines).strip()
            if transcript:
                return title, duration, transcript[:18000], True
        except Exception as exc:
            log.warning("Gagal ambil subtitle track %s: %s", url, exc)
    fallback = [f"Judul Video: {title}", f"Durasi Total: {sec_to_mmss(duration)}"]
    if chapters:
        fallback.append("Daftar Bab (Chapters):")
        for ch in chapters:
            fallback.append(f"- [{sec_to_mmss(ch.get('start_time', 0))} - {sec_to_mmss(ch.get('end_time', 0))}] {ch.get('title', '')}")
    if description:
        fallback.append(f"Deskripsi Video:\n{description}")
    if len(fallback) <= 2 and duration <= 0:
        raise RuntimeError("Video ini tidak memiliki transkrip maupun informasi bab.")
    return title, duration, "\n".join(fallback), False


def fetch_timed_subtitles(url: str, offset_sec: float = 0, end_sec: Optional[float] = None):
    try:
        info = _extract_yt_info_safe(url)
        track_url = _pick_best_track(info)
        if not track_url:
            return []
        parsed = json.loads(_fetch_single_subtitle_track(track_url))
    except Exception as exc:
        log.warning("fetch_timed_subtitles gagal: %s", exc)
        return []
    events = parsed.get("events", [])
    raw_cues: list[tuple[float, float, str]] = []
    for idx, ev in enumerate(events):
        segs = ev.get("segs", [])
        txt = re.sub(r"\s+", " ", "".join(s.get("utf8", "") for s in segs).replace("\n", " ")).strip()
        if not txt:
            continue
        st = float(ev.get("tStartMs", 0)) / 1000.0
        en = st + max(0.4, float(ev.get("dDurationMs", 2000)) / 1000.0)
        if idx + 1 < len(events):
            nxt = float(events[idx + 1].get("tStartMs", 0)) / 1000.0
            if nxt > st and en > nxt:
                en = nxt
        raw_cues.append((st, en, txt))
    final: list[tuple[float, float, str]] = []
    for st, en, txt in raw_cues:
        if end_sec is not None:
            if en <= offset_sec or st >= end_sec:
                continue
            st = max(0.0, st - offset_sec)
            en = min(float(end_sec - offset_sec), en - offset_sec)
        if en - st < 0.25:
            continue
        words = txt.split(" ")
        if len(words) > 6:
            chunks = [" ".join(words[i:i + 5]) for i in range(0, len(words), 5)]
            step = (en - st) / len(chunks)
            for i, ch in enumerate(chunks):
                final.append((round(st + i * step, 2), round(st + (i + 1) * step, 2), ch))
        else:
            final.append((round(st, 2), round(en, 2), txt))
    return final

# ---------------------------------------------------------------- AI
def ydl_http_json(url: str, payload=None, headers=None, raw_bytes=None):
    import urllib.request
    import urllib.error
    data = raw_bytes
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="ignore"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        try:
            return e.code, {"_http_error": json.loads(body).get("error", {}).get("message", body[:500])}
        except Exception:
            return e.code, {"_http_error": body[:500]}
    except Exception as e:
        return 0, {"_http_error": str(e)}


def call_ai_provider(provider: str, model_id: Optional[str], api_key: str, prompt: str):
    if provider == "Google Gemini":
        candidates = []
        if model_id:
            candidates.append(model_id)
        for fb in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-latest"]:
            if fb not in candidates:
                candidates.append(fb)
        payload = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.4}}
        last_err = "Model Gemini tidak ditemukan."
        for m in candidates:
            for ver in ["v1beta", "v1"]:
                endpoint = f"https://generativelanguage.googleapis.com/{ver}/models/{m}:generateContent?key={api_key}"
                code, res = ydl_http_json(endpoint, payload=payload, headers={"Content-Type": "application/json"})
                if code == 200 and "candidates" in res:
                    return res["candidates"][0]["content"]["parts"][0]["text"].strip(), m
                last_err = res.get("_http_error", f"HTTP {code}")
                if code in (400, 401, 403) and "API key" in last_err:
                    raise RuntimeError(last_err)
        raise RuntimeError(last_err)
    endpoint_map = {
        "Groq (Super Cepat)": "https://api.groq.com/openai/v1/chat/completions",
        "OpenAI (ChatGPT)": "https://api.openai.com/v1/chat/completions",
        "DeepSeek": "https://api.deepseek.com/chat/completions",
        "OpenRouter": "https://openrouter.ai/api/v1/chat/completions",
    }
    endpoint = endpoint_map.get(provider, "https://api.openai.com/v1/chat/completions")
    payload = {"model": model_id or "gpt-4o-mini", "messages": [{"role": "system", "content": "Kamu editor video profesional. Balas HANYA JSON array valid tanpa markdown."}, {"role": "user", "content": prompt}], "temperature": 0.4}
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": "YTClipperServer/1.0"}
    code, res = ydl_http_json(endpoint, payload=payload, headers=headers)
    if code != 200 or "choices" not in res:
        raise RuntimeError(res.get("_http_error", f"HTTP {code}"))
    return res["choices"][0]["message"]["content"].strip(), model_id or "gpt-4o-mini"


def run_ai_analysis(url: str, api_key: str, provider: str, model: Optional[str]):
    title, duration, transcript, has_full = fetch_transcript_text(url)
    dur_str = sec_to_mmss(duration)
    mode_note = "transkrip" if has_full else "chapters & deskripsi"
    prompt = (
        f'Kamu adalah editor video profesional untuk YouTube Shorts, Reels, dan TikTok. '
        f'Berikut data video berjudul "{title}" (durasi {dur_str}):\n\n{transcript}\n\n'
        f'Temukan 4 potongan segmen terbaik (durasi masing-masing 30-75 detik, timestamp tidak melebihi durasi total) '
        f'berkategori "VIRAL" (hook emosional) dan "DAGING" (ilmu padat). '
        f'Balas HANYA JSON array valid tanpa markdown: '
        f'[{{"type": "VIRAL", "title": "Judul", "start": "MM:SS", "end": "MM:SS", "reason": "Alasan"}}]'
    )
    raw_text, used_model = call_ai_provider(provider, model, api_key, prompt)
    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
    m = re.search(r"\[.*\]", raw_text, flags=re.DOTALL)
    if m:
        raw_text = m.group(0)
    clips = json.loads(raw_text)
    if not isinstance(clips, list) or not clips:
        raise RuntimeError("AI tidak mengembalikan daftar klip yang valid.")
    log.info("AI (%s, %s, %s) menemukan %d klip", provider, used_model, mode_note, len(clips))
    return clips, title, duration


# ---------------------------------------------------------------- subtitle files
def fmt_srt_time(sec: float) -> str:
    ms = int(round((sec - int(sec)) * 1000))
    total = int(sec)
    return f"{total // 3600:02d}:{(total // 60) % 60:02d}:{total % 60:02d},{ms:03d}"


def fmt_ass_time(sec: float) -> str:
    cs = int(round((sec - int(sec)) * 100))
    total = int(sec)
    return f"{total // 3600:d}:{(total // 60) % 60:02d}:{total % 60:02d}.{cs:02d}"


def write_srt_file(cues, srt_path: Path) -> None:
    lines = [f"{i}\n{fmt_srt_time(st)} --> {fmt_srt_time(en)}\n{txt}\n" for i, (st, en, txt) in enumerate(cues, 1)]
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def write_ass_file(cues, ass_path: Path, style_key: str, width: int, height: int) -> None:
    fsize = max(28, int(min(width, height) * 0.058))
    margin_v = int(height * 0.16)
    styles = {
        "viral_yellow": ("&H0000E6FF", "&H00000000", "&H80000000", -1, 1, 4, 2, True),
        "clean_white": ("&H00FFFFFF", "&H00101015", "&H80000000", 0, 1, 3, 1, False),
        "box_dark": ("&H00FFFFFF", "&H00000000", "&H38121218", -1, 3, 10, 0, False),
        "neon_cyber": ("&H00F2E15C", "&H00FF3D8B", "&H802A0845", -1, 1, 4, 2, True),
    }
    prim, outl, back, bold, border_style, out_w, shad_w, upper = styles.get(style_key, styles["clean_white"])
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Arial,{fsize},{prim},&H000000FF,{outl},{back},{bold},0,0,0,100,100,0,0,"
        f"{border_style},{out_w},{shad_w},2,45,45,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for st, en, txt in cues:
        disp = (txt.upper() if upper else txt).replace("\\", "").replace("{", "(").replace("}", ")")
        events.append(f"Dialogue: 0,{fmt_ass_time(st)},{fmt_ass_time(en)},Default,,0,0,0,,{disp}")
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def find_system_font() -> Optional[str]:
    for fp in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/system/fonts/Roboto-Bold.ttf"]:
        if os.path.isfile(fp):
            return fp
    return None


def escape_drawtext_str(txt: str) -> str:
    s = txt.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%").replace(",", "\\,").replace("[", "\\[").replace("]", "\\]")
    return s


def build_drawtext_chain(cues, style_key: str, width: int, height: int) -> str:
    font_path = find_system_font()
    font_opt = f"fontfile='{font_path.replace(chr(92), '/').replace(':', chr(92) + ':')}':" if font_path else ""
    fsize = max(22, int(min(width, height) * 0.048))
    y_expr = "h*0.78-th/2"
    style_params = {
        "viral_yellow": ("fontcolor=0xFFE60D:borderw=4:bordercolor=black", True),
        "clean_white": ("fontcolor=white:borderw=3:bordercolor=0x101015", False),
        "box_dark": ("fontcolor=white:box=1:boxcolor=black@0.78:boxborderw=14:borderw=0", False),
        "neon_cyber": ("fontcolor=0x5CEBF5:borderw=4:bordercolor=0x8B3DFF", True),
    }
    s_opts, upper = style_params.get(style_key, style_params["clean_white"])
    filters = []
    for st, en, txt in cues[:25]:
        disp = txt.upper() if upper else txt
        filters.append(f"drawtext={font_opt}text='{escape_drawtext_str(disp)}':fontsize={fsize}:{s_opts}:x=(w-text_w)/2:y={y_expr}:enable='between(t,{st},{en})'")
    return ",".join(filters)

# ---------------------------------------------------------------- ffmpeg encode
def get_target_dimensions(fmt: str, ratio: str, src_w: int, src_h: int):
    base_short = 1080 if fmt == "1080p" else (480 if fmt == "480p" else 720)
    if ratio == "9:16_blur":
        base_short = min(base_short, 720)
    if ratio in ("9:16_blur", "9:16_crop"):
        w = base_short
        h = 1920 if base_short == 1080 else (854 if base_short == 480 else 1280)
        return w, h
    if ratio == "16:9":
        h = base_short
        w = 1920 if base_short == 1080 else (854 if base_short == 480 else 1280)
        return w, h
    w = src_w if (src_w and src_w % 2 == 0) else (src_w - 1 if src_w else 1280)
    h = src_h if (src_h and src_h % 2 == 0) else (src_h - 1 if src_h else 720)
    return max(320, w), max(320, h)


def run_ffmpeg_encode(in_args, filter_args, map_args, final_path: Path):
    if not FFMPEG_BIN:
        return False, "Binary FFmpeg tidak tersedia di server."
    for v_opts in [
        ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p"],
        ["-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p"],
    ]:
        cmd = [FFMPEG_BIN, "-y", "-threads", "2", *in_args, *filter_args, *map_args, *v_opts, "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(final_path)]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
            if proc.returncode == 0 and final_path.exists() and final_path.stat().st_size > 1024:
                return True, ""
            last_err = proc.stderr.decode("utf-8", errors="ignore")[-2000:]
        except Exception as e:
            last_err = str(e)
    return False, last_err


def process_video_with_effects(downloaded: Path, final_path: Path, fmt: str, ratio: str, sub_style: str, cues, is_cutting: bool, s_sec: int, e_sec: int, src_w: int, src_h: int, temp_dir: Path, temp_tag: str):
    if not FFMPEG_BIN:
        raise RuntimeError("FFmpeg tidak tersedia untuk render efek.")
    out_w, out_h = get_target_dimensions(fmt, ratio, src_w, src_h)
    trim_args = ["-ss", str(s_sec), "-t", str(max(1, e_sec - s_sec))] if is_cutting else []
    if ratio == "9:16_blur":
        base_chain = (f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},boxblur=10:1[bg];"
                      f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fg];"
                      f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    elif ratio == "9:16_crop":
        base_chain = f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1"
    elif ratio == "16:9":
        base_chain = (f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},boxblur=10:1[bg];"
                      f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fg];"
                      f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    else:
        base_chain = "[0:v]scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1"
    has_cues = (sub_style != "none") and bool(cues)
    if has_cues and ffmpeg_has_ass():
        ass_path = temp_dir / f"{temp_tag}burn.ass"
        write_ass_file(cues, ass_path, sub_style, out_w, out_h)
        esc_ass = str(ass_path).replace("\\", "/").replace(":", "\\:")
        in_args = [*trim_args, "-i", str(downloaded)]
        ok, _ = run_ffmpeg_encode(in_args, ["-filter_complex", f"{base_chain},ass='{esc_ass}'[vsub]"], ["-map", "[vsub]", "-map", "0:a?"], final_path)
        if ok:
            return f"{out_w}x{out_h} MP4"
    if has_cues and ffmpeg_has_drawtext():
        dt_chain = build_drawtext_chain(cues, sub_style, out_w, out_h)
        if dt_chain:
            in_args = [*trim_args, "-i", str(downloaded)]
            ok, _ = run_ffmpeg_encode(in_args, ["-filter_complex", f"{base_chain},{dt_chain}[vsub]"], ["-map", "[vsub]", "-map", "0:a?"], final_path)
            if ok:
                return f"{out_w}x{out_h} MP4"
    in_args = [*trim_args, "-i", str(downloaded)]
    ok, err = run_ffmpeg_encode(in_args, ["-filter_complex", f"{base_chain}[vbase]"], ["-map", "[vbase]", "-map", "0:a?"], final_path)
    if not ok:
        raise RuntimeError(f"Render FFmpeg gagal: {err}")
    return f"{out_w}x{out_h} MP4"


# ---------------------------------------------------------------- job worker
def run_clip_job(job_id: str, req: ClipRequest) -> None:
    job = jobs[job_id]
    temp_tag = f"_tmp_{job_id}_"
    try:
        cleanup_old_outputs()
        if not is_valid_youtube_url(req.url):
            raise ValueError("Tautan tidak valid! Gunakan link youtube.com atau youtu.be.")
        is_cutting = bool(req.start and req.end)
        s_sec = e_sec = 0
        if is_cutting:
            s_sec = time_to_sec(req.start or "00:00")
            e_sec = time_to_sec(req.end or "00:00")
            if e_sec <= s_sec:
                raise ValueError("Waktu Selesai harus lebih besar dari Mulai!")
        # AI mode: cari momen dulu, pakai klip pertama kalau start/end kosong
        if req.ai_mode:
            _set_progress(job_id, 10, "AI menganalisis transkrip untuk cari momen viral...")
            if not req.api_key:
                raise ValueError("ai_mode=True butuh api_key provider AI di body request.")
            clips, _title, _dur = run_ai_analysis(req.url, req.api_key, req.provider, req.model)
            _update_job(job_id, ai_clips=clips)
            if not is_cutting and clips:
                first = clips[0]
                req.start, req.end = str(first.get("start", "00:00")), str(first.get("end", "00:45"))
                s_sec, e_sec = time_to_sec(req.start), time_to_sec(req.end)
                is_cutting = True
                log.info("[%s] AI pilih klip pertama %s-%s", job_id, req.start, req.end)
        # Subtitle (timed) — ambil dulu supaya tahu ada atau tidak
        sub_cues = []
        if req.sub_style != "none":
            _set_progress(job_id, 20, "Mengecek ketersediaan subtitle video...")
            sub_cues = fetch_timed_subtitles(req.url, s_sec if is_cutting else 0, e_sec if is_cutting else None)
            log.info("[%s] Subtitle ditemukan: %d baris", job_id, len(sub_cues))
        # Format yt-dlp: JANGAN minta bv*+ba kalau ffmpeg tidak ada
        if req.format == "m4a":
            fmt_str = "ba[ext=m4a]/ba/b"
            fmt_sort = ["acodec:m4a", "abr"]
        else:
            target_res = "1080" if req.format == "1080p" else ("480" if req.format == "480p" else "720")
            fmt_str = "bv*+ba/b" if FFMPEG_BIN else "b[ext=mp4]/b"
            fmt_sort = [f"res:{target_res}", "vcodec:h264", "acodec:m4a", "ext:mp4:m4a"]
            if not FFMPEG_BIN:
                log.warning("[%s] FFmpeg tidak ada, pakai format file tunggal %s", job_id, fmt_str)
        _set_progress(job_id, 30, "Mengunduh video dari YouTube...")
        downloaded: Optional[Path] = None
        src_w = src_h = 0
        last_error: Optional[Exception] = None
        for idx, clients in enumerate([["tv_embedded", "android", "ios"], ["visionos", "mweb"], None]):
            ydl_opts: dict[str, Any] = {
                "outtmpl": str(OUTPUT_DIR / f"{temp_tag}%(title).50s.%(ext)s"),
                "noplaylist": True, "overwrites": True, "socket_timeout": 25, "retries": 3,
                "format": fmt_str, "format_sort": fmt_sort,
                "logger": LiveLogger(job_id), "noprogress": False,
            }
            if FFMPEG_BIN:
                ydl_opts["ffmpeg_location"] = os.path.dirname(FFMPEG_BIN)
                if req.format != "m4a":
                    ydl_opts["merge_output_format"] = "mp4"
                if is_cutting:
                    ydl_opts["download_ranges"] = download_range_func(None, [(s_sec, e_sec)])
                    ydl_opts["force_keyframes_at_cuts"] = True
            if clients is not None:
                ydl_opts["extractor_args"] = {"youtube": {"player_client": clients}}
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(req.url, download=True)
                    if req.format != "m4a" and info:
                        src_w = info.get("width") or 0
                        src_h = info.get("height") or 0
                    downloaded = Path(ydl.prepare_filename(info))
                    if req.format != "m4a" and not str(downloaded).endswith(".mp4") and Path(str(downloaded).rsplit(".", 1)[0] + ".mp4").exists():
                        downloaded = Path(str(downloaded).rsplit(".", 1)[0] + ".mp4")
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                log.error("[%s] Jalur download #%d gagal: %s", job_id, idx + 1, exc)
                for f in OUTPUT_DIR.iterdir():
                    if f.name.startswith(temp_tag) or f.suffix in (".part", ".ytdl"):
                        try:
                            f.unlink()
                        except Exception:
                            pass
        if last_error is not None:
            raise last_error
        if not downloaded or not downloaded.exists():
            candidates = [p for p in OUTPUT_DIR.iterdir() if p.name.startswith(temp_tag)]
            if candidates:
                downloaded = candidates[0]
            else:
                raise RuntimeError("File hasil download tidak ditemukan di output/.")
        _set_progress(job_id, 70, "Download selesai, memproses video...")
        raw_name = downloaded.name[len(temp_tag):] if downloaded.name.startswith(temp_tag) else downloaded.name
        base_title = os.path.splitext(raw_name)[0]
        cut_suffix = f"_{req.start.replace(':', '')}-{req.end.replace(':', '')}" if is_cutting and req.start and req.end else ""
        need_trim = is_cutting and not (FFMPEG_BIN and is_cutting)
        # m4a
        if req.format == "m4a":
            final_path = make_unique_path(OUTPUT_DIR, f"{base_title} [M4A]{cut_suffix}.m4a")
            if FFMPEG_BIN:
                trim = ["-ss", str(s_sec), "-to", str(e_sec)] if need_trim else []
                cmd = [FFMPEG_BIN, "-y", *trim, "-i", str(downloaded), "-vn", "-c:a", "aac", "-b:a", "192k", str(final_path)]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
                if proc.returncode != 0 or not final_path.exists():
                    shutil.move(str(downloaded), str(final_path))
            else:
                shutil.move(str(downloaded), str(final_path))
        elif req.ratio != "asli" or sub_cues:
            final_path = make_unique_path(OUTPUT_DIR, f"{base_title} [{req.format.upper()}]{cut_suffix}.mp4")
            try:
                process_video_with_effects(downloaded, final_path, req.format, req.ratio, req.sub_style, sub_cues, need_trim, s_sec, e_sec, src_w, src_h, OUTPUT_DIR, temp_tag)
            except Exception as render_err:
                log.warning("[%s] Render efek gagal, simpan file mentah: %s", job_id, render_err)
                rescue = make_unique_path(OUTPUT_DIR, f"{base_title} [{req.format.upper()}]{cut_suffix} [RAW].mp4")
                shutil.move(str(downloaded), str(rescue))
                final_path = rescue
        elif need_trim and FFMPEG_BIN:
            final_path = make_unique_path(OUTPUT_DIR, f"{base_title} [{req.format.upper()}]{cut_suffix}.mp4")
            cmd = [FFMPEG_BIN, "-y", "-ss", str(s_sec), "-to", str(e_sec), "-i", str(downloaded), "-c", "copy", "-avoid_negative_ts", "make_zero", str(final_path)]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
            if proc.returncode != 0 or not final_path.exists():
                shutil.move(str(downloaded), str(final_path))
        else:
            ext = downloaded.suffix or ".mp4"
            final_path = make_unique_path(OUTPUT_DIR, f"{base_title} [{req.format.upper()}]{cut_suffix}{ext}")
            shutil.move(str(downloaded), str(final_path))
        srt_path = None
        if sub_cues:
            srt_path = final_path.with_suffix(".srt")
            write_srt_file(sub_cues, srt_path)
        for f in OUTPUT_DIR.iterdir():
            if f.name.startswith(temp_tag):
                try:
                    f.unlink()
                except Exception:
                    pass
        _update_job(job_id, status="done", progress=100, message="Selesai", filename=final_path.name,
                    download_url=f"/api/download/{job_id}",
                    srt_url=f"/api/download/{job_id}?srt=1" if srt_path and srt_path.exists() else None)
        log.info("[%s] Selesai: %s", job_id, final_path.name)
    except Exception as exc:
        # Simpan error LENGKAP, jangan dipotong 105 karakter seperti di aplikasi lama.
        log.exception("[%s] Job gagal: %s", job_id, exc)
        _update_job(job_id, status="error", progress=0, message="Gagal", error=str(exc))

# ---------------------------------------------------------------- FastAPI app
app = FastAPI(title="YT Clipper Server", version="1.0.0", description="Backend clipper YouTube + AI + subtitle. Kerja berat di server, HP hanya kirim link.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health():
    return {
        "status": "ok",
        "ffmpeg": bool(FFMPEG_BIN),
        "ffmpeg_path": FFMPEG_BIN,
        "ffmpeg_ass": ffmpeg_has_ass() if FFMPEG_BIN else False,
        "ffmpeg_drawtext": ffmpeg_has_drawtext() if FFMPEG_BIN else False,
        "jobs": len(jobs),
        "output_dir": str(OUTPUT_DIR),
    }


@app.post("/api/clip", response_model=JobStatus, status_code=202)
def create_clip(req: ClipRequest, background_tasks: BackgroundTasks):
    if not req.url or not is_valid_youtube_url(req.url):
        raise HTTPException(status_code=400, detail="Tautan tidak valid! Gunakan link youtube.com atau youtu.be.")
    if req.format not in ("720p", "1080p", "480p", "m4a"):
        raise HTTPException(status_code=400, detail="format harus 720p, 1080p, 480p, atau m4a.")
    if req.ratio not in ("asli", "9:16_crop", "9:16_blur", "16:9"):
        raise HTTPException(status_code=400, detail="ratio harus asli, 9:16_crop, 9:16_blur, atau 16:9.")
    if req.sub_style not in ("none", "viral_yellow", "clean_white", "box_dark", "neon_cyber"):
        raise HTTPException(status_code=400, detail="sub_style tidak dikenal.")
    if (req.start and not req.end) or (not req.start and req.end):
        raise HTTPException(status_code=400, detail="Isi kedua waktu (start & end) atau kosongkan keduanya.")
    if req.ai_mode and not req.api_key:
        raise HTTPException(status_code=400, detail="ai_mode=True butuh api_key provider AI di body request.")
    job = _new_job(req)
    # BackgroundTasks + thread: proses jalan di background, klien polling /api/jobs/{id}
    background_tasks.add_task(lambda: threading.Thread(target=run_clip_job, args=(job["job_id"], req), daemon=True).start())
    return JobStatus(**{k: job[k] for k in JobStatus.model_fields})


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} tidak ditemukan.")
    return JobStatus(**{k: job[k] for k in JobStatus.model_fields})


@app.get("/api/jobs")
def list_jobs():
    return [JobStatus(**{k: j[k] for k in JobStatus.model_fields}) for j in jobs.values()]


@app.get("/api/download/{job_id}")
def download_job(job_id: str, srt: int = 0):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} tidak ditemukan.")
    if job["status"] != "done" or not job.get("filename"):
        raise HTTPException(status_code=409, detail=f"Job belum selesai (status: {job['status']}). Cek /api/jobs/{job_id} dulu.")
    path = OUTPUT_DIR / job["filename"]
    if srt:
        srt_path = path.with_suffix(".srt")
        if not srt_path.exists():
            raise HTTPException(status_code=404, detail="File .srt tidak tersedia untuk job ini.")
        return FileResponse(srt_path, media_type="text/plain", filename=srt_path.name)
    if not path.exists():
        raise HTTPException(status_code=404, detail="File hasil sudah dibersihkan (lebih dari 1 jam). Buat job baru.")
    media = "audio/mp4" if path.suffix.lower() == ".m4a" else "video/mp4"
    return FileResponse(path, media_type=media, filename=path.name)
