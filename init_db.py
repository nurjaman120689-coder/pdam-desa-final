import sqlite3

conn = sqlite3.connect('pdam.db')
c = conn.cursor()

# HAPUS TABEL LAMA JIKA ADA (Biar Fresh)
# c.execute("DROP TABLE IF EXISTS users")
# ... (Opsional)

# 1. Konfigurasi
c.execute('''CREATE TABLE IF NOT EXISTS konfigurasi (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarif_per_kubik INTEGER DEFAULT 3000,
    diskon_gold INTEGER DEFAULT 2000,
    iuran_bulanan INTEGER DEFAULT 5000
)''')
c.execute("INSERT OR IGNORE INTO konfigurasi (id, tarif_per_kubik, diskon_gold, iuran_bulanan) VALUES (1, 3000, 2000, 5000)")

# 2. Users
c.execute('''CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    password TEXT,
    role TEXT DEFAULT 'petugas'
)''')
c.execute("INSERT OR IGNORE INTO users (username, password, role) VALUES ('admin', 'admin123', 'admin')")

# 3. Pelanggan
c.execute('''CREATE TABLE IF NOT EXISTS pelanggan (
    id INTEGER PRIMARY KEY,
    nama TEXT,
    alamat TEXT,
    jenis_member TEXT DEFAULT 'REGULAR',
    no_hp TEXT
)''')

# 4. Tagihan
c.execute('''CREATE TABLE IF NOT EXISTS tagihan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pelanggan_id INTEGER,
    bulan TEXT,
    tahun INTEGER,
    meter_awal INTEGER,
    meter_akhir INTEGER,
    pemakaian INTEGER,
    total_tagihan INTEGER,
    status TEXT DEFAULT 'BELUM BAYAR',
    tanggal DATE,
    FOREIGN KEY(pelanggan_id) REFERENCES pelanggan(id)
)''')

# 5. Transaksi
c.execute('''CREATE TABLE IF NOT EXISTS transaksi (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal DATE,
    jenis TEXT,
    keterangan TEXT,
    jumlah INTEGER
)''')

# 6. Petugas
c.execute('''CREATE TABLE IF NOT EXISTS petugas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nama TEXT,
    jabatan TEXT
)''')

# 7. Pinjaman
c.execute('''CREATE TABLE IF NOT EXISTS pinjaman (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pelanggan_id INTEGER,
    jumlah INTEGER,
    alasan TEXT,
    tanggal DATE,
    status TEXT DEFAULT 'PENDING',
    terbayar INTEGER DEFAULT 0,
    FOREIGN KEY(pelanggan_id) REFERENCES pelanggan(id)
)''')

# 8. Approvals
c.execute('''CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pinjaman_id INTEGER,
    username TEXT,
    tanggal TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(pinjaman_id, username),
    FOREIGN KEY(pinjaman_id) REFERENCES pinjaman(id)
)''')

conn.commit()
conn.close()
print("DATABASE SQLITE (pdam.db) BERHASIL DIBUAT!")