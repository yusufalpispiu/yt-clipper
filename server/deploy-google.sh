# Deploy yt-clipper-server ke Google Cloud Run
# Cara pakai (di Google Cloud Shell, tanpa install apa-apa di PC):
# 1. Upload folder yt-clipper-server ke Cloud Shell (atau git clone dari GitHub)
# 2. cd yt-clipper-server
# 3. chmod +x deploy-google.sh
# 4. ./deploy-google.sh
#    - Script akan tanya PROJECT_ID (atau isi PROJECT_ID=... di depan perintah)
#    - Region default: asia-southeast1 (Singapura, paling dekat Indonesia)
#    - Memory 2Gi, CPU 2, timeout 3600 detik (1 jam, supaya render video panjang tidak dipotong)
#    - --allow-unauthenticated supaya HP bisa panggil tanpa login Google
#      (API key AI tetap dikirim per-request, bukan disimpan di server)
# 5. Setelah selesai, script menampilkan URL, contoh:
#    https://yt-clipper-server-xxxxx-as.a.run.app
# 6. Cek: curl https://<url>/health
#
# Catatan biaya (Google Cloud Run, per 2026):
# - Ada free tier tiap bulan: 2 juta request, 180.000 vCPU-detik, 360.000 GiB-detik memori.
#   Untuk pemakaian pribadi / coba-coba, biasanya masih dalam free tier.
# - TAPI akun Google Cloud tetap harus mengaktifkan Billing (kartu) dulu.
#   Kalau tidak aktifkan billing, deploy akan gagal.
# - Kalau mau hemat: biarkan min-instances=0 (default di script ini),
#   server akan tidur kalau tidak dipakai, dan bangun lagi saat ada request.
#   Request pertama setelah tidur bisa lambat 10-30 detik.
#
# Catatan Cloud Run:
# - File output/ tidak persisten antar restart — download segera setelah job selesai (server juga hapus >1 jam).
# - Job berjalan di background thread; request POST /api/clip langsung return 202,
#   jadi timeout request tidak masalah, tapi container bisa dimatikan kalau
#   tidak ada request masuk dan CPU tidak selalu dialokasikan. Kalau job
#   sering mati di tengah render, jalankan deploy dengan:
#     gcloud run services update yt-clipper-server --no-cpu-throttling --min-instances=1
#   (ini akan ada biaya berjalan terus, jadi hanya kalau perlu).

set -e

PROJECT_ID="${PROJECT_ID:-}"
REGION="${REGION:-asia-southeast1}"
SERVICE="${SERVICE:-yt-clipper-server}"

if [ -z "$PROJECT_ID" ]; then
  echo "Isi PROJECT_ID dulu. Contoh:"
  echo "  PROJECT_ID=yt-clipper-123456 ./deploy-google.sh"
  echo "Buat project dulu di https://console.cloud.google.com/projectcreate"
  exit 1
fi

gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com

gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --platform managed \
  --allow-unauthenticated \
  --cpu 2 \
  --memory 2Gi \
  --timeout 3600 \
  --max-instances 2 \
  --port 8000

echo ""
echo "Selesai. Cek kesehatan server:"
echo "  curl \$(gcloud run services describe $SERVICE --region $REGION --format='value(status.url)')/health"
