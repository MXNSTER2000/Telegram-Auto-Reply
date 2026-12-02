# Telegram Auto Reply

Aplikasi auto-reply untuk akun Telegram pribadi (userbot) berbasis Python (`kurigram` / Pyrogram) dengan antarmuka GUI modern `CustomTkinter` (Dark/Light/System) dan dukungan balasan **Premade** (kata kunci/regex), **AI (LLM)** berantai (_fallback chain_), atau **keduanya**.

## Fitur Utama

- **Mode Fleksibel**: Pilih **Balasan Premade**, **Balasan AI (LLM)**, atau centang **keduanya** (premade dicoba lebih dulu, pesan lain dijawab AI).
- **Aturan Lengkap**: Mendukung tipe `keyword`, `exact`, `contains`, `startswith`, `regex`, `any`, dan `ai` — dapat ditambah, dihapus, diubah namanya, serta diatur urutannya langsung dari GUI.
- **Selector Sumber AI & Fallback Chain**: Mendukung API OpenAI-compatible (Groq, OpenRouter, Gemini, DeepSeek, OpenAI, Cerebras, Mistral, Kustom), server lokal (Ollama, LM Studio), serta CLI (`claude`, `codex`, `gemini`, `copilot`, `opencode`).
- **Editor Pre-Prompt & Konteks Usaha**: Template pre-prompt siap pakai, info usaha/FAQ, parameter (`temperature`, `max_tokens`, `history_messages`), serta tombol uji langsung.
- **Kontrol Anti-Spam**: _Cooldown_ per chat, jeda acak sebelum mengirim, filter grup/bot/pesan servis, dan _blacklist_ ID user.
- **Multi-Akun Telegram**: Tambahkan dan jalankan beberapa akun Telegram sekaligus secara bersamaan (_concurrent_) dengan **1 AI pool** yang sama, namun tiap akun bisa memiliki **Role / Pre-Prompt**, **Info Usaha**, dan **Mode Balasan** khusus serta riwayat chat terisolasi per akun.
- **Persistent Memory & Riwayat Chat (`chats.db`)**: Menyimpan riwayat percakapan & catatan per kontak (dipisah per akun) di SQLite lokal agar AI tetap ingat setelah restart, lengkap dengan halaman **Riwayat Chat** untuk melihat siapa saja yang chat saat Anda pergi.
- **Prompt Skills (`skills/*.md`)**: Modul pengetahuan topik berbasis Markdown yang hanya disuntikkan ke AI saat kata kunci pemicunya relevan (hemat token).
- **Log Terstruktur**: Menampilkan alur `[MASUK]`, `[ATURAN]`, `[AI TRY/OK/FAIL/FALLBACK]`, `[KELUAR]`, `[TERKIRIM]`, `[LEWATI]`, dan `[GAGAL]` dengan pewarnaan & toggle _Auto-scroll_.

## Struktur File

- `Auto Reply.bat` — Menjalankan GUI utama (`gui.py`).
- `start.bat` — Menjalankan bot langsung di mode terminal (`autoreply.py`).
- `login.bat` — Setup kredensial & login Telegram lewat terminal (`login.py`).
- `gui.py` & `dialogs.py` — Antarmuka GUI utama, manajemen aturan, selector sumber AI, pre-prompt, dan log viewer.
- `login_gui.py` — Antarmuka login Telegram berbasis GUI (mendukung OTP & 2FA).
- `autoreply.py` — Mesin penerima pesan & pengirim balasan otomatis (_hot-reload_ `config.json`) untuk satu atau banyak akun aktif sekaligus.
- `accounts.py` — Pengelola daftar akun Telegram (`accounts.json`), migrasi otomatis sesi lama, serta folder sesi (`sessions/`).
- `memory.py` — Penyimpanan riwayat chat dan catatan memori kontak per akun di SQLite (`chats.db`).
- `skills.py` & `skills/` — Parser dan pencocokan modul _Prompt Skills_ berbasis Markdown (`.md`), termasuk filter per akun.
- `engine.py` — Orkestrasi panggilan AI (API, lokal, CLI) beserta _fallback chain_.
- `envutil.py` — Utilitas pembaca/penulis `.env` tanpa menimpa key lain.
- `config.example.json` & `.env.example` — Template konfigurasi (disalin otomatis ke `config.json` jika belum ada).
- `tests/` — Suite pengujian unit (`unittest`).

## Instalasi & Setup

> **Prasyarat:** Python **3.10+** (Windows).

1. Buat virtual environment dan instal dependensi:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. Salin `.env.example` menjadi `.env` (atau biarkan proses login yang membuatnya).
4. Login ke Telegram untuk membuat file sesi (`sessions/*.session` & `accounts.json`):
   - Jalankan `login.bat`, **atau** buka `Auto Reply.bat` lalu klik **Kelola Akun...** -> **+ Tambah Akun...**.
   - Masukkan `API_ID` dan `API_HASH` dari [my.telegram.org](https://my.telegram.org) serta nomor HP (`+62...`).
   - Untuk menambah akun Telegram lain, cukup klik **+ Tambah Akun...** lagi.

## Konfigurasi AI (Opsional)

1. Buka `Auto Reply.bat` lalu masuk ke tab **Kelola AI & Pre-Prompt** (atau gunakan dropdown **Sumber AI Utama (#1)** langsung di tab **Dasbor & Log**).
2. Pada panel kiri (**Sumber AI & Urutan Fallback**), klik **Jadikan Utama (#1)** atau **Pakai Ini Saja** untuk memilih AI aktif. Klik **Ubah...** untuk mengisi **API Key** (bisa disimpan ke `.env` lewat `Nama Env`, atau disimpan langsung dengan mengosongkan `Nama Env`).
3. Pada panel kanan (**Pre-Prompt, Info Usaha & Parameter**), atur gaya balasan, info usaha/FAQ, lalu uji langsung di kotak **Uji Live Pre-Prompt & Rantai AI** (tekan `Ctrl+S` untuk menyimpan tab aktif).

## Menjalankan Aplikasi

- **Mode GUI**: Klik ganda `Auto Reply.bat` lalu tekan **Mulai**. Navigasi sidebar terdiri dari 5 halaman:
  1. **Dasbor & Log** — kontrol cepat mode (_switch_ Premade/AI) & AI utama, filter log (`Semua`, `Chat`, `AI`, `Error`), dan monitor log berwarna.
  2. **Riwayat Chat** — rekap daftar pengirim, isi pesan masuk & balasan bot secara utuh, status _Perlu Dicek_, serta editor catatan memori kontak untuk AI.
  3. **Aturan Balasan** — daftar aturan, editor lengkap, dan **Uji Aturan Cepat**.
  4. **Kelola AI & Pre-Prompt** — pengelola sumber AI berurutan, editor pre-prompt/konteks, dan uji live inline.
  5. **Pengaturan Bot** — mode balasan, cooldown/delay, filter grup/bot/servis, dan blacklist ID user.
  - Pilihan **Tema** (`System`, `Dark`, `Light`) tersedia di bagian bawah sidebar.
- **Mode Terminal**: Jalankan `start.bat`.

## Menjalankan Pengujian

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Lisensi

Proyek ini dilisensikan di bawah [MIT License](LICENSE).
