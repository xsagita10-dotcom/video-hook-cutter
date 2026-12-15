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


def potong_dan_gabung(video: Path, potongan: list[dict], output: Path) -> None:
    """Potong tiap segmen (re-encode supaya presisi) lalu gabungkan."""
    folder = output.parent / f"tmp_{uuid.uuid4().hex[:6]}"
    folder.mkdir()
    total = durasi_video(video)
    daftar = []
    for i, seg in enumerate(potongan):
        mulai = max(0.0, seg["mulai"] - PADDING_DETIK)
        selesai = min(total, seg["selesai"] + PADDING_DETIK)
        part = folder / f"part_{i:02d}.mp4"
        jalankan([
            "ffmpeg", "-y", "-ss", f"{mulai:.3f}", "-to", f"{selesai:.3f}", "-i", str(video),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k",
            "-movflags", "+faststart", str(part),
        ])
        daftar.append(part)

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
    {"kategori": "hook|body|cta", "peran": "mis. Attention / Problem / Desire",
     "mulai": 1.0, "selesai": 5.2, "teks": "kutipan teks segmen",
     "alasan": "kenapa bagian ini cocok", "skor": 1-10}
  ]
}"""


def format_transkrip(data: dict) -> str:
    return "\n".join(f"[{k['mulai']:.2f}-{k['selesai']:.2f}] {k['teks']}" for k in data["kalimat"])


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
        f"Transkrip bertimestamp (detik):\n{format_transkrip(data)}"
    )
    res = client.messages.create(
        model=model,
        max_tokens=4000,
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
        seg = rapikan_ke_kata(
            {**seg, "kategori": kat, "mulai": float(seg["mulai"]), "selesai": float(seg["selesai"])},
            data["kata"],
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
# Tampilan (Streamlit) — dibuat ramah HP
# ------------------------------------------------------------------
st.set_page_config(page_title="Video Hook Cutter", page_icon="✂️", layout="wide",
                   initial_sidebar_state="collapsed")
st.markdown("""
<style>
  [data-testid="stSidebar"], [data-testid="collapsedControl"] {display: none;}
  .block-container {padding-top: 1.2rem; max-width: 1100px;}
  video {max-height: 320px; border-radius: 10px;}
  @media (max-width: 640px) { video {max-height: 260px;} h1 {font-size: 1.6rem !important;} }
</style>
""", unsafe_allow_html=True)

ss = st.session_state

# ---------- Kunci akses (wajib kalau dipasang online) ----------
APP_PASSWORD = ambil_rahasia("APP_PASSWORD")
if APP_PASSWORD and not ss.get("login"):
    st.title("✂️ Video Hook Cutter")
    sandi = st.text_input("Kata sandi", type="password")
    if st.button("Masuk", type="primary"):
        if hmac.compare_digest(sandi, APP_PASSWORD):
            ss.login = True
            st.rerun()
        st.error("Kata sandi salah.")
    st.stop()

# ---------- Judul + tombol Pengaturan ----------
judul, tombol = st.columns([5, 1], vertical_alignment="center")
judul.title("✂️ Video Hook Cutter")
with tombol.popover("⚙️", help="Pengaturan", use_container_width=True):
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
            except Exception as e:
                st.error(f"OpenAI key gagal: {e}")
            try:
                import anthropic
                anthropic.Anthropic(api_key=anthropic_key).messages.create(
                    model=model, max_tokens=5, messages=[{"role": "user", "content": "ping"}])
                st.success(f"Anthropic key OK (model {model})")
            except Exception as e:
                st.error(f"Anthropic key / model gagal: {e}")

st.caption(f"Framework: **{framework}** · ubah lewat tombol ⚙️")

if not cek_ffmpeg():
    st.error("FFmpeg belum terpasang atau belum dikenali. Ikuti langkah instalasi di PANDUAN.md.")
    st.stop()


def video_kecil(path, **kw):
    """Preview video yang tidak memenuhi layar (di HP otomatis selebar layar)."""
    kiri, _ = st.columns([2, 3])
    with kiri:
        st.video(str(path), **kw)


# ---------- Langkah 1: Upload ----------
st.subheader("1. Upload video")
upload = st.file_uploader("Pilih video (MP4, MOV, MKV, WEBM)", type=["mp4", "mov", "mkv", "webm", "m4v"])
if upload is not None and ss.get("nama_upload") != upload.name + str(upload.size):
    proyek = WORK_DIR / uuid.uuid4().hex[:8]
    proyek.mkdir()
    path = proyek / ("sumber" + Path(upload.name).suffix.lower())
    path.write_bytes(upload.getbuffer())
    for k in [k for k in ss.keys() if not (str(k).startswith("cfg_") or k == "login")]:
        del ss[k]   # reset data video lama, pengaturan & login tetap
    ss.nama_upload = upload.name + str(upload.size)
    ss.proyek, ss.video = proyek, path

if "video" not in ss:
    st.info("Upload video untuk mulai.")
    st.stop()

video_kecil(ss.video)

# ---------- Langkah 2: Transkrip + analisis ----------
st.subheader("2. Transkrip & analisis AI")
if st.button("🔍 Transkrip & susun Hook / Body / CTA", type="primary", use_container_width=True):
    if not openai_key or not anthropic_key:
        st.error("API key belum diisi. Buka tombol ⚙️ → API key & model.")
        st.stop()
    try:
        with st.status("Memproses…", expanded=True) as status:
            st.write("Mengambil audio…")
            audio = ss.proyek / "audio.mp3"
            ambil_audio(ss.video, audio)
            st.write("Mentranskrip (Whisper)…")
            ss.transkrip = transkrip(audio, openai_key, bahasa.strip())
            st.write(f"Menyusun kerangka {framework} (Claude)…")
            ss.analisis = analisis(ss.transkrip, anthropic_key, model, framework, catatan)
            (ss.proyek / "hasil_analisis.json").write_text(
                json.dumps({"transkrip": ss.transkrip, "analisis": ss.analisis}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            status.update(label="Selesai ✅", state="complete")
    except Exception as e:
        st.error(f"Terjadi kesalahan: {e}")
        st.stop()

if "analisis" not in ss:
    st.stop()

with st.expander("📝 Transkrip lengkap"):
    st.text(format_transkrip(ss.transkrip))

st.markdown(f"**Ringkasan:** {ss.analisis.get('ringkasan', '-')}")

segmen = ss.analisis["segmen"]
if not segmen:
    st.warning("AI tidak menemukan segmen. Coba framework lain atau tambahkan catatan.")
    st.stop()

# ---------- Langkah 3: Tinjau & pilih ----------
st.subheader("3. Tinjau segmen & pilih kombinasi")
kolom = st.columns(3)
for kat, kol in zip(KATEGORI, kolom):
    with kol:
        st.markdown(f"### {LABEL_KATEGORI[kat]}")
        daftar = [s for s in segmen if s["kategori"] == kat]
        if not daftar:
            st.caption("Tidak ada kandidat.")
        for s in daftar:
            with st.container(border=True):
                st.markdown(f"**{s['nama']}** · {s['mulai']:.1f}–{s['selesai']:.1f} dtk · _{s.get('peran', '')}_")
                st.write(f"“{s.get('teks', '')}”")
                st.caption(f"Skor {s.get('skor', '-')}/10 — {s.get('alasan', '')}")
                # Preview disembunyikan; video hanya dimuat kalau tombol ini dinyalakan
                if st.toggle("▶ Preview", key=f"pv_{s['id']}"):
                    st.video(str(ss.video), start_time=int(s["mulai"]), end_time=int(s["selesai"]) + 1)
                with st.expander("Atur waktu manual"):
                    s["mulai"] = st.number_input("Mulai (dtk)", value=float(s["mulai"]), step=0.1,
                                                 min_value=0.0, key=f"m_{s['id']}")
                    s["selesai"] = st.number_input("Selesai (dtk)", value=float(s["selesai"]), step=0.1,
                                                   min_value=0.0, key=f"s_{s['id']}")

st.markdown("#### Pilih urutan")
st.caption("Urutan klik = urutan di video akhir. Boleh pilih lebih dari satu per kategori, atau kosongkan.")
pilihan = []
pk = st.columns(3)
for kat, kol in zip(KATEGORI, pk):
    opsi = {s["nama"]: s for s in segmen if s["kategori"] == kat}
    with kol:
        dipilih = st.multiselect(LABEL_KATEGORI[kat], list(opsi), default=list(opsi)[:1], key=f"pilih_{kat}")
    pilihan += [opsi[n] for n in dipilih]

if pilihan:
    st.info("Urutan akhir: " + "  →  ".join(s["nama"] for s in pilihan)
            + f"  (±{sum(s['selesai'] - s['mulai'] for s in pilihan):.1f} detik)")

# ---------- Langkah 4: Render ----------
st.subheader("4. Potong & gabungkan")
if st.button("🎬 Buat video", type="primary", disabled=not pilihan, use_container_width=True):
    salah = [s["nama"] for s in pilihan if s["selesai"] <= s["mulai"]]
    if salah:
        st.error("Waktu selesai harus lebih besar dari waktu mulai: " + ", ".join(salah))
        st.stop()
    output = ss.proyek / ("_".join(s["id"] for s in pilihan) + ".mp4")
    try:
        with st.spinner("FFmpeg sedang memotong & menggabungkan…"):
            potong_dan_gabung(ss.video, pilihan, output)
        ss.output = output
    except Exception as e:
        st.error(f"Gagal membuat video: {e}")

if ss.get("output") and Path(ss.output).exists():
    st.success(f"Video jadi: {Path(ss.output).name}")
    video_kecil(ss.output)
    st.download_button("⬇️ Unduh MP4", data=Path(ss.output).read_bytes(), file_name=Path(ss.output).name,
                       mime="video/mp4", use_container_width=True)
