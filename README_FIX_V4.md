# FIX v4 — yt-dlp tidak melihat FFmpeg saat download klip (8 Des 2026)

Patch lokal di `~/workspace/yt-clipper-fix/`. **BELUM di-push ke GitHub** —
file ini dan patch di bawah masih menunggu Yusuf setuju sebelum di-push / PR.

## Gejala baru (8 Des 2026, 08:06–08:07 WIB, sesudah v3 terpasang)

- Status aplikasi sudah **"Siap (FFmpeg Aktif)"** — v3 bekerja, binary
  `libffmpeg.so` berhasil dijalankan langsung dari `nativeLibraryDir`.
- Tapi saat tekan download (720p, 9:16 Shorts Full, subtitle Viral Pop,
  watermark aktif) muncul:
  > `Gagal: ERROR: You have requested downloading the video partially, but ffmpeg is not installed. Aborting`

## Akar masalah (dicek dari source yt-dlp 2026.12.6)

1. Error itu hanya muncul saat download **klip / sebagian video**
   (`download_ranges` aktif → `section_start`/`section_end` terisi).
   Pemicunya di `yt_dlp/YoutubeDL.py` (~baris 3483):
   downloader yang dipilih bukan `FFmpegFD`, ada `section_start`/`section_end`,
   dan `FFmpegFD.available()` bernilai `False`.
2. `FFmpegFD.available()` di `yt_dlp/downloader/external.py`:
   ```python
   @classmethod
   def available(cls, path=None):
       # TODO: Fix path for ffmpeg
       # Fixme: This may be wrong when --ffmpeg-location is used
       return FFmpegPostProcessor().available
   ```
   Ia membuat `FFmpegPostProcessor()` **tanpa downloader**, jadi
   `ffmpeg_location` yang dikirim app lewat `ydl_opts` TIDAK dibaca sama
   sekali. Yang dibaca hanya ContextVar
   `FFmpegPostProcessor._ffmpeg_location` — kalau kosong, ia cari `ffmpeg`
   di PATH sistem, yang tidak ada di Android. Jadi: app-nya bisa menjalankan
   FFmpeg, tapi yt-dlp tidak bisa melihatnya untuk download klip.
   Download penuh (tanpa potongan) tidak kena error ini karena tidak lewat
   cek tersebut; merge `bv*+ba` juga aman karena `FFmpegMergerPP` dibuat
   DENGAN downloader sehingga membaca `ffmpeg_location`.

## Yang berubah (`main.py` — `run_ytdlp` saja)

- **Set ContextVar di thread download** (thread yang sama dengan
  `extract_info`), sebelum `YoutubeDL` dibuat:
  ```python
  from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor as _FFPP
  _FFPP._ffmpeg_location.set(FFMPEG_BIN)
  ```
  Lalu cek `FFmpegFD.available()` dan tulis hasilnya ke
  `ytclipper_ffmpeg_diag.log` (`v4 ContextVar=... FFmpegFD.available()=...`).
- **Fallback aman:** `download_ranges` hanya dipakai kalau
  `ytdlp_sees_ffmpeg` True. Kalau tetap False, video penuh di-download,
  lalu klip dipotong lokal dengan FFmpeg app — jalur
  `need_ffmpeg_trim` sudah ada dan menangani itu (di cabang m4a, efek,
  maupun potong polos). Flag `already_cut_by_ydl` juga diperbaiki: hanya
  True kalau `download_ranges` benar-benar dipakai, supaya potong lokal
  tidak terlewat.
- Semua dibungkus `try/except` + `_diag_log`, jadi kalau versi yt-dlp di
  HP tidak punya ContextVar itu, app tetap jalan seperti v3.

## Verifikasi lokal (8 Des 2026, 08:12 WIB)

- `python3 -m py_compile main.py` → **PASS**
- Uji mekanisme dengan yt-dlp 2026.12.6 + binary disalin jadi
  `libffmpeg.so` + `PATH` dibersihkan (simulasi Android, tanpa `ffmpeg`
  di PATH):
  - `FFmpegFD.available()` tanpa ContextVar = **False** (bug ter-reproduksi)
  - setelah `FFmpegPostProcessor._ffmpeg_location.set('/tmp/.../libffmpeg.so')` = **True**
  - `_determine_executables` memetakan path `libffmpeg.so` dengan benar.
- **Belum** dites di HP Android asli — itu justru langkah berikutnya.

## Yang Yusuf perlu lakukan selanjutnya

1. **Setuju push patch ini** (Kay yang push ke GitHub, branch baru + PR).
2. Merge PR, tunggu CI hijau (build.yml v3 hard-fail sudah di `main`).
3. Install APK baru, coba download klip 720p lagi:
   - Kalau berhasil → selesai.
   - Kalau masih gagal → kirim `Download/YTClipper/ytclipper_ffmpeg_diag.log`.
     Baris `v4 ContextVar=... FFmpegFD.available()=...` akan menunjukkan
     apakah yt-dlp akhirnya melihat FFmpeg atau tidak.

## File yang diubah (v4)

- `main.py` — ContextVar + cek `FFmpegFD.available()` + fallback tanpa
  `download_ranges` + perbaikan `already_cut_by_ydl` di `run_ytdlp()`
- `README_FIX_V4.md` — file ini (baru)
- `.github/workflows/build.yml` — TIDAK berubah (v3 hard-fail sudah di `main`)
