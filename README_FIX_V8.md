# Fix v8 — Blur gagal render (boxblur tidak ada) + crop tajam (lanczos) + UI 3 tab

Tanggal: 8 Des 2026. Cabang: `fix/ffmpeg-v8` (diusulkan). Hanya `main.py`
(tidak ada perubahan `build.yml` — FFmpeg HP tidak perlu di-rebuild).

## Masalah 1 — Render mode Blur selalu gagal di HP

Laporan Yusuf 8 Des 2026 23:00 WIB: mode 9:16 Blur + subtitle Clean Minimal
+ watermark gagal render ("Render FFmpeg gagal: size=24:fontcolor=whi"),
klip mentah diselamatkan, efek dilewati. Mode Crop dengan subtitle +
watermark yang sama BERHASIL (klip 23:02). Teks subtitle sudah terbukti
bukan penyebab (92 cue video Yeni Inka lolos rantai drawtext Blur secara
lokal).

Penyebab — AKAR MASALAH (terverifikasi, bukan tebakan):
- Rantai Blur (dan 16:9) memakai filter `boxblur=10:1` untuk latar.
- Filter `boxblur` di FFmpeg berlisensi GPL. Build v6.1 TIDAK memakai
  `--enable-gpl`, jadi configure MENONAKTIFKAN filter itu. Bukti dari
  build log (`~/workspace/repro-v6/build_repro2.log`):
  `WARNING: Disabled boxblur_filter because not all dependencies are
  satisfied: gpl`.
- Configure line binary HP memang tidak berisi `--enable-gpl`, dan string
  `boxblur` tidak ada di binary (hanya muncul di baris configure).
- Satu filter yang hilang membuat SELURUH filtergraph gagal — makanya
  render Blur gagal total, sedangkan Crop (tanpa boxblur) berhasil.
- Pesan error yang terpotong (`size=24:fontcolor=whi`) menyesatkan: itu
  hanya potongan argumen drawtext watermark di akhir stderr, bukan
  penyebabnya. Penyebab aslinya (filter tidak ada) ada di awal stderr
  yang selama ini tidak pernah disimpan.

Perbaikan (kode aplikasi saja, tanpa rebuild FFmpeg):
- Latar blur diganti trik scale kecil-besar: downscale ke ~1/12 lalu
  upscale kembali (`scale=trunc(iw/12/2)*2:trunc(ih/12/2)*2,scale=WxH`),
  hanya memakai filter `scale` yang pasti ada. Hasilnya latar halus/blur
  dan jauh lebih ringan dari boxblur (hemat RAM/CPU — sekaligus mengurangi
  risiko OOM yang dulu jadi alasan Blur dibatasi 720p).
- Berlaku untuk mode 9:16 Blur dan 16:9 (keduanya dulu pakai boxblur).

## Masalah 2 — Crop 9:16 lebih lembut dari YouTube

Bukti Yusuf 23:22 WIB: video 1080p di-zoom/crop ke 9:16 di YouTube tetap
tajam, sedangkan hasil aplikasi lebih lembut. Penyebab: semua filter
`scale` memakai scaler default bilinear (lembut), dan encode libx264
`-preset ultrafast -crf 24` (cepat tapi lembut).

Perbaikan:
- Semua `scale` yang menentukan ketajaman (crop 9:16, foreground Blur/
  16:9, logo watermark) memakai `flags=lanczos` — scaler paling tajam di
  FFmpeg, tanpa memperlambat render secara berarti.
- Langkah blur latar sengaja tetap bilinear (halus = tujuan blur).
- Encode tetap `-preset ultrafast -crf 24` (jangan perlambat render di HP).
- Uji lokal: lanczos lebih tajam dari bilinear (variansi Laplacian
  +3,2% pada video uji; ukuran file lebih besar = detail frekuensi tinggi
  lebih terjaga).

## Perbaikan 3 — Diagnosa render gagal tidak terlacak

Kelemahan lama: `run_ffmpeg_encode` hanya menyimpan 180 karakter terakhir
stderr, dan pesan UI hanya 42 karakter. Penyebab gagal (mis. filter tidak
ada) ada di awal stderr dan tidak pernah tersimpan.

Perbaikan:
- `run_ffmpeg_encode` menyimpan stderr LENGKAP tiap percobaan encoder ke
  `self._render_fail_stderrs`.
- `process_video_with_effects` menulis semuanya ke `ytclipper_error.log`
  (via `_save_render_error_log`) HANYA saat render benar-benar gagal —
  percobaan yang gagal lalu pulih (mis. ass -> drawtext) tidak
  meninggalkan log "gagal" yang menyesatkan.
- Perilaku sukses tidak berubah.

## Perbaikan 4 — UI baru minimalis, 3 tab + tombol batal

Permintaan Yusuf 8 Des 2026 22:49–22:51 WIB: UI terlalu panjang ke bawah,
mau gaya minimalis, pakai tab, ada loading progress, dan tombol batalkan
progres.

Perubahan (LAYOUT saja — semua kontrol, nama atribut, dan callback logika
tetap sama):
- Tab **Klip**: Sumber Video, mode Manual/AI, Format & Resolusi, tombol
  mulai. Tab **Gaya**: Aspek Rasio, Subtitle, Watermark. Tab **Proses**:
  progress bar besar + persen + info MB/kecepatan/ETA + tombol BATALKAN +
  log status.
- Header lebih kecil (judul 21sp -> 17sp, tanpa badge ungu "+ AI").
- Satu aksen merah: tombol/tab aktif dan badge AKTIF merah; ungu/biru/
  hijau dihilangkan (kecuali warna pratinjau teks subtitle yang memang
  menunjukkan warna gaya).
- Tombol BATALKAN di tab Proses: menyetel flag (`threading.Event`) yang
  diperiksa thread pekerja — `progress_hook` melempar supaya download
  yt-dlp berhenti, `run_ffmpeg_encode` mematikan proses FFmpeg (Popen +
  polling 1 detik, terminate lalu kill), loop percobaan berhenti sebelum
  percobaan berikutnya. File temp dibersihkan blok `finally` yang sudah
  ada. Setelah batal, tombol mulai kembali aktif (via `finish_ui`) dan
  status menampilkan "Dibatalkan oleh pengguna." (bukan "Gagal").
- Saat pekerjaan dimulai, aplikasi otomatis pindah ke tab Proses supaya
  progress terlihat.

## Verifikasi sebelum push (lokal, 8 Des 2026)

- `python3 -m py_compile main.py` lolos.
- Akar masalah Blur terbukti: build log v6.1 menonaktifkan boxblur (GPL);
  rantai Blur lama dengan filter yang dihilangkan sengaja gagal di lokal
  (mekanisme sama seperti di HP).
- Rantai FFmpeg baru diuji lokal (FFmpeg 8.1): Blur + subtitle + watermark
  (kasus 23:00) BERHASIL, Crop + subtitle + watermark BERHASIL, 16:9
  BERHASIL — lewat kode aplikasi sendiri (`process_video_with_effects`,
  tanpa libass, pakai drawtext seperti di HP). Frame hasil diperiksa
  visual: latar blur + foreground tajam + subtitle & watermark terbakar.
- Batal: sebelum render -> error "Dibatalkan" dalam 0,1 detik; di tengah
  encode 30 detik -> proses mati dalam ~2,4 detik.
- Log error: filter yang sengaja dibuat gagal menghasilkan
  `ytclipper_error.log` berisi stderr lengkap (4.434 karakter, termasuk
  baris error filter).
- UI: `build()` dijalankan dengan stub Kivy — semua 61 atribut v7 tetap
  ada (tidak ada yang hilang), 54/55 cek lolos; 1 cek awal gagal karena
  cara ceknya dangkal (tombol rasio ada di dalam GridLayout, bukan
  langsung di kartu) — cek rekursif kemudian membuktikan semua kartu
  berada di tab yang benar (Klip: sumber/mode/format/tombol; Gaya:
  rasio/subtitle/watermark; Proses: progress/batal/status).
- Callback diuji: ganti tab, ganti mode Manual/AI, ganti sumber
  YouTube/Lokal, pilih format/rasio/watermark/subtitle — semua berfungsi.

## Tes di HP setelah install APK v8

1. Mode 9:16 Blur + subtitle Clean Minimal + watermark (kasus 23:00).
   Harapan: render BERHASIL, latar blur + video tengah tajam, subtitle &
   watermark ada.
2. Mode 9:16 Crop 1080p. Harapan: lebih tajam dari v7 (lanczos).
3. Tekan BATALKAN saat download/render berjalan. Harapan: proses berhenti
   dalam hitungan detik, status "Dibatalkan", tombol mulai aktif lagi,
   tidak ada file setengah jadi yang tertinggal sebagai "selesai".
4. Kalau render masih gagal: kirim `ytclipper_error.log` — sekarang berisi
   stderr LENGKAP, bukan cuma 42 karakter.

## Batasan yang masih ada

- Uji lokal memakai FFmpeg desktop x86 (punya semua filter, termasuk
  boxblur) — bukti boxblur tidak ada di HP berasal dari build log v6.1
  dan strings binary, bukan dari menjalankan binary ARM. Tes HP tetap
  wajib untuk memastikan rantai baru jalan di FFmpeg HP.
- UI baru diuji lewat stub Kivy (Kivy tidak terinstal di server), bukan
  di perangkat Android asli — tampilan akhir (ukuran, scroll) perlu
  dilihat di HP Yusuf.
- Pembatalan analisis AI (Gemini) belum didukung — tombol batal hanya
  menghentikan download & render, bukan analisis momen AI.
- Blur tetap dibatasi output 720x1280 (keputusan lama anti-OOM); Crop
  tetap boleh 1080p.
- Perbaikan "proper" jangka panjang untuk blur adalah rebuild FFmpeg
  dengan `--enable-gpl` (butuh ubah build.yml + CI + install ulang APK);
  v8 sengaja menghindari itu supaya tidak perlu rebuild.
