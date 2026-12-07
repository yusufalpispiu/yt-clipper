# Perbaikan yt-clipper — FFmpeg not installed

Tanggal: 7 Des 2026
Error yang diperbaiki:
`gagal: ERROR: you have requested downloading the video quality, but ffmpeg is not installed. aborting`
+ force close saat edit subtitle + potong 9:16.

## Akar masalah
1. `build.yml` lama download `ffmpeg-linux-arm64` (binary **Linux**)
   dari eugeneware, lalu dinamai `libffmpeg.so`.
   Binary Linux tidak bisa dieksekusi di Android.
2. `main.py` lama hanya cek "file ada & >1MB", lalu langsung
   percaya itu FFmpeg. yt-dlp minta format `bv*+ba` (video+audio
   terpisah, butuh merge FFmpeg), lalu abort karena FFmpeg
   tidak bisa jalan.
3. Render 9:16 Blur 1080p terlalu berat -> OOM / force close,
   dan error di layar dipotong jadi 105 karakter.

## Yang diubah
### main.py
- `resolve_ffmpeg_binary()` baru: copy binary ke folder private
  app sebagai `ffmpeg`, `chmod +x`, lalu **TES `ffmpeg -version`**.
  Kalau gagal, return `None` — jangan pura-pura ada FFmpeg.
- `run_ytdlp()`: kalau FFmpeg `None`, pakai format file-tunggal
  `b[ext=mp4]/b` supaya **download tetap jalan tanpa merge**,
  dan tulis error lengkap ke `Download/YTClipper/ytclipper_error.log`.
- `process_video_with_effects()`: guard — kalau FFmpeg tidak ada,
  raise, lalu caller menyelamatkan file mentah (bukan crash).
- `get_target_dimensions()`: 9:16 Blur dipaksa maks 720p.
- `build_drawtext_subtitle_chain()`: maks 25 cue (dulu 45).
- `run_ffmpeg_encode()`: timeout 600 detik.

### buildozer.spec (v2.6)
- Pin `yt-dlp>=2025.11.12`.
- Hapus `android.add_libs_arm64_v8a = libs/.../libffmpeg.so`.
- Ganti jadi `android.add_assets = assets/ffmpeg`.
- Tambah izin `READ_MEDIA_VIDEO`, `READ_MEDIA_AUDIO`, `READ_MEDIA_IMAGES`.

### .github/workflows/build.yml
- Hapus download eugeneware.
- Build FFmpeg **dari source dengan Android NDK r25b**,
  `aarch64-linux-android`, API 24, FFmpeg 7.1.1, static,
  encoder mpeg4+aac, filter scale/crop/boxblur/overlay.
- Verifikasi keras: `file` harus `ARM aarch64`, ukuran >5MB,
  kalau gagal CI gagal (jangan kirim APK tanpa FFmpeg).

Catatan: build ini tanpa libx264/libass/freetype, jadi:
- 9:16 crop/blur jalan, encode pakai mpeg4 (fallback di kode).
- Subtitle ASS/drawtext mungkin tidak tersedia — kode akan
  fallback ke render tanpa subtitle, bukan force close.
  Kalau mau subtitle burn-in penuh, perlu build FFmpeg +
  libass/freetype terpisah (langkah lanjutan).

## Cara pakai
1. Copy 3 file ini menimpa file lama di repo:
   - `main.py`
   - `buildozer.spec`
   - `.github/workflows/build.yml`
2. Commit + push ke `main` di GitHub.
3. Tunggu GitHub Actions selesai, download APK dari Artifacts
   `YT-Clipper-Pro-AI-APK`.
4. Install APK baru di HP, tes:
   - Download 720p, rasio Asli, subtitle OFF -> harus selesai.
   - Lalu tes 9:16 Crop + subtitle -> kalau FFmpeg jalan,
     harus selesai tanpa force close. Kalau masih gagal,
     cek `Download/YTClipper/ytclipper_error.log`.
