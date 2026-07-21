-- ============================================================
-- SISKO DB - Skema Database (versi SQLite)
--
-- CATATAN: app.py sekarang otomatis membuat tabel-tabel ini
-- sendiri (lewat init_db()) begitu dijalankan pertama kali,
-- jadi file ini TIDAK WAJIB dijalankan manual. Fungsinya lebih
-- sebagai dokumentasi struktur database buat laporan PPL/KKN,
-- atau kalau suatu saat mau bikin ulang sisko.db secara manual
-- lewat: sqlite3 sisko.db < database.sql
-- ============================================================

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,   -- menyimpan HASH password, bukan teks polos
    role TEXT DEFAULT 'admin',
    nisn TEXT,
    nama_lengkap TEXT,
    failed_attempts INTEGER DEFAULT 0,
    locked_until TEXT
);

CREATE TABLE IF NOT EXISTS data_siswa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nama TEXT NOT NULL,
    nisn TEXT UNIQUE NOT NULL,
    jk TEXT DEFAULT 'L',
    tgl_lahir TEXT,
    nama_ayah TEXT,
    nama_ibu TEXT,
    no_hp TEXT,
    kelas TEXT,
    jurusan TEXT,
    alamat TEXT,
    kode_pos TEXT,
    foto_url TEXT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS data_guru (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nip TEXT UNIQUE NOT NULL,
    nama TEXT NOT NULL,
    mapel TEXT,
    kelas_ajar TEXT,
    jurusan_ajar TEXT
);

CREATE TABLE IF NOT EXISTS config (
    "key" TEXT PRIMARY KEY,
    value TEXT
);

-- ============================================================
-- AKUN ADMIN AWAL
-- Kolom password menyimpan HASH, bukan teks polos. Generate
-- hash-nya dulu dengan generate_hash.py, baru tempel di sini.
-- ============================================================
-- INSERT INTO users (username, password, role, nama_lengkap)
-- VALUES ('admin', '<TEMPEL_HASH_DI_SINI>', 'admin', 'Administrator Sistem');
