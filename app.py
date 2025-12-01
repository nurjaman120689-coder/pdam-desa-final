from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file
import sqlite3
import datetime
import pandas as pd
import io
from functools import wraps
import os

app = Flask(__name__)
app.secret_key = 'kunci_rahasia_pdam'

# --- KONFIGURASI DATABASE SQLITE ---
DB_NAME = "pdam.db"

def get_db_connection():
    # Koneksi ke file pdam.db
    conn = sqlite3.connect(DB_NAME)
    # Agar bisa panggil kolom pakai nama (row['nama']) bukan angka
    conn.row_factory = sqlite3.Row
    return conn

def get_config():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('SELECT * FROM konfigurasi WHERE id = 1')
    conf = cur.fetchone()
    conn.close()
    return conf

# --- DECORATORS ---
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
            flash('AKSES DITOLAK! Menu ini khusus Admin.')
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
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE username=? AND password=?", (username, password))
        user = cur.fetchone()
        conn.close()
        if user:
            session['user'] = username
            session['role'] = user['role']
            return redirect(url_for('index'))
        else:
            flash('Username atau Password Salah!')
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
    cur = conn.cursor()
    
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis = 'MASUK'")
    res = cur.fetchone()
    masuk = res[0] if res[0] else 0
    
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis = 'KELUAR'")
    res = cur.fetchone()
    keluar = res[0] if res[0] else 0
    
    saldo = masuk - keluar
    
    cur.execute("SELECT COUNT(*) FROM tagihan WHERE status = 'BELUM BAYAR'")
    hutang = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM pinjaman WHERE status = 'PENDING'")
    validasi_pending = cur.fetchone()[0]
    
    cur.execute("SELECT SUM(jumlah - terbayar) FROM pinjaman WHERE status = 'DISETUJUI'")
    res = cur.fetchone()
    total_piutang = res[0] if res[0] else 0
    
    cur.execute('''SELECT t.*, p.nama, p.no_hp FROM tagihan t 
                   JOIN pelanggan p ON t.pelanggan_id = p.id 
                   ORDER BY t.id DESC LIMIT 10''')
    riwayat = cur.fetchall()

    conn.close()
    return render_template('dashboard.html', saldo=saldo, hutang=hutang, validasi_pending=validasi_pending, riwayat=riwayat, total_piutang=total_piutang)

# --- CATAT METER ---
@app.route('/catat', methods=['GET', 'POST'])
@login_required
def catat():
    conn = get_db_connection()
    cur = conn.cursor()
    conf = get_config()
    
    if request.method == 'POST':
        pelanggan_id = request.form['pelanggan_id']
        meter_akhir = int(request.form['meter_akhir'])
        pakai_iuran = request.form.get('pakai_iuran')
        langsung_lunas = request.form.get('langsung_lunas')
        
        cur.execute('SELECT meter_akhir FROM tagihan WHERE pelanggan_id = ? ORDER BY id DESC LIMIT 1', (pelanggan_id,))
        last = cur.fetchone()
        meter_awal = last['meter_akhir'] if last else 0
        pemakaian = max(0, meter_akhir - meter_awal)
        
        biaya_air = pemakaian * conf['tarif_per_kubik']
        cur.execute('SELECT jenis_member FROM pelanggan WHERE id = ?', (pelanggan_id,))
        member = cur.fetchone()
        
        diskon_rp = conf['diskon_gold'] if member['jenis_member'] == 'GOLD' else 0
        biaya_abonemen = conf['iuran_bulanan'] if pakai_iuran else 0
        
        total_bayar = max(0, (biaya_air - diskon_rp)) + biaya_abonemen
        status_bayar = 'LUNAS' if langsung_lunas else 'BELUM BAYAR'
        
        import datetime
        dt = datetime.datetime.now()
        tgl_str = dt.strftime("%Y-%m-%d")
        
        # Insert Tagihan
        cur.execute('''INSERT INTO tagihan (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) 
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''', 
                       (pelanggan_id, dt.strftime("%B"), dt.year, meter_awal, meter_akhir, pemakaian, int(total_bayar), status_bayar, tgl_str))
        
        nid = cur.lastrowid # Ambil ID terakhir
        
        if langsung_lunas:
            cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES ('MASUK', ?, ?, ?)", 
                        (f"Bayar ID:{nid}", int(total_bayar), tgl_str))

        conn.commit()
        flash(f'Tersimpan! Total: Rp {int(total_bayar):,}')
        return redirect(url_for('catat'))

    # Filter
    filter_bulan = request.args.get('bulan')
    filter_tahun = request.args.get('tahun')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    status_filter = request.args.get('status')

    query = '''SELECT t.*, p.nama, p.no_hp, p.jenis_member FROM tagihan t JOIN pelanggan p ON t.pelanggan_id=p.id'''
    params = []
    conditions = []
    
    if start_date and end_date:
        conditions.append("t.tanggal BETWEEN ? AND ?")
        params.extend([start_date, end_date])
    
    if status_filter and status_filter != 'Semua':
        conditions.append("t.status = ?")
        params.append(status_filter)

    if conditions: query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY t.id DESC LIMIT 50"
    
    cur.execute(query, tuple(params))
    hist = cur.fetchall()
    cur.execute('SELECT * FROM pelanggan ORDER BY nama ASC')
    pel = cur.fetchall()
    conn.close()
    return render_template('catat.html', pelanggan=pel, history=hist, f_start=start_date, f_end=end_date, f_status=status_filter)

# --- UPDATE STATUS ---
@app.route('/update_status_tagihan', methods=['POST'])
@login_required
def update_status_tagihan():
    conn = get_db_connection()
    cur = conn.cursor()
    tagihan_id = request.form['id']
    status_baru = request.form['status']
    
    cur.execute("UPDATE tagihan SET status = ? WHERE id = ?", (status_baru, tagihan_id))
    if status_baru == 'LUNAS':
        cur.execute("SELECT total_tagihan FROM tagihan WHERE id=?", (tagihan_id,))
        total = cur.fetchone()[0]
        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES ('MASUK', ?, ?, DATE('now'))", 
                    (f"Pelunasan ID:{tagihan_id}", total))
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
    
    cur.execute("SELECT p.jenis_member FROM tagihan t JOIN pelanggan p ON t.pelanggan_id = p.id WHERE t.id = ?", (tagihan_id,))
    member = cur.fetchone()
    diskon_rp = conf['diskon_gold'] if member and member['jenis_member'] == 'GOLD' else 0
    
    total_bayar = max(0, (biaya_air - diskon_rp)) + conf['iuran_bulanan']
    cur.execute('''UPDATE tagihan SET meter_awal=?, meter_akhir=?, pemakaian=?, total_tagihan=? WHERE id=?''', 
                (meter_awal, meter_akhir, pemakaian, int(total_bayar), tagihan_id))
    conn.commit()
    conn.close()
    return redirect(url_for('catat'))

# --- PELANGGAN ---
@app.route('/pelanggan', methods=['GET', 'POST'])
@login_required
def pelanggan():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        id_manual = request.form['id_manual']
        nama = request.form['nama']
        alamat = request.form['alamat']
        jenis = request.form['jenis']
        no_hp = request.form['no_hp']
        meter_awal = int(request.form.get('meter_awal', 0))
        
        try:
            cur.execute("INSERT INTO pelanggan (id, nama, alamat, jenis_member, no_hp) VALUES (?, ?, ?, ?, ?)", 
                        (id_manual, nama, alamat, jenis, no_hp))
            
            if meter_awal > 0:
                import datetime
                dt = datetime.datetime.now()
                tgl = dt.strftime("%Y-%m-%d")
                cur.execute('''INSERT INTO tagihan (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) 
                    VALUES (?, 'Migrasi', ?, ?, ?, 0, 0, 'LUNAS', ?)''', 
                    (id_manual, dt.year, meter_awal, meter_awal, tgl))
            
            conn.commit()
            flash(f'Warga ID {id_manual} ditambahkan')
        except Exception as e:
            flash(f'Error: ID mungkin sudah ada. {str(e)}')
            
        return redirect(url_for('pelanggan'))
        
    cur.execute('SELECT * FROM pelanggan ORDER BY id ASC')
    data = cur.fetchall()
    conn.close()
    return render_template('pelanggan.html', pelanggan=data)

@app.route('/import_pelanggan', methods=['POST'])
@login_required
def import_pelanggan():
    if 'file' not in request.files: return redirect(url_for('pelanggan'))
    file = request.files['file']
    if file:
        try:
            df = pd.read_excel(file)
            df.columns = [c.strip().lower() for c in df.columns]
            df = df.fillna(0)
            conn = get_db_connection()
            cur = conn.cursor()
            sukses = 0
            for index, row in df.iterrows():
                if 'id' in row and row['id'] != 0 and 'nama' in row:
                    try:
                        raw_id = str(row['id']).replace(',', '.') 
                        id_excel = int(float(raw_id))
                        raw_meter = str(row.get('meter', 0)).replace(',', '.')
                        meter_start = int(float(raw_meter))
                        
                        cur.execute("SELECT id FROM pelanggan WHERE id = ?", (id_excel,))
                        if not cur.fetchone():
                            jenis = 'GOLD' if str(row.get('jenis','')).upper() == 'GOLD' else 'REGULAR'
                            hp = str(row.get('hp', '')).replace('.0','')
                            if hp == '0': hp = ''
                            
                            cur.execute("INSERT INTO pelanggan (id, nama, alamat, jenis_member, no_hp) VALUES (?, ?, ?, ?, ?)", 
                                        (id_excel, row['nama'], str(row.get('alamat','')), jenis, hp))
                            
                            if meter_start > 0:
                                import datetime
                                dt = datetime.datetime.now()
                                tgl = dt.strftime("%Y-%m-%d")
                                cur.execute("INSERT INTO tagihan (pelanggan_id, bulan, tahun, meter_awal, meter_akhir, pemakaian, total_tagihan, status, tanggal) VALUES (?, 'Migrasi', ?, ?, ?, 0, 0, 'LUNAS', ?)", (id_excel, dt.year, meter_start, meter_start, tgl))
                            sukses += 1
                    except: continue
            conn.commit()
            conn.close()
            flash(f'Import {sukses} data sukses!')
        except Exception as e: flash(f'Error: {str(e)}')
    return redirect(url_for('pelanggan'))

@app.route('/edit_pelanggan/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_pelanggan(id):
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        cur.execute("UPDATE pelanggan SET nama=?, alamat=?, jenis_member=?, no_hp=? WHERE id=?", 
                    (request.form['nama'], request.form['alamat'], request.form['jenis'], request.form['no_hp'], id))
        conn.commit()
        return redirect(url_for('pelanggan'))
    cur.execute("SELECT * FROM pelanggan WHERE id=?", (id,))
    data = cur.fetchone()
    conn.close()
    return render_template('edit_pelanggan.html', p=data)

@app.route('/hapus_pelanggan/<int:id>', methods=['GET'])
@login_required
@admin_required
def hapus_pelanggan(id):
    conn = get_db_connection()
    cur = conn.cursor()
    # Hapus approval terkait pinjaman user ini
    cur.execute("DELETE FROM approvals WHERE pinjaman_id IN (SELECT id FROM pinjaman WHERE pelanggan_id = ?)", (id,))
    cur.execute('DELETE FROM tagihan WHERE pelanggan_id=?', (id,))
    cur.execute('DELETE FROM pinjaman WHERE pelanggan_id=?', (id,))
    cur.execute('DELETE FROM pelanggan WHERE id=?', (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('pelanggan'))

# --- KEUANGAN ---
@app.route('/keuangan', methods=['GET', 'POST'])
@login_required
def keuangan():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        if session.get('role') != 'admin': return redirect(url_for('keuangan'))
        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES (?, ?, ?, DATE('now'))", 
                    (request.form['jenis'], request.form['keterangan'], request.form['jumlah']))
        conn.commit()
        return redirect(url_for('keuangan'))
    cur.execute("SELECT * FROM transaksi ORDER BY id DESC")
    transaksi = cur.fetchall()
    
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis='MASUK'")
    r = cur.fetchone(); masuk = r[0] if r[0] else 0
    cur.execute("SELECT SUM(jumlah) FROM transaksi WHERE jenis='KELUAR'")
    r = cur.fetchone(); keluar = r[0] if r[0] else 0
    conn.close()
    return render_template('keuangan.html', transaksi=transaksi, saldo=masuk-keluar)

@app.route('/hapus_transaksi/<int:id>')
@login_required
@admin_required
def hapus_transaksi(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM transaksi WHERE id=?", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('keuangan'))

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

# --- PINJAMAN ---
@app.route('/pinjaman', methods=['GET', 'POST'])
@login_required
def pinjaman():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        cur.execute("INSERT INTO pinjaman (pelanggan_id, jumlah, alasan, terbayar, tanggal, status) VALUES (?, ?, ?, 0, DATE('now'), 'PENDING')", 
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
@admin_required
def bayar_cicilan():
    conn = get_db_connection()
    cur = conn.cursor()
    pinjaman_id = request.form['id']
    bayar = int(request.form['nominal'])
    cur.execute("SELECT jumlah, terbayar FROM pinjaman WHERE id = ?", (pinjaman_id,))
    data = cur.fetchone()
    if data:
        total_utang = data[0]
        sudah_bayar = data[1] or 0
        baru_terbayar = sudah_bayar + bayar
        if baru_terbayar > total_utang:
            flash('Gagal! Lebih bayar.')
        else:
            status_baru = 'LUNAS' if baru_terbayar >= total_utang else 'DISETUJUI'
            cur.execute("UPDATE pinjaman SET terbayar = ?, status = ? WHERE id = ?", (baru_terbayar, status_baru, pinjaman_id))
            cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES ('MASUK', ?, ?, DATE('now'))", 
                        (f"Angsuran ID:{pinjaman_id}", bayar))
            conn.commit()
    conn.close()
    return redirect(url_for('pinjaman'))

@app.route('/hapus_pinjaman/<int:id>')
@login_required
def hapus_pinjaman(id):
    conn = get_db_connection()
    cur = conn.cursor()
    role = session.get('role')
    cur.execute("DELETE FROM approvals WHERE pinjaman_id = ?", (id,))
    
    if role == 'admin':
        cur.execute("DELETE FROM pinjaman WHERE id = ?", (id,))
    else:
        cur.execute("DELETE FROM pinjaman WHERE id = ? AND status IN ('PENDING', 'DITOLAK')", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('pinjaman'))

@app.route('/validasi')
@login_required
def validasi():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('''SELECT pin.*, p.nama FROM pinjaman pin JOIN pelanggan p ON pin.pelanggan_id = p.id WHERE pin.status = 'PENDING' ORDER BY pin.id ASC''')
    raw = cur.fetchall()
    
    cur.execute("SELECT COUNT(*) FROM users")
    total_juri = cur.fetchone()[0]
    
    pending_list = []
    for row in raw:
        cur.execute("SELECT COUNT(*) FROM approvals WHERE pinjaman_id = ?", (row['id'],))
        sudah = cur.fetchone()[0]
        cur.execute("SELECT 1 FROM approvals WHERE pinjaman_id = ? AND username = ?", (row['id'], session['user']))
        vote = cur.fetchone() is not None
        
        item = dict(row)
        item['sudah_approve'] = sudah
        item['total_juri'] = total_juri
        item['saya_sudah_vote'] = vote
        item['persen'] = int((sudah/total_juri)*100) if total_juri > 0 else 0
        pending_list.append(item)
        
    conn.close()
    return render_template('validasi.html', pending=pending_list)

@app.route('/aksi_validasi/<int:id>/<action>')
@login_required
def aksi_validasi(id, action):
    conn = get_db_connection()
    cur = conn.cursor()
    if action == 'tolak':
        cur.execute("UPDATE pinjaman SET status = 'DITOLAK' WHERE id = ?", (id,))
        cur.execute("DELETE FROM approvals WHERE pinjaman_id = ?", (id,))
    elif action == 'terima':
        try:
            cur.execute("INSERT INTO approvals (pinjaman_id, username) VALUES (?, ?)", (id, session['user']))
            conn.commit()
            
            cur.execute("SELECT COUNT(*) FROM users")
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM approvals WHERE pinjaman_id = ?", (id,))
            approve = cur.fetchone()[0]
            
            if approve >= total:
                cur.execute("UPDATE pinjaman SET status = 'DISETUJUI' WHERE id = ?", (id,))
                cur.execute("SELECT jumlah FROM pinjaman WHERE id = ?", (id,))
                jml = cur.fetchone()[0]
                cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES ('KELUAR', ?, ?, DATE('now'))", (f"Pinjaman Cair ID:{id}", jml))
        except: pass
    conn.commit()
    conn.close()
    return redirect(url_for('validasi'))

# --- TEAM & PENGATURAN ---
@app.route('/pengaturan', methods=['GET', 'POST'])
@login_required
@admin_required
def pengaturan():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        cur.execute('UPDATE konfigurasi SET tarif_per_kubik=?, diskon_gold=?, iuran_bulanan=? WHERE id=1', 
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
        cur.execute("INSERT INTO users (username, password, role) VALUES (?, ?, ?)", (request.form['username'], request.form['password'], request.form['role']))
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
        cur.execute("UPDATE users SET password=?, role=? WHERE username=?", (request.form['password'], request.form['role'], request.form['username']))
    else:
        cur.execute("UPDATE users SET role=? WHERE username=?", (request.form['role'], request.form['username']))
    conn.commit()
    conn.close()
    return redirect(url_for('pengaturan'))

@app.route('/hapus_user/<string:username>')
@login_required
@admin_required
def hapus_user(username):
    if username == 'admin': return redirect(url_for('pengaturan'))
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM approvals WHERE username=?", (username,))
    cur.execute("DELETE FROM users WHERE username=?", (username,))
    conn.commit()
    conn.close()
    return redirect(url_for('pengaturan'))

@app.route('/team', methods=['GET', 'POST'])
@login_required
def team():
    conn = get_db_connection()
    cur = conn.cursor()
    if request.method == 'POST':
        cur.execute('INSERT INTO petugas (nama, jabatan) VALUES (?, ?)', (request.form['nama'], request.form['jabatan']))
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
    cur.execute("UPDATE petugas SET nama=?, jabatan=? WHERE id=?", (request.form['nama'], request.form['jabatan'], request.form['id']))
    conn.commit()
    conn.close()
    return redirect(url_for('team'))

@app.route('/hapus_team/<int:id>')
@login_required
def hapus_team(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('DELETE FROM petugas WHERE id=?', (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('team'))

@app.route('/gold')
@login_required
def gold():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM pelanggan WHERE jenis_member = 'GOLD'")
    data = cur.fetchall()
    conn.close()
    return render_template('member_gold.html', pelanggan=data)

# --- CETAK STRUK ---
@app.route('/cetak_struk/<int:id>')
@login_required
def cetak_struk(id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('''SELECT t.*, p.nama, p.alamat FROM tagihan t JOIN pelanggan p ON t.pelanggan_id = p.id WHERE t.id = ?''', (id,))
    data = cur.fetchone()
    conn.close()
    if data: return render_template('struk_thermal.html', t=data)
    return redirect(url_for('index'))

# --- TUNGGAKAN ---
@app.route('/tunggakan')
@login_required
def tunggakan():
    conn = get_db_connection()
    cur = conn.cursor()
    query = '''
        SELECT p.id, p.nama, p.alamat, p.no_hp,
        COUNT(t.id) as jumlah_bulan, SUM(t.total_tagihan) as total_hutang,
        GROUP_CONCAT(t.bulan || ' ' || t.tahun, ', ') as periode_list
        FROM tagihan t JOIN pelanggan p ON t.pelanggan_id = p.id
        WHERE t.status = 'BELUM BAYAR'
        GROUP BY p.id, p.nama, p.alamat, p.no_hp
        ORDER BY total_hutang DESC
    '''
    cur.execute(query)
    data_tunggakan = cur.fetchall()
    conn.close()
    return render_template('tunggakan.html', data=data_tunggakan)

@app.route('/detail_tunggakan/<int:pelanggan_id>')
@login_required
def detail_tunggakan(pelanggan_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM pelanggan WHERE id = ?", (pelanggan_id,))
    pelanggan = cur.fetchone()
    cur.execute("SELECT * FROM tagihan WHERE pelanggan_id = ? AND status = 'BELUM BAYAR' ORDER BY id ASC", (pelanggan_id,))
    tagihan_list = cur.fetchall()
    conn.close()
    return render_template('detail_tunggakan.html', p=pelanggan, tagihan=tagihan_list)

@app.route('/bayar_semua_tunggakan/<int:pelanggan_id>')
@login_required
def bayar_semua_tunggakan(pelanggan_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT SUM(total_tagihan) FROM tagihan WHERE pelanggan_id = ? AND status = 'BELUM BAYAR'", (pelanggan_id,))
    res = cur.fetchone()
    total = res[0] if res else 0
    if total > 0:
        cur.execute("UPDATE tagihan SET status = 'LUNAS' WHERE pelanggan_id = ? AND status = 'BELUM BAYAR'", (pelanggan_id,))
        cur.execute("INSERT INTO transaksi (jenis, keterangan, jumlah, tanggal) VALUES ('MASUK', ?, ?, DATE('now'))", 
                    (f"Lunas Tunggakan Total ID:{pelanggan_id}", total))
        conn.commit()
    conn.close()
    return redirect(url_for('tunggakan'))

@app.route('/laporan_wa', methods=['POST'])
@login_required
@admin_required
def laporan_wa():
    import urllib.parse
    start = request.form['start_date']
    end = request.form['end_date']
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('''SELECT t.*, p.nama FROM tagihan t JOIN pelanggan p ON t.pelanggan_id = p.id 
                   WHERE t.tanggal BETWEEN ? AND ? ORDER BY t.status ASC, p.nama ASC''', (start, end))
    data = cur.fetchall()
    
    pesan = f"*LAPORAN PDAM*\nPeriode: {start} s.d {end}\n----------------\n"
    for row in data:
        icon = "❌" if row['status'] == 'BELUM BAYAR' else "✅"
        pesan += f"{icon} {row['nama']}: Rp {row['total_tagihan']:,}\n"
    
    link = f"https://wa.me/?text={urllib.parse.quote(pesan)}"
    conn.close()
    return render_template('preview_wa.html', pesan=pesan, link_wa=link, start=start, end=end)

if __name__ == '__main__':
    app.run(debug=True)