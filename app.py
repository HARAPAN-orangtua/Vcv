from flask import Flask, render_template, request, redirect, url_for, session, g, flash
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, os, time, math, uuid
from datetime import datetime

BASE_DIR = os.path.dirname(__file__)
DB_PATH = os.path.join(BASE_DIR, 'database.db')

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET', 'change_this_in_prod')

# --- Database helpers ---
def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

def init_db():
    db = get_db()
    cur = db.cursor()
    cur.executescript('''
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        diamonds INTEGER DEFAULT 0,
        energy INTEGER DEFAULT 5,
        last_energy_ts INTEGER DEFAULT (strftime('%s','now'))
    );
    CREATE TABLE IF NOT EXISTS topups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        amount INTEGER NOT NULL,
        ts INTEGER DEFAULT (strftime('%s','now')),
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS matches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        user_choice TEXT,
        comp_choice TEXT,
        result TEXT,
        ts INTEGER DEFAULT (strftime('%s','now'))
    );
    ''')
    db.commit()

# Utility
def uid():
    return uuid.uuid4().hex[:12]

def fetch_user_by_username(username):
    cur = get_db().cursor()
    cur.execute('SELECT * FROM users WHERE username = ?', (username,))
    return cur.fetchone()

def fetch_user_by_id(uid_):
    cur = get_db().cursor()
    cur.execute('SELECT * FROM users WHERE id = ?', (uid_,))
    return cur.fetchone()

# Energy recharge logic: +2 energy per hour
MAX_ENERGY = 20
RECHARGE_PER_HOUR = 2

def recharge_energy(user_row):
    if not user_row: return None
    last_ts = user_row['last_energy_ts'] or int(time.time())
    now = int(time.time())
    elapsed = now - last_ts
    hours = elapsed // 3600
    if hours <= 0:
        return user_row['energy']
    add = hours * RECHARGE_PER_HOUR
    new_energy = min(MAX_ENERGY, user_row['energy'] + add)
    # update DB
    db = get_db(); cur = db.cursor()
    cur.execute('UPDATE users SET energy = ?, last_energy_ts = ? WHERE id = ?', (new_energy, now, user_row['id']))
    db.commit()
    return new_energy

# --- Routes ---
@app.before_request
def before_request():
    init_db()

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('game'))
    return redirect(url_for('login'))

@app.route('/signup', methods=['GET','POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        if not username or not password:
            flash('Isi username dan password')
            return redirect(url_for('signup'))
        if fetch_user_by_username(username):
            flash('Username sudah dipakai')
            return redirect(url_for('signup'))
        uid_ = uid()
        pw_hash = generate_password_hash(password)
        db = get_db(); cur = db.cursor()
        cur.execute('INSERT INTO users (id, username, password_hash, diamonds, energy, last_energy_ts) VALUES (?,?,?,?,?,?)',
                    (uid_, username, pw_hash, 0, 5, int(time.time())))
        db.commit()
        flash(f'Akun dibuat. Simpan ID: {uid_} untuk top-up')
        return redirect(url_for('login'))
    return render_template('signup.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        user = fetch_user_by_username(username)
        if not user or not check_password_hash(user['password_hash'], password):
            flash('Login gagal')
            return redirect(url_for('login'))
        # recharge on login
        recharge_energy(user)
        session['user_id'] = user['id']
        return redirect(url_for('game'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    return redirect(url_for('login'))

# Top-up page. Public can top-up by ID (simulate external payment)
@app.route('/topup', methods=['GET','POST'])
def topup():
    if request.method == 'POST':
        target = request.form.get('target_id','').strip()
        amount = int(request.form.get('amount','0') or 0)
        if not target or amount <= 0:
            flash('ID target dan jumlah valid diperlukan')
            return redirect(url_for('topup'))
        user = fetch_user_by_id(target)
        if not user:
            flash('ID tidak ditemukan')
            return redirect(url_for('topup'))
        db = get_db(); cur = db.cursor()
        cur.execute('UPDATE users SET diamonds = diamonds + ? WHERE id = ?', (amount, target))
        cur.execute('INSERT INTO topups (user_id, amount) VALUES (?,?)', (target, amount))
        db.commit()
        flash(f'Topup sukses ke {user["username"]} (+{amount} diamonds)')
        return redirect(url_for('topup'))
    return render_template('topup.html')

# Game route: shows game screen and shop
@app.route('/game', methods=['GET', 'POST'])
def game():
    if 'user_id' not in session:
        return redirect('/login')

    db = get_db()
    user = db.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()

    if request.method == 'POST':
        action = request.form.get('action')

        # main batu-kertas-gunting
        if action == 'play':
            if user['energy'] > 0:
                import random
                moves = ['batu', 'kertas', 'gunting']
                player_move = request.form.get('move')
                computer_move = random.choice(moves)
                # tentukan hasil
                if player_move == computer_move:
                    result = 'Seri'
                elif (player_move == 'batu' and computer_move == 'gunting') or \
                     (player_move == 'kertas' and computer_move == 'batu') or \
                     (player_move == 'gunting' and computer_move == 'kertas'):
                    result = 'Menang'
                else:
                    result = 'Kalah'
                # kurangi energi
                db.execute("UPDATE users SET energy = energy - 1 WHERE id = ?", (user['id'],))
                db.execute("INSERT INTO matches (user_id, player_move, computer_move, result, ts) VALUES (?,?,?,?,datetime('now'))",
                           (user['id'], player_move, computer_move, result))
                db.commit()
                return redirect('/game')

        # beli energi pakai diamond
        if action == 'buy_energy':
            if user['diamonds'] >= 10:
                db.execute("UPDATE users SET diamonds = diamonds - 10, energy = energy + 1 WHERE id = ?", (user['id'],))
                db.commit()
            return redirect('/game')

    matches = db.execute('SELECT * FROM matches WHERE user_id = ? ORDER BY ts DESC LIMIT 10', (user['id'],)).fetchall()
    user = db.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()  # refresh
    return render_template('game.html', user=user, matches=matches)

def determine_result(a, b):
    if a == b: return 'draw'
    wins = { 'rock':'scissors', 'paper':'rock', 'scissors':'paper' }
    return 'win' if wins.get(a) == b else 'lose'

if __name__ == '__main__':
    # create DB if not exists
    if not os.path.exists(DB_PATH):
        with app.app_context():
            init_db()
    app.run(debug=True)
