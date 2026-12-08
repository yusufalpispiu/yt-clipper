# Fix v7 — Download per-klip lambat (CA) + resolusi tidak nyata (360p)

Tanggal: 8 Des 2026. Cabang: `fix/ffmpeg-v7`. Hanya `main.py` (tidak ada
perubahan `build.yml` — build v6.1 sudah benar, FFmpeg baru sudah terpasang
dan subtitle sudah terbukti muncul).

## Masalah 1 — Download masih lambat (download penuh lalu crop)

Laporan Yusuf 8 Des 2026 17:20 WIB: download klip masih lama, seperti
download penuh baru di-crop. Artinya fase 1 v6 (download per-klip via
FFmpegFD) gagal lalu jatuh ke fase 2 (download penuh + potong lokal).

Penyebab (terverifikasi dari binary hasil build v6.1):
- FFmpeg baru memakai OpenSSL, dan OpenSSL mencari sertifikat CA di
  `OPENSSLDIR` bawaan hasil compile: `/tmp/ffmpeg-deps/ssl`.
- Direktori itu TIDAK ADA di HP, jadi verifikasi sertifikat https gagal,
  FFmpeg tidak bisa membuka URL YouTube langsung, dan FFmpegFD gagal.
- yt-dlp lalu memakai downloader biasa (HttpFD, download penuh).
- Bukti dari binary: `strings libffmpeg.so` menunjukkan
  `OPENSSLDIR: "/tmp/ffmpeg-deps/ssl"` dan string `SSL_CERT_DIR` /
  `SSL_CERT_FILE` (OpenSSL membaca variabel itu saat runtime).

Perbaikan (kode aplikasi saja, tanpa rebuild FFmpeg):
- Di `run_ytdlp`, sebelum download: kalau direktori CA sistem Android
  `/system/etc/security/cacerts` ada dan berisi, set
  `os.environ['SSL_CERT_DIR']` ke direktori itu. Variabel ini diwariskan
  ke subprocess ffmpeg (yt-dlp FFmpegFD), jadi OpenSSL menemukan CA
  sistem HP dan https bisa dibuka. Dicatat ke diag log
  (`v7 SSL_CERT_DIR=...`).

## Masalah 2 — Resolusi tidak nyata (720p/1080p padahal sumber 360p)

Laporan Yusuf 8 Des 2026 17:11 WIB: nama file `[720P]`/`[1080P]` tapi
gambar pecah/tidak tajam. Penyebab: profil client pertama
(`tv_embedded+android+ios`) hanya mengembalikan format 18 (360p),
aplikasi langsung menerima dan meng-upscale ke 720x1280/1080x1920.

Perbaikan (kode aplikasi saja):
- Di loop percobaan, `extract_info(url, download=False)` dulu — tanpa
  download (tidak buang kuota), tapi `info['height']` sudah berisi tinggi
  format yang TERPILIH. Terbukti lokal (yt-dlp 2026.12.6, video
  `8oRyvl-Yx3w`, format `bv*+ba/b`): profil 1 -> format 18, 360p;
  profil 2 (`visionos+mweb`) -> 298+140, 720p; profil default -> 720p.
- Kalau tinggi < target pilihan user dan masih ada percobaan tersisa,
  lewati profil itu (`continue`, dicatat ke diag log + UI) dan coba
  profil berikutnya. Percobaan TERAKHIR selalu di-download (fallback
  terbaik yang ada, mis. kalau semua profil cuma kasih 360p).
- Tag resolusi di nama file tetap jujur (pakai tinggi asli, sudah ada
  sejak v3).

## Perubahan 3 — Cadangan supaya yt-dlp menemukan FFmpeg (PATH)

Di `resolve_ffmpeg_binary()`, jalur DIRECT OK sudah menambah
`nativeLibraryDir` ke PATH — tapi itu tidak cukup, karena file di sana
bernama `libffmpeg.so`, sedangkan `which('ffmpeg')` butuh nama persis
`ffmpeg`. v7 membuat symlink `ffmpeg` -> binary di `exec_dir`
(`files/ffmpeg_bin/`) lalu `exec_dir` di-PATH. Symlink dibuat ulang tiap
kali supaya tidak basi kalau `nativeLibraryDir` berubah setelah update
aplikasi. Dieksekusi lewat symlink tetap menjalankan target di
`nativeLibraryDir` (boleh exec). Semua dibungkus try/except + dicatat ke
diag log (`v7 symlink ffmpeg: ...`).

## Verifikasi sebelum push

- `python3 -m py_compile main.py` lolos.
- Diff remote `main` (9b8ee90) vs lokal = tepat patch v7 saja (4 bagian).
- Uji lokal yt-dlp (di atas): probe height per profil memberi 360p vs
  720p sesuai prediksi — desain perbaikan resolusi terbukti bekerja
  sebelum download.
- Uji lokal TIDAK BISA membuktikan eksekusi di HP (binary ARM, CA HP):
  wajib tes di HP setelah install APK v7.

## Tes di HP setelah install APK v7

1. Klip BADAI `8oRyvl-Yx3w` 01:21–01:52, 720p, 9:16, subtitle Clean
   Minimal + watermark. Harapan: download CEPAT (per-klip, bukan penuh),
   hasil 720x1280 dengan detail TAJAM (bukan upscale 360p), subtitle
   putih terlihat, watermark ada.
2. Kalau masih lambat: kirim `ytclipper_ffmpeg_diag.log` — lihat baris
   `v7 SSL_CERT_DIR=...` dan `v4 ContextVar=... FFmpegFD.available()=...`.
3. Kalau masih 360p: kirim juga baris `v7 skip resolusi ...` dari diag
   log (menunjukkan profil mana yang di-skip).
