# Video Hook Cutter: Panduan (Windows ARM / Snapdragon X)

## Gambaran besar

Aplikasi web ini berjalan di laptop Anda dan dibuka lewat browser. Alurnya:

1. **Upload video**
2. **Transkrip**: Whisper (OpenAI) mengubah suara jadi teks, lengkap dengan timestamp per kata
3. **Analisis**: Claude menyusun kandidat Hook / Body / CTA sesuai framework (AIDA, PAS, BAB)
4. **Pilih kombinasi**, misalnya Hook 1 → Body 2 → CTA 1
5. **FFmpeg** memotong dan menggabungkan potongan, lalu Anda unduh hasilnya dalam MP4

Yang dibutuhkan: Python, FFmpeg, dan 2 API key (OpenAI untuk transkrip, Anthropic untuk Claude).

---

## Alur kerja instalasi (sekali saja)

### To-do
- [ ] 1. Pasang Python 3.12 (versi **x64**, lihat alasannya di bawah)
- [ ] 2. Pasang FFmpeg
- [ ] 3. Buat 2 API key
- [ ] 4. Jalankan `setup.bat`
- [ ] 5. Isi file `.env`
- [ ] 6. Jalankan `jalankan.bat`

### 1. Pasang Python 3.12 (x64)
Kalau perintah `py` sudah ada (Python Install Manager), buka **PowerShell** lalu jalankan:
```powershell
py install 3.12-64
```
`-64` artinya versi x64. Kalau perintah `py` belum ada, unduh Python 3.12 **"Windows installer (64-bit)"** dari https://www.python.org/downloads/windows/ dan centang "Add python.exe to PATH" saat instalasi.

> **Kenapa x64, bukan ARM64?** Streamlit memakai beberapa library yang belum tentu punya versi ARM64 untuk Windows, sehingga instalasinya bisa gagal. Versi x64 berjalan mulus di Snapdragon X lewat emulasi bawaan Windows. Untuk aplikasi seperti ini, selisih kecepatannya tidak terasa.

### 2. Pasang FFmpeg
Buka **PowerShell**, lalu ketik:
```powershell
winget install Gyan.FFmpeg
```
Setelah selesai, **tutup lalu buka lagi PowerShell**, kemudian cek:
```powershell
ffmpeg -version
```
Kalau keluar tulisan versi FFmpeg, berarti instalasinya berhasil.

### 3. Buat API key
- **OpenAI** (transkrip): https://platform.openai.com/api-keys → Create new secret key. Isi saldo kredit di menu Billing.
- **Anthropic** (Claude): https://console.anthropic.com → API Keys → Create Key. Isi juga saldo kreditnya.

Kedua layanan ditagih per pemakaian. Untuk video pendek biayanya biasanya kecil, tapi cek halaman harga masing-masing.

### 4. Jalankan setup
1. Ekstrak folder `video-hook-cutter` ke lokasi yang mudah, misalnya `C:\Proyek\video-hook-cutter`
2. Klik dua kali **`setup.bat`** dan tunggu sampai muncul "Selesai!"

### 5. Isi file `.env`
Buka file `.env` dengan Notepad, lalu ganti bagian `sk-...` dengan API key Anda. Simpan.
**Jangan bagikan file ini ke orang lain.**

### 6. Jalankan aplikasi
Klik dua kali **`jalankan.bat`**. Browser akan terbuka otomatis di `http://localhost:8501`.
Untuk berhenti, tutup jendela hitam (terminal).

---

## Membuka dari HP (Android & iPhone)

Ada dua cara:

| | A. Lewat Wi-Fi yang sama | B. Online (dari mana saja) |
|---|---|---|
| Syarat | HP dan laptop di Wi-Fi yang sama, laptop menyala | Dipasang di Hugging Face Spaces |
| Biaya server | Gratis | Paket CPU gratis (tidur kalau lama tidak dipakai) |
| Proses video | Di laptop (cepat) | Di server (lebih lambat) |

### A. Lewat Wi-Fi yang sama
1. Klik dua kali **`jalankan-hp.bat`**. Jendela akan menampilkan IP laptop, misalnya `192.168.1.7`.
2. Kalau muncul Windows Firewall, centang **Private networks**, lalu klik **Allow**.
3. Di HP, buka Chrome/Safari, lalu ketik `http://192.168.1.7:8501` (ganti dengan IP laptop Anda).
4. Supaya mirip aplikasi, buat shortcut di layar utama:
   - Android (Chrome): menu ⋮ → **Add to Home screen**
   - iPhone (Safari): tombol Share → **Add to Home Screen**

### B. Online: GitHub + Streamlit Community Cloud (gratis)
1. **GitHub:** buat repository baru bernama `video-hook-cutter`, lalu isi dengan semua file di folder ini, **kecuali** `.env` dan `.venv`.
2. Buka **share.streamlit.io** dan login dengan akun GitHub → **Create app** → pilih repo `video-hook-cutter`, branch `main`, file `app.py`.
3. Klik **Advanced settings**: pilih Python **3.12**, lalu tempel isi berikut ke kotak **Secrets** dengan kunci asli Anda:
   ```
   OPENAI_API_KEY = "sk-..."
   ANTHROPIC_API_KEY = "sk-ant-..."
   CLAUDE_MODEL = "claude-sonnet-5-5"
   APP_PASSWORD = "kata-sandi-untuk-pengguna"
   ```
4. Klik **Deploy**. Tunggu beberapa menit sampai Anda mendapat link `https://....streamlit.app`.
5. Bagikan link dan kata sandinya ke pengguna. FFmpeg otomatis terpasang lewat file `packages.txt`.

Catatan versi online: ukuran video maksimal 300 MB, aplikasi "tidur" kalau lama tidak dipakai, dan video hanya disimpan sementara.

## Cara pakai
1. Upload video
2. Klik tombol **⚙️** (kanan atas) untuk memilih framework (AIDA / PAS / BAB / bebas) dan mengisi catatan.
3. Klik **"Transkrip & susun Hook / Body / CTA"**
4. Tinjau tiap kandidat. Nyalakan **▶ Preview** untuk memutarnya, dan atur waktunya manual kalau kurang pas.
5. Pilih kombinasi. **Urutan Anda memilih menentukan urutan di video akhir.**
6. Klik **"Buat video"**, lalu unduh hasilnya

Semua file kerja dan hasil tersimpan di folder `kerja\`. Hasil analisis juga disimpan sebagai `hasil_analisis.json`.

---

## Detail & pemecahan masalah

| Masalah | Solusi |
|---|---|
| `py` tidak dikenali | Instal ulang Python dan centang "Add to PATH" |
| "FFmpeg belum terpasang" | Tutup lalu buka lagi terminal setelah `winget install`, atau restart laptop |
| PowerShell menolak menjalankan script | Gunakan file `.bat` (klik dua kali), bukan perintah di PowerShell |
| Error 401 / invalid API key | Periksa isi `.env`, tidak boleh ada spasi atau tanda kutip |
| Error "model not found" | Ganti `CLAUDE_MODEL` di `.env` atau di panel kiri dengan model yang tersedia di akun Anda |
| Video panjang gagal ditranskrip | Batas API ±25 MB audio (sekitar 60 menit dengan pengaturan aplikasi ini). Potong videonya dulu. |
| Potongan terasa terpotong kasar | Atur waktu manual di tiap kandidat. Ada jeda otomatis 0,15 detik di awal dan akhir. |

**Catatan teknis**
- Setiap potongan di-*render ulang* (H.264/AAC), jadi pemotongan presisi sampai ke level frame. Prosesnya sedikit lebih lama dibanding potong langsung, tapi hasilnya rapi.
- Batas kandidat dari Claude otomatis "ditempelkan" ke awal/akhir kata terdekat, jadi tidak ada kata yang terpotong di tengah.
- Ide pengembangan v2: gabung segmen dari beberapa video sekaligus, subtitle otomatis, format 9:16, simpan "resep" kombinasi favorit, lalu dipasang online.
