# FIX v6 — Rebuild FFmpeg: subtitle bisa dibakar + download per-klip balik

Tanggal: 8 Des 2026. Laporan Yusuf 11:02 WIB: aplikasi sudah jalan dan crop,
tapi (1) subtitle tidak masuk ke video, (2) resolusi tidak sesuai pilihan.

## Akar masalah (sudah dibuktikan, bukan tebakan)

### 1. Subtitle tidak masuk — FFmpeg APK tidak punya filter subtitle
- Subtitle video sebenarnya KETEMU (nama file ada `[SUB]`, tidak ada catatan
  "(Tanpa subtitle)"). Tapi `process_video_with_effects` membakar subtitle
  lewat filter `ass` dulu, lalu `drawtext` — dan keduanya TIDAK ADA di FFmpeg
  APK ini.
- Penyebab: `build.yml` lama membangun FFmpeg tanpa freetype dan tanpa libass.
  `drawtext` butuh freetype, `ass`/`subtitles` butuh libass. Keduanya tidak
  pernah di-build. Aplikasi lama diam-diam render tanpa subtitle (jatuh ke
  jalur polos), tapi nama file tetap `[SUB]` dan status tetap "Selesai".
- Bukti: `grep freetype|libass build.yml` = tidak ada; `ffmpeg_has_ass()` /
  `ffmpeg_has_drawtext()` di HP pasti False karena filter-nya memang tidak
  dikompilasi.

### 2. Download per-klip mati — FFmpeg APK tidak punya network
- Begitu `download_ranges` terisi, yt-dlp memilih FFmpegFD sebagai
  downloader, dan FFmpegFD menyerahkan URL https YouTube langsung ke ffmpeg.
  FFmpeg APK dibangun `--disable-network`, jadi tidak bisa buka URL apa pun
  dan mati "ffmpeg exited with code 8" (error v4, 8 Des 09:01).
- v5 mengakalinya dengan menghapus `download_ranges` (download penuh + potong
  lokal). Itu jalan, tapi boros kuota.

## Perubahan v6 — aplikasi (`main.py`)

1. **Dua fase download klip** (ganti penghapusan total di v5):
   - Fase 1 (hemat kuota): `download_ranges` dipakai lagi di semua jalur
     client — butuh ffmpeg bernetwork (build.yml v6).
   - Fase 2 (pengaman, perilaku v5): kalau SEMUA jalur gagal di fase 1
     (mis. ffmpeg HP masih yang lama), ulangi TANPA ranges: download penuh
     lalu potong lokal. Jadi klip tetap jalan di APK lama maupun baru.
   - `already_cut_by_ydl` hanya True kalau fase ranges yang berhasil.
   - Label UI dikembalikan: "Hanya segmen menit yang dipilih saja yang
     diunduh (hemat kuota)."
2. **Subtitle jujur** (tidak diam-diam lagi):
   - `process_video_with_effects` mencatat `self._last_sub_burned`: True hanya
     kalau render ass/drawtext berhasil.
   - Kalau subtitle diminta + ketemu tapi tidak terbakar, aplikasi menulis
     peringatan di log: "Peringatan: subtitle tidak masuk ke video — filter
     drawtext/ass tidak tersedia di FFmpeg HP ini." dan pesan selesai jadi
     "Selesai (... ) (Tanpa subtitle): ...".
   - Dengan FFmpeg v6, peringatan ini TIDAK muncul karena filter-nya ada.

## Perubahan v6 — build (`build.yml`, HARUS ditempel manual)

GitHub App tidak bisa push file workflow (403), jadi file ini HARUS ditempel
manual oleh Yusuf di web GitHub (lihat "Cara pasang" di bawah).

Yang ditambahkan sebelum build FFmpeg (semua statis, untuk arm64, API 24):
- **OpenSSL 3.4.1** (`android-arm64`, `no-shared no-tests`) — TLS/https
  untuk FFmpegFD.
- **FreeType 2.13.3** (`--without-zlib --without-bzip2 --without-png
  --without-harfbuzz`) — filter `drawtext`.
- **FriBidi 1.0.16** — pendukung libass.
- **libass 0.17.3** (`--disable-fontconfig --disable-harfbuzz`) — filter
  `ass` / `subtitles`.

FFmpeg 7.1.1 configure berubah:
- `--disable-network` DIHAPUS.
- Tambah: `--enable-openssl --enable-libfreetype --enable-libass`,
  `--enable-protocol=https,http,tls,tcp`, `--pkg-config-flags="--static"`,
  `--extra-cflags/-ldflags` ke prefix deps, filter `drawtext,ass,subtitles`.
- Verifikasi fitur baru di akhir step, HARD FAIL kalau `strings`
  tidak menemukan `drawtext`, `subtitles`, atau `OpenSSL` di binary —
  supaya CI hijau benar-benar berarti fiturnya ada.

## Cara pasang — URUTAN PENTING

1. **Tempel `build.yml` dulu** (file ini dikirim terpisah sebagai lampiran):
   buka repo di web GitHub → `.github/workflows/build.yml` → Edit (ikon
   pensil) → hapus semua isi → tempel isi file v6 → Commit changes.
   (Commit ini memicu satu CI build dengan kode app lama + FFmpeg baru —
   itu aman.)
2. **Merge PR #5** (`fix/ffmpeg-v6` → `main`) di GitHub.
3. Tunggu CI hijau, install APK baru, tes (di bawah).
4. Kalau CI merah di step FFmpeg, buka log step itu: pesan
   "fitur FFmpeg hilang: ..." berarti salah satu library tidak ketemu
   saat configure — kirim log-nya.

## Cara tes (di HP, sesudah install APK v6)

1. Klip yang dulu gagal: video `8oRyvl-Yx3w` (BADAI - TARA DEVI), klip
   **01:21–01:52**, MP4 720p, rasio 9:16, subtitle **Clean Minimal**,
   watermark teks.
   - Harusnya: download cepat (per-klip, hemat kuota — bukan download penuh),
     hasil 720x1280, **subtitle putih terlihat di video**, watermark ada.
   - Pesan "Download per-klip gagal — coba download penuh..." TIDAK boleh
     muncul (kalau muncul, berarti FFmpeg baru tidak bernetwork — kirim
     `ytclipper_ffmpeg_diag.log`).
2. Cek filter FFmpeg (opsional, lewat log): status tetap "Siap (FFmpeg Aktif)".

## Yang BELUM diperbaiki v6

- **Resolusi 360p dari jalur client pertama.** Video BADAI punya 720p,
  tapi jalur YouTube pertama (`tv_embedded,android,ios`) hanya
  mengembalikan format 360p untuk video itu (terbukti dengan yt-dlp:
  jalur itu memilih format 18, jalur lain memilih 298 720p60+140).
  Akibatnya sumber 360p di-upscale ke 720x1280. v6 tidak mengubah
  pemilihan format — itu perbaikan terpisah (coba jalur lain kalau
  resolusi di bawah pilihan), belum dibuat.

## Rollback

- Aplikasi: tutup PR #5 tanpa merge (kode v5 tetap jalan, subtitle tetap
  tidak masuk, klip tetap download penuh).
- Build: kembalikan isi `build.yml` ke versi sebelum v6 (di `main`,
  commit sebelum tempel) — APK berikutnya kembali ke FFmpeg minimalis.
