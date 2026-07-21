"""
Skrip sekali-pakai buat generate hash password.

Kenapa perlu ini?
Sekarang app.py membandingkan password pakai check_password_hash(),
jadi kolom `password` di tabel `users` harus berisi HASH, bukan
teks polos seperti 'admin123'.

Cara pakai:
1. Jalankan file ini: python generate_hash.py
2. Ketik password yang mau dipakai (misal: admin123)
3. Copy hash yang muncul di layar
4. Tempel hash itu ke kolom `password` di tabel `users`
   - Kalau user 'admin' belum ada, jalankan:
     INSERT INTO users (username, password, role, nama_lengkap)
     VALUES ('admin', '<HASH_YANG_DI-COPY>', 'admin', 'Administrator Sistem');
   - Kalau user 'admin' sudah ada (password masih plaintext lama),
     jalankan:
     UPDATE users SET password = '<HASH_YANG_DI-COPY>' WHERE username = 'admin';
"""

from werkzeug.security import generate_password_hash

password = input("Ketik password yang mau di-hash: ")
print("\nHash-nya (copy baris di bawah ini):\n")
print(generate_password_hash(password))
