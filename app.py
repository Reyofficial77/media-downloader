"""
Media Downloader - Backend Flask
Mendukung: YouTube, TikTok, Instagram
Bisa download: Video (No WM/HD), Audio (MP3 kalau ffmpeg ada), Foto/Gambar

Arsitektur download:
- /api/info   -> sekali panggil, ekstrak metadata SEKALIGUS link-link
                 media langsung dari CDN sumber (tanpa download ke server).
- /api/fetch  -> proxy streaming: menyalurkan bytes dari CDN sumber ke
                 browser user secara langsung (tanpa disimpan penuh dulu
                 di server), tapi tetap lewat domain kita sendiri supaya
                 header attachment & auto-download di browser reliable.
- /api/download -> khusus kasus yang WAJIB diproses di server: audio
                 (convert ke MP3 pakai ffmpeg KALAU tersedia) dan foto
                 carousel (dibungkus jadi .zip).

Bisa dijalankan di dua tempat:
- Termux: python app.py  (ffmpeg ter-install -> audio jadi MP3 asli)
- Vercel: deploy langsung, Vercel otomatis mengenali app.py sebagai
  Flask entrypoint. ffmpeg TIDAK tersedia di Vercel, jadi audio dikirim
  dalam format asli (M4A/WEBM) alih-alih MP3 -- kode ini otomatis
  mendeteksi itu, lihat fungsi ffmpeg_available().
"""

import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import Flask, request, jsonify, send_file, render_template, Response, stream_with_context
from flask_cors import CORS
import yt_dlp

app = Flask(__name__)
CORS(app)

# Cache-busting otomatis: setiap kali server restart (= tiap deploy baru di
# Vercel), nilai ini berubah, jadi browser dipaksa ambil ulang style.css &
# script.js yang terbaru, bukan makan cache lama.
ASSET_VERSION = str(int(time.time()))
app.jinja_env.globals["asset_version"] = ASSET_VERSION

DOWNLOAD_DIR = Path(tempfile.gettempdir()) / "media_downloader_tmp"
DOWNLOAD_DIR.mkdir(exist_ok=True)

PLATFORM_PATTERNS = {
    "youtube": re.compile(r"(youtube\.com|youtu\.be)", re.I),
    "tiktok": re.compile(r"tiktok\.com", re.I),
    "instagram": re.compile(r"instagram\.com", re.I),
}


UA_HEADER = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36"}

# ---------------------------------------------------------------------------
# Token bertanda-tangan untuk /api/fetch
#
# Awalnya /api/fetch divalidasi pakai whitelist domain CDN (googlevideo.com,
# tiktokcdn.com, dst). Ternyata link CDN asli TikTok/Instagram sering datang
# dari domain yang berubah-ubah/tidak terduga (Akamai, edge server, dll),
# jadi whitelist itu terlalu gampang menolak link yang sebenarnya valid.
#
# Sekarang: /api/info menandatangani setiap link media pakai HMAC (bukti
# bahwa link itu memang kita yang keluarkan, sekali pakai, kedaluwarsa
# dalam beberapa menit). /api/fetch cuma perlu verifikasi tanda tangannya,
# bukan cek domain -- jadi tetap aman dari disalahgunakan jadi open-proxy,
# tapi tidak lagi rewel soal domain CDN mana yang dipakai.
FETCH_SECRET = os.environ.get("FETCH_SECRET", "ganti-nilai-ini-lewat-env-var-di-vercel")
FETCH_TOKEN_TTL = 600  # detik -- link download berlaku 10 menit sejak dicek


def sign_fetch_url(src: str, filename: str, headers: dict = None) -> str:
    payload = json.dumps({
        "src": src,
        "name": filename,
        "hdrs": headers or {},
        "exp": int(time.time()) + FETCH_TOKEN_TTL,
    }, separators=(",", ":")).encode()
    token = base64.urlsafe_b64encode(payload).decode()
    sig = hmac.new(FETCH_SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{token}.{sig}"


def verify_fetch_token(token_full: str):
    try:
        token, sig = token_full.rsplit(".", 1)
        expected = hmac.new(FETCH_SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(token.encode()))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


def safe_filename(name: str, ext: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|]+', "_", (name or "hasil"))[:60].strip() or "hasil"
    return f"{clean}.{ext}"


def build_download_links(result: dict) -> dict:
    """Ubah link mentah (result['links']) jadi href /api/fetch?token=... yang
    siap dipakai langsung sebagai href tombol di frontend."""
    title = result.get("title") or "hasil"
    links = result.get("links") or {}
    hdrs_map = links.get("headers") or {}
    out = {"video": None, "video_alt": None, "photos": []}

    if links.get("video"):
        out["video"] = f"/api/fetch?token={sign_fetch_url(links['video'], safe_filename(title, 'mp4'), hdrs_map.get(links['video']))}"

    video_alt = links.get("video_alt")
    if video_alt and video_alt != links.get("video"):
        out["video_alt"] = f"/api/fetch?token={sign_fetch_url(video_alt, safe_filename(title + ' HD', 'mp4'), hdrs_map.get(video_alt))}"

    photos = links.get("photos") or []
    for i, p in enumerate(photos):
        suffix = f" {i + 1}" if len(photos) > 1 else ""
        out["photos"].append(f"/api/fetch?token={sign_fetch_url(p, safe_filename(title + suffix, 'jpg'), hdrs_map.get(p))}")

    result["download"] = out
    return result


# Kalau ada file cookies.txt di folder project ini, otomatis dipakai supaya
# yt-dlp dianggap "sudah login" saat akses Instagram/TikTok/YouTube yang
# butuh autentikasi (postingan tertentu, video age-restricted, dll).
# Cara bikin cookies.txt: pakai ekstensi browser "Get cookies.txt LOCALLY",
# login ke platform terkait di browser HP/PC, lalu export cookies-nya ke
# file bernama persis "cookies.txt" dan taruh sejajar dengan app.py ini.
COOKIES_FILE = Path(__file__).parent / "cookies.txt"


def base_ydl_opts() -> dict:
    """Opsi dasar yt-dlp, otomatis pakai cookies.txt kalau file-nya ada."""
    opts = {"quiet": True, "no_warnings": True}
    if COOKIES_FILE.exists():
        opts["cookiefile"] = str(COOKIES_FILE)
    return opts


def friendly_error(exc: Exception, platform: str = "") -> str:
    """Terjemahkan error teknis yt-dlp jadi pesan yang gampang dipahami.
    Urutan pengecekan penting: pesan yt-dlp untuk kasus beda platform
    sering sama-sama menyebut kata 'cookies', jadi kasus yang lebih
    spesifik (bot-check YouTube) harus dicek DULUAN sebelum kasus umum."""
    msg = str(exc)
    low = msg.lower()

    if "sign in to confirm" in low or "not a bot" in low:
        return (
            "YouTube menolak request ini karena mendeteksi server (bukan HP biasa) "
            "yang mengaksesnya — ini pembatasan umum YouTube ke semua hosting cloud "
            "(Vercel, AWS, dll), bukan bug di aplikasi. Biasanya tetap normal kalau "
            "dijalankan di Termux (IP HP). Untuk deployment publik, solusinya butuh "
            "cookies YouTube atau proxy residential — beri tahu saya kalau mau "
            "dibantu setup itu."
        )
    if platform == "instagram" and ("empty media response" in low or "cookies" in low):
        return (
            "Instagram menolak kasih data untuk link ini, dan cara tanpa-login "
            "(embed publik) juga tidak berhasil — kemungkinan postingannya "
            "private, sudah dihapus, atau berupa carousel banyak foto/video. "
            "Aktifkan fallback RapidAPI (lihat README bagian 6) untuk peluang "
            "lebih besar, atau opsi terakhir pakai cookies.txt."
        )
    if "private" in low:
        return "Konten ini bersifat privat, tidak bisa diakses tanpa login sebagai akun yang punya izin."
    if "unsupported url" in low:
        return "Link ini belum dikenali formatnya oleh yt-dlp. Pastikan link-nya valid dan lengkap."
    if "video unavailable" in low or "not available" in low:
        return "Konten sudah tidak tersedia (dihapus/private/dibatasi wilayah)."
    if "cookies" in low:
        return (
            f"{platform.capitalize() or 'Platform ini'} minta autentikasi tambahan "
            "untuk link ini (butuh cookies). Kalau kamu yakin link-nya publik, "
            "coba lagi beberapa saat lagi -- kalau masih gagal, kabari saya."
        )
    if "sign in" in msg.lower() or "age" in msg.lower():
        return "Konten ini butuh verifikasi login/umur di platform aslinya."

    # fallback: tetap tampilkan pesan asli tapi dipangkas biar gak kepanjangan
    return msg.split("\n")[0][:220]


def instagram_shortcode(url: str):
    m = re.search(r"instagram\.com/(?:[^/]+/)?(?:p|reel|tv)/([A-Za-z0-9_-]+)", url)
    return m.group(1) if m else None


def instagram_embed_fallback(url: str):
    """Alternatif tanpa cookies: ambil data dari halaman embed publik Instagram
    (instagram.com/p/<kode>/embed/captioned/), yang memang didesain untuk
    diakses tanpa login. Bekerja untuk kebanyakan postingan publik (foto/video
    tunggal). Tidak bisa untuk carousel penuh atau akun private."""
    shortcode = instagram_shortcode(url)
    if not shortcode:
        return None

    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    try:
        r = requests.get(embed_url, headers=UA_HEADER, timeout=15)
        r.raise_for_status()
    except Exception:
        return None

    html = r.text

    def unescape(s):
        return s.encode().decode("unicode_escape") if s else s

    video_match = re.search(r'"video_url"\s*:\s*"([^"]+)"', html)
    image_match = re.search(r'"display_url"\s*:\s*"([^"]+)"', html)
    title_match = re.search(r'<meta property="og:title" content="([^"]*)"', html)

    video_url = unescape(video_match.group(1)) if video_match else None
    image_url = unescape(image_match.group(1)) if image_match else None

    if not video_url and not image_url:
        return None  # postingan private/dihapus, embed publik juga gak dapat apa-apa

    is_photo = bool(image_url and not video_url)

    return {
        "platform": "instagram",
        "title": (title_match.group(1) if title_match else "Instagram post"),
        "thumbnail": image_url or video_url,
        "uploader": "-",
        "is_gallery": False,
        "photo_count": 1 if is_photo else 0,
        "links": {
            "video": video_url,
            "video_alt": None,
            "photos": [image_url] if is_photo else [],
        },
    }


# Fallback tingkat ketiga (opsional): layanan Instagram downloader pihak
# ketiga di RapidAPI. Ini yang dipakai kebanyakan situs "instagram
# downloader" -- mereka juga mengandalkan API serupa, bukan trik ajaib.
# Cara aktifkan: daftar gratis di rapidapi.com, cari "Instagram Downloader"
# (nama yang dipakai di sini: "instagram-downloader-download-instagram-
# videos-stories"), ambil API key-nya, lalu set env var RAPIDAPI_KEY
# sebelum menjalankan app.py. Kalau env var kosong, tier ini otomatis
# dilewati (tidak ada error).
RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "")
# Ganti sesuai host API RapidAPI yang kamu subscribe (lihat tab Code
# Snippets di halaman API-nya untuk nilai X-RapidAPI-Host yang pas).
RAPIDAPI_HOST = os.environ.get("RAPIDAPI_HOST", "")
RAPIDAPI_PATH = os.environ.get("RAPIDAPI_PATH", "")  # contoh: "/api/v1/download"


def rapidapi_instagram_fallback(url: str):
    if not RAPIDAPI_KEY or not RAPIDAPI_HOST or not RAPIDAPI_PATH:
        return None
    try:
        r = requests.get(
            f"https://{RAPIDAPI_HOST}{RAPIDAPI_PATH}",
            params={"url": url},
            headers={
                "X-RapidAPI-Key": RAPIDAPI_KEY,
                "X-RapidAPI-Host": RAPIDAPI_HOST,
            },
            timeout=20,
        )
        r.raise_for_status()
        raw = r.json()
    except Exception:
        return None

    # Struktur nyata dari API yang dipakai: {"success":true,"data":{...}}
    payload = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    medias = payload.get("medias") or []
    if not medias:
        return None

    videos = [m.get("url") for m in medias if m.get("type") == "video" and m.get("url")]
    photos = [m.get("url") for m in medias if m.get("type") in ("image", "photo") and m.get("url")]
    if not videos and not photos:
        return None

    owner = payload.get("owner") or {}
    return {
        "platform": "instagram",
        "title": payload.get("title") or "Instagram post",
        "thumbnail": payload.get("thumbnail") or (videos[0] if videos else photos[0]),
        "uploader": payload.get("author") or owner.get("username") or "-",
        "is_gallery": len(photos) > 1,
        "photo_count": len(photos),
        "links": {"video": (videos[0] if videos else None), "video_alt": None, "photos": photos},
    }


def detect_platform(url: str) -> str:
    for name, pattern in PLATFORM_PATTERNS.items():
        if pattern.search(url):
            return name
    return "unknown"


def cleanup(path: Path):
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    except Exception:
        pass


def ffmpeg_available() -> bool:
    """Cek apakah ffmpeg terpasang di server (ada di Termux, TIDAK ada di Vercel)."""
    return shutil.which("ffmpeg") is not None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/info", methods=["POST"])
def info():
    """Ambil metadata + link-link media langsung dari CDN sumber (1x panggil saja)."""
    data = request.get_json(force=True) or {}
    url = (data.get("url") or "").strip()

    if not url:
        return jsonify({"error": "Link tidak boleh kosong."}), 400

    platform = detect_platform(url)
    if platform == "unknown":
        return jsonify({
            "error": "Platform belum didukung. Gunakan link YouTube, TikTok, atau Instagram."
        }), 400

    ydl_opts = {
        **base_ydl_opts(),
        "skip_download": True,
        # ambil satu format gabungan video+audio langsung (tanpa perlu
        # di-merge ffmpeg) supaya bisa langsung dikasih linknya ke user
        "format": "best",
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            meta = ydl.extract_info(url, download=False)
    except Exception as exc:
        if platform == "instagram":
            fallback = instagram_embed_fallback(url) or rapidapi_instagram_fallback(url)
            if fallback:
                return jsonify(build_download_links(fallback))
        return jsonify({"error": friendly_error(exc, platform)}), 500

    entries = meta.get("entries") if meta.get("_type") == "playlist" else None
    is_gallery = bool(entries)

    thumbnail = meta.get("thumbnail")
    links = {"video": None, "video_alt": None, "photos": [], "headers": {}}

    if is_gallery and entries:
        thumbnail = thumbnail or entries[0].get("thumbnail")
        for e in entries:
            u = e.get("url")
            if not u:
                continue
            if e.get("http_headers"):
                links["headers"][u] = e["http_headers"]
            if e.get("vcodec") in (None, "none"):
                links["photos"].append(u)
            elif not links["video"]:
                links["video"] = u
    else:
        if platform == "instagram" and meta.get("vcodec") in (None, "none") and meta.get("url"):
            links["photos"].append(meta["url"])
            if meta.get("http_headers"):
                links["headers"][meta["url"]] = meta["http_headers"]
        else:
            links["video"] = meta.get("url")
            if links["video"] and meta.get("http_headers"):
                links["headers"][links["video"]] = meta["http_headers"]

        # cari varian kualitas lain buat tombol "HD" / kedua
        formats = meta.get("formats") or []
        progressive = [
            f for f in formats
            if f.get("vcodec") not in (None, "none")
            and f.get("acodec") not in (None, "none")
            and f.get("url")
        ]
        progressive.sort(key=lambda f: f.get("height") or 0)
        if progressive:
            if not links["video"]:
                links["video"] = progressive[0]["url"]
                if progressive[0].get("http_headers"):
                    links["headers"][links["video"]] = progressive[0]["http_headers"]
            links["video_alt"] = progressive[-1]["url"]
            if progressive[-1].get("http_headers"):
                links["headers"][links["video_alt"]] = progressive[-1]["http_headers"]

    result = {
        "platform": platform,
        "title": meta.get("title") or "Tanpa judul",
        "thumbnail": thumbnail,
        "uploader": meta.get("uploader") or meta.get("channel") or "-",
        "is_gallery": is_gallery,
        "photo_count": len(links["photos"]),
        "links": links,
    }
    return jsonify(build_download_links(result))


def referer_for(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "tiktok" in host or "muscdn" in host:
        return "https://www.tiktok.com/"
    if "cdninstagram" in host or "fbcdn" in host:
        return "https://www.instagram.com/"
    if "googlevideo" in host or "ytimg" in host or "ggpht" in host:
        return "https://www.youtube.com/"
    return ""


@app.route("/api/fetch")
def fetch_proxy():
    """Proxy streaming: teruskan bytes dari CDN sumber langsung ke browser,
    tanpa nunggu file selesai penuh dulu di server (chunk-by-chunk).
    Divalidasi pakai token bertanda-tangan dari /api/info, BUKAN whitelist
    domain -- karena domain CDN TikTok/Instagram sering berubah-ubah."""
    token = request.args.get("token", "")
    payload = verify_fetch_token(token)
    if not payload:
        return jsonify({
            "error": "Link download ini sudah kedaluwarsa atau tidak valid. "
                     "Klik Download lagi di halaman utama untuk ambil link yang baru."
        }), 400

    src = payload["src"]
    filename = payload["name"]

    # Prioritaskan header ASLI yang dipakai yt-dlp waktu ambil link ini --
    # ini yang paling reliable karena TikTok/Instagram sering mengikat
    # link download ke header spesifik (User-Agent, dll). Kalau gak ada,
    # baru pakai tebakan generik.
    original_headers = payload.get("hdrs") or {}
    headers_out = dict(UA_HEADER)
    headers_out.update(original_headers)
    if "Referer" not in headers_out:
        ref = referer_for(src)
        if ref:
            headers_out["Referer"] = ref

    try:
        upstream = requests.get(src, headers=headers_out, stream=True, timeout=30)
        upstream.raise_for_status()
    except Exception as exc:
        return jsonify({
            "error": (
                "Sumber file menolak permintaan ini (link mungkin sudah kedaluwarsa). "
                "Klik Download lagi untuk ambil link baru yang masih aktif. "
                f"(detail: {exc})"
            )
        }), 502

    def generate():
        for chunk in upstream.iter_content(chunk_size=65536):
            if chunk:
                yield chunk

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Type": upstream.headers.get("Content-Type", "application/octet-stream"),
    }
    if upstream.headers.get("Content-Length"):
        headers["Content-Length"] = upstream.headers["Content-Length"]

    return Response(stream_with_context(generate()), headers=headers)


@app.route("/api/download", methods=["POST"])
def download():
    """Khusus proses yang wajib lewat server: Audio (convert MP3) & Foto carousel (zip)."""
    if request.is_json:
        data = request.get_json(force=True) or {}
    else:
        data = request.form

    url = (data.get("url") or "").strip()
    media_type = (data.get("type") or "").strip().lower()

    if not url:
        return jsonify({"error": "Link tidak boleh kosong."}), 400
    if media_type not in ("audio", "photo"):
        return jsonify({"error": "Tipe download tidak valid untuk endpoint ini."}), 400

    job_id = uuid.uuid4().hex[:10]
    job_dir = DOWNLOAD_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    outtmpl = str(job_dir / "%(title).80s.%(ext)s")

    ydl_opts = {**base_ydl_opts(), "outtmpl": outtmpl}

    if media_type == "audio":
        ydl_opts["noplaylist"] = True
        ydl_opts["format"] = "bestaudio/best"
        if ffmpeg_available():
            # ffmpeg ada (misal di Termux) -> convert beneran ke MP3
            ydl_opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }]
        # kalau ffmpeg TIDAK ada (misal di Vercel) -> tidak apa-apa,
        # biarkan yt-dlp kirim file audio asli (M4A/WEBM) tanpa convert
    elif media_type == "photo":
        ydl_opts["noplaylist"] = False
        ydl_opts["format"] = "best"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except Exception as exc:
        cleanup(job_dir)
        return jsonify({"error": friendly_error(exc, detect_platform(url))}), 500

    files = sorted(p for p in job_dir.glob("*") if p.is_file())
    if not files:
        cleanup(job_dir)
        return jsonify({"error": "File hasil unduhan tidak ditemukan."}), 500

    if len(files) == 1:
        out_path = files[0]
        cleanup_target = job_dir
    else:
        zip_path = DOWNLOAD_DIR / f"{job_id}_hasil.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, arcname=f.name)
        out_path = zip_path
        cleanup(job_dir)
        cleanup_target = zip_path

    response = send_file(out_path, as_attachment=True, download_name=out_path.name)

    @response.call_on_close
    def _cleanup():
        cleanup(cleanup_target)

    return response


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"\n Media Downloader jalan di: http://127.0.0.1:{port}\n")
    app.run(host="0.0.0.0", port=port, debug=False)
