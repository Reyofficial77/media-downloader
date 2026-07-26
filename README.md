# GRAB.IT — Video, Foto & Audio Downloader

Web app buat download **video, foto, dan audio** dari **YouTube, TikTok, dan Instagram**
cukup dengan paste link. Backend Python (Flask + yt-dlp), UI Neo Brutalism.
Didesain untuk jalan penuh di **Termux (Android)**.

---

## 1. Setup di Termux (sekali saja)

Buka Termux, lalu jalankan satu-satu:

```bash
# update paket Termux
pkg update -y && pkg upgrade -y

# install Python, pip, dan ffmpeg (wajib untuk convert audio ke MP3)
pkg install python ffmpeg -y

# (opsional tapi disarankan) izinkan Termux akses storage HP,
# supaya nanti bisa pindahin hasil kalau perlu
termux-setup-storage
```

## 2. Extract project & install dependency

Pindahkan folder `media-downloader` ini ke Termux (misalnya via `unzip` di folder Download),
lalu:

```bash
cd media-downloader

# install semua library Python yang dibutuhkan
pip install -r requirements.txt
```

Kalau `pip install` lambat/gagal karena `yt-dlp`, jalankan ulang perintah yang sama —
biasanya cuma soal koneksi.

## 3. Jalankan servernya

```bash
python app.py
```

Kalau berhasil, akan muncul:

```
 Media Downloader jalan di: http://127.0.0.1:5000
```

Buka browser di HP kamu (Chrome/Firefox, dll), lalu akses:

```
http://127.0.0.1:5000
```

Selesai — website-nya langsung bisa dipakai dari browser HP kamu sendiri.

---

## 4. Cara pakai

1. Paste link YouTube / TikTok / Instagram ke kotak input.
2. Klik **DOWNLOAD →** — server ambil judul, thumbnail, dan **link-link media
   langsung dari sumbernya** (sekali panggil, tanpa proses download berat).
3. Tombol-tombol siap klik langsung muncul: **VIDEO**, **VIDEO (HD)**, **FOTO**,
   **AUDIO**. Klik salah satu → langsung tersimpan di browser, tanpa langkah lain.

Semua proses log ditampilkan di kotak `status.log` di halaman (gaya terminal),
jadi kamu bisa lihat tahapan apa yang lagi berjalan.

### Kenapa ini lebih cepat

- **VIDEO / VIDEO (HD) / FOTO (1 foto)**: server cuma jadi **jembatan streaming**
  (`/api/fetch`) — bytes langsung disalurkan dari CDN sumber ke browser kamu,
  tanpa disimpan penuh dulu di HP. Ini yang bikin auto-download terasa instan,
  mirip cara kerja situs downloader kebanyakan.
- **AUDIO (MP3)** dan **FOTO carousel (banyak foto → .zip)**: dua kasus ini
  **wajib** diproses dulu di server (convert ke MP3 pakai ffmpeg, atau
  dibungkus jadi zip), jadi akan terasa sedikit lebih lambat dari video —
  ini normal dan tidak bisa dihindari.

---

## 5. Struktur folder

```
media-downloader/
├── app.py              # Backend Flask (routing, deteksi platform, proses download)
├── requirements.txt    # Daftar dependency Python
├── templates/
│   └── index.html      # Halaman utama
├── static/
│   ├── style.css        # Styling Neo Brutalism
│   └── script.js         # Logic frontend (fetch API, download trigger)
└── README.md
```

---

## 6. Instagram tanpa login: 3 lapis fallback otomatis

Untuk Instagram, aplikasi ini **otomatis mencoba berurutan** setiap kali
cara sebelumnya gagal:

1. **`yt-dlp` langsung** (cara utama, paling lengkap datanya, tercepat).
2. **Halaman embed publik Instagram** (`instagram.com/p/<kode>/embed/captioned/`)
   — didesain buat diakses tanpa login. Otomatis, tidak perlu setting apa-apa.
3. **API pihak ketiga via RapidAPI** (opsional, perlu API key gratis) — ini
   cara yang dipakai kebanyakan situs "instagram downloader" di internet.
   Jauh lebih tahan banting untuk carousel/reel/story dibanding cara #2.

Cara aktifkan tier #3 (opsional, tapi disarankan kalau tier #1 & #2 sering gagal):

1. Daftar akun gratis di [rapidapi.com](https://rapidapi.com), lalu cari
   lewat kolom **search** (bukan menu kategori) dengan kata kunci
   `instagram downloader`.
2. Subscribe ke free plan salah satu API yang muncul.
3. Buka tab **Code Snippets** di halaman API tersebut (pilih bahasa
   apa saja, misalnya cURL) — dari situ salin 3 hal:
   - **Host**: nilai header `X-RapidAPI-Host`
   - **Path**: bagian URL setelah host (misalnya `/api/v1/download`)
   - **Key**: nilai header `X-RapidAPI-Key` (API key kamu)
4. Jalankan server dengan env var ini di Termux:
   ```bash
   export RAPIDAPI_KEY="key_kamu_di_sini"
   export RAPIDAPI_HOST="host_dari_code_snippet"
   export RAPIDAPI_PATH="/path/dari/code_snippet"
   python app.py
   ```

Kalau salah satu dari ketiga env var itu kosong, tier ini otomatis
dilewati tanpa error — aplikasi tetap jalan normal cuma mengandalkan
tier #1 dan #2.

Parsing JSON di `app.py` (fungsi `rapidapi_instagram_fallback`) sudah
disesuaikan dengan struktur respons yang umum dipakai API sejenis ini:
`{"data": {"title", "thumbnail", "author", "medias": [{"type": "video"/"image"/"audio", "url": "..."}]}}`.
Kalau API pilihan kamu formatnya beda, kirim contoh response JSON-nya ke
saya supaya saya sesuaikan lagi.

### Kalau ketiga cara di atas tetap gagal (opsional, terakhir)

Baru pakai cookies untuk kasus yang memang butuh akses login (misalnya
akun private milik sendiri):

1. Di browser HP/laptop kamu (Chrome/Firefox), install ekstensi
   **"Get cookies.txt LOCALLY"**.
2. Login ke akun Instagram/TikTok/YouTube kamu seperti biasa di browser itu.
3. Buka postingan yang bermasalah, lalu export cookies-nya lewat ekstensi
   tadi jadi file `cookies.txt`.
4. Taruh file `cookies.txt` itu **sejajar dengan `app.py`**, di dalam folder
   `media-downloader/`.
5. Restart server (`python app.py`). Backend otomatis mendeteksi dan
   memakai file ini untuk semua request berikutnya.

**Penting:** jangan bagikan file `cookies.txt` atau `RAPIDAPI_KEY` ke siapa
pun — keduanya bersifat kredensial pribadi.

## 6b. Deploy ke Vercel

Aplikasi ini bisa langsung dideploy ke Vercel — Vercel otomatis mengenali
`app.py` sebagai Flask entrypoint karena ada `requirements.txt` di root.

**Langkah-langkah:**

1. Push folder `media-downloader/` ini ke repo GitHub (bikin repo baru,
   git init, commit, push — atau upload manual lewat GitHub web kalau
   belum familiar dengan Git).
2. Buka [vercel.com](https://vercel.com) → **Add New → Project** →
   pilih repo GitHub kamu tadi.
3. Vercel otomatis mendeteksi ini project Flask (Python). Biarkan
   pengaturan default, klik **Deploy**.
4. Kalau kamu mengaktifkan fallback RapidAPI untuk Instagram: buka
   **Project Settings → Environment Variables**, tambahkan:
   - `RAPIDAPI_KEY`
   - `RAPIDAPI_HOST`
   - `RAPIDAPI_PATH`
   
   lalu **Redeploy** supaya env var-nya kepakai.
5. Setelah selesai, Vercel kasih kamu URL publik (`namaproject.vercel.app`)
   — website-nya bisa diakses siapa saja lewat internet, gak perlu Termux
   nyala lagi.

### Perbedaan perilaku di Vercel vs Termux (penting dibaca)

| Fitur | Termux | Vercel |
|---|---|---|
| Video (No WM/HD), Foto | ✅ Sama cepatnya | ✅ Sama cepatnya (proxy streaming, gak butuh ffmpeg) |
| Audio | ✅ Asli MP3 (pakai ffmpeg) | ⚠️ Dikirim format asli **M4A/WEBM**, bukan MP3 — Vercel tidak menyediakan ffmpeg |
| Foto carousel (.zip) | ✅ | ✅ (selama prosesnya kelar dalam 60 detik) |
| cookies.txt | ✅ Bisa | ❌ Sebaiknya jangan — filesystem Vercel sementara & naruh cookies di repo Git berisiko |
| Instagram fallback | yt-dlp → embed → RapidAPI | Sama, tapi RapidAPI jadi lebih penting karena cookies.txt gak dipakai |

Video/foto/carousel tetap secepat di Termux karena bagian itu memang tidak
pernah butuh ffmpeg. Yang berubah cuma format file audio kalau kamu deploy
ke Vercel. Kalau butuh audio beneran MP3 dari deployment publik, opsinya
nanti bisa kita bahas terpisah (misalnya pakai layanan convert eksternal),
tapi untuk sekarang M4A/WEBM sudah bisa diputar normal di hampir semua
pemutar musik/video modern.

## 7. Catatan & batasan penting

- **Instagram**: konten privat/butuh login (misalnya story dari akun private) tidak bisa
  diambil tanpa cookie login. Untuk konten publik, aman.
- **TikTok**: kadang platform mengubah struktur API mereka sehingga `yt-dlp` perlu di-update.
  Kalau tiba-tiba error, coba: `pip install -U yt-dlp`.
- **Performa di HP**: proses download+convert (terutama audio ke MP3) memakai CPU HP kamu.
  Untuk video panjang, proses bisa memakan waktu lebih lama — ini normal karena semua
  diproses lokal di Termux, bukan di cloud.
- **Port bentrok**: kalau port 5000 sudah dipakai app lain, jalankan dengan port custom:
  `PORT=8080 python app.py`
- **Update yt-dlp berkala**: platform sosial media sering berubah, jadi disarankan update
  rutin dengan `pip install -U yt-dlp` supaya tetap kompatibel.

---

## 7. Disclaimer

Tool ini murni alat bantu teknis. Tanggung jawab penuh atas hak cipta konten yang diunduh
ada di tangan pengguna. Jangan gunakan untuk mengunduh dan menyebarkan ulang konten tanpa
izin pemiliknya.
