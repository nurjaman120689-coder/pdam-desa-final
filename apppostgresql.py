from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file
import urllib.parse # <--- Tambahkan ini di baris import
import psycopg2
import psycopg2.extras
import datetime
import pandas as pd
import io
from functools import wraps

app = Flask(__name__)
app.secret_key = 'kunci_rahasia_pdam'

# --- KONFIGURASI DATABASE ---
DB_HOST = "localhost"
DB_NAME = "db_pdam"
DB_USER = "postgres"
DB_PASS = "Zimam212" # <--- PASTIKAN PASSWORD BENAR

def get_db_connection():
    conn = psycopg2.connect(host=DB_HOST, database=DB_NAME, user=DB_USER, password=DB_PASS)
    return conn

def get_config():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    cur.execute('SELECT * FROM konfigurasi WHERE id = 1')
    conf = cur.fetchone()
    cur.close()
    conn.close()
    return conf

# --- KEAMANAN ---
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('AKSES DITOLAK!')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function

# --- AUTH ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        cur.execute("SELECT * FROM users WHERE username=%s AND password=%s", (username, password))
        user = cur.fetchone()
        conn.close()
        if user:
            session['user'] = username
            session['role'] = user['role']
            return redirect(url_for('index'))
        else:
            flash('Login Gagal!')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# --- DASHBOARD ---
@app.route('/')
@login_required
def index():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis = 'MASUK'")
    masuk = cur.fetchone()[0] or 0
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis = 'KELUAR'")
    keluar = cur.fetchone()[0] or 0
    saldo = masuk - keluar
    
    cur.execute("SELECT COUNT(*) FROM tagihan WHERE status = 'BELUM BAYAR'")
    hutang = cur.fetchone()[0] or 0
    
    cur.execute("SELECT COUNT(*) FROM pinjaman WHERE status = 'PENDING'")
    validasi_pending = cur.fetchone()[0] or 0
    
    cur.execute("SELECT SUM(jumlah - terbayar) FROM pinjaman WHERE status = 'DISETUJUI'")
    total_piutang = cur.fetchone()[0] or 0
    
    cur.execute('''SELECT t.*, p.nama, p.no_hp FROM tagihan t 
                   JOIN pelanggan p ON t.pelanggan_id = p.id 
                   ORDER BY t.id DESC LIMIT 10''')
    riwayat = cur.fetchall()

    cur.close()
    conn.close()
    return render_template('dashboard.html', saldo=saldo, hutang=hutang, validasi_pending=validasi_pending, riwayat=riwayat, total_piutang=total_piutang)

# --- FITUR BARU: CETAK STRUK THERMAL ---
@app.route('/cetak_struk/<int:id>')
@login_required
def cetak_struk(id):
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    # Ambil detail tagihan lengkap
    cur.execute('''
        SELECT t.*, p.nama, p.alamat 
        FROM tagihan t 
        JOIN pelanggan p ON t.pelanggan_id = p.id 
        WHERE t.id = %s
    ''', (id,))
    data = cur.fetchone()
    
    conn.close()
    
    if data:
        return render_template('struk_thermal.html', t=data)
    else:
        flash('Data tidak ditemukan')
        return redirect(url_for('index'))

# --- CATAT METER ---
# --- UPDATE ROUTE: CATAT METER (FIX FILTER) ---
@app.route('/catat', methods=['GET', 'POST'])
@login_required
def catat():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    conf = get_config()
    
    # --- 1. PROSES SIMPAN DATA (POST) ---
    if request.method == 'POST':
        pelanggan_id = request.form['pelanggan_id']
        meter_akhir = int(request.form['meter_akhir'])
        pakai_iuran = request.form.get('pakai_iuran')
        langsung_lunas = request.form.get('langsung_lunas')
        
        cur.execute('SELECT meter_akhir FROM tagihan WHERE pelanggan_id = %s ORDER BY id DESC LIMIT 1', (pelanggan_id,))
        last = cur.fetchone()
        meter_awal = last['meter_akhir'] if last else 0
        pemakaian = max(0, meter_akhir - meter_awal)
        
        biaya_air = pemakaian * conf['tarif_per_kubik']
        cur.execute('SELECT jenis_member FROM pelanggan WHERE id = %s', (pelanggan_id,))
        member = cur.fetchone()
        
        diskon_rp = conf['diskon_gold'] if member['jenis_member'] == 'GOLD' else 0
        biaya_abonemen = conf['iuran_bulanan'] if pakai_iuran else 0
        
        total_bayar = max(0, (biaya_air - diskon_rp)) + biaya_abonemen
        status_bayar = 'LUNAS' if langsung_lunas else 'BELUM BAYAR'
        
        import datetime
        dt = datetime.datetime.now()
        
        cur.execute('''INSERT INTO tagihan (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) 
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id''', 
                       (pelanggan_id, dt.strftime("%B"), dt.year, meter_awal, meter_akhir, pemakaian, int(total_bayar), status_bayar, dt))
        nid = cur.fetchone()[0]
        
        if langsung_lunas:
            cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) VALUES ('MASUK', %s, %s)", (f"Bayar ID:{nid}", int(total_bayar)))

        conn.commit()
        flash(f'Tersimpan! Total: Rp {int(total_bayar):,}')
        return redirect(url_for('catat'))

    # --- 2. PROSES FILTER DATA (GET) ---
    # Ambil parameter dari URL
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    status_filter = request.args.get('status')
    
    query = '''SELECT t.*, p.nama, p.no_hp, p.jenis_member 
               FROM tagihan t 
               JOIN pelanggan p ON t.pelanggan_id=p.id'''
    
    params = []
    conditions = []
    
    # Logic 1: Filter Tanggal (Hanya jika diisi dua-duanya)
    if start_date and end_date:
        conditions.append("t.tanggal BETWEEN %s AND %s")
        params.append(start_date)
        params.append(end_date)
    
    # Logic 2: Filter Status (Jika bukan 'Semua' dan tidak kosong)
    if status_filter and status_filter != 'Semua':
        conditions.append("t.status = %s")
        params.append(status_filter)
        
    # Gabungkan Kondisi
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
        
    query += " ORDER BY t.id DESC LIMIT 100"
    
    cur.execute(query, tuple(params))
    hist = cur.fetchall()
    
    # Data untuk dropdown input
    cur.execute('SELECT * FROM pelanggan ORDER BY nama ASC')
    pel = cur.fetchall()
    conn.close()
    
    # Kembalikan filter ke HTML agar dropdown tidak reset
    return render_template('catat.html', pelanggan=pel, history=hist, 
                           f_start=start_date, f_end=end_date, f_status=status_filter)
# --- UPDATE STATUS ---
@app.route('/update_status_tagihan', methods=['POST'])
@login_required
def update_status_tagihan():
    conn = get_db_connection()
    cur = conn.cursor()
    tagihan_id = request.form['id']
    status_baru = request.form['status']
    cur.execute("UPDATE tagihan SET status = %s WHERE id = %s", (status_baru, tagihan_id))
    if status_baru == 'LUNAS':
        cur.execute("SELECT total_tagihan FROM tagihan WHERE id=%s", (tagihan_id,))
        total = cur.fetchone()[0]
        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) SELECT 'MASUK', %s, %s", (f"Pelunasan ID:{tagihan_id}", total))
    conn.commit()
    conn.close()
    return redirect(url_for('index'))

# --- EDIT TAGIHAN ---
@app.route('/edit_tagihan', methods=['POST'])
@login_required
def edit_tagihan():
    conn = get_db_connection()
    cur = conn.cursor()
    conf = get_config()
    tagihan_id = request.form['id']
    meter_awal = int(request.form['meter_awal'])
    meter_akhir = int(request.form['meter_akhir'])
    pemakaian = max(0, meter_akhir - meter_awal)
    biaya_air = pemakaian * conf['tarif_per_kubik']
    cur.execute("SELECT p.jenis_member FROM tagihan t JOIN pelanggan p ON t.pelanggan_id = p.id WHERE t.id = %s", (tagihan_id,))
    member = cur.fetchone()
    diskon_rp = conf['diskon_gold'] if member and member[0] == 'GOLD' else 0
    total_bayar = max(0, (biaya_air - diskon_rp)) + conf['iuran_bulanan']
    cur.execute('''UPDATE tagihan SET meter_awal=%s, meter_akhir=%s, pemakaian=%s, total_tagihan=%s WHERE id=%s''', 
                (meter_awal, meter_akhir, pemakaian, int(total_bayar), tagihan_id))
    conn.commit()
    conn.close()
    return redirect(url_for('catat'))

# --- PINJAMAN ---
@app.route('/pinjaman', methods=['GET', 'POST'])
@login_required
def pinjaman():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    if request.method == 'POST':
        cur.execute("INSERT INTO pinjaman (pelanggan_id, jumlah, alasan, terbayar) VALUES (%s, %s, %s, 0)", 
                    (request.form['pelanggan_id'], request.form['jumlah'], request.form['alasan']))
        conn.commit()
        return redirect(url_for('pinjaman'))
    cur.execute('SELECT * FROM pelanggan ORDER BY nama ASC')
    pel = cur.fetchall()
    cur.execute('''SELECT pin.*, p.nama FROM pinjaman pin JOIN pelanggan p ON pin.pelanggan_id = p.id ORDER BY pin.id DESC''')
    hist = cur.fetchall()
    conn.close()
    return render_template('pinjaman.html', pelanggan=pel, history=hist)

@app.route('/bayar_cicilan', methods=['POST'])
@login_required
@admin_required  # <--- TAMBAHKAN INI (Wajib Admin)
def bayar_cicilan():
    conn = get_db_connection()
    cur = conn.cursor()
    
    pinjaman_id = request.form['id']
    bayar = int(request.form['nominal'])
    
    # ... (sisa kode logika bayar cicilan tetap sama) ...
    # Copy saja logika yang sudah ada di file Anda
    
    cur.execute("SELECT jumlah, terbayar FROM pinjaman WHERE id = %s", (pinjaman_id,))
    data = cur.fetchone()
    if data:
        total_utang = data[0]
        sudah_bayar = data[1] or 0
        baru_terbayar = sudah_bayar + bayar
        if baru_terbayar > total_utang:
            flash('Gagal! Pembayaran berlebih.')
        else:
            status_baru = 'LUNAS' if baru_terbayar >= total_utang else 'DISETUJUI'
            cur.execute("UPDATE pinjaman SET terbayar = %s, status = %s WHERE id = %s", (baru_terbayar, status_baru, pinjaman_id))
            cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) VALUES ('MASUK', %s, %s)", (f"Angsuran Pinjaman ID:{pinjaman_id}", bayar))
            conn.commit()
            flash('Pembayaran diterima')
    conn.close()
    return redirect(url_for('pinjaman'))

# --- PERBAIKAN ROUTE HAPUS PINJAMAN ---
# --- PERBAIKAN ROUTE HAPUS PINJAMAN (FIX ERROR) ---
@app.route('/hapus_pinjaman/<int:id>')
@login_required
def hapus_pinjaman(id):
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Cek Role User
    role = session.get('role')
    
    # 1. Hapus dulu data di tabel approvals (Jejak Voting)
    # Ini WAJIB agar tidak error Foreign Key
    cur.execute("DELETE FROM approvals WHERE pinjaman_id = %s", (id,))
    
    # 2. Eksekusi Hapus Data Pinjaman
    if role == 'admin':
        # Admin BEBAS hapus data status apapun (termasuk yang LUNAS/DISETUJUI)
        cur.execute("DELETE FROM pinjaman WHERE id = %s", (id,))
        flash('Data Pinjaman (dan riwayat voting) berhasil dihapus.')
    else:
        # Petugas CUMA BOLEH hapus yang belum disetujui
        cur.execute("DELETE FROM pinjaman WHERE id = %s AND status IN ('PENDING', 'DITOLAK')", (id,))
        flash('Pengajuan dibatalkan/dihapus.')
    
    conn.commit()
    conn.close()
    return redirect(url_for('pinjaman'))
@app.route('/team', methods=['GET', 'POST'])
@login_required
def team():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    if request.method == 'POST':
        cur.execute('INSERT INTO petugas (nama, jabatan) VALUES (%s, %s)', (request.form['nama'], request.form['jabatan']))
        conn.commit()
        return redirect(url_for('team'))
    cur.execute('SELECT * FROM petugas')
    data = cur.fetchall()
    conn.close()
    return render_template('team.html', team=data)

@app.route('/edit_team', methods=['POST'])
@login_required
def edit_team():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE petugas SET nama=%s, jabatan=%s WHERE id=%s", (request.form['nama'], request.form['jabatan'], request.form['id']))
    conn.commit()
    conn.close()
    return redirect(url_for('team'))

@app.route('/hapus_team/<int:id>')
@login_required
def hapus_team(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('DELETE FROM petugas WHERE id=%s', (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('team'))

# --- VALIDASI & ADMIN ---
# --- UPDATE ROUTE: VALIDASI (TAMPILKAN PROGRES) ---
@app.route('/validasi')
@login_required
# Hapus @admin_required agar semua petugas bisa ikut validasi
def validasi():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    # 1. Ambil data pinjaman pending
    cur.execute('''SELECT pin.*, p.nama 
                   FROM pinjaman pin 
                   JOIN pelanggan p ON pin.pelanggan_id = p.id 
                   WHERE pin.status = 'PENDING' 
                   ORDER BY pin.id ASC''')
    raw_data = cur.fetchall()
    
    # 2. Hitung Total User (Juri)
    cur.execute("SELECT COUNT(*) FROM users")
    total_juri = cur.fetchone()[0]
    
    # 3. Olah data untuk menambah info progres approval
    pending_list = []
    for row in raw_data:
        # Hitung berapa yang sudah approve pinjaman ini
        cur.execute("SELECT COUNT(*) FROM approvals WHERE pinjaman_id = %s", (row['id'],))
        sudah_approve = cur.fetchone()[0]
        
        # Cek apakah user yang login SAAT INI sudah approve?
        cur.execute("SELECT 1 FROM approvals WHERE pinjaman_id = %s AND username = %s", (row['id'], session['user']))
        saya_sudah = cur.fetchone() is not None
        
        # Masukkan ke list baru dengan info tambahan
        item = dict(row)
        item['sudah_approve'] = sudah_approve
        item['total_juri'] = total_juri
        item['saya_sudah_vote'] = saya_sudah
        item['persen'] = int((sudah_approve / total_juri) * 100) if total_juri > 0 else 0
        
        pending_list.append(item)

    conn.close()
    return render_template('validasi.html', pending=pending_list)

# --- UPDATE ROUTE: AKSI VALIDASI (VOTING) ---
@app.route('/aksi_validasi/<int:id>/<action>')
@login_required
def aksi_validasi(id, action):
    conn = get_db_connection()
    cur = conn.cursor()
    
    if action == 'tolak':
        # Jika 1 orang menolak, langsung DITOLAK (Veto)
        cur.execute("UPDATE pinjaman SET status = 'DITOLAK' WHERE id = %s", (id,))
        # Bersihkan data approval karena sudah ditolak
        cur.execute("DELETE FROM approvals WHERE pinjaman_id = %s", (id,))
        flash('Pengajuan DITOLAK.')
        
    elif action == 'terima':
        try:
            # 1. Catat bahwa user ini setuju
            cur.execute("INSERT INTO approvals (pinjaman_id, username) VALUES (%s, %s)", (id, session['user']))
            conn.commit() # Commit dulu agar terhitung
            
            # 2. Hitung ulang apakah semua sudah setuju?
            cur.execute("SELECT COUNT(*) FROM users")
            total_user = cur.fetchone()[0]
            
            cur.execute("SELECT COUNT(*) FROM approvals WHERE pinjaman_id = %s", (id,))
            total_approve = cur.fetchone()[0]
            
            # 3. JIKA SUDAH LENGKAP (100% Setuju)
            if total_approve >= total_user:
                # Cairkan Dana
                cur.execute("UPDATE pinjaman SET status = 'DISETUJUI' WHERE id = %s", (id,))
                
                cur.execute("SELECT jumlah FROM pinjaman WHERE id = %s", (id,))
                jml = cur.fetchone()[0]
                
                # Catat Keuangan Keluar
                cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) VALUES ('KELUAR', %s, %s)", (f"Pinjaman ID:{id}", jml))
                
                flash(f'SELAMAT! Persetujuan Lengkap ({total_approve}/{total_user}). Dana Dicairkan.')
            else:
                flash(f'Suara Anda dicatat. Menunggu {total_user - total_approve} orang lagi.')
                
        except psycopg2.IntegrityError:
            conn.rollback()
            flash('Anda sudah menyetujui pinjaman ini sebelumnya.')

    conn.commit()
    conn.close()
    return redirect(url_for('validasi'))

# --- PENGATURAN & LAINNYA ---
@app.route('/pengaturan', methods=['GET', 'POST'])
@login_required
@admin_required
def pengaturan():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    if request.method == 'POST':
        cur.execute('UPDATE konfigurasi SET tarif_per_kubik=%s, diskon_gold=%s, iuran_bulanan=%s WHERE id=1', 
                    (request.form['tarif'], request.form['diskon'], request.form['iuran']))
        conn.commit()
        return redirect(url_for('pengaturan'))
    conf = get_config()
    cur.execute("SELECT * FROM users ORDER BY role ASC")
    users = cur.fetchall()
    conn.close()
    return render_template('pengaturan.html', conf=conf, users=users)

@app.route('/tambah_user', methods=['POST'])
@login_required
@admin_required
def tambah_user():
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO users (username, password, role) VALUES (%s, %s, %s)", (request.form['username'], request.form['password'], request.form['role']))
        conn.commit()
    except: pass
    conn.close()
    return redirect(url_for('pengaturan'))

@app.route('/edit_user', methods=['POST'])
@login_required
@admin_required
def edit_user():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.form['password']:
        cur.execute("UPDATE users SET password=%s, role=%s WHERE username=%s", (request.form['password'], request.form['role'], request.form['username']))
    else:
        cur.execute("UPDATE users SET role=%s WHERE username=%s", (request.form['role'], request.form['username']))
    conn.commit()
    conn.close()
    return redirect(url_for('pengaturan'))

@app.route('/hapus_user/<string:username>')
@login_required
@admin_required
def hapus_user(username):
    if username == 'admin': 
        flash('Admin utama tidak boleh dihapus!')
        return redirect(url_for('pengaturan'))
        
    conn = get_db_connection()
    cur = conn.cursor()
    
    # LANGKAH 1: Hapus riwayat approval/voting user ini dulu
    # (Agar tidak error Foreign Key violation)
    cur.execute("DELETE FROM approvals WHERE username=%s", (username,))
    
    # LANGKAH 2: Baru hapus usernya
    cur.execute("DELETE FROM users WHERE username=%s", (username,))
    
    conn.commit()
    conn.close()
    flash(f'User {username} berhasil dihapus.')
    return redirect(url_for('pengaturan'))
# --- FITUR BARU: MONITORING TUNGGAKAN ---
@app.route('/tunggakan')
@login_required
def tunggakan():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    # Query Canggih: Mengelompokkan data berdasarkan Pelanggan
    # Hanya menampilkan orang yang punya tagihan BELUM BAYAR
    query = '''
        SELECT 
            p.id, p.nama, p.alamat, p.no_hp,
            COUNT(t.id) as jumlah_bulan, 
            SUM(t.total_tagihan) as total_hutang,
            STRING_AGG(t.bulan || ' ' || t.tahun, ', ') as periode_list
        FROM tagihan t
        JOIN pelanggan p ON t.pelanggan_id = p.id
        WHERE t.status = 'BELUM BAYAR'
        GROUP BY p.id, p.nama, p.alamat, p.no_hp
        ORDER BY total_hutang DESC
    '''
    cur.execute(query)
    data_tunggakan = cur.fetchall()
    
    conn.close()
    return render_template('tunggakan.html', data=data_tunggakan)

# --- FITUR BARU: LIHAT DETAIL TUNGGAKAN PER ORANG ---
@app.route('/detail_tunggakan/<int:pelanggan_id>')
@login_required
def detail_tunggakan(pelanggan_id):
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    # Ambil Info Pelanggan
    cur.execute("SELECT * FROM pelanggan WHERE id = %s", (pelanggan_id,))
    pelanggan = cur.fetchone()
    
    # Ambil List Tagihan Belum Bayar orang tersebut
    cur.execute('''SELECT * FROM tagihan 
                   WHERE pelanggan_id = %s AND status = 'BELUM BAYAR' 
                   ORDER BY id ASC''', (pelanggan_id,))
    tagihan_list = cur.fetchall()
    
    conn.close()
    return render_template('detail_tunggakan.html', p=pelanggan, tagihan=tagihan_list)

# --- FITUR BARU: BAYAR SEMUA SEKALIGUS (BULK PAYMENT) ---
@app.route('/bayar_semua_tunggakan/<int:pelanggan_id>')
@login_required
def bayar_semua_tunggakan(pelanggan_id):
    conn = get_db_connection()
    cur = conn.cursor()
    
    # 1. Hitung total yang akan dibayar
    cur.execute("SELECT SUM(total_tagihan) FROM tagihan WHERE pelanggan_id = %s AND status = 'BELUM BAYAR'", (pelanggan_id,))
    total_bayar = cur.fetchone()[0]
    
    if total_bayar and total_bayar > 0:
        # 2. Update SEMUA tagihan orang tersebut jadi LUNAS
        cur.execute("UPDATE tagihan SET status = 'LUNAS' WHERE pelanggan_id = %s AND status = 'BELUM BAYAR'", (pelanggan_id,))
        
        # 3. Catat di Kas sebagai satu transaksi gabungan
        ket = f"Pelunasan Tunggakan Total (ID Pelanggan: {pelanggan_id})"
        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) VALUES ('MASUK', %s, %s)", (ket, total_bayar))
        
        conn.commit()
        flash(f'Sukses! Seluruh tunggakan Rp {total_bayar:,} telah dilunasi.')
    
    conn.close()
    return redirect(url_for('tunggakan'))

@app.route('/hapus_tagihan/<int:id>')
@login_required
@admin_required
def hapus_tagihan(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('DELETE FROM tagihan WHERE id=%s',(id,))
    conn.commit()
    conn.close()
    return redirect(url_for('catat'))

@app.route('/hapus_transaksi/<int:id>')
@login_required
@admin_required
def hapus_transaksi(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM transaksi WHERE id=%s", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('keuangan'))

@app.route('/hapus_pelanggan/<int:id>')
@login_required
@admin_required
def hapus_pelanggan(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('DELETE FROM tagihan WHERE pelanggan_id=%s', (id,))
    cur.execute('DELETE FROM pinjaman WHERE pelanggan_id=%s', (id,))
    cur.execute('DELETE FROM pelanggan WHERE id=%s', (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('pelanggan'))

@app.route('/gold')
@login_required
def gold():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    cur.execute("SELECT * FROM pelanggan WHERE jenis_member = 'GOLD'")
    data = cur.fetchall()
    conn.close()
    return render_template('member_gold.html', pelanggan=data)

# --- ROUTE: PELANGGAN (UPDATE: TERIMA ID MANUAL) ---
@app.route('/pelanggan', methods=['GET', 'POST'])
@login_required
def pelanggan():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    if request.method == 'POST':
        # Ambil data form
        id_manual = request.form['id_manual']
        nama = request.form['nama']
        alamat = request.form['alamat']
        jenis = request.form['jenis']
        no_hp = request.form['no_hp']
        meter_saat_ini = int(request.form.get('meter_awal', 0)) # Data Meteran Lama
        
        try:
            # 1. Cek ID
            cur.execute("SELECT id FROM pelanggan WHERE id = %s", (id_manual,))
            if cur.fetchone():
                flash(f'GAGAL! ID {id_manual} sudah dipakai.')
            else:
                # 2. Insert Pelanggan
                cur.execute('''INSERT INTO pelanggan (id, nama, alamat, jenis_member, no_hp) 
                               VALUES (%s, %s, %s, %s, %s)''', 
                               (id_manual, nama, alamat, jenis, no_hp))
                
                # 3. INSERT SALDO AWAL METERAN (PENTING!)
                # Kita buat data "dummy" bulan lalu agar bulan depan start-nya benar
                # Status langsung LUNAS, Total Rp 0
                if meter_saat_ini > 0:
                    import datetime
                    dt = datetime.datetime.now()
                    cur.execute('''INSERT INTO tagihan 
                        (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) 
                        VALUES (%s, 'Migrasi', %s, %s, %s, 0, 0, 'LUNAS', %s)''', 
                        (id_manual, dt.year, meter_saat_ini, meter_saat_ini, dt))

                conn.commit()
                flash(f'Berhasil! Warga ID {id_manual} ditambahkan dengan Meter Awal {meter_saat_ini}.')
        except Exception as e:
            conn.rollback()
            flash(f'Error: {str(e)}')
            
        return redirect(url_for('pelanggan'))
    
    cur.execute('SELECT * FROM pelanggan ORDER BY id ASC')
    data = cur.fetchall()
    conn.close()
    return render_template('pelanggan.html', pelanggan=data)
# --- UPDATE ROUTE: EDIT PELANGGAN ---
@app.route('/edit_pelanggan/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_pelanggan(id):
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    # PROSES SIMPAN PERUBAHAN
    if request.method == 'POST':
        nama = request.form['nama']
        alamat = request.form['alamat']
        jenis = request.form['jenis']
        no_hp = request.form['no_hp']
        
        # Update ke database (ID tidak diubah, hanya data lain)
        cur.execute("""
            UPDATE pelanggan 
            SET nama=%s, alamat=%s, jenis_member=%s, no_hp=%s 
            WHERE id=%s
        """, (nama, alamat, jenis, no_hp, id))
        
        conn.commit()
        conn.close()
        flash('Data Warga Berhasil Diperbarui')
        return redirect(url_for('pelanggan'))

    # PROSES TAMPILKAN FORM (GET)
    cur.execute("SELECT * FROM pelanggan WHERE id = %s", (id,))
    data = cur.fetchone()
    conn.close()
    
    if data:
        return render_template('edit_pelanggan.html', p=data)
    else:
        flash('Data tidak ditemukan')
        return redirect(url_for('pelanggan'))

# --- ROUTE: IMPORT EXCEL (UPDATE: BACA KOLOM ID) ---
@app.route('/import_pelanggan', methods=['POST'])
@login_required
def import_pelanggan():
    if 'file' not in request.files: return redirect(url_for('pelanggan'))
    file = request.files['file']
    if file:
        try:
            df = pd.read_excel(file)
            df.columns = [c.strip().lower() for c in df.columns]
            df = df.fillna('')
            conn = get_db_connection()
            cur = conn.cursor()
            
            sukses = 0
            
            for index, row in df.iterrows():
                if 'id' in row and row['id'] and row['nama']:
                    id_excel = int(row['id'])
                    
                    # Cek ID
                    cur.execute("SELECT id FROM pelanggan WHERE id = %s", (id_excel,))
                    if not cur.fetchone():
                        jenis = 'GOLD' if str(row.get('jenis','')).upper() == 'GOLD' else 'REGULAR'
                        hp = str(row.get('hp', ''))
                        alamat = str(row.get('alamat', ''))
                        
                        # Ambil Meteran Terakhir dari Excel (Default 0 jika kosong)
                        # Pastikan di Excel nama kolomnya 'meter'
                        meter_start = int(row.get('meter', 0))
                        
                        # 1. Insert Pelanggan
                        cur.execute("""INSERT INTO pelanggan (id, nama, alamat, jenis_member, no_hp) 
                                       VALUES (%s, %s, %s, %s, %s)""", 
                                       (id_excel, row['nama'], alamat, jenis, hp))
                        
                        # 2. Insert Saldo Awal Meteran (Migrasi)
                        if meter_start > 0:
                            import datetime
                            dt = datetime.datetime.now()
                            cur.execute('''INSERT INTO tagihan 
                                (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) 
                                VALUES (%s, 'Migrasi', %s, %s, %s, 0, 0, 'LUNAS', %s)''', 
                                (id_excel, dt.year, meter_start, meter_start, dt))
                        
                        sukses += 1
            
            conn.commit()
            conn.close()
            flash(f'Import Sukses: {sukses} data.')
            
        except Exception as e:
            flash(f'Error Excel: {str(e)}')
            
    return redirect(url_for('pelanggan'))

@app.route('/keuangan', methods=['GET', 'POST'])
@login_required
def keuangan():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    if request.method == 'POST':
        # --- SECURITY CHECK ---
        if session.get('role') != 'admin':
            flash('AKSES DITOLAK! Hanya Admin yang boleh input Kas Manual.')
            return redirect(url_for('keuangan'))
        # ----------------------

        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah) VALUES (%s, %s, %s)", 
                    (request.form['jenis'], request.form['keterangan'], request.form['jumlah']))
        conn.commit()
        return redirect(url_for('keuangan'))
        
    cur.execute("SELECT * FROM transaksi ORDER BY id DESC")
    transaksi = cur.fetchall()
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis='MASUK'")
    masuk = cur.fetchone()[0] or 0
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis='KELUAR'")
    keluar = cur.fetchone()[0] or 0
    conn.close()
    return render_template('keuangan.html', transaksi=transaksi, saldo=masuk-keluar)

# --- FITUR LAPORAN WA GROUP ---
@app.route('/laporan_wa', methods=['GET', 'POST'])
@login_required
@admin_required
def laporan_wa():
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    
    if request.method == 'POST':
        start_date = request.form['start_date']
        end_date = request.form['end_date']
        
        # 1. Ambil data BERDASARKAN RANGE TANGGAL
        # Urutkan: Yang belum bayar paling atas
        query = '''
            SELECT t.*, p.nama 
            FROM tagihan t 
            JOIN pelanggan p ON t.pelanggan_id = p.id 
            WHERE t.tanggal BETWEEN %s AND %s 
            ORDER BY t.status ASC, p.nama ASC
        '''
        cur.execute(query, (start_date, end_date))
        data = cur.fetchall()
        
        # 2. Susun Teks WhatsApp
        # Header
        pesan = f"*📢 LAPORAN TAGIHAN AIR PDAM 📢*\n"
        pesan += f"Periode: {start_date} s.d {end_date}\n"
        pesan += "----------------------------------\n\n"
        
        total_masuk = 0
        total_piutang = 0
        list_nunggak = ""
        list_lunas = ""
        
        for row in data:
            nominal = f"Rp {row['total_tagihan']:,}".replace(',', '.')
            
            if row['status'] == 'BELUM BAYAR':
                # Icon Silang Merah untuk yang nunggak
                list_nunggak += f"❌ {row['nama']} : *{nominal}*\n"
                total_piutang += row['total_tagihan']
            else:
                # Icon Centang untuk yang lunas
                list_lunas += f"✅ {row['nama']} : LUNAS\n"
                total_masuk += row['total_tagihan']
        
        # Gabungkan Bagian
        if list_nunggak:
            pesan += "*⚠️ BELUM LUNAS (MOHON DIBAYAR):*\n" + list_nunggak + "\n"
        else:
            pesan += "*SEMUA SUDAH LUNAS! TERIMA KASIH.* 🎉\n\n"
            
        if list_lunas:
            pesan += "*✅ SUDAH LUNAS (TERIMA KASIH):*\n" + list_lunas + "\n"
            
        pesan += "----------------------------------\n"
        pesan += f"💰 *Total Tunggakan: Rp {total_piutang:,}*".replace(',', '.') + "\n"
        pesan += f"💵 *Total Terbayar: Rp {total_masuk:,}*".replace(',', '.') + "\n"
        pesan += "----------------------------------\n"
        pesan += "Harap melakukan pembayaran kepada petugas.\nTerima Kasih."

        # 3. Encode pesan agar bisa masuk ke Link WA
        pesan_encoded = urllib.parse.quote(pesan)
        link_wa = f"https://wa.me/?text={pesan_encoded}"
        
        conn.close()
        
        # Render halaman preview sebelum kirim
        return render_template('preview_wa.html', pesan=pesan, link_wa=link_wa, start=start_date, end=end_date)

    conn.close()
    return redirect(url_for('index'))

@app.route('/download_laporan')
@login_required
def download_laporan():
    conn = get_db_connection()
    df_t = pd.read_sql_query("SELECT * FROM transaksi", conn)
    df_h = pd.read_sql_query("SELECT * FROM tagihan WHERE status='BELUM BAYAR'", conn)
    conn.close()
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df_t.to_excel(writer, sheet_name='Keuangan', index=False)
        df_h.to_excel(writer, sheet_name='Hutang', index=False)
    output.seek(0)
    return send_file(output, as_attachment=True, download_name='Laporan.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

if __name__ == '__main__':
    app.run(debug=True)