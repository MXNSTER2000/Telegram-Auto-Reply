# Telegram Auto Reply (`v1.0.0`)

Aplikasi auto-reply desktop untuk **Akun Personal Telegram (userbot)** dan **Bot Telegram (`@BotFather`)** berbasis Python (`kurigram` / Pyrogram) dengan antarmuka GUI modern `CustomTkinter` (Dark/Light/System), dukungan balasan **Premade** (kata kunci/regex), **AI (LLM)** berantai (_fallback chain_), atau **keduanya**.

## Fitur Utama

- **Personal & Bot Sekaligus (Multi-Akun)**: Tambahkan dan jalankan beberapa akun Telegram personal maupun **Bot Telegram (`@BotFather`)** secara bersamaan (_concurrent_) memakai **1 AI pool** yang sama. Tiap akun/bot bisa memiliki **Role / Pre-Prompt**, **Info Usaha**, **Skills**, dan **Mode Balasan** khusus serta riwayat chat terisolasi per sesi.
- **Mode Fleksibel**: Pilih **Balasan Premade**, **Balasan AI (LLM)**, atau centang **keduanya** (premade dicoba lebih dulu, pesan lain dijawab AI).
- **Aturan Lengkap**: Mendukung tipe `keyword`, `exact`, `contains`, `startswith`, `regex`, `any`, dan `ai` — dapat ditambah, dihapus, diubah namanya, serta diatur urutannya langsung dari GUI.
- **Selector Sumber AI & Fallback Chain**: Mendukung API OpenAI-compatible (Groq, Google Gemini, OpenRouter, Cerebras, OpenAI, DeepSeek, Mistral, Kustom), server lokal (Ollama dengan default `qwen2.5:3b`, LM Studio), serta CLI (`Claude Code`, `Codex`, `Gemini`, `GitHub Copilot`, `OpenCode`).
- **Editor Pre-Prompt & Konteks Usaha**: Template pre-prompt siap pakai, info usaha/FAQ, parameter (`temperature`, `max_tokens`, `history_messages`), serta tombol uji langsung.
- **Prompt Skills (`skills/*.md`)**: Modul pengetahuan topik berbasis Markdown yang hanya disuntikkan ke AI saat kata kunci pemicunya relevan (hemat token), dan bisa diatur untuk **Semua Akun** atau **Akun Tertentu**.
- **Persistent Memory & Riwayat Chat (`chats.db`)**: Menyimpan riwayat percakapan & catatan per kontak (dipisah per akun) di SQLite lokal agar AI tetap ingat setelah restart, lengkap dengan halaman **Riwayat Chat** untuk melihat siapa saja yang chat saat Anda pergi.
- **Kontrol Anti-Spam & Log Terstruktur**: _Cooldown_ per chat, jeda acak sebelum mengirim, filter grup/bot/pesan servis, _blacklist_ ID user, serta log berwarna (`[MASUK]`, `[ATURAN]`, `[AI TRY/OK/FAIL/FALLBACK]`, `[KELUAR]`, `[TERKIRIM]`, `[LEWATI]`, `[GAGAL]`).

## Cara Menggunakan

### Opsi 1 — Versi `.exe` Siap Pakai (Windows, Tanpa Install Python)

1. Unduh file **`TelegramAutoReply-v1.0.0-windows-x64.zip`** dari halaman **Releases** repository ini.
2. Ekstrak seluruh isi file `.zip` ke dalam satu folder baru *(paket rilis bersifat blank slate / bersih tanpa kredensial atau data bawaan)*.
3. Klik ganda **`TelegramAutoReply.exe`** untuk membuka aplikasi.
4. Klik **Kelola Akun...** -> **+ Tambah Akun...**, lalu pilih:
   - **Akun Personal (OTP)** — masukkan `API_ID` & `API_HASH` dari [my.telegram.org](https://my.telegram.org) serta nomor HP (`+62...`).
   - **Bot Telegram (Token)** — masukkan `API_ID`, `API_HASH`, dan **Bot Token** dari `@BotFather` *(tanpa perlu OTP/nomor HP)*.

> **Catatan:** Jangan hapus folder `_internal/` di sebelah `TelegramAutoReply.exe`. Untuk menjalankan lebih dari satu akun/bot secara bersamaan, cukup klik **+ Tambah Akun...** lagi. Khusus bot di dalam grup, perhatikan pengaturan *Privacy Mode* di `@BotFather`.

### Opsi 2 — Menjalankan dari Source Code (Python 3.10+)

1. Buat virtual environment dan instal dependensi:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. Salin `.env.example` menjadi `.env` *(opsional — dapat dibuat otomatis saat login)*.
3. Login untuk membuat file sesi (`sessions/*.session` & `accounts.json`):
   - Jalankan `login.bat`, **atau** buka `Auto Reply.bat` lalu klik **Kelola Akun...** -> **+ Tambah Akun...**.
4. Jalankan aplikasi lewat **`Auto Reply.bat`** (GUI) atau **`start.bat`** (mode terminal).

## Konfigurasi AI (Opsional)

1. Buka tab **Kelola AI & Pre-Prompt** (atau gunakan dropdown **Sumber AI Utama (#1)** di tab **Dasbor & Log**).
2. Pada panel **Sumber AI & Urutan Fallback**, pilih provider aktif dengan **Jadikan Utama (#1)** atau **Pakai Ini Saja**, lalu klik **Ubah...** untuk mengisi **API Key**.
3. Pada panel **Pre-Prompt, Info Usaha & Parameter**, atur gaya balasan, info usaha/FAQ, dan **Skills (.md)**, lalu uji langsung di kotak **Uji Live Pre-Prompt & Rantai AI** (tekan `Ctrl+S` untuk menyimpan tab aktif).

## Halaman di GUI

- **Dasbor & Log** — kontrol cepat **Mulai/Berhenti**, *switch* Premade/AI, dropdown AI utama, filter log (`Semua`, `Chat`, `AI`, `Error`), dan monitor log berwarna.
- **Riwayat Chat** — rekap daftar pengirim per akun, isi pesan masuk & balasan secara utuh, status *Perlu Dicek*, serta editor catatan memori kontak untuk AI.
- **Aturan Balasan** — daftar aturan premade/AI, editor lengkap, dan **Uji Aturan Cepat**.
- **Kelola AI & Pre-Prompt** — pengelola sumber AI berurutan, editor pre-prompt/konteks, editor **Skills (.md)** beserta filter akun, dan uji live inline.
- **Pengaturan Bot** — mode balasan global, cooldown/delay, filter grup/bot/servis, dan blacklist ID user.
- **Tema & Akun (Sidebar)** — tombol **Kelola Akun...** dan pilihan **Tema** (`System`, `Dark`, `Light`).

## Struktur File

- `Auto Reply.bat` — Menjalankan GUI utama (`gui.py`).
- `start.bat` — Menjalankan bot langsung di mode terminal (`autoreply.py`).
- `login.bat` — Setup kredensial & login akun/bot Telegram lewat terminal (`login.py`).
- `gui.py` & `dialogs.py` — Antarmuka GUI utama, manajemen aturan, selector sumber AI, pre-prompt, skills editor, dan log viewer.
- `login_gui.py` — Antarmuka login Telegram berbasis GUI (Akun Personal OTP/2FA & Bot Token).
- `autoreply.py` — Mesin penerima pesan & pengirim balasan otomatis (_hot-reload_ `config.json`) untuk satu atau banyak akun/bot aktif sekaligus.
- `accounts.py` — Pengelola daftar akun & bot (`accounts.json`), migrasi otomatis sesi lama, serta folder sesi (`sessions/`).
- `memory.py` — Penyimpanan riwayat chat dan catatan memori kontak per akun di SQLite (`chats.db`).
- `skills.py` & `skills/` — Parser dan pencocokan modul _Prompt Skills_ berbasis Markdown (`.md`), termasuk filter per akun.
- `engine.py` — Orkestrasi panggilan AI (API, lokal, CLI) beserta _fallback chain_.
- `envutil.py` — Konstanta versi (`APP_VERSION`), deteksi path runtime/frozen (`app_base`), dan utilitas pembaca/penulis `.env`.
- `config.example.json` & `.env.example` — Template konfigurasi bersih (disalin otomatis ke `config.json` saat pertama dijalankan).
- `build_exe.ps1` — Skrip build PyInstaller (`--onedir`) untuk menghasilkan paket `.exe` *blank slate* siap upload ke GitHub Releases.

## Build `.exe` untuk GitHub Releases

Untuk membangun ulang paket `.exe` Windows yang bersih (*blank slate*, tanpa `.env`, `config.json`, `accounts.json`, sesi, maupun `chats.db` lokal):

```powershell
.\build_exe.ps1
```

Versi otomatis mengikuti `APP_VERSION` di `envutil.py` (atau tentukan manual dengan `-Version 1.0.0`). Hasilnya tersimpan di `dist\TelegramAutoReply-v1.0.0-windows-x64.zip`.

## Lisensi

Proyek ini dilisensikan di bawah [MIT License](LICENSE).
