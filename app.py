from flask import Flask, render_template, request, jsonify, send_file, make_response, session
import sqlite3
import os
from functools import wraps
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from xhtml2pdf import pisa
from io import BytesIO
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from datetime import datetime, timedelta

app = Flask(__name__)

# ---- SECRET KEY (WAJIB diganti / diisi lewat environment variable saat deploy) ----
# Saat development lokal, kalau SECRET_KEY belum di-set, dipakai nilai default di bawah.
# Saat deploy ke PythonAnywhere, WAJIB set SECRET_KEY di tab Web > Environment variables
# supaya session login tidak bisa dipalsukan orang lain.
app.secret_key = os.environ.get('SECRET_KEY', 'ganti-nilai-ini-sebelum-deploy-ke-produksi')

# ---- KONEKSI DATABASE (SQLite - file tunggal, cocok buat PythonAnywhere free plan) ----
# Lokasi file .db bisa diatur lewat environment variable DB_PATH kalau perlu,
# defaultnya nempel di folder yang sama dengan app.py supaya jalan tanpa setup apa pun.
DB_PATH = os.environ.get('DB_PATH', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sisko.db'))

def dict_factory(cursor, row):
    # Bikin baris hasil query jadi dict biasa (bisa diubah isinya),
    # supaya kode lain yang sudah ada (s['tgl_lahir'] = ...) tetap jalan tanpa diubah.
    columns = [col[0] for col in cursor.description]
    return {key: value for key, value in zip(columns, row)}

def get_db_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = dict_factory
    return connection

def init_db():
    # Membuat tabel kalau belum ada. Aman dipanggil berkali-kali (IF NOT EXISTS).
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT DEFAULT 'admin',
            nisn TEXT,
            nama_lengkap TEXT,
            failed_attempts INTEGER DEFAULT 0,
            locked_until TEXT
        )
    """)
    cursor.execute("""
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
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS data_guru (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nip TEXT UNIQUE NOT NULL,
            nama TEXT NOT NULL,
            mapel TEXT,
            kelas_ajar TEXT,
            jurusan_ajar TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS config (
            "key" TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    conn.close()

init_db()

# ---- HELPER: format tanggal dengan aman ----
# SQLite nyimpen tanggal sebagai teks biasa, jadi kadang nilainya sudah
# berupa teks 'YYYY-MM-DD' (bukan objek date/datetime kayak di MySQL).
# Fungsi ini menangani dua-duanya biar nggak error pas format tampilan.
def format_tgl(value, in_fmt, out_fmt):
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = datetime.strptime(value, in_fmt)
        except ValueError:
            return value
    return value.strftime(out_fmt)

# ---- DECORATOR: WAJIB LOGIN ----
# Ditempel di setiap endpoint /api/... yang seharusnya cuma boleh diakses
# setelah login. Kalau belum ada session login, request ditolak dengan 401
# sebelum sempat menyentuh database sama sekali.
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('username'):
            return jsonify({"success": False, "message": "Sesi Anda habis atau belum login. Silakan login kembali."}), 401
        return f(*args, **kwargs)
    return decorated

@app.route('/')
def home():
    return render_template('index.html')

# ---- API LOGIN (dengan proteksi brute-force) ----
@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # Ambil data user berdasarkan username SAJA dulu (belum cek password)
        cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
        user = cursor.fetchone()

        if not user:
            conn.close()
            return jsonify({"success": False, "message": "Username atau password salah!"})

        # ---- CEK APAKAH AKUN SEDANG TERKUNCI ----
        if user['locked_until']:
            locked_until_dt = datetime.fromisoformat(user['locked_until'])
            sisa_waktu = locked_until_dt - datetime.now()
            if sisa_waktu.total_seconds() > 0:
                conn.close()
                return jsonify({
                    "success": False,
                    "message": "Akun Anda diblokir karena terlalu banyak percobaan gagal. Silahkan coba lagi besok."
                })
            else:
                # Waktu kunci sudah habis, reset otomatis
                cursor.execute(
                    "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE username = ?",
                    (username,)
                )
                conn.commit()

        # ---- CEK PASSWORD (dibandingkan dalam bentuk hash, bukan teks polos) ----
        if check_password_hash(user['password'], password):
            # Login berhasil, reset counter kegagalan
            cursor.execute(
                "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE username = ?",
                (username,)
            )
            conn.commit()
            conn.close()

            # Simpan status login di session (disimpan server-side, ditandai lewat cookie).
            # Endpoint /api/... lain akan mengecek session ini lewat @login_required.
            session.clear()
            session['username'] = user['username']
            session['role'] = user['role']

            return jsonify({
                "success": True,
                "role": user['role'],
                "nisn": user['nisn'],
                "nama": user['nama_lengkap'],
                "username": user['username']
            })
        else:
            # Password salah, tambah counter kegagalan
            percobaan_baru = user['failed_attempts'] + 1

            if percobaan_baru >= 3:
                # Kunci akun selama 1 hari (24 jam) dari sekarang
                waktu_buka = (datetime.now() + timedelta(days=1)).isoformat()
                cursor.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE username = ?",
                    (percobaan_baru, waktu_buka, username)
                )
                conn.commit()
                conn.close()
                return jsonify({
                    "success": False,
                    "message": "Akun Anda diblokir karena terlalu banyak percobaan gagal. Silahkan coba lagi besok."
                })
            else:
                cursor.execute(
                    "UPDATE users SET failed_attempts = ? WHERE username = ?",
                    (percobaan_baru, username)
                )
                conn.commit()
                conn.close()
                sisa_percobaan = 3 - percobaan_baru
                return jsonify({
                    "success": False,
                    "message": f"Username atau password salah! Sisa percobaan: {sisa_percobaan}"
                })

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API LOGOUT ----
@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({"success": True, "message": "Berhasil logout."})

# ---- API: AMBIL SEMUA DATA SISWA ----
@app.route('/api/siswa', methods=['GET'])
@login_required
def get_siswa():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM data_siswa ORDER BY nama ASC")
        siswa = cursor.fetchall()
        conn.close()

        for s in siswa:
            if s['tgl_lahir']:
                s['tgl_lahir'] = format_tgl(s['tgl_lahir'], '%Y-%m-%d', '%Y-%m-%d')
            if s['timestamp']:
                s['timestamp'] = format_tgl(s['timestamp'], '%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S')

        return jsonify({"success": True, "data": siswa})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: TAMBAH SISWA BARU ----
@app.route('/api/siswa', methods=['POST'])
@login_required
def add_siswa():
    data = request.get_json()

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM data_siswa WHERE nisn = ?", (data.get('nisn'),))
        if cursor.fetchone():
            conn.close()
            return jsonify({"success": False, "message": "NISN sudah terdaftar!"})

        cursor.execute("""
            INSERT INTO data_siswa
            (nama, nisn, jk, tgl_lahir, nama_ayah, nama_ibu, no_hp, kelas, jurusan, alamat, kode_pos)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data.get('nama'), data.get('nisn'), data.get('jk'),
            data.get('tglLahir') or None, data.get('namaAyah'), data.get('namaIbu'),
            data.get('noHp'), data.get('kelas'), data.get('jurusan'),
            data.get('alamat'), data.get('kodePos')
        ))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Siswa berhasil ditambahkan!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: EDIT DATA SISWA ----
@app.route('/api/siswa/<nisn>', methods=['PUT'])
@login_required
def update_siswa(nisn):
    data = request.get_json()

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            UPDATE data_siswa SET
                nama = ?, jk = ?, tgl_lahir = ?, nama_ayah = ?,
                nama_ibu = ?, no_hp = ?, kelas = ?, jurusan = ?,
                alamat = ?, kode_pos = ?
            WHERE nisn = ?
        """, (
            data.get('nama'), data.get('jk'), data.get('tglLahir') or None,
            data.get('namaAyah'), data.get('namaIbu'), data.get('noHp'),
            data.get('kelas'), data.get('jurusan'), data.get('alamat'),
            data.get('kodePos'), nisn
        ))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Siswa berhasil diperbarui!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: HAPUS DATA SISWA ----
@app.route('/api/siswa/<nisn>', methods=['DELETE'])
@login_required
def delete_siswa(nisn):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM data_siswa WHERE nisn = ?", (nisn,))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Siswa berhasil dihapus!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
# ---- API: UPLOAD FOTO SISWA ----
UPLOAD_FOLDER = os.path.join('static', 'uploads')

@app.route('/api/siswa/<nisn>/foto', methods=['POST'])
@login_required
def upload_foto(nisn):
    try:
        if 'foto' not in request.files:
            return jsonify({"success": False, "message": "Tidak ada file yang dikirim!"})

        file = request.files['foto']
        if file.filename == '':
            return jsonify({"success": False, "message": "Nama file kosong!"})

        # Pastikan folder uploads ada, kalau belum, buat otomatis
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)

        # Amankan nama file & buat nama unik berdasarkan NISN
        ext = file.filename.rsplit('.', 1)[-1].lower()
        filename = secure_filename(f"{nisn}.{ext}")
        filepath = os.path.join(UPLOAD_FOLDER, filename)
        file.save(filepath)

        # Simpan path relatif ke database (supaya bisa diakses lewat browser)
        foto_url = f"/static/uploads/{filename}"

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE data_siswa SET foto_url = ? WHERE nisn = ?", (foto_url, nisn))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Foto berhasil diupload!", "foto_url": foto_url})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: EXPORT PDF DATA SISWA ----
@app.route('/api/export/siswa/pdf', methods=['GET'])
@login_required
def export_siswa_pdf():
    try:
        kelas = request.args.get('kelas', 'all')
        jurusan = request.args.get('jurusan', 'all')

        conn = get_db_connection()
        cursor = conn.cursor()

        # Ambil konfigurasi kop & TTD dulu
        cursor.execute("SELECT * FROM config")
        config_rows = cursor.fetchall()
        config = {row['key']: row['value'] for row in config_rows}

        # Ambil data siswa sesuai filter
        query = "SELECT * FROM data_siswa WHERE 1=1"
        params = []

        if kelas != 'all':
            query += " AND kelas = ?"
            params.append(kelas)
        if jurusan != 'all':
            query += " AND jurusan = ?"
            params.append(jurusan)

        query += " ORDER BY nama ASC"
        cursor.execute(query, params)
        siswa = cursor.fetchall()
        conn.close()

        # Format tanggal lahir supaya rapi tampil di PDF
        for s in siswa:
            if s['tgl_lahir']:
                s['tgl_lahir'] = format_tgl(s['tgl_lahir'], '%Y-%m-%d', '%d-%m-%Y')

        # Bangun isi tabel HTML baris per baris
        rows_html = ""
        if not siswa:
            rows_html = '<tr><td colspan="9" style="text-align:center; padding:20px;">Data tidak tersedia</td></tr>'
        else:
            for i, s in enumerate(siswa, start=1):
                rows_html += f"""
                <tr>
                    <td>{i}</td>
                    <td>{s['nama']}</td>
                    <td>{s['nisn']}</td>
                    <td>{s['jk'] or '-'}</td>
                    <td>{s['tgl_lahir'] or '-'}</td>
                    <td>{s['kelas'] or '-'}</td>
                    <td>{s['jurusan'] or '-'}</td>
                    <td>{s['no_hp'] or '-'}</td>
                    <td>{s['alamat'] or '-'}</td>
                </tr>
                """

        subtitle = f"KELAS {kelas}" if kelas != 'all' else "SEMUA SISWA"

        kop1 = config.get('kop_instansi_1', 'PEMERINTAH PROVINSI')
        kop2 = config.get('kop_instansi_2', 'DINAS PENDIDIKAN')
        kop3 = config.get('kop_instansi_3', 'NAMA SEKOLAH')
        kop_alamat = config.get('kop_alamat', 'Alamat Sekolah')
        ttd_kota = config.get('ttd_kota', 'Kota')
        ttd_jabatan = config.get('ttd_jabatan', 'Kepala Sekolah')
        ttd_nama = config.get('ttd_nama', '..................')
        ttd_nip = config.get('ttd_nip', '..................')

        html_content = f"""
        <html>
        <head>
        <style>
            @page {{ size: A4 landscape; margin: 1.5cm; }}
            body {{ font-family: Helvetica, sans-serif; font-size: 10px; }}
            .kop {{ text-align: center; padding-bottom: 8px; margin-bottom: 15px; }}
            .kop h3 {{ margin: 2px 0; font-size: 14px; }}
            .kop p {{ margin: 2px 0 8px 0; font-size: 10px; font-style: italic; border-bottom: 2px solid #000; padding-bottom: 8px; }}
            h2 {{ text-align: center; margin-bottom: 2px; text-decoration: underline; }}
            h4 {{ text-align: center; margin-top: 0; font-weight: normal; color: #555; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 15px; }}
            th, td {{ border: 1px solid #333; padding: 5px; text-align: left; }}
            th {{ background-color: #2b2560; color: white; }}
            .ttd {{ margin-top: 30px; width: 100%; }}
            .ttd td {{ border: none; padding: 3px; }}
        </style>
        </head>
        <body>
            <div class="kop">
                <h3>{kop1}</h3>
                <h3>{kop2}</h3>
                <h2 style="font-size:18px; text-decoration:none;">{kop3}</h2>
                <p>{kop_alamat}</p>
            </div>

            <h2>LAPORAN DATA SISWA</h2>
            <h4>{subtitle}</h4>
            <table>
                <thead>
                    <tr>
                        <th>No</th><th>Nama</th><th>NISN</th><th>L/P</th><th>Tgl Lahir</th>
                        <th>Kelas</th><th>Jurusan</th><th>No HP</th><th>Alamat</th>
                    </tr>
                </thead>
                <tbody>
                    {rows_html}
                </tbody>
            </table>

            <table class="ttd">
                <tr>
                    <td width="70%"></td>
                    <td width="30%" style="text-align:center;">
                        <p>{ttd_kota}, {datetime.now().strftime('%d-%m-%Y')}</p>
                        <p><b>{ttd_jabatan}</b></p>
                        <br><br><br>
                        <p><b><u>{ttd_nama}</u></b></p>
                        <p>NIP. {ttd_nip}</p>
                    </td>
                </tr>
            </table>
        </body>
        </html>
        """

        pdf_buffer = BytesIO()
        pisa.CreatePDF(html_content, dest=pdf_buffer)
        pdf_buffer.seek(0)

        response = make_response(pdf_buffer.read())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = 'inline; filename=laporan_data_siswa.pdf'
        return response

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    
# ---- API: EXPORT EXCEL DATA SISWA ----
@app.route('/api/export/siswa/excel', methods=['GET'])
@login_required
def export_siswa_excel():
    try:
        kelas = request.args.get('kelas', 'all')
        jurusan = request.args.get('jurusan', 'all')

        conn = get_db_connection()
        cursor = conn.cursor()

        # Ambil konfigurasi kop & TTD
        cursor.execute("SELECT * FROM config")
        config_rows = cursor.fetchall()
        config = {row['key']: row['value'] for row in config_rows}

        query = "SELECT * FROM data_siswa WHERE 1=1"
        params = []
        if kelas != 'all':
            query += " AND kelas = ?"
            params.append(kelas)
        if jurusan != 'all':
            query += " AND jurusan = ?"
            params.append(jurusan)
        query += " ORDER BY nama ASC"

        cursor.execute(query, params)
        siswa = cursor.fetchall()
        conn.close()

        wb = Workbook()
        ws = wb.active
        ws.title = "Data Siswa"

        headers = ["No", "Nama", "NISN", "L/P", "Tgl Lahir", "Nama Ayah", "Nama Ibu", "No HP", "Kelas", "Jurusan", "Alamat", "Kode Pos"]
        jumlah_kolom = len(headers)

        # ---- BAGIAN KOP SURAT ----
        ws.append([config.get('kop_instansi_1', '')])
        ws.append([config.get('kop_instansi_2', '')])
        ws.append([config.get('kop_instansi_3', '')])
        ws.append([config.get('kop_alamat', '')])
        ws.append([])  # baris kosong sebagai jarak

        for row_idx in range(1, 5):
            cell = ws.cell(row=row_idx, column=1)
            cell.font = Font(bold=(row_idx <= 3), size=(13 if row_idx == 3 else 11))
            ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=jumlah_kolom)
            cell.alignment = cell.alignment.copy(horizontal='center')

        # ---- JUDUL LAPORAN ----
        judul_row = ws.max_row + 1
        subtitle = f"KELAS {kelas}" if kelas != 'all' else "SEMUA SISWA"
        ws.append(["LAPORAN DATA SISWA"])
        ws.append([subtitle])
        ws.append([])

        for r in [judul_row, judul_row + 1]:
            cell = ws.cell(row=r, column=1)
            cell.font = Font(bold=(r == judul_row), size=12)
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=jumlah_kolom)
            cell.alignment = cell.alignment.copy(horizontal='center')

        # ---- HEADER TABEL ----
        header_row = ws.max_row + 1
        ws.append(headers)
        for cell in ws[header_row]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")

        # ---- ISI DATA ----
        for i, s in enumerate(siswa, start=1):
            tgl_lahir = format_tgl(s['tgl_lahir'], '%Y-%m-%d', '%d-%m-%Y') if s['tgl_lahir'] else ''
            ws.append([
                i, s['nama'], s['nisn'], s['jk'], tgl_lahir,
                s['nama_ayah'], s['nama_ibu'], s['no_hp'],
                s['kelas'], s['jurusan'], s['alamat'], s['kode_pos']
            ])

        # ---- BLOK TANDA TANGAN ----
        ws.append([])
        ws.append([])
        ttd_kota = config.get('ttd_kota', 'Kota')
        ttd_jabatan = config.get('ttd_jabatan', 'Kepala Sekolah')
        ttd_nama = config.get('ttd_nama', '..................')
        ttd_nip = config.get('ttd_nip', '..................')
        tanggal_hari_ini = datetime.now().strftime('%d-%m-%Y')

        baris_ttd = [
            f"{ttd_kota}, {tanggal_hari_ini}",
            ttd_jabatan,
            "", "", "",
            ttd_nama,
            f"NIP. {ttd_nip}"
        ]
        for teks in baris_ttd:
            r = ws.max_row + 1
            ws.cell(row=r, column=jumlah_kolom - 2, value=teks)

        # Auto-lebar kolom biar rapi
        for col_cells in ws.columns:
            max_length = 0
            col_letter = None
            for cell in col_cells:
                if cell.value and not isinstance(cell, type(ws.cell(row=1, column=1))) is False:
                    pass
                try:
                    col_letter = cell.column_letter
                    max_length = max(max_length, len(str(cell.value)) if cell.value else 0)
                except AttributeError:
                    continue
            if col_letter:
                ws.column_dimensions[col_letter].width = max_length + 3

        excel_buffer = BytesIO()
        wb.save(excel_buffer)
        excel_buffer.seek(0)

        response = make_response(excel_buffer.read())
        response.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        response.headers['Content-Disposition'] = 'attachment; filename=laporan_data_siswa.xlsx'
        return response

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: EXPORT PDF DATA GURU ----
@app.route('/api/export/guru/pdf', methods=['GET'])
@login_required
def export_guru_pdf():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # Ambil konfigurasi kop & TTD
        cursor.execute("SELECT * FROM config")
        config_rows = cursor.fetchall()
        config = {row['key']: row['value'] for row in config_rows}

        cursor.execute("SELECT * FROM data_guru ORDER BY nama ASC")
        guru = cursor.fetchall()
        conn.close()

        rows_html = ""
        if not guru:
            rows_html = '<tr><td colspan="6" style="text-align:center; padding:20px;">Data tidak tersedia</td></tr>'
        else:
            for i, g in enumerate(guru, start=1):
                rows_html += f"""
                <tr>
                    <td>{i}</td>
                    <td>{g['nip']}</td>
                    <td>{g['nama']}</td>
                    <td>{g['mapel'] or '-'}</td>
                    <td>{g['kelas_ajar'] or '-'}</td>
                    <td>{g['jurusan_ajar'] or '-'}</td>
                </tr>
                """

        kop1 = config.get('kop_instansi_1', 'PEMERINTAH PROVINSI')
        kop2 = config.get('kop_instansi_2', 'DINAS PENDIDIKAN')
        kop3 = config.get('kop_instansi_3', 'NAMA SEKOLAH')
        kop_alamat = config.get('kop_alamat', 'Alamat Sekolah')
        ttd_kota = config.get('ttd_kota', 'Kota')
        ttd_jabatan = config.get('ttd_jabatan', 'Kepala Sekolah')
        ttd_nama = config.get('ttd_nama', '..................')
        ttd_nip = config.get('ttd_nip', '..................')

        html_content = f"""
        <html>
        <head>
        <style>
            @page {{ size: A4 landscape; margin: 1.5cm; }}
            body {{ font-family: Helvetica, sans-serif; font-size: 11px; }}
            .kop {{ text-align: center; padding-bottom: 8px; margin-bottom: 15px; }}
            .kop h3 {{ margin: 2px 0; font-size: 14px; }}
            .kop p {{ margin: 2px 0 8px 0; font-size: 10px; font-style: italic; border-bottom: 2px solid #000; padding-bottom: 8px; }}
            h2 {{ text-align: center; margin-bottom: 2px; text-decoration: underline; }}
            h4 {{ text-align: center; margin-top: 0; font-weight: normal; color: #555; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 15px; }}
            th, td {{ border: 1px solid #333; padding: 6px; text-align: left; }}
            th {{ background-color: #2b2560; color: white; }}
            .ttd {{ margin-top: 30px; width: 100%; }}
            .ttd td {{ border: none; padding: 3px; }}
        </style>
        </head>
        <body>
            <div class="kop">
                <h3>{kop1}</h3>
                <h3>{kop2}</h3>
                <h2 style="font-size:18px; text-decoration:none;">{kop3}</h2>
                <p>{kop_alamat}</p>
            </div>

            <h2>LAPORAN DATA GURU</h2>
            <h4>DATA PENGAJAR AKTIF</h4>
            <table>
                <thead>
                    <tr><th>No</th><th>NIP</th><th>Nama Guru</th><th>Mata Pelajaran</th><th>Kelas Ajar</th><th>Jurusan Ajar</th></tr>
                </thead>
                <tbody>{rows_html}</tbody>
            </table>

            <table class="ttd">
                <tr>
                    <td width="70%"></td>
                    <td width="30%" style="text-align:center;">
                        <p>{ttd_kota}, {datetime.now().strftime('%d-%m-%Y')}</p>
                        <p><b>{ttd_jabatan}</b></p>
                        <br><br><br>
                        <p><b><u>{ttd_nama}</u></b></p>
                        <p>NIP. {ttd_nip}</p>
                    </td>
                </tr>
            </table>
        </body>
        </html>
        """

        pdf_buffer = BytesIO()
        pisa.CreatePDF(html_content, dest=pdf_buffer)
        pdf_buffer.seek(0)

        response = make_response(pdf_buffer.read())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = 'inline; filename=laporan_data_guru.pdf'
        return response

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: EXPORT EXCEL DATA GURU ----
@app.route('/api/export/guru/excel', methods=['GET'])
@login_required
def export_guru_excel():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM config")
        config_rows = cursor.fetchall()
        config = {row['key']: row['value'] for row in config_rows}

        cursor.execute("SELECT * FROM data_guru ORDER BY nama ASC")
        guru = cursor.fetchall()
        conn.close()

        wb = Workbook()
        ws = wb.active
        ws.title = "Data Guru"

        headers = ["No", "NIP", "Nama Guru", "Mata Pelajaran", "Kelas Ajar", "Jurusan Ajar"]
        jumlah_kolom = len(headers)

        # ---- BAGIAN KOP SURAT ----
        ws.append([config.get('kop_instansi_1', '')])
        ws.append([config.get('kop_instansi_2', '')])
        ws.append([config.get('kop_instansi_3', '')])
        ws.append([config.get('kop_alamat', '')])
        ws.append([])

        for row_idx in range(1, 5):
            cell = ws.cell(row=row_idx, column=1)
            cell.font = Font(bold=(row_idx <= 3), size=(13 if row_idx == 3 else 11))
            ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=jumlah_kolom)
            cell.alignment = cell.alignment.copy(horizontal='center')

        # ---- JUDUL LAPORAN ----
        judul_row = ws.max_row + 1
        ws.append(["LAPORAN DATA GURU"])
        ws.append(["DATA PENGAJAR AKTIF"])
        ws.append([])

        for r in [judul_row, judul_row + 1]:
            cell = ws.cell(row=r, column=1)
            cell.font = Font(bold=(r == judul_row), size=12)
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=jumlah_kolom)
            cell.alignment = cell.alignment.copy(horizontal='center')

        # ---- HEADER TABEL ----
        header_row = ws.max_row + 1
        ws.append(headers)
        for cell in ws[header_row]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")

        # ---- ISI DATA ----
        for i, g in enumerate(guru, start=1):
            ws.append([i, g['nip'], g['nama'], g['mapel'], g['kelas_ajar'], g['jurusan_ajar']])

        # ---- BLOK TANDA TANGAN ----
        ws.append([])
        ws.append([])
        ttd_kota = config.get('ttd_kota', 'Kota')
        ttd_jabatan = config.get('ttd_jabatan', 'Kepala Sekolah')
        ttd_nama = config.get('ttd_nama', '..................')
        ttd_nip = config.get('ttd_nip', '..................')
        tanggal_hari_ini = datetime.now().strftime('%d-%m-%Y')

        baris_ttd = [
            f"{ttd_kota}, {tanggal_hari_ini}",
            ttd_jabatan,
            "", "", "",
            ttd_nama,
            f"NIP. {ttd_nip}"
        ]
        for teks in baris_ttd:
            r = ws.max_row + 1
            ws.cell(row=r, column=jumlah_kolom - 2, value=teks)

        for col_cells in ws.columns:
            max_length = 0
            col_letter = None
            for cell in col_cells:
                try:
                    col_letter = cell.column_letter
                    max_length = max(max_length, len(str(cell.value)) if cell.value else 0)
                except AttributeError:
                    continue
            if col_letter:
                ws.column_dimensions[col_letter].width = max_length + 3

        excel_buffer = BytesIO()
        wb.save(excel_buffer)
        excel_buffer.seek(0)

        response = make_response(excel_buffer.read())
        response.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        response.headers['Content-Disposition'] = 'attachment; filename=laporan_data_guru.xlsx'
        return response

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: AMBIL DATA GURU (untuk preview) ----
@app.route('/api/guru', methods=['GET'])
@login_required
def get_guru():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM data_guru ORDER BY nama ASC")
        guru = cursor.fetchall()
        conn.close()
        return jsonify({"success": True, "data": guru})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: TAMBAH GURU BARU ----
@app.route('/api/guru', methods=['POST'])
@login_required
def add_guru():
    data = request.get_json()

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM data_guru WHERE nip = ?", (data.get('nip'),))
        if cursor.fetchone():
            conn.close()
            return jsonify({"success": False, "message": "NIP Guru sudah terdaftar!"})

        cursor.execute("""
            INSERT INTO data_guru (nip, nama, mapel, kelas_ajar, jurusan_ajar)
            VALUES (?, ?, ?, ?, ?)
        """, (
            data.get('nip'), data.get('nama'), data.get('mapel'),
            data.get('kelasAjar'), data.get('jurusanAjar')
        ))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Guru berhasil disimpan!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})


# ---- API: EDIT DATA GURU ----
@app.route('/api/guru/<nip>', methods=['PUT'])
@login_required
def update_guru(nip):
    data = request.get_json()

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            UPDATE data_guru SET nama = ?, mapel = ?, kelas_ajar = ?, jurusan_ajar = ?
            WHERE nip = ?
        """, (
            data.get('nama'), data.get('mapel'),
            data.get('kelasAjar'), data.get('jurusanAjar'), nip
        ))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Guru berhasil diperbarui!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})


# ---- API: HAPUS DATA GURU ----
@app.route('/api/guru/<nip>', methods=['DELETE'])
@login_required
def delete_guru(nip):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM data_guru WHERE nip = ?", (nip,))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Data Guru berhasil dihapus!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ---- API: AMBIL KONFIGURASI KOP & TTD ----
@app.route('/api/config', methods=['GET'])
@login_required
def get_config():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM config")
        rows = cursor.fetchall()
        conn.close()

        # Ubah dari format [{key: 'x', value: 'y'}, ...] jadi {x: 'y', ...} biar gampang dipakai
        config_map = {row['key']: row['value'] for row in rows}

        return jsonify({"success": True, "data": config_map})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})


# ---- API: SIMPAN KONFIGURASI KOP & TTD ----
@app.route('/api/config', methods=['POST'])
@login_required
def save_config():
    data = request.get_json()

    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        keys_to_save = [
            'kop_instansi_1', 'kop_instansi_2', 'kop_instansi_3', 'kop_alamat',
            'ttd_kota', 'ttd_jabatan', 'ttd_nama', 'ttd_nip'
        ]

        for key in keys_to_save:
            value = data.get(key, '')
            cursor.execute("""
                INSERT OR REPLACE INTO config (`key`, value) VALUES (?, ?)
            """, (key, value))

        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": "Konfigurasi berhasil diperbarui!"})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
                            
if __name__ == '__main__':
    # Default-nya debug mode MATI (aman untuk production/PythonAnywhere).
    # Kalau lagi development di laptop dan mau lihat error detail + auto-reload,
    # jalankan dengan: FLASK_DEBUG=True python app.py
    debug_mode = os.environ.get('FLASK_DEBUG', 'False') == 'True'
    app.run(debug=debug_mode, port=int(os.environ.get('PORT', 5000)))