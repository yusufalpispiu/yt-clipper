# FIX v5 — "ffmpeg exited with code 8" saat download klip (8 Des 2026)

## Gejala (HP Yusuf, 8 Des 2026 09:01 WIB, APK v4)

Video `https://youtu.be/8oRyvl-Yx3w`, klip manual 01:21–01:52, MP4 720p,
rasio Asli, tanpa subtitle, tanpa watermark. Status awal "Siap (FFmpeg Aktif)",
lalu 3x percobaan jalur alternatif YouTube (#1, #2, #3) semua gagal, error akhir:

```
Gagal: ERROR: ffmpeg exited with code 8
```

Ini error BARU, beda dari v4. Artinya fix v4 BEKERJA: yt-dlp sekarang melihat
FFmpeg (tidak ada lagi "ffmpeg is not installed"), tapi ffmpeg-nya sendiri
gagal saat dijalankan.

## Akar masalah — FFmpeg di APK tidak punya jaringan

Rantai penyebabnya, dicek dari source yt-dlp 2026.12.6:

1. `run_ytdlp()` v4 mengisi `download_ranges` (klip 01:21–01:52).
2. `yt_dlp/downloader/__init__.py`, `_get_suitable_downloader()`:
   ```python
   if (info_dict.get('section_start') or info_dict.get('section_end')) and FFmpegFD.can_download(info_dict):
       return FFmpegFD
   ```
   Begitu ada section, yt-dlp memilih **FFmpegFD** sebagai downloader.
3. `FFmpegFD._call_downloader()` menyerahkan URL https YouTube (googlevideo)
   langsung ke ffmpeg sebagai input: `ffmpeg -y -ss 81 -t 31 -i https://...`.
4. FFmpeg di APK ini dibangun di `build.yml` dengan **`--disable-network`**
   (baris 73). Binary itu tidak punya protokol http/https sama sekali, jadi
   tidak bisa membuka URL apa pun dan mati — yt-dlp melaporkannya sebagai
   "ffmpeg exited with code 8" (`yt_dlp/downloader/external.py`).

Bukti lokal (yt-dlp 2026.12.6, video & format yang sama persis, PATH
dibersihkan seperti Android, ContextVar v4 diset):

```
formats terpilih: [('298', 'mp4', 'https'), ('140', 'm4a', 'https')]
format 298: tanpa-ranges -> HttpFD | dengan-ranges -> FFmpegFD
format 140: tanpa-ranges -> HttpFD | dengan-ranges -> FFmpegFD
```

Jadi: dengan `download_ranges` → FFmpegFD → ffmpeg diminta buka URL →
gagal (tanpa jaringan). Tanpa `download_ranges` → **HttpFD** (downloader
bawaan yt-dlp, yang mengunduh https sendiri) → download jalan.

## Perbaikan (v5, hanya `main.py`)

- `download_ranges` **tidak pernah dipakai lagi**, walaupun
  `ytdlp_sees_ffmpeg` True. `force_keyframes_at_cuts` ikut dihapus.
- Klip selalu di-download **penuh** (bv+ba, digabung lokal oleh
  FFmpegMergerPP — file lokal, tanpa jaringan), lalu dipotong lokal dengan
  FFmpeg app lewat jalur `need_ffmpeg_trim` yang sudah ada
  (`already_cut_by_ydl` selalu False sekarang).
- Kode ContextVar v4 dipertahankan (berguna untuk diagnostik; FFmpegMergerPP
  tetap memakai `ffmpeg_location`).
- Label UI yang tadinya "Hanya segmen menit yang dipilih saja yang diunduh
  (hemat kuota)" diubah jadi "Video diunduh penuh lalu dipotong otomatis
  di HP." — supaya tidak janji palsu soal kuota.
- Pesan log saat memotong diubah jadi "Klip di-download penuh lalu dipotong
  lokal di HP."

## Konsekuensi

- Download klip memakai kuota video penuh (bukan hanya 31 detik). Ini harga
  yang dibayar supaya download jalan dengan ffmpeg yang ada di APK sekarang.
- Kalau nanti mau hemat kuota lagi, jalannya adalah membangun ulang FFmpeg
  dengan jaringan aktif (hapus `--disable-network`, tambah protokol
  https/tls + library TLS untuk Android) — itu pekerjaan build terpisah
  (build.yml), bukan patch app.

## Verifikasi

- `python3 -m py_compile main.py` lolos.
- Simulasi pemilihan downloader di atas (video & format persis yang gagal
  di HP): tanpa ranges → HttpFD untuk kedua format.
- Belum dites di HP Yusuf — itu penentu akhirnya.
