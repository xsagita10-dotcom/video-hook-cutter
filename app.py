"""
Video Hook Cutter — prototipe v0.1
-----------------------------------
Alur:
  1. Upload video
  2. Transkrip + timestamp per kata (OpenAI Whisper API)
  3. Claude memberi label Hook / Body / CTA memakai framework (AIDA, PAS, dll.)
  4. Pilih kombinasi -> FFmpeg memotong & menggabungkan -> unduh MP4

Jalankan:  streamlit run app.py
"""

import hmac
import html
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

# override=True: isi file .env MENANG atas variabel lingkungan Windows yang mungkin
# masih menyimpan API key lama dari proyek lain.
load_dotenv(Path(__file__).parent / ".env", override=True)


def bersihkan_key(k: str) -> str:
    """Buang spasi, enter, dan tanda kutip yang ikut ter-copy."""
    return (k or "").strip().strip('"').strip("'").strip()

# ------------------------------------------------------------------
# Pengaturan dasar
# ------------------------------------------------------------------
# Folder semua file sementara & hasil (bisa diganti lewat variabel WORK_DIR saat online)
WORK_DIR = Path(os.getenv("WORK_DIR") or (Path(__file__).parent / "kerja"))
WORK_DIR.mkdir(parents=True, exist_ok=True)


def ambil_rahasia(nama: str, default: str = "") -> str:
    """Ambil nilai dari .env / variabel lingkungan / secrets server."""
    nilai = os.getenv(nama)
    if nilai is None:
        try:
            nilai = st.secrets.get(nama)
        except Exception:
            nilai = None
    return bersihkan_key(nilai if nilai is not None else default)

CLAUDE_MODEL_DEFAULT = "claude-sonnet-5-5"
PADDING_DETIK = 0.15  # jeda kecil di awal/akhir potongan supaya tidak terpotong kasar

FRAMEWORKS = {
    "AIDA": "Attention (hook) -> Interest & Desire (body) -> Action (CTA)",
    "PAS": "Problem (hook) -> Agitate & Solution (body) -> CTA",
    "BAB": "Before (hook) -> After & Bridge (body) -> CTA",
    "Hook-Body-CTA bebas": "Pilih bagian terbaik sebagai hook, body dan CTA tanpa framework khusus",
}

KATEGORI = ["hook", "body", "cta"]
LABEL_KATEGORI = {"hook": "🎣 Hook", "body": "📦 Body", "cta": "👉 Call to Action"}


# ------------------------------------------------------------------
# Utilitas FFmpeg
# ------------------------------------------------------------------
def cek_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def jalankan(cmd: list[str]) -> None:
    """Menjalankan perintah; kalau gagal, tampilkan pesan error FFmpeg."""
    hasil = subprocess.run(cmd, capture_output=True, text=True)
    if hasil.returncode != 0:
        raise RuntimeError(hasil.stderr[-1500:])


def durasi_video(path: Path) -> float:
    hasil = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    return float(hasil.stdout.strip() or 0)


def ambil_audio(video: Path, audio: Path) -> None:
    """Ambil audio mono kecil (hemat ukuran untuk dikirim ke API)."""
    jalankan(["ffmpeg", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
              "-b:a", "48k", str(audio)])


GAYA_SAMBUNGAN = {
    "Halus (crossfade)": "Gambar & suara saling memudar ±0,25 detik di setiap sambungan",
    "Zoom punch-in": "Potongan diselang-seling normal / zoom 12% — gaya kreator TikTok & Reels",
    "Langsung (jump cut)": "Potong langsung tanpa efek, hanya suara dihaluskan",
}
FORMAT_HASIL = {
    "Ikuti video pertama": None,
    "9:16 · TikTok / Reels / Shorts": (1080, 1920),
    "1:1 · Feed": (1080, 1080),
    "16:9 · YouTube": (1920, 1080),
}
FADE_AUDIO = 0.04   # detik, menghilangkan bunyi "klik" di sambungan
CROSSFADE = 0.25    # detik
ZOOM = 1.12


def info_video(path: Path) -> dict:
    """Ukuran tampil (sudah memperhitungkan rotasi HP) dan ada/tidaknya audio."""
    hasil = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height:stream_side_data=rotation:stream_tags=rotate",
         "-of", "json", str(path)], capture_output=True, text=True)
    data = json.loads(hasil.stdout or "{}")
    w = h = 0
    rot = 0
    audio = False
    for sdat in data.get("streams", []):
        if sdat.get("codec_type") == "audio":
            audio = True
        if sdat.get("codec_type") == "video" and not w:
            w, h = int(sdat.get("width", 0)), int(sdat.get("height", 0))
            for sd in sdat.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = int(float(sd["rotation"]))
            rot = rot or int(float((sdat.get("tags") or {}).get("rotate", 0) or 0))
    if abs(rot) % 180 == 90:
        w, h = h, w
    return {"w": w // 2 * 2, "h": h // 2 * 2, "audio": audio}


def potong_dan_gabung(potongan: list[dict], output: Path, gaya: str = "Halus (crossfade)",
                      ukuran: tuple[int, int] | None = None, isi_penuh: bool = False) -> None:
    """Potong tiap segmen dari video sumbernya masing-masing (seg["path"]), samakan ukuran,
    haluskan sambungan, lalu gabungkan."""
    folder = output.parent / f"tmp_{uuid.uuid4().hex[:6]}"
    folder.mkdir()
    if ukuran is None:
        i0 = info_video(potongan[0]["path"])
        ukuran = (i0["w"], i0["h"])
    w, h = ukuran
    enc_v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30"]
    enc_a = ["-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k"]
    daftar, durasi, cache = [], [], {}
    for i, seg in enumerate(potongan):
        src = Path(seg["path"])
        if src not in cache:
            cache[src] = (durasi_video(src), info_video(src))
        total, info = cache[src]
        mulai = max(0.0, seg["mulai"] - PADDING_DETIK)
        selesai = min(total, seg["selesai"] + PADDING_DETIK)
        dur = max(0.1, selesai - mulai)
        fade = min(FADE_AUDIO, dur / 4)
        af = f"afade=t=in:d={fade:.3f},afade=t=out:st={dur - fade:.3f}:d={fade:.3f}"
        # Samakan ukuran semua potongan (video beda ukuran diberi bingkai hitam, tidak gepeng)
        if isi_penuh:  # isi layar penuh, pinggir yang berlebih dipotong
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30"
        else:          # tampil utuh, sisa layar diberi bingkai hitam
            vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                  f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps=30")
        if gaya.startswith("Zoom") and i % 2 == 1:
            zw, zh = int(w * ZOOM) // 2 * 2, int(h * ZOOM) // 2 * 2
            vf += f",scale={zw}:{zh},crop={w}:{h}"
        vf += ",setsar=1"
        part = folder / f"part_{i:02d}.mp4"
        cmd = ["ffmpeg", "-y", "-ss", f"{mulai:.3f}", "-to", f"{selesai:.3f}", "-i", str(src)]
        if info["audio"]:
            cmd += ["-vf", vf, "-af", af]
        else:  # video tanpa suara: beri audio hening supaya bisa digabung
            cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                    "-vf", vf, "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
        jalankan(cmd + [*enc_v, *enc_a, "-movflags", "+faststart", str(part)])
        daftar.append(part)
        durasi.append(durasi_video(part) or dur)

    if gaya.startswith("Halus") and len(daftar) > 1:
        t = min(CROSSFADE, min(durasi) / 3)
        cmd = ["ffmpeg", "-y"]
        for part in daftar:
            cmd += ["-i", str(part)]
        filt, v_prev, a_prev, panjang = [], "[0:v]", "[0:a]", durasi[0]
        for i in range(1, len(daftar)):
            offset = panjang - t
            v_out, a_out = f"[v{i}]", f"[a{i}]"
            filt.append(f"{v_prev}[{i}:v]xfade=transition=fade:duration={t:.3f}:offset={offset:.3f}{v_out}")
            filt.append(f"{a_prev}[{i}:a]acrossfade=d={t:.3f}{a_out}")
            v_prev, a_prev, panjang = v_out, a_out, panjang + durasi[i] - t
        cmd += ["-filter_complex", ";".join(filt), "-map", v_prev, "-map", a_prev,
                *enc_v, *enc_a, "-movflags", "+faststart", str(output)]
        jalankan(cmd)
    else:
        list_file = folder / "daftar.txt"
        list_file.write_text("".join(f"file '{p.name}'\n" for p in daftar), encoding="utf-8")
        jalankan(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                  "-c", "copy", "-movflags", "+faststart", str(output)])
    shutil.rmtree(folder, ignore_errors=True)


# ------------------------------------------------------------------
# Transkripsi (OpenAI Whisper API)
# ------------------------------------------------------------------
def _ke_dict(obj):
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return dict(obj)


def transkrip(audio: Path, api_key: str, bahasa: str) -> dict:
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    with open(audio, "rb") as f:
        res = client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            language=bahasa or None,
            response_format="verbose_json",
            timestamp_granularities=["word", "segment"],
        )
    res = _ke_dict(res)
    kata = [_ke_dict(w) for w in (res.get("words") or [])]
    kalimat = [_ke_dict(s) for s in (res.get("segments") or [])]
    return {
        "teks": res.get("text", ""),
        "kata": [{"kata": w["word"], "mulai": float(w["start"]), "selesai": float(w["end"])} for w in kata],
        "kalimat": [{"teks": s["text"].strip(), "mulai": float(s["start"]), "selesai": float(s["end"])}
                    for s in kalimat],
    }


# ------------------------------------------------------------------
# Analisis Claude
# ------------------------------------------------------------------
PROMPT_SISTEM = """Kamu adalah copywriter & editor video konten pendek (TikTok, Reels, Shorts) yang ahli.
Tugasmu: dari transkrip bertimestamp, temukan bagian-bagian yang bisa dipakai sebagai HOOK, BODY dan CTA,
lalu beri label sesuai framework yang diminta.
Transkrip bisa berasal dari BEBERAPA video (V1, V2, ...). Setiap segmen HARUS menyebut video asalnya,
dan satu segmen hanya boleh berasal dari satu video. Kandidat boleh diambil dari video mana saja.

Aturan:
- Pakai HANYA kalimat yang benar-benar ada di transkrip. Jangan mengarang teks.
- Waktu "mulai" dan "selesai" (detik) harus mengikuti timestamp di transkrip, tidak boleh memotong di tengah kata.
- Setiap segmen harus utuh dan masuk akal kalau diputar sendiri.
- Hook: 1-8 detik, langsung menarik perhatian. Body: inti pesan. CTA: ajakan bertindak.
- Kalau ada beberapa kandidat yang bagus, buat beberapa (Hook 1, Hook 2, dst.), urutkan dari yang terbaik.
- Segmen boleh tumpang tindih kalau memang ada beberapa versi pemotongan yang bagus.
- Kalau tidak ada CTA yang jelas, beri daftar CTA kosong.

Jawab HANYA dengan JSON valid, tanpa teks lain, dengan format:
{
  "ringkasan": "1-2 kalimat isi video",
  "segmen": [
    {"video": "V1", "kategori": "hook|body|cta", "peran": "mis. Attention / Problem / Desire",
     "mulai": 1.0, "selesai": 5.2, "teks": "kutipan teks segmen",
     "alasan": "kenapa bagian ini cocok", "skor": 1-10}
  ]
}"""


def format_transkrip(data: dict) -> str:
    """data = {"V1": transkrip, "V2": transkrip, ...}"""
    bagian = []
    for vid, d in data.items():
        bagian.append(f"=== Video {vid} ===")
        bagian += [f"[{vid} {k['mulai']:.2f}-{k['selesai']:.2f}] {k['teks']}" for k in d["kalimat"]]
    return "\n".join(bagian)


def ambil_json(teks: str) -> dict:
    teks = teks.strip()
    teks = re.sub(r"^```(?:json)?\s*|\s*```$", "", teks)
    awal, akhir = teks.find("{"), teks.rfind("}")
    return json.loads(teks[awal:akhir + 1])


def rapikan_ke_kata(seg: dict, kata: list[dict]) -> dict:
    """Geser batas segmen ke awal/akhir kata terdekat supaya potongan rapi."""
    if not kata:
        return seg
    seg["mulai"] = min(kata, key=lambda w: abs(w["mulai"] - seg["mulai"]))["mulai"]
    kandidat = [w for w in kata if w["selesai"] > seg["mulai"]] or kata
    seg["selesai"] = min(kandidat, key=lambda w: abs(w["selesai"] - seg["selesai"]))["selesai"]
    return seg


def analisis(data: dict, api_key: str, model: str, framework: str, catatan: str) -> dict:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    pesan = (
        f"Framework: {framework} — {FRAMEWORKS[framework]}\n"
        f"Catatan tambahan dari user: {catatan or '-'}\n\n"
        f"Jumlah video: {len(data)}\n"
        f"Transkrip bertimestamp (detik, per video):\n{format_transkrip(data)}"
    )
    res = client.messages.create(
        model=model,
        max_tokens=6000,
        system=PROMPT_SISTEM,
        messages=[{"role": "user", "content": pesan}],
    )
    teks = "".join(b.text for b in res.content if getattr(b, "type", "") == "text")
    hasil = ambil_json(teks)

    # Beri nomor per kategori: Hook 1, Hook 2, Body 1, ...
    nomor = {k: 0 for k in KATEGORI}
    rapi = []
    for seg in hasil.get("segmen", []):
        kat = str(seg.get("kategori", "")).lower().strip()
        if kat not in KATEGORI:
            continue
        vid = str(seg.get("video") or "V1").upper().strip()
        if vid not in data:
            vid = next(iter(data))
        seg = rapikan_ke_kata(
            {**seg, "video": vid, "kategori": kat, "mulai": float(seg["mulai"]), "selesai": float(seg["selesai"])},
            data[vid]["kata"],
        )
        if seg["selesai"] <= seg["mulai"]:
            continue
        nomor[kat] += 1
        seg["id"] = f"{kat}_{nomor[kat]}"
        seg["nama"] = f"{kat.upper() if kat == 'cta' else kat.capitalize()} {nomor[kat]}"
        rapi.append(seg)
    hasil["segmen"] = rapi
    return hasil


# ------------------------------------------------------------------
# Tampilan (Streamlit) — desain custom, ramah HP
# ------------------------------------------------------------------
st.set_page_config(page_title="Video Hook Cutter", page_icon="✂️", layout="wide",
                   initial_sidebar_state="collapsed")

WARNA = {"hook": "#FF5C39", "body": "#0EA5A4", "cta": "#F5A524"}
IKON = {"hook": "🎣", "body": "📦", "cta": "👉"}

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
:root { --ink:#16131F; --muted:#6B6880; --line:#E9E6F2; --bg:#F6F5FB; --pri:#6C47FF; --pri2:#9B6BFF; }
html, body, [class*="css"], .stApp, button, input, textarea { font-family:'Plus Jakarta Sans', sans-serif !important; }
.stApp { background: var(--bg); }
[data-testid="stSidebar"], [data-testid="collapsedControl"], [data-testid="stToolbar"],
[data-testid="stDecoration"], header[data-testid="stHeader"], footer, #MainMenu { display:none !important; }
.block-container { padding: 1.2rem 1.2rem 4rem; max-width: 1080px; }
h1,h2,h3,h4 { color: var(--ink); letter-spacing:-.02em; }

/* Hero */
.hero { background: radial-gradient(120% 140% at 100% 0%, #3B2A8F 0%, #1B1530 55%, #120F1E 100%);
  border-radius: 22px; padding: 22px 24px 18px; color:#fff; position:relative; overflow:hidden; margin-bottom: 14px; }
.hero:after { content:""; position:absolute; width:260px; height:260px; right:-60px; top:-90px;
  background: radial-gradient(circle, rgba(155,107,255,.55), transparent 65%); }
.brand { display:flex; align-items:center; gap:12px; position:relative; z-index:1; }
.logo { width:42px; height:42px; border-radius:12px; display:grid; place-items:center; font-size:22px;
  background: linear-gradient(135deg, var(--pri), #FF5C39); box-shadow: 0 8px 24px rgba(108,71,255,.45); }
.brand b { font-size:1.25rem; font-weight:800; letter-spacing:-.02em; }
.brand span { display:block; font-size:.8rem; color:#BDB6E0; font-weight:500; }
.tag { margin:14px 0 16px; color:#DCD6F7; font-size:.95rem; position:relative; z-index:1; }
.steps { display:flex; gap:8px; position:relative; z-index:1; flex-wrap:wrap; }
.step { display:flex; align-items:center; gap:8px; padding:7px 12px 7px 7px; border-radius:999px;
  background: rgba(255,255,255,.07); color:#A8A1CC; font-size:.82rem; font-weight:600; border:1px solid rgba(255,255,255,.08); }
.step i { font-style:normal; width:22px; height:22px; border-radius:50%; display:grid; place-items:center;
  background: rgba(255,255,255,.12); font-size:.75rem; }
.step.on { background:#fff; color:var(--ink); }
.step.on i { background: var(--pri); color:#fff; }
.step.done { color:#E8E4FF; }
.step.done i { background:#2BD99F; color:#0B2B20; }

/* Kartu */
[class*="st-key-card"] { background:#fff; border:1px solid var(--line) !important; border-radius:20px !important;
  box-shadow: 0 1px 2px rgba(22,19,31,.04), 0 10px 30px rgba(22,19,31,.06); padding: 18px !important; }
[class*="st-key-seg"][class*="_on"] { border:2px solid var(--pri) !important;
  box-shadow: 0 0 0 4px rgba(108,71,255,.12), 0 8px 20px rgba(108,71,255,.15) !important; }
[class*="st-key-seg"] { background:#fff; border:1px solid var(--line) !important; border-radius:16px !important;
  box-shadow: 0 4px 14px rgba(22,19,31,.05); }
.sec { display:flex; align-items:center; gap:10px; margin:2px 0 4px; }
.sec .n { width:28px; height:28px; border-radius:9px; background:#F0ECFF; color:var(--pri);
  display:grid; place-items:center; font-weight:800; font-size:.85rem; }
.sec h3 { margin:0; padding:0; font-size:1.12rem; font-weight:800; }
.sub { color:var(--muted); font-size:.88rem; margin: 0 0 6px 38px; }

/* Upload */
[data-testid="stFileUploaderDropzone"] { border:2px dashed #CBBEFF !important; background:#FAF8FF !important;
  border-radius:16px !important; padding: 26px 16px !important; }
[data-testid="stFileUploaderDropzone"] button { border-radius:10px !important; }

/* Tombol */
.stButton button, .stDownloadButton button { border-radius:12px !important; font-weight:700 !important;
  padding:.6rem 1rem !important; transition: transform .08s ease; }
.stButton button[kind="primary"], .stDownloadButton button[kind="primary"],
[data-testid="stBaseButton-primary"] { background: linear-gradient(135deg, var(--pri), var(--pri2)) !important;
  border:0 !important; color:#fff !important; box-shadow: 0 8px 20px rgba(108,71,255,.30); }
.stButton button:active { transform: scale(.98); }

/* Fitur */
.feat { display:grid; grid-template-columns: repeat(3,1fr); gap:10px; margin-top:4px; }
.feat div { background:#fff; border:1px solid var(--line); border-radius:16px; padding:14px; }
.feat b { display:block; color:var(--ink); font-size:.92rem; margin:6px 0 2px; }
.feat span { color:var(--muted); font-size:.8rem; }
.feat em { font-style:normal; font-size:1.2rem; }

/* Segmen */
.seg-h { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
.badge { color:#fff; font-weight:800; font-size:.72rem; letter-spacing:.04em; padding:4px 9px; border-radius:8px; }
.chip { background:#F3F1F9; color:#4A4660; font-size:.75rem; font-weight:600; padding:4px 8px; border-radius:8px; }
.role { color:var(--muted); font-size:.78rem; font-weight:600; }
.quote { margin:10px 0 8px; padding:10px 12px; background:#FAF9FD; border-radius:12px;
  color:var(--ink); font-size:.93rem; line-height:1.45; border-left:4px solid var(--c); }
.why { color:var(--muted); font-size:.8rem; line-height:1.4; }
.bar { height:6px; background:#EEEBF5; border-radius:99px; margin:8px 0 2px; overflow:hidden; }
.bar > div { height:100%; background: var(--c); border-radius:99px; }
.colh { display:flex; align-items:center; gap:8px; font-weight:800; color:var(--ink); margin: 6px 0 8px; }
.colh .dot { width:10px; height:10px; border-radius:50%; background:var(--c); }
.colh small { color:var(--muted); font-weight:600; }

/* Timeline */
.tl { display:flex; gap:4px; height:46px; margin:6px 0 6px; }
.tl div { border-radius:10px; color:#fff; font-size:.75rem; font-weight:800; display:flex; align-items:center;
  justify-content:center; min-width:54px; white-space:nowrap; overflow:hidden; padding:0 6px; }
.tl-total { color:var(--muted); font-size:.85rem; }
.tl-total b { color:var(--ink); }

video { max-height: 260px; width:auto !important; max-width:100%; border-radius:14px; background:#000; display:block; }
@media (max-width: 640px) {
  .block-container { padding: .6rem .7rem 4rem; }
  .hero { padding:18px 16px 14px; border-radius:18px; }
  .tag { font-size:.88rem; }
  .step { font-size:.74rem; padding:5px 9px 5px 5px; }
  .feat { grid-template-columns: 1fr; }
  video { max-height: 260px; }
}
</style>
""", unsafe_allow_html=True)

ss = st.session_state
e = html.escape


def hero(langkah_aktif: int):
    nama = ["Upload", "Analisis AI", "Susun konten", "Export"]
    items = []
    for i, n in enumerate(nama, start=1):
        kelas = "on" if i == langkah_aktif else ("done" if i < langkah_aktif else "")
        tanda = "✓" if i < langkah_aktif else str(i)
        items.append(f'<div class="step {kelas}"><i>{tanda}</i>{n}</div>')
    st.markdown(f"""
    <div class="hero">
      <div class="brand"><div class="logo">✂️</div><div><b>Video Hook Cutter</b><span>AI Video Editor</span></div></div>
      <div class="tag">Upload video, biarkan AI menemukan hook, body &amp; CTA terbaik, lalu rakit ulang dalam satu klik.</div>
      <div class="steps">{''.join(items)}</div>
    </div>""", unsafe_allow_html=True)


def judul_bagian(no, teks, sub=""):
    st.markdown(f'<div class="sec"><div class="n">{no}</div><h3>{e(teks)}</h3></div>'
                + (f'<div class="sub">{e(sub)}</div>' if sub else ""), unsafe_allow_html=True)


# ---------- Kunci akses ----------
APP_PASSWORD = ambil_rahasia("APP_PASSWORD")
if APP_PASSWORD and not ss.get("login"):
    hero(0)
    with st.container(border=True, key="card_login"):
        judul_bagian("🔒", "Masuk", "Aplikasi ini dilindungi kata sandi.")
        sandi = st.text_input("Kata sandi", type="password", label_visibility="collapsed",
                              placeholder="Masukkan kata sandi")
        if st.button("Masuk", type="primary", use_container_width=True):
            if hmac.compare_digest(sandi, APP_PASSWORD):
                ss.login = True
                st.rerun()
            st.error("Kata sandi salah.")
    st.stop()

langkah = 1
if ss.get("video"):
    langkah = 2
if ss.get("analisis"):
    langkah = 3
if ss.get("output"):
    langkah = 4
hero(langkah)

# ---------- Bar pengaturan ----------
kiri, kanan = st.columns([4, 1], vertical_alignment="center")
with kanan.popover("⚙️ Pengaturan", use_container_width=True):
    st.markdown("**Pengaturan**")
    framework = st.selectbox("Framework copywriting", list(FRAMEWORKS), key="cfg_fw")
    st.caption(FRAMEWORKS[framework])
    catatan = st.text_area("Catatan untuk AI (opsional)", key="cfg_note",
                           placeholder="mis. produk serum jerawat, target remaja")
    bahasa = st.text_input("Bahasa video (kode)", value="id", key="cfg_lang",
                           help="id = Indonesia, en = Inggris. Kosongkan untuk deteksi otomatis.")
    with st.expander("API key & model"):
        # Kunci dari server/.env TIDAK pernah dikirim ke browser pengguna.
        openai_key = ambil_rahasia("OPENAI_API_KEY")
        if openai_key:
            st.caption("OpenAI key: ✅ tersimpan di server")
        else:
            openai_key = bersihkan_key(st.text_input("OpenAI API key", type="password", key="cfg_oa"))
        anthropic_key = ambil_rahasia("ANTHROPIC_API_KEY")
        if anthropic_key:
            st.caption("Anthropic key: ✅ tersimpan di server")
        else:
            anthropic_key = bersihkan_key(st.text_input("Anthropic API key", type="password", key="cfg_an"))
        model = st.text_input("Model Claude", value=ambil_rahasia("CLAUDE_MODEL", CLAUDE_MODEL_DEFAULT),
                              key="cfg_model").strip()
        if st.button("🔑 Tes API key"):
            try:
                from openai import OpenAI
                OpenAI(api_key=openai_key).models.list()
                st.success("OpenAI key OK")
            except Exception as ex:
                st.error(f"OpenAI key gagal: {ex}")
            try:
                import anthropic
                anthropic.Anthropic(api_key=anthropic_key).messages.create(
                    model=model, max_tokens=5, messages=[{"role": "user", "content": "ping"}])
                st.success(f"Anthropic key OK (model {model})")
            except Exception as ex:
                st.error(f"Anthropic key / model gagal: {ex}")
kiri.markdown(f'<span class="chip">Framework: <b>{e(framework)}</b></span>', unsafe_allow_html=True)

if not cek_ffmpeg():
    st.error("FFmpeg belum terpasang atau belum dikenali. Ikuti langkah instalasi di PANDUAN.md.")
    st.stop()


def opsi_output(prefix: str):
    """Pilihan gaya sambungan + format hasil. Mengembalikan (gaya, ukuran, isi_penuh)."""
    gaya = st.radio("Gaya sambungan", list(GAYA_SAMBUNGAN), horizontal=True, key=f"{prefix}_gaya")
    st.caption(GAYA_SAMBUNGAN[gaya])
    a, b = st.columns([3, 2], vertical_alignment="bottom")
    fmt = a.selectbox("Format hasil", list(FORMAT_HASIL), key=f"{prefix}_fmt")
    isi = b.toggle("Isi penuh layar", key=f"{prefix}_isi", disabled=FORMAT_HASIL[fmt] is None,
                   help="Nyala: gambar memenuhi layar (pinggir terpotong). Mati: gambar utuh dengan bingkai hitam.")
    return gaya, FORMAT_HASIL[fmt], bool(isi and FORMAT_HASIL[fmt])


def video_kecil(path, **kw):
    a, _ = st.columns([3, 2])
    with a:
        st.video(str(path), **kw)


# ---------- Langkah 1: Upload ----------
MAKS_VIDEO = 5
with st.container(border=True, key="card_upload"):
    judul_bagian(1, "Video sumber", f"MP4, MOV, MKV atau WEBM · bisa beberapa video sekaligus (maks. {MAKS_VIDEO})")
    uploads = st.file_uploader("Pilih video", type=["mp4", "mov", "mkv", "webm", "m4v"],
                               accept_multiple_files=True, label_visibility="collapsed")
    tanda = "|".join(f"{u.name}:{u.size}" for u in uploads or [])
    if uploads and ss.get("nama_upload") != tanda:
        if len(uploads) > MAKS_VIDEO:
            st.error(f"Maksimal {MAKS_VIDEO} video per proyek.")
            st.stop()
        proyek = WORK_DIR / uuid.uuid4().hex[:8]
        proyek.mkdir()
        videos = {}
        for i, u in enumerate(uploads, start=1):
            path = proyek / (f"sumber_V{i}" + Path(u.name).suffix.lower())
            path.write_bytes(u.getbuffer())
            videos[f"V{i}"] = {"path": path, "nama": u.name}
        for k in [k for k in ss.keys() if not (str(k).startswith("cfg_") or k == "login")]:
            del ss[k]
        ss.nama_upload = tanda
        ss.proyek, ss.videos = proyek, videos
        ss.video = True  # penanda: sudah ada video
        st.rerun()

    if ss.get("videos"):
        vids = ss.videos
        kol = st.columns(min(len(vids), 3))
        for i, (vid, v) in enumerate(vids.items()):
            with kol[i % len(kol)]:
                st.markdown(f'<span class="badge" style="background:var(--pri)">{vid}</span> '
                            f'<span class="role">{e(v["nama"])}</span>', unsafe_allow_html=True)
                st.video(str(v["path"]))
        if len(vids) > 1:
            st.caption("Tanpa AI: sambungkan semua video utuh sesuai urutan upload (V1 → V2 → …).")
            with st.expander("Opsi gabungan"):
                gaya_u, ukuran_u, isi_u = opsi_output("cfg_utuh")
            if st.button("🔗 Gabung semua video utuh", use_container_width=True):
                bagian = [{"path": v["path"], "mulai": 0.0, "selesai": durasi_video(v["path"])}
                          for v in vids.values()]
                out_u = ss.proyek / f"gabung_utuh_{gaya_u.split()[0].lower()}.mp4"
                try:
                    with st.spinner("Menggabungkan semua video…"):
                        potong_dan_gabung(bagian, out_u, gaya_u, ukuran_u, isi_u)
                    ss.output_utuh = out_u
                except Exception as ex:
                    st.error(f"Gagal menggabungkan: {ex}")
            if ss.get("output_utuh") and Path(ss.output_utuh).exists():
                st.success("Video gabungan siap")
                video_kecil(ss.output_utuh)
                st.download_button("⬇️ Unduh video gabungan", data=Path(ss.output_utuh).read_bytes(),
                                   file_name=Path(ss.output_utuh).name, mime="video/mp4",
                                   use_container_width=True, key="dl_utuh")
if "video" not in ss:
    st.markdown("""
    <div class="feat">
      <div><em>🎧</em><b>Transkrip otomatis</b><span>Setiap kata diberi timestamp, jadi potongannya presisi.</span></div>
      <div><em>🧠</em><b>Kerangka copywriting</b><span>AI memberi label hook, body &amp; CTA dengan AIDA, PAS atau BAB.</span></div>
      <div><em>🎬</em><b>Rakit &amp; unduh</b><span>Pilih kombinasi, video langsung dipotong dan digabung.</span></div>
    </div>""", unsafe_allow_html=True)
    st.stop()

# ---------- Langkah 2: Analisis ----------
with st.container(border=True, key="card_analisis"):
    judul_bagian(2, "Analisis AI", f"Transkrip + susun kandidat dengan framework {framework}")
    sudah = bool(ss.get("analisis"))
    if st.button("🔄 Analisis ulang" if sudah else "✨ Analisis video",
                 type="secondary" if sudah else "primary", use_container_width=True):
        if not openai_key or not anthropic_key:
            st.error("API key belum diisi. Buka ⚙️ Pengaturan → API key & model.")
            st.stop()
        try:
            with st.status("Memproses…", expanded=True) as status:
                hasil_tr = {}
                for vid, v in ss.videos.items():
                    st.write(f"{vid}: mengambil audio & mentranskrip…")
                    audio = ss.proyek / f"audio_{vid}.mp3"
                    ambil_audio(v["path"], audio)
                    hasil_tr[vid] = transkrip(audio, openai_key, bahasa.strip())
                ss.transkrip = hasil_tr
                st.write(f"Menyusun kerangka {framework} (Claude)…")
                ss.analisis = analisis(ss.transkrip, anthropic_key, model, framework, catatan)
                (ss.proyek / "hasil_analisis.json").write_text(
                    json.dumps({"transkrip": ss.transkrip, "analisis": ss.analisis}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
                status.update(label="Selesai ✅", state="complete")
            st.rerun()
        except Exception as ex:
            st.error(f"Terjadi kesalahan: {ex}")
            st.stop()
    if ss.get("analisis"):
        st.markdown(f"**Ringkasan:** {e(ss.analisis.get('ringkasan', '-'))}")
        with st.expander("📝 Transkrip lengkap"):
            st.text(format_transkrip(ss.transkrip))

if "analisis" not in ss:
    st.stop()

segmen = ss.analisis["segmen"]
if not segmen:
    st.warning("AI tidak menemukan segmen. Coba framework lain atau tambahkan catatan.")
    st.stop()

# Pilihan awal: kandidat pertama tiap kategori (sekali saja)
for _k in KATEGORI:
    if f"pilih_{_k}" not in ss:
        _c = [x["nama"] for x in segmen if x["kategori"] == _k]
        ss[f"pilih_{_k}"] = _c[:1]


def pilih_satu(kat: str, nama: str):
    """Tombol Pilih di kartu: jadikan kandidat ini pilihan kategori tsb (klik lagi = batal)."""
    kunci = f"pilih_{kat}"
    ss[kunci] = [] if ss.get(kunci) == [nama] else [nama]
    ss.pop("output", None)


# ---------- Langkah 3: Susun konten ----------
with st.container(border=True, key="card_susun"):
    judul_bagian(3, "Susun konten", "Tinjau kandidat, lalu pilih urutannya di bawah")
    kolom = st.columns(3)
    for kat, kol in zip(KATEGORI, kolom):
        daftar = [s for s in segmen if s["kategori"] == kat]
        with kol:
            st.markdown(f'<div class="colh" style="--c:{WARNA[kat]}"><span class="dot"></span>'
                        f'{IKON[kat]} {e(LABEL_KATEGORI[kat].split(" ", 1)[1])} <small>· {len(daftar)}</small></div>',
                        unsafe_allow_html=True)
            if not daftar:
                st.caption("Tidak ada kandidat.")
            for s in daftar:
                terpilih = s["nama"] in ss.get(f"pilih_{kat}", [])
                with st.container(border=True, key=f"seg_{s['id']}{'_on' if terpilih else ''}"):
                    dur = s["selesai"] - s["mulai"]
                    skor = s.get("skor") or 0
                    try:
                        lebar = max(0, min(100, float(skor) * 10))
                    except (TypeError, ValueError):
                        lebar = 0
                    st.markdown(f"""
                    <div style="--c:{WARNA[kat]}">
                      <div class="seg-h"><span class="badge" style="background:{WARNA[kat]}">{e(s['nama']).upper()}</span>
                        <span class="chip">🎞 {e(s.get('video', 'V1'))}</span>
                        <span class="chip">{s['mulai']:.1f}–{s['selesai']:.1f}s</span>
                        <span class="chip">{dur:.1f} dtk</span>
                        <span class="role">{e(str(s.get('peran', '')))}</span></div>
                      <div class="quote">“{e(str(s.get('teks', '')))}”</div>
                      <div class="bar"><div style="width:{lebar}%"></div></div>
                      <div class="why">Skor {e(str(skor))}/10 · {e(str(s.get('alasan', '')))}</div>
                    </div>""", unsafe_allow_html=True)
                    b1, b2 = st.columns([1, 1], vertical_alignment="center")
                    b1.button("✓ Dipilih" if terpilih else "＋ Pilih", key=f"pl_{s['id']}",
                              type="primary" if terpilih else "secondary", use_container_width=True,
                              on_click=pilih_satu, args=(kat, s["nama"]))
                    if b2.toggle("▶ Preview", key=f"pv_{s['id']}"):
                        st.video(str(ss.videos[s["video"]]["path"]), start_time=int(s["mulai"]), end_time=int(s["selesai"]) + 1)
                    with st.expander("Atur waktu manual"):
                        s["mulai"] = st.number_input("Mulai (dtk)", value=float(s["mulai"]), step=0.1,
                                                     min_value=0.0, key=f"m_{s['id']}")
                        s["selesai"] = st.number_input("Selesai (dtk)", value=float(s["selesai"]), step=0.1,
                                                       min_value=0.0, key=f"s_{s['id']}")

    def _nilai(x):
        try:
            return float(x.get("skor") or 0)
        except (TypeError, ValueError):
            return 0.0

    def pilih_terbaik():
        """Pilih 1 Hook, 1 Body, 1 CTA dengan skor tertinggi, lalu minta render otomatis."""
        for k in KATEGORI:
            calon = [x for x in segmen if x["kategori"] == k]
            # max() mengambil yang pertama kalau skornya sama (AI sudah mengurutkan dari terbaik)
            ss[f"pilih_{k}"] = [max(calon, key=_nilai)["nama"]] if calon else []
        ss.render_otomatis = True

    st.button("⚡ Pilih skor tertinggi & gabungkan", type="primary", use_container_width=True,
              on_click=pilih_terbaik, help="Otomatis memilih Hook, Body dan CTA dengan skor tertinggi, lalu langsung membuat videonya")

    st.markdown("##### Urutan video akhir")
    st.caption("Urutan klik = urutan di video. Boleh lebih dari satu per kategori, atau kosongkan.")
    pilihan = []
    pk = st.columns(3)
    for kat, kol in zip(KATEGORI, pk):
        opsi = {s["nama"]: s for s in segmen if s["kategori"] == kat}
        with kol:
            dipilih = st.multiselect(LABEL_KATEGORI[kat], list(opsi), key=f"pilih_{kat}")
        pilihan += [opsi[n] for n in dipilih]

    if pilihan:
        total = sum(max(0.1, s["selesai"] - s["mulai"]) for s in pilihan)
        blok = "".join(
            f'<div style="flex:{max(0.1, s["selesai"] - s["mulai"]):.2f};background:{WARNA[s["kategori"]]}">'
            f'{e(s["nama"])} · {e(s.get("video", ""))}</div>' for s in pilihan)
        st.markdown(f'<div class="tl">{blok}</div>'
                    f'<div class="tl-total">Durasi total ± <b>{total:.1f} detik</b> · {len(pilihan)} potongan</div>',
                    unsafe_allow_html=True)

# ---------- Langkah 4: Export ----------
with st.container(border=True, key="card_export"):
    judul_bagian(4, "Export", "Potong & gabungkan jadi satu MP4")
    gaya, ukuran, isi = opsi_output("cfg")
    klik = st.button("🎬 Buat video", type="primary", disabled=not pilihan, use_container_width=True)
    if (klik or ss.pop("render_otomatis", False)) and pilihan:
        salah = [s["nama"] for s in pilihan if s["selesai"] <= s["mulai"]]
        if salah:
            st.error("Waktu selesai harus lebih besar dari waktu mulai: " + ", ".join(salah))
            st.stop()
        output = ss.proyek / ("_".join(s["id"] for s in pilihan) + f"_{gaya.split()[0].lower()}.mp4")
        try:
            with st.spinner("Memotong & menggabungkan…"):
                potong_dan_gabung([{**s, "path": ss.videos[s["video"]]["path"]} for s in pilihan], output, gaya,
                                  ukuran, isi)
            ss.output = output
            st.rerun()
        except Exception as ex:
            st.error(f"Gagal membuat video: {ex}")

    if ss.get("output") and Path(ss.output).exists():
        st.success(f"Video siap: {Path(ss.output).name}")
        video_kecil(ss.output)
        st.download_button("⬇️ Unduh MP4", data=Path(ss.output).read_bytes(), file_name=Path(ss.output).name,
                           mime="video/mp4", type="primary", use_container_width=True)
