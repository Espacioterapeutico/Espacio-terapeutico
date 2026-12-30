# -*- coding: utf-8 -*-
"""
Módulo de Autenticación, Seguridad y Administración General (routes_admin.py)
Encapsula Inicio de Sesión, Registro de Psicólogos, Gestión de Superadmin,
Restablecimiento de Contraseñas, Preguntas de Seguridad y Tickets de Soporte Técnico.
"""

import os
import re
import unicodedata
import json
import sqlite3
import datetime
import math
from functools import wraps
import io
import zipfile
from flask import Blueprint, request, jsonify, session, g, redirect, send_file, url_for
from werkzeug.security import generate_password_hash, check_password_hash

admin_bp = Blueprint('admin', __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FIREBASE_SA_FILE = os.path.join(BASE_DIR, 'firebase-service-account.json')

def get_db():
    """Obtiene la conexión a la base de datos desde el contexto global g de Flask."""
    db = getattr(g, '_database', None)
    if db is None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        db_path = os.path.join(base_dir, 'clinica.db')
        db = g._database = sqlite3.connect(db_path, timeout=30.0)
        db.row_factory = sqlite3.Row
    return db

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Por favor inicia sesión.'}), 401
        return f(*args, **kwargs)
    return decorated_function

def patient_login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'patient_id' not in session:
            return jsonify({'error': 'Sesión expirada o no iniciada.'}), 401
        return f(*args, **kwargs)
    return decorated_function

def sync_patient_to_firebase(patient_id):
    try:
        from app import sync_patient_to_firebase as _sync
        _sync(patient_id)
    except Exception as _e:
        print(f"[WARN] Error en sync_patient_to_firebase({patient_id}): {_e}")

def send_webpush_notification(*args, **kwargs):
    try:
        from app import send_webpush_notification as _send
        return _send(*args, **kwargs)
    except Exception as _e:
        print(f"[WARN] Error en send_webpush_notification: {_e}")

def send_welcome_credentials_email(*args, **kwargs):
    try:
        from app import send_welcome_credentials_email as _send
        return _send(*args, **kwargs)
    except Exception as _e:
        print(f"[WARN] Error en send_welcome_credentials_email: {_e}")

def check_is_superadmin():
    return session.get('role') in ['superadmin', 'admin']

# =============================================================================
# AUTENTICACIÓN EN 2 PASOS (2FA / TOTP — GOOGLE AUTHENTICATOR) EN PYTHON PURO
# =============================================================================
def ensure_2fa_columns(cursor, db=None):
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        cols = {c[1] for c in cursor.fetchall()}
        changed = False
        if 'totp_secret' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN totp_secret TEXT")
            changed = True
        if 'totp_enabled' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN totp_enabled INTEGER DEFAULT 0")
            changed = True
        if 'totp_backup_codes' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN totp_backup_codes TEXT")
            changed = True
        if changed and db is not None:
            db.commit()
    except Exception as _e2:
        print("[2FA] Error asegurando columnas:", _e2)

def _generate_totp_secret():
    import secrets, base64
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')

def _totp_code_at(secret_b32, counter):
    import hmac, hashlib, struct, base64
    clean = re.sub(r'\s+', '', (secret_b32 or '')).upper()
    pad_len = (-len(clean)) % 8
    key = base64.b32decode(clean + ('=' * pad_len), casefold=True)
    msg = struct.pack('>Q', int(counter))
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
    return f"{code_int:06d}"

def _verify_totp_code(secret_b32, code_raw, window=1):
    import time as _t, hmac
    code = re.sub(r'[^0-9]', '', str(code_raw or ''))
    if len(code) != 6 or not secret_b32:
        return False
    now_counter = int(_t.time() // 30)
    for delta in range(-window, window + 1):
        try:
            expected = _totp_code_at(secret_b32, now_counter + delta)
            if hmac.compare_digest(expected, code):
                return True
        except Exception:
            pass
    return False

def _generate_backup_codes(count=6):
    import secrets
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    codes = []
    for _ in range(count):
        p1 = ''.join(secrets.choice(alphabet) for _ in range(4))
        p2 = ''.join(secrets.choice(alphabet) for _ in range(4))
        codes.append(f"{p1}-{p2}")
    return codes

def _verify_and_consume_backup_code(cursor, db, user_id, raw_code, stored_json):
    code_clean = re.sub(r'[^A-Z0-9]', '', str(raw_code or '').upper())
    if len(code_clean) < 6 or not stored_json:
        return False
    try:
        hashes = json.loads(stored_json)
        if not isinstance(hashes, list):
            return False
    except Exception:
        return False
    formatted = f"{code_clean[:4]}-{code_clean[4:]}" if len(code_clean) == 8 else code_clean
    for idx, h in enumerate(hashes):
        if check_password_hash(h, formatted) or check_password_hash(h, code_clean):
            new_hashes = hashes[:idx] + hashes[idx + 1:]
            cursor.execute("UPDATE usuarios SET totp_backup_codes = ? WHERE id = ?", (json.dumps(new_hashes), user_id))
            db.commit()
            return True
    return False

@admin_bp.route('/api/account/2fa/status', methods=['GET'])
@login_required
def account_2fa_status():
    db = get_db()
    cursor = db.cursor()
    ensure_2fa_columns(cursor, db)
    uid = session.get('user_id')
    cursor.execute("SELECT totp_enabled, totp_backup_codes FROM usuarios WHERE id = ?", (uid,))
    r = cursor.fetchone()
    enabled = bool(r and r['totp_enabled'] == 1)
    rem = 0
    if r and r['totp_backup_codes']:
        try:
            rem = len(json.loads(r['totp_backup_codes']) or [])
        except Exception:
            rem = 0
    return jsonify({'enabled': enabled, 'backup_codes_remaining': rem})

@admin_bp.route('/api/account/2fa/setup', methods=['POST'])
@login_required
def account_2fa_setup():
    import urllib.parse
    db = get_db()
    cursor = db.cursor()
    ensure_2fa_columns(cursor, db)
    uid = session.get('user_id')
    cursor.execute("SELECT username, email FROM usuarios WHERE id = ?", (uid,))
    u = cursor.fetchone()
    label = (u['email'] if (u and u['email']) else (u['username'] if u else f"usuario_{uid}"))
    secret = _generate_totp_secret()
    session['pending_totp_secret'] = secret
    issuer = "Espacio Terapeutico"
    otpauth_uri = (
        f"otpauth://totp/{urllib.parse.quote(issuer)}:{urllib.parse.quote(label)}"
        f"?secret={secret}&issuer={urllib.parse.quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )
    return jsonify({
        'secret': secret,
        'otpauth_uri': otpauth_uri,
        'account_label': label
    })

@admin_bp.route('/api/account/2fa/enable', methods=['POST'])
@login_required
def account_2fa_enable():
    db = get_db()
    cursor = db.cursor()
    ensure_2fa_columns(cursor, db)
    uid = session.get('user_id')
    pending_secret = session.get('pending_totp_secret')
    if not pending_secret:
        return jsonify({'error': 'No hay una configuración 2FA pendiente. Inicia el proceso de nuevo.'}), 400
    data = request.json or {}
    code = (data.get('code') or '').strip()
    if not _verify_totp_code(pending_secret, code, window=1):
        return jsonify({'error': 'Código de 6 dígitos incorrecto. Verifica la hora de tu teléfono e inténtalo de nuevo.'}), 400

    backup_codes = _generate_backup_codes(6)
    backup_hashes = [generate_password_hash(c) for c in backup_codes]
    cursor.execute(
        "UPDATE usuarios SET totp_secret = ?, totp_enabled = 1, totp_backup_codes = ? WHERE id = ?",
        (pending_secret, json.dumps(backup_hashes), uid)
    )
    db.commit()
    session.pop('pending_totp_secret', None)
    return jsonify({
        'success': True,
        'message': '✅ Google Authenticator activado correctamente.',
        'backup_codes': backup_codes
    })

@admin_bp.route('/api/account/2fa/disable', methods=['POST'])
@login_required
def account_2fa_disable():
    db = get_db()
    cursor = db.cursor()
    ensure_2fa_columns(cursor, db)
    uid = session.get('user_id')
    data = request.json or {}
    pwd = (data.get('password') or '').strip()
    cursor.execute("SELECT password_hash FROM usuarios WHERE id = ?", (uid,))
    u = cursor.fetchone()
    if not u or not check_password_hash(u['password_hash'], pwd):
        return jsonify({'error': 'Contraseña actual incorrecta.'}), 403
    cursor.execute(
        "UPDATE usuarios SET totp_enabled = 0, totp_secret = NULL, totp_backup_codes = NULL WHERE id = ?",
        (uid,)
    )
    db.commit()
    return jsonify({'success': True, 'message': 'Verificación en 2 pasos desactivada.'})

@admin_bp.route('/api/superadmin/therapists/<int:user_id>/reset-2fa', methods=['POST'])
@login_required
def superadmin_reset_therapist_2fa(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    cursor = db.cursor()
    ensure_2fa_columns(cursor, db)
    cursor.execute(
        "UPDATE usuarios SET totp_enabled = 0, totp_secret = NULL, totp_backup_codes = NULL WHERE id = ?",
        (user_id,)
    )
    db.commit()
    return jsonify({'success': '✅ Verificación en 2 pasos restablecida para este profesional.'})

# =============================================================================
# BLOQUEO RÁPIDO DE PANTALLA TIPO BANCO (AUTO-LOCK + PIN + BIOMETRÍA OPCIONAL)
# =============================================================================
_app_lock_attempts = {}

def ensure_app_lock_columns(cursor, db=None):
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        cols = {c[1] for c in cursor.fetchall()}
        changed = False
        if 'app_lock_enabled' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN app_lock_enabled INTEGER DEFAULT 0")
            changed = True
        if 'app_lock_pin_hash' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN app_lock_pin_hash TEXT")
            changed = True
        if 'app_lock_minutes' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN app_lock_minutes INTEGER DEFAULT 15")
            changed = True
        if 'app_lock_biometric' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN app_lock_biometric INTEGER DEFAULT 0")
            changed = True
        if changed and db is not None:
            db.commit()
    except Exception as _eal:
        print("[APP_LOCK] Error asegurando columnas:", _eal)

@admin_bp.route('/api/account/app-lock/status', methods=['GET'])
@login_required
def account_app_lock_status():
    db = get_db()
    cursor = db.cursor()
    ensure_app_lock_columns(cursor, db)
    uid = session.get('user_id')
    cursor.execute("SELECT app_lock_enabled, app_lock_minutes, app_lock_biometric, app_lock_pin_hash FROM usuarios WHERE id = ?", (uid,))
    r = cursor.fetchone()
    return jsonify({
        'enabled': bool(r and r['app_lock_enabled'] == 1 and r['app_lock_pin_hash']),
        'minutes': int(r['app_lock_minutes']) if (r and r['app_lock_minutes'] is not None) else 15,
        'biometric': bool(r and r['app_lock_biometric'] == 1),
        'has_pin': bool(r and r['app_lock_pin_hash'])
    })

@admin_bp.route('/api/account/app-lock/security-questions', methods=['GET'])
@login_required
def account_app_lock_security_questions():
    db = get_db()
    cursor = db.cursor()
    uid = session.get('user_id')
    cursor.execute("SELECT pregunta_seguridad_1, pregunta_seguridad_2 FROM usuarios WHERE id = ?", (uid,))
    r = cursor.fetchone()
    p1 = (r['pregunta_seguridad_1'] if r else None) or ''
    p2 = (r['pregunta_seguridad_2'] if r else None) or ''
    return jsonify({
        'has_questions': bool(p1.strip() and p2.strip()),
        'pregunta_1': p1,
        'pregunta_2': p2
    })

@admin_bp.route('/api/account/app-lock/save', methods=['POST'])
@login_required
def account_app_lock_save():
    db = get_db()
    cursor = db.cursor()
    ensure_app_lock_columns(cursor, db)
    uid = session.get('user_id')
    data = request.json or {}
    enabled = 1 if data.get('enabled') else 0
    try:
        minutes = int(data.get('minutes', 15))
        if minutes not in (0, 5, 10, 15, 30, 60):
            minutes = 15
    except Exception:
        minutes = 15
    biometric = 1 if data.get('biometric') else 0
    pin = re.sub(r'[^0-9]', '', str(data.get('pin') or ''))

    cursor.execute("""
        SELECT app_lock_pin_hash, app_lock_enabled, password_hash,
               respuesta_seguridad_1_hash, respuesta_seguridad_2_hash
        FROM usuarios WHERE id = ?
    """, (uid,))
    r = cursor.fetchone()
    existing_hash = (r['app_lock_pin_hash'] if r else None) or ''
    was_enabled = bool(r and r['app_lock_enabled'] == 1 and existing_hash)

    # Si ya tenía un PIN configurado y está intentando cambiar el PIN o desactivar el bloqueo,
    # exigir verificación previa (huella verificada, PIN actual, preguntas de seguridad o contraseña).
    is_changing_pin = bool(existing_hash and pin)
    is_disabling = bool(was_enabled and not enabled)
    if is_changing_pin or is_disabling:
        verified = False
        if data.get('biometric_verified') is True:
            verified = True
        elif data.get('current_pin'):
            c_pin = re.sub(r'[^0-9]', '', str(data.get('current_pin') or ''))
            if c_pin and check_password_hash(existing_hash, c_pin):
                verified = True
        elif data.get('respuesta_1') is not None and data.get('respuesta_2') is not None:
            r1 = (data.get('respuesta_1') or '').strip().lower()
            r2 = (data.get('respuesta_2') or '').strip().lower()
            h1 = (r['respuesta_seguridad_1_hash'] if r else None) or ''
            h2 = (r['respuesta_seguridad_2_hash'] if r else None) or ''
            if h1 and h2 and check_password_hash(h1, r1) and check_password_hash(h2, r2):
                verified = True
        elif data.get('account_password'):
            if r and r['password_hash'] and check_password_hash(r['password_hash'], str(data.get('account_password'))):
                verified = True

        if not verified:
            return jsonify({
                'error': 'Para cambiar el PIN o desactivar el bloqueo debes verificar tu identidad (Huella/FaceID, PIN actual o Preguntas de Seguridad).',
                'requires_pin_verification': True
            }), 403

    if enabled:
        if pin:
            if len(pin) < 4 or len(pin) > 6:
                return jsonify({'error': 'El PIN debe tener entre 4 y 6 dígitos numéricos.'}), 400
            pin_hash = generate_password_hash(pin)
        elif existing_hash:
            pin_hash = existing_hash
        else:
            return jsonify({'error': 'Debes crear un PIN de 4 a 6 dígitos para activar el bloqueo.'}), 400
    else:
        pin_hash = existing_hash

    cursor.execute("""
        UPDATE usuarios
        SET app_lock_enabled = ?, app_lock_pin_hash = ?, app_lock_minutes = ?, app_lock_biometric = ?
        WHERE id = ?
    """, (enabled, pin_hash, minutes, biometric, uid))
    db.commit()
    return jsonify({
        'success': True,
        'enabled': bool(enabled),
        'minutes': minutes,
        'biometric': bool(biometric),
        'has_pin': bool(pin_hash),
        'message': '🛡️ Bloqueo rápido de pantalla guardado correctamente.' if enabled else 'Bloqueo rápido desactivado.'
    })

@admin_bp.route('/api/account/app-lock/verify', methods=['POST'])
@login_required
def account_app_lock_verify():
    import time as _t
    uid = session.get('user_id')
    now_ts = _t.time()
    st = _app_lock_attempts.get(uid, {'count': 0, 'locked_until': 0})
    if st.get('locked_until', 0) > now_ts:
        mins = max(1, int((st['locked_until'] - now_ts + 59) // 60))
        return jsonify({'error': f'Demasiados intentos. Espera {mins} min o cierra sesión para entrar con tu contraseña.'}), 429

    db = get_db()
    cursor = db.cursor()
    ensure_app_lock_columns(cursor, db)
    cursor.execute("SELECT app_lock_pin_hash FROM usuarios WHERE id = ?", (uid,))
    r = cursor.fetchone()
    if not r or not r['app_lock_pin_hash']:
        return jsonify({'success': True})

    data = request.json or {}
    pin = re.sub(r'[^0-9]', '', str(data.get('pin') or ''))
    if pin and check_password_hash(r['app_lock_pin_hash'], pin):
        _app_lock_attempts.pop(uid, None)
        return jsonify({'success': True})

    new_cnt = int(st.get('count', 0)) + 1
    if new_cnt >= 5:
        _app_lock_attempts[uid] = {'count': 0, 'locked_until': now_ts + 300}
        return jsonify({'error': 'PIN incorrecto. Bloqueado por 5 minutos (puedes cerrar sesión y entrar con tu contraseña).'}), 429
    _app_lock_attempts[uid] = {'count': new_cnt, 'locked_until': 0}
    return jsonify({'error': f'PIN incorrecto. Te quedan {5 - new_cnt} intento(s).'}), 403

# =============================================================================
# CANDADO DE CLAVE SECUNDARIA PARA SUPERADMIN (Doble Capa + Anti Fuerza Bruta)
# =============================================================================
_sa_pin_attempts = {}  # { user_id: { 'count': int, 'locked_until': float } }

def _get_superadmin_pin_hash(cursor):
    try:
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'superadmin_pin_hash'")
        r = cursor.fetchone()
        return (r['valor'] if (r and hasattr(r, 'keys')) else (r[0] if r else None)) or ''
    except Exception:
        return ''

@admin_bp.route('/api/superadmin/pin-status', methods=['GET'])
@login_required
def superadmin_pin_status():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    cursor = db.cursor()
    pin_hash = _get_superadmin_pin_hash(cursor)
    uid = session.get('user_id')
    import time as _t
    st = _sa_pin_attempts.get(uid, {})
    rem = max(0, int((st.get('locked_until', 0) or 0) - _t.time()))
    return jsonify({
        'configured': bool(pin_hash),
        'unlocked': bool(session.get('superadmin_unlocked')),
        'locked_remaining_sec': rem
    })

@admin_bp.route('/api/superadmin/pin-setup', methods=['POST'])
@login_required
def superadmin_pin_setup():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    cursor = db.cursor()
    if _get_superadmin_pin_hash(cursor):
        return jsonify({'error': 'Ya existe una clave de SuperAdmin configurada. Usa la opción de cambiar clave.'}), 400
    data = request.json or {}
    pin = (data.get('pin') or '').strip()
    confirm = (data.get('confirm') or '').strip()
    if len(pin) < 6:
        return jsonify({'error': 'La clave de SuperAdmin debe tener al menos 6 caracteres.'}), 400
    if pin != confirm:
        return jsonify({'error': 'Las claves no coinciden.'}), 400
    cursor.execute(
        "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('superadmin_pin_hash', ?)",
        (generate_password_hash(pin),)
    )
    db.commit()
    session['superadmin_unlocked'] = True
    return jsonify({'success': '🔐 Clave de SuperAdmin configurada y panel desbloqueado.'})

@admin_bp.route('/api/superadmin/pin-unlock', methods=['POST'])
@login_required
def superadmin_pin_unlock():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    import time as _t
    uid = session.get('user_id')
    now_ts = _t.time()
    st = _sa_pin_attempts.get(uid, {'count': 0, 'locked_until': 0})
    if st.get('locked_until', 0) > now_ts:
        mins = max(1, int((st['locked_until'] - now_ts + 59) // 60))
        return jsonify({'error': f'Demasiados intentos fallidos. Intenta de nuevo en {mins} minuto(s).'}), 429

    db = get_db()
    cursor = db.cursor()
    pin_hash = _get_superadmin_pin_hash(cursor)
    if not pin_hash:
        return jsonify({'error': 'Aún no has creado una clave de SuperAdmin.', 'needs_setup': True}), 400

    data = request.json or {}
    pin = (data.get('pin') or '').strip()
    if pin and check_password_hash(pin_hash, pin):
        _sa_pin_attempts.pop(uid, None)
        session['superadmin_unlocked'] = True
        return jsonify({'success': True, 'unlocked': True})

    new_cnt = int(st.get('count', 0)) + 1
    if new_cnt >= 5:
        _sa_pin_attempts[uid] = {'count': 0, 'locked_until': now_ts + 300}
        return jsonify({'error': 'Clave incorrecta. Acceso bloqueado temporalmente por 5 minutos.'}), 429
    _sa_pin_attempts[uid] = {'count': new_cnt, 'locked_until': 0}
    return jsonify({'error': f'Clave de SuperAdmin incorrecta. Te quedan {5 - new_cnt} intento(s).'}), 403

@admin_bp.route('/api/superadmin/pin-lock', methods=['POST'])
@login_required
def superadmin_pin_lock():
    session.pop('superadmin_unlocked', None)
    return jsonify({'success': True, 'unlocked': False})

@admin_bp.route('/api/superadmin/pin-change', methods=['POST'])
@login_required
def superadmin_pin_change():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    if not session.get('superadmin_unlocked'):
        return jsonify({'error': 'Debes desbloquear SuperAdmin primero.', 'superadmin_locked': True}), 403
    db = get_db()
    cursor = db.cursor()
    pin_hash = _get_superadmin_pin_hash(cursor)
    data = request.json or {}
    current_pin = (data.get('current_pin') or '').strip()
    new_pin = (data.get('new_pin') or '').strip()
    confirm_pin = (data.get('confirm_pin') or '').strip()
    if pin_hash and not check_password_hash(pin_hash, current_pin):
        return jsonify({'error': 'La clave actual de SuperAdmin es incorrecta.'}), 403
    if len(new_pin) < 6:
        return jsonify({'error': 'La nueva clave debe tener al menos 6 caracteres.'}), 400
    if new_pin != confirm_pin:
        return jsonify({'error': 'La confirmación de la nueva clave no coincide.'}), 400
    cursor.execute(
        "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('superadmin_pin_hash', ?)",
        (generate_password_hash(new_pin),)
    )
    db.commit()
    return jsonify({'success': '🔑 Clave de SuperAdmin actualizada correctamente.'})

def is_user_subscription_expired(cursor, user_id):
    """
    Verifica si la suscripción o período de prueba de un psicólogo ha finalizado.
    Los administradores y superadministradores nunca expiran.
    Retorna True si está en modo solo lectura (vencido), False si está activo/vigente.
    """
    if not user_id:
        return False
    try:
        cursor.execute("SELECT id, role, suscripcion_paga, fecha_expiracion_prueba FROM usuarios WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            return False
        u = dict(row)
        if u.get('role') in ('admin', 'superadmin'):
            return False
        if u.get('role') != 'psicologo':
            return False

        expiry_str = u.get('fecha_expiracion_prueba')
        if not expiry_str:
            # Sin fecha de expiración registrada: si no es suscripción paga, está expirado
            return int(u.get('suscripcion_paga') or 0) != 1

        try:
            if 'T' in expiry_str:
                exp_dt = datetime.datetime.fromisoformat(expiry_str)
            elif len(expiry_str) == 10:
                exp_dt = datetime.datetime.strptime(expiry_str, "%Y-%m-%d")
            else:
                exp_dt = datetime.datetime.strptime(expiry_str[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            return False

        return datetime.datetime.now() > exp_dt
    except Exception as e:
        print(f"Error checking subscription expiration for user {user_id}: {e}")
        return False

# --- AUTENTICACIÓN Y SESIONES ---

@admin_bp.route('/api/register-admin', methods=['POST'])
def register_admin():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT COUNT(id) FROM usuarios")
    user_count = cursor.fetchone()[0] or 0
    if user_count > 0:
        if not session.get('user_id') or session.get('role') not in ('superadmin', 'admin'):
            return jsonify({'error': 'El registro inicial de administrador está deshabilitado.'}), 403

    data = request.json or {}
    username = data.get('username')
    password = data.get('password')
    
    if not username or not password:
        return jsonify({'error': 'Usuario y contraseña son requeridos.'}), 400
        
    cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    if cursor.fetchone():
        return jsonify({'error': 'El nombre de usuario ya está registrado.'}), 400
        
    password_hash = generate_password_hash(password)
    
    user_role = 'superadmin' if user_count == 0 else 'psicologo'
    user_activo = 1 if user_role == 'superadmin' else 0
    
    try:
        cursor.execute("""
            INSERT INTO usuarios (username, password_hash, nombres, apellidos, role, activo)
            VALUES (?, ?, 'Administrador', 'General', ?, ?)
        """, (username, password_hash, user_role, user_activo))
        db.commit()
        return jsonify({'success': f'Usuario {user_role} creado con éxito.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al registrar administrador: {str(e)}'}), 500

@admin_bp.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.json or {}
        username = (data.get('username') or '').strip()
        password = (data.get('password') or '').strip()
        
        if not username or not password:
            return jsonify({'error': 'Usuario y contraseña son requeridos.'}), 400
            
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT * FROM usuarios WHERE LOWER(username) = ? OR (email IS NOT NULL AND email != '' AND LOWER(email) = ?)", (username.lower(), username.lower()))
        user = cursor.fetchone()
        
        if user and check_password_hash(user['password_hash'], password):
            u_dict = dict(user)
            
            # Si el psicólogo no está activo (activo == 0), no permitir inicio de sesión
            if user['role'] == 'psicologo' and user['activo'] == 0:
                is_pending = not user['fecha_expiracion_prueba']
                if is_pending:
                    msg = "Tu cuenta se encuentra en proceso de validación y aprobación por la administración de Espacio Terapéutico. Te notificaremos por correo electrónico una vez sea aprobada."
                else:
                    msg = "Tu cuenta se encuentra inactiva o suspendida. Por favor, comunícate con la administración para más información."
                return jsonify({'error': msg, 'pending_approval': is_pending, 'inactive': not is_pending}), 403
            
            # Verificar si el usuario tiene 2FA (Google Authenticator) activo
            if u_dict.get('totp_enabled') == 1 and u_dict.get('totp_secret'):
                totp_code = (data.get('totp_code') or '').strip()
                if not totp_code:
                    return jsonify({
                        'requires_2fa': True,
                        'message': 'Ingresa el código de 6 dígitos de Google Authenticator (o un código de respaldo).'
                    }), 200
                valid_2fa = _verify_totp_code(u_dict['totp_secret'], totp_code, window=1)
                if not valid_2fa:
                    valid_2fa = _verify_and_consume_backup_code(
                        cursor, db, user['id'], totp_code, u_dict.get('totp_backup_codes')
                    )
                if not valid_2fa:
                    return jsonify({
                        'error': 'Código de verificación incorrecto o expirado.',
                        'requires_2fa': True
                    }), 401

            # Verificar si la suscripción o prueba ha expirado para psicólogos
            # NO bloqueamos el login ni desactivamos la cuenta (activo=0); permitimos acceso en modo solo lectura
            is_sub_expired = False
            if user['role'] == 'psicologo':
                is_sub_expired = is_user_subscription_expired(cursor, user['id'])
                        
            session.permanent = True
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            session['activo'] = user['activo']

            # Registrar última conexión inmediata al iniciar sesión
            try:
                cursor.execute("PRAGMA table_info(usuarios)")
                _u_cols = [c[1] for c in cursor.fetchall()]
                if 'ultimo_acceso' not in _u_cols:
                    cursor.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
                try:
                    import zoneinfo as _zi
                    _now_local = datetime.datetime.now(_zi.ZoneInfo("America/Caracas"))
                except Exception:
                    _now_local = datetime.datetime.utcnow() - datetime.timedelta(hours=4)
                cursor.execute("UPDATE usuarios SET ultimo_acceso = ? WHERE id = ?", (_now_local.strftime('%Y-%m-%d %H:%M:%S'), user['id']))
                db.commit()
            except Exception as _ua_err:
                print("[LOGIN] Error registrando ultimo_acceso:", _ua_err)

            # Auto-vincular token FCM del dispositivo al usuario recién autenticado
            fcm_tok = (data.get('fcm_token') or '').strip()
            dev_id = (data.get('device_id') or '').strip()
            if fcm_tok and len(fcm_tok) > 10:
                try:
                    cursor.execute("DELETE FROM fcm_subscriptions WHERE token = ?", (fcm_tok,))
                    if dev_id:
                        cursor.execute("DELETE FROM fcm_subscriptions WHERE user_id = ? AND device_id = ?", (user['id'], dev_id))
                    cursor.execute("""
                        INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                        VALUES (?, NULL, ?, ?, ?, ?)
                    """, (user['id'], fcm_tok, dev_id or None, (request.headers.get('User-Agent') or '')[:150], datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                    db.commit()
                except Exception as _ex_fcm:
                    print("Error auto-vinculando FCM en login:", _ex_fcm)
            elif dev_id:
                try:
                    cursor.execute("""
                        UPDATE fcm_subscriptions 
                        SET user_id = ?, patient_id = NULL, actualizado_en = ?
                        WHERE device_id = ? AND user_id IS NULL
                    """, (user['id'], datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), dev_id))
                    db.commit()
                except Exception as _ex_fcm2:
                    print("Error vinculando device_id anonimo en login:", _ex_fcm2)

            u_dict = dict(user)
            return jsonify({
                'success': 'Inicio de sesión correcto.',
                'username': username,
                'nombres': u_dict.get('nombres') or '',
                'apellidos': u_dict.get('apellidos') or '',
                'prefijo_profesional': u_dict.get('prefijo_profesional') or 'Psic.',
                'especialidad_profesional': u_dict.get('especialidad_profesional') or 'Psicología',
                'role': user['role'],
                'activo': user['activo'],
                'aviso_pago': u_dict.get('aviso_pago', 0),
                'user_id': user['id'],
                'primer_inicio': u_dict.get('primer_inicio', 1) if u_dict.get('primer_inicio') is not None else 1,
                'suscripcion_paga': u_dict.get('suscripcion_paga', 0),
                'fecha_expiracion_prueba': u_dict.get('fecha_expiracion_prueba', ''),
                'suscripcion_expirada': is_sub_expired,
                'bloqueos': {
                    'registro': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_registro', 0),
                    'registro_rapido': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_registro_rapido', 0),
                    'evoluciones': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_evoluciones', 0),
                    'finanzas': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_finanzas', 0),
                    'agenda': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_agenda', 0),
                    'mensajes': 0 if user['role'] == 'admin' else u_dict.get('bloqueo_mensajes', 0),
                    'pizarra': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_pizarra') or 0),
                    'herramientas': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_herramientas') or 0),
                    'confirmaciones': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_confirmaciones') or 0),
                    'examen_mental': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_examen_mental') or 0),
                    'tests': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_tests') or 0),
                    'recursos': 0 if user['role'] == 'admin' else (u_dict.get('bloqueo_recursos') or 0),
                    'talleres': 0 if user['role'] in ('admin', 'superadmin') else (1 if u_dict.get('bloqueo_talleres') is None else int(u_dict.get('bloqueo_talleres')))
                }
            })
        
        return jsonify({'error': 'Credenciales inválidas.'}), 401
    except Exception as e:
        return jsonify({'error': f'Error en el servidor al iniciar sesión: {str(e)}'}), 500

@admin_bp.route('/logout', methods=['GET', 'POST'])
@admin_bp.route('/api/logout', methods=['GET', 'POST'])
def logout():
    from flask import make_response, current_app
    session.clear()
    session.modified = True
    cookie_name = current_app.config.get('SESSION_COOKIE_NAME', 'session')
    if request.method == 'GET':
        resp = make_response(redirect('/login?logged_out=1'))
    else:
        resp = make_response(jsonify({'success': 'Sesión cerrada exitosamente.'}))
    resp.delete_cookie(cookie_name, path='/')
    resp.set_cookie(cookie_name, '', expires=0, max_age=0, path='/')
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    return resp

@admin_bp.route('/api/check-username-role', methods=['GET'])
def check_username_role():
    username = request.args.get('username', '').strip()
    if not username:
        return jsonify({'error': 'Nombre de usuario requerido.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    if cursor.fetchone():
        return jsonify({'role': 'psicologo'})
        
    cursor.execute("SELECT id FROM pacientes WHERE LOWER(username) = ? OR cedula = ?", (username.lower(), username))
    if cursor.fetchone():
        return jsonify({'role': 'paciente'})
        
    return jsonify({'error': 'Usuario no encontrado.'}), 404

@admin_bp.route('/api/check-session', methods=['GET'])
def check_session():
    if 'user_id' in session:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT * FROM usuarios WHERE id = ?", (session['user_id'],))
        row = cursor.fetchone()
        r_dict = dict(row) if row else {}

        is_sub_expired = False
        if r_dict.get('role') == 'psicologo':
            is_sub_expired = is_user_subscription_expired(cursor, session['user_id'])

        return jsonify({
            'authenticated': True,
            'logged_in': True,
            'user_type': 'therapist',
            'user_id': session['user_id'],
            'username': session.get('username'),
            'nombres': r_dict.get('nombres') or '',
            'apellidos': r_dict.get('apellidos') or '',
            'prefijo_profesional': r_dict.get('prefijo_profesional') or 'Psic.',
            'especialidad_profesional': r_dict.get('especialidad_profesional') or 'Psicología',
            'role': r_dict.get('role', 'psicologo'),
            'activo': r_dict.get('activo', 1),
            'aviso_pago': r_dict.get('aviso_pago', 0),
            'primer_inicio': r_dict.get('primer_inicio', 1) if r_dict.get('primer_inicio') is not None else 1,
            'suscripcion_paga': r_dict.get('suscripcion_paga', 0),
            'fecha_expiracion_prueba': r_dict.get('fecha_expiracion_prueba', ''),
            'suscripcion_expirada': is_sub_expired,
            'bloqueos': {
                'registro': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_registro', 0),
                'registro_rapido': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_registro_rapido', 0),
                'evoluciones': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_evoluciones', 0),
                'finanzas': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_finanzas', 0),
                'agenda': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_agenda', 0),
                'mensajes': 0 if r_dict.get('role') == 'admin' else r_dict.get('bloqueo_mensajes', 0),
                'pizarra': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_pizarra') or 0),
                'herramientas': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_herramientas') or 0),
                'confirmaciones': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_confirmaciones') or 0),
                'examen_mental': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_examen_mental') or 0),
                'tests': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_tests') or 0),
                'recursos': 0 if r_dict.get('role') == 'admin' else (r_dict.get('bloqueo_recursos') or 0),
                'talleres': 0 if r_dict.get('role') in ('admin', 'superadmin') else (1 if r_dict.get('bloqueo_talleres') is None else int(r_dict.get('bloqueo_talleres')))
            }
        })
    elif 'patient_id' in session:
        return jsonify({
            'authenticated': True,
            'logged_in': True,
            'user_type': 'patient',
            'patient_id': session['patient_id'],
            'username': session.get('patient_username')
        })
    else:
        return jsonify({'authenticated': False}), 401

# =========================================================================
# AUTENTICACIÓN OFICIAL CON GOOGLE (GOOGLE SIGN-IN)
# =========================================================================

GOOGLE_OAUTH_CLIENT_ID = "437385369836-o0c7iesscvdj38obve2qi4itk5g0ongh.apps.googleusercontent.com"

def verify_google_id_token(credential_jwt):
    """Verifica el token JWT de Google de forma dual: biblioteca google.oauth2 o endpoint oficial tokeninfo."""
    if not credential_jwt:
        return None
    try:
        from google.oauth2 import id_token
        from google.auth.transport import requests as google_requests
        id_info = id_token.verify_oauth2_token(credential_jwt, google_requests.Request(), GOOGLE_OAUTH_CLIENT_ID)
        return id_info
    except Exception as e_lib:
        print("[Google Auth] Verificación local con id_token falló, consultando tokeninfo de Google:", e_lib, flush=True)
        try:
            import requests
            resp = requests.get(f"https://oauth2.googleapis.com/tokeninfo?id_token={credential_jwt}", timeout=10)
            if resp.ok:
                data = resp.json()
                aud = data.get('aud', '')
                if aud == GOOGLE_OAUTH_CLIENT_ID or aud.startswith('437385369836'):
                    return data
        except Exception as e_net:
            print("[Google Auth] Error en tokeninfo endpoint:", e_net, flush=True)
        return None

@admin_bp.route('/api/auth/google', methods=['POST'])
def auth_google():
    data = request.json or {}
    credential = data.get('credential')
    if not credential:
        return jsonify({'error': 'Token de credencial de Google ausente.'}), 400
        
    id_info = verify_google_id_token(credential)
    if not id_info or not id_info.get('email'):
        return jsonify({'error': 'Token de Google inválido o expirado. Por favor, intenta de nuevo.'}), 401
        
    email = id_info['email'].strip().lower()
    email_verified = id_info.get('email_verified', False)
    if str(email_verified).lower() not in ['true', '1']:
        return jsonify({'error': 'El correo de Google no está verificado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    
    # 1. Buscar en psicólogos / administradores (usuarios)
    cursor.execute("SELECT * FROM usuarios WHERE LOWER(email) = ?", (email,))
    user = cursor.fetchone()
    if user:
        u_dict = dict(user)
        if u_dict.get('activo', 1) == 0:
            is_pending = not u_dict.get('fecha_expiracion_prueba')
            if is_pending:
                msg = "Tu cuenta se encuentra en proceso de validación y aprobación por la administración de Espacio Terapéutico. Te notificaremos por correo electrónico una vez sea aprobada."
            else:
                msg = "Tu cuenta se encuentra inactiva o suspendida. Por favor, comunícate con la administración para más información."
            return jsonify({'status': 'error', 'error': msg, 'pending_approval': is_pending}), 403
            
        is_sub_expired = False
        if u_dict['role'] == 'psicologo':
            is_sub_expired = is_user_subscription_expired(cursor, u_dict['id'])
            
        session.clear()
        session.permanent = True
        session['user_id'] = u_dict['id']
        session['username'] = u_dict['username']
        session['role'] = u_dict['role']
        session['activo'] = u_dict['activo']
        session['google_auth'] = True
        
        return jsonify({
            'status': 'success',
            'role': u_dict['role'],
            'username': u_dict['username'],
            'user_id': u_dict['id'],
            'activo': u_dict.get('activo', 1),
            'nombres': u_dict.get('nombres', ''),
            'apellidos': u_dict.get('apellidos', ''),
            'primer_inicio': u_dict.get('primer_inicio', 1) if u_dict.get('primer_inicio') is not None else 1,
            'suscripcion_paga': u_dict.get('suscripcion_paga', 0),
            'fecha_expiracion_prueba': u_dict.get('fecha_expiracion_prueba', ''),
            'suscripcion_expirada': is_sub_expired,
            'bloqueos': {
                'registro': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_registro', 0),
                'registro_rapido': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_registro_rapido', 0),
                'evoluciones': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_evoluciones', 0),
                'finanzas': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_finanzas', 0),
                'agenda': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_agenda', 0),
                'mensajes': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_mensajes', 0),
                'pizarra': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_pizarra') or 0),
                'herramientas': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_herramientas') or 0),
                'confirmaciones': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_confirmaciones') or 0),
                'examen_mental': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_examen_mental') or 0),
                'tests': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_tests') or 0),
                'recursos': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_recursos') or 0),
                'talleres': 0 if u_dict['role'] in ('admin', 'superadmin') else (1 if u_dict.get('bloqueo_talleres') is None else int(u_dict.get('bloqueo_talleres')))
            }
        })
        
    # 2. Buscar en pacientes
    cursor.execute("SELECT * FROM pacientes WHERE LOWER(email) = ?", (email,))
    patient = cursor.fetchone()
    if patient:
        p_dict = dict(patient)
        session.clear()
        session.permanent = True
        session['patient_id'] = p_dict['id']
        session['patient_username'] = p_dict.get('username') or p_dict.get('cedula')
        session['role'] = 'paciente'
        session['google_auth'] = True
        
        full_name = f"{p_dict.get('nombres', '')} {p_dict.get('apellidos', '')}".strip() or p_dict.get('username') or p_dict.get('cedula')
        return jsonify({
            'status': 'success',
            'role': 'paciente',
            'patient_id': p_dict['id'],
            'username': full_name
        })
        
    # 3. No vinculado aún
    return jsonify({
        'status': 'account_not_linked',
        'google_email': email,
        'google_name': id_info.get('name', ''),
        'message': f'La cuenta de Google ({email}) no está vinculada aún a ningún usuario o consultante registrado.'
    })

@admin_bp.route('/api/auth/google/link', methods=['POST'])
def auth_google_link():
    data = request.json or {}
    credential = data.get('credential')
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '').strip()
    
    if not credential or not username or not password:
        return jsonify({'error': 'Credencial de Google, usuario y contraseña son requeridos.'}), 400
        
    id_info = verify_google_id_token(credential)
    if not id_info or not id_info.get('email'):
        return jsonify({'error': 'Token de Google inválido o expirado.'}), 401
        
    email = id_info['email'].strip().lower()
    
    db = get_db()
    cursor = db.cursor()
    
    # 1. Probar vinculación con usuario terapeuta/admin
    cursor.execute("SELECT * FROM usuarios WHERE LOWER(username) = LOWER(?) OR (email IS NOT NULL AND email != '' AND LOWER(email) = LOWER(?))", (username, username))
    user = cursor.fetchone()
    if user:
        u_dict = dict(user)
        if check_password_hash(u_dict['password_hash'], password) or u_dict['password_hash'] == password:
            cursor.execute("UPDATE usuarios SET email = ? WHERE id = ?", (email, u_dict['id']))
            db.commit()
            
            is_sub_expired = False
            if u_dict['role'] == 'psicologo':
                is_sub_expired = is_user_subscription_expired(cursor, u_dict['id'])
                
            session.clear()
            session.permanent = True
            session['user_id'] = u_dict['id']
            session['username'] = u_dict['username']
            session['role'] = u_dict['role']
            session['activo'] = u_dict['activo']
            session['google_auth'] = True
            
            return jsonify({
                'status': 'success',
                'linked': True,
                'role': u_dict['role'],
                'username': u_dict['username'],
                'user_id': u_dict['id'],
                'activo': u_dict.get('activo', 1),
                'nombres': u_dict.get('nombres', ''),
                'apellidos': u_dict.get('apellidos', ''),
                'primer_inicio': u_dict.get('primer_inicio', 1) if u_dict.get('primer_inicio') is not None else 1,
                'suscripcion_paga': u_dict.get('suscripcion_paga', 0),
                'fecha_expiracion_prueba': u_dict.get('fecha_expiracion_prueba', ''),
                'suscripcion_expirada': is_sub_expired,
                'bloqueos': {
                    'registro': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_registro', 0),
                    'registro_rapido': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_registro_rapido', 0),
                    'evoluciones': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_evoluciones', 0),
                    'finanzas': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_finanzas', 0),
                    'agenda': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_agenda', 0),
                    'mensajes': 0 if u_dict['role'] == 'admin' else u_dict.get('bloqueo_mensajes', 0),
                    'pizarra': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_pizarra') or 0),
                    'herramientas': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_herramientas') or 0),
                    'confirmaciones': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_confirmaciones') or 0),
                    'examen_mental': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_examen_mental') or 0),
                    'tests': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_tests') or 0),
                    'recursos': 0 if u_dict['role'] == 'admin' else (u_dict.get('bloqueo_recursos') or 0),
                    'talleres': 0 if u_dict['role'] in ('admin', 'superadmin') else (1 if u_dict.get('bloqueo_talleres') is None else int(u_dict.get('bloqueo_talleres')))
                }
            })
        else:
            return jsonify({'error': 'Contraseña incorrecta para el usuario indicado.'}), 401
            
    # 2. Probar vinculación con paciente
    from routes_pacientes import clean_digits_only
    cursor.execute("SELECT * FROM pacientes WHERE LOWER(username) = ? OR cedula = ?", (username.lower(), username))
    patient = cursor.fetchone()
    if not patient:
        digits = clean_digits_only(username)
        if digits:
            cursor.execute("""
                SELECT * FROM pacientes 
                WHERE REPLACE(REPLACE(REPLACE(REPLACE(cedula, 'V-', ''), 'E-', ''), '.', ''), ' ', '') = ?
            """, (digits,))
            patient = cursor.fetchone()
            
    if patient:
        p_dict = dict(patient)
        is_valid_pwd = False
        if not p_dict['password_hash']:
            pwd_lower = password.strip().lower()
            ced_lower = (p_dict['cedula'] or '').strip().lower()
            usr_lower = (p_dict['username'] or '').strip().lower()
            clean_pwd = clean_digits_only(password)
            clean_ced = clean_digits_only(p_dict['cedula'])
            clean_usr = clean_digits_only(p_dict['username'])
            is_valid_pwd = (
                pwd_lower == ced_lower or 
                pwd_lower == usr_lower or 
                (clean_pwd != '' and clean_pwd == clean_ced) or 
                (clean_pwd != '' and clean_pwd == clean_usr)
            )
        else:
            is_valid_pwd = check_password_hash(p_dict['password_hash'], password)
            
        if is_valid_pwd:
            cursor.execute("UPDATE pacientes SET email = ? WHERE id = ?", (email, p_dict['id']))
            db.commit()
            
            session.clear()
            session.permanent = True
            session['patient_id'] = p_dict['id']
            session['patient_username'] = p_dict.get('username') or p_dict.get('cedula')
            session['role'] = 'paciente'
            session['google_auth'] = True
            
            full_name = f"{p_dict.get('nombres', '')} {p_dict.get('apellidos', '')}".strip() or p_dict.get('username') or p_dict.get('cedula')
            return jsonify({
                'status': 'success',
                'linked': True,
                'role': 'paciente',
                'patient_id': p_dict['id'],
                'username': full_name
            })
        else:
            return jsonify({'error': 'Contraseña o PIN incorrecto para este consultante.'}), 401
            
    return jsonify({'error': 'No encontramos ninguna cuenta con ese nombre de usuario o cédula.'}), 404

# --- RECUPERACIÓN Y CAMBIO DE CONTRASEÑAS ---

@admin_bp.route('/api/auth/get-security-questions', methods=['POST'])
def get_security_questions():
    data = request.json or {}
    username = (data.get('username') or '').strip()
    
    if not username:
        return jsonify({'error': 'Usuario es requerido.'}), 400
        
    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT pregunta_seguridad_1, pregunta_seguridad_2 FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    user_row = cursor.fetchone()

    if user_row and user_row['pregunta_seguridad_1'] and user_row['pregunta_seguridad_2']:
        return jsonify({
            'found': True,
            'pregunta_1': user_row['pregunta_seguridad_1'],
            'pregunta_2': user_row['pregunta_seguridad_2']
        })

    cursor.execute("SELECT pregunta_seguridad_1, pregunta_seguridad_2 FROM pacientes WHERE LOWER(username) = ? OR cedula = ?", (username.lower(), username))
    patient_row = cursor.fetchone()

    if patient_row and patient_row['pregunta_seguridad_1'] and patient_row['pregunta_seguridad_2']:
        return jsonify({
            'found': True,
            'pregunta_1': patient_row['pregunta_seguridad_1'],
            'pregunta_2': patient_row['pregunta_seguridad_2']
        })

    return jsonify({'error': 'El usuario no tiene configuradas preguntas de seguridad o no existe.'}), 404

@admin_bp.route('/api/admin/security-questions', methods=['GET', 'POST'])
@login_required
def admin_security_questions():
    db = get_db()
    cursor = db.cursor()
    user_id = session['user_id']

    if request.method == 'GET':
        cursor.execute("SELECT pregunta_seguridad_1, pregunta_seguridad_2 FROM usuarios WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        return jsonify({
            'pregunta_seguridad_1': row['pregunta_seguridad_1'] if row else None,
            'pregunta_seguridad_2': row['pregunta_seguridad_2'] if row else None
        })

    data = request.json or {}
    p1 = (data.get('pregunta_seguridad_1') or '').strip()
    r1 = (data.get('respuesta_seguridad_1') or '').strip().lower()
    p2 = (data.get('pregunta_seguridad_2') or '').strip()
    r2 = (data.get('respuesta_seguridad_2') or '').strip().lower()

    if not p1 or not r1 or not p2 or not r2:
        return jsonify({'error': 'Las dos preguntas y respuestas son obligatorias.'}), 400

    r1_hash = generate_password_hash(r1)
    r2_hash = generate_password_hash(r2)

    cursor.execute("""
        UPDATE usuarios 
        SET pregunta_seguridad_1 = ?, respuesta_seguridad_1_hash = ?,
            pregunta_seguridad_2 = ?, respuesta_seguridad_2_hash = ?
        WHERE id = ?
    """, (p1, r1_hash, p2, r2_hash, user_id))
    db.commit()

    return jsonify({'success': 'Preguntas de seguridad de terapeuta guardadas con éxito.'})

@admin_bp.route('/api/user/change-password', methods=['POST'])
@login_required
def user_change_password():
    data = request.json or {}
    current_password = data.get('current_password')
    new_password = data.get('new_password')
    confirm_password = data.get('confirm_password')

    if not current_password or not new_password:
        return jsonify({'error': 'Ambas contraseñas son obligatorias.'}), 400

    if confirm_password and new_password != confirm_password:
        return jsonify({'error': 'La nueva contraseña y su confirmación no coinciden.'}), 400

    if len(new_password) < 6:
        return jsonify({'error': 'La nueva contraseña debe tener al menos 6 caracteres.'}), 400

    user_id = session['user_id']
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT password_hash FROM usuarios WHERE id = ?", (user_id,))
    user = cursor.fetchone()

    if not user or not check_password_hash(user['password_hash'], current_password):
        return jsonify({'error': 'La contraseña actual es incorrecta.'}), 401

    password_hash = generate_password_hash(new_password)
    cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (password_hash, user_id))
    db.commit()

    return jsonify({'success': 'Contraseña del terapeuta actualizada con éxito.'})

# --- SUPERADMIN & SOPORTE TÉCNICO ---

@admin_bp.route('/api/superadmin/therapists', methods=['GET'])
@login_required
def get_superadmin_therapists():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        if 'ultimo_acceso' not in [c[1] for c in cursor.fetchall()]:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
            db.commit()
    except Exception:
        pass
    cursor.execute("""
        SELECT u.*, 
               o.nombre as organizacion_nombre, 
               o.codigo_clinica, 
               o.modo_whatsapp, 
               o.admin_user_id as org_admin_user_id,
               (SELECT COUNT(id) FROM pacientes pac WHERE pac.psicologo_id = u.id OR (u.id = 1 AND pac.psicologo_id IS NULL)) as pacientes_registrados
        FROM usuarios u
        LEFT JOIN organizaciones o ON u.organizacion_id = o.id
        ORDER BY u.organizacion_id DESC, u.id DESC
    """)
    rows = cursor.fetchall()
    return jsonify([dict(r) for r in rows])

@admin_bp.route('/api/support/send', methods=['POST'])
@login_required
def send_support_ticket():
    data = request.json or {}
    asunto = data.get('asunto', '').strip()
    mensaje = data.get('mensaje', '').strip()

    if not asunto or not mensaje:
        return jsonify({'error': 'Asunto y mensaje son obligatorios.'}), 400

    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cursor.execute("""
        INSERT INTO soporte (user_id, asunto, mensaje, fecha, estado)
        VALUES (?, ?, ?, ?, 'Abierto')
    """, (user_id, asunto, mensaje, now_str))
    db.commit()

    return jsonify({'success': 'Tu mensaje de soporte ha sido enviado. El equipo técnico te contactará pronto.'})

def generate_default_slug_for_user(u):
    if not u:
        return ""
    raw_slug = (u['slug'] or '').strip()
    if raw_slug and raw_slug.lower() not in ('psic.pamoraro', 'pamoraro'):
        return raw_slug
    
    nom = (u['nombres'] or '').strip()
    ape = (u['apellidos'] or '').strip()
    uname = (u['username'] or '').strip()
    
    if nom or ape:
        combo = f"psic.{nom}{ape}"
    else:
        combo = f"psic.{uname}"
        
    import unicodedata, re
    normalized = unicodedata.normalize('NFD', combo)
    slug = re.sub(r'[\u0300-\u036f]', '', normalized).lower()
    slug = re.sub(r'[^a-z0-9\.]', '', slug)
    return slug or f"psic.{uname.lower()}"

DEFAULT_TERMS_TEXT = """Términos y Condiciones del Encuadre Terapéutico
Estimado/a consultante:

A continuación se presentan las condiciones operativas que rigen nuestro proceso terapéutico. Este marco tiene como objetivo proteger el tiempo de ambos, garantizar el compromiso mutuo y brindar una estructura clara a nuestras sesiones.

1. Duración de la Sesión
Cada sesión tiene una duración estimada de entre 45 minutos y 1 hora.

2. Gestión del Tiempo y Tardanzas
Retrasos por parte del consultante:
- Si llegas con retraso a la cita, el tiempo extra se otorgará únicamente si la agenda del terapeuta lo permite.
- Si el terapeuta tiene consultas posteriores, la sesión finalizará a la hora programada originalmente para no afectar el espacio de otros consultantes, aprovechando únicamente los minutos restantes.
- Tolerancia máxima: Pasados 15 minutos de retraso sin notificación, la consulta se considerará como consulta perdida (asistencia fallida) y deberá ser abonada en su totalidad (o descontada del paquete activo).

Retrasos por parte del terapeuta:
- En caso de que el terapeuta inicie la sesión con retraso, se garantizará el cumplimiento del tiempo total asignado (45 a 60 minutos), adaptando la agenda para no perjudicar al consultante.

3. Confirmación, Cancelación y Tiempo de Gracia
Confirmación de la cita:
- Toda sesión requiere confirmación previa. Si llega el día de la cita y esta no ha sido confirmada, el espacio no se reservará y la consulta se registrará automáticamente como cancelada con previo aviso.

Regla de cancelación y tiempo de gracia:
- Una vez confirmada la consulta, dispones de un tiempo de gracia de hasta 3 horas antes de la hora agendada para realizar cualquier cambio o cancelación sin costo alguno (cancelación con aviso).
- Pasado dicho límite (menos de 3 horas antes de la sesión), si cancelas o no te presentas, la sesión se computará como realizada y deberá ser abonada en su totalidad.

4. Paquetes de Sesiones
En caso de contar con un paquete de sesiones prepagado, cualquier inasistencia o cancelación fuera del tiempo de gracia permitido se descontará automáticamente del saldo de sesiones disponibles.

5. Cancelaciones por Parte del Terapeuta
Si el terapeuta debiera cancelar una sesión sin el debido aviso previo, asume el compromiso de reprogramar la consulta en la fecha disponible más próxima, habilitando de ser necesario fines de semana o días feriados para garantizar la atención oportuna.

Al agendar y confirmar tus sesiones a través de la plataforma, declaras haber leído y aceptado estos Términos y Condiciones para el desarrollo del proceso terapéutico."""

@admin_bp.route('/api/admin/profile-public', methods=['GET', 'POST'])
@login_required
def admin_profile_public():
    """Permite a cada psicólogo personalizar su perfil público (foto, biografía, modalidades, WhatsApp, redes, especialidades, ubicación)."""
    db = get_db()
    cursor = db.cursor()
    try:
        from app import ensure_usuarios_columns
        ensure_usuarios_columns(db)
    except Exception:
        pass
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        existing_cols = {col[1] for col in cursor.fetchall()}
        for col_to_check in ['bloqueo_recursos', 'bloqueo_tests', 'bloqueo_examen_mental', 'bloqueo_registro', 'bloqueo_registro_rapido', 'bloqueo_evoluciones', 'bloqueo_finanzas', 'bloqueo_agenda', 'bloqueo_mensajes', 'bloqueo_pizarra', 'bloqueo_herramientas', 'bloqueo_confirmaciones', 'aviso_pago', 'mostrar_en_directorio']:
            if col_to_check not in existing_cols:
                try:
                    cursor.execute(f"ALTER TABLE usuarios ADD COLUMN {col_to_check} INTEGER DEFAULT 0")
                except Exception:
                    pass
        if 'especialidad_profesional' not in existing_cols:
            try:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN especialidad_profesional TEXT DEFAULT 'Psicología'")
            except Exception:
                pass
        if 'prefijo_profesional' not in existing_cols:
            try:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN prefijo_profesional TEXT DEFAULT 'Psic.'")
            except Exception:
                pass
        db.commit()
    except Exception:
        pass
    user_id = session['user_id']
    
    if request.method == 'GET':
        cursor.execute("""
            SELECT id, nombres, apellidos, username, slug, estudios, foto_titulo,
                   nomenclatura, especialidad_profesional, prefijo_profesional,
                   descripcion_biografia, modalidades_json, whatsapp_publico, email_publico, redes_sociales_json,
                   especialidades, poblaciones_json, pais_ubicacion, paleta_colores, blog_json, faq_json, foto_forma
            FROM usuarios WHERE id = ?
        """, (user_id,))
        u = cursor.fetchone()
        if not u:
            return jsonify({'error': 'Usuario no encontrado.'}), 404
            
        modalidades_raw = u['modalidades_json']
        modalidades_data = {}
        modalidades_list = []
        if modalidades_raw:
            try:
                parsed = json.loads(modalidades_raw)
                if isinstance(parsed, dict):
                    modalidades_data = parsed
                    if parsed.get('online'): modalidades_list.append("Online")
                    if parsed.get('presencial'): modalidades_list.append("Presencial")
                    if parsed.get('domicilio'): modalidades_list.append("Domicilio")
                elif isinstance(parsed, list):
                    modalidades_list = parsed
                    modalidades_data = {
                        'online': 'Online' in parsed,
                        'online_titulo': 'Consulta Online',
                        'online_detalle': '',
                        'presencial': 'Presencial' in parsed,
                        'presencial_titulo': 'Consulta Presencial',
                        'presencial_detalle': '',
                        'domicilio': 'Domicilio' in parsed,
                        'domicilio_titulo': 'Atención a Domicilio',
                        'domicilio_detalle': ''
                    }
            except Exception:
                modalidades_list = ["Online", "Presencial"]
                modalidades_data = {'online': True, 'online_titulo': 'Consulta Online', 'presencial': True, 'presencial_titulo': 'Consulta Presencial'}
        else:
            modalidades_list = ["Online", "Presencial"]
            modalidades_data = {'online': True, 'online_titulo': 'Consulta Online', 'presencial': True, 'presencial_titulo': 'Consulta Presencial'}

        redes = json.loads(u['redes_sociales_json']) if u['redes_sociales_json'] else {}
        poblaciones = json.loads(u['poblaciones_json']) if u['poblaciones_json'] else ["Adultos", "Adolescentes"]
        try:
            blog_posts = json.loads(u['blog_json']) if u['blog_json'] else []
        except Exception:
            blog_posts = []
        try:
            faqs = json.loads(u['faq_json']) if u['faq_json'] else []
        except Exception:
            faqs = []
        paleta_colores = u['paleta_colores'] or 'violeta'
        
        slug = generate_default_slug_for_user(u)
        if u['slug'] != slug:
            try:
                cursor.execute("UPDATE usuarios SET slug = ? WHERE id = ?", (slug, user_id))
                db.commit()
            except Exception:
                pass
        clean_slug = slug.replace('psic.', '') if slug.startswith('psic.') else slug

        return jsonify({
            'nombres': u['nombres'] or '',
            'apellidos': u['apellidos'] or '',
            'especialidad_profesional': u['especialidad_profesional'] or 'Psicología',
            'prefijo_profesional': u['prefijo_profesional'] or 'Psic.',
            'slug': slug,
            'clean_slug': clean_slug,
            'full_profile_url': f"/psic.{clean_slug}",
            'registration_url': f"/registro/psic.{clean_slug}",
            'fast_booking_url': f"/agendar/psic.{clean_slug}",
            'nomenclatura': u['nomenclatura'] or u['estudios'] or 'Psicólogo Clínico',
            'descripcion_biografia': u['descripcion_biografia'] or '',
            'especialidades': u['especialidades'] or '',
            'pais_ubicacion': u['pais_ubicacion'] or '',
            'pais': u['pais_ubicacion'] or '',
            'poblaciones': poblaciones,
            'modalidades': modalidades_list,
            'modalidades_data': modalidades_data,
            'whatsapp_publico': u['whatsapp_publico'] or '',
            'email_publico': u['email_publico'] or '',
            'redes_sociales': redes,
            'paleta_colores': paleta_colores,
            'foto_forma': u['foto_forma'] or (redes.get('foto_forma') if isinstance(redes, dict) else 'curvo') or 'curvo',
            'blog_posts': blog_posts,
            'faqs': faqs,
            'foto': u['foto_titulo'] or '/static/logo.png'
        })
    else:
        data = request.json or {}
        nombres_in = (data.get('nombres') or '').strip()
        apellidos_in = (data.get('apellidos') or '').strip()
        especialidad_prof = (data.get('especialidad_profesional') or '').strip() or 'Psicología'
        prefijo_prof = (data.get('prefijo_profesional') or '').strip() or 'Psic.'
        nomenclatura = data.get('nomenclatura', '').strip()
        descripcion = data.get('descripcion_biografia', '').strip()
        especialidades = data.get('especialidades', '').strip()
        pais_ubicacion = data.get('pais_ubicacion') or data.get('pais', '')
        poblaciones = data.get('poblaciones', ["Adultos", "Adolescentes"])
        
        mods_data = data.get('modalidades_data')
        if not mods_data:
            mods_data = data.get('modalidades', ["Online", "Presencial"])

        whatsapp = data.get('whatsapp_publico', '').strip()
        email = data.get('email_publico', '').strip()
        redes = data.get('redes_sociales', {})
        foto_forma = data.get('foto_forma') or (redes.get('foto_forma') if isinstance(redes, dict) else 'curvo') or 'curvo'
        if isinstance(redes, dict):
            redes['foto_forma'] = foto_forma
        paleta_colores = data.get('paleta_colores', 'violeta').strip() or 'violeta'
        blog_posts = data.get('blog_posts', [])
        faqs = data.get('faqs', [])
        foto = data.get('foto', '')

        import re
        raw_slug_in = str(data.get('slug') or '').strip().lower().replace(" ", "")
        new_slug_to_save = None
        if raw_slug_in:
            clean_part = re.sub(r'^(psicologo|psic|agendar|registro)[/\.]', '', raw_slug_in)
            clean_part = re.sub(r'[^a-z0-9\.\-_]', '', clean_part)
            if clean_part:
                candidate_slug = f"psic.{clean_part}"
                cursor.execute("SELECT id FROM usuarios WHERE (LOWER(slug) = ? OR LOWER(slug) = ?) AND id != ?", (candidate_slug, clean_part, user_id))
                if cursor.fetchone():
                    return jsonify({'error': f'El enlace personalizado "{candidate_slug}" ya está en uso por otro profesional.'}), 400
                new_slug_to_save = candidate_slug
        
        try:
            cursor.execute("""
                UPDATE usuarios SET 
                    nombres = CASE WHEN ? != '' THEN ? ELSE nombres END,
                    apellidos = CASE WHEN ? != '' THEN ? ELSE apellidos END,
                    especialidad_profesional = ?,
                    prefijo_profesional = ?,
                    nomenclatura = ?,
                    descripcion_biografia = ?,
                    especialidades = ?,
                    pais_ubicacion = ?,
                    poblaciones_json = ?,
                    modalidades_json = ?,
                    whatsapp_publico = ?,
                    email_publico = ?,
                    redes_sociales_json = ?,
                    paleta_colores = ?,
                    foto_forma = ?,
                    blog_json = ?,
                    faq_json = ?,
                    slug = CASE WHEN ? IS NOT NULL AND ? != '' THEN ? ELSE slug END,
                    foto_titulo = CASE WHEN ? != '' THEN ? ELSE foto_titulo END
                WHERE id = ?
            """, (nombres_in, nombres_in, apellidos_in, apellidos_in, especialidad_prof, prefijo_prof, nomenclatura, descripcion, especialidades, pais_ubicacion, json.dumps(poblaciones), json.dumps(mods_data), whatsapp, email, json.dumps(redes), paleta_colores, foto_forma, json.dumps(blog_posts), json.dumps(faqs), new_slug_to_save, new_slug_to_save, new_slug_to_save, foto, foto, user_id))
            db.commit()
            return jsonify({'success': 'Perfil público actualizado con éxito.', 'slug': new_slug_to_save, 'prefijo_profesional': prefijo_prof, 'especialidad_profesional': especialidad_prof})
        except Exception as e:
            return jsonify({'error': f'Error al actualizar perfil: {str(e)}'}), 500

@admin_bp.route('/api/admin/payment-methods', methods=['GET', 'POST'])
@login_required
def admin_payment_methods():
    """Obtiene o actualiza las instrucciones de pago del psicólogo."""
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    
    if request.method == 'GET':
        cursor.execute("SELECT metodos_pago FROM usuarios WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        metodos = row['metodos_pago'] if row and row['metodos_pago'] else ""
        return jsonify({'metodos_pago': metodos})
    else:
        data = request.json or {}
        metodos = data.get('metodos_pago', '')
        cursor.execute("UPDATE usuarios SET metodos_pago = ? WHERE id = ?", (metodos, user_id))
        db.commit()
        return jsonify({'success': 'Métodos de pago actualizados con éxito.'})

DEFAULT_SUBSCRIPTION_PAYMENT_METHODS = """🏦 Pago Móvil / Transferencia Bancaria (Venezuela):
• Banco: Banesco Banco Universal
• Titular: Espacio Terapéutico
• C.I. / RIF: J-504938210
• Teléfono Pago Móvil: 0424-5926114

💵 Pagos Internacionales / Divisas:
• Zelle: pagos@espacioterapeutico.net
• Binance Pay: ID 987654321
• PayPal: pagos@espacioterapeutico.net

📌 Instrucciones de Notificación:
Una vez realizada tu transferencia o pago, presiona el botón "Notificar Pago por WhatsApp" o envía tu comprobante al +58 424-5926114 indicando tu nombre de usuario para registrar la renovación de inmediato."""

@admin_bp.route('/api/subscription/my-info', methods=['GET'])
@login_required
def api_subscription_my_info():
    """Retorna el estado de suscripción detallado del usuario en sesión."""
    user_id = session.get('user_id')
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT id, username, role, nombres, apellidos, activo,
               suscripcion_paga, fecha_expiracion_prueba, fecha_registro, aviso_pago
        FROM usuarios WHERE id = ?
    """, (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Usuario no encontrado.'}), 404

    u = dict(row)
    role = (u.get('role') or '').lower()
    username = (u.get('username') or '').lower()
    clean_id = int(u.get('id') or 0)
    is_superadmin = (role in ('superadmin', 'admin')) or (username == 'pamoraro') or (clean_id == 1)

    suscripcion_paga = int(u.get('suscripcion_paga') or 0)
    expiry_str = (u.get('fecha_expiracion_prueba') or '').strip()
    registro_str = (u.get('fecha_registro') or '').strip()
    aviso_pago = int(u.get('aviso_pago') or 0)

    # Métodos de pago de la plataforma configurados por el superadmin
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'metodos_pago_suscripcion'")
    cfg_row = cursor.fetchone()
    metodos_pago_plataforma = cfg_row['valor'] if (cfg_row and cfg_row['valor']) else DEFAULT_SUBSCRIPTION_PAYMENT_METHODS

    MESES_ES = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]

    if is_superadmin:
        return jsonify({
            'es_superadmin': True,
            'plan_nombre': 'Plan Superadministrador',
            'plan_subtitulo': 'Licencia Maestra Institucional',
            'plan_tipo': 'superadmin',
            'estado': 'ilimitado',
            'estado_badge': '🟢 Acceso Ilimitado',
            'dias_disponibles': 'Ilimitados',
            'dias_numero': 9999,
            'porcentaje_tiempo': 100,
            'fecha_corte': 'Sin fecha de corte (Acceso Permanente)',
            'fecha_corte_raw': '',
            'fecha_registro': registro_str,
            'suscripcion_expirada': False,
            'aviso_pago': 0,
            'metodos_pago_plataforma': metodos_pago_plataforma
        })

    # Terapeuta: calcular días y fecha de corte
    plan_nombre = 'Plan Profesional' if suscripcion_paga == 1 else 'Período de Prueba Gratis'
    plan_subtitulo = 'Membresía Activa de Consultorio' if suscripcion_paga == 1 else 'Acceso Completo de Evaluación'
    plan_tipo = 'profesional' if suscripcion_paga == 1 else 'prueba'

    days_left = 0
    fecha_corte_formateada = 'No definida'
    exp_dt = None

    if expiry_str:
        try:
            if 'T' in expiry_str:
                exp_dt = datetime.datetime.fromisoformat(expiry_str)
            elif len(expiry_str) == 10:
                exp_dt = datetime.datetime.strptime(expiry_str, "%Y-%m-%d")
            else:
                exp_dt = datetime.datetime.strptime(expiry_str[:19], "%Y-%m-%d %H:%M:%S")
            
            fecha_corte_formateada = f"{exp_dt.day} de {MESES_ES[exp_dt.month]} de {exp_dt.year}"
            
            diff = exp_dt - datetime.datetime.now()
            diff_hours = diff.total_seconds() / 3600.0
            if diff_hours > 0:
                days_left = int(math.ceil(diff_hours / 24.0))
            else:
                days_left = 0
        except Exception as e:
            fecha_corte_formateada = expiry_str

    if days_left == 0:
        estado = 'vencido'
        estado_badge = '🔴 Suscripción Vencida (Modo Solo Lectura)'
    elif days_left <= 5:
        estado = 'por_vencer'
        estado_badge = f'🟡 Por Vencer ({days_left} día{"s" if days_left != 1 else ""} restante{"s" if days_left != 1 else ""})'
    else:
        estado = 'activo'
        estado_badge = f'🟢 Activo ({days_left} días disponibles)'

    pct = min(100, max(0, int((days_left / 30.0) * 100)))

    return jsonify({
        'es_superadmin': False,
        'plan_nombre': plan_nombre,
        'plan_subtitulo': plan_subtitulo,
        'plan_tipo': plan_tipo,
        'estado': estado,
        'estado_badge': estado_badge,
        'dias_disponibles': f"{days_left} día{'s' if days_left != 1 else ''}",
        'dias_numero': days_left,
        'porcentaje_tiempo': pct,
        'fecha_corte': fecha_corte_formateada,
        'fecha_corte_raw': expiry_str,
        'fecha_registro': registro_str,
        'suscripcion_expirada': (days_left == 0),
        'aviso_pago': aviso_pago,
        'metodos_pago_plataforma': metodos_pago_plataforma
    })

@admin_bp.route('/api/superadmin/subscription/payment-methods', methods=['GET', 'POST'])
@admin_bp.route('/api/superadmin/subscription-payment-methods', methods=['GET', 'POST'])
@login_required
def api_superadmin_subscription_payment_methods():
    """Permite consultar y guardar los métodos de pago de suscripción de la plataforma."""
    db = get_db()
    cursor = db.cursor()

    if request.method == 'GET':
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'metodos_pago_suscripcion'")
        row = cursor.fetchone()
        val = row['valor'] if (row and row['valor']) else DEFAULT_SUBSCRIPTION_PAYMENT_METHODS
        return jsonify({'metodos_pago_suscripcion': val})

    # POST: Sólo Superadministrador
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso no autorizado. Se requieren privilegios de Superadministrador.'}), 403

    data = request.json or {}
    nuevos_metodos = (data.get('metodos_pago_suscripcion') or '').strip()
    if not nuevos_metodos:
        return jsonify({'error': 'Los métodos de pago no pueden estar vacíos.'}), 400

    cursor.execute("""
        INSERT INTO configuracion (clave, valor) VALUES ('metodos_pago_suscripcion', ?)
        ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor
    """, (nuevos_metodos,))
    db.commit()

    return jsonify({'success': 'Métodos de pago de suscripción actualizados exitosamente.'})

@admin_bp.route('/api/admin/terms', methods=['GET', 'POST'])
@login_required
def admin_terms():
    """Obtiene o actualiza los Términos y Condiciones del psicólogo."""
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    
    if request.method == 'GET':
        cursor.execute("SELECT terminos_condiciones FROM usuarios WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        terms = (row['terminos_condiciones'] if row and row['terminos_condiciones'] else "").strip()
        if not terms:
            terms = DEFAULT_TERMS_TEXT
        return jsonify({'terms': terms})
    else:
        data = request.json or {}
        terms = data.get('terms', '').strip()
        cursor.execute("UPDATE usuarios SET terminos_condiciones = ? WHERE id = ?", (terms, user_id))
        db.commit()
        return jsonify({'success': 'Términos y Condiciones actualizados con éxito.'})

# --- GOOGLE CALENDAR ENDPOINTS ---
CLIENT_SECRETS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials.json")
SCOPES = ['https://www.googleapis.com/auth/calendar']

try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import Flow
    from googleapiclient.discovery import build
    from google.auth.transport.requests import Request
    GOOGLE_CALENDAR_AVAILABLE = True
except ImportError:
    GOOGLE_CALENDAR_AVAILABLE = False

def get_calendar_service(user_id=None, db=None):
    if not GOOGLE_CALENDAR_AVAILABLE:
        return None
        
    close_db_local = False
    if db is None:
        try:
            from flask import has_app_context
            if has_app_context():
                db = get_db()
            else:
                base_dir = os.path.dirname(os.path.abspath(__file__))
                db_path = os.path.join(base_dir, 'clinica.db')
                db = sqlite3.connect(db_path, timeout=30.0)
                db.row_factory = sqlite3.Row
                close_db_local = True
        except Exception:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            db_path = os.path.join(base_dir, 'clinica.db')
            db = sqlite3.connect(db_path, timeout=30.0)
            db.row_factory = sqlite3.Row
            close_db_local = True

    cursor = db.cursor()
    
    if not user_id:
        try:
            user_id = session.get('user_id')
        except (RuntimeError, Exception):
            user_id = None
            
    # 1. Buscar estrictamente el token del usuario propietario (sin heredar tokens de otros usuarios)
    row = None
    target_uid = user_id
    if target_uid:
        token_key = f'google_token_{target_uid}'
        cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (token_key,))
        row = cursor.fetchone()

    if not row:
        if close_db_local:
            db.close()
        return None
        
    token_key = f'google_token_{target_uid}'
    try:
        creds_data = json.loads(row['valor'])
        creds = Credentials.from_authorized_user_info(creds_data, SCOPES)
        
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", 
                           (token_key, creds.to_json()))
            db.commit()
            
        svc = build('calendar', 'v3', credentials=creds)
        if close_db_local:
            db.close()
        return svc
    except Exception as e:
        print("Error al inicializar servicio de Google Calendar:", e)
        if close_db_local:
            try:
                db.close()
            except Exception:
                pass
        return None

def update_calendar_event_status(service, google_event_id, status, paciente_nombre="", tipo_consulta=None, motivo=None):
    """
    Actualiza el estado de un evento en Google Calendar usando prefijos visuales y colores nativos.
    status: 'pendiente' (o 'esperando'), 'confirmada', 'cancelada'
    - 'pendiente' / 'esperando': colorId '6' (Mandarina/Naranja), prefijo '🟠 [Pendiente]'
    - 'confirmada': colorId '10' (Albahaca/Verde), prefijo '🟢 [Confirmada]'
    - 'cancelada': colorId '11' (Tomate/Rojo), prefijo '🔴 [Cancelada]'
    NUNCA borra el evento de Google Calendar.
    """
    if not service or not google_event_id:
        return False

    status_map = {
        'pendiente': {'colorId': '6', 'prefix': '🟠'},
        'esperando': {'colorId': '6', 'prefix': '🟠'},
        'confirmada': {'colorId': '10', 'prefix': '🟢'},
        'cancelada': {'colorId': '11', 'prefix': '🔴'},
        'reprogramada': {'colorId': '3', 'prefix': '🟣'}
    }

    norm_status = (status or 'pendiente').lower().strip()
    st_info = status_map.get(norm_status, status_map['pendiente'])

    try:
        current_event = service.events().get(calendarId='primary', eventId=google_event_id).execute()
        current_summary = current_event.get('summary', '')

        # Limpiar cualquier prefijo o emoji previo del resumen
        clean_summary = current_summary
        prefixes_to_clean = [
            '🟠 [Pendiente] ', '🟢 [Confirmada] ', '🔴 [Cancelada] ', '🟣 [Reprogramada] ',
            '[Pendiente] ', '[Confirmada] ', '[Cancelada] ', '[Reprogramada] ',
            '🟠 [Pendiente]', '🟢 [Confirmada]', '🔴 [Cancelada]', '🟣 [Reprogramada]',
            '[Pendiente]', '[Confirmada]', '[Cancelada]', '[Reprogramada]',
            '🟠 ', '🟢 ', '🔴 ', '🟣 ', '✅ ', '⛔ '
        ]
        for pfx in prefixes_to_clean:
            clean_summary = clean_summary.replace(pfx, '')
        clean_summary = clean_summary.strip()

        if not clean_summary and paciente_nombre:
            clean_summary = f"Consulta Psicológica - {paciente_nombre}"
        elif not clean_summary:
            clean_summary = "Consulta Psicológica"

        new_summary = f"{st_info['prefix']} {clean_summary}"

        patch_body = {
            'summary': new_summary,
            'colorId': st_info['colorId']
        }

        # Si estaba cancelado en Google y ahora se confirma o reactiva, restaurar status
        if current_event.get('status') == 'cancelled':
            patch_body['status'] = 'confirmed'

        if norm_status == 'reprogramada':
            desc = current_event.get('description', '') or ''
            from datetime import datetime
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            motivo_txt = motivo or 'Solicitud de reprogramación por el consultante'
            reason_line = f"\n\n[ESTADO: REPROGRAMADA el {now_str}] Detalle: {motivo_txt}"
            if "[ESTADO: REPROGRAMADA" not in desc:
                patch_body['description'] = desc + reason_line
        elif norm_status == 'cancelada' or motivo:
            desc = current_event.get('description', '') or ''
            from datetime import datetime
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            motivo_txt = motivo or 'Cancelada por el usuario o sistema'
            reason_line = f"\n\n[ESTADO: CANCELADA el {now_str}] Motivo: {motivo_txt}"
            if "[ESTADO: CANCELADA" not in desc:
                patch_body['description'] = desc + reason_line

        service.events().patch(calendarId='primary', eventId=google_event_id, body=patch_body).execute()
        return True
    except Exception as e:
        print(f"Error al actualizar estado en Google Calendar (ID: {google_event_id}, Status: {status}):", e)
        return False

def delete_calendar_event(service, google_event_id):
    """
    Elimina físicamente un evento de Google Calendar cuando una sesión es eliminada por completo.
    Si el evento ya no existe (404 / 410 Gone), no genera error.
    """
    if not service or not google_event_id:
        return False
    try:
        service.events().delete(calendarId='primary', eventId=google_event_id).execute()
        return True
    except Exception as e:
        err_msg = str(e).lower()
        if '404' in err_msg or '410' in err_msg or 'not found' in err_msg or 'deleted' in err_msg:
            return True
        print(f"Error al eliminar evento en Google Calendar ({google_event_id}):", e)
        return False

@admin_bp.route('/api/google/status', methods=['GET'])
@login_required
def google_status():
    try:
        has_credentials_json = os.path.exists(CLIENT_SECRETS_FILE)
        service = get_calendar_service(user_id=session.get('user_id'))
        return jsonify({
            'configured': service is not None,
            'has_credentials_json': has_credentials_json
        })
    except Exception as e:
        return jsonify({
            'configured': False,
            'has_credentials_json': os.path.exists(CLIENT_SECRETS_FILE),
            'error': str(e)
        }), 200

@admin_bp.route('/api/google/disconnect', methods=['POST'])
@login_required
def google_disconnect():
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'error': 'No autenticado.'}), 401
        token_key = f'google_token_{user_id}'
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (token_key,))
        row = cursor.fetchone()
        if row and row['valor']:
            try:
                creds_data = json.loads(row['valor'])
                tok = creds_data.get('refresh_token') or creds_data.get('token')
                if tok:
                    requests.post(
                        'https://oauth2.googleapis.com/revoke',
                        params={'token': tok},
                        headers={'content-type': 'application/x-www-form-urlencoded'},
                        timeout=3
                    )
            except Exception:
                pass
        cursor.execute("DELETE FROM configuracion WHERE clave = ?", (token_key,))
        db.commit()
        return jsonify({'success': 'Google Calendar desconectado correctamente.'})
    except Exception as e:
        return jsonify({'error': f'No se pudo desconectar Google Calendar: {str(e)}'}), 500

@admin_bp.route('/api/google/upload-credentials', methods=['POST'])
@login_required
def upload_google_credentials():
    if 'file' not in request.files:
        return jsonify({'error': 'No se proporcionó ningún archivo.'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Nombre de archivo vacío.'}), 400
    if not file.filename.endswith('.json'):
        return jsonify({'error': 'El archivo debe ser en formato JSON.'}), 400
    try:
        content = file.read().decode('utf-8')
        config_data = json.loads(content)
        if 'web' not in config_data and 'installed' not in config_data:
            return jsonify({'error': 'El archivo no es un JSON de credenciales de Google válido.'}), 400
        
        with open(CLIENT_SECRETS_FILE, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, indent=4)
            
        return jsonify({'success': 'Credenciales subidas e instaladas con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al procesar el archivo: {str(e)}'}), 500

@admin_bp.route('/api/superadmin/stats', methods=['GET'])
@login_required
def superadmin_get_stats():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    
    try:
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("SELECT COUNT(id) FROM pacientes")
        total_pacientes = cursor.fetchone()[0] or 0
        
        cursor.execute("SELECT COUNT(id) FROM usuarios WHERE role = 'psicologo'")
        total_psicologos = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT COUNT(id) FROM usuarios 
            WHERE role = 'psicologo' 
              AND COALESCE(activo, 1) = 1 
              AND (COALESCE(suscripcion_paga, 0) = 1 OR (fecha_expiracion_prueba IS NOT NULL AND fecha_expiracion_prueba > ?))
        """, (now_str,))
        psicologos_activos = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT COUNT(id) FROM usuarios 
            WHERE role = 'psicologo' 
              AND (
                COALESCE(activo, 1) = 0 
                OR (COALESCE(suscripcion_paga, 0) = 0 AND (fecha_expiracion_prueba IS NULL OR fecha_expiracion_prueba <= ?))
              )
        """, (now_str,))
        psicologos_deudores = cursor.fetchone()[0] or 0

        por_profesion = []
        try:
            cursor.execute("PRAGMA table_info(usuarios)")
            _ucols = [r[1] for r in cursor.fetchall()]
            if 'especialidad_profesional' in _ucols:
                cursor.execute("""
                    SELECT COALESCE(NULLIF(TRIM(especialidad_profesional), ''), 'Psicología') AS prof, COUNT(id) AS cnt
                    FROM usuarios
                    WHERE role = 'psicologo'
                    GROUP BY prof
                    HAVING cnt > 0
                    ORDER BY cnt DESC, prof ASC
                """)
                por_profesion = [{'profesion': r[0], 'total': r[1]} for r in cursor.fetchall()]
            elif total_psicologos > 0:
                por_profesion = [{'profesion': 'Psicología', 'total': total_psicologos}]
        except Exception:
            pass
        
        return jsonify({
            'total_pacientes': total_pacientes,
            'total_psicologos': total_psicologos,
            'psicologos_activos': psicologos_activos,
            'psicologos_deudores': psicologos_deudores,
            'por_profesion': por_profesion
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@admin_bp.route('/api/superadmin/therapists/<int:user_id>/update-profile', methods=['POST'])
@login_required
def superadmin_update_therapist_profile(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    try:
        data = request.json or {}
        db = get_db()
        from app import ensure_usuarios_columns
        ensure_usuarios_columns(db)
        cursor = db.cursor()
        
        cursor.execute("SELECT id FROM usuarios WHERE id = ?", (user_id,))
        if not cursor.fetchone():
            return jsonify({'error': 'Psicólogo no encontrado.'}), 404
            
        nombres = (data.get('nombres') or '').strip()
        apellidos = (data.get('apellidos') or '').strip()
        username = (data.get('username') or '').strip()
        email = (data.get('email') or '').strip()
        email_publico = (data.get('email_publico') or '').strip()
        cedula = (data.get('cedula') or '').strip()
        whatsapp = (data.get('whatsapp_publico') or '').strip()
        bio = (data.get('descripcion_biografia') or '').strip()
        especialidad_prof = (data.get('especialidad_profesional') or '').strip()

        if username:
            cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = LOWER(?) AND id != ?", (username, user_id))
            if cursor.fetchone():
                return jsonify({'error': f"El nombre de usuario '@{username}' ya está registrado en la plataforma."}), 400

        cursor.execute("PRAGMA table_info(usuarios)")
        existing_cols = {row[1] for row in cursor.fetchall()}

        fields_to_update = {}
        if 'nombres' in existing_cols: fields_to_update['nombres'] = nombres
        if 'apellidos' in existing_cols: fields_to_update['apellidos'] = apellidos
        if 'username' in existing_cols and username: fields_to_update['username'] = username
        if 'email' in existing_cols: fields_to_update['email'] = email
        if 'email_publico' in existing_cols: fields_to_update['email_publico'] = email_publico
        if 'cedula' in existing_cols: fields_to_update['cedula'] = cedula
        if 'whatsapp_publico' in existing_cols: fields_to_update['whatsapp_publico'] = whatsapp
        if 'telefono' in existing_cols and 'whatsapp_publico' not in existing_cols: fields_to_update['telefono'] = whatsapp
        if 'descripcion_biografia' in existing_cols: fields_to_update['descripcion_biografia'] = bio
        if especialidad_prof and 'especialidad_profesional' in existing_cols:
            fields_to_update['especialidad_profesional'] = especialidad_prof
            _pref_map = {
                'Psicología': ('Psic.', 'Psicólogo Clínico'),
                'Psiquiatría': ('Dr./Dra.', 'Médico Psiquiatra'),
                'Psicopedagogía': ('Psicoped.', 'Psicopedagogo/a'),
                'Terapia Ocupacional': ('T.O.', 'Terapeuta Ocupacional'),
                'Musicoterapia': ('Lic.', 'Musicoterapeuta'),
                'Fonoaudiología / Terapia de Lenguaje': ('Fonoaud.', 'Fonoaudiólogo/a'),
                'Educación Especial': ('Prof.', 'Docente en Educación Especial'),
                'Psicoterapia / Consejería': ('Terap.', 'Psicoterapeuta'),
                'Fisioterapia': ('Ft.', 'Fisioterapeuta'),
                'Nutrición Clínica': ('Nut.', 'Nutricionista Clínico'),
            }
            _pr, _nom = _pref_map.get(especialidad_prof, ('Lic.', especialidad_prof))
            if 'prefijo_profesional' in existing_cols:
                fields_to_update['prefijo_profesional'] = _pr
            if 'nomenclatura' in existing_cols:
                fields_to_update['nomenclatura'] = _nom
        cursor.execute("SELECT slug FROM usuarios WHERE id = ?", (user_id,))
        curr_u_slug = cursor.fetchone()
        if 'slug' in existing_cols and (not curr_u_slug or not curr_u_slug['slug'] or curr_u_slug['slug'] in ('psic.pamoraro', 'pamoraro')):
            import unicodedata, re
            combo = f"psic.{nombres}{apellidos}" if (nombres or apellidos) else f"psic.{username}"
            norm_s = unicodedata.normalize('NFD', combo)
            clean_s = re.sub(r'[^a-z0-9\.]', '', re.sub(r'[\u0300-\u036f]', '', norm_s).lower())
            if clean_s:
                fields_to_update['slug'] = clean_s

        if fields_to_update:
            set_clause = ", ".join([f"{col} = ?" for col in fields_to_update.keys()])
            params = list(fields_to_update.values()) + [user_id]
            cursor.execute(f"UPDATE usuarios SET {set_clause} WHERE id = ?", params)
            db.commit()

        return jsonify({'success': 'Ficha del psicólogo actualizada con éxito.'})
    except Exception as ex:
        print("[SUPERADMIN] Error actualizando ficha de psicólogo:", ex)
        return jsonify({'error': f"Error en base de datos: {str(ex)}"}), 500

@admin_bp.route('/api/superadmin/therapists/<int:user_id>/save-settings', methods=['POST'])
@login_required
def superadmin_save_therapist_settings(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    data = request.json or {}
    db = get_db()
    from app import ensure_usuarios_columns
    ensure_usuarios_columns(db)
    cursor = db.cursor()
    
    mostrar_en_directorio = 1 if data.get('mostrar_en_directorio') else 0
    aviso_pago = 1 if data.get('aviso_pago') else 0
    bloqueo_registro = 1 if data.get('bloqueo_registro') else 0
    bloqueo_registro_rapido = 1 if data.get('bloqueo_registro_rapido') else 0
    bloqueo_evoluciones = 1 if data.get('bloqueo_evoluciones') else 0
    bloqueo_finanzas = 1 if data.get('bloqueo_finanzas') else 0
    bloqueo_agenda = 1 if data.get('bloqueo_agenda') else 0
    bloqueo_mensajes = 1 if data.get('bloqueo_mensajes') else 0
    bloqueo_pizarra = 1 if data.get('bloqueo_pizarra') else 0
    bloqueo_herramientas = 1 if data.get('bloqueo_herramientas') else 0
    bloqueo_confirmaciones = 1 if data.get('bloqueo_confirmaciones') else 0
    bloqueo_examen_mental = 1 if data.get('bloqueo_examen_mental') else 0
    bloqueo_tests = 1 if data.get('bloqueo_tests') else 0
    bloqueo_recursos = 1 if data.get('bloqueo_recursos') else 0
    bloqueo_talleres = 1 if data.get('bloqueo_talleres', 1) else 0
    
    try:
        cursor.execute("""
            UPDATE usuarios 
            SET mostrar_en_directorio = ?, aviso_pago = ?,
                bloqueo_registro = ?, bloqueo_registro_rapido = ?, bloqueo_evoluciones = ?, bloqueo_finanzas = ?,
                bloqueo_agenda = ?, bloqueo_mensajes = ?, bloqueo_pizarra = ?, bloqueo_herramientas = ?, bloqueo_confirmaciones = ?,
                bloqueo_examen_mental = ?, bloqueo_tests = ?, bloqueo_recursos = ?, bloqueo_talleres = ?
            WHERE id = ?
        """, (mostrar_en_directorio, aviso_pago, bloqueo_registro, bloqueo_registro_rapido, bloqueo_evoluciones, bloqueo_finanzas,
              bloqueo_agenda, bloqueo_mensajes, bloqueo_pizarra, bloqueo_herramientas, bloqueo_confirmaciones,
              bloqueo_examen_mental, bloqueo_tests, bloqueo_recursos, bloqueo_talleres, user_id))
        db.commit()
        return jsonify({'success': '¡Cambios guardados con éxito en la base de datos!'})
    except Exception as ex:
        db.rollback()
        print(f"[SUPERADMIN] Error guardando permisos de psicólogo {user_id}:", ex)
        return jsonify({'error': f'Error al guardar en base de datos: {str(ex)}'}), 500

@admin_bp.route('/api/superadmin/therapists/<int:user_id>/toggle-feature', methods=['POST'])
@login_required
def superadmin_toggle_feature(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    data = request.json or {}
    feature = data.get('feature')
    status = data.get('status')
    
    if feature not in ['registro', 'evoluciones', 'finanzas', 'agenda', 'mensajes', 'pizarra', 'herramientas', 'confirmaciones', 'examen_mental', 'tests', 'recursos']:
        return jsonify({'error': 'Función no válida.'}), 400
        
    if status not in [0, 1]:
        return jsonify({'error': 'Estado de bloqueo no válido.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    column = f"bloqueo_{feature}"
    cursor.execute(f"UPDATE usuarios SET {column} = ? WHERE id = ? AND role = 'psicologo'", (status, user_id))
    db.commit()
    
    return jsonify({'success': f'Función {feature} actualizada con éxito.', 'feature': feature, 'status': status})


# --- RUTAS MIGRADAS AUTOMÁTICAMENTE DE AUDITORÍA ---

@admin_bp.route('/api/admin-exists', methods=['GET'])
def admin_exists():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id FROM usuarios LIMIT 1")
    user = cursor.fetchone()
    return jsonify({'exists': user is not None})



@admin_bp.route('/api/register/check-cedula', methods=['GET'])
def check_register_cedula():
    cedula = request.args.get('cedula', '').strip()
    if not cedula:
        return jsonify({'error': 'Cédula es requerida.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, username, nombres, apellidos, cedula, telefono, email, pais, ciudad, psicologo_id, pregunta_seguridad_1, respuesta_seguridad_1_hash FROM pacientes")
    rows = cursor.fetchall()
    
    cleaned_input = ''.join(c for c in cedula if c.isdigit())
    row = None
    for r in rows:
        db_cedula = r['cedula'] or ''
        if cedula and db_cedula.strip() == cedula:
            row = r
            break
        if cleaned_input and ''.join(c for c in db_cedula if c.isdigit()) == cleaned_input:
            row = r
            break
            
    # Si viene psicólogo de referencia, validar que el consultante pertenezca a ese psicólogo
    ref_psicologo = request.args.get('ref_psicologo') or request.args.get('psicologo_id')
    if row and ref_psicologo:
        from app import get_psychologist_by_id_or_slug
        psych_obj = get_psychologist_by_id_or_slug(cursor, ref_psicologo)
        target_id = psych_obj['id'] if psych_obj else None
        if target_id and row['psicologo_id'] and str(row['psicologo_id']) != str(target_id):
            row = None

    if row:
        if row['pregunta_seguridad_1'] and row['respuesta_seguridad_1_hash']:
            return jsonify({'status': 'registered'})
        else:
            return jsonify({
                'status': 'pre_registered', 
                'nombres': row['nombres'], 
                'apellidos': row['apellidos'],
                'telefono': row['telefono'],
                'email': row['email'],
                'pais': row['pais'],
                'ciudad': row['ciudad']
            })
            
    return jsonify({
        'status': 'not_found',
        'error': 'No encontramos tu documento en los registros del profesional. Si eres un consultante nuevo, por favor agenda tu primera cita o comunícate directamente con tu psicólogo'
    })



@admin_bp.route('/api/register', methods=['POST'])
def register():
    data = request.json
    tipo_usuario = data.get('tipo_usuario') # 'psicologo' o 'paciente'
    username = data.get('username')
    password = data.get('password')
    
    if not username or not password or not tipo_usuario:
        return jsonify({'error': 'Usuario, contraseña y tipo de usuario son requeridos.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    
    # Verificar si el usuario ya existe en alguna de las dos tablas
    cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    if cursor.fetchone():
        return jsonify({'error': 'El nombre de usuario ya está registrado.'}), 400
        
    cursor.execute("SELECT id FROM pacientes WHERE LOWER(username) = ?", (username.lower(),))
    if cursor.fetchone():
        return jsonify({'error': 'El nombre de usuario ya está registrado.'}), 400

    password_hash = generate_password_hash(password)
    
    try:
        if tipo_usuario == 'psicologo':
            nombres = data.get('nombres')
            apellidos = data.get('apellidos')
            estudios = data.get('estudios')
            federacion = data.get('federacion')
            foto_titulo = data.get('foto_titulo', '')
            foto_documento = data.get('foto_documento', '')
            
            import datetime
            now_dt = datetime.datetime.now()
            expiry_dt = now_dt + datetime.timedelta(days=30)
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
            expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M:%S")

            import unicodedata, re
            clean_name = f"psic.{(nombres or '').strip()}{(apellidos or '').strip()}".lower().replace(" ", "")
            if len(clean_name) <= 5:
                clean_name = f"psic.{username.lower()}"
            clean_slug = re.sub(r'[^a-z0-9\.]', '', unicodedata.normalize('NFD', clean_name))

            default_visual_cfg = json.dumps({
                "duracion": 60,
                "costo_online": 30.0,
                "costo_presencial": 35.0,
                "moneda": "USD",
                "alerta_confirmacion": 2,
                "perfiles": [
                    {
                        "nombre": "Horario Estándar",
                        "activo": True,
                        "dias": [
                            {"dia": 1, "nombre": "Lunes", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}, {"inicio": "14:00", "fin": "18:00"}]},
                            {"dia": 2, "nombre": "Martes", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}, {"inicio": "14:00", "fin": "18:00"}]},
                            {"dia": 3, "nombre": "Miércoles", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}, {"inicio": "14:00", "fin": "18:00"}]},
                            {"dia": 4, "nombre": "Jueves", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}, {"inicio": "14:00", "fin": "18:00"}]},
                            {"dia": 5, "nombre": "Viernes", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}, {"inicio": "14:00", "fin": "18:00"}]}
                        ]
                    }
                ]
            })

            default_pm_str = "Pago Móvil / Transferencia Bancaria\nZelle / PayPal disponible"

            p1 = data.get('pregunta_seguridad_1')
            r1 = (data.get('respuesta_seguridad_1') or '').strip().lower()
            p2 = data.get('pregunta_seguridad_2')
            r2 = (data.get('respuesta_seguridad_2') or '').strip().lower()
            r1_hash = generate_password_hash(r1) if r1 else None
            r2_hash = generate_password_hash(r2) if r2 else None

            # La cuenta se registra con activo = 0 en espera de aprobación por el Super Administrador
            cursor.execute("""
                INSERT INTO usuarios (username, password_hash, nombres, apellidos, estudios, federacion, foto_titulo, foto_documento, role, activo, fecha_registro, fecha_expiracion_prueba, suscripcion_paga, slug, configuracion_horarios_visual, metodos_pago, primer_inicio, pregunta_seguridad_1, respuesta_seguridad_1_hash, pregunta_seguridad_2, respuesta_seguridad_2_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'psicologo', 0, ?, NULL, 0, ?, ?, ?, 1, ?, ?, ?, ?)
            """, (username, password_hash, nombres, apellidos, estudios, federacion, foto_titulo, foto_documento, now_str, clean_slug, default_visual_cfg, default_pm_str, p1, r1_hash, p2, r2_hash))
            db.commit()
            
            # Enviar notificación PUSH (FCM) inmediata al Super Administrador
            try:
                from app import notify_superadmins_new_psychologist
                notify_superadmins_new_psychologist(nombres, apellidos, username, federacion, estudios)
            except Exception as _ex_push:
                print(f"[PUSH] Error al notificar superadmin de nuevo psicólogo: {_ex_push}")

            return jsonify({
                'success': '¡Registro completado con éxito! Tus datos y documentos están en proceso de verificación por la administración. Te notificaremos por correo electrónico una vez sea aprobada tu cuenta para iniciar tu mes de prueba gratuito.',
                'pending_approval': True
            })
            
        elif tipo_usuario == 'paciente':
            nombres = data.get('nombres')
            apellidos = data.get('apellidos')
            cedula = data.get('cedula')
            telefono = data.get('telefono')
            email = data.get('email')
            pronombre = data.get('pronombre')
            genero = data.get('genero')
            edad = data.get('edad')
            lugar_nacimiento = data.get('lugar_nacimiento')
            fecha_nacimiento = data.get('fecha_nacimiento')
            residencia_actual = data.get('residencia_actual')
            pais = data.get('pais')
            ciudad = data.get('ciudad')
            con_quien_reside = data.get('con_quien_reside')
            nivel_academico = data.get('nivel_academico')
            ocupacion = data.get('ocupacion')
            estado_civil = data.get('estado_civil')
            contacto_emergencia_nombre = data.get('contacto_emergencia_nombre')
            contacto_emergencia_parentesco = data.get('contacto_emergencia_parentesco')
            motivo_consulta = data.get('motivo_consulta')
            expectativas = data.get('expectativas')
            farmacologia = data.get('farmacologia')
            pregunta_1 = data.get('pregunta_seguridad_1')
            resp_1 = data.get('respuesta_seguridad_1')
            pregunta_2 = data.get('pregunta_seguridad_2')
            resp_2 = data.get('respuesta_seguridad_2')
            psicologo_id = data.get('psicologo_id')
            
            # Verificar si la cédula ya existe (comparación flexible)
            cursor.execute("SELECT id, username, cedula, nombres, apellidos, psicologo_id, pregunta_seguridad_1, respuesta_seguridad_1_hash FROM pacientes")
            all_patients = cursor.fetchall()
            cleaned_input = ''.join(c for c in cedula if c.isdigit()) if cedula else ''
            existing_patient = None
            for p in all_patients:
                db_cedula = p['cedula'] or ''
                if cedula and db_cedula.strip() == cedula:
                    existing_patient = p
                    break
                if cleaned_input and ''.join(c for c in db_cedula if c.isdigit()) == cleaned_input:
                    existing_patient = p
                    break
            
            resp_1_hash = generate_password_hash(resp_1) if resp_1 else None
            resp_2_hash = generate_password_hash(resp_2) if resp_2 else None
            
            if existing_patient:
                # Validar que si viene psicologo_id, coincida con el psicólogo del consultante
                if psicologo_id and existing_patient['psicologo_id'] and str(existing_patient['psicologo_id']) != str(psicologo_id):
                    return jsonify({'error': 'No encontramos tu documento en los registros del profesional. Si eres un consultante nuevo, por favor agenda tu primera cita o comunícate directamente con tu psicólogo'}), 400

                if existing_patient['pregunta_seguridad_1'] and existing_patient['respuesta_seguridad_1_hash']:
                    return jsonify({'error': 'La cédula ya está registrada con una cuenta activa.'}), 400
                
                # Paciente pre-registrado: actualizar credenciales de acceso y solo actualizar contacto si se envía no-vacío
                cursor.execute("""
                    UPDATE pacientes
                    SET username = ?, password_hash = ?,
                        pregunta_seguridad_1 = ?, respuesta_seguridad_1_hash = ?,
                        pregunta_seguridad_2 = ?, respuesta_seguridad_2_hash = ?,
                        telefono = CASE WHEN ? IS NOT NULL AND TRIM(?) != '' THEN TRIM(?) ELSE telefono END,
                        email = CASE WHEN ? IS NOT NULL AND TRIM(?) != '' THEN TRIM(?) ELSE email END
                    WHERE id = ?
                """, (
                    username, password_hash, 
                    pregunta_1, resp_1_hash, 
                    pregunta_2, resp_2_hash,
                    telefono, telefono, telefono,
                    email, email, email,
                    existing_patient['id']
                ))
                patient_id = existing_patient['id']
                target_psic = psicologo_id or existing_patient['psicologo_id'] or 1
                if psicologo_id and not existing_patient['psicologo_id']:
                    cursor.execute("UPDATE pacientes SET psicologo_id = ? WHERE id = ?", (psicologo_id, patient_id))
                ex_nom = existing_patient['nombres'] if existing_patient['nombres'] else ''
                ex_ape = existing_patient['apellidos'] if existing_patient['apellidos'] else ''
                pat_name = f"{data.get('nombres') or ex_nom} {data.get('apellidos') or ex_ape}".strip() or username
                notif_msg = f"El consultante {pat_name} ha completado la creación de su cuenta de acceso."
            else:
                if not psicologo_id:
                    return jsonify({'error': 'Debes buscar y seleccionar a tu psicólogo/a tratante para completar el registro de tu cuenta.'}), 400
                
                # Validar que el psicólogo seleccionado sea válido y activo
                cursor.execute("""
                    SELECT id FROM usuarios 
                    WHERE id = ? 
                      AND role IN ('psicologo', 'admin', 'superadmin', 'psicologo_admin') 
                      AND COALESCE(activo, 1) = 1
                      AND LOWER(username) NOT IN ('admin', 'superadmin', 'psicologa.valeria')
                """, (psicologo_id,))
                if not cursor.fetchone():
                    return jsonify({'error': 'El psicólogo seleccionado no está disponible o no es válido.'}), 400
                
                target_psic = psicologo_id
                cursor.execute("""
                    INSERT INTO pacientes (
                        nombres, apellidos, cedula, telefono, email, pronombre, genero, edad,
                        lugar_nacimiento, fecha_nacimiento, residencia_actual, pais, ciudad, con_quien_reside,
                        nivel_academico, ocupacion, estado_civil, contacto_emergencia_nombre,
                        contacto_emergencia_parentesco, motivo_consulta, expectativas, farmacologia,
                        username, password_hash, pregunta_seguridad_1, respuesta_seguridad_1_hash,
                        pregunta_seguridad_2, respuesta_seguridad_2_hash, psicologo_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    nombres, apellidos, cedula, telefono, email, pronombre, genero, edad,
                    lugar_nacimiento, fecha_nacimiento, residencia_actual, pais, ciudad, con_quien_reside,
                    nivel_academico, ocupacion, estado_civil, contacto_emergencia_nombre,
                    contacto_emergencia_parentesco, motivo_consulta, expectativas, farmacologia,
                    username, password_hash, pregunta_1, resp_1_hash, pregunta_2, resp_2_hash, target_psic
                ))
                patient_id = cursor.lastrowid
                pat_name = f"{nombres} {apellidos}".strip() or username
                notif_msg = f"El consultante {pat_name} se ha registrado en tu consulta."

            # Generar notificación interna y push al psicólogo asignado
            from datetime import datetime
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, 'nuevo_paciente', '👤 Nuevo Registro de Consultante', ?, ?, 0, '/#pacientes')
            """, (target_psic, notif_msg, now_str))
            
            try:
                send_webpush_notification(user_id=target_psic, title="👤 Nuevo Registro de Consultante", body=notif_msg, url="/#pacientes")
            except Exception as _wp_err:
                print("Error enviando push de nuevo registro:", _wp_err)

            db.commit()
            
            # Enviar correo de bienvenida con credenciales y preguntas de seguridad al consultante
            if email:
                try:
                    full_name_pac = pat_name
                    send_welcome_credentials_email(
                        'paciente', email, full_name_pac, username, password, 
                        pregunta_1, resp_1, pregunta_2, resp_2, 
                        login_url="https://www.espacioterapeutico.net/portal"
                    )
                except Exception as _mail_err:
                    print("Error enviando correo de bienvenida:", _mail_err)
            
            # Sincronización en segundo plano con Firebase
            import threading
            threading.Thread(target=sync_patient_to_firebase, args=(patient_id,)).start()
            
            return jsonify({'success': 'Cuenta de consultante creada con éxito.'})
            
        else:
            return jsonify({'error': 'Tipo de usuario no válido.'}), 400
            
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al registrar: {str(e)}'}), 500



@admin_bp.route('/api/superadmin/seed-demo-user', methods=['GET', 'POST'])
def superadmin_seed_demo_user():
    try:
        db = get_db()
        ensure_demo_user(db)
        return jsonify({'success': True, 'message': 'Usuario demo psicologa.valeria y paciente camila.perez procesados con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@admin_bp.route('/api/superadmin/create-psychologist', methods=['POST'])
@login_required
def superadmin_create_psychologist():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    data = request.json or {}
    nombres = (data.get('nombres') or '').strip()
    apellidos = (data.get('apellidos') or '').strip()
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    email = (data.get('email') or '').strip()
    estudios = (data.get('estudios') or '').strip()
    cedula = (data.get('cedula') or '').strip()
    federacion = (data.get('federacion') or '').strip()
    foto_titulo = data.get('foto_titulo', '') or ''
    foto_documento = data.get('foto_documento', '') or ''
    plan = (data.get('plan') or 'estandar').strip().lower()
    try:
        dias_prueba = int(data.get('dias_prueba', 365))
        if dias_prueba < 1:
            dias_prueba = 30
    except (TypeError, ValueError):
        dias_prueba = 365
    
    if not username or not password or not nombres or not apellidos:
        return jsonify({'error': 'Nombres, apellidos, usuario y contraseña son obligatorios.'}), 400
        
    db = get_db()
    ensure_usuarios_columns(db)
    cursor = db.cursor()
    
    # Asegurar columnas de bloqueos y talleres
    cursor.execute("PRAGMA table_info(usuarios)")
    u_cols = [c[1] for c in cursor.fetchall()]
    for col_name, col_def in [
        ('bloqueo_registro', 'INTEGER DEFAULT 0'),
        ('bloqueo_registro_rapido', 'INTEGER DEFAULT 0'),
        ('bloqueo_evoluciones', 'INTEGER DEFAULT 0'),
        ('bloqueo_finanzas', 'INTEGER DEFAULT 0'),
        ('bloqueo_agenda', 'INTEGER DEFAULT 0'),
        ('bloqueo_mensajes', 'INTEGER DEFAULT 0'),
        ('bloqueo_pizarra', 'INTEGER DEFAULT 0'),
        ('bloqueo_herramientas', 'INTEGER DEFAULT 0'),
        ('bloqueo_confirmaciones', 'INTEGER DEFAULT 0'),
        ('bloqueo_examen_mental', 'INTEGER DEFAULT 0'),
        ('bloqueo_tests', 'INTEGER DEFAULT 0'),
        ('bloqueo_recursos', 'INTEGER DEFAULT 0'),
        ('bloqueo_talleres', 'INTEGER DEFAULT 1'),
        ('mostrar_en_directorio', 'INTEGER DEFAULT 0'),
        ('primer_inicio', 'INTEGER DEFAULT 1'),
        ('email', 'TEXT'),
    ]:
        if col_name not in u_cols:
            cursor.execute(f"ALTER TABLE usuarios ADD COLUMN {col_name} {col_def}")
    
    cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    if cursor.fetchone():
        return jsonify({'error': 'El nombre de usuario ya existe.'}), 400
        
    password_hash = generate_password_hash(password)

    especialidad_profesional = (data.get('especialidad_profesional') or 'Psicología').strip() or 'Psicología'
    _prof_defaults = {
        'Psicología': ('Psic.', 'Licenciado/a en Psicología'),
        'Psiquiatría': ('Dr.', 'Médico Psiquiatra'),
        'Neuropsicología': ('Neuropsic.', 'Neuropsicólogo/a'),
        'Psicopedagogía': ('Psicoped.', 'Psicopedagogo/a'),
        'Educación Especial': ('Doc.', 'Docente en Educación Especial'),
        'Terapia Ocupacional': ('T.O.', 'Terapeuta Ocupacional'),
        'Fonoaudiología / Terapia de Lenguaje': ('Lic.', 'Fonoaudiólogo/a · Terapeuta de Lenguaje'),
        'Musicoterapia': ('M.T.', 'Musicoterapeuta'),
        'Arteterapia': ('Lic.', 'Arteterapeuta'),
        'Terapia Familiar y de Pareja': ('Lic.', 'Terapeuta Familiar y de Pareja'),
        'Otra': ('Lic.', 'Especialista en Salud y Bienestar')
    }
    prefijo_profesional, nomenclatura_default = _prof_defaults.get(especialidad_profesional, ('Lic.', especialidad_profesional))

    # Asegurar columnas de especialidad/prefijo
    for _ec, _ed in [('especialidad_profesional', "TEXT DEFAULT 'Psicología'"), ('prefijo_profesional', "TEXT DEFAULT 'Psic.'"), ('nomenclatura', "TEXT DEFAULT 'Psicólogo Clínico'")]:
        try:
            cursor.execute("PRAGMA table_info(usuarios)")
            if _ec not in [r[1] for r in cursor.fetchall()]:
                cursor.execute(f"ALTER TABLE usuarios ADD COLUMN {_ec} {_ed}")
        except Exception:
            pass

    # Mapeo oficial de permisos según paquete + profesión seleccionada
    # Básico: Agenda, Autoagenda, Confirmaciones WhatsApp y Finanzas
    # Estándar: Básico + Registro, Evoluciones, Pizarra, Herramientas
    # Profesional Full: Todo + Examen Mental, Tests, Recursos Terapéuticos y Talleres/Grupos
    if plan == 'basico':
        locks = {
            'bloqueo_agenda': 0, 'bloqueo_confirmaciones': 0, 'bloqueo_finanzas': 0, 'bloqueo_mensajes': 0,
            'bloqueo_registro': 1, 'bloqueo_registro_rapido': 0, 'bloqueo_evoluciones': 1,
            'bloqueo_pizarra': 1, 'bloqueo_herramientas': 1,
            'bloqueo_examen_mental': 1, 'bloqueo_tests': 1, 'bloqueo_recursos': 1, 'bloqueo_talleres': 1,
        }
        plan_label = 'Plan Básico'
    elif plan == 'profesional':
        locks = {
            'bloqueo_agenda': 0, 'bloqueo_confirmaciones': 0, 'bloqueo_finanzas': 0, 'bloqueo_mensajes': 0,
            'bloqueo_registro': 0, 'bloqueo_registro_rapido': 0, 'bloqueo_evoluciones': 0,
            'bloqueo_pizarra': 0, 'bloqueo_herramientas': 0,
            'bloqueo_examen_mental': 0, 'bloqueo_tests': 0, 'bloqueo_recursos': 0, 'bloqueo_talleres': 0,
        }
        plan_label = 'Plan Profesional Full'
    else:
        plan = 'estandar'
        locks = {
            'bloqueo_agenda': 0, 'bloqueo_confirmaciones': 0, 'bloqueo_finanzas': 0, 'bloqueo_mensajes': 0,
            'bloqueo_registro': 0, 'bloqueo_registro_rapido': 0, 'bloqueo_evoluciones': 0,
            'bloqueo_pizarra': 0, 'bloqueo_herramientas': 0,
            'bloqueo_examen_mental': 1, 'bloqueo_tests': 1, 'bloqueo_recursos': 1, 'bloqueo_talleres': 1,
        }
        plan_label = 'Plan Estándar'

    # Ajuste automático de módulos clínicos según la profesión
    if especialidad_profesional in ('Terapia Ocupacional', 'Fonoaudiología / Terapia de Lenguaje', 'Musicoterapia', 'Arteterapia', 'Educación Especial', 'Otra'):
        locks['bloqueo_examen_mental'] = 1
        locks['bloqueo_tests'] = 1
    elif especialidad_profesional == 'Psicopedagogía':
        locks['bloqueo_examen_mental'] = 1
    
    try:
        import datetime
        now_dt = datetime.datetime.now()
        expiry_dt = now_dt + datetime.timedelta(days=dias_prueba)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M:%S")

        clean_name = f"psic.{(nombres or '').strip()}{(apellidos or '').strip()}".lower().replace(" ", "")
        if not clean_name or clean_name == "psic.":
            clean_slug = f"psic.{username.lower()}"
        else:
            import unicodedata, re
            clean_slug = re.sub(r'[^a-z0-9\.]', '', unicodedata.normalize('NFD', clean_name))

        # Verificación progresiva: solo se habilita en directorio si trae título y federación
        mostrar_dir = 1 if (foto_titulo and federacion) else 0

        cursor.execute("""
            INSERT INTO usuarios (
                username, password_hash, nombres, apellidos, email, email_publico,
                cedula, estudios, federacion, foto_titulo, foto_documento,
                especialidad_profesional, prefijo_profesional, nomenclatura,
                role, activo, primer_inicio, mostrar_en_directorio,
                fecha_registro, fecha_expiracion_prueba, suscripcion_paga, slug,
                bloqueo_agenda, bloqueo_confirmaciones, bloqueo_finanzas, bloqueo_mensajes,
                bloqueo_registro, bloqueo_registro_rapido, bloqueo_evoluciones,
                bloqueo_pizarra, bloqueo_herramientas,
                bloqueo_examen_mental, bloqueo_tests, bloqueo_recursos, bloqueo_talleres
            )
            VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                'psicologo', 1, 1, ?,
                ?, ?, 0, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?,
                ?, ?, ?, ?
            )
        """, (
            username, password_hash, nombres, apellidos, email, email,
            cedula, estudios, federacion, foto_titulo, foto_documento,
            especialidad_profesional, prefijo_profesional, nomenclatura_default,
            mostrar_dir,
            now_str, expiry_str, clean_slug,
            locks['bloqueo_agenda'], locks['bloqueo_confirmaciones'], locks['bloqueo_finanzas'], locks['bloqueo_mensajes'],
            locks['bloqueo_registro'], locks['bloqueo_registro_rapido'], locks['bloqueo_evoluciones'],
            locks['bloqueo_pizarra'], locks['bloqueo_herramientas'],
            locks['bloqueo_examen_mental'], locks['bloqueo_tests'], locks['bloqueo_recursos'], locks['bloqueo_talleres']
        ))
        db.commit()

        # Enviar correo de bienvenida con credenciales al profesional recién creado
        email_sent = False
        if email and '@' in email:
            try:
                from app import send_email_async
                full_prof_name = f"{prefijo_profesional} {nombres} {apellidos}".strip()
                subject = "🌿 ¡Bienvenido/a a Espacio Terapéutico!"
                html_welcome = f"""
                <div style="font-family:'Segoe UI',Arial,sans-serif; max-width:560px; margin:0 auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:14px; overflow:hidden;">
                    <div style="background:linear-gradient(135deg,#702e5e,#9d4edd); padding:24px; text-align:center; color:#ffffff;">
                        <h2 style="margin:0; font-size:20px;">🌿 Espacio Terapéutico</h2>
                        <p style="margin:6px 0 0; font-size:13px; opacity:0.92;">Tu consultorio digital está listo</p>
                    </div>
                    <div style="padding:24px; color:#1e293b; font-size:14px; line-height:1.6;">
                        <p>Hola <strong>{full_prof_name}</strong>,</p>
                        <p>Tu cuenta profesional ha sido creada en <strong>Espacio Terapéutico</strong> ({plan_label} · {dias_prueba} días de prueba).</p>
                        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:14px 16px; margin:16px 0;">
                            <p style="margin:4px 0;"><strong>Usuario:</strong> <code>{username}</code></p>
                            <p style="margin:4px 0;"><strong>Vigencia de prueba hasta:</strong> {expiry_str[:10]}</p>
                        </div>
                        <p style="background:#f0f9ff; border:1px solid #bae6fd; border-radius:10px; padding:12px 14px; font-size:13px; color:#0c4a6e;">
                            🔒 <strong>Por tu seguridad, no enviamos contraseñas por correo.</strong><br>
                            Para crear o restablecer tu contraseña, haz clic en <strong>«¿Olvidaste tu contraseña?»</strong> en la pantalla de ingreso y solicita un código de 6 dígitos a este correo.
                        </p>
                        <p style="text-align:center; margin:22px 0;">
                            <a href="https://www.espacioterapeutico.net/login" style="display:inline-block; background:#702e5e; color:#ffffff; text-decoration:none; padding:12px 24px; border-radius:8px; font-weight:700;">Ingresar a mi Consultorio</a>
                        </p>
                    </div>
                    <div style="background:#f1f5f9; padding:14px 20px; text-align:center; font-size:12px; color:#64748b; border-top:1px solid #e2e8f0;">
                        Este es un mensaje automático enviado desde una <strong>cuenta no monitoreada</strong>. Por favor no respondas a este correo.
                    </div>
                </div>
                """
                send_email_async(email, subject, html_welcome)
                email_sent = True
            except Exception as _we_err:
                print("[SMTP] Aviso enviando bienvenida a profesional:", _we_err)

        return jsonify({
            'success': f'Profesional creado en modo Express ({plan_label} · {dias_prueba} días).' + (' Credenciales enviadas por correo.' if email_sent else ''),
            'plan_label': plan_label,
            'dias_prueba': dias_prueba,
            'username': username,
            'slug': clean_slug,
            'fecha_expiracion': expiry_str[:10],
            'email_sent': email_sent
        })
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al registrar psicólogo: {str(e)}'}), 500



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/toggle-active', methods=['POST'])
@login_required
def superadmin_toggle_active(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE id = ? AND role = 'psicologo'", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    new_status = 0 if row['activo'] == 1 else 1
    if new_status == 1:
        import datetime
        now_dt = datetime.datetime.now()
        expiry_dt = now_dt + datetime.timedelta(days=30)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("UPDATE usuarios SET activo = 1, fecha_registro = COALESCE(fecha_registro, ?), fecha_expiracion_prueba = ? WHERE id = ?", (now_str, expiry_str, user_id))
        db.commit()

        # Enviar correo de aprobación y notificación Push al psicólogo
        try:
            email_target = row['email'] or (row['username'] if '@' in row['username'] else None)
            full_name_psic = f"Psic. {row['nombres'] or ''} {row['apellidos'] or ''}".strip() or row['username']
            exp_display = expiry_dt.strftime("%d/%m/%Y")
            
            if email_target:
                from app import send_psychologist_approved_email
                send_psychologist_approved_email(email_target, full_name_psic, row['username'], exp_display)

            from app import send_fcm_notification
            send_fcm_notification(
                user_id=user_id,
                title="🎉 ¡Tu Cuenta ha sido Aprobada!",
                body="Tus credenciales han sido verificadas con éxito. Ya puedes iniciar sesión y disfrutar de tu mes de prueba gratuito.",
                url="/"
            )
        except Exception as _ex_ap:
            print(f"[APPROVAL NOTIFICATION ERROR]: {_ex_ap}")
    else:
        cursor.execute("UPDATE usuarios SET activo = 0 WHERE id = ?", (user_id,))
        db.commit()

    return jsonify({'success': 'Estado de suscripción actualizado.', 'activo': new_status})


@admin_bp.route('/api/superadmin/therapists/<int:user_id>/approve', methods=['POST'])
@login_required
def superadmin_approve_therapist(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE id = ? AND role = 'psicologo'", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
    row = dict(row)
        
    import datetime
    now_dt = datetime.datetime.now()
    expiry_dt = now_dt + datetime.timedelta(days=30)
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M:%S")
    
    cursor.execute("UPDATE usuarios SET activo = 1, fecha_registro = COALESCE(fecha_registro, ?), fecha_expiracion_prueba = ? WHERE id = ?", (now_str, expiry_str, user_id))
    db.commit()

    # Enviar correo de aprobación y notificación Push al psicólogo
    try:
        email_target = row['email'] or (row['username'] if '@' in row['username'] else None)
        full_name_psic = f"Psic. {row['nombres'] or ''} {row['apellidos'] or ''}".strip() or row['username']
        exp_display = expiry_dt.strftime("%d/%m/%Y")
        
        if email_target:
            from app import send_psychologist_approved_email
            send_psychologist_approved_email(email_target, full_name_psic, row['username'], exp_display)

        from app import send_fcm_notification
        send_fcm_notification(
            user_id=user_id,
            title="🎉 ¡Tu Cuenta ha sido Aprobada!",
            body="Tus credenciales han sido verificadas con éxito. Ya puedes iniciar sesión y disfrutar de tu mes de prueba gratuito.",
            url="/"
        )
    except Exception as _ex_ap:
        print(f"[APPROVAL NOTIFICATION ERROR]: {_ex_ap}")

    return jsonify({
        'success': f'¡Cuenta de {row.get("nombres") or row["username"]} aprobada exitosamente! Se le ha enviado el correo de activación.',
        'activo': 1
    })



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/toggle-subscription', methods=['POST'])
@login_required
def superadmin_toggle_subscription(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT suscripcion_paga FROM usuarios WHERE id = ? AND role = 'psicologo'", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    new_status = 0 if row['suscripcion_paga'] == 1 else 1
    cursor.execute("UPDATE usuarios SET suscripcion_paga = ? WHERE id = ?", (new_status, user_id))
    db.commit()
    return jsonify({'success': 'Estado de suscripción paga actualizado.', 'suscripcion_paga': new_status})



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/set-expiration', methods=['POST'])
@login_required
def superadmin_set_therapist_expiration(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    data = request.json or {}
    fecha_exp = data.get('fecha_expiracion') or data.get('fecha_expiracion_prueba')
    suscripcion_paga = 1 if data.get('suscripcion_paga') else 0
    
    if suscripcion_paga == 0:
        # Si se desactiva, forzar fecha de expiración a ayer a las 23:59:59
        yesterday_dt = datetime.datetime.now() - datetime.timedelta(days=1)
        fecha_exp = yesterday_dt.strftime('%Y-%m-%d 23:59:59')
    elif not fecha_exp:
        return jsonify({'error': 'Fecha de expiración/renovación es requerida.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id FROM usuarios WHERE id = ?", (user_id,))
    if not cursor.fetchone():
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    if len(str(fecha_exp)) == 10:
        fecha_exp = f"{fecha_exp} 23:59:59"
        
    cursor.execute("""
        UPDATE usuarios 
        SET fecha_expiracion_prueba = ?, suscripcion_paga = ? 
        WHERE id = ?
    """, (fecha_exp, suscripcion_paga, user_id))

    # Si el usuario pertenece a una clínica y es Director Admin o se solicitó aplicar a la clínica completa:
    cursor.execute("SELECT organizacion_id, tipo_clinica FROM usuarios WHERE id = ?", (user_id,))
    u_info = cursor.fetchone()
    if u_info and u_info['organizacion_id'] and (u_info['tipo_clinica'] == 1 or data.get('apply_to_clinic')):
        cursor.execute("""
            UPDATE usuarios 
            SET fecha_expiracion_prueba = ?, suscripcion_paga = ? 
            WHERE organizacion_id = ?
        """, (fecha_exp, suscripcion_paga, u_info['organizacion_id']))

    db.commit()

    email_status_msg = ""
    # Enviar correo de notificación de activación/renovación solo si la suscripción se marca como activa
    if suscripcion_paga == 1:
        try:
            cursor.execute("SELECT nombres, apellidos, username, email, email_publico FROM usuarios WHERE id = ?", (user_id,))
            usr = cursor.fetchone()
            if usr:
                u_dict = dict(usr)
                target_email = (u_dict.get('email') or u_dict.get('email_publico') or '').strip()
                if target_email:
                    full_name = f"{u_dict.get('nombres') or ''} {u_dict.get('apellidos') or ''}".strip() or u_dict.get('username')
                    try:
                        exp_dt = datetime.datetime.strptime(str(fecha_exp)[:10], '%Y-%m-%d')
                        exp_formatted = exp_dt.strftime('%d/%m/%Y')
                    except Exception:
                        exp_formatted = str(fecha_exp)[:10]
                    from app import send_subscription_renewed_email
                    send_subscription_renewed_email(target_email, full_name, exp_formatted)
                    email_status_msg = f"📧 Correo de renovación enviado a {target_email}"
                else:
                    email_status_msg = "⚠️ El psicólogo no tiene correo electrónico guardado. Usa '📋 Ficha' para agregarlo."
        except Exception as ex_mail:
            print("[SMTP] Error enviando correo de renovación:", ex_mail)
            email_status_msg = f"⚠️ Ocurrió una duda al enviar correo: {ex_mail}"

    res_text = '⛔ Suscripción desactivada inmediatamente.' if suscripcion_paga == 0 else 'Fecha de expiración / renovación actualizada con éxito.'
    return jsonify({'success': res_text, 'email_status': email_status_msg})



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/toggle-aviso-pago', methods=['POST'])
@login_required
def superadmin_toggle_aviso_pago(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT aviso_pago FROM usuarios WHERE id = ? AND role = 'psicologo'", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    new_status = 0 if row['aviso_pago'] == 1 else 1
    cursor.execute("UPDATE usuarios SET aviso_pago = ? WHERE id = ?", (new_status, user_id))
    db.commit()
    return jsonify({'success': True, 'aviso_pago': new_status})



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/toggle-directorio', methods=['POST'])
@login_required
def superadmin_toggle_directorio(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT COALESCE(mostrar_en_directorio, 1) as mostrar_en_directorio FROM usuarios WHERE id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    new_val = 0 if row['mostrar_en_directorio'] == 1 else 1
    cursor.execute("UPDATE usuarios SET mostrar_en_directorio = ? WHERE id = ?", (new_val, user_id))
    db.commit()
    return jsonify({'success': 'Visibilidad en directorio actualizada.', 'mostrar_en_directorio': new_val})



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/update-documents', methods=['POST'])
@login_required
def superadmin_update_therapist_documents(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    data = request.json or {}
    foto_titulo = data.get('foto_titulo')
    foto_documento = data.get('foto_documento')
    
    db = get_db()
    cursor = db.cursor()
    if foto_titulo is not None:
        cursor.execute("UPDATE usuarios SET foto_titulo = ? WHERE id = ?", (foto_titulo, user_id))
    if foto_documento is not None:
        cursor.execute("UPDATE usuarios SET foto_documento = ? WHERE id = ?", (foto_documento, user_id))
    db.commit()
    return jsonify({'success': 'Documento actualizado con éxito.'})



@admin_bp.route('/api/superadmin/therapists/<int:user_id>/reset-password', methods=['POST'])
@login_required
def superadmin_reset_therapist_password(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403

    data = request.json or {}
    custom_password = (data.get('password') or '').strip()

    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT id, username, nombres, apellidos, cedula, email, role
        FROM usuarios 
        WHERE id = ?
    """, (user_id,))
    target_user = cursor.fetchone()

    if not target_user:
        return jsonify({'error': 'El psicólogo seleccionado no existe.'}), 404

    # Determinar la nueva contraseña: clave personalizada o su cédula
    if custom_password:
        new_password = custom_password
    else:
        cedula_val = (target_user['cedula'] or '').strip()
        if not cedula_val:
            return jsonify({
                'error': f"El psicólogo {target_user['nombres']} {target_user['apellidos']} no tiene número de cédula registrado en su ficha. Debes ingresar una contraseña temporal."
            }), 400
        new_password = cedula_val

    if len(new_password) < 4:
        return jsonify({'error': 'La contraseña debe tener al menos 4 caracteres.'}), 400

    new_hash = generate_password_hash(new_password)

    # Actualizar contraseña y marcar primer_inicio = 1 para forzar cambio de clave al iniciar sesión
    cursor.execute("""
        UPDATE usuarios 
        SET password_hash = ?, primer_inicio = 1 
        WHERE id = ?
    """, (new_hash, user_id))
    db.commit()

    full_name = f"{target_user['nombres']} {target_user['apellidos']}".strip()
    return jsonify({
        'success': f'Contraseña de {full_name} reseteada exitosamente.',
        'new_password': new_password,
        'username': target_user['username'],
        'nombres': target_user['nombres'],
        'apellidos': target_user['apellidos'],
        'email': target_user['email']
    })



@admin_bp.route('/api/superadmin/support', methods=['GET'])
@login_required
def superadmin_get_support_tickets():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, usuario_id, rol_remitente, nombre_remitente, email_remitente, mensaje, fecha, leido FROM soporte ORDER BY id DESC")
    rows = cursor.fetchall()
    return jsonify([dict(r) for r in rows])



@admin_bp.route('/api/superadmin/support/<int:ticket_id>/mark-read', methods=['POST'])
@login_required
def superadmin_mark_ticket_read(ticket_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("UPDATE soporte SET leido = 1 WHERE id = ?", (ticket_id,))
    db.commit()
    return jsonify({'success': 'Ticket marcado como leído.'})



@admin_bp.route('/api/superadmin/support/<int:ticket_id>', methods=['DELETE'])
@login_required
def superadmin_delete_ticket(ticket_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM soporte WHERE id = ?", (ticket_id,))
    db.commit()
    return jsonify({'success': 'Ticket eliminado.'})


# ==========================================
# SUPERADMIN: MONITOR DE DISPOSITIVOS Y APPS DE PACIENTES
# ==========================================
@admin_bp.route('/api/superadmin/patient-devices', methods=['GET'])
@login_required
def superadmin_get_patient_devices():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403

    db = get_db()
    cursor = db.cursor()
    from app import ensure_fcm_table_and_columns
    ensure_fcm_table_and_columns(cursor)

    # 1. Obtener todos los pacientes con datos de su terapeuta
    cursor.execute("""
        SELECT 
            p.id as patient_id,
            p.nombres,
            p.apellidos,
            p.cedula,
            p.telefono,
            p.username,
            p.psicologo_id,
            p.estado,
            p.ultimo_acceso,
            u.nombres as psic_nombres,
            u.apellidos as psic_apellidos
        FROM pacientes p
        LEFT JOIN usuarios u ON p.psicologo_id = u.id
        WHERE (p.fecha_baja IS NULL OR p.fecha_baja = '')
        ORDER BY p.nombres ASC, p.apellidos ASC
    """)
    pacientes_rows = [dict(r) for r in cursor.fetchall()]

    # 2. Obtener todas las suscripciones activas asociadas a pacientes
    cursor.execute("""
        SELECT id, patient_id, token, device_id, dispositivo_info, actualizado_en
        FROM fcm_subscriptions
        WHERE patient_id IS NOT NULL AND token IS NOT NULL AND TRIM(token) != ''
        ORDER BY actualizado_en DESC
    """)
    sub_rows = [dict(r) for r in cursor.fetchall()]

    # Agrupar suscripciones por patient_id
    subs_by_patient = {}
    for s in sub_rows:
        pid = s['patient_id']
        if pid not in subs_by_patient:
            subs_by_patient[pid] = []
        subs_by_patient[pid].append(s)

    # 3. Obtener suscripciones anónimas (Testers de Google Play / Visitas sin cuenta iniciada)
    cursor.execute("""
        SELECT id, device_id, token, dispositivo_info, actualizado_en
        FROM fcm_subscriptions
        WHERE patient_id IS NULL AND user_id IS NULL AND token IS NOT NULL AND TRIM(token) != ''
        ORDER BY actualizado_en DESC, id DESC
    """)
    anon_rows = [dict(r) for r in cursor.fetchall()]

    def parse_device_info(ua):
        ua_str = ua or ''
        clean_name = "Navegador Web"
        if 'Android' in ua_str:
            clean_name = "📱 Android"
            if 'wv' in ua_str or 'Version/' in ua_str:
                clean_name = "📱 App Android (Google Play)"
            elif 'SamsungBrowser' in ua_str:
                clean_name = "📱 Samsung Android"
            elif 'Chrome' in ua_str:
                clean_name = "📱 Chrome Android"
        elif 'iPhone' in ua_str or 'iPad' in ua_str:
            clean_name = "🍎 iPhone / iOS"
        elif 'Windows' in ua_str:
            clean_name = "💻 Windows PC"
        elif 'Macintosh' in ua_str:
            clean_name = "💻 Mac"
        return clean_name

    anonymous_summary = []
    for dev in anon_rows:
        anonymous_summary.append({
            'sub_id': dev['id'],
            'device_id': dev.get('device_id') or f"tester_{dev['id']}",
            'device_type': parse_device_info(dev.get('dispositivo_info')),
            'raw_ua': dev.get('dispositivo_info') or '',
            'actualizado_en': dev.get('actualizado_en') or 'Desconocida'
        })

    # 4. Construir lista final de pacientes
    result_list = []
    connected_count = 0
    total_devices_count = len(sub_rows)

    for p in pacientes_rows:
        pid = p['patient_id']
        p_subs = subs_by_patient.get(pid, [])
        has_app = len(p_subs) > 0
        if has_app:
            connected_count += 1

        psic_name = f"{p.get('psic_nombres') or ''} {p.get('psic_apellidos') or ''}".strip() or "No asignado"
        
        # Limpiar info de dispositivos para el frontend
        devices_summary = []
        for dev in p_subs:
            devices_summary.append({
                'sub_id': dev['id'],
                'device_id': dev.get('device_id') or 'ID no registrado',
                'device_type': parse_device_info(dev.get('dispositivo_info')),
                'raw_ua': dev.get('dispositivo_info') or '',
                'actualizado_en': dev.get('actualizado_en') or 'Desconocida'
            })

        last_sync = p_subs[0].get('actualizado_en') if p_subs else None

        result_list.append({
            'patient_id': pid,
            'nombre_completo': f"{p.get('nombres') or ''} {p.get('apellidos') or ''}".strip(),
            'cedula': p.get('cedula') or 'S/C',
            'telefono': p.get('telefono') or '',
            'username': p.get('username') or '',
            'psicologo': psic_name,
            'estado': p.get('estado') or 'activo',
            'has_app': has_app,
            'devices_count': len(p_subs),
            'devices': devices_summary,
            'last_sync': last_sync,
            'ultimo_acceso': p.get('ultimo_acceso')
        })

    # Ordenar: primero los que tienen app (más recientes), luego los que no
    result_list.sort(key=lambda x: (1 if x['has_app'] else 0, x['last_sync'] or '', x['ultimo_acceso'] or ''), reverse=True)

    stats = {
        'total_patients': len(pacientes_rows),
        'connected_patients': connected_count,
        'unconnected_patients': len(pacientes_rows) - connected_count,
        'patient_devices': total_devices_count,
        'anonymous_devices': len(anonymous_summary),
        'total_devices': total_devices_count + len(anonymous_summary),
        'adoption_rate': round((connected_count / len(pacientes_rows) * 100), 1) if pacientes_rows else 0
    }

    return jsonify({
        'success': True,
        'stats': stats,
        'patients': result_list,
        'anonymous_devices': anonymous_summary
    })


@admin_bp.route('/api/superadmin/patient-devices/<int:patient_id>/test-push', methods=['POST'])
@login_required
def superadmin_test_patient_push(patient_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT nombres, apellidos FROM pacientes WHERE id = ?", (patient_id,))
    pac = cursor.fetchone()
    if not pac:
        return jsonify({'error': 'Paciente no encontrado'}), 404

    pac_nombre = f"{pac['nombres']} {pac['apellidos']}".strip()
    from app import send_fcm_notification
    res = send_fcm_notification(
        patient_id=patient_id,
        title="🔔 Notificación de Prueba (Espacio Terapéutico)",
        body=f"Hola {pac_nombre}, esta es una prueba enviada desde la administración para verificar la conexión de tu teléfono.",
        url="/#patient-home"
    )

    if res and res.get('success') and res.get('tokens_count', 0) > 0:
        return jsonify({
            'success': True,
            'message': f"Notificación enviada con éxito a {res.get('tokens_count')} dispositivo(s) de {pac_nombre}.",
            'tokens_count': res.get('tokens_count'),
            'results': res.get('results', [])
        })
    else:
        err_msg = (res.get('error') if res else None) or "No se pudo entregar el mensaje o no hay dispositivos activos registrados."
        return jsonify({
            'success': False,
            'error': err_msg
        }), 400


@admin_bp.route('/api/superadmin/anonymous-devices/<int:sub_id>/test-push', methods=['POST'])
@login_required
def superadmin_test_anonymous_push(sub_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, token, dispositivo_info FROM fcm_subscriptions WHERE id = ? AND patient_id IS NULL", (sub_id,))
    sub = cursor.fetchone()
    if not sub or not sub['token']:
        return jsonify({'error': 'Dispositivo no encontrado o sin token push válido.'}), 404

    from app import send_fcm_notification
    res = send_fcm_notification(
        tokens_list=[sub['token']],
        title="🔔 Notificación de Prueba (Espacio Terapéutico)",
        body="¡Hola Tester! Esta es una prueba de notificación push en tu teléfono para verificar que la app de Espacio Terapéutico está activa.",
        url="/#patient-home"
    )

    if res and res.get('success') and res.get('tokens_count', 0) > 0:
        return jsonify({
            'success': True,
            'message': f"Notificación enviada con éxito al dispositivo tester #{sub_id}.",
            'tokens_count': res.get('tokens_count'),
            'results': res.get('results', [])
        })
    else:
        err_msg = (res.get('error') if res else None) or "No se pudo entregar el mensaje al dispositivo."
        return jsonify({'success': False, 'error': err_msg}), 400


@admin_bp.route('/api/superadmin/anonymous-devices/<int:sub_id>/delete', methods=['POST'])
@login_required
def superadmin_delete_anonymous_device(sub_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403

    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM fcm_subscriptions WHERE id = ? AND patient_id IS NULL AND user_id IS NULL", (sub_id,))
    deleted = cursor.rowcount
    db.commit()
    return jsonify({'success': True, 'deleted': deleted})


@admin_bp.route('/api/superadmin/patient-devices/<int:patient_id>/unlink', methods=['POST'])
@login_required
def superadmin_unlink_patient_devices(patient_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403

    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM fcm_subscriptions WHERE patient_id = ?", (patient_id,))
    deleted = cursor.rowcount
    db.commit()
    return jsonify({'success': True, 'deleted_devices': deleted})


@admin_bp.route('/api/superadmin/broadcast-push', methods=['POST'])
@login_required
def superadmin_broadcast_push():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or "🌟 Espacio Terapéutico").strip()
    body = (data.get('body') or "Recuerda entrar a Espacio Terapéutico y chequear tus últimas actualizaciones del proceso terapéutico.").strip()
    target = data.get('target', 'all')
    url = (data.get('url') or "/#patient-home").strip()

    db = get_db()
    cursor = db.cursor()
    from app import ensure_fcm_table_and_columns, send_fcm_notification
    ensure_fcm_table_and_columns(cursor)

    target_desc = "todos los dispositivos (Pacientes y Testers)"
    if target == 'all':
        cursor.execute("SELECT DISTINCT token FROM fcm_subscriptions WHERE token IS NOT NULL AND TRIM(token) != ''")
        target_desc = "todos los dispositivos (Pacientes y Testers)"
    elif target == 'testers':
        cursor.execute("SELECT DISTINCT token FROM fcm_subscriptions WHERE patient_id IS NULL AND user_id IS NULL AND token IS NOT NULL AND TRIM(token) != ''")
        target_desc = "dispositivos de Testers (sin cuenta)"
    else:
        cursor.execute("SELECT DISTINCT token FROM fcm_subscriptions WHERE patient_id IS NOT NULL AND token IS NOT NULL AND TRIM(token) != ''")
        target_desc = "dispositivos de Pacientes con cuenta"
    
    token_rows = cursor.fetchall()
    tokens = [r[0] if isinstance(r, (tuple, list)) else r['token'] for r in token_rows]
    tokens = list(dict.fromkeys([t for t in tokens if t and t.strip()]))

    if not tokens:
        return jsonify({
            'success': False,
            'error': f'No se encontraron dispositivos registrados para el grupo seleccionado ({target_desc}).'
        }), 400

    # 1. Enviar el Push masivo mediante FCM v1
    res = send_fcm_notification(
        tokens_list=tokens,
        title=title,
        body=body,
        url=url
    )

    # 2. Registrar en la campanita de todos los pacientes destinatarios
    try:
        now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cursor.execute("SELECT DISTINCT patient_id FROM fcm_subscriptions WHERE patient_id IS NOT NULL")
        patient_ids = [r[0] for r in cursor.fetchall() if r[0]]
        for pid in patient_ids:
            cursor.execute("""
                INSERT INTO notificaciones_pacientes (paciente_id, tipo, titulo, mensaje, link, icon, fecha, leida)
                VALUES (?, 'general', ?, ?, ?, '🌟', ?, 0)
            """, (pid, title, body, url, now_str))
        db.commit()
    except Exception as _ex_ins:
        print("Aviso al insertar notificaciones masivas en campanita:", _ex_ins)

    return jsonify({
        'success': True,
        'message': f"Notificación masiva enviada con éxito a {len(tokens)} dispositivo(s) activo(s).",
        'tokens_count': len(tokens),
        'result': res
    })



@admin_bp.route('/api/sync/auto-backup', methods=['POST', 'GET'])
def auto_backup():
    if not session.get('user_id'):
        return jsonify({'error': 'No autenticado.'}), 401
    if session.get('role') not in ('superadmin', 'admin'):
        return jsonify({'error': 'Acceso denegado. Se requiere sesión de SuperAdmin.'}), 403
    path = create_automatic_backup()
    return jsonify({'success': True, 'backup': path})



@admin_bp.route('/api/cron/hourly-tool-reminders', methods=['GET', 'POST'])
def cron_hourly_tool_reminders():
    if not session.get('user_id'):
        return jsonify({'error': 'No autenticado.'}), 401
    if session.get('role') not in ('superadmin', 'admin'):
        return jsonify({'error': 'Acceso denegado. Se requiere sesión de SuperAdmin.'}), 403
    try:
        count = send_hourly_patient_tool_reminders()
        return jsonify({'success': True, 'reminders_sent': count})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



def _ensure_password_reset_codes_table(db):
    cursor = db.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_type TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            code_hash TEXT NOT NULL,
            attempts INTEGER DEFAULT 0,
            expires_at REAL NOT NULL,
            created_at REAL NOT NULL,
            used INTEGER DEFAULT 0
        )
    """)
    db.commit()


def _normalize_cedula_digits(val):
    import re
    raw = re.sub(r'[^a-zA-Z0-9]', '', str(val or '')).lower()
    digits = re.sub(r'\D', '', raw)
    return raw, digits


def _find_account_by_email_and_cedula(cursor, email_norm, cedula_input):
    in_raw, in_digits = _normalize_cedula_digits(cedula_input)
    if not email_norm or not in_raw:
        return None

    # 1. Buscar en profesionales (usuarios)
    cursor.execute("""
        SELECT id, username, nombres, apellidos, email, email_publico, cedula
        FROM usuarios
        WHERE LOWER(TRIM(COALESCE(email, ''))) = ? OR LOWER(TRIM(COALESCE(email_publico, ''))) = ?
    """, (email_norm, email_norm))
    for r in cursor.fetchall():
        c_raw, c_digits = _normalize_cedula_digits(r['cedula'])
        if c_raw and (c_raw == in_raw or (in_digits and c_digits and c_digits == in_digits)):
            real_email = (r['email'] or r['email_publico'] or '').strip()
            return {
                'account_type': 'usuario',
                'account_id': r['id'],
                'username': r['username'],
                'nombre': f"{r['nombres'] or ''} {r['apellidos'] or ''}".strip() or r['username'],
                'email': real_email
            }

    # 2. Buscar en pacientes
    cursor.execute("""
        SELECT id, username, nombres, apellidos, email, cedula
        FROM pacientes
        WHERE LOWER(TRIM(COALESCE(email, ''))) = ?
    """, (email_norm,))
    for r in cursor.fetchall():
        c_raw, c_digits = _normalize_cedula_digits(r['cedula'])
        if c_raw and (c_raw == in_raw or (in_digits and c_digits and c_digits == in_digits)):
            return {
                'account_type': 'paciente',
                'account_id': r['id'],
                'username': r['username'],
                'nombre': f"{r['nombres'] or ''} {r['apellidos'] or ''}".strip() or r['username'],
                'email': (r['email'] or '').strip()
            }

    return None


@admin_bp.route('/api/auth/request-email-recovery', methods=['POST'])
def auth_request_email_recovery():
    import secrets, time as _t
    data = request.json or {}
    email_norm = (data.get('email') or '').strip().lower()
    cedula_input = (data.get('cedula') or '').strip()

    if not email_norm or '@' not in email_norm or not cedula_input:
        return jsonify({'error': 'Debes ingresar tu correo electrónico y tu cédula.'}), 400

    neutral_msg = 'Si el correo y la cédula coinciden con una cuenta registrada, te enviamos un código de 6 dígitos (y tu usuario) a tu correo electrónico.'

    db = get_db()
    _ensure_password_reset_codes_table(db)
    cursor = db.cursor()
    acc = _find_account_by_email_and_cedula(cursor, email_norm, cedula_input)
    if not acc or not acc.get('email'):
        return jsonify({'success': neutral_msg}), 200

    now_ts = _t.time()
    # Rate limit: máx. 1 solicitud cada 60 segundos por cuenta
    cursor.execute("""
        SELECT created_at FROM password_reset_codes
        WHERE account_type = ? AND account_id = ?
        ORDER BY id DESC LIMIT 1
    """, (acc['account_type'], acc['account_id']))
    last_row = cursor.fetchone()
    if last_row and (now_ts - float(last_row['created_at'] or 0)) < 60:
        return jsonify({'error': 'Ya enviamos un código recientemente. Espera 1 minuto antes de solicitar otro.'}), 429

    # Invalidar códigos previos y crear nuevo código criptográfico de 6 dígitos (válido 15 min)
    cursor.execute(
        "UPDATE password_reset_codes SET used = 1 WHERE account_type = ? AND account_id = ? AND used = 0",
        (acc['account_type'], acc['account_id'])
    )
    code = f"{secrets.randbelow(1000000):06d}"
    code_hash = generate_password_hash(code)
    expires_at = now_ts + 900  # 15 minutos
    cursor.execute("""
        INSERT INTO password_reset_codes (account_type, account_id, email, code_hash, attempts, expires_at, created_at, used)
        VALUES (?, ?, ?, ?, 0, ?, ?, 0)
    """, (acc['account_type'], acc['account_id'], acc['email'], code_hash, expires_at, now_ts))
    db.commit()

    try:
        from app import send_email_async
        subject = "🔐 Código de Recuperación de Cuenta — Espacio Terapéutico"
        html_body = f"""
        <div style="font-family:'Segoe UI',Arial,sans-serif; max-width:540px; margin:0 auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:14px; overflow:hidden;">
            <div style="background:linear-gradient(135deg,#702e5e,#9d4edd); padding:22px; text-align:center; color:#ffffff;">
                <h2 style="margin:0; font-size:19px;">🔐 Recuperación de Acceso</h2>
                <p style="margin:5px 0 0; font-size:13px; opacity:0.92;">Espacio Terapéutico</p>
            </div>
            <div style="padding:24px; color:#1e293b; font-size:14px; line-height:1.6;">
                <p>Hola <strong>{acc['nombre']}</strong>,</p>
                <p>Recibimos una solicitud para recuperar tu acceso. Aquí tienes tus datos:</p>
                <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:14px 16px; margin:14px 0; text-align:center;">
                    <div style="font-size:12px; color:#64748b; margin-bottom:4px;">Tu nombre de usuario es:</div>
                    <div style="font-size:16px; font-weight:700; color:#0f172a; margin-bottom:14px;">{acc['username']}</div>
                    <div style="font-size:12px; color:#64748b; margin-bottom:4px;">Código de verificación (válido por 15 minutos):</div>
                    <div style="font-size:28px; font-weight:800; letter-spacing:6px; color:#702e5e;">{code}</div>
                </div>
                <p style="font-size:12px; color:#64748b;">Este código es de un solo uso y caduca en 15 minutos. Si no solicitaste este cambio, puedes ignorar este correo de forma segura.</p>
            </div>
            <div style="background:#f1f5f9; padding:14px 20px; text-align:center; font-size:12px; color:#64748b; border-top:1px solid #e2e8f0;">
                Este es un mensaje automático enviado desde una <strong>cuenta no monitoreada</strong>. Por favor no respondas a este correo.
            </div>
        </div>
        """
        send_email_async(acc['email'], subject, html_body)
    except Exception as _rec_mail_err:
        print("[SMTP] Error enviando código de recuperación:", _rec_mail_err)

    return jsonify({'success': neutral_msg}), 200


@admin_bp.route('/api/auth/confirm-email-recovery', methods=['POST'])
def auth_confirm_email_recovery():
    import time as _t
    data = request.json or {}
    email_norm = (data.get('email') or '').strip().lower()
    cedula_input = (data.get('cedula') or '').strip()
    code_input = (data.get('code') or '').strip()
    new_password = (data.get('new_password') or '').strip()

    if not email_norm or not cedula_input or not code_input or not new_password:
        return jsonify({'error': 'Completa todos los campos requeridos.'}), 400
    if len(new_password) < 6:
        return jsonify({'error': 'La nueva contraseña debe tener al menos 6 caracteres.'}), 400

    db = get_db()
    _ensure_password_reset_codes_table(db)
    cursor = db.cursor()
    acc = _find_account_by_email_and_cedula(cursor, email_norm, cedula_input)
    if not acc:
        return jsonify({'error': 'Código incorrecto o expirado.'}), 400

    cursor.execute("""
        SELECT id, code_hash, attempts, expires_at
        FROM password_reset_codes
        WHERE account_type = ? AND account_id = ? AND used = 0
        ORDER BY id DESC LIMIT 1
    """, (acc['account_type'], acc['account_id']))
    row = cursor.fetchone()
    now_ts = _t.time()

    if not row or float(row['expires_at'] or 0) < now_ts or int(row['attempts'] or 0) >= 5:
        if row:
            cursor.execute("UPDATE password_reset_codes SET used = 1 WHERE id = ?", (row['id'],))
            db.commit()
        return jsonify({'error': 'El código expiró o superó el máximo de intentos. Solicita uno nuevo.'}), 400

    if not check_password_hash(row['code_hash'], code_input):
        new_attempts = int(row['attempts'] or 0) + 1
        mark_used = 1 if new_attempts >= 5 else 0
        cursor.execute("UPDATE password_reset_codes SET attempts = ?, used = ? WHERE id = ?", (new_attempts, mark_used, row['id']))
        db.commit()
        if mark_used:
            return jsonify({'error': 'Superaste el máximo de 5 intentos. Solicita un nuevo código.'}), 400
        return jsonify({'error': f'Código incorrecto. Te quedan {5 - new_attempts} intento(s).'}), 400

    # Código válido: actualizar contraseña SIN desactivar 2FA (Google Authenticator)
    new_hash = generate_password_hash(new_password)
    if acc['account_type'] == 'usuario':
        cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (new_hash, acc['account_id']))
    else:
        cursor.execute("UPDATE pacientes SET password_hash = ? WHERE id = ?", (new_hash, acc['account_id']))
    cursor.execute("UPDATE password_reset_codes SET used = 1 WHERE id = ?", (row['id'],))
    db.commit()

    # Alerta de seguridad al correo del titular
    try:
        from app import send_email_async
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        send_email_async(
            acc['email'],
            "🔔 Alerta de Seguridad: Contraseña actualizada — Espacio Terapéutico",
            f"""
            <div style="font-family:'Segoe UI',Arial,sans-serif; max-width:520px; margin:0 auto; padding:20px; border:1px solid #e2e8f0; border-radius:12px;">
                <h3 style="color:#702e5e; margin-top:0;">🔔 Contraseña actualizada</h3>
                <p>Hola <strong>{acc['nombre']}</strong>,</p>
                <p>Te informamos que la contraseña de tu cuenta (<strong>{acc['username']}</strong>) fue cambiada el <strong>{now_str}</strong>.</p>
                <p style="font-size:13px; color:#64748b;">Si no realizaste este cambio, comunícate de inmediato con soporte de Espacio Terapéutico.</p>
                <p style="font-size:11px; color:#94a3b8; border-top:1px solid #e2e8f0; padding-top:10px; margin-top:14px; text-align:center;">Este es un mensaje automático enviado desde una cuenta no monitoreada. Por favor no respondas a este correo.</p>
            </div>
            """
        )
    except Exception:
        pass

    return jsonify({'success': f'¡Contraseña actualizada con éxito! Ya puedes iniciar sesión con tu usuario ({acc["username"]}).'}), 200


@admin_bp.route('/api/auth/reset-password', methods=['POST'])
def auth_reset_password():
    data = request.json or {}
    username = (data.get('username') or '').strip()
    respuesta_1 = (data.get('respuesta_1') or '').strip().lower()
    respuesta_2 = (data.get('respuesta_2') or '').strip().lower()
    new_password = (data.get('new_password') or '').strip()
    
    if not username or not respuesta_1 or not respuesta_2 or not new_password:
        return jsonify({'error': 'Todos los campos son obligatorios.'}), 400

    if len(new_password) < 6:
        return jsonify({'error': 'La nueva contraseña debe tener al menos 6 caracteres.'}), 400

    db = get_db()
    cursor = db.cursor()

    # 1. Intentar en usuarios (psicólogos/admin)
    cursor.execute("""
        SELECT id, respuesta_seguridad_1_hash, respuesta_seguridad_2_hash 
        FROM usuarios 
        WHERE LOWER(username) = ?
    """, (username.lower(),))
    user_row = cursor.fetchone()

    if user_row and user_row['respuesta_seguridad_1_hash'] and user_row['respuesta_seguridad_2_hash']:
        match_1 = check_password_hash(user_row['respuesta_seguridad_1_hash'], respuesta_1)
        match_2 = check_password_hash(user_row['respuesta_seguridad_2_hash'], respuesta_2)
        if match_1 and match_2:
            new_hash = generate_password_hash(new_password)
            cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (new_hash, user_row['id']))
            db.commit()
            return jsonify({'success': 'Contraseña restablecida con éxito. Ya puedes iniciar sesión.'})
        else:
            return jsonify({'error': 'Respuestas a preguntas de seguridad incorrectas.'}), 401

    # 2. Intentar en pacientes
    cursor.execute("""
        SELECT id, respuesta_seguridad_1_hash, respuesta_seguridad_2_hash 
        FROM pacientes 
        WHERE LOWER(username) = ? OR cedula = ?
    """, (username.lower(), username))
    patient_row = cursor.fetchone()

    if patient_row and patient_row['respuesta_seguridad_1_hash'] and patient_row['respuesta_seguridad_2_hash']:
        match_1 = check_password_hash(patient_row['respuesta_seguridad_1_hash'], respuesta_1)
        match_2 = check_password_hash(patient_row['respuesta_seguridad_2_hash'], respuesta_2)
        if match_1 and match_2:
            new_hash = generate_password_hash(new_password)
            cursor.execute("UPDATE pacientes SET password_hash = ? WHERE id = ?", (new_hash, patient_row['id']))
            db.commit()
            try:
                import threading
                threading.Thread(target=sync_patient_to_firebase, args=(patient_row['id'],)).start()
            except Exception:
                pass
            return jsonify({'success': 'Contraseña restablecida con éxito. Ya puedes iniciar sesión.'})
        else:
            return jsonify({'error': 'Respuestas a preguntas de seguridad incorrectas.'}), 401

    return jsonify({'error': 'El usuario no existe o no tiene preguntas de seguridad configuradas.'}), 404

@admin_bp.route('/api/auth/verify-security-answers', methods=['POST'])
def auth_verify_security_answers():
    data = request.json or {}
    username = (data.get('username') or '').strip()
    respuesta_1 = (data.get('respuesta_1') or '').strip().lower()
    respuesta_2 = (data.get('respuesta_2') or '').strip().lower()
    
    if not username or not respuesta_1 or not respuesta_2:
        return jsonify({'error': 'Todos los campos son obligatorios.'}), 400

    db = get_db()
    cursor = db.cursor()

    # 1. Intentar en usuarios
    cursor.execute("SELECT respuesta_seguridad_1_hash, respuesta_seguridad_2_hash FROM usuarios WHERE LOWER(username) = ?", (username.lower(),))
    user_row = cursor.fetchone()

    if user_row and user_row['respuesta_seguridad_1_hash'] and user_row['respuesta_seguridad_2_hash']:
        if check_password_hash(user_row['respuesta_seguridad_1_hash'], respuesta_1) and check_password_hash(user_row['respuesta_seguridad_2_hash'], respuesta_2):
            return jsonify({'success': 'Respuestas correctas.'})
        return jsonify({'error': 'Respuestas a preguntas de seguridad incorrectas.'}), 401

    # 2. Intentar en pacientes
    cursor.execute("SELECT respuesta_seguridad_1_hash, respuesta_seguridad_2_hash FROM pacientes WHERE LOWER(username) = ? OR cedula = ?", (username.lower(), username))
    patient_row = cursor.fetchone()

    if patient_row and patient_row['respuesta_seguridad_1_hash'] and patient_row['respuesta_seguridad_2_hash']:
        if check_password_hash(patient_row['respuesta_seguridad_1_hash'], respuesta_1) and check_password_hash(patient_row['respuesta_seguridad_2_hash'], respuesta_2):
            return jsonify({'success': 'Respuestas correctas.'})
        return jsonify({'error': 'Respuestas a preguntas de seguridad incorrectas.'}), 401

    return jsonify({'error': 'El usuario no existe o no tiene preguntas de seguridad configuradas.'}), 404



@admin_bp.route('/api/admin/reset-test-data', methods=['POST'])
@login_required
def reset_test_data():
    db = get_db()
    cursor = db.cursor()
    try:
        tables_to_clear = [
            'agenda_finanzas',
            'sesiones',
            'pizarra_terapeutica',
            'notificaciones',
            'soporte',
            'pagos_notificados'
        ]
        for table in tables_to_clear:
            cursor.execute(f"DELETE FROM {table}")
            cursor.execute(f"DELETE FROM sqlite_sequence WHERE name='{table}'")
            
        cursor.execute("UPDATE pacientes SET psicologo_id = 1 WHERE cedula IN ('26540973', '84586641')")
        db.commit()
        
        # Sincronizar Firebase si corresponde
        try:
            sync_patient_to_firebase(3) # Leo
            sync_patient_to_firebase(7) # Eulogio
        except:
            pass
            
        return jsonify({'success': 'Datos de consultas, evoluciones y pagos restablecidos a cero con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@admin_bp.route('/api/admin/smtp-settings', methods=['GET', 'POST'])
@login_required
def admin_smtp_settings():
    db = get_db()
    cursor = db.cursor()
    
    keys = ['smtp_host', 'smtp_port', 'smtp_user', 'smtp_password', 'smtp_from_email', 'auto_welcome_email_active']
    
    if request.method == 'GET':
        settings = {}
        for key in keys:
            cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (key,))
            row = cursor.fetchone()
            settings[key] = row['valor'] if row else ""
        if not settings.get('smtp_host'):
            settings['smtp_host'] = 'smtp.gmail.com'
        if not settings.get('smtp_port'):
            settings['smtp_port'] = '587'
        if not settings.get('smtp_user'):
            settings['smtp_user'] = 'espacioterapeuticoapp@gmail.com'
        if not settings.get('smtp_password'):
            settings['smtp_password'] = 'kinygwxtkovrtsjp'
        if not settings.get('smtp_from_email'):
            settings['smtp_from_email'] = 'Espacio Terapéutico <espacioterapeuticoapp@gmail.com>'
        if not settings.get('auto_welcome_email_active'):
            settings['auto_welcome_email_active'] = '1'
        return jsonify(settings)
        
    data = request.json or {}
    try:
        for key in keys:
            if key in data:
                cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", (key, str(data[key]).strip()))
        db.commit()
        return jsonify({'success': 'Configuración de servidor SMTP actualizada con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al guardar configuración SMTP: {str(e)}'}), 500



@admin_bp.route('/api/admin/smtp-test', methods=['POST'])
@login_required
def admin_smtp_test():
    data = request.json or {}
    test_email = data.get('test_email', '').strip()
    if not test_email or '@' not in test_email:
        return jsonify({'error': 'Proporciona una dirección de correo válida para la prueba.'}), 400

    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        if 'ultimo_acceso' not in [c[1] for c in cursor.fetchall()]:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
            db.commit()
    except Exception:
        pass
    cursor.execute("""
        SELECT clave, valor FROM configuracion 
        WHERE clave IN ('smtp_host', 'smtp_port', 'smtp_user', 'smtp_password', 'smtp_from_email')
    """)
    cfg = {r['clave']: r['valor'] for r in cursor.fetchall()}
    
    smtp_host = data.get('smtp_host') or cfg.get('smtp_host', '').strip()
    smtp_port_raw = str(data.get('smtp_port') or cfg.get('smtp_port', '587')).strip()
    smtp_port = int(smtp_port_raw) if smtp_port_raw.isdigit() else 587
    smtp_user = data.get('smtp_user') or cfg.get('smtp_user', '').strip()
    smtp_pass = data.get('smtp_password') or cfg.get('smtp_password', '').strip()
    smtp_from = data.get('smtp_from_email') or cfg.get('smtp_from_email', '').strip() or f"Espacio Terapéutico <{smtp_user}>"

    if not smtp_host or not smtp_user or not smtp_pass:
        return jsonify({'error': 'Incompleto. Servidor Host, Usuario y Contraseña SMTP son requeridos.'}), 400

    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        msg = MIMEMultipart('alternative')
        msg['Subject'] = "🧪 Prueba de Conexión SMTP - Espacio Terapéutico"
        msg['From'] = smtp_from
        msg['To'] = test_email

        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; background: #f4f6f9;">
            <div style="max-width: 500px; margin: 0 auto; background: #fff; padding: 24px; border-radius: 12px; border: 1px solid #10b981;">
                <h2 style="color: #10b981; margin-top: 0;">✅ Servidor de Correo Operativo</h2>
                <p>¡Hola! Este es un correo de prueba enviado exitosamente desde <strong>Espacio Terapéutico</strong>.</p>
                <p><strong>Configuración Verificada:</strong></p>
                <ul>
                    <li>Servidor: <code>{smtp_host}:{smtp_port}</code></li>
                    <li>Usuario Remitente: <code>{smtp_user}</code></li>
                </ul>
                <p style="font-size: 12px; color: #64748b;">Tu plataforma ya está lista para enviar credenciales y notificaciones a psicólogos y consultantes.</p>
            </div>
        </div>
        """
        msg.attach(MIMEText(html_body, 'html', 'utf-8'))

        if smtp_port == 465:
            server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=12)
        else:
            server = smtplib.SMTP(smtp_host, smtp_port, timeout=12)
            server.starttls()

        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, [test_email], msg.as_string())
        server.quit()

        return jsonify({'success': f'¡Correo de prueba enviado con éxito a {test_email}!'})
    except Exception as e:
        return jsonify({'error': f'Falló la conexión SMTP: {str(e)}'}), 500



@admin_bp.route('/api/admin/profile-slug', methods=['GET', 'POST'])
@login_required
def admin_profile_slug():
    db = get_db()
    cursor = db.cursor()
    user_id = session['user_id']
    if request.method == 'GET':
        cursor.execute("SELECT id, nombres, apellidos, username, slug FROM usuarios WHERE id = ?", (user_id,))
        u = cursor.fetchone()
        if not u:
            return jsonify({'error': 'Usuario no encontrado.'}), 404
        
        current_slug = generate_default_slug_for_user(u)
        if not u['slug']:
            try:
                cursor.execute("UPDATE usuarios SET slug = ? WHERE id = ?", (current_slug, user_id))
                db.commit()
            except Exception:
                pass

        return jsonify({
            'id': u['id'],
            'username': u['username'],
            'slug': current_slug,
            'fast_booking_url': f"/agendar/{current_slug}",
            'registration_url': f"/registro/{current_slug}"
        })
    else:
        data = request.json or {}
        new_slug = str(data.get('slug', '')).strip().lower().replace(" ", "-")
        new_slug = re.sub(r'[^a-z0-9\.\-_]', '', new_slug)
        if not new_slug:
            return jsonify({'error': 'El identificador personalizado (slug) no puede estar vacío.'}), 400
        
        cursor.execute("SELECT id FROM usuarios WHERE (LOWER(slug) = ? OR LOWER(username) = ?) AND id != ?", (new_slug, new_slug, user_id))
        if cursor.fetchone():
            return jsonify({'error': 'El enlace personalizado ya está en uso por otro profesional.'}), 400
            
        cursor.execute("UPDATE usuarios SET slug = ? WHERE id = ?", (new_slug, user_id))
        db.commit()
        return jsonify({
            'success': 'Enlace personalizado actualizado con éxito.',
            'slug': new_slug,
            'fast_booking_url': f"/agendar/{new_slug}",
            'registration_url': f"/registro/{new_slug}"
        })



def ensure_usuarios_columns(db):
    try:
        cursor = db.cursor()
        cursor.execute("PRAGMA table_info(usuarios)")
        columns = [column[1] for column in cursor.fetchall()]
        needed_columns = {
            'especialidades': 'TEXT',
            'pais_ubicacion': 'TEXT',
            'poblaciones_json': 'TEXT',
            'nomenclatura': 'TEXT',
            'descripcion_biografia': 'TEXT',
            'modalidades_json': 'TEXT',
            'redes_sociales_json': 'TEXT',
            'terminos_condiciones': 'TEXT',
            'whatsapp_publico': 'TEXT',
            'email_publico': 'TEXT',
            'paleta_colores': 'TEXT',
            'blog_json': 'TEXT',
            'faq_json': 'TEXT',
            'especialidad_profesional': "TEXT DEFAULT 'Psicología'",
            'prefijo_profesional': "TEXT DEFAULT 'Psic.'"
        }
        for col_name, col_type in needed_columns.items():
            if col_name not in columns:
                cursor.execute(f"ALTER TABLE usuarios ADD COLUMN {col_name} {col_type}")
        db.commit()
    except Exception as e:
        print("Aviso ensure_usuarios_columns:", e)

@admin_bp.route('/api/public/landing-content', methods=['GET'])
def get_public_landing_content():
    """Obtiene el contenido editable de la portada principal y el directorio público de psicólogos."""
    db = get_db()
    ensure_usuarios_columns(db)
    cursor = db.cursor()
    
    # 1. Textos institucionales editables por el Superadmin
    cursor.execute("SELECT clave, valor FROM configuracion WHERE clave LIKE 'landing_%'")
    cfg_rows = cursor.fetchall()
    content = {r['clave']: r['valor'] for r in cfg_rows}
    
    # 2. Directorio de psicólogos activos (excluye cuenta de sistema 'admin')
    cursor.execute("""
        SELECT id, nombres, apellidos, username, slug, estudios, foto_titulo, foto_documento,
               nomenclatura, especialidad_profesional, prefijo_profesional,
               descripcion_biografia, modalidades_json, whatsapp_publico, email_publico, redes_sociales_json
        FROM usuarios 
        WHERE (COALESCE(activo, 1) = 1) 
          AND (COALESCE(mostrar_en_directorio, 1) = 1) 
          AND (COALESCE(suscripcion_paga, 0) = 1 OR role = 'superadmin')
          AND (role IS NULL OR role = '' OR role = 'psicologo' OR role = 'admin' OR role = 'superadmin')
          AND LOWER(username) NOT IN ('admin', 'superadmin')
        ORDER BY id ASC
    """)
    therapists_rows = cursor.fetchall()
    therapists = []
    for t in therapists_rows:
        slug = generate_default_slug_for_user(t)
        modalidades = json.loads(t['modalidades_json']) if t['modalidades_json'] else ["Online", "Presencial"]
        redes = json.loads(t['redes_sociales_json']) if t['redes_sociales_json'] else {}
        _pref = (t['prefijo_profesional'] or 'Psic.').strip()
        therapists.append({
            'id': t['id'],
            'nombres': t['nombres'] or 'Especialista',
            'apellidos': t['apellidos'] or '',
            'prefijo_profesional': _pref,
            'especialidad_profesional': t['especialidad_profesional'] or 'Psicología',
            'nombre_completo': f"{_pref} {t['nombres'] or ''} {t['apellidos'] or ''}".strip(),
            'slug': slug,
            'nomenclatura': t['nomenclatura'] or t['estudios'] or 'Psicólogo Clínico',
            'descripcion': t['descripcion_biografia'] or '',
            'foto': t['foto_titulo'] or '/static/logo.png',
            'modalidades': modalidades,
            'whatsapp': t['whatsapp_publico'] or '',
            'email': t['email_publico'] or '',
            'redes': redes,
            'url_perfil': f"/psic.{slug.replace('psic.', '') if slug.startswith('psic.') else slug}",
            'url_agendar': f"/agendar/{slug}",
            'url_registro': f"/registro/{slug}"
        })
        
    resp = jsonify({
        'content': content,
        'therapists': therapists
    })
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp



def serialize_public_therapist_dict(psych):
    psych = dict(psych) if not isinstance(psych, dict) else psych

    modalidades_raw = psych.get('modalidades_json')
    modalidades_data = {}
    modalidades_list = []
    
    if modalidades_raw:
        try:
            parsed = json.loads(modalidades_raw)
            if isinstance(parsed, dict):
                modalidades_data = parsed
                if parsed.get('online'): modalidades_list.append("Online")
                if parsed.get('presencial'): modalidades_list.append("Presencial")
                if parsed.get('domicilio'): modalidades_list.append("Domicilio")
            elif isinstance(parsed, list):
                modalidades_list = parsed
                for m in parsed:
                    modalidades_data[str(m).lower()] = True
        except Exception:
            modalidades_list = ["Online", "Presencial"]
            modalidades_data = {'online': True, 'presencial': True}
    else:
        modalidades_list = ["Online", "Presencial"]
        modalidades_data = {'online': True, 'presencial': True}

    try:
        redes_raw = psych.get('redes_sociales_json')
        redes = json.loads(redes_raw) if redes_raw else {}
    except Exception:
        redes = {}

    try:
        poblaciones_raw = psych.get('poblaciones_json')
        poblaciones = json.loads(poblaciones_raw) if poblaciones_raw else []
    except Exception:
        poblaciones = []

    try:
        blog_raw = psych.get('blog_json')
        blog_posts = json.loads(blog_raw) if blog_raw else []
    except Exception:
        blog_posts = []

    try:
        faq_raw = psych.get('faq_json')
        faqs = json.loads(faq_raw) if faq_raw else []
    except Exception:
        faqs = []

    paleta_colores = psych.get('paleta_colores') or 'violeta'
    foto_forma = psych.get('foto_forma') or (redes.get('foto_forma') if isinstance(redes, dict) else 'curvo') or 'curvo'
        
    clean_slug = generate_default_slug_for_user(psych)
    foto_url = psych.get('foto_perfil') or psych.get('foto_titulo') or '/static/logo.png'
    
    fuera_jornada_activo = False
    fuera_jornada_advertencia = ""
    fuera_jornada_perfiles = []
    duracion_default = 50
    try:
        cfg_vis = json.loads(psych.get('configuracion_horarios_visual') or '{}')
        fuera_jornada_activo = bool(cfg_vis.get('fuera_jornada_activo', False))
        fuera_jornada_advertencia = cfg_vis.get('fuera_jornada_advertencia', '')
        fuera_jornada_perfiles = cfg_vis.get('fuera_jornada_perfiles', [])
        fuera_jornada_bloqueos = cfg_vis.get('fuera_jornada_bloqueos', [])
        duracion_default = int(cfg_vis.get('duracion', 50))
    except Exception:
        pass
    
    _pref_pub = (psych.get('prefijo_profesional') or 'Psic.').strip()
    return {
        'id': psych.get('id'),
        'nombres': psych.get('nombres') or '',
        'apellidos': psych.get('apellidos') or '',
        'prefijo_profesional': _pref_pub,
        'especialidad_profesional': psych.get('especialidad_profesional') or 'Psicología',
        'nombre_completo': f"{_pref_pub} {psych.get('nombres') or ''} {psych.get('apellidos') or ''}".strip(),
        'slug': clean_slug,
        'nomenclatura': psych.get('nomenclatura') or psych.get('estudios') or 'Psicólogo Clínico',
        'descripcion_biografia': psych.get('descripcion_biografia') or '',
        'especialidades': psych.get('especialidades') or '',
        'pais': psych.get('pais_ubicacion') or '',
        'poblaciones': poblaciones,
        'foto': foto_url,
        'modalidades': modalidades_list,
        'modalidades_data': modalidades_data,
        'whatsapp_publico': psych.get('whatsapp_publico') or '',
        'email_publico': psych.get('email_publico') or '',
        'redes_sociales': redes,
        'paleta_colores': paleta_colores,
        'foto_forma': foto_forma,
        'blog_posts': blog_posts,
        'faqs': faqs,
        'url_agendar': f"/agendar/{clean_slug}",
        'url_registro': f"/registro/{clean_slug}",
        'fuera_jornada_activo': fuera_jornada_activo,
        'fuera_jornada_advertencia': fuera_jornada_advertencia,
        'fuera_jornada_tipo_cobro': cfg_vis.get('fuera_jornada_tipo_cobro', 'recargo'),
        'fuera_jornada_recargo_monto': float(cfg_vis.get('fuera_jornada_recargo_monto', 5.0)),
        'fuera_jornada_recargo_moneda': cfg_vis.get('fuera_jornada_recargo_moneda', 'USD'),
        'fuera_jornada_perfiles': fuera_jornada_perfiles,
        'fuera_jornada_bloqueos': fuera_jornada_bloqueos,
        'duracion_default': duracion_default,
        'mostrar_tarifas_publicas': bool(cfg_vis.get('mostrar_tarifas_publicas', False))
    }

@admin_bp.route('/api/public/therapist/<path:slug>', methods=['GET'])
def get_public_therapist_profile(slug):
    """Devuelve los datos públicos del psicólogo para su página y agendamiento."""
    db = get_db()
    ensure_usuarios_columns(db)
    cursor = db.cursor()
    from app import get_psychologist_by_id_or_slug
    
    clean_slug = str(slug).strip()
    for prefix in ['psicologo/', 'psic/', 'psic.', 'agendar/', 'registro/']:
        if clean_slug.lower().startswith(prefix):
            clean_slug = clean_slug[len(prefix):]
            
    psych = get_psychologist_by_id_or_slug(cursor, clean_slug)
    if not psych:
        # Re-try with original raw slug just in case
        psych = get_psychologist_by_id_or_slug(cursor, slug)
        
    if not psych:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404

    t_data = serialize_public_therapist_dict(psych)
    if t_data.get('mostrar_tarifas_publicas'):
        try:
            cursor.execute("""
                SELECT id, pais, modalidad, costo_individual, costo_paquete, sesiones_paquete, moneda
                FROM tarifas_pais WHERE psicologo_id = ? ORDER BY pais, modalidad
            """, (psych['id'],))
            t_data['tarifas_pais'] = [dict(r) for r in cursor.fetchall()]
        except Exception:
            t_data['tarifas_pais'] = []
    else:
        t_data['tarifas_pais'] = []
    resp = jsonify(t_data)
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp



@admin_bp.route('/api/admin/landing-content', methods=['POST'])
@login_required
def update_admin_landing_content():
    """Permite al Superadmin actualizar los textos dinámicos de la portada web."""
    if not check_is_superadmin():
        return jsonify({'error': 'No tienes permisos para modificar la portada web.'}), 403
        
    data = request.json or {}
    db = get_db()
    cursor = db.cursor()
    
    allowed_keys = [
        'landing_hero_title', 'landing_hero_subtitle',
        'landing_quienes_somos', 'landing_mision', 'landing_vision',
        'landing_footer_text'
    ]
    
    try:
        for k in allowed_keys:
            if k in data:
                cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", (k, str(data[k])))
        db.commit()
        return jsonify({'success': 'Contenidos de la portada web actualizados exitosamente.'})
    except Exception as e:
        return jsonify({'error': f'Error al actualizar contenidos: {str(e)}'}), 500



@admin_bp.route('/api/admin/rates', methods=['POST'])
@login_required
def admin_rates():
    data = request.json
    db = get_db()
    cursor = db.cursor()
    import json
    
    # Obtener configuración actual
    cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (session.get('user_id'),))
    u_row = cursor.fetchone()
    config = {}
    if u_row and u_row[0]:
        try:
            config = json.loads(u_row[0])
        except:
            pass
            
    config['tarifas'] = data.get('tarifas', {})
    config['paquetes'] = data.get('paquetes', {})
    
    try:
        cursor.execute("UPDATE usuarios SET configuracion_horarios_visual = ? WHERE id = ?", (json.dumps(config), session.get('user_id')))
        db.commit()
        return jsonify({'success': 'Tarifas y honorarios actualizados con éxito.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al actualizar tarifas: {str(e)}'}), 500

# ==========================================
# GESTIÓN DE PACIENTES
# ==========================================



@admin_bp.route('/api/admin/patients/<int:patient_id>/rates', methods=['PUT'])
@login_required
def update_patient_rates_quick(patient_id):
    try:
        data = request.json or {}
        db = get_db()
        cursor = db.cursor()
        psicologo_id = session.get('user_id')
        
        # Verificar que el paciente pertenece a este psicólogo
        cursor.execute("SELECT id FROM pacientes WHERE id = ? AND psicologo_id = ?", (patient_id, psicologo_id))
        if not cursor.fetchone():
            return jsonify({'error': 'Paciente no encontrado o sin acceso.'}), 404
        
        costo_personalizado = data.get('costo_personalizado')
        moneda_personalizada = data.get('moneda_personalizada')
        costo_paquete_personalizado = data.get('costo_paquete_personalizado')
        sesiones_paquete_personalizado = data.get('sesiones_paquete_personalizado')
        
        # Convertir vacíos a None
        if costo_personalizado == '' or costo_personalizado is None:
            costo_personalizado = None
        if costo_paquete_personalizado == '' or costo_paquete_personalizado is None:
            costo_paquete_personalizado = None
        if sesiones_paquete_personalizado == '' or sesiones_paquete_personalizado is None:
            sesiones_paquete_personalizado = None
        
        cursor.execute("""
            UPDATE pacientes SET
                costo_personalizado = ?,
                moneda_personalizada = ?,
                costo_paquete_personalizado = ?,
                sesiones_paquete_personalizado = ?
            WHERE id = ?
        """, (costo_personalizado, moneda_personalizada, costo_paquete_personalizado, sesiones_paquete_personalizado, patient_id))
        db.commit()
        
        import threading
        threading.Thread(target=sync_patient_to_firebase, args=(patient_id,)).start()
        
        return jsonify({'success': 'Honorarios actualizados con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



def ensure_package_expiry_columns(cursor, db=None):
    try:
        cursor.execute("PRAGMA table_info(agenda_finanzas)")
        cols = {r[1] for r in cursor.fetchall()}
        changed = False
        if cols and 'fecha_vencimiento_paquete' not in cols:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN fecha_vencimiento_paquete TEXT")
            changed = True
        if cols and 'aviso_vencimiento_enviado_wa' not in cols:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN aviso_vencimiento_enviado_wa INTEGER DEFAULT 0")
            changed = True
        if changed and db is not None:
            db.commit()
    except Exception:
        pass


def expire_overdue_prepaid_packages(cursor, db=None, today_str=None):
    """Pasa automáticamente los paquetes prepagados cuya fecha de vencimiento ya pasó de 'No consumida' a 'Vencida'."""
    ensure_package_expiry_columns(cursor, db)
    if not today_str:
        try:
            import zoneinfo
            today_str = datetime.datetime.now(zoneinfo.ZoneInfo("America/Caracas")).strftime('%Y-%m-%d')
        except Exception:
            today_str = (datetime.datetime.utcnow() - datetime.timedelta(hours=4)).strftime('%Y-%m-%d')
    try:
        cursor.execute("""
            SELECT af.id, af.paciente_id, af.cantidad_sesiones, af.fecha_vencimiento_paquete,
                   p.nombres, p.apellidos, p.psicologo_id
            FROM agenda_finanzas af
            LEFT JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.estado_pago = 'Prepagada'
              AND af.control_uso = 'No consumida'
              AND af.fecha_vencimiento_paquete IS NOT NULL
              AND TRIM(af.fecha_vencimiento_paquete) != ''
              AND af.fecha_vencimiento_paquete < ?
        """, (today_str,))
        overdue = cursor.fetchall()
        if not overdue:
            return 0
        for r in overdue:
            cursor.execute("UPDATE agenda_finanzas SET control_uso = 'Vencida' WHERE id = ?", (r['id'],))
            # Aviso en campanita al psicólogo si tenía sesiones pendientes
            try:
                cant = int(r['cantidad_sesiones'] or 0)
                if cant > 0 and r['psicologo_id']:
                    p_nom = f"{r['nombres'] or ''} {r['apellidos'] or ''}".strip() or 'Consultante'
                    cursor.execute("""
                        INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                        VALUES (?, 'paquete_vencido', ?, ?, CURRENT_TIMESTAMP, 0, 'finance')
                    """, (
                        r['psicologo_id'],
                        "⌛ Paquete Prepagado Vencido",
                        f"El paquete de {p_nom} venció el {r['fecha_vencimiento_paquete']} con {cant} sesión(es) sin consumir."
                    ))
            except Exception:
                pass
        if db is not None:
            db.commit()
        return len(overdue)
    except Exception:
        return 0


@admin_bp.route('/api/finance/packages/<int:pkg_id>/extend', methods=['POST'])
@login_required
def extend_prepaid_package(pkg_id):
    db = get_db()
    cursor = db.cursor()
    ensure_package_expiry_columns(cursor, db)
    psic_id = get_psicologo_id_filter()
    data = request.json or {}
    new_exp = (data.get('fecha_vencimiento_paquete') or '').strip() or None

    cursor.execute("""
        SELECT af.*, p.psicologo_id
        FROM agenda_finanzas af
        LEFT JOIN pacientes p ON af.paciente_id = p.id
        WHERE af.id = ?
    """, (pkg_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Paquete no encontrado.'}), 404
    if psic_id is not None and psic_id != -1 and row['psicologo_id'] and int(row['psicologo_id']) != int(psic_id):
        return jsonify({'error': 'No autorizado.'}), 403

    action = str(data.get('action') or 'extend').strip().lower()
    if action == 'expire':
        today_str = datetime.datetime.now().strftime('%Y-%m-%d')
        exp_val = row['fecha_vencimiento_paquete'] or today_str
        cursor.execute("""
            UPDATE agenda_finanzas
            SET control_uso = 'Vencida',
                fecha_vencimiento_paquete = ?
            WHERE id = ?
        """, (exp_val, pkg_id))
        db.commit()
        return jsonify({'success': 'Paquete marcado como vencido.'})

    cursor.execute("""
        UPDATE agenda_finanzas
        SET fecha_vencimiento_paquete = ?,
            control_uso = 'No consumida',
            aviso_vencimiento_enviado_wa = 0
        WHERE id = ?
    """, (new_exp, pkg_id))
    db.commit()
    msg = f'Paquete actualizado con vencimiento: {new_exp}.' if new_exp else 'Paquete actualizado sin fecha de vencimiento.'
    return jsonify({'success': msg})


@admin_bp.route('/api/finance/transactions', methods=['POST'])
@login_required
def add_transaction():
    data = request.json
    db = get_db()
    cursor = db.cursor()
    
    paciente_id = data.get('paciente_id')
    fecha = data.get('fecha')
    hora = data.get('hora')
    tipo_consulta = data.get('tipo_consulta') # 'Presencial', 'Online'
    raw_monto = data.get('monto', 0.0)
    try:
        monto = float(str(raw_monto).replace(',', '.')) if raw_monto is not None else 0.0
    except Exception:
        monto = 0.0
    moneda = data.get('moneda') # 'USD', 'EUR', 'BSD'
    estado_pago = data.get('estado_pago') # 'Paga', 'Pendiente', 'Prepagada'
    control_uso = data.get('control_uso', 'Consumida') # 'Consumida', 'No consumida'
    fecha_liquidacion = data.get('fecha_liquidacion')
    
    cantidad_sesiones = int(data.get('cantidad_sesiones', 1) or 1)
    referencia = data.get('referencia')
    metodo_pago = data.get('metodo_pago')
    fecha_pago = data.get('fecha_pago')
    fecha_vencimiento_paquete = (data.get('fecha_vencimiento_paquete') or '').strip() or None
    if estado_pago != 'Prepagada':
        fecha_vencimiento_paquete = None
    ensure_package_expiry_columns(cursor, db)
    
    if (estado_pago == 'Prepagada' or 'paquete' in (tipo_consulta or '').lower()) and cantidad_sesiones <= 1:
        cursor.execute("SELECT costo_paquete_personalizado, sesiones_paquete_personalizado FROM pacientes WHERE id = ?", (paciente_id,))
        pac = cursor.fetchone()
        if pac and pac['sesiones_paquete_personalizado']:
            cantidad_sesiones = int(pac['sesiones_paquete_personalizado'])
    
    if not paciente_id or not fecha or not tipo_consulta or not moneda or not estado_pago:
        return jsonify({'error': 'Faltan campos requeridos para la transacción.'}), 400
        
    try:
        cursor.execute("""
            INSERT INTO agenda_finanzas (
                paciente_id, fecha, hora, tipo_consulta, monto, moneda, 
                estado_pago, control_uso, fecha_liquidacion, cantidad_sesiones,
                referencia, metodo_pago, fecha_pago, fecha_vencimiento_paquete
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            paciente_id, fecha, hora, tipo_consulta, monto, moneda,
            estado_pago, control_uso, fecha_liquidacion, cantidad_sesiones,
            referencia, metodo_pago, fecha_pago, fecha_vencimiento_paquete
        ))
        db.commit()
        auto_settle_patient_debts(db, paciente_id)
        
        # Sincronización en segundo plano con Firebase
        import threading
        threading.Thread(target=sync_patient_to_firebase, args=(paciente_id,)).start()
        
        return jsonify({'success': 'Transacción agregada con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al agregar transacción: {str(e)}'}), 500



@admin_bp.route('/api/finance/export-csv', methods=['GET'])
@login_required
def export_finance_csv():
    try:
        import io
        import csv
        from flask import Response
        
        month = request.args.get('month')
        year = request.args.get('year')
        
        if not month or not year:
            now = get_now_vet()
            month = f"{now.month:02d}"
            year = str(now.year)
        else:
            month = f"{int(month):02d}"
            year = str(year)
            
        date_prefix = f"{year}-{month}%"
        
        db = get_db()
        cursor = db.cursor()
        
        cursor.execute("""
            SELECT af.id, af.fecha, af.hora, p.nombres, p.apellidos, p.cedula,
                   af.tipo_consulta, af.monto, af.moneda, af.estado_pago,
                   af.control_uso, af.metodo_pago, af.referencia, af.fecha_liquidacion
            FROM agenda_finanzas af
            LEFT JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.fecha LIKE ? OR af.fecha_liquidacion LIKE ?
            ORDER BY af.fecha DESC, af.hora DESC
        """, (date_prefix, date_prefix))
        
        rows = cursor.fetchall()
        
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        
        writer.writerow(['ID', 'Fecha Cita', 'Hora Cita', 'Consultante', 'Cedula', 'Modalidad', 'Monto', 'Moneda', 'Estado de Pago', 'Control Uso', 'Metodo Pago', 'Referencia', 'Fecha Liquidacion'])
        
        for r in rows:
            nombre_paciente = f"{r['nombres']} {r['apellidos']}" if r['nombres'] else "Consultante Desconocido"
            writer.writerow([
                r['id'],
                r['fecha'] or '',
                r['hora'] or '',
                nombre_paciente,
                r['cedula'] or '',
                r['tipo_consulta'] or '',
                f"{float(r['monto'] or 0):.2f}",
                r['moneda'] or 'USD',
                r['estado_pago'] or '',
                r['control_uso'] or '',
                r['metodo_pago'] or '',
                r['referencia'] or '',
                r['fecha_liquidacion'] or ''
            ])
            
        csv_data = output.getvalue()
        output.close()
        
        filename = f"Reporte_Financiero_{year}_{month}.csv"
        return Response(
            csv_data,
            mimetype="text/csv",
            headers={"Content-disposition": f"attachment; filename={filename}"}
        )
    except Exception as e:
        return jsonify({'error': f'Error al exportar CSV: {str(e)}'}), 500



@admin_bp.route('/api/finance/transactions/<int:trans_id>', methods=['GET'])
@login_required
def get_transaction(trans_id):
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM agenda_finanzas WHERE id = ?", (trans_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Transacción no encontrada.'}), 404
    return jsonify(dict(row))



@admin_bp.route('/api/finance/transactions/<int:trans_id>', methods=['PUT'])
@login_required
def update_transaction(trans_id):
    data = request.json
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("SELECT * FROM agenda_finanzas WHERE id = ?", (trans_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Transacción no encontrada.'}), 404
        row = dict(row)
            
        original_estado_pago = row['estado_pago']
        estado_pago = data.get('estado_pago') if 'estado_pago' in data else row['estado_pago']
        if original_estado_pago == 'Cancelada sin aviso' and estado_pago == 'Paga':
            estado_pago = 'Cancelada sin aviso - Paga'
        control_uso = data.get('control_uso') if 'control_uso' in data else row['control_uso']
        fecha_liquidacion = data.get('fecha_liquidacion') if 'fecha_liquidacion' in data else row['fecha_liquidacion']
        monto = data.get('monto') if 'monto' in data else row['monto']
        moneda = data.get('moneda') if 'moneda' in data else row['moneda']
        cantidad_sesiones = data.get('cantidad_sesiones') if 'cantidad_sesiones' in data else row['cantidad_sesiones']
        referencia = data.get('referencia') if 'referencia' in data else row['referencia']
        metodo_pago = data.get('metodo_pago') if 'metodo_pago' in data else row['metodo_pago']
        fecha_pago = data.get('fecha_pago') if 'fecha_pago' in data else row['fecha_pago']
        fecha = data.get('fecha') if 'fecha' in data else row['fecha']
        hora = data.get('hora') if 'hora' in data else row['hora']
        tipo_consulta = data.get('tipo_consulta') if 'tipo_consulta' in data else row['tipo_consulta']
        
        # Validar colisión si se modifica la fecha o la hora de una consulta
        if ('fecha' in data or 'hora' in data) and hora != '00:00':
            from routes_agenda import normalize_date_str, normalize_time_str, check_appointment_interval_collision
            new_f = normalize_date_str(fecha)
            new_h = normalize_time_str(hora)
            target_psic = row.get('creado_por_user_id') or session.get('user_id') or 1
            if check_appointment_interval_collision(cursor, target_psic, new_f, new_h, tipo_consulta, exclude_appt_id=trans_id):
                return jsonify({
                    'error': f'🚫 No se puede mover la cita: ya existe otra consulta programada que se solapa con el horario {new_h} el {new_f}.'
                }), 400
            fecha = new_f
            hora = new_h
        elif 'hora' in data and hora == '00:00':
            hora = '00:00'
        
        if estado_pago == 'ConsumirPrepago':
            cursor.execute("""
                SELECT id, cantidad_sesiones, control_uso 
                FROM agenda_finanzas 
                WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
                ORDER BY fecha ASC, id ASC LIMIT 1
            """, (row['paciente_id'],))
            pkg = cursor.fetchone()
            if not pkg:
                return jsonify({'error': 'El consultante no tiene sesiones prepagadas disponibles.'}), 400
                
            pkg_id = pkg['id']
            pkg_cant = pkg['cantidad_sesiones']
            if pkg_cant > 1:
                cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = ? WHERE id = ?", (pkg_cant - 1, pkg_id))
            else:
                cursor.execute("UPDATE agenda_finanzas SET control_uso = 'Consumida' WHERE id = ?", (pkg_id,))
                
            estado_pago = 'Paga'
            monto = 0.0
            cantidad_sesiones = 1
            control_uso = 'Consumida'
        
        confirmada = data.get('confirmada') if 'confirmada' in data else row['confirmada']

        # Sincronizar actualización con Google Calendar si está enlazado
        google_event_id = row['google_event_id']
        psych_gc_id = row.get('creado_por_user_id') or session.get('user_id') or 1
        service = get_calendar_service(psych_gc_id, db=db)
        if service:
            try:
                # Normalizar hora y fechas para Google Calendar
                from datetime import datetime, timedelta
                from routes_agenda import normalize_date_str, normalize_time_str, get_appointment_duration_and_recess
                norm_f = normalize_date_str(fecha)
                norm_h = normalize_time_str(hora)
                # Obtener duración real del tipo de consulta desde la configuración del psicólogo
                _psic_id_dur = row.get('creado_por_user_id') or session.get('user_id') or 1
                cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (_psic_id_dur,))
                _u_cfg_row = cursor.fetchone()
                _cfg_perfiles = []
                _cfg_dur_default = 60
                if _u_cfg_row:
                    import json as _json
                    _raw = (_u_cfg_row['configuracion_horarios_visual'] if hasattr(_u_cfg_row, 'keys') else _u_cfg_row[0]) or ''
                    if _raw:
                        try:
                            _cfg = _json.loads(_raw)
                            _cfg_dur_default = int(_cfg.get('duracion', 60))
                            _raw_p = _cfg.get('perfiles', [])
                            _cfg_perfiles = list(_raw_p.values()) if isinstance(_raw_p, dict) else _raw_p
                        except:
                            pass
                _real_dur, _ = get_appointment_duration_and_recess(tipo_consulta, _cfg_perfiles, _cfg_dur_default)
                try:
                    start_dt_obj = datetime.strptime(f"{norm_f} {norm_h}", "%Y-%m-%d %H:%M")
                    end_dt_obj = start_dt_obj + timedelta(minutes=_real_dur)
                    start_datetime = start_dt_obj.strftime("%Y-%m-%dT%H:%M:%S-04:00")
                    end_datetime = end_dt_obj.strftime("%Y-%m-%dT%H:%M:%S-04:00")
                except:
                    start_datetime = f"{norm_f}T{norm_h}:00-04:00"
                    end_datetime = (datetime.strptime(f"{norm_f} {norm_h}", "%Y-%m-%d %H:%M") + timedelta(minutes=_real_dur)).strftime("%Y-%m-%dT%H:%M:%S-04:00") if norm_f and norm_h else start_datetime

                # Obtener paciente para rellenar nombre y descripción
                cursor.execute("SELECT nombres, apellidos, cedula, email FROM pacientes WHERE id = ?", (row['paciente_id'],))
                pac = cursor.fetchone()
                pac_nombre = f"{pac['nombres']} {pac['apellidos']}".strip() if pac else ""

                # Determinar estatus correspondiente
                is_canc = (estado_pago in ['Cancelada', 'Cancelada con aviso', 'Cancelada sin aviso'])
                is_conf = (bool(confirmada) or estado_pago == 'Confirmada')
                st = 'cancelada' if is_canc else ('confirmada' if is_conf else 'pendiente')

                status_map = {
                    'pendiente': {'colorId': '6', 'prefix': '🟠'},
                    'confirmada': {'colorId': '10', 'prefix': '🟢'},
                    'cancelada': {'colorId': '11', 'prefix': '🔴'}
                }
                st_info = status_map[st]

                if google_event_id:
                    try:
                        g_event = service.events().get(calendarId='primary', eventId=google_event_id).execute()
                        g_event['start'] = {'dateTime': start_datetime, 'timeZone': 'America/Caracas'}
                        g_event['end'] = {'dateTime': end_datetime, 'timeZone': 'America/Caracas'}

                        clean_sum = g_event.get('summary', '')
                        for pfx in ['🟠 [Pendiente] ', '🟢 [Confirmada] ', '🔴 [Cancelada] ', '[Pendiente] ', '[Confirmada] ', '[Cancelada] ', '🟠 ', '🟢 ', '🔴 ']:
                            clean_sum = clean_sum.replace(pfx, '')
                        clean_sum = clean_sum.strip()
                        mod_label = (tipo_consulta or '').strip()
                        if pac_nombre:
                            clean_sum = f"Consulta {mod_label} - {pac_nombre}" if mod_label else f"Consulta Psicológica - {pac_nombre}"
                        elif not clean_sum:
                            clean_sum = f"Consulta {mod_label}".strip() or "Consulta Psicológica"

                        g_event['summary'] = f"{st_info['prefix']} {clean_sum}"
                        g_event['colorId'] = st_info['colorId']
                        g_event['description'] = f"Cédula: {pac['cedula'] if pac else ''}\nModalidad: {tipo_consulta}\nEstado: {estado_pago}"
                        if g_event.get('status') == 'cancelled' and not is_canc:
                            g_event['status'] = 'confirmed'
                        service.events().update(calendarId='primary', eventId=google_event_id, body=g_event).execute()
                    except Exception as ge:
                        print("Error al sincronizar evento existente en Google Calendar:", ge)
                else:
                    # Crear nuevo evento en Google Calendar si la cita previa no lo tenía
                    mod_label = (tipo_consulta or '').strip()
                    summary_title = f"{st_info['prefix']} Consulta {mod_label} - {pac_nombre}" if mod_label else f"{st_info['prefix']} Consulta Psicológica - {pac_nombre}"
                    new_body = {
                        'summary': summary_title,
                        'colorId': st_info['colorId'],
                        'description': f"Cédula: {pac['cedula'] if pac else ''}\nModalidad: {tipo_consulta}\nEstado: {estado_pago}",
                        'start': {'dateTime': start_datetime, 'timeZone': 'America/Caracas'},
                        'end': {'dateTime': end_datetime, 'timeZone': 'America/Caracas'}
                    }
                    if pac and pac['email'] and '@' in pac['email']:
                        new_body['attendees'] = [{'email': pac['email'].strip(), 'displayName': pac_nombre}]
                    g_ev = service.events().insert(calendarId='primary', body=new_body).execute()
                    google_event_id = g_ev.get('id')
                    cursor.execute("UPDATE agenda_finanzas SET google_event_id = ? WHERE id = ?", (google_event_id, trans_id))
            except Exception as ge:
                print("Error general al sincronizar cambio con Google Calendar:", ge)
        
        date_or_time_changed = (str(fecha).strip() != str(row['fecha']).strip() or str(hora).strip() != str(row['hora']).strip())
        new_hora_paciente = row.get('hora_paciente')
        if date_or_time_changed:
            try:
                from routes_agenda import convert_time_vet_to_tz
                pat_tz = None
                if row.get('paciente_id'):
                    cursor.execute("SELECT zona_horaria FROM pacientes WHERE id = ?", (row['paciente_id'],))
                    _tz_row = cursor.fetchone()
                    if _tz_row:
                        pat_tz = _tz_row['zona_horaria']
                new_hora_paciente = convert_time_vet_to_tz(fecha, hora, pat_tz) or hora
            except Exception:
                new_hora_paciente = hora

        ensure_package_expiry_columns(cursor, db)
        raw_venc = data.get('fecha_vencimiento_paquete') if 'fecha_vencimiento_paquete' in data else row.get('fecha_vencimiento_paquete')
        fecha_vencimiento_paquete = (str(raw_venc).strip() if raw_venc else '') or None
        if estado_pago != 'Prepagada':
            fecha_vencimiento_paquete = None
        venc_changed = (fecha_vencimiento_paquete != (row.get('fecha_vencimiento_paquete') or None))
        if venc_changed and control_uso == 'Vencida':
            today_cmp = datetime.datetime.now().strftime('%Y-%m-%d')
            if not fecha_vencimiento_paquete or fecha_vencimiento_paquete >= today_cmp:
                control_uso = 'No consumida'

        cursor.execute("""
            UPDATE agenda_finanzas SET
                estado_pago = ?,
                control_uso = ?,
                fecha_liquidacion = ?,
                monto = ?,
                moneda = ?,
                cantidad_sesiones = ?,
                referencia = ?,
                metodo_pago = ?,
                fecha_pago = ?,
                fecha = ?,
                hora = ?,
                hora_paciente = ?,
                tipo_consulta = ?,
                confirmada = ?,
                fecha_vencimiento_paquete = ?
            WHERE id = ?
        """, (
            estado_pago,
            control_uso,
            fecha_liquidacion,
            monto,
            moneda,
            cantidad_sesiones,
            referencia,
            metodo_pago,
            fecha_pago,
            fecha,
            hora,
            new_hora_paciente,
            tipo_consulta,
            confirmada,
            fecha_vencimiento_paquete,
            trans_id
        ))
        if venc_changed:
            try:
                cursor.execute("UPDATE agenda_finanzas SET aviso_vencimiento_enviado_wa = 0 WHERE id = ?", (trans_id,))
            except Exception:
                pass
        if date_or_time_changed:
            try:
                cursor.execute("""
                    UPDATE agenda_finanzas
                    SET confirmacion_enviada_wa = 0, recordatorio_enviado_wa = 0
                    WHERE id = ?
                """, (trans_id,))
            except Exception:
                pass
        db.commit()

        # Si se modificó la fecha o la hora, notificar al consultante sobre la reprogramación
        if row.get('paciente_id') and (str(fecha).strip() != str(row['fecha']).strip() or str(hora).strip() != str(row['hora']).strip()):
            try:
                from app import notify_patient
                notify_patient(
                    patient_id=row['paciente_id'],
                    titulo="🗓️ Cita Reprogramada",
                    mensaje=f"Tu sesión ha sido reprogramada para el {fecha} a las {hora}.",
                    link="/#patient-home",
                    icon="🗓️",
                    tipo="cita"
                )
            except Exception as _e_notif_reprog:
                print("Error notificando reprogramación al consultante:", _e_notif_reprog)
        
        # Sincronización en segundo plano con Firebase
        import threading
        threading.Thread(target=sync_patient_to_firebase, args=(row['paciente_id'],)).start()
        
        return jsonify({'success': 'Transacción actualizada con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al actualizar transacción: {str(e)}'}), 500


# ==========================================
# AGENDA Y GOOGLE CALENDAR
# ==========================================



@admin_bp.route('/api/admin/clear-all-data', methods=['POST'])
@login_required
def clear_all_data():
    """Borra todos los datos del psicólogo previa confirmación explícita escribiendo CONFIRMAR."""
    data = request.json or {}
    confirmation = str(data.get('confirmation', '')).strip().upper()
    
    if confirmation != 'CONFIRMAR':
        return jsonify({'error': 'Debes escribir "CONFIRMAR" para autorizar esta acción.'}), 400

    db = get_db()
    cursor = db.cursor()
    psicologo_id = session.get('user_id')

    try:
        # Obtener IDs de pacientes del psicólogo
        cursor.execute("SELECT id FROM pacientes WHERE psicologo_id = ?", (psicologo_id,))
        patient_ids = [r[0] for r in cursor.fetchall()]

        if patient_ids:
            placeholders = ','.join('?' for _ in patient_ids)
            cursor.execute(f"DELETE FROM sesiones WHERE paciente_id IN ({placeholders})", patient_ids)
            cursor.execute(f"DELETE FROM agenda_finanzas WHERE paciente_id IN ({placeholders})", patient_ids)
            cursor.execute(f"DELETE FROM pacientes WHERE id IN ({placeholders})", patient_ids)

        cursor.execute("DELETE FROM pizarra_visual WHERE psicologo_id = ?", (psicologo_id,))
        cursor.execute("DELETE FROM notificaciones")

        db.commit()

        return jsonify({'success': 'Todos los datos de tu consultorio han sido eliminados con éxito.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al eliminar datos: {str(e)}'}), 500




@admin_bp.route('/api/firebase/config', methods=['GET'])
def get_firebase_config():
    _def_cfg = json.dumps({
        "apiKey": "AIzaSyDRQlUEv1SToy5ZdQQyUuYZDIhejeJ81zM",
        "authDomain": "espacio-terapeutico.firebaseapp.com",
        "databaseURL": "https://espacio-terapeutico-default-rtdb.firebaseio.com",
        "projectId": "espacio-terapeutico",
        "storageBucket": "espacio-terapeutico.firebasestorage.app",
        "messagingSenderId": "437385369836",
        "appId": "1:437385369836:web:f3745dc8d65d7ca418edc9",
        "measurementId": "G-M04FWL2963"
    })
    _def_vapid = "BIexDrYPs7iSYmxpkfgQwzatXm_o5pRa1ZAZUvzeF40nAc8N61RFlHqlZ153VNamBelgsKhB4nnowPJm_7Y-Qjc"

    cfg_val = _def_cfg
    vapid_val = _def_vapid

    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'firebase_config'")
        row_cfg = cursor.fetchone()
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'firebase_vapid_key'")
        row_vapid = cursor.fetchone()
        if row_cfg and row_cfg[0]:
            try:
                saved = json.loads(row_cfg[0])
                saved["apiKey"] = "AIzaSyDRQlUEv1SToy5ZdQQyUuYZDIhejeJ81zM"
                cfg_val = json.dumps(saved)
            except:
                cfg_val = row_cfg[0]
        if row_vapid and row_vapid[0]:
            vapid_val = row_vapid[0]
    except Exception as e:
        print("Error leyendo configuracion DB:", e)

    try:
        parsed_cfg = json.loads(cfg_val)
    except Exception:
        parsed_cfg = json.loads(_def_cfg)

    # Asegurar que el apiKey coincida con el apiKey oficial de Firebase Console
    parsed_cfg["apiKey"] = "AIzaSyDRQlUEv1SToy5ZdQQyUuYZDIhejeJ81zM"
    cfg_val = json.dumps(parsed_cfg)

    return jsonify({
        "config": cfg_val,
        "vapid_key": vapid_val,
        "vapidKey": vapid_val,
        "apiKey": parsed_cfg.get("apiKey", ""),
        "authDomain": parsed_cfg.get("authDomain", ""),
        "databaseURL": parsed_cfg.get("databaseURL", ""),
        "projectId": parsed_cfg.get("projectId", ""),
        "storageBucket": parsed_cfg.get("storageBucket", ""),
        "messagingSenderId": parsed_cfg.get("messagingSenderId", ""),
        "appId": parsed_cfg.get("appId", "")
    }), 200



@admin_bp.route('/api/firebase/config', methods=['POST'])
@login_required
def save_firebase_config():
    data = request.json or {}
    config_json = data.get('config')
    vapid_key = data.get('vapid_key')
    sa_json = data.get('sa_json')
    
    if config_json and vapid_key:
        try:
            import json
            json.loads(config_json) # Validar que sea JSON válido
            db = get_db()
            cursor = db.cursor()
            cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('firebase_config', ?)", (config_json,))
            cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('firebase_vapid_key', ?)", (vapid_key,))
            db.commit()
        except Exception as e:
            return jsonify({'error': f'Configuración SDK de Firebase Web no es un JSON válido: {str(e)}'}), 400

    if sa_json and sa_json.strip():
        try:
            import json
            config_data = json.loads(sa_json.strip())
            if 'private_key' in config_data and 'client_email' in config_data:
                with open(FIREBASE_SA_FILE, 'w', encoding='utf-8') as f:
                    json.dump(config_data, f, indent=4)
            else:
                return jsonify({'error': 'El JSON pegado no corresponde a una cuenta de servicio válida.'}), 400
        except Exception as e:
            return jsonify({'error': f'JSON de cuenta de servicio inválido: {str(e)}'}), 400

    return jsonify({'success': 'Configuración de Firebase guardada con éxito.'})



@admin_bp.route('/api/firebase/upload-sa', methods=['POST'])
@login_required
def upload_firebase_sa():
    if 'file' not in request.files:
        return jsonify({'error': 'No se proporcionó ningún archivo.'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Nombre de archivo vacío.'}), 400
    if not file.filename.endswith('.json'):
        return jsonify({'error': 'El archivo debe ser en formato JSON.'}), 400
    try:
        import json
        content = file.read().decode('utf-8')
        config_data = json.loads(content)
        # Validar estructura de cuenta de servicio de Firebase / Google Cloud
        if 'private_key' not in config_data or 'client_email' not in config_data:
            return jsonify({'error': 'El archivo no es una cuenta de servicio de Firebase válida.'}), 400
        
        with open(FIREBASE_SA_FILE, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, indent=4)
            
        return jsonify({'success': 'Cuenta de servicio de Firebase subida e instalada con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al procesar el archivo: {str(e)}'}), 500



@admin_bp.route('/api/firebase/save-sa-text', methods=['POST'])
@login_required
def save_firebase_sa_text():
    data = request.json or {}
    sa_text = data.get('sa_json')
    if not sa_text:
        return jsonify({'error': 'El contenido del JSON es requerido.'}), 400
    try:
        import json
        config_data = json.loads(sa_text)
        if 'private_key' not in config_data or 'client_email' not in config_data:
            return jsonify({'error': 'El texto ingresado no corresponde a una cuenta de servicio de Firebase válida.'}), 400
            
        with open(FIREBASE_SA_FILE, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, indent=4)
            
        return jsonify({'success': 'Cuenta de servicio de Firebase guardada con éxito.'})
    except Exception as e:
        return jsonify({'error': f'JSON inválido: {str(e)}'}), 500



@admin_bp.route('/api/firebase/status', methods=['GET'])
@login_required
def get_firebase_status():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'firebase_config'")
    has_config = cursor.fetchone() is not None
    has_sa = os.path.exists(FIREBASE_SA_FILE)
    return jsonify({
        'configured': has_config,
        'has_service_account': has_sa
    })



@admin_bp.route('/api/firebase/subscribe', methods=['POST'])
def subscribe_firebase():
    data = request.json or {}
    token = data.get('token')
    if not token:
        return jsonify({'error': 'Token FCM requerido.'}), 400

    device_id = (data.get('device_id') or '').strip()
    dispositivo_info = (data.get('dispositivo_info') or request.headers.get('User-Agent') or '')[:150]
    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    user_id = session.get('user_id')
    patient_id = session.get('patient_id')

    # Fallback si la cookie de sesión no viajó o está particionada
    req_user_id = data.get('user_id')
    req_patient_id = data.get('patient_id')

    db = get_db()
    cursor = db.cursor()

    try:
        from app import ensure_fcm_table_and_columns
        ensure_fcm_table_and_columns(cursor)

        if req_patient_id:
            try:
                cursor.execute("SELECT id FROM pacientes WHERE id = ?", (req_patient_id,))
                if cursor.fetchone():
                    patient_id = int(req_patient_id)
                    user_id = None
            except:
                pass
        elif patient_id:
            user_id = None
        elif not user_id and req_user_id:
            try:
                cursor.execute("SELECT id FROM usuarios WHERE id = ?", (req_user_id,))
                if cursor.fetchone():
                    user_id = int(req_user_id)
            except:
                pass

        # 1. Eliminar cualquier registro que ya tuviera este MISMO token exacto
        cursor.execute("DELETE FROM fcm_subscriptions WHERE token = ?", (token,))

        # 2. Si se provee device_id, eliminar tokens viejos en ESTE MISMO equipo
        if device_id:
            cursor.execute("DELETE FROM fcm_subscriptions WHERE device_id = ?", (device_id,))

        if patient_id:
            cursor.execute("""
                INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                VALUES (NULL, ?, ?, ?, ?, ?)
            """, (patient_id, token, device_id or None, dispositivo_info, now_str))
        elif user_id:
            cursor.execute("""
                INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                VALUES (?, NULL, ?, ?, ?, ?)
            """, (user_id, token, device_id or None, dispositivo_info, now_str))
        else:
            cursor.execute("""
                INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                VALUES (NULL, NULL, ?, ?, ?, ?)
            """, (token, device_id or None, dispositivo_info, now_str))

        db.commit()
        return jsonify({
            'success': True,
            'message': 'Suscrito a notificaciones FCM con éxito.',
            'device_id': device_id,
            'user_id': user_id,
            'patient_id': patient_id,
            'role': 'paciente' if patient_id else ('psicologo' if user_id else 'anonimo')
        })
    except Exception as e:
        db.rollback()
        print("Error en subscribe_firebase:", e)
        return jsonify({'success': False, 'error': f'Error en BD al guardar suscripción: {str(e)}'}), 500



@admin_bp.route('/api/firebase/device-status', methods=['GET'])
@login_required
def get_firebase_device_status():
    try:
        user_id = session.get('user_id')
        patient_id = session.get('patient_id')
        req_user_id = request.args.get('user_id')
        if not user_id and req_user_id:
            user_id = req_user_id

        db = get_db()
        cursor = db.cursor()
        from app import ensure_fcm_table_and_columns
        ensure_fcm_table_and_columns(cursor)

        tokens = []
        if user_id:
            cursor.execute("SELECT id, substr(token, 1, 16) as prefix FROM fcm_subscriptions WHERE user_id = ?", (user_id,))
            tokens = cursor.fetchall()
        elif patient_id:
            cursor.execute("SELECT id, substr(token, 1, 16) as prefix FROM fcm_subscriptions WHERE patient_id = ?", (patient_id,))
            tokens = cursor.fetchall()

        from app import get_firebase_sa_file
        sa_file = get_firebase_sa_file()
        has_sa = bool(sa_file and os.path.exists(sa_file))

        return jsonify({
            'success': True,
            'user_id': user_id,
            'patient_id': patient_id,
            'registered_devices_count': len(tokens),
            'devices': [dict(t) for t in tokens],
            'has_service_account': has_sa
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/firebase/test-push', methods=['POST'])
@login_required
def test_firebase_push():
    try:
        data = request.json or {}
        user_id = session.get('user_id') or data.get('user_id')
        patient_id = session.get('patient_id') or data.get('patient_id')
        db = get_db()
        cursor = db.cursor()
        from app import ensure_fcm_table_and_columns
        ensure_fcm_table_and_columns(cursor)

        tokens = []
        if user_id:
            cursor.execute("SELECT token FROM fcm_subscriptions WHERE user_id = ?", (user_id,))
            tokens = [r['token'] for r in cursor.fetchall()]
        elif patient_id:
            cursor.execute("SELECT token FROM fcm_subscriptions WHERE patient_id = ?", (patient_id,))
            tokens = [r['token'] for r in cursor.fetchall()]

        # Si el navegador envía su token activo actual y no está en la lista:
        client_tok = (data.get('token') or '').strip()
        if client_tok and len(client_tok) > 10:
            if client_tok not in tokens:
                dev_id = (data.get('device_id') or '').strip()
                now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                cursor.execute("DELETE FROM fcm_subscriptions WHERE token = ?", (client_tok,))
                if patient_id:
                    cursor.execute("""
                        INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                        VALUES (NULL, ?, ?, ?, ?, ?)
                    """, (patient_id, client_tok, dev_id or None, (request.headers.get('User-Agent') or '')[:150], now_str))
                    db.commit()
                    tokens.append(client_tok)
                elif user_id:
                    cursor.execute("""
                        INSERT INTO fcm_subscriptions (user_id, patient_id, token, device_id, dispositivo_info, actualizado_en)
                        VALUES (?, NULL, ?, ?, ?, ?)
                    """, (user_id, client_tok, dev_id or None, (request.headers.get('User-Agent') or '')[:150], now_str))
                    db.commit()
                    tokens.append(client_tok)

        if not tokens:
            return jsonify({
                'success': False,
                'error': 'No hay ningún dispositivo registrado en la base de datos para este usuario. Haz clic en "Re-vincular este Navegador" para registrar este equipo.',
                'tokens_count': 0
            }), 400

        from app import send_fcm_notification
        res = send_fcm_notification(
            user_id=user_id,
            patient_id=patient_id,
            title="🔔 Notificación de Prueba",
            body="¡Excelente! Las notificaciones en segundo plano están funcionando correctamente.",
            url="/#settings"
        )

        results = (res and res.get('results')) or []
        successful_tokens = [r for r in results if r.get('status') == 200]
        unregistered_tokens = [r for r in results if r.get('status') in [400, 401, 403, 404, 410]]

        if not successful_tokens:
            if unregistered_tokens:
                return jsonify({
                    'success': False,
                    'error': 'El token de este dispositivo expiró en los servidores de Google FCM y fue limpiado. Renovando conexión...',
                    'needs_relink': True,
                    'details': res
                }), 400
            else:
                return jsonify({
                    'success': False,
                    'error': f'No se pudo entregar la notificación push: {(res and res.get("error")) or "Error en servidor FCM"}',
                    'details': res
                }), 400

        return jsonify({
            'success': True,
            'tokens_count': len(successful_tokens),
            'message': f'Notificación entregada a {len(successful_tokens)} dispositivo(s).',
            'details': res
        })
    except Exception as e:
        return jsonify({'success': False, 'error': f'Error al disparar prueba push: {str(e)}'}), 500


@admin_bp.route('/api/google/authorize')
@login_required
def google_authorize():
    import traceback
    try:
        if not GOOGLE_CALENDAR_AVAILABLE:
            return jsonify({
                'error': 'Fallo al iniciar flujo con Google Calendar',
                'detalle': 'Las librerías de Google Calendar no están instaladas en PythonAnywhere. Ejecuta pip install google-auth-oauthlib google-api-python-client en la consola.'
            }), 500

        if not os.path.exists(CLIENT_SECRETS_FILE):
            return "Error: Falta el archivo credentials.json en el servidor.", 400
            
        redirect_uri = url_for('admin.google_callback', _external=True)
        if not redirect_uri.startswith('https://') and 'localhost' not in redirect_uri and '127.0.0.1' not in redirect_uri:
            redirect_uri = redirect_uri.replace('http://', 'https://')
            
        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            redirect_uri=redirect_uri
        )
        
        authorization_url, state = flow.authorization_url(
            access_type='offline',
            include_granted_scopes='true',
            prompt='consent'
        )
        
        code_verifier = getattr(flow, 'code_verifier', None)
        user_id = session.get('user_id')
        session['state'] = state
        if code_verifier:
            session['code_verifier'] = code_verifier

        # Guardar state + code_verifier + user_id en BD (clave efímera) para que funcione
        # también en móvil / app Android / Chrome Custom Tabs donde la cookie de sesión no se comparte.
        try:
            import time as _t_oauth
            db = get_db()
            cursor = db.cursor()
            oauth_payload = json.dumps({
                'user_id': user_id,
                'code_verifier': code_verifier,
                'ts': _t_oauth.time()
            })
            cursor.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)",
                (f'google_oauth_state_{state}', oauth_payload)
            )
            db.commit()
        except Exception as _st_err:
            print("Aviso guardando estado OAuth en BD:", _st_err)

        return redirect(authorization_url)
    except Exception as e:
        print("Error en google_authorize:", traceback.format_exc())
        return jsonify({
            'error': 'Fallo al iniciar flujo con Google Calendar',
            'detalle': str(e)
        }), 500



@admin_bp.route('/api/google/callback')
def google_callback():
    import traceback
    try:
        if not GOOGLE_CALENDAR_AVAILABLE:
            return "Error: Librerías de Google no instaladas.", 500

        url_state = request.args.get('state')
        state = url_state or session.get('state')

        # Recuperar code_verifier y user_id guardados en BD (respaldo seguro para móvil/TWA)
        saved_code_verifier = None
        saved_user_id = None
        db = get_db()
        cursor = db.cursor()
        if url_state:
            try:
                cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f'google_oauth_state_{url_state}',))
                st_row = cursor.fetchone()
                if st_row and st_row['valor']:
                    st_data = json.loads(st_row['valor'])
                    saved_code_verifier = st_data.get('code_verifier')
                    saved_user_id = st_data.get('user_id')
                    cursor.execute("DELETE FROM configuracion WHERE clave = ?", (f'google_oauth_state_{url_state}',))
                    db.commit()
            except Exception as _st_read_err:
                print("Aviso leyendo estado OAuth de BD:", _st_read_err)

        effective_verifier = saved_code_verifier or session.get('code_verifier') or None
        
        redirect_uri = url_for('admin.google_callback', _external=True)
        if not redirect_uri.startswith('https://') and 'localhost' not in redirect_uri and '127.0.0.1' not in redirect_uri:
            redirect_uri = redirect_uri.replace('http://', 'https://')
            
        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            state=state,
            redirect_uri=redirect_uri
        )
        flow.code_verifier = effective_verifier

        req_url = request.url
        if not req_url.startswith('https://') and 'localhost' not in req_url and '127.0.0.1' not in req_url:
            req_url = req_url.replace('http://', 'https://')
            
        os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'
        os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'
        
        try:
            flow.fetch_token(authorization_response=req_url)
        except Exception as token_err:
            err_str = str(token_err)
            if 'mismatching_state' in err_str or 'State not equal' in err_str or 'Missing code verifier' in err_str or 'invalid_grant' in err_str:
                flow = Flow.from_client_secrets_file(
                    CLIENT_SECRETS_FILE,
                    scopes=SCOPES,
                    state=url_state,
                    redirect_uri=redirect_uri
                )
                flow.code_verifier = effective_verifier
                auth_code = request.args.get('code')
                if auth_code:
                    flow.fetch_token(code=auth_code)
                else:
                    raise token_err
            else:
                raise token_err
                
        creds = flow.credentials
        
        # Guardar en base de datos local bajo el usuario correcto
        user_id = session.get('user_id') or saved_user_id
        if not user_id:
            raise RuntimeError("No se pudo identificar tu sesión de profesional. Intenta conectar nuevamente desde Ajustes.")
        token_key = f'google_token_{user_id}'
        cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", 
                       (token_key, creds.to_json()))
        db.commit()
        
        return """
        <html>
            <head><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
            <body style="font-family: sans-serif; text-align: center; padding: 2rem;">
                <h2 style="color: #059669;">✓ Conexión con Google Calendar exitosa</h2>
                <p>Tu cuenta de Google ha sido vinculada correctamente.</p>
                <a href="/" style="display:inline-block; margin-top:1rem; padding:0.75rem 1.5rem; border-radius:10px; background:#059669; color:white; text-decoration:none; font-weight:600;">Volver a Espacio Terapéutico</a>
                <script>
                    if (window.opener) {
                        try { window.opener.location.reload(); } catch(e) {}
                    }
                    setTimeout(() => { try { window.close(); } catch(e) {} }, 2000);
                </script>
            </body>
        </html>
        """
    except Exception as e:
        print("Error en google_callback:", traceback.format_exc())
        return f"""
        <html>
            <head><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
            <body style="font-family: sans-serif; text-align: center; padding: 2rem;">
                <h3 style="color: #dc2626;">Fallo al completar la autorización con Google Calendar</h3>
                <p>Detalle del error: {str(e)}</p>
                <a href="/" style="display:inline-block; margin-top:1rem; padding:0.65rem 1.25rem; border-radius:8px; background:#374151; color:white; text-decoration:none;">Volver a la app</a>
            </body>
        </html>
        """, 500


# =============================================================================
# RESPALDO AUTOMÁTICO DE BD HACIA GOOGLE DRIVE (SUPERADMIN)
# =============================================================================
DRIVE_BACKUP_SCOPES = ['https://www.googleapis.com/auth/drive.file']

@admin_bp.route('/api/superadmin/drive-backup/status', methods=['GET'])
@login_required
def superadmin_drive_backup_status():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT clave, valor FROM configuracion WHERE clave IN ('google_drive_backup_token', 'google_drive_last_backup')")
    rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
    return jsonify({
        'connected': bool(rows.get('google_drive_backup_token')),
        'last_backup': rows.get('google_drive_last_backup') or '',
        'folder_name': 'Respaldos Espacio Terapéutico'
    })

@admin_bp.route('/api/superadmin/drive-backup/authorize', methods=['GET'])
@login_required
def superadmin_drive_backup_authorize():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    if not GOOGLE_CALENDAR_AVAILABLE:
        return jsonify({'error': 'Librerías de Google no instaladas en el servidor.'}), 500
    if not os.path.exists(CLIENT_SECRETS_FILE):
        return "Error: Falta credentials.json en el servidor.", 400
    redirect_uri = url_for('admin.superadmin_drive_backup_callback', _external=True)
    if not redirect_uri.startswith('https://') and 'localhost' not in redirect_uri and '127.0.0.1' not in redirect_uri:
        redirect_uri = redirect_uri.replace('http://', 'https://')
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE,
        scopes=DRIVE_BACKUP_SCOPES,
        redirect_uri=redirect_uri
    )
    auth_url, state = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )
    session['drive_backup_state'] = state
    verifier = getattr(flow, 'code_verifier', None)
    if verifier:
        session['drive_backup_verifier'] = verifier
        try:
            db = get_db()
            db.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)",
                (f'drive_backup_verifier_{state}', verifier)
            )
            db.commit()
        except Exception:
            pass
    return redirect(auth_url)

@admin_bp.route('/api/superadmin/drive-backup/callback', methods=['GET'])
def superadmin_drive_backup_callback():
    try:
        if not GOOGLE_CALENDAR_AVAILABLE:
            return "Librerías de Google no instaladas.", 500
        redirect_uri = url_for('admin.superadmin_drive_backup_callback', _external=True)
        if not redirect_uri.startswith('https://') and 'localhost' not in redirect_uri and '127.0.0.1' not in redirect_uri:
            redirect_uri = redirect_uri.replace('http://', 'https://')
        state_val = request.args.get('state') or session.get('drive_backup_state')
        verifier = session.get('drive_backup_verifier')
        db = get_db()
        if not verifier and state_val:
            try:
                v_row = db.execute(
                    "SELECT valor FROM configuracion WHERE clave = ?",
                    (f'drive_backup_verifier_{state_val}',)
                ).fetchone()
                if v_row and v_row['valor']:
                    verifier = v_row['valor']
            except Exception:
                pass
        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=DRIVE_BACKUP_SCOPES,
            state=state_val,
            redirect_uri=redirect_uri
        )
        if verifier:
            flow.code_verifier = verifier
        auth_resp = request.url
        if not auth_resp.startswith('https://') and 'localhost' not in auth_resp and '127.0.0.1' not in auth_resp:
            auth_resp = auth_resp.replace('http://', 'https://')
        flow.fetch_token(authorization_response=auth_resp)
        creds = flow.credentials
        db.execute(
            "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('google_drive_backup_token', ?)",
            (creds.to_json(),)
        )
        if state_val:
            try:
                db.execute("DELETE FROM configuracion WHERE clave = ?", (f'drive_backup_verifier_{state_val}',))
            except Exception:
                pass
        db.commit()
        return """
        <html>
            <body style="font-family: sans-serif; text-align: center; padding: 2rem;">
                <h2 style="color: #059669;">✓ Google Drive vinculado para respaldos automáticos</h2>
                <p>Los respaldos diarios de <b>Espacio Terapéutico</b> se guardarán en la carpeta <b>Respaldos Espacio Terapéutico</b>. Esta ventana se cerrará en breve.</p>
                <script>
                    if (window.opener) { try { window.opener.location.reload(); } catch(e) {} }
                    setTimeout(() => window.close(), 2200);
                </script>
            </body>
        </html>
        """
    except Exception as e:
        return f"Error al vincular Google Drive para respaldos: {str(e)}", 500

@admin_bp.route('/api/superadmin/drive-backup/run-now', methods=['POST'])
@login_required
def superadmin_drive_backup_run_now():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    try:
        from backup_to_gdrive import run_gdrive_backup
        info = run_gdrive_backup()
        return jsonify({
            'success': True,
            'message': f"✅ Respaldo subido a Google Drive ({info['folder']}): {info['file_name']} ({info['size_kb']} KB)",
            'info': info
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@admin_bp.route('/api/google/sync', methods=['POST'])
@login_required
def sync_google_calendar():
    import traceback
    try:
        user_id = session.get('user_id')
        service = get_calendar_service(user_id)
        if not service:
            return jsonify({'error': 'Google Calendar no está configurado o autorizado.'}), 400
            
        db = get_db()
        cursor = db.cursor()
        
        # 1. Traer eventos futuros de Google Calendar
        now = datetime.datetime.utcnow().isoformat() + 'Z' # 'Z' indica UTC
        events_result = service.events().list(
            calendarId='primary', timeMin=now,
            maxResults=100, singleEvents=True,
            orderBy='startTime'
        ).execute()
        g_events = events_result.get('items', [])
        
        synced_count = 0
        for ge in g_events:
            g_id = ge['id']
            summary = ge.get('summary', '')
            desc = ge.get('description', '')
            
            # Buscar si el evento ya está sincronizado localmente
            cursor.execute("SELECT id FROM agenda_finanzas WHERE google_event_id = ?", (g_id,))
            local_event = cursor.fetchone()
            
            if local_event:
                # Ya existe localmente. Actualizamos fecha/hora si cambió
                start = ge['start'].get('dateTime') or ge['start'].get('date')
                if start and 'T' in start:
                    fecha_g = start.split('T')[0]
                    hora_g = start.split('T')[1][:5]
                    
                    cursor.execute("""
                        UPDATE agenda_finanzas 
                        SET fecha = ?, hora = ? 
                        WHERE google_event_id = ?
                    """, (fecha_g, hora_g, g_id))
                synced_count += 1
            else:
                # Es nuevo desde Google Calendar. Intentamos enlazarlo a un paciente por correo de asistentes o por nombre limpio
                paciente_id = None
                
                # 1. Buscar coincidencia por email de los asistentes de Google Calendar
                attendees = ge.get('attendees', [])
                for att in attendees:
                    att_email = (att.get('email') or '').strip().lower()
                    if att_email and '@' in att_email:
                        cursor.execute("SELECT id FROM pacientes WHERE LOWER(email) = ? LIMIT 1", (att_email,))
                        p_row = cursor.fetchone()
                        if p_row:
                            paciente_id = p_row['id']
                            break

                # 2. Si no se encontró por email, limpiar prefijos, estados, emojis y variantes de "Consulta [Modalidad] -"
                clean_name = summary
                for pfx in ['🟠 [Pendiente]', '🟢 [Confirmada]', '🔴 [Cancelada]', '🟠 [Reprogramada]', '[Pendiente]', '[Confirmada]', '[Cancelada]', '[Reprogramada]', '🟠', '🟢', '🔴', '✅', '⛔']:
                    clean_name = clean_name.replace(pfx, '')
                clean_name = clean_name.strip()
                nombre_buscado = re.sub(r'(?i)^consulta\s*[^:\-–—]*[:\-–—]\s*', '', clean_name).strip()

                if not paciente_id and nombre_buscado:
                    cursor.execute("""
                        SELECT id FROM pacientes 
                        WHERE (nombres || ' ' || apellidos) LIKE ? 
                           OR (apellidos || ' ' || nombres) LIKE ?
                           OR nombres LIKE ?
                        LIMIT 1
                    """, (f"%{nombre_buscado}%", f"%{nombre_buscado}%", f"%{nombre_buscado}%"))
                    pac_row = cursor.fetchone()
                    if pac_row:
                        paciente_id = pac_row['id']
                
                if paciente_id:
                    start = ge['start'].get('dateTime') or ge['start'].get('date')
                    if start and 'T' in start:
                        fecha_g = start.split('T')[0]
                        hora_g = start.split('T')[1][:5]
                        
                        # Extraer modalidad del resumen o de la descripción
                        m_mod = re.search(r'(?i)consulta\s+([^:\-–—]+)[:\-–—]', clean_name)
                        extracted_mod = m_mod.group(1).strip() if m_mod else ''
                        if extracted_mod.lower() in ('psicológica', 'psicologica'):
                            extracted_mod = ''

                        modalidad = extracted_mod or 'Online'
                        if not extracted_mod:
                            if 'Presencial' in desc or 'presencial' in summary.lower():
                                modalidad = 'Presencial'
                            elif 'UPTAEB' in desc or 'uptaeb' in summary.lower():
                                modalidad = 'UPTAEB'
                            elif 'Online' in desc or 'online' in summary.lower():
                                modalidad = 'Online'
                            
                        from routes_agenda import get_appointment_fee
                        monto_sync, moneda_sync = get_appointment_fee(cursor, paciente_id, user_id, modalidad)
                        
                        cursor.execute("""
                            INSERT INTO agenda_finanzas (
                                paciente_id, fecha, hora, tipo_consulta, monto, moneda, 
                                estado_pago, control_uso, google_event_id, cantidad_sesiones, creado_por_user_id
                            ) VALUES (?, ?, ?, ?, ?, ?, 'Agendada', 'No consumida', ?, 1, ?)
                        """, (paciente_id, fecha_g, hora_g, modalidad, monto_sync, moneda_sync, g_id, user_id))
                        synced_count += 1
                        
                        if paciente_id and user_id:
                            try:
                                cursor.execute("""
                                    UPDATE pacientes 
                                    SET psicologo_id = ? 
                                    WHERE id = ? AND (psicologo_id IS NULL OR psicologo_id = 1)
                                """, (user_id, paciente_id))
                            except Exception:
                                pass

        # 2. Exportar citas futuras locales que no tengan google_event_id hacia Google Calendar
        today_str = datetime.datetime.now().strftime("%Y-%m-%d")
        cursor.execute("""
            SELECT af.id, af.fecha, af.hora, af.tipo_consulta, p.nombres, p.apellidos, p.email
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.google_event_id IS NULL
              AND af.fecha >= ?
              AND (af.estado_pago IS NULL OR (af.estado_pago NOT LIKE 'Cancelada%' AND af.estado_pago != 'Reprogramada'))
              AND (p.psicologo_id = ? OR ? IS NULL)
        """, (today_str, user_id, user_id))
        local_pending = cursor.fetchall()

        # Cargar configuración de duración del psicólogo una sola vez para el loop
        from routes_agenda import get_appointment_duration_and_recess
        cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (user_id,))
        _u_row = cursor.fetchone()
        _sync_perfiles = []
        _sync_dur_default = 60
        if _u_row:
            import json as _json2
            _raw2 = (_u_row['configuracion_horarios_visual'] if hasattr(_u_row, 'keys') else _u_row[0]) or ''
            if _raw2:
                try:
                    _cfg2 = _json2.loads(_raw2)
                    _sync_dur_default = int(_cfg2.get('duracion', 60))
                    _raw_p2 = _cfg2.get('perfiles', [])
                    _sync_perfiles = list(_raw_p2.values()) if isinstance(_raw_p2, dict) else _raw_p2
                except:
                    pass

        pushed_count = 0
        for lp in local_pending:
            try:
                pac_nombre = f"{lp['nombres']} {lp['apellidos']}"
                _lp_dur, _ = get_appointment_duration_and_recess(lp['tipo_consulta'], _sync_perfiles, _sync_dur_default)
                from datetime import datetime as _dt2, timedelta as _td2
                _lp_start = _dt2.strptime(f"{lp['fecha']}T{lp['hora']}", "%Y-%m-%dT%H:%M")
                _lp_end = _lp_start + _td2(minutes=_lp_dur)
                start_dt = _lp_start.strftime("%Y-%m-%dT%H:%M:%S-04:00")
                end_dt = _lp_end.strftime("%Y-%m-%dT%H:%M:%S-04:00")
                
                is_conf = bool(lp.get('confirmada'))
                is_canc = lp.get('estado_pago') in ['Cancelada con aviso', 'Cancelada sin aviso']
                if is_canc:
                    prefix = "🔴 "
                    c_id = '11'
                elif is_conf:
                    prefix = "🟢 "
                    c_id = '10'
                else:
                    prefix = "🟠 "
                    c_id = '6'

                mod_label = (lp['tipo_consulta'] or '').strip()
                summary_exp = f"{prefix}Consulta {mod_label} - {pac_nombre}" if mod_label else f"{prefix}Consulta Psicológica - {pac_nombre}"

                event_b = {
                    'summary': summary_exp,
                    'colorId': c_id,
                    'description': f"Modalidad: {lp['tipo_consulta']}",
                    'start': {'dateTime': start_dt, 'timeZone': 'America/Caracas'},
                    'end': {'dateTime': end_dt, 'timeZone': 'America/Caracas'}
                }
                if lp['email']:
                    event_b['attendees'] = [{'email': lp['email'], 'displayName': pac_nombre}]
                    
                g_ev = service.events().insert(calendarId='primary', body=event_b, sendUpdates='all').execute()
                if g_ev.get('id'):
                    cursor.execute("UPDATE agenda_finanzas SET google_event_id = ? WHERE id = ?", (g_ev['id'], lp['id']))
                    pushed_count += 1
            except Exception as pe:
                print("Error enviando cita local a Google Calendar:", pe)

        db.commit()
        
        msg = f"✓ Sincronización completada exitosamente."
        if pushed_count > 0:
            msg += f" {pushed_count} cita(s) enviada(s) a Google Calendar."
        if synced_count > 0:
            msg += f" {synced_count} evento(s) actualizado(s)/importado(s)."
        if pushed_count == 0 and synced_count == 0:
            msg += " Tu agenda ya estaba 100% al día."
            
        return jsonify({'success': msg})
        
    except Exception as e:
        print("Error durante la sincronización de Google Calendar:", traceback.format_exc())
        return jsonify({'error': f'Error durante la sincronización: {str(e)}'}), 500


# ==========================================
# EXPORTACIÓN A WORD (.DOCX) Y RESPALDOS
# ==========================================

def generate_patient_docx(cursor, patient_id):
    """
    Genera y retorna un objeto docx.Document() con el expediente clínico completo del paciente:
    - Datos personales y filiación
    - Antecedentes e impresión diagnóstica (descifrados)
    - Evolución cronológica de todas las sesiones
    - Tests psicológicos aplicados y resultados
    - Historial de citas y balance financiero
    """
    import docx
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from app import decrypt_clinical_text

    cursor.execute("SELECT * FROM pacientes WHERE id = ?", (patient_id,))
    pac = cursor.fetchone()
    if not pac:
        return None

    # Obtener datos del terapeuta
    psych_id = pac['psicologo_id'] or 1
    cursor.execute("SELECT nombres, apellidos, estudios, federacion FROM usuarios WHERE id = ?", (psych_id,))
    psych = cursor.fetchone()
    psych_nombre = f"Psic. {psych['nombres']} {psych['apellidos']}".strip() if psych else "Psicólogo Tratante"

    cursor.execute("SELECT * FROM sesiones WHERE paciente_id = ? ORDER BY fecha ASC", (patient_id,))
    sessions = cursor.fetchall()

    cursor.execute("SELECT * FROM agenda_finanzas WHERE paciente_id = ? ORDER BY fecha ASC", (patient_id,))
    finance_events = cursor.fetchall()

    cursor.execute("""
        SELECT a.*, td.nombre as test_nombre, td.siglas as test_siglas
        FROM test_asignaciones a
        LEFT JOIN tests_definiciones td ON a.test_code = td.code
        WHERE a.patient_id = ?
        ORDER BY a.fecha_asignacion ASC
    """, (patient_id,))
    tests = cursor.fetchall()

    # Descifrar campos sensibles
    pac_dict = dict(pac)
    for field in ['antecedentes_medicos_personales', 'antecedentes_medicos_familiares', 
                  'antecedentes_psicologicos_personales', 'antecedentes_psicologicos_familiares',
                  'asistencia_previa_psicologo', 'motivo_consulta', 'expectativas', 
                  'farmacologia', 'diagnostico']:
        if pac_dict.get(field):
            pac_dict[field] = decrypt_clinical_text(pac_dict[field])

    doc = docx.Document()

    # Título Principal y Encabezado Institucional
    title = doc.add_paragraph()
    title_run = title.add_run("HISTORIA CLÍNICA Y EXPEDIENTE PSICOLÓGICO")
    title_run.bold = True
    title_run.font.size = Pt(18)
    title_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    subtitle = doc.add_paragraph()
    sub_run = subtitle.add_run(f"Consultante: {pac_dict['nombres']} {pac_dict['apellidos']} | Cédula: {pac_dict['cedula']} | Terapeuta: {psych_nombre}")
    sub_run.italic = True
    sub_run.font.size = Pt(11)
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph("__________________________________________________________________")

    # 1. Datos Personales y Filiación
    h1 = doc.add_heading(level=1)
    h1_run = h1.add_run("1. Datos Personales y Filiación")
    h1_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)

    table_data = [
        ("Nombres y Apellidos", f"{pac_dict['nombres']} {pac_dict['apellidos']}"),
        ("Cédula de Identidad", pac_dict['cedula']),
        ("Pronombre / Género", f"{pac_dict.get('pronombre') or 'N/A'} / {pac_dict.get('genero') or 'N/A'}"),
        ("Edad", str(pac_dict.get('edad')) if pac_dict.get('edad') else "N/A"),
        ("Lugar y Fecha de Nacimiento", f"{pac_dict.get('lugar_nacimiento') or 'N/A'} ({pac_dict.get('fecha_nacimiento') or 'N/A'})"),
        ("Residencia Actual", f"{pac_dict.get('ciudad') or ''}, {pac_dict.get('pais') or ''}".strip(', ') or "N/A"),
        ("Reside con", pac_dict.get('con_quien_reside') or "N/A"),
        ("Nivel Académico / Ocupación", f"{pac_dict.get('nivel_academico') or 'N/A'} / {pac_dict.get('ocupacion') or 'N/A'}"),
        ("Estado Civil", pac_dict.get('estado_civil') or "N/A"),
        ("Teléfono", pac_dict.get('telefono') or "N/A"),
        ("Zona Horaria", pac_dict.get('zona_horaria') or "America/Caracas")
    ]

    table = doc.add_table(rows=0, cols=2)
    table.style = 'Light Shading Accent 1'
    for label, val in table_data:
        row_cells = table.add_row().cells
        row_cells[0].text = label
        row_cells[1].text = str(val)

    doc.add_paragraph()

    # 2. Antecedentes e Impresión Diagnóstica
    h2 = doc.add_heading(level=1)
    h2_run = h2.add_run("2. Antecedentes e Impresión Diagnóstica")
    h2_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)

    doc.add_paragraph().add_run("Antecedentes Médicos:").bold = True
    doc.add_paragraph(f"- Personales: {pac_dict.get('antecedentes_medicos_personales') or 'Sin registrar'}")
    doc.add_paragraph(f"- Familiares: {pac_dict.get('antecedentes_medicos_familiares') or 'Sin registrar'}")

    doc.add_paragraph().add_run("Antecedentes Psicológicos y Psiquiátricos:").bold = True
    doc.add_paragraph(f"- Personales: {pac_dict.get('antecedentes_psicologicos_personales') or 'Sin registrar'}")
    doc.add_paragraph(f"- Familiares: {pac_dict.get('antecedentes_psicologicos_familiares') or 'Sin registrar'}")

    doc.add_paragraph().add_run("Motivo de Consulta y Expectativas:").bold = True
    doc.add_paragraph(f"- Asistencia previa al psicólogo: {pac_dict.get('asistencia_previa_psicologo') or 'Sin registrar'}")
    doc.add_paragraph(f"- Motivo de consulta actual: {pac_dict.get('motivo_consulta') or 'Sin registrar'}")
    doc.add_paragraph(f"- Expectativas del proceso: {pac_dict.get('expectativas') or 'Sin registrar'}")

    doc.add_paragraph().add_run("Tratamiento Farmacológico:").bold = True
    doc.add_paragraph(pac_dict.get('farmacologia') or "Ninguno")

    doc.add_paragraph().add_run("Contacto de Emergencia:").bold = True
    doc.add_paragraph(f"{pac_dict.get('contacto_emergencia_nombre') or 'N/A'} ({pac_dict.get('contacto_emergencia_parentesco') or 'N/A'})")

    doc.add_paragraph().add_run("Impresión Diagnóstica Evolutiva:").bold = True
    doc.add_paragraph(pac_dict.get('diagnostico') or "Sin impresión diagnóstica anotada.")

    doc.add_page_break()

    # 3. Evolución Cronológica (Sesiones)
    h3 = doc.add_heading(level=1)
    h3_run = h3.add_run("3. Registro de Sesiones (Evolución Terapéutica)")
    h3_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)

    if not sessions:
        doc.add_paragraph("No hay sesiones de evolución registradas para este consultante.")
    else:
        for idx, s in enumerate(sessions, 1):
            s_resumen = decrypt_clinical_text(s['resumen']) or "Sin resumen."
            s_tareas = decrypt_clinical_text(s['tareas_asignadas']) or "Ninguna."
            s_recursos = decrypt_clinical_text(s['recursos_entregados']) or "Ninguno."
            s_anotaciones = decrypt_clinical_text(s['anotaciones_proxima']) or "Ninguna."
            s_compromisos = decrypt_clinical_text(s['compromisos_psicologo']) or "Ninguno."

            p_ses = doc.add_paragraph()
            p_ses.add_run(f"Sesión N° {idx} — Fecha: {s['fecha']} | Modalidad: {s['modalidad']} | Estado: {s['estado']}").bold = True
            doc.add_paragraph().add_run("Resumen abordado:").bold = True
            doc.add_paragraph(s_resumen)
            doc.add_paragraph().add_run("Tareas asignadas al consultante:").bold = True
            doc.add_paragraph(s_tareas)
            doc.add_paragraph().add_run("Recursos entregados:").bold = True
            doc.add_paragraph(s_recursos)
            doc.add_paragraph().add_run("Anotaciones próxima consulta:").bold = True
            doc.add_paragraph(s_anotaciones)
            doc.add_paragraph().add_run("Compromisos del terapeuta:").bold = True
            doc.add_paragraph(s_compromisos)
            doc.add_paragraph("____________________________________________________")

    # 4. Instrumentos y Evaluaciones Psicológicas
    doc.add_page_break()
    h4 = doc.add_heading(level=1)
    h4_run = h4.add_run("4. Instrumentos y Evaluaciones Psicológicas Aplicadas")
    h4_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)

    if not tests:
        doc.add_paragraph("No se registran tests psicométricos asignados a este consultante.")
    else:
        table_t = doc.add_table(rows=1, cols=5)
        table_t.style = 'Light Shading Accent 1'
        hdr_t = table_t.rows[0].cells
        hdr_t[0].text = 'Test'
        hdr_t[1].text = 'Fecha'
        hdr_t[2].text = 'Estado'
        hdr_t[3].text = 'Puntaje'
        hdr_t[4].text = 'Clasificación'

        for t in tests:
            row_t = table_t.add_row().cells
            row_t[0].text = f"{t['test_nombre'] or t['test_code']} ({t.get('test_siglas') or ''})".strip()
            row_t[1].text = str(t['fecha_asignacion'] or 'N/A')
            row_t[2].text = str(t['estado'] or 'Pendiente')
            row_t[3].text = str(t['puntaje_total']) if t['puntaje_total'] is not None else 'N/A'
            row_t[4].text = str(t['clasificacion_resultado'] or 'Sin clasificar')

    doc.add_paragraph()

    # 5. Historial de Citas y Finanzas
    h5 = doc.add_heading(level=1)
    h5_run = h5.add_run("5. Historial de Citas y Control de Finanzas")
    h5_run.font.color.rgb = RGBColor(0x3D, 0x1E, 0x3F)

    if not finance_events:
        doc.add_paragraph("No hay registro de citas o transacciones financieras asociadas.")
    else:
        table_f = doc.add_table(rows=1, cols=6)
        table_f.style = 'Light Shading Accent 1'
        hdr_cells = table_f.rows[0].cells
        hdr_cells[0].text = 'Fecha'
        hdr_cells[1].text = 'Hora'
        hdr_cells[2].text = 'Modalidad'
        hdr_cells[3].text = 'Monto'
        hdr_cells[4].text = 'Estado Pago'
        hdr_cells[5].text = 'Control Uso'

        for fe in finance_events:
            row_cells = table_f.add_row().cells
            row_cells[0].text = fe['fecha'] or ''
            row_cells[1].text = fe['hora'] or ''
            row_cells[2].text = fe['tipo_consulta'] or ''
            row_cells[3].text = f"{fe['monto']} {fe['moneda']}"
            row_cells[4].text = fe['estado_pago'] or ''
            row_cells[5].text = fe['control_uso'] or ''

    # Pie institucional
    doc.add_paragraph()
    doc.add_paragraph("__________________________________________________________________")
    footer_p = doc.add_paragraph()
    footer_p.add_run("Expediente clínico confidencial emitido por Espacio Terapéutico. Documento legal protegido por secreto profesional y custodia de registros sanitarios.").italic = True

    return doc


@admin_bp.route('/api/export/word/<int:patient_id>', methods=['GET'])
@login_required
def export_word(patient_id):
    db = get_db()
    cursor = db.cursor()

    doc = generate_patient_docx(cursor, patient_id)
    if not doc:
        return jsonify({'error': 'Paciente no encontrado o sin datos.'}), 404

    cursor.execute("SELECT cedula FROM pacientes WHERE id = ?", (patient_id,))
    row = cursor.fetchone()
    cedula = row['cedula'] if row else str(patient_id)

    doc_io = io.BytesIO()
    doc.save(doc_io)
    doc_io.seek(0)

    filename = f"expediente_{cedula}.docx"
    return send_file(doc_io, as_attachment=True, download_name=filename, mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')


@admin_bp.route('/api/user/export-all-patients-zip', methods=['GET'])
@login_required
def export_all_patients_zip():
    """
    Genera y descarga un archivo .ZIP con el expediente individual en formato Word (.docx)
    de cada uno de los pacientes asignados al psicólogo actual.
    Garantiza el respaldo legal completo antes de cualquier baja o auditoría.
    """
    user_id = session.get('user_id')
    db = get_db()
    cursor = db.cursor()

    # Obtener terapeuta
    cursor.execute("SELECT * FROM usuarios WHERE id = ?", (user_id,))
    user = cursor.fetchone()
    if not user:
        return jsonify({'error': 'Usuario no encontrado.'}), 404

    # Obtener pacientes del terapeuta (o todos si es superadmin)
    is_superadmin = (session.get('role') in ['admin', 'superadmin']) and (user['username'].lower() == 'pamoraro' or user_id == 1)
    if is_superadmin:
        cursor.execute("SELECT id, nombres, apellidos, cedula FROM pacientes ORDER BY apellidos, nombres")
    else:
        cursor.execute("SELECT id, nombres, apellidos, cedula FROM pacientes WHERE psicologo_id = ? ORDER BY apellidos, nombres", (user_id,))

    patients = cursor.fetchall()
    if not patients:
        return jsonify({'error': 'No se encontraron pacientes asignados para respaldar.'}), 400

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for p in patients:
            try:
                doc = generate_patient_docx(cursor, p['id'])
                if doc:
                    doc_io = io.BytesIO()
                    doc.save(doc_io)
                    doc_io.seek(0)
                    safe_name = f"Expediente_{p['cedula']}_{p['nombres']}_{p['apellidos']}.docx".replace(' ', '_').replace('/', '_').replace('\\', '_')
                    zip_file.writestr(safe_name, doc_io.read())
            except Exception as e_doc:
                print(f"Error generando docx para paciente {p['id']}: {e_doc}")

    zip_buffer.seek(0)
    now_str = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    zip_filename = f"Respaldos_Clinicos_{user['username']}_{now_str}.zip"

    return send_file(
        zip_buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name=zip_filename
    )


@admin_bp.route('/api/user/delete-account', methods=['POST'])
@login_required
def delete_user_account():
    """
    Permite a un psicólogo solicitar la baja y desactivación de su cuenta,
    verificando su contraseña y confirmación explícita.
    """
    user_id = session.get('user_id')
    if user_id == 1:
        return jsonify({'error': 'La cuenta principal de Superadministrador del sistema no puede ser eliminada.'}), 403

    data = request.json or {}
    password = data.get('password', '').strip()
    confirm_text = data.get('confirm_text', '').strip()

    if not password:
        return jsonify({'error': 'Debes ingresar tu contraseña para confirmar la baja.'}), 400

    if confirm_text.upper() != 'ELIMINAR MI CUENTA':
        return jsonify({'error': 'Debes escribir exactamente "ELIMINAR MI CUENTA" para confirmar.'}), 400

    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT * FROM usuarios WHERE id = ?", (user_id,))
    user = cursor.fetchone()
    if not user:
        return jsonify({'error': 'Usuario no encontrado.'}), 404

    if not check_password_hash(user['password_hash'], password):
        return jsonify({'error': 'Contraseña incorrecta.'}), 400

    # Desactivar credenciales
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("""
        UPDATE usuarios 
        SET password_hash = 'DELETED_' || id,
            cuenta_aprobada = 0
        WHERE id = ?
    """, (user_id,))

    # Eliminar suscripciones de notificación
    cursor.execute("DELETE FROM fcm_subscriptions WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM web_push_subscriptions WHERE user_id = ?", (user_id,))
    db.commit()

    session.clear()

    return jsonify({
        'success': True,
        'message': 'Tu cuenta de profesional ha sido dada de baja y tus accesos desactivados correctamente.'
    })


# ==========================================
# COPIAS DE SEGURIDAD / RESPALDO
# ==========================================



@admin_bp.route('/api/backup', methods=['GET'])
@login_required
def create_backup():
    """Descarga la base de datos .db directamente al navegador."""
    if not os.path.exists(DATABASE):
        return jsonify({'error': 'La base de datos aún no se ha inicializado.'}), 400
        
    dt = datetime.datetime.now()
    now_str = dt.strftime("%Y-%m-%d_%H-%M")
    backup_filename = f"copia_seguridad_clinica_{now_str}.db"
    
    try:
        db = getattr(g, '_database', None)
        if db is not None:
            db.close()
            
        resp = send_file(
            DATABASE,
            as_attachment=True,
            download_name=backup_filename,
            mimetype='application/x-sqlite3'
        )
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp
    except Exception as e:
        return jsonify({'error': f'Error al descargar copia de seguridad: {str(e)}'}), 500



@admin_bp.route('/api/admin/backup/export-patients-word-zip', methods=['GET'])
@login_required
def export_patients_word_zip():
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id', 1)
    
    cursor.execute("SELECT * FROM pacientes WHERE psicologo_id = ?", (user_id,))
    patients = cursor.fetchall()
    
    if not patients:
        return jsonify({'error': 'No hay pacientes para exportar.'}), 404
        
    import io, zipfile, datetime
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn

    def set_cell_bg(cell, hex_color):
        tcPr = cell._element.get_or_add_tcPr()
        shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
        tcPr.append(shd)

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for p_row in patients:
            p = dict(p_row)
            doc = Document()

            title_p = doc.add_paragraph()
            title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r_title = title_p.add_run(f"EXPEDIENTE CLÍNICO DE {p.get('nombres','').upper()} {p.get('apellidos','').upper()}")
            r_title.bold = True
            r_title.font.size = Pt(16)
            r_title.font.color.rgb = RGBColor(16, 185, 129)

            h1 = doc.add_paragraph()
            r_h1 = h1.add_run("1. DATOS DE IDENTIFICACIÓN Y ANTECEDENTES")
            r_h1.bold = True
            r_h1.font.size = Pt(12)

            table = doc.add_table(rows=0, cols=2)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            fields = [
                ("Nombre Completo", f"{p.get('nombres','')} {p.get('apellidos','')}"),
                ("Cédula / ID", p.get('cedula','N/A')),
                ("Teléfono", p.get('telefono','N/A')),
                ("Correo Electrónico", p.get('email','N/A')),
                ("Edad / Género", f"{p.get('edad','N/A')} años / {p.get('genero','N/A')}"),
                ("Estado Civil", p.get('estado_civil','N/A')),
                ("Ocupación", p.get('ocupacion','N/A')),
                ("Motivo de Consulta", p.get('motivo_consulta','N/A')),
                ("Diagnóstico Inicial", p.get('diagnostico','Sin diagnóstico registrado'))
            ]
            for label, val in fields:
                row_cells = table.add_row().cells
                row_cells[0].text = label
                row_cells[1].text = str(val or 'N/A')
                set_cell_bg(row_cells[0], "F8FAFC")

            doc.add_paragraph().paragraph_format.space_after = Pt(12)
            raw_filename = f"Expediente_{p.get('cedula', 'ID')}_{p.get('nombres', '')}_{p.get('apellidos', '')}.docx"
            safe_filename = re.sub(r'[\\/*?:"<>|]', '_', raw_filename).replace(' ', '_')
            
            doc_stream = io.BytesIO()
            doc.save(doc_stream)
            zip_file.writestr(safe_filename, doc_stream.getvalue())

    zip_buffer.seek(0)
    today_str = datetime.date.today().strftime('%Y-%m-%d')
    return send_file(
        zip_buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'Expedientes_Pacientes_EspacioTerapeutico_{today_str}.zip'
    )

@admin_bp.route('/api/restore', methods=['POST'])
@login_required
def restore_backup():
    if 'file' not in request.files:
        return jsonify({'error': 'No se cargó ningún archivo.'}), 400
        
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Nombre de archivo vacío.'}), 400
        
    if not file.filename.endswith('.db'):
        return jsonify({'error': 'El archivo de respaldo debe tener extensión .db'}), 400

    import tempfile, sqlite3 as _sqlite3

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.db')
    file.save(tmp.name)
    tmp.close()

    stats = {'pacientes': 0, 'agenda': 0, 'sesiones': 0, 'omitidos': 0, 'errores': []}

    try:
        conn_b = _sqlite3.connect(tmp.name)
        conn_b.row_factory = _sqlite3.Row
        cur_b = conn_b.cursor()

        cur_b.execute("SELECT name FROM sqlite_master WHERE type='table'")
        backup_tables = {r[0] for r in cur_b.fetchall()}

        db_target = get_db()
        cur_t = db_target.cursor()
        cur_t.execute("SELECT id FROM usuarios WHERE id = ?", (session.get('user_id', 1),))
        psic_row = cur_t.fetchone()
        psic_id = psic_row['id'] if psic_row else 1

        def backup_cols(table_name):
            try:
                cur_b.execute(f"PRAGMA table_info(`{table_name}`)")
                return {r['name'] for r in cur_b.fetchall()}
            except Exception:
                return set()

        if 'pacientes' in backup_tables:
            cols_b = backup_cols('pacientes')
            cur_b.execute("SELECT * FROM pacientes")
            for p in cur_b.fetchall():
                p = dict(p)
                cedula = p.get('cedula') or ''
                cur_t.execute(
                    "SELECT id FROM pacientes WHERE id=? OR (cedula!='' AND cedula=?)",
                    (p['id'], cedula)
                )
                if cur_t.fetchone():
                    stats['omitidos'] += 1
                    continue
                try:
                    cur_t.execute("""
                        INSERT INTO pacientes (
                            id, nombres, apellidos, cedula, pronombre, genero, edad,
                            lugar_nacimiento, fecha_nacimiento, residencia_actual,
                            con_quien_reside, nivel_academico, ocupacion, estado_civil,
                            antecedentes_medicos_familiares, antecedentes_medicos_personales,
                            antecedentes_psicologicos_familiares, antecedentes_psicologicos_personales,
                            asistencia_previa_psicologo, motivo_consulta, expectativas,
                            farmacologia, contacto_emergencia_nombre, contacto_emergencia_parentesco,
                            diagnostico, fecha_registro, telefono, email, psicologo_id
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        p['id'],
                        p.get('nombres', ''),
                        p.get('apellidos', ''),
                        p.get('cedula', ''),
                        p.get('pronombre', ''),
                        p.get('genero', ''),
                        p.get('edad', ''),
                        p.get('lugar_nacimiento', ''),
                        p.get('fecha_nacimiento', ''),
                        p.get('residencia_actual', ''),
                        p.get('con_quien_reside', ''),
                        p.get('nivel_academico', ''),
                        p.get('ocupacion', ''),
                        p.get('estado_civil', ''),
                        p.get('antecedentes_medicos_familiares', ''),
                        p.get('antecedentes_medicos_personales', ''),
                        p.get('antecedentes_psicologicos_familiares', ''),
                        p.get('antecedentes_psicologicos_personales', ''),
                        p.get('asistencia_previa_psicologo', ''),
                        p.get('motivo_consulta', ''),
                        p.get('expectativas', ''),
                        p.get('farmacologia', ''),
                        p.get('contacto_emergencia_nombre', ''),
                        p.get('contacto_emergencia_parentesco', ''),
                        p.get('diagnostico', ''),
                        p.get('fecha_registro', ''),
                        p.get('telefono', ''),
                        p.get('email', ''),
                        p.get('psicologo_id', psic_id)
                    ))
                    stats['pacientes'] += 1
                except Exception as e:
                    stats['errores'].append(f"Paciente {p.get('nombres','?')}: {str(e)[:60]}")

        if 'agenda_finanzas' in backup_tables:
            cur_b.execute("SELECT * FROM agenda_finanzas")
            for a in cur_b.fetchall():
                a = dict(a)
                cur_t.execute("SELECT id FROM agenda_finanzas WHERE id=?", (a['id'],))
                if cur_t.fetchone():
                    stats['omitidos'] += 1
                    continue
                try:
                    cur_t.execute("""
                        INSERT INTO agenda_finanzas (
                            id, paciente_id, fecha, hora, google_event_id, tipo_consulta,
                            monto, moneda, estado_pago, control_uso, fecha_liquidacion,
                            cantidad_sesiones, referencia, metodo_pago, fecha_pago, confirmada
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        a['id'], a.get('paciente_id'), a.get('fecha',''),
                        a.get('hora',''), a.get('google_event_id',''),
                        a.get('tipo_consulta','Individual'),
                        a.get('monto', 0), a.get('moneda','USD'),
                        a.get('estado_pago','Pendiente'),
                        a.get('control_uso', 0), a.get('fecha_liquidacion',''),
                        a.get('cantidad_sesiones', 1), a.get('referencia',''),
                        a.get('metodo_pago',''), a.get('fecha_pago',''),
                        a.get('confirmada', 1)
                    ))
                    stats['agenda'] += 1
                except Exception as e:
                    stats['errores'].append(f"Agenda id={a.get('id')}: {str(e)[:60]}")

        if 'sesiones' in backup_tables:
            from app import encrypt_clinical_text
            cur_b.execute("SELECT * FROM sesiones")
            for s in cur_b.fetchall():
                s = dict(s)
                cur_t.execute("SELECT id FROM sesiones WHERE id=?", (s['id'],))
                if cur_t.fetchone():
                    stats['omitidos'] += 1
                    continue

                def _safe_enc(val):
                    if not val:
                        return ''
                    v = str(val)
                    if v.startswith('enc:'):
                        return v
                    return encrypt_clinical_text(v)

                try:
                    cur_t.execute("""
                        INSERT INTO sesiones (
                            id, paciente_id, agenda_id, fecha, modalidad, estado,
                            resumen, tareas_asignadas, recursos_entregados,
                            anotaciones_proxima, compromisos_psicologo,
                            diagnostico, test_aplicados, archivo_adjunto
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        s['id'], s.get('paciente_id'), s.get('agenda_id'),
                        s.get('fecha',''), s.get('modalidad','Online'),
                        s.get('estado','Realizada'),
                        _safe_enc(s.get('resumen')),
                        s.get('tareas_asignadas',''),
                        s.get('recursos_entregados',''),
                        _safe_enc(s.get('anotaciones_proxima')),
                        _safe_enc(s.get('compromisos_psicologo')),
                        _safe_enc(s.get('diagnostico')),
                        _safe_enc(s.get('test_aplicados')),
                        s.get('archivo_adjunto','')
                    ))
                    stats['sesiones'] += 1
                except Exception as e:
                    stats['errores'].append(f"Sesión id={s.get('id')}: {str(e)[:60]}")

        db_target.commit()
        conn_b.close()
        try:
            os.unlink(tmp.name)
        except Exception:
            pass

        msg = (f"Restauración completada: "
               f"{stats['pacientes']} pacientes, "
               f"{stats['agenda']} registros financieros, "
               f"{stats['sesiones']} sesiones importadas. "
               f"{stats['omitidos']} registros ya existían (omitidos).")
        if stats['errores']:
            msg += f" Advertencias: {'; '.join(stats['errores'][:3])}"

        return jsonify({'success': msg, 'stats': stats})

    except Exception as e:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass
        return jsonify({'error': f'Error al restaurar: {str(e)}'}), 500

@admin_bp.after_request
def after_request(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response


@admin_bp.route('/api/onboarding/skip', methods=['POST'])
@login_required
def skip_onboarding():
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    cursor.execute("UPDATE usuarios SET primer_inicio = 0 WHERE id = ?", (user_id,))
    return jsonify({'success': 'Onboarding omitido con éxito.'})

@admin_bp.route('/api/onboarding/complete', methods=['POST'])
@login_required
def complete_onboarding():
    data = request.json or {}
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Sesión no válida.'}), 401

    db = get_db()
    cursor = db.cursor()
    nombres = data.get('nombres')
    apellidos = data.get('apellidos')
    estudios = data.get('estudios', '')
    federacion = data.get('federacion', '')
    raw_slug = data.get('slug') or f"psic.{nombres}{apellidos}"
    cleaned_slug = raw_slug.strip().lower().replace(" ", "").replace("/", "").replace(".", "")
    if not cleaned_slug.startswith("psic"):
        cleaned_slug = "psic." + cleaned_slug
    else:
        cleaned_slug = "psic." + cleaned_slug[4:]
        
    duracion = int(data.get('duracion', 60))
    receso = int(data.get('receso', 15))
    perfiles = data.get('perfiles', [])
    metodos_pago = data.get('metodos_pago', {})
    
    if not nombres or not apellidos:
        return jsonify({'error': 'Nombres y Apellidos son obligatorios.'}), 400
        
    cursor.execute("SELECT id FROM usuarios WHERE slug = ? AND id != ?", (cleaned_slug, user_id))
    if cursor.fetchone():
        cleaned_slug = f"{cleaned_slug}{user_id}"

    default_visual = {
        "duracion": duracion,
        "receso": receso,
        "antelacion": 24,
        "alerta_confirmacion": 24,
        "alerta_recordatorio": 2,
        "alerta_recordatorio_tipo": "horas",
        "alerta_recordatorio_valor": 2,
        "alerta_cierre": 2,
        "limite_cancelacion_tipo": "mismo_dia",
        "limite_cancelacion_valor": "07:00",
        "politica_cancelacion_tipo": "horas",
        "politica_cancelacion_valor": 24,
        "perfiles": perfiles if perfiles else [
            {
                "id": "default_online",
                "nombre": "Horario Online",
                "modalidad": "Online",
                "dias": [
                    {"dia": 1, "nombre": "Lunes", "activo": True, "rangos": [{"inicio": "12:00", "fin": "16:00"}, {"inicio": "18:00", "fin": "22:00"}]},
                    {"dia": 2, "nombre": "Martes", "activo": True, "rangos": [{"inicio": "18:00", "fin": "22:00"}]},
                    {"dia": 3, "nombre": "Miércoles", "activo": False, "rangos": []},
                    {"dia": 4, "nombre": "Jueves", "activo": False, "rangos": []},
                    {"dia": 5, "nombre": "Viernes", "activo": False, "rangos": []},
                    {"dia": 6, "nombre": "Sábado", "activo": False, "rangos": []},
                    {"dia": 0, "nombre": "Domingo", "activo": False, "rangos": []}
                ]
            },
            {
                "id": "default_presencial",
                "nombre": "Horario Presencial",
                "modalidad": "Presencial",
                "dias": [
                    {"dia": 1, "nombre": "Lunes", "activo": False, "rangos": []},
                    {"dia": 2, "nombre": "Martes", "activo": False, "rangos": []},
                    {"dia": 3, "nombre": "Miércoles", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}]},
                    {"dia": 4, "nombre": "Jueves", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}]},
                    {"dia": 5, "nombre": "Viernes", "activo": True, "rangos": [{"inicio": "08:00", "fin": "12:00"}]},
                    {"dia": 6, "nombre": "Sábado", "activo": False, "rangos": []},
                    {"dia": 0, "nombre": "Domingo", "activo": False, "rangos": []}
                ]
            }
        ]
    }
    
    cfg_visual_str = json.dumps(default_visual)
    metodos_pago_str = json.dumps(metodos_pago) if metodos_pago else json.dumps({})

    try:
        cursor.execute("""
            UPDATE usuarios
            SET nombres = ?, apellidos = ?, estudios = ?, federacion = ?,
                slug = ?, configuracion_horarios_visual = ?, metodos_pago = ?,
                primer_inicio = 0
            WHERE id = ?
        """, (nombres, apellidos, estudios, federacion, cleaned_slug, cfg_visual_str, metodos_pago_str, user_id))
        db.commit()
        return jsonify({'success': '¡Bienvenido a tu consultorio! Configuración inicial completada.', 'slug': cleaned_slug})
    except Exception as e:
        return jsonify({'error': f'Error al guardar configuración inicial: {str(e)}'}), 500



@admin_bp.route('/api/superadmin/therapists/<int:user_id>', methods=['DELETE'])
@login_required
def superadmin_delete_therapist(user_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, username, nombres, apellidos FROM usuarios WHERE id = ? AND role = 'psicologo'", (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Psicólogo no encontrado.'}), 404
        
    try:
        # Obtener pacientes del psicólogo antes de eliminar para limpiar Firebase
        cursor.execute("SELECT id, username, cedula FROM pacientes WHERE psicologo_id = ?", (user_id,))
        pats_to_delete = cursor.fetchall()
        
        # Cascade cleanup of all psychologist data
        cursor.execute("DELETE FROM pizarra_terapeutica WHERE paciente_id IN (SELECT id FROM pacientes WHERE psicologo_id = ?)", (user_id,))
        cursor.execute("DELETE FROM agenda_finanzas WHERE paciente_id IN (SELECT id FROM pacientes WHERE psicologo_id = ?)", (user_id,))
        cursor.execute("DELETE FROM sesiones WHERE paciente_id IN (SELECT id FROM pacientes WHERE psicologo_id = ?)", (user_id,))
        cursor.execute("DELETE FROM pacientes WHERE psicologo_id = ?", (user_id,))
        cursor.execute("DELETE FROM notificaciones WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM fcm_subscriptions WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM usuarios WHERE id = ?", (user_id,))
        db.commit()
        
        # Limpiar pacientes de Firebase Realtime Database
        for pt in pats_to_delete:
            delete_patient_from_firebase(pt['id'], (pt['username'] or pt['cedula'] or '').strip())
            
        return jsonify({'success': f"Psicólogo '{row['nombres']} {row['apellidos']}' (@{row['username']}) y toda su información fueron eliminados con éxito."})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al eliminar psicólogo: {str(e)}'}), 500


# =========================================================================
# GESTIÓN DE TESTS PSICOLÓGICOS (SUPERADMIN)
# =========================================================================

@admin_bp.route('/api/admin/tests', methods=['GET'])
@login_required
def get_admin_tests():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403

    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        if 'ultimo_acceso' not in [c[1] for c in cursor.fetchall()]:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
            db.commit()
    except Exception:
        pass
    cursor.execute("""
        SELECT td.code, td.nombre, td.siglas, td.categoria, td.descripcion, td.instrucciones,
               (SELECT COUNT(*) FROM test_asignaciones ta WHERE ta.test_code = td.code) as total_asignaciones
        FROM tests_definiciones td
        ORDER BY td.categoria ASC, td.nombre ASC
    """)
    rows = cursor.fetchall()
    tests = [dict(r) for r in rows]

    cursor.execute("SELECT DISTINCT categoria FROM tests_definiciones WHERE categoria IS NOT NULL AND categoria != '' ORDER BY categoria ASC")
    categorias = [r[0] for r in cursor.fetchall()]

    return jsonify({'tests': tests, 'categorias': categorias})


@admin_bp.route('/api/admin/tests/<string:code>', methods=['PUT', 'POST'])
@login_required
def update_admin_test(code):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado. Se requieren permisos de superadministrador.'}), 403

    data = request.json or {}
    nombre = (data.get('nombre') or '').strip()
    siglas = (data.get('siglas') or '').strip()
    categoria = (data.get('categoria') or '').strip()
    descripcion = (data.get('descripcion') or '').strip()
    instrucciones = (data.get('instrucciones') or '').strip()

    if not nombre:
        return jsonify({'error': 'El nombre del test no puede estar vacío.'}), 400

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (code,))
    if not cursor.fetchone():
        return jsonify({'error': f"Test con código '{code}' no encontrado."}), 404

    try:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?
            WHERE code = ?
        """, (nombre, siglas, categoria, descripcion, instrucciones, code))
        db.commit()

        cursor.execute("""
            SELECT code, nombre, siglas, categoria, descripcion, instrucciones,
                   (SELECT COUNT(*) FROM test_asignaciones ta WHERE ta.test_code = tests_definiciones.code) as total_asignaciones
            FROM tests_definiciones
            WHERE code = ?
        """, (code,))
        updated_row = dict(cursor.fetchone())

        return jsonify({
            'success': f"Test '{code}' actualizado con éxito.",
            'test': updated_row
        })
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al actualizar el test: {str(e)}'}), 500


# ==============================================================================
# SISTEMA DE ANUNCIOS / POPUPS / BANNERS IN-APP (SUPERADMIN)
# ==============================================================================
def ensure_announcements_tables(db):
    cursor = db.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS superadmin_anuncios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            icono TEXT DEFAULT '📢',
            tipo TEXT DEFAULT 'modal',
            show_psychologist INTEGER DEFAULT 1,
            show_patient INTEGER DEFAULT 1,
            show_fast_booking INTEGER DEFAULT 0,
            btn_a_text TEXT DEFAULT '',
            btn_a_url TEXT DEFAULT '',
            btn_a_dismiss INTEGER DEFAULT 0,
            btn_b_text TEXT DEFAULT 'Entendido',
            btn_b_url TEXT DEFAULT '',
            btn_b_dismiss INTEGER DEFAULT 1,
            activo INTEGER DEFAULT 1,
            fecha_fin TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS superadmin_anuncios_respuestas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            anuncio_id INTEGER NOT NULL,
            user_key TEXT NOT NULL,
            user_type TEXT DEFAULT '',
            action TEXT NOT NULL,
            dismissed INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(anuncio_id, user_key)
        )
    """)
    db.commit()


def _resolve_announcement_user_key(context, device_id=''):
    if context == 'psychologist' and session.get('user_id'):
        return f"psic_{session.get('user_id')}"
    if context == 'patient' and session.get('patient_id'):
        return f"pat_{session.get('patient_id')}"
    if session.get('patient_id'):
        return f"pat_{session.get('patient_id')}"
    if session.get('user_id'):
        return f"psic_{session.get('user_id')}"
    clean_dev = (device_id or '').strip()[:80]
    if clean_dev:
        return f"anon_{clean_dev}"
    return None


@admin_bp.route('/api/superadmin/announcements', methods=['GET'])
@login_required
def superadmin_list_announcements():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()
    cursor.execute("""
        SELECT a.*,
            (SELECT COUNT(*) FROM superadmin_anuncios_respuestas r WHERE r.anuncio_id = a.id AND r.action = 'btn_a') AS count_btn_a,
            (SELECT COUNT(*) FROM superadmin_anuncios_respuestas r WHERE r.anuncio_id = a.id AND r.action = 'btn_b') AS count_btn_b,
            (SELECT COUNT(*) FROM superadmin_anuncios_respuestas r WHERE r.anuncio_id = a.id AND r.dismissed = 1) AS count_dismissed,
            (SELECT COUNT(*) FROM superadmin_anuncios_respuestas r WHERE r.anuncio_id = a.id) AS total_responses
        FROM superadmin_anuncios a
        ORDER BY a.id DESC
    """)
    items = [dict(row) for row in cursor.fetchall()]
    return jsonify({'success': True, 'announcements': items})


@admin_bp.route('/api/superadmin/announcements', methods=['POST'])
@login_required
def superadmin_create_announcement():
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    data = request.json or {}
    titulo = (data.get('titulo') or '').strip()
    descripcion = (data.get('descripcion') or '').strip()
    if not titulo or not descripcion:
        return jsonify({'error': 'El título y la descripción son obligatorios.'}), 400

    icono = (data.get('icono') or '📢').strip()[:16]
    tipo = 'banner' if data.get('tipo') == 'banner' else 'modal'
    show_psychologist = 1 if data.get('show_psychologist') else 0
    show_patient = 1 if data.get('show_patient') else 0
    show_fast_booking = 1 if data.get('show_fast_booking') else 0
    btn_a_text = (data.get('btn_a_text') or '').strip()[:80]
    btn_a_url = (data.get('btn_a_url') or '').strip()[:500]
    btn_a_dismiss = 1 if data.get('btn_a_dismiss') else 0
    btn_b_text = (data.get('btn_b_text') or '').strip()[:80]
    btn_b_url = (data.get('btn_b_url') or '').strip()[:500]
    btn_b_dismiss = 1 if data.get('btn_b_dismiss', True) else 0
    activo = 1 if data.get('activo', True) else 0
    fecha_fin = (data.get('fecha_fin') or '').strip()[:10]

    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()
    cursor.execute("""
        INSERT INTO superadmin_anuncios (
            titulo, descripcion, icono, tipo,
            show_psychologist, show_patient, show_fast_booking,
            btn_a_text, btn_a_url, btn_a_dismiss,
            btn_b_text, btn_b_url, btn_b_dismiss,
            activo, fecha_fin
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        titulo, descripcion, icono, tipo,
        show_psychologist, show_patient, show_fast_booking,
        btn_a_text, btn_a_url, btn_a_dismiss,
        btn_b_text, btn_b_url, btn_b_dismiss,
        activo, fecha_fin
    ))
    new_id = cursor.lastrowid
    db.commit()
    return jsonify({'success': True, 'id': new_id, 'message': 'Anuncio creado con éxito.'})


@admin_bp.route('/api/superadmin/announcements/<int:ann_id>', methods=['PUT'])
@login_required
def superadmin_update_announcement(ann_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    data = request.json or {}
    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()
    cursor.execute("SELECT * FROM superadmin_anuncios WHERE id = ?", (ann_id,))
    existing = cursor.fetchone()
    if not existing:
        return jsonify({'error': 'Anuncio no encontrado.'}), 404
    ex = dict(existing)

    # Soporte para toggle rápido solo de activo
    if list(data.keys()) == ['activo']:
        activo = 1 if data.get('activo') else 0
        cursor.execute("UPDATE superadmin_anuncios SET activo = ? WHERE id = ?", (activo, ann_id))
        db.commit()
        return jsonify({'success': True, 'activo': activo})

    titulo = (data.get('titulo') if 'titulo' in data else ex['titulo'] or '').strip()
    descripcion = (data.get('descripcion') if 'descripcion' in data else ex['descripcion'] or '').strip()
    if not titulo or not descripcion:
        return jsonify({'error': 'El título y la descripción son obligatorios.'}), 400

    icono = (data.get('icono') if 'icono' in data else ex['icono'] or '📢').strip()[:16]
    tipo = 'banner' if (data.get('tipo', ex['tipo']) == 'banner') else 'modal'
    show_psychologist = 1 if data.get('show_psychologist', ex['show_psychologist']) else 0
    show_patient = 1 if data.get('show_patient', ex['show_patient']) else 0
    show_fast_booking = 1 if data.get('show_fast_booking', ex['show_fast_booking']) else 0
    btn_a_text = (data.get('btn_a_text', ex['btn_a_text']) or '').strip()[:80]
    btn_a_url = (data.get('btn_a_url', ex['btn_a_url']) or '').strip()[:500]
    btn_a_dismiss = 1 if data.get('btn_a_dismiss', ex['btn_a_dismiss']) else 0
    btn_b_text = (data.get('btn_b_text', ex['btn_b_text']) or '').strip()[:80]
    btn_b_url = (data.get('btn_b_url', ex['btn_b_url']) or '').strip()[:500]
    btn_b_dismiss = 1 if data.get('btn_b_dismiss', ex['btn_b_dismiss']) else 0
    activo = 1 if data.get('activo', ex['activo']) else 0
    fecha_fin = (data.get('fecha_fin', ex['fecha_fin']) or '').strip()[:10]

    cursor.execute("""
        UPDATE superadmin_anuncios
        SET titulo=?, descripcion=?, icono=?, tipo=?,
            show_psychologist=?, show_patient=?, show_fast_booking=?,
            btn_a_text=?, btn_a_url=?, btn_a_dismiss=?,
            btn_b_text=?, btn_b_url=?, btn_b_dismiss=?,
            activo=?, fecha_fin=?
        WHERE id=?
    """, (
        titulo, descripcion, icono, tipo,
        show_psychologist, show_patient, show_fast_booking,
        btn_a_text, btn_a_url, btn_a_dismiss,
        btn_b_text, btn_b_url, btn_b_dismiss,
        activo, fecha_fin, ann_id
    ))
    db.commit()
    return jsonify({'success': True, 'message': 'Anuncio actualizado con éxito.'})


@admin_bp.route('/api/superadmin/announcements/<int:ann_id>', methods=['DELETE'])
@login_required
def superadmin_delete_announcement(ann_id):
    if not check_is_superadmin():
        return jsonify({'error': 'Acceso denegado.'}), 403
    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()
    cursor.execute("DELETE FROM superadmin_anuncios_respuestas WHERE anuncio_id = ?", (ann_id,))
    cursor.execute("DELETE FROM superadmin_anuncios WHERE id = ?", (ann_id,))
    db.commit()
    return jsonify({'success': True, 'message': 'Anuncio eliminado.'})


@admin_bp.route('/api/announcements/active', methods=['GET'])
def get_active_announcements():
    context = (request.args.get('context') or '').strip().lower()
    if context not in ('psychologist', 'patient', 'fast_booking'):
        return jsonify({'announcements': []})

    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()

    # Excluir automáticamente a demo_google para cumplir políticas de revisión de Google Play
    if session.get('user_id'):
        cursor.execute("SELECT LOWER(username) FROM usuarios WHERE id = ?", (session.get('user_id'),))
        u_row = cursor.fetchone()
        if u_row and u_row[0] == 'demo_google':
            return jsonify({'announcements': []})

    col_map = {
        'psychologist': 'show_psychologist',
        'patient': 'show_patient',
        'fast_booking': 'show_fast_booking'
    }
    col = col_map[context]
    today_str = datetime.date.today().strftime('%Y-%m-%d')
    device_id = request.args.get('device_id', '')
    user_key = _resolve_announcement_user_key(context, device_id)

    if user_key:
        cursor.execute(f"""
            SELECT a.*
            FROM superadmin_anuncios a
            WHERE a.activo = 1
              AND a.{col} = 1
              AND (a.fecha_fin IS NULL OR a.fecha_fin = '' OR a.fecha_fin >= ?)
              AND NOT EXISTS (
                  SELECT 1 FROM superadmin_anuncios_respuestas r
                  WHERE r.anuncio_id = a.id AND r.user_key = ? AND r.dismissed = 1
              )
            ORDER BY a.id DESC
        """, (today_str, user_key))
    else:
        cursor.execute(f"""
            SELECT a.*
            FROM superadmin_anuncios a
            WHERE a.activo = 1
              AND a.{col} = 1
              AND (a.fecha_fin IS NULL OR a.fecha_fin = '' OR a.fecha_fin >= ?)
            ORDER BY a.id DESC
        """, (today_str,))

    items = [dict(row) for row in cursor.fetchall()]
    return jsonify({'announcements': items})


@admin_bp.route('/api/announcements/<int:ann_id>/respond', methods=['POST'])
def respond_announcement(ann_id):
    data = request.json or {}
    context = (data.get('context') or '').strip().lower()
    action = (data.get('action') or 'close').strip().lower()
    if action not in ('btn_a', 'btn_b', 'close'):
        action = 'close'
    device_id = data.get('device_id', '')

    db = get_db()
    ensure_announcements_tables(db)
    cursor = db.cursor()
    cursor.execute("SELECT btn_a_dismiss, btn_b_dismiss FROM superadmin_anuncios WHERE id = ?", (ann_id,))
    ann = cursor.fetchone()
    if not ann:
        return jsonify({'error': 'Anuncio no encontrado.'}), 404

    dismissed = 0
    if action == 'btn_a':
        dismissed = 1 if ann['btn_a_dismiss'] == 1 else 0
    elif action == 'btn_b':
        dismissed = 1 if ann['btn_b_dismiss'] == 1 else 0
    elif 'dismiss' in data:
        dismissed = 1 if data.get('dismiss') else 0

    user_key = _resolve_announcement_user_key(context, device_id)
    if user_key:
        cursor.execute("""
            INSERT INTO superadmin_anuncios_respuestas (anuncio_id, user_key, user_type, action, dismissed, created_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(anuncio_id, user_key) DO UPDATE SET
                action = excluded.action,
                dismissed = CASE WHEN superadmin_anuncios_respuestas.dismissed = 1 THEN 1 ELSE excluded.dismissed END,
                created_at = CURRENT_TIMESTAMP
        """, (ann_id, user_key, context, action, dismissed))
        db.commit()

    return jsonify({'success': True, 'dismissed': dismissed})





# =========================================================================
# ASISTENTE DE CONFIGURACIÓN INICIAL (ONBOARDING WIZARD - 9 PASOS)
# =========================================================================

@admin_bp.route('/api/admin/onboarding/status', methods=['GET'])
@login_required
def admin_onboarding_status():
    """Retorna si el psicólogo debe ver el Asistente de Configuración Inicial y el estado real de cada módulo."""
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    cursor.execute("""
        SELECT id, username, nombres, apellidos, primer_inicio, activo, slug,
               nomenclatura, descripcion_biografia, foto_titulo, pais_ubicacion,
               disponibilidad_horarios, configuracion_horarios_visual,
               metodos_pago, terminos_condiciones
        FROM usuarios WHERE id = ?
    """, (user_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'should_show': False}), 404
    u = dict(row)
    uname = (u.get('username') or '').strip().lower()
    should_show = (int(u.get('primer_inicio') or 0) == 1) and (int(u.get('activo') or 1) == 1) and uname not in ('admin', 'demo_google')

    slug = generate_default_slug_for_user(u)
    clean_slug = slug.replace('psic.', '') if slug.startswith('psic.') else slug
    host = request.host_url.rstrip('/')
    public_profile_url = f"{host}/psic.{clean_slug}"
    fast_booking_url = f"{host}/agendar/{clean_slug}"
    try:
        from routes_preentrevista import slugify_psych_name
        pe_slug = slugify_psych_name(slug or f"{u.get('nombres') or ''} {u.get('apellidos') or ''}")
    except Exception:
        pe_slug = clean_slug
    preentrevista_url = f"{host}/pre-entrevista/{pe_slug}"

    # Evaluar qué módulos ya tienen configuración real
    has_perfil = bool((u.get('descripcion_biografia') or '').strip() or (u.get('foto_titulo') or '').strip())
    has_horarios = False
    if u.get('configuracion_horarios_visual'):
        try:
            cfg_h = json.loads(u['configuracion_horarios_visual'])
            if isinstance(cfg_h, dict) and isinstance(cfg_h.get('perfiles'), list) and len(cfg_h['perfiles']) > 0:
                has_horarios = True
        except Exception:
            pass
    if not has_horarios and u.get('disponibilidad_horarios') and len(str(u['disponibilidad_horarios'])) > 5:
        has_horarios = True

    tarifas_cnt = 0
    try:
        cursor.execute("SELECT COUNT(*) FROM tarifas_pais WHERE psicologo_id = ?", (user_id,))
        tarifas_cnt = cursor.fetchone()[0]
    except Exception:
        pass

    pac_cnt = 0
    try:
        cursor.execute("SELECT COUNT(*) FROM pacientes WHERE psicologo_id = ? AND (fecha_baja IS NULL OR fecha_baja = '')", (user_id,))
        pac_cnt = cursor.fetchone()[0]
    except Exception:
        pass

    has_google = False
    try:
        tok_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"token_{user_id}.json")
        has_google = os.path.exists(tok_path)
    except Exception:
        pass

    return jsonify({
        'should_show': should_show,
        'primer_inicio': int(u.get('primer_inicio') or 0),
        'nombre': f"{u.get('nombres') or ''} {u.get('apellidos') or ''}".strip() or u.get('username') or 'Profesional',
        'slug': clean_slug,
        'public_profile_url': public_profile_url,
        'fast_booking_url': fast_booking_url,
        'preentrevista_url': preentrevista_url,
        'checks': {
            'perfil': has_perfil,
            'horarios': has_horarios,
            'tarifas': tarifas_cnt > 0,
            'metodos_pago': bool((u.get('metodos_pago') or '').strip()),
            'terminos': bool((u.get('terminos_condiciones') or '').strip()),
            'google': has_google,
            'pacientes': pac_cnt > 0
        }
    })


@admin_bp.route('/api/admin/onboarding/save-rules', methods=['POST'])
@login_required
def admin_onboarding_save_rules():
    """Guarda de forma segura las reglas de horarios (duración, receso, antelación, recordatorios) sin alterar perfiles."""
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    data = request.json or {}

    cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (user_id,))
    row = cursor.fetchone()
    cfg = {}
    if row and row['configuracion_horarios_visual']:
        try:
            cfg = json.loads(row['configuracion_horarios_visual'])
            if not isinstance(cfg, dict):
                cfg = {}
        except Exception:
            cfg = {}

    for key, default_val in [
        ('duracion', 50),
        ('receso', 10),
        ('antelacion', 24),
        ('alerta_confirmacion', 24),
        ('alerta_recordatorio', 2),
        ('limite_cancelacion', 24),
    ]:
        if key in data and data[key] not in (None, ''):
            try:
                cfg[key] = int(data[key])
            except (TypeError, ValueError):
                cfg[key] = default_val

    if 'alerta_confirmacion' in cfg:
        cfg['alerta_confirmacion_tipo'] = 'horas'
        cfg['alerta_confirmacion_valor'] = cfg['alerta_confirmacion']
    if 'alerta_recordatorio' in cfg:
        cfg['alerta_recordatorio_tipo'] = 'horas'
        cfg['alerta_recordatorio_valor'] = cfg['alerta_recordatorio']
    if 'limite_cancelacion' in cfg:
        cfg['limite_auto_cancelacion_tipo'] = 'horas'
        cfg['limite_auto_cancelacion_valor'] = cfg['limite_cancelacion']

    cursor.execute(
        "UPDATE usuarios SET configuracion_horarios_visual = ? WHERE id = ?",
        (json.dumps(cfg, ensure_ascii=False), user_id)
    )
    db.commit()
    return jsonify({'success': 'Reglas de horarios guardadas con éxito.'})


@admin_bp.route('/api/admin/onboarding/complete', methods=['POST'])
@login_required
def admin_onboarding_complete():
    """Marca primer_inicio = 0 para indicar que el psicólogo completó su configuración inicial."""
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    cursor.execute("UPDATE usuarios SET primer_inicio = 0 WHERE id = ?", (user_id,))
    db.commit()
    return jsonify({'success': True})
