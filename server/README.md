# yt-clipper-server

Backend server untuk **YT Clipper Pro AI** (versi server, opsi 2).

HP / klien hanya kirim link YouTube. Semua kerja berat — download
yt-dlp, AI cari momen, potong klip, subtitle burn-in, ubah rasio
9:16 — dikerjakan di server ini, yang jalan 24 jam di cloud.
Laptop mati pun tidak masalah, asal servernya di cloud
(Render / Fly.io / VPS), bukan di laptop.

Ini menggantikan aplikasi Kivy lama yang FFmpeg-nya harus
dibungkus manual di HP dan sering gagal dengan error:

> `ffmpeg is not installed. aborting`

Di server, FFmpeg adalah FFmpeg sistem (`apt install ffmpeg`),
jadi tidak ada lagi masalah binary Linux vs Android.

## Struktur

```
yt-clipper-server/
  app/main.py            FastAPI + yt-dlp + ffmpeg + AI
  requirements.txt       fastapi, uvicorn, yt-dlp, requests, pydantic
  Dockerfile             python:3.11-slim + apt install ffmpeg
  render.yaml            deploy gratis di Render (Docker)
  fly.toml               alternatif deploy di Fly.io
  output/                hasil MP4/M4A + .srt (dibersihkan > 1 jam)
  README.md              file ini
```

## Endpoint

| Method | Path | Keterangan |
|---|---|---|
| GET | `/health` | Status server + FFmpeg terdeteksi atau tidak |
| POST | `/api/clip` | Buat job baru, return `job_id` (202) |
| GET | `/api/jobs/{job_id}` | Status, progress, error lengkap, `download_url` |
| GET | `/api/jobs` | Daftar semua job di memori |
| GET | `/api/download/{job_id}` | Download MP4/M4A hasil |
| GET | `/api/download/{job_id}?srt=1` | Download file `.srt` hasil |

### POST /api/clip — body JSON

```json
{
  "url": "https://www.youtube.com/watch?v=xxxxx",
  "start": "00:10",
  "end": "00:55",
  "format": "720p",
  "ratio": "9:16_crop",
  "sub_style": "viral_yellow",
  "ai_mode": false,
  "api_key": "ISI_KALAU_ai_mode=true",
  "provider": "Google Gemini",
  "model": "gemini-2.5-flash"
}
```

- `format`: `720p` | `1080p` | `480p` | `m4a`
- `ratio`: `asli` | `9:16_crop` | `9:16_blur` | `16:9`
  - `9:16_blur` dipaksa maks 720p supaya tidak OOM.
- `sub_style`: `none` | `viral_yellow` | `clean_white` | `box_dark` | `neon_cyber`
- `ai_mode`: `true` = AI baca transkrip, cari 4 klip VIRAL/DAGING,
  lalu potong klip pertama kalau `start`/`end` kosong.
  Butuh `api_key` di request ini. Key **tidak disimpan permanen**
  dan tidak di-hardcode — hanya dipakai di memori job itu.

## Jalan lokal

```bash
cd yt-clipper-server
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
# atau: python -m uvicorn app.main:app --reload
```

Cek:

```bash
curl http://localhost:8000/health
```

Harus keluar `"ffmpeg": true`. Kalau `false`, install dulu:

```bash
# Ubuntu / Debian
sudo apt install ffmpeg
# macOS
brew install ffmpeg
```

## Contoh pakai (curl)

Buat job (tanpa AI, potong manual 10–55 detik, 9:16, subtitle kuning):

```bash
curl -X POST http://localhost:8000/api/clip \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=xxxxx","start":"00:10","end":"00:55","format":"720p","ratio":"9:16_crop","sub_style":"viral_yellow"}'
# -> {"job_id":"abc123...","status":"queued","progress":0, ...}
```

Cek status (polling tiap beberapa detik):

```bash
curl http://localhost:8000/api/jobs/abc123
# status: queued -> downloading -> processing -> done
# kalau error, field "error" berisi pesan LENGKAP (tidak dipotong)
```

Download hasil:

```bash
curl -OJ http://localhost:8000/api/download/abc123
curl -OJ "http://localhost:8000/api/download/abc123?srt=1"
```

Dengan AI (butuh API key Gemini/Groq/OpenAI/DeepSeek/OpenRouter):

```bash
curl -X POST http://localhost:8000/api/clip \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=xxxxx","format":"720p","ratio":"9:16_crop","sub_style":"viral_yellow","ai_mode":true,"api_key":"KUNCI_KAMU","provider":"Google Gemini","model":"gemini-2.5-flash"}'
```

Lalu cek `/api/jobs/{job_id}` — field `ai_clips` berisi 4 klip
yang ditemukan AI.

## Deploy di Render (gratis)

1. Push folder ini ke repo GitHub baru / repo yang sama.
2. Di https://dashboard.render.com → New → Web Service →
   pilih repo, Runtime: **Docker**.
3. Render membaca `render.yaml` otomatis. Tunggu build selesai.
4. Cek `https://<nama-service>.onrender.com/health`.

Catatan Render free: service tidur setelah tidak dipakai
15 menit, request pertama setelah tidur bisa lambat 30–60 detik.
Itu normal di paket gratis.

## Deploy di Fly.io (opsional)

```bash
fly launch
fly deploy
fly open
```

## Catatan jujur

1. **IP data center kadang diblokir YouTube.** Server di Render /
   Fly.io / VPS pakai IP data center, yang lebih sering kena
   `403 / Sign in to confirm you're not a bot` daripada IP HP
   rumahan. Kalau itu terjadi, solusinya: cookies YouTube
   (`--cookies`), proxy residensial, atau pakai yt-dlp dengan
   `player_client` lain (server ini sudah mencoba tv_embedded,
   ios, android, visionos, mweb secara bergantian).
   Fitur cookies belum ada di versi ini — sengaja, supaya tidak
   ada kredensial yang tersimpan di server.
2. **Subtitle ASS butuh libass.** Di Docker Debian, `apt install
   ffmpeg` biasanya sudah membawa libass. Kalau di server lain
   libass tidak ada, server fallback ke drawtext, lalu fallback
   ke render tanpa subtitle — tidak crash, file mentah tetap
   disimpan.
3. **Hasil dibersihkan setelah 1 jam.** File di `output/` yang
   lebih tua dari 1 jam dihapus otomatis. Download segera setelah
   job selesai. Di Render free, disk juga tidak persisten antar
   restart — itu wajar.
4. **Jangan hardcode API key.** Key AI hanya dikirim per-request
   dari HP, tidak disimpan di server, tidak masuk log.
5. **Hanya untuk video yang boleh diunduh.** Hormati hak cipta
   dan ToS YouTube — pakai untuk video sendiri / yang diizinkan.
