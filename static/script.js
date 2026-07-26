const form = document.getElementById("link-form");
const urlInput = document.getElementById("url-input");
const checkBtn = document.getElementById("check-btn");
const consoleBody = document.getElementById("console-body");
const downloadFrame = document.getElementById("download-frame");

const resultSection = document.getElementById("result");
const resultThumb = document.getElementById("result-thumb");
const resultPlatform = document.getElementById("result-platform");
const resultTitle = document.getElementById("result-title");
const resultUploader = document.getElementById("result-uploader");
const resultGalleryNote = document.getElementById("result-gallery-note");
const formatGrid = document.getElementById("format-grid");

let frameArmed = false;

function log(message, type = "") {
  const p = document.createElement("p");
  p.className = "log-line" + (type ? ` ${type}` : "");
  p.textContent = `$ ${message}`;
  consoleBody.appendChild(p);
  consoleBody.scrollTop = consoleBody.scrollHeight;
}

function clearLog() {
  consoleBody.innerHTML = "";
}

function safeFileName(name, ext) {
  const clean = (name || "hasil").replace(/[\\/:*?"<>|]+/g, "_").slice(0, 60);
  return `${clean}.${ext}`;
}

// ---- Link video/foto langsung: proxy same-origin -> auto-download reliable ----
function buildFetchLink(src, name) {
  const params = new URLSearchParams({ src, name });
  return `/api/fetch?${params.toString()}`;
}

// ---- Untuk kasus yang wajib diproses server (audio convert, foto banyak = zip) ----
function triggerServerDownload(url, type) {
  const f = document.createElement("form");
  f.method = "POST";
  f.action = "/api/download";
  f.target = "download-frame";
  f.style.display = "none";

  const urlField = document.createElement("input");
  urlField.name = "url";
  urlField.value = url;
  f.appendChild(urlField);

  const typeField = document.createElement("input");
  typeField.name = "type";
  typeField.value = type;
  f.appendChild(typeField);

  document.body.appendChild(f);
  frameArmed = true;
  f.submit();
  f.remove();
}

function makeLinkButton({ label, sub, cls, href, onClick }) {
  const el = document.createElement(href ? "a" : "button");
  el.className = `format-btn ${cls}`;
  if (href) {
    el.href = href;
    el.setAttribute("download", "");
    el.rel = "noreferrer";
    el.target = "_blank";
  }
  el.innerHTML = `
    <span class="fmt-icon">${cls.includes("audio") ? "♪" : cls.includes("photo") ? "▣" : "▶"}</span>
    <span class="fmt-label">${label}</span>
    <span class="fmt-sub">${sub}</span>
  `;
  if (onClick) el.addEventListener("click", onClick);
  return el;
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = urlInput.value.trim();
  if (!url) return;

  clearLog();
  resultSection.classList.add("hidden");
  formatGrid.innerHTML = "";
  checkBtn.disabled = true;
  log("mengambil data & link dari sumber...");

  try {
    const res = await fetch("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json();

    if (!res.ok) {
      log(data.error || "terjadi kesalahan.", "err");
      checkBtn.disabled = false;
      return;
    }

    log(`platform: ${data.platform.toUpperCase()} — judul: ${data.title}`, "info");
    log("link siap. klik salah satu tombol di bawah untuk langsung tersimpan.", "info");

    resultThumb.src = data.thumbnail || "";
    resultPlatform.textContent = data.platform.toUpperCase();
    resultTitle.textContent = data.title;
    resultUploader.textContent = data.uploader || "-";

    if (data.is_gallery && data.photo_count > 1) {
      resultGalleryNote.textContent = `Berisi ${data.photo_count} foto — tombol Foto akan kirim sebagai .zip`;
      resultGalleryNote.classList.remove("hidden");
    } else {
      resultGalleryNote.classList.add("hidden");
    }

    // ---- render tombol dinamis sesuai apa yang tersedia ----
    formatGrid.innerHTML = "";
    const links = data.links || {};
    const isTiktok = data.platform === "tiktok";

    if (links.video) {
      formatGrid.appendChild(makeLinkButton({
        label: isTiktok ? "VIDEO (NO WM)" : "VIDEO",
        sub: "MP4 · langsung",
        cls: "fmt-video",
        href: buildFetchLink(links.video, safeFileName(data.title, "mp4")),
      }));
    }
    if (links.video_alt && links.video_alt !== links.video) {
      formatGrid.appendChild(makeLinkButton({
        label: isTiktok ? "VIDEO (HD)" : "VIDEO (HD)",
        sub: "MP4 · langsung",
        cls: "fmt-video",
        href: buildFetchLink(links.video_alt, safeFileName(data.title + " HD", "mp4")),
      }));
    }
    if (data.photo_count === 1 && links.photos[0]) {
      formatGrid.appendChild(makeLinkButton({
        label: "FOTO",
        sub: "JPG · langsung",
        cls: "fmt-photo",
        href: buildFetchLink(links.photos[0], safeFileName(data.title, "jpg")),
      }));
    } else if (data.photo_count > 1) {
      formatGrid.appendChild(makeLinkButton({
        label: `FOTO (${data.photo_count})`,
        sub: "ZIP · via server",
        cls: "fmt-photo",
        onClick: (ev) => {
          ev.preventDefault();
          log("membungkus foto jadi .zip di server...", "info");
          triggerServerDownload(url, "photo");
        },
      }));
    }
    formatGrid.appendChild(makeLinkButton({
      label: "AUDIO",
      sub: "MP3 · convert di server",
      cls: "fmt-audio",
      onClick: (ev) => {
        ev.preventDefault();
        log("mengonversi audio ke MP3 di server...", "info");
        triggerServerDownload(url, "audio");
      },
    }));

    resultSection.classList.remove("hidden");
  } catch (err) {
    log(`koneksi ke server gagal: ${err.message}`, "err");
  } finally {
    checkBtn.disabled = false;
  }
});

downloadFrame.addEventListener("load", () => {
  if (!frameArmed) return;
  frameArmed = false;
  try {
    const doc = downloadFrame.contentDocument;
    const text = doc && doc.body ? doc.body.innerText.trim() : "";
    if (text) {
      let msg = text;
      try { msg = JSON.parse(text).error || text; } catch (e) {}
      log(msg, "err");
    } else {
      log("file diterima browser — cek notifikasi/download bar.", "info");
    }
  } catch (err) {
    log("file diterima browser — cek notifikasi/download bar.", "info");
  }
});
