# -*- coding: utf-8 -*-
"""
Módulo de Notificaciones y Comunicaciones Push (routes_notificaciones.py)
Encapsula las notificaciones en la plataforma para psicólogos y consultantes,
suscripciones WebPush VAPID y marcado de notificaciones leídas.
"""

import os
import re
import json
import hashlib
from datetime import datetime, timedelta
import sqlite3
from functools import wraps
from flask import Blueprint, request, jsonify, session, g

notificaciones_bp = Blueprint('notificaciones', __name__)

import threading

def get_raw_db():
    """Obtiene una conexión directa a SQLite sin depender del contexto de Flask."""
    import sys
    if getattr(sys, 'frozen', False):
        base_dir = os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    db_path = os.path.join(base_dir, 'clinica.db')
    db = sqlite3.connect(db_path, timeout=30.0)
    db.row_factory = sqlite3.Row
    return db

def get_db():
    """Obtiene la conexión a la base de datos desde el contexto global g de Flask."""
    try:
        db = getattr(g, '_database', None)
        if db is None:
            db = g._database = get_raw_db()
            try:
                db.execute("ALTER TABLE pacientes ADD COLUMN estado TEXT DEFAULT 'Activo'")
                db.commit()
            except:
                pass
        return db
    except RuntimeError:
        return get_raw_db()

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Por favor inicia sesión.'}), 401
        return f(*args, **kwargs)
    return decorated_function

def get_psicologo_id_filter():
    role = session.get('role')
    user_id = session.get('user_id')
    username = session.get('username', '')
    if (role in ['admin', 'superadmin']) and (username.lower() != 'pamoraro' and user_id != 1):
        return -1
    return user_id if user_id else 1

def get_public_base_url():
    """Retorna siempre la URL pública oficial HTTPS para enlaces enviados por WhatsApp."""
    try:
        from flask import has_request_context
        if has_request_context() and request and request.host_url:
            h = request.host_url.rstrip('/')
            if 'localhost' not in h and '127.0.0.1' not in h and '0.0.0.0' not in h:
                if h.startswith('http://'):
                    h = 'https://' + h[7:]
                return h
    except Exception:
        pass
    return os.environ.get('APP_URL', 'https://www.espacioterapeutico.net').rstrip('/')

# --- RUTAS DE API DE NOTIFICACIONES Y WEBPUSH ---

@notificaciones_bp.route('/api/push/public-key', methods=['GET'])
def get_push_public_key():
    try:
        db = get_db()
        cursor = db.cursor()
        from app import get_vapid_keys
        vapid_keys = get_vapid_keys(cursor)
        return jsonify({'public_key': vapid_keys.get('vapid_public_key', '')})
    except Exception as e:
        print(f"Error fetching public key: {e}")
        return jsonify({'public_key': ''})

@notificaciones_bp.route('/api/push/subscribe', methods=['POST'])
def subscribe_push():
    data = request.json or {}
    endpoint = data.get('endpoint')
    keys = data.get('keys') or {}
    p256dh = keys.get('p256dh')
    auth = keys.get('auth')

    if not endpoint or not p256dh or not auth:
        return jsonify({'error': 'Suscripción inválida.'}), 400

    user_id = session.get('user_id')
    patient_id = session.get('patient_id')

    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM web_push_subscriptions WHERE endpoint = ?", (endpoint,))
    cursor.execute("""
        INSERT INTO web_push_subscriptions (user_id, patient_id, endpoint, p256dh, auth)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, patient_id, endpoint, p256dh, auth))
    db.commit()
    return jsonify({'success': 'Suscrito exitosamente a notificaciones Push en segundo plano.'})

@notificaciones_bp.route('/api/admin/notifications', methods=['GET'])
@login_required
def get_admin_notifications():
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter()
    try:
        if psic_id is not None:
            cursor.execute("""
                SELECT id, tipo, titulo, mensaje, fecha, leida, link
                FROM notificaciones
                WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%'
                  AND (user_id = ? OR (user_id IS NULL AND ? = 1)) AND leida = 0
                ORDER BY fecha DESC, id DESC LIMIT 25
            """, (psic_id, psic_id))
            rows = cursor.fetchall()
            
            cursor.execute("""
                SELECT COUNT(id) FROM notificaciones 
                WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%'
                  AND (user_id = ? OR (user_id IS NULL AND ? = 1)) AND leida = 0
            """, (psic_id, psic_id))
            unread_count = cursor.fetchone()[0] or 0
        else:
            cursor.execute("""
                SELECT id, tipo, titulo, mensaje, fecha, leida, link
                FROM notificaciones
                WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%' AND leida = 0
                ORDER BY fecha DESC, id DESC LIMIT 25
            """)
            rows = cursor.fetchall()
            cursor.execute("SELECT COUNT(id) FROM notificaciones WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%' AND leida = 0")
            unread_count = cursor.fetchone()[0] or 0
        
        list_notif = [{
            'id': r['id'],
            'tipo': r['tipo'],
            'titulo': r['titulo'],
            'mensaje': r['mensaje'],
            'fecha': r['fecha'],
            'leida': bool(r['leida']),
            'link': r['link']
        } for r in rows]
        
        return jsonify({
            'notifications': list_notif,
            'unread_count': unread_count
        })
    except Exception as e:
        return jsonify({'error': f'Error al obtener notificaciones: {str(e)}'}), 500

@notificaciones_bp.route('/api/admin/notifications/mark-read', methods=['POST'])
@login_required
def admin_notifications_mark_read():
    data = request.json or {}
    notification_id = data.get('notification_id')
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter()
    try:
        if notification_id:
            cursor.execute("UPDATE notificaciones SET leida = 1 WHERE id = ?", (notification_id,))
        else:
            if psic_id is not None:
                cursor.execute("""
                    UPDATE notificaciones SET leida = 1 
                    WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%' 
                      AND (user_id = ? OR (user_id IS NULL AND ? = 1))
                """, (psic_id, psic_id))
            else:
                cursor.execute("UPDATE notificaciones SET leida = 1 WHERE tipo NOT IN ('herramienta_paciente', 'recordatorio_cita_paciente') AND titulo NOT LIKE '%Tu Psicólogo%' AND mensaje NOT LIKE '%Tu psicólogo%'")
        db.commit()
        return jsonify({'success': 'Notificación marcada como leída.'})
    except Exception as e:
        return jsonify({'error': f'Error al marcar notificaciones: {str(e)}'}), 500

def format_whatsapp_message(template, patient_dict, cita_dict, psicologo_data):
    """
    Formatea un template de mensaje de WhatsApp reemplazando placeholders con datos reales.
    Placeholders soportados: {nombre}, {nombre_completo}, {fecha}, {hora}, {modalidad}, {psicologo}, {terapeuta}, {tareas}, {link_agendar}, {link_confirmacion}
    """
    if not template:
        template = "Hola {nombre}, te recordamos que tu cita está agendada para el {fecha} a las {hora} en modalidad {modalidad}. ¡Nos vemos pronto!"

    first_name = ''
    full_name = ''
    if patient_dict:
        nombres = patient_dict.get('nombres', '') or ''
        apellidos = patient_dict.get('apellidos', '') or ''
        first_name = nombres.strip().split()[0] if nombres.strip() else ''
        full_name = f"{nombres} {apellidos}".strip()
    if not full_name:
        full_name = cita_dict.get('nombre', 'Consultante') if cita_dict else 'Consultante'
    if not first_name:
        first_name = full_name.split()[0] if full_name else 'Consultante'

    fecha = cita_dict.get('fecha', '') if cita_dict else ''
    hora = cita_dict.get('hora', '') if cita_dict else ''
    modalidad = cita_dict.get('modalidad', 'Presencial') if cita_dict else 'Presencial'

    # Formato amigable de fecha y hora
    fecha_amigable = fecha
    try:
        from datetime import datetime
        if fecha and '-' in fecha and len(fecha) == 10:
            date_obj = datetime.strptime(fecha, "%Y-%m-%d")
            fecha_amigable = date_obj.strftime("%d/%m/%Y")
    except Exception:
        fecha_amigable = fecha

    hora_amigable = hora
    try:
        if hora and ':' in hora:
            parts = hora.split(':')
            h, m = int(parts[0]), int(parts[1][:2])
            ampm = "PM" if h >= 12 else "AM"
            h_12 = h - 12 if h > 12 else (12 if h == 0 else h)
            hora_amigable = f"{str(h_12).zfill(2)}:{str(m).zfill(2)} {ampm}"
    except Exception:
        hora_amigable = hora

    psic_name = ''
    slug = ''
    if psicologo_data:
        p_nombres = psicologo_data.get('nombres', '') or ''
        p_apellidos = psicologo_data.get('apellidos', '') or ''
        psic_name = f"{p_nombres} {p_apellidos}".strip()
        slug = (psicologo_data.get('slug') or '').strip()
        if not slug:
            username = (psicologo_data.get('username') or '').strip()
            slug = f"psic.{username.lower()}" if username else "psic.paulomora"
        elif not slug.startswith('psic.'):
            slug = f"psic.{slug}"
    if not slug:
        slug = "psic.paulomora"
    link_agendar = f"https://www.espacioterapeutico.net/agendar/{slug}"

    tareas = ''
    if cita_dict:
        tareas = (cita_dict.get('tareas') or cita_dict.get('tareas_asignadas') or '').strip()
    if not tareas:
        tareas = 'Continuar reflexionando sobre lo abordado en sesión.'

    msg = template
    msg = msg.replace('{nombre}', first_name)
    msg = msg.replace('{nombre_completo}', full_name)
    msg = msg.replace('{fecha}', fecha_amigable)
    msg = msg.replace('{hora}', hora_amigable)
    msg = msg.replace('{modalidad}', modalidad)
    msg = msg.replace('{psicologo}', psic_name)
    msg = msg.replace('{terapeuta}', psic_name)
    msg = msg.replace('{tareas}', tareas)
    msg = msg.replace('{tareas_asignadas}', tareas)
    msg = msg.replace('{compromisos}', tareas)
    msg = msg.replace('{link_agendar}', link_agendar)
    msg = msg.replace('{link_reagendar}', link_agendar)
    msg = msg.replace('{slug_link}', link_agendar)

    if cita_dict and 'link_confirmacion' in cita_dict:
        msg = msg.replace('{link_confirmacion}', cita_dict['link_confirmacion'])

    return msg

WHATSAPP_SERVICE_URL = os.environ.get('WHATSAPP_SERVICE_URL', 'https://espacio-terapeutico-whatsapp.onrender.com')

_wa_keepalive_started = False

def _start_wa_keepalive_thread():
    global _wa_keepalive_started
    if _wa_keepalive_started:
        return
    _wa_keepalive_started = True
    
    import threading

    def _keepalive_loop():
        import time, requests
        while True:
            try:
                url = f"{WHATSAPP_SERVICE_URL.rstrip('/')}/status"
                requests.get(url, params={'user_id': '1'}, timeout=15)
            except Exception:
                pass
            time.sleep(240) # Ping cada 4 minutos para evitar que Render hiberne

    t = threading.Thread(target=_keepalive_loop, daemon=True)
    t.start()

try:
    _start_wa_keepalive_thread()
except Exception:
    pass

class MockDeduplicatedResponse:
    """Respuesta simulada cuando un mensaje duplicado es bloqueado por el candado."""
    def __init__(self, message="Mensaje idéntico bloqueado por candado de deduplicación"):
        self.status_code = 200
        self.ok = True
        self.is_deduplicated = True
        self.text = json.dumps({'status': 'duplicate_blocked', 'message': message, 'success': False, 'deduplicated': True})
    def json(self):
        return {'status': 'duplicate_blocked', 'message': 'Mensaje idéntico bloqueado por candado de deduplicación', 'success': True}

def ensure_wa_dedup_table(db=None):
    close_at_end = False
    if db is None:
        db = get_raw_db()
        close_at_end = True
    try:
        db.execute("""
            CREATE TABLE IF NOT EXISTS whatsapp_dedup_locks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lock_key TEXT UNIQUE NOT NULL,
                phone TEXT NOT NULL,
                resumen TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_wa_dedup_expires ON whatsapp_dedup_locks(expires_at)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_wa_dedup_phone ON whatsapp_dedup_locks(phone)")
        db.commit()
    except Exception as e:
        print("[WA-DEDUPLICATOR] Aviso asegurando tabla whatsapp_dedup_locks:", e)
    finally:
        if close_at_end:
            try: db.close()
            except: pass

def check_and_acquire_wa_lock(endpoint, json_data, bypass_dedup=False):
    """
    🔒 CANDADO UNIVERSAL EN EL EMISOR:
    Evalúa si el mensaje saliente es candidato a deduplicación.
    Si otro worker o hilo ya lo envió o lo está enviando en los últimos 10 minutos,
    retorna (False, lock_key) bloqueando el envío redundante.
    Si es nuevo, adquiere el candado atómico en SQLite y retorna (True, lock_key).
    """
    if bypass_dedup:
        return True, None

    clean_endpoint = (endpoint or '').lstrip('/').lower()
    if clean_endpoint not in ('send', 'send-file', 'send-audio', 'send-image'):
        return True, None

    if not isinstance(json_data, dict):
        return True, None

    raw_phone = json_data.get('phone') or ''
    phone = re.sub(r'[^0-9]', '', str(raw_phone))
    if not phone:
        return True, None

    text = str(json_data.get('text') or json_data.get('caption') or '').strip()
    if not text:
        return True, None

    # Quitar URLs dinámicas (tokens únicos) y espacios superfluos para normalizar el hash
    clean_text = re.sub(r'https?://\S+', '', text).strip()
    clean_text = re.sub(r'\s+', ' ', clean_text).lower()

    if not clean_text:
        return True, None

    lock_key = hashlib.sha256(f"{phone}:{clean_text[:140]}".encode('utf-8')).hexdigest()

    ensure_wa_dedup_table()
    db = get_raw_db()
    try:
        from datetime import timezone
        now_utc = datetime.now(timezone.utc)
        now_str = now_utc.strftime("%Y-%m-%d %H:%M:%S")
        expires = (now_utc + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")

        # Purgar bloqueos expirados con la misma referencia temporal
        db.execute("DELETE FROM whatsapp_dedup_locks WHERE expires_at < ?", (now_str,))
        db.commit()

        # Intentar adquirir el candado atómico para los próximos 10 minutos
        resumen = text[:100]

        try:
            db.execute("""
                INSERT INTO whatsapp_dedup_locks (lock_key, phone, resumen, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
            """, (lock_key, phone, resumen, now_str, expires))
            db.commit()
            return True, lock_key
        except sqlite3.IntegrityError:
            # Candado ya existe y no ha expirado: BLOQUEAR SOLICITUD DUPLICADA
            try:
                print(f"[WA-DEDUPLICATOR] [CANDADO ACTIVO] Se bloqueo un mensaje identico duplicado para {phone} (clave={lock_key[:12]}). Texto: {resumen[:60]}...", flush=True)
            except Exception:
                pass
            return False, lock_key
    except Exception as e_lock:
        print("[WA-DEDUPLICATOR] Error al evaluar candado:", e_lock)
        return True, None
    finally:
        try: db.close()
        except: pass

def make_wa_http_request(method, endpoint, json_data=None, timeout=60, user_id=None, bypass_dedup=False):
    import requests
    _start_wa_keepalive_thread()
    url = f"{WHATSAPP_SERVICE_URL.rstrip('/')}/{endpoint.lstrip('/')}"
    
    # 🔒 CANDADO UNIVERSAL DE DEDUPLICACIÓN
    lock_key_acquired = None
    if method.upper() == 'POST':
        acquired, lock_key_acquired = check_and_acquire_wa_lock(endpoint, json_data, bypass_dedup=bypass_dedup)
        if not acquired:
            return MockDeduplicatedResponse("Mensaje idéntico bloqueado por candado de deduplicación")

    if not user_id:
        try:
            user_id = session.get('user_id')
        except RuntimeError:
            user_id = None

    # Aislamiento estricto multi-profesional: nunca usar user_id = 1 por defecto si falta el propietario
    if not user_id:
        class _MockBlockedWaResponse:
            status_code = 400
            text = '{"error":"user_id requerido para aislar sesión de WhatsApp"}'
            ok = False
            def json(self):
                return {'error': 'user_id requerido para aislar sesión de WhatsApp'}
        print(f"[WA-ISOLATION] Bloqueada petición a {endpoint} sin user_id explícito.")
        return _MockBlockedWaResponse()

    headers = {'X-User-ID': str(user_id)}
    params = {'user_id': str(user_id)}
    
    if json_data is not None and isinstance(json_data, dict):
        if 'user_id' not in json_data:
            json_data['user_id'] = user_id
        # Desactivar globalmente la vista previa de enlaces para evitar que los mensajes se queden atascados
        if 'linkPreview' not in json_data:
            json_data['linkPreview'] = False
        if 'options' not in json_data:
            json_data['options'] = {'linkPreview': False}

    def _release_dedup_lock():
        if not lock_key_acquired:
            return
        try:
            _db_rel = get_raw_db()
            _db_rel.execute("DELETE FROM whatsapp_dedup_locks WHERE lock_key = ?", (lock_key_acquired,))
            _db_rel.commit()
            _db_rel.close()
        except Exception:
            pass

    s = requests.Session()
    s.trust_env = False
    if method.upper() == 'GET':
        return s.get(url, params=params, headers=headers, timeout=timeout)
    else:
        try:
            resp = s.post(url, json=json_data, params=params, headers=headers, timeout=timeout)
            # Si Render estaba despertando (502/503/504), reintentar una vez tras breve pausa
            if resp.status_code in (502, 503, 504):
                time.sleep(3)
                resp = s.post(url, json=json_data, params=params, headers=headers, timeout=timeout)
            if resp.status_code != 200:
                _release_dedup_lock()
            return resp
        except Exception:
            _release_dedup_lock()
            raise

@notificaciones_bp.route('/api/whatsapp/sync-session', methods=['GET', 'POST', 'DELETE'])
def handle_whatsapp_session_sync():
    """
    Sincroniza y recupera las credenciales de autenticación de Baileys (JSON) 
    en la base de datos SQLite para mantener la sesión de WhatsApp viva de forma permanente.
    """
    db = get_db()
    cursor = db.cursor()
    
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS whatsapp_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, filename)
            )
        """)
        db.commit()
    except Exception as e_tbl:
        print("Aviso creando tabla whatsapp_sessions:", e_tbl)

    if request.method == 'GET':
        user_id = request.args.get('user_id')
        if not user_id:
            try:
                user_id = session.get('user_id')
            except RuntimeError:
                user_id = 1
        user_id = user_id or 1
        try:
            cursor.execute("SELECT filename, content FROM whatsapp_sessions WHERE user_id = ?", (user_id,))
            rows = cursor.fetchall()
            files_map = {row['filename']: row['content'] for row in rows}
            return jsonify({'success': True, 'user_id': user_id, 'files': files_map})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'POST':
        data = request.json or {}
        user_id = data.get('user_id')
        if not user_id:
            try:
                user_id = session.get('user_id')
            except RuntimeError:
                user_id = 1
        user_id = user_id or 1
        files = data.get('files') or {}
        if not files or not isinstance(files, dict):
            return jsonify({'error': 'No files provided'}), 400
        
        try:
            for filename, content in files.items():
                cursor.execute("""
                    INSERT INTO whatsapp_sessions (user_id, filename, content, updated_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(user_id, filename) DO UPDATE SET
                        content = excluded.content,
                        updated_at = CURRENT_TIMESTAMP
                """, (user_id, filename, content))
            db.commit()
            return jsonify({'success': True, 'user_id': user_id, 'saved_files': len(files)})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'DELETE':
        user_id = request.args.get('user_id')
        if not user_id:
            try:
                user_id = session.get('user_id')
            except RuntimeError:
                user_id = 1
        user_id = user_id or 1
        try:
            cursor.execute("DELETE FROM whatsapp_sessions WHERE user_id = ?", (user_id,))
            db.commit()
            return jsonify({'success': True, 'user_id': user_id, 'message': 'Sesión eliminada de la BD'})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

@notificaciones_bp.route('/api/whatsapp/status', methods=['GET'])
@login_required
def get_whatsapp_status():
    try:
        user_id = session.get('user_id')
        r = make_wa_http_request('GET', '/status', timeout=60, user_id=user_id)
        return jsonify(r.json())
    except Exception as e:
        return jsonify({'status': 'disconnected', 'error': 'Microservicio de WhatsApp no disponible', 'details': str(e)})

@notificaciones_bp.route('/api/whatsapp/qr', methods=['GET'])
@login_required
def get_whatsapp_qr():
    try:
        user_id = session.get('user_id')
        r = make_wa_http_request('GET', '/qr', timeout=60, user_id=user_id)
        return jsonify(r.json())
    except Exception as e:
        return jsonify({'status': 'disconnected', 'qr': None, 'error': str(e)})

@notificaciones_bp.route('/api/whatsapp/force-qr', methods=['POST'])
@login_required
def force_whatsapp_qr():
    try:
        user_id = session.get('user_id')
        r = make_wa_http_request('POST', '/force-qr', timeout=25, user_id=user_id)
        return jsonify(r.json())
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@notificaciones_bp.route('/api/whatsapp/pairing-code', methods=['POST'])
@login_required
def request_whatsapp_pairing_code():
    data = request.json or {}
    phone = (data.get('phone') or '').strip()
    if not phone:
        return jsonify({'error': 'Ingresa tu número de WhatsApp con código de país (sin +).'}), 400
    try:
        user_id = session.get('user_id')
        r = make_wa_http_request('POST', '/pairing-code', json_data={'phone': phone, 'user_id': user_id}, timeout=45, user_id=user_id)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({'error': f'Error al generar código de vinculación: {str(e)}'}), 500

@notificaciones_bp.route('/api/whatsapp/send', methods=['POST'])
@login_required
def send_whatsapp_message():
    data = request.json or {}
    phone = data.get('phone')
    text = data.get('text')
    user_id = session.get('user_id')
    if not phone or not text:
        return jsonify({'error': 'Teléfono y texto son requeridos'}), 400
    try:
        r = make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': text, 'user_id': user_id}, timeout=15, user_id=user_id)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({'error': f'Error al comunicarse con el microservicio WhatsApp: {str(e)}'}), 500

@notificaciones_bp.route('/api/whatsapp/logout', methods=['POST'])
@login_required
def logout_whatsapp():
    try:
        user_id = session.get('user_id')
        r = make_wa_http_request('POST', '/logout', timeout=10, user_id=user_id)
        return jsonify(r.json())
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@notificaciones_bp.route('/api/admin/message-templates', methods=['GET', 'POST'])
@login_required
def admin_message_templates():
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    
    keys = [
        'msg_agendada', 'msg_confirmacion', 'msg_confirmacion_ok', 'msg_cancelacion_ok',
        'msg_cancelacion_sin_aviso', 'msg_cancelacion_no_conf', 'msg_recordatorio', 'msg_reagendamiento', 'msg_cierre',
        'auto_reagendamiento_activo', 'msg_cumpleanos', 'auto_cumpleanos_activo', 'hora_cumpleanos',
        'msg_herramientas', 'msg_pizarra', 'msg_fuera_jornada_aceptada', 'msg_fuera_jornada_declinada',
        'msg_vencimiento_paquete', 'dias_aviso_vencimiento_paquete',
        'msg_rep_agendada', 'msg_rep_confirmacion', 'msg_rep_recordatorio',
        'msg_pareja_agendada', 'msg_pareja_confirmacion', 'msg_pareja_recordatorio'
    ]
    
    if request.method == 'GET':
        templates = {}
        for key in keys:
            # Buscar primero clave específica del psicólogo
            psic_key = f"{key}_{user_id}"
            cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (psic_key,))
            row = cursor.fetchone()
            if not row or not row['valor']:
                cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (key,))
                row = cursor.fetchone()
            val = row['valor'] if row else ""
            if not val and key == 'msg_agendada':
                val = "Hola {nombre}, se ha agendado exitosamente tu sesión para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*. ¡Nos vemos pronto!"
            elif not val and key == 'msg_cancelacion_sin_aviso':
                val = "Hola *{nombre}*, lamentablemente no pudimos contar con tu asistencia ni recibimos aviso previo para la sesión pautada el *{fecha}* a las *{hora}*. De acuerdo con nuestra política de cancelación, esta sesión queda registrada como inasistencia sin aviso. Si deseas agendar una nueva fecha, puedes hacerlo aquí:\n{link_agendar}"
            elif not val and key == 'msg_cancelacion_no_conf':
                val = "Saludos *{nombre}*, espero estés bien. No he recibido tu confirmación de la cita para el *{fecha}* a las *{hora}*, por ende procedemos a cancelarla. En caso de que desees volver a agendar:\n{link_agendar}"
            elif not val and key == 'msg_pizarra':
                val = "Hola *{nombre}* 👋\n\nTe comparto tu pizarra de trabajo interactivo: *{titulo}*.\n\nPuedes abrirla, escribir y reflexionar en ella directamente desde este enlace:\n👉 {link}\n\nLos cambios que realices se guardan automáticamente en tiempo real. ¡Nos vemos en nuestra próxima sesión!"
            elif not val and key == 'msg_fuera_jornada_aceptada':
                val = "Hola {nombre}, he revisado y aceptado tu solicitud de consulta fuera de la jornada para el *{fecha}* a las *{hora}* ({modalidad}). Monto: *{monto} {moneda}*. ¡Nos vemos!"
            elif not val and key == 'msg_fuera_jornada_declinada':
                val = "Hola {nombre}, lamentablemente no me es posible atender tu solicitud de cita fuera de jornada para el *{fecha}* a las *{hora}*. Te invito a agendar en mis horarios regulares disponibles en:\n{link_agendar}"
            elif not val and key == 'msg_vencimiento_paquete':
                val = "Hola *{nombre}* 👋 Te recordamos que aún tienes *{sesiones} sesión(es)* pendientes de tu paquete prepagado, las cuales vencen el *{fecha_vencimiento}* (en {dias_restantes} día(s)).\n\nAgenda pronto tu próxima sesión para aprovecharlas. ¡Te esperamos! — {psicologo}"
            elif not val and key == 'dias_aviso_vencimiento_paquete':
                val = "7"
            elif not val and key == 'msg_rep_agendada':
                val = "Hola *{representante}* 👋 Se ha agendado la consulta de *{paciente}* para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*. ¡Nos vemos pronto!"
            elif not val and key == 'msg_rep_confirmacion':
                val = "Hola *{representante}* 👋 Te recordamos la consulta de *{paciente}* para el *{fecha}* a las *{hora}* ({modalidad}).\n\nPor favor confirma o gestiona la asistencia aquí:\n👉 {link_confirmacion}"
            elif not val and key == 'msg_rep_recordatorio':
                val = "Hola *{representante}* 👋 Recordatorio: hoy es la consulta de *{paciente}* a las *{hora}* ({modalidad}). {link_conexion}"
            elif not val and key == 'msg_pareja_agendada':
                val = "Hola *{nombre}* 👋 Se ha agendado su sesión de *Terapia de Pareja* ({pareja}) para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*. ¡Los esperamos!"
            elif not val and key == 'msg_pareja_confirmacion':
                val = "Hola *{nombre}* 👋 Recordamos su sesión de *Terapia de Pareja* ({pareja}) para el *{fecha}* a las *{hora}* ({modalidad}).\n\nCualquiera de los dos puede confirmar la asistencia aquí:\n👉 {link_confirmacion}"
            elif not val and key == 'msg_pareja_recordatorio':
                val = "Hola *{nombre}* 👋 Recordatorio: hoy tienen su sesión de *Terapia de Pareja* ({pareja}) a las *{hora}* ({modalidad}). {link_conexion}"
            templates[key] = val

        # Flags de poblaciones atendidas para mostrar pestañas condicionales
        atiende_menores = False
        atiende_parejas = False
        try:
            cursor.execute("SELECT poblaciones_json FROM usuarios WHERE id = ?", (user_id,))
            urow = cursor.fetchone()
            pobs = json.loads(urow['poblaciones_json']) if (urow and urow['poblaciones_json']) else []
            if isinstance(pobs, list):
                pobs_low = [str(x).lower() for x in pobs]
                atiende_menores = any(('niñ' in x or 'adolesc' in x or 'infantil' in x or 'menor' in x) for x in pobs_low)
                atiende_parejas = any('pareja' in x for x in pobs_low)
        except Exception:
            pass
        templates['atiende_menores'] = atiende_menores
        templates['atiende_parejas'] = atiende_parejas
        return jsonify(templates)
        
    data = request.json or {}
    try:
        for key in keys:
            if key in data:
                psic_key = f"{key}_{user_id}"
                cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", (psic_key, data[key]))
                cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", (key, data[key]))
            db.commit()
        return jsonify({'success': 'Plantillas de mensajes actualizadas con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al actualizar plantillas: {str(e)}'}), 500

@notificaciones_bp.route('/api/admin/message-templates/render', methods=['GET'])
@login_required
def admin_message_templates_render():
    appt_id = request.args.get('appointment_id')
    template_type = request.args.get('template_type')
    user_id = session.get('user_id')
    
    if not appt_id or not template_type:
        return jsonify({'error': 'appointment_id y template_type son requeridos.'}), 400
        
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""
            SELECT a.id, a.paciente_id, a.fecha, a.hora, a.hora_paciente, a.tipo_consulta,
                   a.token_confirmacion,
                   p.nombres, p.apellidos, p.telefono, p.zona_horaria
            FROM agenda_finanzas a
            JOIN pacientes p ON a.paciente_id = p.id
            WHERE a.id = ?
        """, (appt_id,))
        appt = cursor.fetchone()
        if not appt:
            return jsonify({'error': 'Cita no encontrada.'}), 404
        appt = dict(appt)

        # Garantizar token de confirmación único para la cita
        import secrets
        token_conf = (appt.get('token_confirmacion') or '').strip()
        if not token_conf:
            token_conf = secrets.token_hex(16)
            try:
                cursor.execute("UPDATE agenda_finanzas SET token_confirmacion = ? WHERE id = ?", (token_conf, appt['id']))
                db.commit()
            except Exception:
                pass
        domain_host = get_public_base_url()
        link_confirmacion = f"{domain_host}/cita/confirmar/{token_conf}"
            
        key = f"msg_{template_type}"
        psic_key = f"{key}_{user_id}"
        cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (psic_key,))
        row = cursor.fetchone()
        if not row or not row['valor']:
            cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (key,))
            row = cursor.fetchone()
        template = row['valor'] if row else ""
        
        if not template:
            if template_type == 'confirmacion':
                template = "Hola {nombre}, espero te encuentres muy bien. Te escribo para confirmar nuestra próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\n📍 *Confirma, reprograma o cancela tu cita aquí:*\n{link_confirmacion}\n\n¡Gracias!"
            elif template_type == 'agendada':
                template = "Hola {nombre}, se ha agendado exitosamente tu sesión para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*. ¡Nos vemos pronto!"
            elif template_type == 'cancelacion_no_conf':
                template = "Saludos *{nombre}*, espero estés bien. No he recibido tu confirmación de la cita para el *{fecha}* a las *{hora}*, por ende procedemos a cancelarla. En caso de que desees volver a agendar:\n{link_agendar}"
            elif template_type == 'confirmacion_ok':
                template = "¡Gracias por confirmar tu sesión, *{nombre}*! 🌿\n\n📅 *Fecha:* {fecha}\n⏰ *Hora:* {hora}\n\nRecuerda habilitar tu espacio privado, realizar el pago y llegar a tiempo."
            elif template_type == 'cancelacion_ok':
                template = "Entendido, *{nombre}*. Hemos registrado la cancelación de tu sesión del *{fecha}* a las *{hora}*.\n\nSi deseas reprogramar en otro momento, no dudes en escribirnos o agendar desde tu portal."
        
        nombre = f"{appt['nombres']} {appt['apellidos']}"
        fecha = appt['fecha']

        hora_paciente_val = (appt.get('hora_paciente') or '').strip()
        if not hora_paciente_val and appt.get('zona_horaria') and appt.get('zona_horaria') != 'America/Caracas':
            from routes_agenda import convert_time_vet_to_tz
            hora_paciente_val = convert_time_vet_to_tz(appt['fecha'], appt['hora'], appt['zona_horaria'])

        hora = hora_paciente_val or appt['hora']
        modalidad = appt['tipo_consulta']
        
        try:
            from datetime import datetime
            date_obj = datetime.strptime(fecha, "%Y-%m-%d")
            fecha_amigable = date_obj.strftime("%d/%m/%Y")
        except Exception:
            fecha_amigable = fecha
            
        try:
            h, m = map(int, hora.split(':'))
            ampm = "PM" if h >= 12 else "AM"
            h_12 = h - 12 if h > 12 else (12 if h == 0 else h)
            hora_amigable = f"{str(h_12).zfill(2)}:{str(m).zfill(2)} {ampm}"
        except Exception:
            hora_amigable = hora
            
        link_conexion = "https://meet.google.com/abc-defg-hij"

        # Buscar tareas de evolución si existen
        cursor.execute("""
            SELECT tareas_asignadas FROM sesiones 
            WHERE agenda_id = ? OR (paciente_id = ? AND fecha = ?) 
            ORDER BY id DESC LIMIT 1
        """, (appt_id, appt['paciente_id'], fecha))
        ses_row = cursor.fetchone()
        tareas = (ses_row['tareas_asignadas'] if ses_row and ses_row['tareas_asignadas'] else '').strip()
        if not tareas:
            tareas = "Continuar reflexionando sobre lo abordado en sesión."

        cursor.execute("SELECT nombres, apellidos, username, slug FROM usuarios WHERE id = ?", (user_id,))
        usr = cursor.fetchone()
        psic_name = f"{usr['nombres']} {usr['apellidos']}".strip() if usr else ""
        
        slug = (usr['slug'] or '').strip() if usr and 'slug' in usr.keys() and usr['slug'] else ''
        if not slug and usr:
            uname = (usr['username'] or '').strip()
            slug = f"psic.{uname.lower()}" if uname else "psic.paulomora"
        elif slug and not slug.startswith('psic.'):
            slug = f"psic.{slug}"
        if not slug:
            slug = "psic.paulomora"
        link_agendar = f"https://www.espacioterapeutico.net/agendar/{slug}"
        
        rendered_message = template.replace("{nombre}", nombre)\
                                   .replace("{fecha}", fecha_amigable)\
                                   .replace("{hora}", hora_amigable)\
                                   .replace("{modalidad}", modalidad)\
                                   .replace("{link_conexion}", link_conexion)\
                                   .replace("{tareas}", tareas)\
                                   .replace("{tareas_asignadas}", tareas)\
                                   .replace("{compromisos}", tareas)\
                                   .replace("{link_agendar}", link_agendar)\
                                   .replace("{link_reagendar}", link_agendar)\
                                   .replace("{slug_link}", link_agendar)\
                                   .replace("{link_confirmacion}", link_confirmacion)\
                                   .replace("{enlace_confirmacion}", link_confirmacion)\
                                   .replace("{link_cita}", link_confirmacion)
        if psic_name:
            rendered_message = rendered_message.replace("{psicologo}", psic_name).replace("{terapeuta}", psic_name)
        if template_type == 'confirmacion' and link_confirmacion not in rendered_message:
            rendered_message = rendered_message.rstrip() + f"\n\n📍 *Confirma o gestiona tu cita aquí:*\n{link_confirmacion}"
                                   
        phone_cleaned = "".join([c for c in appt['telefono'] or "" if c.isdigit()])
        if phone_cleaned and not phone_cleaned.startswith("58") and len(phone_cleaned) == 10:
            phone_cleaned = "58" + phone_cleaned
            
        import urllib.parse
        encoded_message = urllib.parse.quote(rendered_message)
        wa_url = f"https://wa.me/{phone_cleaned}?text={encoded_message}"
        
        return jsonify({
            'message': rendered_message,
            'phone': phone_cleaned,
            'wa_url': wa_url
        })
    except Exception as e:
        return jsonify({'error': f'Error al renderizar mensaje: {str(e)}'}), 500

@notificaciones_bp.route('/api/whatsapp/send-reminder/<int:cita_id>', methods=['POST'])
@login_required
def send_manual_whatsapp_reminder(cita_id):
    user_id = session.get('user_id')
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria
        FROM agenda_finanzas af
        JOIN pacientes p ON af.paciente_id = p.id
        WHERE af.id = ? AND (p.psicologo_id = ? OR af.creado_por_user_id = ? OR ? = 1)
    """, (cita_id, user_id, user_id, user_id))
    cita = cursor.fetchone()

    if not cita:
        return jsonify({'error': 'Cita o paciente no encontrado.'}), 404

    phone = cita['pat_telefono']
    if not phone or not phone.strip():
        return jsonify({'error': 'El paciente no tiene un número de teléfono registrado.'}), 400

    cursor.execute("SELECT nombres, apellidos FROM usuarios WHERE id = ?", (user_id,))
    psicologo = cursor.fetchone()

    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_recordatorio'")
    cfg_row = cursor.fetchone()
    template = cfg_row['valor'] if cfg_row and cfg_row['valor'] else None

    from routes_agenda import convert_time_vet_to_tz
    hora_paciente_calc = cita.get('hora_paciente')
    if not hora_paciente_calc or hora_paciente_calc == '00:00':
        hora_paciente_calc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
    hora_final = hora_paciente_calc or cita['hora']

    cita_dict = {
        'nombre': f"{cita['pat_nombres']} {cita['pat_apellidos']}",
        'fecha': cita['fecha'],
        'hora': hora_final,
        'modalidad': cita['tipo_consulta'] or 'Presencial'
    }
    mensaje_texto = format_whatsapp_message(template, cita_dict, cita_dict, psicologo)

    try:
        r = make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': mensaje_texto}, timeout=45, user_id=user_id)
        if r and r.status_code == 200:
            cursor.execute("UPDATE agenda_finanzas SET recordatorio_enviado_wa = 1 WHERE id = ?", (cita_id,))
            db.commit()
            
            try:
                from routes_agenda import _update_google_calendar_status_bg
                _update_google_calendar_status_bg(cita_id, 'esperando')
            except Exception as e:
                print("Error setting orange dot GC:", e)
            return jsonify({'success': f'Recordatorio de WhatsApp enviado con éxito a {phone}.', 'phone': phone})
        else:
            res_data = r.json() if r is not None else {}
            return jsonify({'error': res_data.get('error', 'Error al enviar mensaje por WhatsApp.')}), r.status_code if r is not None else 500
    except Exception as e:
        return jsonify({'error': f'Error conectando con microservicio de WhatsApp: {str(e)}'}), 500
def send_booking_notification_wa(agenda_id, psicologo_id=None):
    """
    Envía notificación de WhatsApp automática e inmediata al agendar una nueva cita.
    Se ejecuta en un hilo de fondo (daemon) para no demorar la respuesta de la API.
    """
    def _worker():
        conn = None
        try:
            conn = get_raw_db()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT a.id, a.paciente_id, a.fecha, a.hora, a.hora_paciente, a.tipo_consulta, a.creado_por_user_id,
                       p.nombres, p.apellidos, p.telefono, p.zona_horaria, p.psicologo_id
                FROM agenda_finanzas a
                JOIN pacientes p ON a.paciente_id = p.id
                WHERE a.id = ?
            """, (agenda_id,))
            row = cursor.fetchone()
            if not row:
                return

            from routes_herramientas import clean_phone_number
            phone = (row['telefono'] or '').strip()
            phone_cleaned = clean_phone_number(phone)
            if not phone_cleaned or len(phone_cleaned) < 8:
                return

            # Determinar psicólogo asociado
            target_psych_id = psicologo_id or row['creado_por_user_id'] or row['psicologo_id'] or 1
            cursor.execute("SELECT nombres, apellidos, username, slug FROM usuarios WHERE id = ?", (target_psych_id,))
            usr = cursor.fetchone()
            usr_data = dict(usr) if usr else None

            # Obtener plantilla msg_agendada (específica de psicólogo o global)
            psic_key = f"msg_agendada_{target_psych_id}"
            cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (psic_key,))
            cfg_row = cursor.fetchone()
            if not cfg_row or not cfg_row['valor']:
                cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_agendada'")
                cfg_row = cursor.fetchone()

            default_tmpl = "Hola {nombre}, se ha agendado exitosamente tu sesión para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*. ¡Nos vemos pronto!"
            template = (cfg_row['valor'] if cfg_row and cfg_row['valor'] else default_tmpl).strip()

            from routes_agenda import convert_time_vet_to_tz
            hora_pac = (row['hora_paciente'] or '').strip()
            if not hora_pac and row['zona_horaria'] and row['zona_horaria'] != 'America/Caracas':
                hora_pac = convert_time_vet_to_tz(row['fecha'], row['hora'], row['zona_horaria'])
            hora_final = hora_pac or row['hora']

            pac_dict = {
                'nombres': row['nombres'],
                'apellidos': row['apellidos']
            }
            cita_dict = {
                'nombre': f"{row['nombres']} {row['apellidos']}".strip(),
                'fecha': row['fecha'],
                'hora': hora_final,
                'modalidad': row['tipo_consulta'] or 'Presencial'
            }

            rendered_msg = format_whatsapp_message(template, pac_dict, cita_dict, usr_data)

            # Enviar mensaje vía microservicio WhatsApp
            res = make_wa_http_request(
                'POST',
                '/send',
                json_data={'phone': phone_cleaned, 'text': rendered_msg, 'user_id': target_psych_id},
                timeout=30,
                user_id=target_psych_id
            )
            print(f"[WA-BOOKING] Mensaje de cita agendada enviado a {phone_cleaned} para cita {agenda_id}. Status: {res.status_code if res else 'None'}", flush=True)
        except Exception as e:
            print(f"[WA-BOOKING] Error enviando mensaje automático de agendamiento para cita {agenda_id}: {e}", flush=True)
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    import threading
    t = threading.Thread(target=_worker, daemon=True)
    t.start()

def auto_send_queued_tool_reminders(db, now_local):
    """
    Procesa y envía exclusivamente los recordatorios de pizarras de trabajo
    programadas en cola_recordatorios_herramientas que hayan alcanzado su hora de envío para el día de hoy.
    """
    from datetime import datetime, timedelta
    cursor = db.cursor()
    today_str = now_local.strftime('%Y-%m-%d')
    domain_host = get_public_base_url()

    # Cancelar registros obsoletos de días anteriores para evitar envíos no deseados de herramientas antiguas
    try:
        cursor.execute("""
            UPDATE cola_recordatorios_herramientas
            SET estado = 'vencido', pausado = 1
            WHERE enviado = 0 AND fecha_programada < ?
        """, (today_str,))
        db.commit()
    except Exception:
        pass

    cursor.execute("""
        SELECT c.*, p.nombres, p.apellidos, p.telefono, p.psicologo_id, p.utc_offset
        FROM cola_recordatorios_herramientas c
        JOIN pacientes p ON c.paciente_id = p.id
        WHERE c.enviado = 0 AND c.pausado = 0 AND c.estado IN ('programado', 'esperando_wa')
          AND c.herramienta_tipo LIKE 'pizarra%'
          AND c.fecha_programada = ?
    """, (today_str,))
    rows = cursor.fetchall()

    enviados = 0
    now_utc = datetime.utcnow()

    for r_raw in rows:
        row = dict(r_raw)
        p_id = row['paciente_id']
        psych_id = row['psicologo_id'] or 1
        phone = row.get('telefono')
        if not phone:
            continue

        offset_min = row.get('utc_offset') if row.get('utc_offset') is not None else 240
        patient_local = now_utc - timedelta(minutes=offset_min)
        pat_today_str = patient_local.strftime("%Y-%m-%d")
        pat_time_str = patient_local.strftime("%H:%M")

        # Verificar si ya es hora según reloj local del consultante
        if row['fecha_programada'] == pat_today_str:
            if pat_time_str < (row.get('hora_programada') or '20:00'):
                continue
        elif row['fecha_programada'] > pat_today_str:
            continue

        # Reclamo atómico para evitar envíos duplicados
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
            UPDATE cola_recordatorios_herramientas
            SET estado = 'enviando', enviado = 1, fecha_envio = ?
            WHERE id = ? AND enviado = 0
        """, (now_str, row['id']))
        db.commit()
        if cursor.rowcount == 0:
            continue

        mod_clave = row['herramienta_tipo']
        first_name = (row['nombres'] or '').strip().split()[0] if row['nombres'] else 'Consultante'
        from routes_herramientas import clean_phone_number
        clean_phone = clean_phone_number(phone)

        recurso_id = row.get('token_id')
        if not recurso_id and '_' in mod_clave:
            try: recurso_id = int(mod_clave.split('_')[1])
            except: pass

        cursor.execute("SELECT titulo, token_compartido FROM paciente_recursos WHERE id = ?", (recurso_id,))
        rec_row = cursor.fetchone()
        if not rec_row:
            # Si el recurso fue eliminado por el terapeuta, cancelar registro
            cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'cancelado', pausado = 1 WHERE id = ?", (row['id'],))
            db.commit()
            continue

        token_pizarra = rec_row['token_compartido']
        direct_link = f"{domain_host}/pizarra/compartida/{token_pizarra}" if token_pizarra else f"{domain_host}/portal/paciente"
        tool_title = rec_row['titulo'] or 'Pizarra de Trabajo'

        # Plantilla personalizada de la pizarra
        cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_pizarra_{psych_id}",))
        tmpl_row = cursor.fetchone()
        if not tmpl_row or not tmpl_row['valor']:
            cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_pizarra'")
            tmpl_row = cursor.fetchone()

        default_tmpl = (
            "Hola *{nombre}* 👋\n\n"
            "Te comparto tu pizarra de trabajo interactivo: *{titulo}*.\n\n"
            "Puedes abrirla, escribir y reflexionar en ella directamente desde este enlace:\n"
            "👉 {link}\n\n"
            "Los cambios que realices se guardan automáticamente en tiempo real. ¡Nos vemos en nuestra próxima sesión!"
        )
        raw_tmpl = (tmpl_row['valor'] if tmpl_row and tmpl_row['valor'] else default_tmpl)
        msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{titulo}', tool_title).replace('{link}', direct_link)

        # Si el paciente tiene la app instalada, notificar por Push y omitir WhatsApp
        has_app = False
        try:
            from app import patient_has_active_app
            has_app = patient_has_active_app(p_id, db)
        except Exception as _app_err:
            pass

        if has_app:
            try:
                from app import send_webpush_notification, notify_patient_firebase
                notify_patient_firebase(
                    p_id,
                    f"ðŸŽ¨ {tool_title}",
                    f"Hola {first_name}, recuerda que tienes disponible tu pizarra interactiva.",
                    link=direct_link,
                    icon="ðŸŽ¨"
                )
                send_webpush_notification(
                    patient_id=p_id,
                    title=f"ðŸŽ¨ {tool_title}",
                    body=f"Hola {first_name}, tienes disponible tu pizarra interactiva.",
                    url=direct_link
                )
            except Exception as _ep:
                print(f"[CRON-WA] Error enviando push cola pizarra id={row['id']}:", _ep)

            cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'enviado_app', enviado = 1, fecha_envio = ? WHERE id = ?", (now_str, row['id']))
            db.commit()
            enviados += 1
            continue

        try:
            res_wa = make_wa_http_request(
                'POST',
                '/send',
                json_data={'phone': clean_phone, 'text': msg_wa, 'user_id': psych_id, 'linkPreview': False},
                timeout=15,
                user_id=psych_id
            )
            if res_wa and res_wa.status_code == 200:
                cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'enviado', enviado = 1, fecha_envio = ? WHERE id = ?", (now_str, row['id']))
                db.commit()
                enviados += 1
            else:
                cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'error_envio', enviado = 0 WHERE id = ?", (row['id'],))
                db.commit()
        except Exception as ex_send:
            print(f"[CRON-WA] Error enviando recordatorio cola id={row['id']}:", ex_send)
            cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'error_envio', enviado = 0 WHERE id = ?", (row['id'],))
            db.commit()

    return enviados

def _notify_couple_second_partner_wa(cursor, cita_id, tmpl_msg, base_cita_dict, psicologo_data, link_confirmacion, msg_stage, psych_id):
    """Si la cita es de terapia de pareja (pareja_id), envía el mismo mensaje y link/token al segundo integrante."""
    try:
        cursor.execute("SELECT paciente_id, pareja_id, fecha, hora FROM agenda_finanzas WHERE id = ?", (cita_id,))
        af_row = cursor.fetchone()
        if not af_row:
            return False
        pareja_id = af_row['pareja_id'] if 'pareja_id' in af_row.keys() else None
        if not pareja_id:
            return False
        cursor.execute("SELECT paciente_1_id, paciente_2_id, nombre_pareja FROM parejas WHERE id = ?", (pareja_id,))
        pr = cursor.fetchone()
        if not pr:
            return False
        primary_pid = af_row['paciente_id']
        p2_id = pr['paciente_2_id'] if primary_pid == pr['paciente_1_id'] else pr['paciente_1_id']
        if not p2_id or p2_id == primary_pid:
            return False
        cursor.execute("SELECT nombres, apellidos, telefono, pais, zona_horaria FROM pacientes WHERE id = ?", (p2_id,))
        p2 = cursor.fetchone()
        if not p2 or not (p2['telefono'] or '').strip():
            return False
        from routes_herramientas import clean_phone_number
        p2_phone = clean_phone_number(p2['telefono'])
        if not p2_phone:
            return False

        p2_name = f"{p2['nombres'] or ''} {p2['apellidos'] or ''}".strip()
        p2_hora = convert_time_vet_to_tz(af_row['fecha'], af_row['hora'], p2['zona_horaria']) or base_cita_dict.get('hora')
        p2_cita_dict = dict(base_cita_dict)
        p2_cita_dict['nombre'] = p2_name
        p2_cita_dict['hora'] = p2_hora
        if link_confirmacion:
            p2_cita_dict['link_confirmacion'] = link_confirmacion
        p2_pat_dict = {
            'nombres': p2['nombres'] or '',
            'apellidos': p2['apellidos'] or '',
            'pais': p2['pais'] or '',
            'link_confirmacion': link_confirmacion or ''
        }
        p2_text = format_whatsapp_message(tmpl_msg, p2_pat_dict, p2_cita_dict, psicologo_data)
        if msg_stage == 'confirmacion' and link_confirmacion and '{link_confirmacion}' not in (tmpl_msg or '') and link_confirmacion not in p2_text:
            p2_text += f"\n\n📍 *Confirma o gestiona tu cita aquí:*\n{link_confirmacion}"

        res_p2 = make_wa_http_request('POST', '/send', json_data={'phone': p2_phone, 'text': p2_text}, timeout=45, user_id=psych_id)
        ok = bool(res_p2 is not None and res_p2.status_code == 200)
        print(f"[WA-PAREJA-P2] cita={cita_id} p2={p2_name} phone={p2_phone} stage={msg_stage} ok={ok}", flush=True)
        return ok
    except Exception as _p2_err:
        print(f"[WA-PAREJA-P2] Error notificando al segundo integrante (cita={cita_id}): {_p2_err}", flush=True)
        return False

_wa_cron_lock = threading.Lock()

def execute_whatsapp_reminders(db=None):
    if not _wa_cron_lock.acquire(blocking=False):
        print("[CRON-WA] Skipped: Envío en curso por otro hilo.", flush=True)
        return {'status': 'skipped', 'message': 'Proceso ya en ejecución'}
    try:
        return _execute_whatsapp_reminders_inner(db)
    finally:
        _wa_cron_lock.release()

def _execute_whatsapp_reminders_inner(db=None):
    """
    Función centralizada y reutilizable para procesar y enviar recordatorios y confirmaciones
    de WhatsApp tanto desde endpoints de cron externos como desde ciclos periódicos internos.
    """
    from datetime import datetime, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_local = datetime.now(tz)
    except Exception:
        # Fallback a UTC - 4 horas (hora Venezuela)
        now_local = datetime.utcnow() - timedelta(hours=4)

    current_hour = now_local.hour
    print(f"[CRON-WA] === Inicio execute_whatsapp_reminders === Hora local: {now_local.strftime('%Y-%m-%d %H:%M:%S')} (hour={current_hour})", flush=True)
    
    # Delimitar horario de envíos automáticos: NO enviar entre las 10:00 PM (22:00) y las 6:59 AM (06:59)
    if current_hour < 7 or current_hour >= 22:
        print(f"[CRON-WA] Skipped: fuera de horario de servicio (hour={current_hour})", flush=True)
        return {
            'status': 'skipped',
            'message': f'Filtro de horario de servicio activo (10:00 PM - 6:59 AM). Hora actual: {current_hour:02d}:00. Los envíos automáticos están pausados hasta las 7:00 AM.',
            'confirmaciones_enviadas': 0,
            'recordatorios_enviados': 0
        }

    today_str = now_local.strftime('%Y-%m-%d')
    tomorrow_str = (now_local + timedelta(days=1)).strftime('%Y-%m-%d')
    
    if db is None:
        db = get_db()
    cursor = db.cursor()

    from routes_agenda import convert_time_vet_to_tz

    # Actualizar o asegurar plantilla con SI/NO si la existente es muy antigua o genérica
    cursor.execute("SELECT clave, valor FROM configuracion WHERE clave IN ('msg_confirmacion', 'msg_recordatorio', 'msg_reagendamiento', 'msg_cierre', 'auto_reagendamiento_activo')")
    cfg_rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
    
    tmpl_conf_default = "Hola {nombre}, te escribimos para confirmar tu próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\n📍 *Confirma o gestiona tu cita aquí:*\n{link_confirmacion}\n\n¡Gracias!"
    
    msg_conf_db = cfg_rows.get('msg_confirmacion', '')
    if not msg_conf_db:
        cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('msg_confirmacion', ?)", (tmpl_conf_default,))
        db.commit()
        msg_conf_db = tmpl_conf_default

    tmpl_rec_default = cfg_rows.get('msg_recordatorio') or "Hola {nombre}, te recordamos que HOY tienes tu cita agendada a las {hora} en modalidad {modalidad}. ¡Nos vemos pronto!"

    enviados_confirmaciones = []
    enviados_recordatorios = []
    errores = []

    future_3days_str = (now_local + timedelta(days=3)).strftime('%Y-%m-%d')

    # Asegurar columnas de representante en pacientes antes de consultar
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        _pcols_wa = {r[1] for r in cursor.fetchall()}
        for _rc in ('representante_nombre', 'representante_parentesco', 'representante_cedula', 'representante_telefono'):
            if _rc not in _pcols_wa:
                cursor.execute(f"ALTER TABLE pacientes ADD COLUMN {_rc} TEXT DEFAULT ''")
        db.commit()
    except Exception:
        pass

    def _get_psic_tpl(base_key, psych_id_val, fallback_str):
        for k in (f"{base_key}_{psych_id_val}", base_key):
            cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (k,))
            rr = cursor.fetchone()
            if rr and rr['valor'] and str(rr['valor']).strip():
                return rr['valor']
        return fallback_str

    def _resolve_wa_target_and_tpl(cita_obj, psych_id_val, phase_key, default_ind_tpl):
        """
        Determina el teléfono destinatario y la plantilla apropiada:
        - Si es cita de Pareja (pareja_id): usa plantilla de pareja y reemplaza {pareja}.
        - Si es menor de edad (< 18) con representante_telefono (o sin teléfono propio pero con representante_telefono):
          envía al representante y usa plantilla de representante con {representante} y {paciente}.
        - Si no: usa teléfono del paciente y plantilla individual.
        """
        pat_full = f"{cita_obj.get('pat_nombres', '')} {cita_obj.get('pat_apellidos', '')}".strip()
        target_phone = cita_obj.get('pat_telefono') or ''
        rep_tel = (cita_obj.get('rep_telefono') or '').strip()
        rep_nom = (cita_obj.get('rep_nombre') or '').strip() or 'Representante'
        pareja_id_val = cita_obj.get('pareja_id')

        # 1. Caso Terapia de Pareja
        if pareja_id_val:
            pareja_lbl = pat_full
            try:
                cursor.execute("SELECT nombre_pareja FROM parejas WHERE id = ?", (pareja_id_val,))
                pr = cursor.fetchone()
                if pr and pr['nombre_pareja']:
                    pareja_lbl = pr['nombre_pareja']
            except Exception:
                pass
            if phase_key == 'confirmacion':
                def_p = "Hola *{nombre}* 👋 Recordamos su sesión de *Terapia de Pareja* ({pareja}) para el *{fecha}* a las *{hora}* ({modalidad}).\n\nCualquiera de los dos puede confirmar la asistencia aquí:\n👉 {link_confirmacion}"
                tpl_p = _get_psic_tpl('msg_pareja_confirmacion', psych_id_val, def_p)
            else:
                def_p = "Hola *{nombre}* 👋 Recordatorio: hoy tienen su sesión de *Terapia de Pareja* ({pareja}) a las *{hora}* ({modalidad}). {link_conexion}"
                tpl_p = _get_psic_tpl('msg_pareja_recordatorio', psych_id_val, def_p)
            return target_phone, tpl_p.replace('{pareja}', pareja_lbl)

        # 2. Caso Menor de edad con representante
        try:
            edad_num = int(str(cita_obj.get('pat_edad') or '').strip())
        except Exception:
            edad_num = None
        is_minor_with_rep = bool(rep_tel and ((edad_num is not None and edad_num < 18) or not target_phone.strip()))
        if is_minor_with_rep:
            if phase_key == 'confirmacion':
                def_r = "Hola *{representante}* 👋 Te recordamos la consulta de *{paciente}* para el *{fecha}* a las *{hora}* ({modalidad}).\n\nPor favor confirma o gestiona la asistencia aquí:\n👉 {link_confirmacion}"
                tpl_r = _get_psic_tpl('msg_rep_confirmacion', psych_id_val, def_r)
            else:
                def_r = "Hola *{representante}* 👋 Recordatorio: hoy es la consulta de *{paciente}* a las *{hora}* ({modalidad}). {link_conexion}"
                tpl_r = _get_psic_tpl('msg_rep_recordatorio', psych_id_val, def_r)
            tpl_r = tpl_r.replace('{representante}', rep_nom).replace('{paciente}', pat_full)
            return rep_tel, tpl_r

        # 3. Caso Individual normal
        return target_phone, default_ind_tpl

    # 1. ENVIAR CONFIRMACIONES PARA CITAS PRÓXIMAS (Citas no confirmadas en la ventana día previo)
    cursor.execute("""
        SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria, p.psicologo_id,
               p.edad as pat_edad, p.representante_nombre as rep_nombre, p.representante_telefono as rep_telefono,
               COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
        FROM agenda_finanzas af
        JOIN pacientes p ON af.paciente_id = p.id
        LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
        WHERE (af.fecha >= ? AND af.fecha <= ?) 
          AND COALESCE(af.confirmada, 0) = 0 
          AND COALESCE(af.estado_pago, '') NOT LIKE 'Cancelada%'
          AND (af.referencia IS NULL OR (af.referencia NOT LIKE '%Cancelada%' AND af.referencia NOT LIKE '%cancelad%'))
          AND af.id NOT IN (SELECT agenda_id FROM citas_canceladas_log WHERE agenda_id IS NOT NULL)
          AND COALESCE(af.confirmacion_enviada_wa, 0) = 0 
          AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
    """, (today_str, future_3days_str))
    citas_confirmar = cursor.fetchall()
    print(f"[CRON-WA] Citas pendientes de confirmación encontradas: {len(citas_confirmar)} (rango {today_str} a {future_3days_str})", flush=True)

    psych_configs = {}
    for cita_raw in citas_confirmar:
        try:
            cita = dict(cita_raw)
            phone = cita.get('pat_telefono') or cita.get('rep_telefono')
            pat_name = f"{cita.get('pat_nombres', '')} {cita.get('pat_apellidos', '')}".strip()
            if not phone or not phone.strip():
                print(f"[CRON-WA]   Saltando {pat_name}: sin teléfono", flush=True)
                continue
            
            try:
                cita_dt = datetime.strptime(f"{cita['fecha']} {cita['hora']}", "%Y-%m-%d %H:%M")
                diff_hours = (cita_dt - now_local.replace(tzinfo=None)).total_seconds() / 3600.0
                dia_previo_str = (cita_dt.date() - timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception as e_parse:
                print(f"[CRON-WA]   Error parseando fecha/hora para {pat_name}: {e_parse}", flush=True)
                diff_hours = 12.0
                dia_previo_str = today_str

            psych_id = cita.get('psicologo_id') or cita.get('creado_por_user_id') or 1
            if isinstance(psych_id, str) and not psych_id.isdigit():
                from app import get_psychologist_by_id_or_slug
                p_obj = get_psychologist_by_id_or_slug(cursor, psych_id)
                psych_id = int(p_obj['id']) if p_obj else 1
            elif str(psych_id).isdigit():
                psych_id = int(psych_id)
            if psych_id not in psych_configs:
                cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psych_id,))
                u_row = cursor.fetchone()
                cfg_p = {}
                if u_row and u_row[0]:
                    try: cfg_p = json.loads(u_row[0])
                    except: pass
                psych_configs[psych_id] = cfg_p
            cfg_p = psych_configs[psych_id]

            conf_rule_type = cfg_p.get('alerta_confirmacion_tipo') or 'previo'
            conf_rule_val = cfg_p.get('alerta_confirmacion_valor')
            if conf_rule_val is None:
                conf_rule_val = '08:00' if conf_rule_type in ('previo', 'dia_previo', 'mismo_dia') else cfg_p.get('alerta_confirmacion', 24)

            from routes_pacientes import get_confirmation_trigger_datetime
            trigger_dt = get_confirmation_trigger_datetime(cita['fecha'], cita['hora'], conf_rule_type, conf_rule_val)
            now_naive = now_local.replace(tzinfo=None)

            should_send_confirmation = (now_naive >= trigger_dt) and (cita_dt > now_naive)

            print(f"[CRON-WA]   Evaluando {pat_name} | cita={cita['fecha']} {cita['hora']} | regla={conf_rule_type}:{conf_rule_val} | trigger={trigger_dt} | now={now_naive} | enviar={should_send_confirmation}", flush=True)

            if not should_send_confirmation:
                print(f"[CRON-WA]   Saltando {pat_name}: aún no cumple momento de disparo ({trigger_dt})", flush=True)
                continue
            
            # Re-verificar que la cita no haya sido cancelada entretanto
            cursor.execute("SELECT estado_pago, confirmada FROM agenda_finanzas WHERE id = ?", (cita['id'],))
            _st_check = cursor.fetchone()
            if not _st_check or 'cancelad' in str(_st_check[0] or '').lower():
                print(f"[CRON-WA]   Saltando {pat_name}: cita {cita['id']} cancelada recientemente", flush=True)
                continue

            print(f"[CRON-WA]   >>> ENVIANDO confirmación a {pat_name} ({phone})...", flush=True)
            psicologo_data = {'nombres': cita.get('psic_nombres'), 'apellidos': cita.get('psic_apellidos')}
            
            # Siempre recalcular la hora del paciente a partir de la fecha/hora vigente de la cita
            # (evita enviar horas viejas si el psicólogo editó la fecha u hora previamente)
            hora_recalc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
            hora_final = hora_recalc or cita.get('hora_paciente') or cita['hora']

            cita_dict = {
                'nombre': pat_name,
                'fecha': cita['fecha'],
                'hora': hora_final,  # Usar hora en zona horaria del paciente
                'modalidad': cita.get('tipo_consulta') or 'Presencial'
            }
            patient_dict = {
                'nombres': cita.get('pat_nombres', ''),
                'apellidos': cita.get('pat_apellidos', ''),
                'pais': cita.get('pat_pais') or ''
            }
            
            import secrets
            token_conf = cita.get('token_confirmacion')
            if not token_conf:
                token_conf = secrets.token_hex(16)
                try:
                    cursor.execute("UPDATE agenda_finanzas SET token_confirmacion = ? WHERE id = ?", (token_conf, cita['id']))
                    db.commit()
                except:
                    pass
            
            domain_host = get_public_base_url()
            link_confirmacion = f"{domain_host}/cita/confirmar/{token_conf}"
            cita_dict['link_confirmacion'] = link_confirmacion
            patient_dict['link_confirmacion'] = link_confirmacion

            tmpl_conf_base = cfg_rows.get(f'msg_confirmacion_{psych_id}') or msg_conf_db or tmpl_conf_default
            phone, tmpl_conf = _resolve_wa_target_and_tpl(cita, psych_id, 'confirmacion', tmpl_conf_base)

            mensaje_texto = format_whatsapp_message(tmpl_conf, patient_dict, cita_dict, psicologo_data)
            if '{link_confirmacion}' not in tmpl_conf and link_confirmacion not in mensaje_texto:
                mensaje_texto += f"\n\n📍 *Confirma o gestiona tu cita aquí:*\n{link_confirmacion}"

            from routes_herramientas import clean_phone_number
            c_phone = clean_phone_number(phone)
            print(f"[CRON-WA]   Llamando make_wa_http_request POST /send phone={c_phone} user_id={psych_id} url={WHATSAPP_SERVICE_URL}", flush=True)
            r = make_wa_http_request('POST', '/send', json_data={'phone': c_phone, 'text': mensaje_texto}, timeout=45, user_id=psych_id)
            print(f"[CRON-WA]   Respuesta de Render: status_code={r.status_code if r is not None else 'None'}, body={r.text[:300] if r is not None else 'None'}", flush=True)
            if r is not None and r.status_code == 200 and not getattr(r, 'is_deduplicated', False):
                cursor.execute("UPDATE agenda_finanzas SET confirmacion_enviada_wa = 1 WHERE id = ?", (cita['id'],))
                db.commit()
                enviados_confirmaciones.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'tipo': 'confirmacion'})
                print(f"[CRON-WA]   OK: Confirmación ENVIADA con éxito a {pat_name}", flush=True)
                _notify_couple_second_partner_wa(cursor, cita['id'], tmpl_conf, cita_dict, psicologo_data, link_confirmacion, 'confirmacion', psych_id)
            elif r is not None and getattr(r, 'is_deduplicated', False):
                print(f"[CRON-WA]   OMITIDO (candado dedup activo, NO se marca como enviado): {pat_name}", flush=True)
            else:
                err_msg = f'HTTP {r.status_code if r is not None else "None"}'
                if r is not None:
                    try: err_msg = r.json().get('error', r.text[:200])
                    except: err_msg = r.text[:200]
                errores.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'error': err_msg})
                print(f"[CRON-WA]   ERROR enviando a {pat_name}: {err_msg}", flush=True)
        except Exception as e:
            c_id = cita_raw['id'] if ('id' in cita_raw.keys()) else None
            p_n = f"{cita_raw['pat_nombres']} {cita_raw['pat_apellidos']}" if ('pat_nombres' in cita_raw.keys()) else ''
            p_t = cita_raw['pat_telefono'] if ('pat_telefono' in cita_raw.keys()) else ''
            errores.append({'cita_id': c_id, 'paciente': p_n, 'phone': p_t, 'error': str(e)})
            print(f"[CRON-WA]   EXCEPCION enviando confirmación a cita {c_id}: {e}", flush=True)

    # 2. ENVIAR RECORDATORIOS (Citas CONFIRMADAS que cumplan el criterio de recordatorio)
    cursor.execute("""
        SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria, p.psicologo_id,
               p.edad as pat_edad, p.representante_nombre as rep_nombre, p.representante_telefono as rep_telefono,
               COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
        FROM agenda_finanzas af
        JOIN pacientes p ON af.paciente_id = p.id
        LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
        WHERE (af.fecha >= ? AND af.fecha <= ?) 
          AND COALESCE(af.confirmada, 0) = 1 
          AND COALESCE(af.estado_pago, '') NOT LIKE 'Cancelada%'
          AND (af.referencia IS NULL OR (af.referencia NOT LIKE '%Cancelada%' AND af.referencia NOT LIKE '%cancelad%'))
          AND af.id NOT IN (SELECT agenda_id FROM citas_canceladas_log WHERE agenda_id IS NOT NULL)
          AND COALESCE(af.recordatorio_enviado_wa, 0) = 0 
          AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
    """, (today_str, future_3days_str))
    citas_recordar = cursor.fetchall()

    for cita_raw in citas_recordar:
        try:
            cita = dict(cita_raw)
            phone = cita.get('pat_telefono') or cita.get('rep_telefono')
            if not phone or not phone.strip():
                continue
            pat_name = f"{cita.get('pat_nombres', '')} {cita.get('pat_apellidos', '')}".strip()

            psych_id = cita.get('psicologo_id') or cita.get('creado_por_user_id') or 1
            if isinstance(psych_id, str) and not psych_id.isdigit():
                from app import get_psychologist_by_id_or_slug
                p_obj = get_psychologist_by_id_or_slug(cursor, psych_id)
                psych_id = int(p_obj['id']) if p_obj else 1
            elif str(psych_id).isdigit():
                psych_id = int(psych_id)
            if psych_id not in psych_configs:
                cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psych_id,))
                u_row = cursor.fetchone()
                cfg_p = {}
                if u_row and u_row[0]:
                    try: cfg_p = json.loads(u_row[0])
                    except: pass
                psych_configs[psych_id] = cfg_p
            cfg_p = psych_configs[psych_id]

            rec_rule_type = cfg_p.get('alerta_recordatorio_tipo', 'horas')
            rec_rule_val = cfg_p.get('alerta_recordatorio_valor', cfg_p.get('alerta_recordatorio', 2))

            from routes_pacientes import get_deadline_datetime
            trigger_dt = get_deadline_datetime(cita['fecha'], cita['hora'], rec_rule_type, rec_rule_val)
            now_naive = now_local.replace(tzinfo=None)
            try:
                cita_dt = datetime.strptime(f"{cita['fecha']} {cita['hora']}", "%Y-%m-%d %H:%M")
            except Exception:
                cita_dt = now_naive

            should_send_reminder = (now_naive >= trigger_dt) and (cita_dt > now_naive)

            if not should_send_reminder:
                continue

            cursor.execute("SELECT estado_pago, confirmada FROM agenda_finanzas WHERE id = ?", (cita['id'],))
            _st_check2 = cursor.fetchone()
            if not _st_check2 or 'cancelad' in str(_st_check2[0] or '').lower():
                print(f"[CRON-WA]   Saltando {pat_name}: cita {cita['id']} cancelada recientemente", flush=True)
                continue

            psicologo_data = {'nombres': cita.get('psic_nombres'), 'apellidos': cita.get('psic_apellidos')}
            
            # Siempre recalcular la hora del paciente a partir de la fecha/hora vigente de la cita
            # (evita enviar horas viejas si el psicólogo editó la fecha u hora previamente)
            hora_recalc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
            hora_final = hora_recalc or cita.get('hora_paciente') or cita['hora']

            cita_dict = {
                'nombre': pat_name,
                'fecha': cita['fecha'],
                'hora': hora_final,  # Usar hora en zona horaria del paciente
                'modalidad': cita.get('tipo_consulta') or 'Presencial'
            }
            patient_dict = {
                'nombres': cita.get('pat_nombres', ''),
                'apellidos': cita.get('pat_apellidos', ''),
                'pais': cita.get('pat_pais') or ''
            }
            tmpl_rec_base = cfg_rows.get(f'msg_recordatorio_{psych_id}') or tmpl_rec_default
            phone, tmpl_rec = _resolve_wa_target_and_tpl(cita, psych_id, 'recordatorio', tmpl_rec_base)
            mensaje_texto = format_whatsapp_message(tmpl_rec, patient_dict, cita_dict, psicologo_data)

            try:
                from routes_herramientas import clean_phone_number
                c_phone = clean_phone_number(phone)
                r = make_wa_http_request('POST', '/send', json_data={'phone': c_phone, 'text': mensaje_texto}, timeout=45, user_id=psych_id)
                if r is not None and r.status_code == 200 and not getattr(r, 'is_deduplicated', False):
                    cursor.execute("UPDATE agenda_finanzas SET recordatorio_enviado_wa = 1 WHERE id = ?", (cita['id'],))
                    db.commit()
                    enviados_recordatorios.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'tipo': 'recordatorio'})
                elif r is not None and getattr(r, 'is_deduplicated', False):
                    print(f"[CRON-WA]   Recordatorio omitido por candado dedup (NO se marca enviado): {pat_name}", flush=True)
                else:
                    err_msg = 'Timeout de microservicio'
                    if r is not None:
                        try: err_msg = r.json().get('error', r.text)
                        except: err_msg = r.text
                    errores.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'error': err_msg})
            except Exception as e:
                errores.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'error': str(e)})
        except Exception as e_rec:
            print(f"[CRON-WA] Error procesando recordatorio cita {cita_raw['id'] if 'id' in cita_raw.keys() else '?'}: {e_rec}", flush=True)

    # 3. ENVIAR MENSAJES DE CIERRE Y REAGENDAMIENTO AL FINAL DEL HORARIO LABORAL (18:00 a 21:59)
    enviados_reagendamientos = []
    enviados_cierres = []

    if current_hour >= 18 and current_hour < 22:
        auto_reag_activo = (cfg_rows.get('auto_reagendamiento_activo') == '1')
        
        if auto_reag_activo:
            tmpl_reag_default = cfg_rows.get('msg_reagendamiento') or "Hola {nombre}, notamos que no pudimos realizar tu sesión agendada para el *{fecha}*. Te invitamos a agendar un nuevo espacio ingresando a nuestra plataforma o respondiendo a este mensaje. ¡Estamos para acompañarte!"

            cursor.execute("""
                SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria, p.psicologo_id,
                       COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
                WHERE (af.fecha = ? OR af.fecha = ?) 
                  AND COALESCE(af.confirmada, 0) = 0 
                  AND COALESCE(af.reagendamiento_enviado_wa, 0) = 0
                  AND COALESCE(af.estado_pago, '') NOT IN ('Cancelada', 'Pagado', 'Paga', 'Completada')
                  AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
                  AND NOT EXISTS (
                      SELECT 1 FROM agenda_finanzas af_future 
                      WHERE af_future.paciente_id = af.paciente_id AND af_future.fecha > af.fecha
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM sesiones s 
                      WHERE s.paciente_id = af.paciente_id AND s.fecha >= af.fecha
                  )
            """, (today_str, (now_local - timedelta(days=1)).strftime('%Y-%m-%d')))
            citas_reagendar = cursor.fetchall()

            for cita_raw in citas_reagendar:
                try:
                    cita = dict(cita_raw)
                    phone = cita.get('pat_telefono')
                    if not phone or not phone.strip():
                        continue
                    pat_name = f"{cita.get('pat_nombres', '')} {cita.get('pat_apellidos', '')}".strip()
                    psicologo_data = {'nombres': cita.get('psic_nombres'), 'apellidos': cita.get('psic_apellidos')}
                    
                    hora_paciente_calc = cita.get('hora_paciente')
                    if not hora_paciente_calc or hora_paciente_calc == '00:00':
                        hora_paciente_calc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
                    hora_final = hora_paciente_calc or cita['hora']

                    cita_dict = {
                        'nombre': pat_name,
                        'fecha': cita['fecha'],
                        'hora': hora_final,
                        'modalidad': cita.get('tipo_consulta') or 'Presencial'
                    }
                    patient_dict = {
                        'nombres': cita.get('pat_nombres', ''),
                        'apellidos': cita.get('pat_apellidos', ''),
                        'pais': cita.get('pat_pais') or ''
                    }
                    psych_id = cita.get('psicologo_id') or cita.get('creado_por_user_id') or 1
                    tmpl_reag = cfg_rows.get(f'msg_reagendamiento_{psych_id}') or tmpl_reag_default
                    mensaje_texto = format_whatsapp_message(tmpl_reag, patient_dict, cita_dict, psicologo_data)

                    # Marcar inmediatamente para prevenir re-envíos duplicados
                    cursor.execute("UPDATE agenda_finanzas SET reagendamiento_enviado_wa = 1 WHERE id = ?", (cita['id'],))
                    db.commit()

                    try:
                        r = make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': mensaje_texto}, timeout=45, user_id=psych_id)
                        if r and r.status_code == 200:
                            enviados_reagendamientos.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'tipo': 'reagendamiento'})
                    except Exception as e:
                        pass
                except Exception as e_reag:
                    print(f"[CRON-WA] Error procesando reagendamiento cita: {e_reag}", flush=True)

        # B) Cierre de Sesión (Citas de Hoy finalizadas para invitar a volver a agendar)
        tmpl_cierre_default = cfg_rows.get('msg_cierre') or (
            "Hola *{nombre}*, gracias por compartir el espacio terapéutico hoy. 🌿\n\n"
            "📌 *Tus compromisos y tareas para esta semana:*\n{tareas}\n\n"
            "Si deseas agendar tu próxima sesión, puedes hacerlo desde tu portal o a través del siguiente enlace:\n"
            "https://www.espacioterapeutico.net/agendar/psic.paulomora"
        )

        cursor.execute("""
            SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria, p.psicologo_id,
                   s.tareas_asignadas,
                   COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
            JOIN sesiones s ON s.agenda_id = af.id
            WHERE af.fecha = ? 
              AND COALESCE(af.confirmada, 0) = 1
              AND COALESCE(af.estado_pago, '') NOT LIKE 'Cancelada%'
              AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
              AND COALESCE(af.cierre_enviado_wa, 0) = 0
        """, (today_str,))
        citas_cierre = cursor.fetchall()

        for cita_raw in citas_cierre:
            try:
                cita = dict(cita_raw)
                phone = cita.get('pat_telefono')
                if not phone or not phone.strip():
                    continue
                pat_name = f"{cita.get('pat_nombres', '')} {cita.get('pat_apellidos', '')}".strip()
                psicologo_data = {'nombres': cita.get('psic_nombres'), 'apellidos': cita.get('psic_apellidos')}
                
                hora_paciente_calc = cita.get('hora_paciente')
                if not hora_paciente_calc or hora_paciente_calc == '00:00':
                    hora_paciente_calc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
                hora_final = hora_paciente_calc or cita['hora']

                cita_dict = {
                    'nombre': pat_name,
                    'fecha': cita['fecha'],
                    'hora': hora_final,
                    'modalidad': cita.get('tipo_consulta') or 'Presencial',
                    'tareas': (cita.get('tareas_asignadas') or '').strip()
                }
                patient_dict = {
                    'nombres': cita.get('pat_nombres', ''),
                    'apellidos': cita.get('pat_apellidos', ''),
                    'pais': cita.get('pat_pais') or ''
                }
                psych_id = cita.get('psicologo_id') or cita.get('creado_por_user_id') or 1
                tmpl_cierre = cfg_rows.get(f'msg_cierre_{psych_id}') or tmpl_cierre_default
                mensaje_texto = format_whatsapp_message(tmpl_cierre, patient_dict, cita_dict, psicologo_data)

                # Marcar inmediatamente para prevenir re-envíos duplicados
                cursor.execute("UPDATE agenda_finanzas SET cierre_enviado_wa = 1 WHERE id = ?", (cita['id'],))
                db.commit()

                try:
                    r = make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': mensaje_texto}, timeout=45, user_id=psych_id)
                    if r and r.status_code == 200:
                        enviados_cierres.append({'cita_id': cita['id'], 'paciente': pat_name, 'phone': phone, 'tipo': 'cierre'})
                except Exception as e:
                    pass
            except Exception as e_cierre:
                print(f"[CRON-WA] Error procesando cierre cita: {e_cierre}", flush=True)

    # 4. ENVIAR RECORDATORIOS DE HERRAMIENTAS TERAPÉUTICAS DIARIAS
    herramientas_enviadas = 0
    try:
        from app import send_hourly_patient_tool_reminders
        herramientas_enviadas = send_hourly_patient_tool_reminders(db)
    except Exception as e_tools:
        print("Aviso al ejecutar send_hourly_patient_tool_reminders en cron:", e_tools)

    # 4.1 ENVIAR RECORDATORIOS DE PIZARRAS Y HERRAMIENTAS PROGRAMADAS EN COLA
    try:
        pizarras_enviadas = auto_send_queued_tool_reminders(db, now_local)
        herramientas_enviadas += (pizarras_enviadas or 0)
    except Exception as e_piz:
        print("Aviso al ejecutar auto_send_queued_tool_reminders en cron:", e_piz)

    # 5. ENVIAR RECORDATORIOS DE ESTIMULACIÓN COGNITIVA PROGRAMADA
    estimulacion_enviada = 0
    try:
        from routes_estimulacion import auto_send_cognitive_reminders
        estimulacion_enviada = auto_send_cognitive_reminders(db) or 0
    except Exception as e_cog:
        print("Aviso al ejecutar auto_send_cognitive_reminders en cron:", e_cog)

    # 6. ENVIAR RECORDATORIOS DE MEDITACIÓN PROGRAMADA
    meditaciones_enviadas = 0
    try:
        from app import auto_send_meditation_reminders
        meditaciones_enviadas = auto_send_meditation_reminders(db) or 0
    except Exception as e_med:
        print("Aviso al ejecutar auto_send_meditation_reminders en cron:", e_med)

    # 7. AUTO-CANCELAR CITAS NO CONFIRMADAS QUE SUPERARON EL LÍMITE
    try:
        from app import auto_cancel_unconfirmed_sessions
        auto_cancel_unconfirmed_sessions(db)
    except Exception as e_cancel:
        print("Aviso al ejecutar auto_cancel_unconfirmed_sessions en cron:", e_cancel)

    # 8. CONFIRMACIONES Y RECORDATORIOS DE TALLERES, CONFERENCIAS Y GRUPOS (PLAN PROFESIONAL FULL)
    talleres_res = {'talleres_confirmaciones': 0, 'talleres_recordatorios': 0}
    try:
        from routes_talleres import process_talleres_whatsapp_cron
        talleres_res = process_talleres_whatsapp_cron(cursor, db, now_local) or talleres_res
    except Exception as e_tal:
        print("Aviso al ejecutar process_talleres_whatsapp_cron en cron:", e_tal)

    # 9. VENCIMIENTO AUTOMÁTICO DE PAQUETES PREPAGADOS Y AVISO PREVIO (OPCIÓN 1: 1 SOLO AVISO)
    paquetes_res = {'paquetes_vencidos': 0, 'paquetes_avisos_enviados': 0}
    try:
        paquetes_res = process_prepaid_packages_expiration_and_alerts(cursor, db, now_local) or paquetes_res
    except Exception as e_pkg:
        print("Aviso al ejecutar process_prepaid_packages_expiration_and_alerts en cron:", e_pkg)

    db.commit()

    return {
        'success': True,
        'confirmaciones_enviadas': len(enviados_confirmaciones),
        'recordatorios_enviados': len(enviados_recordatorios),
        'talleres_confirmaciones_enviadas': talleres_res.get('talleres_confirmaciones', 0),
        'talleres_recordatorios_enviados': talleres_res.get('talleres_recordatorios', 0),
        'paquetes_vencidos': paquetes_res.get('paquetes_vencidos', 0),
        'paquetes_avisos_enviados': paquetes_res.get('paquetes_avisos_enviados', 0),
        'reagendamientos_enviados': len(enviados_reagendamientos),
        'cierres_enviados': len(enviados_cierres),
        'herramientas_enviadas': herramientas_enviadas,
        'estimulacion_enviada': estimulacion_enviada,
        'meditaciones_enviadas': meditaciones_enviadas,
        'detalles': {
            'confirmaciones': enviados_confirmaciones,
            'recordatorios': enviados_recordatorios,
            'reagendamientos': enviados_reagendamientos,
            'cierres': enviados_cierres,
            'errores': errores
        },
        'summary': {
            'confirmaciones': enviados_confirmaciones,
            'recordatorios': enviados_recordatorios,
            'reagendamientos': enviados_reagendamientos,
            'cierres': enviados_cierres,
            'errores': errores
        }
    }


@notificaciones_bp.route('/api/whatsapp/cron-send-reminders', methods=['GET', 'POST'])
def cron_send_whatsapp_reminders():
    # Mantener despierto el contenedor de Render 24/7 en cada ejecucion de cron
    try:
        import requests
        requests.get(f"{WHATSAPP_SERVICE_URL.rstrip('/')}/status", params={'user_id': '1'}, timeout=8)
    except Exception:
        pass
    import os
    from flask import has_request_context, jsonify
    CRON_SECRET = os.environ.get('CRON_SECRET', 'espacioterapeutico_cron_2024')
    if has_request_context():
        provided = request.args.get('key') or request.headers.get('X-Cron-Key', '')
        user_agent = (request.headers.get('User-Agent') or '').lower()
        is_known_cron = 'cron-job.org' in user_agent or 'pythonanywhere' in user_agent
        if provided != CRON_SECRET and not is_known_cron and 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Se requiere ?key=espacioterapeutico_cron_2024'}), 401

    res = execute_whatsapp_reminders()
    return jsonify(res)

@notificaciones_bp.route('/api/whatsapp/send-queue-item-now/<item_id>', methods=['POST'])
@login_required
def send_queue_item_now(item_id):
    """
    Envía inmediatamente un mensaje de la cola de WhatsApp (ya sea confirmación de cita, 
    recordatorio de consulta o token de herramienta terapéutica).
    """
    user_id = session.get('user_id')
    from datetime import datetime, timedelta
    db = get_db()
    cursor = db.cursor()

    try:
        if str(item_id).startswith('tool_'):
            tool_queue_id = int(str(item_id).replace('tool_', ''))
            cursor.execute("""
                SELECT c.*, p.nombres, p.apellidos, p.telefono, p.psicologo_id, t.token
                FROM cola_recordatorios_herramientas c
                JOIN pacientes p ON c.paciente_id = p.id
                LEFT JOIN tokens_herramientas t ON c.token_id = t.id
                WHERE c.id = ?
            """, (tool_queue_id,))
            q_row = cursor.fetchone()

            if not q_row:
                return jsonify({'error': 'Registro de herramienta no encontrado'}), 404
            
            q_row = dict(q_row)
            p_id = q_row['paciente_id']
            mod_clave = q_row['herramienta_tipo']
            psych_id = q_row['psicologo_id'] or user_id or 1
            phone = q_row['telefono']
            today_str = q_row['fecha_programada']
            token = q_row['token']

            if not phone:
                return jsonify({'error': 'El paciente no tiene teléfono registrado'}), 400

            if not token:
                import secrets
                token = secrets.token_urlsafe(32)
                expiracion = datetime.now() + timedelta(days=7)
                cursor.execute("""
                    INSERT INTO tokens_herramientas (
                        token, paciente_id, psicologo_id, herramienta_tipo, fecha_programada, fecha_expiracion, usado
                    ) VALUES (?, ?, ?, ?, ?, ?, 0)
                """, (token, p_id, psych_id, mod_clave, today_str, expiracion.strftime("%Y-%m-%d %H:%M:%S")))
                token_id = cursor.lastrowid
                db.commit()
            else:
                token_id = q_row['token_id']

            domain_host = get_public_base_url()
            first_name = (q_row['nombres'] or '').strip().split()[0] if q_row['nombres'] else 'Consultante'

            if mod_clave.startswith('pizarra'):
                recurso_id = q_row.get('token_id')
                if not recurso_id and '_' in mod_clave:
                    try: recurso_id = int(mod_clave.split('_')[1])
                    except: pass
                
                cursor.execute("SELECT titulo, token_compartido FROM paciente_recursos WHERE id = ?", (recurso_id,))
                rec_row = cursor.fetchone()
                if rec_row and rec_row['token_compartido']:
                    token_pizarra = rec_row['token_compartido']
                    direct_link = f"{domain_host}/pizarra/compartida/{token_pizarra}"
                    tool_title = rec_row['titulo'] or 'Pizarra de Trabajo'
                else:
                    direct_link = f"{domain_host}/portal/paciente"
                    tool_title = 'Pizarra Terapéutica'
                    
                msg_wa = (
                    f"Hola *{first_name}* 👋\n\n"
                    f"Te comparto tu pizarra de trabajo interactivo: *{tool_title}*.\n\n"
                    f"Puedes abrirla, escribir y reflexionar en ella directamente desde este enlace colaborativo:\n"
                    f"👉 {direct_link}\n\n"
                    f"Los cambios que realices se guardan automáticamente en tiempo real para nuestra próxima sesión."
                )
            else:
                direct_link = f"{domain_host}/herramienta/directa?token={token}"
                TOOL_NAME_MAP = {
                    'mood_tracker': 'Mood Tracker (Registro de Emociones)',
                    'pantalla': 'Registro de Consumo de Pantallas',
                    'cognitivo': 'Registro Cognitivo (TCC)',
                    'ingesta': 'Registro de Ingesta Alimentaria',
                    'activacion': 'Checklist de Activación Conductual',
                    'adherencia': 'Control de Adherencia a Medicamentos',
                    'pizarra': 'Diario / Pizarra Terapéutica',
                    'sueno': 'Higiene del Sueño',
                    'ansiedad': 'Diario de Ansiedad',
                    'sobriedad': 'Registro de Consumo y Sobriedad'
                }
                tool_title = TOOL_NAME_MAP.get(mod_clave, 'Herramienta Terapéutica')

                cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_herramientas_{psych_id}",))
                tmpl_row = cursor.fetchone()
                if not tmpl_row or not tmpl_row['valor']:
                    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_herramientas'")
                    tmpl_row = cursor.fetchone()

                try:
                    dt_obj = datetime.strptime(str(today_str), "%Y-%m-%d")
                    fecha_fmt = dt_obj.strftime("%d/%m/%Y")
                except Exception:
                    fecha_fmt = str(today_str)

                hora_prog = q_row.get('hora_programada') or '20:00'
                try:
                    h_val, m_val = map(int, str(hora_prog).split(':')[:2])
                    ampm_val = "PM" if h_val >= 12 else "AM"
                    h_12 = h_val - 12 if h_val > 12 else (12 if h_val == 0 else h_val)
                    hora_fmt = f"{str(h_12).zfill(2)}:{str(m_val).zfill(2)} {ampm_val}"
                except Exception:
                    hora_fmt = str(hora_prog or '08:00 PM')

                default_tmpl = (
                    "Hola *{nombre}* 👋 Espero te encuentres muy bien.\n\n"
                    "Te recuerdo completar tu *{herramienta}* programada para las *{hora}*. "
                    "Puedes llenarlo en 30 segundos haciendo clic en el siguiente enlace directo (sin iniciar sesión):\n"
                    "👉 {link}\n\n"
                    "¡Gracias por tu constancia!"
                )
                raw_tmpl = (tmpl_row['valor'] if tmpl_row and tmpl_row['valor'] else default_tmpl)
                msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{herramienta}', tool_title).replace('{link}', direct_link).replace('{fecha}', fecha_fmt).replace('{hora}', hora_fmt)
                msg_wa = msg_wa.replace('del día de hoy', f'del día {fecha_fmt} a las {hora_fmt}')

            from app import patient_has_active_app
            has_app = patient_has_active_app(p_id, db)
            if has_app:
                try:
                    from app import send_webpush_notification, notify_patient_firebase
                    notify_patient_firebase(
                        p_id,
                        f"ðŸ“‹ {tool_title}",
                        f"Hola {first_name}, te recordamos tu {tool_title}.",
                        link=direct_link,
                        icon="ðŸ“‹"
                    )
                    send_webpush_notification(
                        patient_id=p_id,
                        title=f"ðŸ“‹ {tool_title}",
                        body=f"Hola {first_name}, te recordamos tu {tool_title}.",
                        url=direct_link
                    )
                except Exception as _ep:
                    print(f"[WARN] Error push send_queue_item_now tool_queue_id={tool_queue_id}:", _ep)

                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute("""
                    UPDATE cola_recordatorios_herramientas
                    SET estado = 'enviado_app', enviado = 1, fecha_envio = ?, token_id = ?
                    WHERE id = ?
                """, (now_str, token_id, tool_queue_id))
                db.commit()
                return jsonify({
                    'success': True,
                    'paciente_tiene_app': True,
                    'message': f'Recordatorio notificado a la app mÃ³vil de {q_row["nombres"]} (WhatsApp omitido por tener app instalada).'
                })

            from routes_herramientas import clean_phone_number
            clean_phone = clean_phone_number(phone)
            res_wa = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': msg_wa, 'user_id': psych_id}, timeout=15, user_id=psych_id)

            if res_wa and res_wa.status_code == 200:
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute("""
                    UPDATE cola_recordatorios_herramientas
                    SET estado = 'enviado', enviado = 1, fecha_envio = ?, token_id = ?
                    WHERE id = ?
                """, (now_str, token_id, tool_queue_id))
                db.commit()
                return jsonify({'success': True, 'message': f'Recordatorio de herramienta enviado a {q_row["nombres"]}'})
            else:
                err_text = 'Error enviando por WhatsApp microservicio'
                try: err_text = res_wa.json().get('error', res_wa.text)
                except: pass
                return jsonify({'error': err_text}), 500

        else:
            # Es una cita regular de agenda_finanzas
            appt_id = int(item_id)
            cursor.execute("""
                SELECT af.*, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.zona_horaria as pat_zona_horaria, p.psicologo_id,
                       COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
                WHERE af.id = ?
            """, (appt_id,))
            cita = cursor.fetchone()

            if not cita:
                return jsonify({'error': 'Cita no encontrada'}), 404

            cita = dict(cita)

            phone = cita['pat_telefono']
            if not phone:
                return jsonify({'error': 'El paciente no tiene teléfono registrado'}), 400

            psych_id = cita.get('psicologo_id') or cita.get('creado_por_user_id') or user_id or 1
            psicologo_data = {'nombres': cita['psic_nombres'], 'apellidos': cita['psic_apellidos']}
            
            from routes_agenda import convert_time_vet_to_tz
            # Siempre recalcular la hora del paciente a partir de la fecha/hora vigente de la cita
            # (evita enviar horas viejas si el psicólogo editó la fecha u hora previamente)
            hora_recalc = convert_time_vet_to_tz(cita['fecha'], cita['hora'], cita.get('pat_zona_horaria'))
            hora_final = hora_recalc or cita.get('hora_paciente') or cita['hora']

            cita_dict = {
                'nombre': f"{cita['pat_nombres']} {cita['pat_apellidos']}",
                'fecha': cita['fecha'],
                'hora': hora_final,
                'modalidad': cita['tipo_consulta'] or 'Presencial'
            }
            patient_dict = {
                'nombres': cita['pat_nombres'],
                'apellidos': cita['pat_apellidos'],
                'pais': cita['pat_pais'] or ''
            }

            # Buscar tareas de evolución si existen
            cursor.execute("""
                SELECT tareas_asignadas FROM sesiones 
                WHERE agenda_id = ? OR (paciente_id = ? AND fecha = ?) 
                ORDER BY id DESC LIMIT 1
            """, (appt_id, cita['paciente_id'], cita['fecha']))
            ses_row = cursor.fetchone()
            tareas_val = (ses_row['tareas_asignadas'] if ses_row and ses_row['tareas_asignadas'] else '').strip()
            cita_dict['tareas'] = tareas_val

            cursor.execute("""
                SELECT clave, valor FROM configuracion 
                WHERE clave IN (
                    'msg_confirmacion', 'msg_confirmacion_ok', 'msg_recordatorio', 'msg_reagendamiento', 'msg_cierre',
                    ?, ?, ?, ?, ?
                )
            """, (f'msg_confirmacion_{psych_id}', f'msg_confirmacion_ok_{psych_id}', f'msg_recordatorio_{psych_id}', f'msg_reagendamiento_{psych_id}', f'msg_cierre_{psych_id}'))
            cfg_rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
            get_tmpl = lambda k: cfg_rows.get(f"{k}_{psych_id}") or cfg_rows.get(k)
            
            req_type = request.args.get('type')
            import secrets
            
            # Generar token de confirmación si no existe
            token_conf = cita.get('token_confirmacion')
            if not token_conf:
                token_conf = secrets.token_hex(16)
                try:
                    cursor.execute("UPDATE agenda_finanzas SET token_confirmacion = ? WHERE id = ?", (token_conf, appt_id))
                    db.commit()
                except:
                    pass
            
            domain_host = get_public_base_url()
            link_confirmacion = f"{domain_host}/cita/confirmar/{token_conf}"
            patient_dict['link_confirmacion'] = link_confirmacion
            cita_dict['link_confirmacion'] = link_confirmacion
            
            # Determinar plantilla y tipo de mensaje según la fecha de la cita y su estado
            if req_type == 'confirmacion':
                tmpl_msg = get_tmpl('msg_confirmacion') or "Hola {nombre}, te escribimos para confirmar tu próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\nPor favor responde:\n✅ *SI* para confirmar tu asistencia\n❌ *NO* para cancelar\n\n¡Gracias!"
                msg_stage = 'confirmacion'
            elif req_type == 'confirmacion_ok':
                tmpl_msg = get_tmpl('msg_confirmacion_ok') or "¡Excelente! ✅ Tu cita ha sido confirmada exitosamente. Nos vemos pronto en Espacio Terapéutico."
                msg_stage = 'confirmacion_ok'
            elif req_type == 'recordatorio':
                tmpl_msg = get_tmpl('msg_recordatorio') or "Hola {nombre}, te recordamos que HOY tienes tu cita agendada a las {hora} en modalidad {modalidad}. ¡Nos vemos pronto!"
                msg_stage = 'recordatorio'
            elif req_type == 'cierre':
                if cita['confirmada'] == 1:
                    tmpl_msg = get_tmpl('msg_cierre') or (
                        "Hola *{nombre}*, gracias por compartir el espacio terapéutico hoy. 🌿\n\n"
                        "📌 *Tus compromisos y tareas para esta semana:*\n{tareas}\n\n"
                        "Si deseas agendar tu próxima sesión, puedes hacerlo desde tu portal o a través del siguiente enlace:\n"
                        "https://www.espacioterapeutico.net/agendar/psic.paulomora"
                    )
                    msg_stage = 'cierre'
                else:
                    tmpl_msg = get_tmpl('msg_reagendamiento') or "Hola {nombre}, notamos que no pudimos realizar tu sesión agendada para el *{fecha}*. Te invitamos a agendar un nuevo espacio."
                    msg_stage = 'reagendamiento'
            else:
                # Auto-detect fallback
                if cita['fecha'] == today_str:
                    if cita['confirmada'] == 1:
                        tmpl_msg = cfg_rows.get('msg_recordatorio') or "Hola {nombre}, te recordamos que HOY tienes tu cita agendada a las {hora} en modalidad {modalidad}. ¡Nos vemos pronto!"
                        msg_stage = 'recordatorio'
                    else:
                        tmpl_msg = cfg_rows.get('msg_confirmacion') or "Hola {nombre}, te escribimos para confirmar tu próxima sesión agendada para HOY a las *{hora}* en modalidad *{modalidad}*.\n\nPor favor responde:\n✅ *SI* para confirmar tu asistencia\n❌ *NO* para cancelar\n\n¡Gracias!"
                        msg_stage = 'confirmacion'
                elif cita['fecha'] > today_str:
                    if cita['confirmada'] == 1:
                        tmpl_msg = cfg_rows.get('msg_confirmacion_ok') or "¡Excelente! ✅ Tu cita ha sido confirmada exitosamente. Nos vemos pronto en Espacio Terapéutico."
                        msg_stage = 'confirmacion_ok'
                    else:
                        tmpl_msg = cfg_rows.get('msg_confirmacion') or "Hola {nombre}, te escribimos para confirmar tu próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\nPor favor responde:\n✅ *SI* para confirmar tu asistencia\n❌ *NO* para cancelar\n\n¡Gracias!"
                        msg_stage = 'confirmacion'
                else:
                    tmpl_msg = cfg_rows.get('msg_reagendamiento') or "Hola {nombre}, notamos que no pudimos realizar tu sesión agendada para el *{fecha}*. Te invitamos a agendar un nuevo espacio ingresando a nuestra plataforma o respondiendo a este mensaje."
                    msg_stage = 'reagendamiento'

            
            mensaje_texto = format_whatsapp_message(tmpl_msg, patient_dict, cita_dict, psicologo_data)
            
            # Si es confirmación y la plantilla no incluye el link explícitamente, lo añadimos
            if msg_stage == 'confirmacion' and '{link_confirmacion}' not in tmpl_msg:
                mensaje_texto += f"\n\n📍 *Gestiona tu cita aquí:*\n{link_confirmacion}"

            
            from routes_herramientas import clean_phone_number
            clean_phone = clean_phone_number(phone)
            res_wa = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': mensaje_texto}, timeout=45, user_id=psych_id)

            if res_wa and res_wa.status_code == 200:
                if msg_stage == 'confirmacion':
                    cursor.execute("UPDATE agenda_finanzas SET confirmacion_enviada_wa = 1 WHERE id = ?", (appt_id,))
                elif msg_stage == 'confirmacion_ok':
                    # Only mark as acknowledged, not strictly necessary but helpful if they want an 'enviado' status
                    pass
                elif msg_stage == 'recordatorio':
                    cursor.execute("UPDATE agenda_finanzas SET recordatorio_enviado_wa = 1 WHERE id = ?", (appt_id,))
                elif msg_stage == 'reagendamiento':
                    cursor.execute("UPDATE agenda_finanzas SET reagendamiento_enviado_wa = 1 WHERE id = ?", (appt_id,))
                elif msg_stage == 'cierre':
                    try:
                        cursor.execute("UPDATE agenda_finanzas SET cierre_enviado_wa = 1 WHERE id = ?", (appt_id,))
                    except:
                        pass
                db.commit()
                p2_sent = _notify_couple_second_partner_wa(cursor, appt_id, tmpl_msg, cita_dict, psicologo_data, link_confirmacion, msg_stage, psych_id)
                extra_msg = ' (y a su pareja)' if p2_sent else ''
                return jsonify({'success': True, 'message': f'Mensaje enviado con éxito a {cita["pat_nombres"]}{extra_msg}'})
            else:
                err_text = 'Error enviando por WhatsApp microservicio'
                try: err_text = res_wa.json().get('error', res_wa.text)
                except: pass
                return jsonify({'error': err_text}), 500

    except Exception as e:
        return jsonify({'error': f'Error procesando envío individual: {str(e)}'}), 500

@notificaciones_bp.route('/api/whatsapp/diagnostico', methods=['GET'])
@login_required
def whatsapp_diagnostico():
    """Endpoint de diagnóstico para verificar la cadena completa de envío de WhatsApp."""
    import traceback
    from datetime import datetime, timedelta
    results = {}

    # 1. Verificar conectividad con Render
    try:
        import requests
        render_url = WHATSAPP_SERVICE_URL.rstrip('/')
        results['render_url'] = render_url
        r = requests.get(f"{render_url}/status", params={'user_id': '1'}, timeout=10)
        results['render_status_code'] = r.status_code
        try:
            results['render_response'] = r.json()
        except:
            results['render_response'] = r.text[:500]
    except Exception as e:
        results['render_error'] = str(e)
        results['render_traceback'] = traceback.format_exc()

    # 2. Verificar hora del servidor
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_local = datetime.now(tz)
    except:
        now_local = datetime.utcnow() - timedelta(hours=4)

    results['server_time_utc'] = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    results['server_time_local'] = now_local.strftime('%Y-%m-%d %H:%M:%S')
    results['current_hour'] = now_local.hour
    results['cron_activo'] = 8 <= now_local.hour < 22

    today_str = now_local.strftime('%Y-%m-%d')
    future_3days_str = (now_local + timedelta(days=3)).strftime('%Y-%m-%d')

    # 3. Verificar citas pendientes
    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT af.id, af.fecha, af.hora, af.tipo_consulta, af.confirmada,
               COALESCE(af.confirmacion_enviada_wa, 0) as conf_wa,
               p.nombres, p.apellidos, p.telefono, p.psicologo_id
        FROM agenda_finanzas af
        JOIN pacientes p ON af.paciente_id = p.id
        WHERE af.fecha >= ? AND af.fecha <= ?
          AND COALESCE(af.estado_pago, '') NOT LIKE 'Cancelada%'
        ORDER BY af.fecha, af.hora
    """, (today_str, future_3days_str))
    rows = cursor.fetchall()

    citas_eval = []
    for r in rows:
        try:
            cita_dt = datetime.strptime(f"{r['fecha']} {r['hora']}", "%Y-%m-%d %H:%M")
            diff_hours = (cita_dt - now_local.replace(tzinfo=None)).total_seconds() / 3600.0
            dia_previo = (cita_dt.date() - timedelta(days=1)).strftime('%Y-%m-%d')
        except:
            diff_hours = -1
            dia_previo = '?'

        paso_8am = (today_str >= dia_previo) and (now_local.hour >= 8)
        ultima_hora = (0 < diff_hours < 24)

        citas_eval.append({
            'id': r['id'],
            'paciente': f"{r['nombres']} {r['apellidos']}",
            'telefono': r['telefono'],
            'fecha': r['fecha'],
            'hora': r['hora'],
            'confirmada': r['confirmada'],
            'conf_wa_enviada': r['conf_wa'],
            'diff_hours': round(diff_hours, 1),
            'dia_previo': dia_previo,
            'paso_8am_dia_previo': paso_8am,
            'es_ultima_hora': ultima_hora,
            'deberia_enviarse': (paso_8am or ultima_hora) and r['conf_wa'] == 0 and r['confirmada'] == 0,
            'razon_no_envio': (
                'Ya enviada (conf_wa=1)' if r['conf_wa'] == 1 else
                'Ya confirmada' if r['confirmada'] == 1 else
                'No cumple condiciones de tiempo' if not (paso_8am or ultima_hora) else
                'LISTA PARA ENVIAR'
            )
        })

    results['citas_evaluadas'] = citas_eval
    results['total_citas'] = len(citas_eval)
    results['pendientes_envio'] = sum(1 for c in citas_eval if c['deberia_enviarse'])

    return jsonify(results)






@notificaciones_bp.route('/api/whatsapp/queue-status', methods=['GET'])
@login_required
def get_whatsapp_queue_status():
    psic_id = get_psicologo_id_filter()
    db = get_db()
    cursor = db.cursor()

    # Garantizar creación automática de columnas en SQLite
    try:
        cursor.execute("PRAGMA table_info(agenda_finanzas)")
        cols_fin = [r[1] for r in cursor.fetchall()]
        if 'reagendamiento_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN reagendamiento_enviado_wa INTEGER DEFAULT 0")
        if 'confirmacion_enviada_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN confirmacion_enviada_wa INTEGER DEFAULT 0")
        if 'recordatorio_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN recordatorio_enviado_wa INTEGER DEFAULT 0")
        if 'cierre_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN cierre_enviado_wa INTEGER DEFAULT 0")
        db.commit()
    except Exception as ex_col:
        print("Aviso al migrar columnas de cola de WhatsApp en agenda_finanzas:", ex_col)

    try:
        cursor.execute("PRAGMA table_info(citas)")
        cols_citas = [r[1] for r in cursor.fetchall()]
        if cols_citas:
            if 'reagendamiento_enviado_wa' not in cols_citas:
                cursor.execute("ALTER TABLE citas ADD COLUMN reagendamiento_enviado_wa INTEGER DEFAULT 0")
            if 'confirmacion_enviada_wa' not in cols_citas:
                cursor.execute("ALTER TABLE citas ADD COLUMN confirmacion_enviada_wa INTEGER DEFAULT 0")
            if 'recordatorio_enviado_wa' not in cols_citas:
                cursor.execute("ALTER TABLE citas ADD COLUMN recordatorio_enviado_wa INTEGER DEFAULT 0")
            db.commit()
    except Exception as ex_col:
        print("Aviso al migrar columnas de cola de WhatsApp:", ex_col)

    from datetime import datetime, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_local = datetime.now(tz)
    except Exception:
        now_local = datetime.utcnow() - timedelta(hours=4)

    today_str = now_local.strftime('%Y-%m-%d')
    yesterday_str = (now_local - timedelta(days=1)).strftime('%Y-%m-%d')
    tomorrow_str = (now_local + timedelta(days=1)).strftime('%Y-%m-%d')

    queue = []
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='citas'")
        has_citas_table = cursor.fetchone() is not None
        if has_citas_table:
            join_clause = "LEFT JOIN citas c ON c.paciente_id = p.id AND c.fecha = af.fecha"
            estado_col = "COALESCE(c.estado, 'Agendada') as estado_cita"
        else:
            join_clause = ""
            estado_col = "'Agendada' as estado_cita"

        user_id = session.get('user_id', 1)
        if user_id == 1:
            sql = f"""
                SELECT af.id, af.fecha, af.hora, af.hora_paciente, af.tipo_consulta, af.confirmada, af.estado_pago,
                       COALESCE(af.confirmacion_enviada_wa, 0) as confirmacion_enviada,
                       COALESCE(af.recordatorio_enviado_wa, 0) as recordatorio_enviado,
                       COALESCE(af.reagendamiento_enviado_wa, 0) as reagendamiento_enviado,
                       COALESCE(af.cierre_enviado_wa, 0) as cierre_enviado_wa,
                       {estado_col},
                       p.id as paciente_id, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.zona_horaria as pat_zona_horaria
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                {join_clause}
                WHERE (p.psicologo_id = 1 OR p.psicologo_id IS NULL) AND af.fecha >= ? AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
                ORDER BY af.fecha ASC, af.hora ASC
                LIMIT 500
            """
            cursor.execute(sql, (yesterday_str,))
        else:
            sql = f"""
                SELECT af.id, af.fecha, af.hora, af.hora_paciente, af.tipo_consulta, af.confirmada, af.estado_pago,
                       COALESCE(af.confirmacion_enviada_wa, 0) as confirmacion_enviada,
                       COALESCE(af.recordatorio_enviado_wa, 0) as recordatorio_enviado,
                       COALESCE(af.reagendamiento_enviado_wa, 0) as reagendamiento_enviado,
                       COALESCE(af.cierre_enviado_wa, 0) as cierre_enviado_wa,
                       {estado_col},
                       p.id as paciente_id, p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.zona_horaria as pat_zona_horaria
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                {join_clause}
                WHERE p.psicologo_id = ? AND af.fecha >= ? AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
                ORDER BY af.fecha ASC, af.hora ASC
                LIMIT 500
            """
            cursor.execute(sql, (user_id, yesterday_str))
        
        rows = cursor.fetchall()

        from routes_agenda import convert_time_vet_to_tz
        from routes_pacientes import get_confirmation_trigger_datetime

        cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (user_id,))
        u_cfg_row = cursor.fetchone()
        u_cfg = {}
        if u_cfg_row and u_cfg_row[0]:
            try: u_cfg = json.loads(u_cfg_row[0])
            except: pass
        q_conf_tipo = u_cfg.get('alerta_confirmacion_tipo') or 'previo'
        q_conf_val = u_cfg.get('alerta_confirmacion_valor')
        if q_conf_val is None:
            q_conf_val = '08:00' if q_conf_tipo in ('previo', 'dia_previo', 'mismo_dia') else u_cfg.get('alerta_confirmacion', 24)

        for raw_r in rows:
            r = dict(raw_r)
            fecha_cita = r['fecha']
            hora_cita = r['hora']
            pat_name = f"{r['pat_nombres']} {r['pat_apellidos']}"
            phone = r['pat_telefono'] or ''
            estado_c = r['estado_cita']
            estado_p = str(r['estado_pago'] or '')
            is_confirmada = (r['confirmada'] == 1 or estado_c == 'Confirmada')
            is_cancelada = (estado_c == 'Cancelada' or 'Cancelada' in estado_p or estado_p == 'Reprogramada')
            is_stopped_manual = (r['confirmacion_enviada'] == -1 or r['recordatorio_enviado'] == -1 or r['reagendamiento_enviado'] == -1)

            is_past = fecha_cita < today_str
            is_today = fecha_cita == today_str
            is_tomorrow = fecha_cita == tomorrow_str
            is_future = fecha_cita > today_str

            hora_paciente_calc = r.get('hora_paciente')
            if not hora_paciente_calc or hora_paciente_calc == '00:00':
                hora_paciente_calc = convert_time_vet_to_tz(fecha_cita, hora_cita, r.get('pat_zona_horaria'))
            hora_display = hora_paciente_calc or hora_cita

            base_item = {
                'cita_id': r['id'],
                'paciente_nombre': pat_name,
                'telefono': phone,
                'fecha': fecha_cita,
                'hora': hora_display,
                'hora_paciente': hora_display,
                'tipo_consulta': r['tipo_consulta'] or 'Presencial',
            }

            # TOKEN 1: Confirmacion
            if not is_past:
                q_trigger_dt = get_confirmation_trigger_datetime(fecha_cita, hora_cita, q_conf_tipo, q_conf_val)
                now_naive_q = now_local.replace(tzinfo=None)
                ya_toca_enviar = (now_naive_q >= q_trigger_dt)

                if r['confirmacion_enviada'] == 1:
                    lbl = 'Enviado ✅ (Respondido Sí)' if is_confirmada else ('Enviado ⚠️ (Respondido No)' if is_cancelada else 'Enviado 🚀 (Esperando Respuesta)')
                    status = 'confirmado' if is_confirmada else 'enviado_conf'
                elif r['confirmacion_enviada'] == -1:
                    lbl = '🛑 Detenido Manualmente'
                    status = 'detenido_manual'
                elif is_cancelada:
                    lbl = '❌ Cancelado'
                    status = 'cancelado'
                elif ya_toca_enviar:
                    lbl = '📥 En Cola (Envío Inmediato)'
                    status = 'en_cola_conf'
                else:
                    hora_disp_fmt = q_trigger_dt.strftime('%d/%m a las %I:%M %p')
                    lbl = f'⏳ Programado ({hora_disp_fmt})'
                    status = 'esperando_fecha'
                queue.append({**base_item, 'token_name': 'Fase 1: Confirmación', 'pipeline_status': status, 'pipeline_label': lbl, 'can_cancel': status in ('en_cola_conf', 'esperando_fecha'), 'token_type': 'confirmacion', 'priority': 1})
            
            # TOKEN 2: Respuesta Automatica
            if r['confirmacion_enviada'] == 1 or is_confirmada or is_cancelada:
                if is_confirmada:
                    lbl = 'Enviado ✅ (Agradecimiento)'
                    status = 'enviado'
                elif is_cancelada:
                    lbl = 'Enviado ❌ (Aviso Cancelación)'
                    status = 'cancelado'
                else:
                    lbl = '⏳ Pendiente (Esperando respuesta)'
                    status = 'esperando'
                if not is_past or status != 'esperando':
                    queue.append({**base_item, 'token_name': 'Respuesta Automática', 'pipeline_status': status, 'pipeline_label': lbl, 'can_cancel': False, 'token_type': 'confirmacion_ok', 'priority': 2})

            # TOKEN 3: Recordatorio Pre-Sesión
            if not is_cancelada:
                if r['recordatorio_enviado'] == 1:
                    lbl = 'Enviado ✅'
                    status = 'enviado_rec'
                elif r['recordatorio_enviado'] == -1:
                    lbl = '🛑 Detenido Manualmente'
                    status = 'detenido_manual'
                elif is_past:
                    lbl = '⚠️ No Enviado (Cita Pasada)'
                    status = 'cancelado'
                elif is_confirmada:
                    lbl = '📥 En Cola (Recordatorio Pre-Sesión)'
                    status = 'en_cola'
                else:
                    lbl = '⏳ Esperando Confirmación'
                    status = 'esperando'
                if not is_past or r['recordatorio_enviado'] == 1:
                    queue.append({**base_item, 'token_name': 'Fase 2: Recordatorio', 'pipeline_status': status, 'pipeline_label': lbl, 'can_cancel': status == 'en_cola', 'token_type': 'recordatorio', 'priority': 3})

            # TOKEN 4: Cierre / Reagendamiento
            if r.get('cierre_enviado_wa') == 1:
                lbl = 'Enviado ✅ (Mensaje de Cierre)'
                status = 'completada'
            elif r['reagendamiento_enviado'] == 1:
                lbl = 'Enviado 🔄 (Reagendamiento)'
                status = 'reagendar_enviado'
            elif r.get('cierre_enviado_wa') == -1 or r['reagendamiento_enviado'] == -1:
                lbl = '🛑 Detenido Manualmente'
                status = 'detenido_manual'
            elif is_cancelada:
                lbl = '❌ Cancelada (No aplica)'
                status = 'cancelado'
            elif is_past or is_today:
                if is_confirmada:
                    lbl = '📥 En Cola (Cierre Post-sesión)'
                    status = 'en_cola_reagendar'
                else:
                    lbl = '📥 En Cola (Reagendamiento)'
                    status = 'en_cola_reagendar'
            else:
                lbl = '⏳ Programado (Fin de día)'
                status = 'esperando_fecha'
            
            if not is_past or r.get('cierre_enviado_wa') in (1, -1) or r['reagendamiento_enviado'] in (1, -1):
                if is_past and fecha_cita < (now_local - timedelta(days=2)).strftime('%Y-%m-%d') and r.get('cierre_enviado_wa') == 0 and r['reagendamiento_enviado'] == 0:
                    pass
                else:
                    queue.append({**base_item, 'token_name': 'Fase 3: Cierre/Reagend.', 'pipeline_status': status, 'pipeline_label': lbl, 'can_cancel': status == 'en_cola_reagendar', 'token_type': 'cierre', 'priority': 4})

        # Incluir también recordatorios de herramientas terapéuticas programados
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS cola_recordatorios_herramientas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    psicologo_id INTEGER NOT NULL,
                    paciente_id INTEGER NOT NULL,
                    herramienta_tipo TEXT NOT NULL,
                    fecha_programada DATE NOT NULL,
                    hora_programada TEXT DEFAULT '20:00',
                    estado TEXT DEFAULT 'programado',
                    enviado INTEGER DEFAULT 0,
                    fecha_envio DATETIME NULL,
                    token_id INTEGER NULL,
                    pausado INTEGER DEFAULT 0,
                    fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(paciente_id, herramienta_tipo, fecha_programada)
                )
            """)
            
            if user_id == 1:
                tool_sql = """
                    SELECT c.id, c.paciente_id, c.herramienta_tipo, c.fecha_programada, c.hora_programada,
                           c.estado, c.enviado, c.pausado, c.token_id,
                           p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono,
                           t.token
                    FROM cola_recordatorios_herramientas c
                    JOIN pacientes p ON c.paciente_id = p.id
                    LEFT JOIN tokens_herramientas t ON c.token_id = t.id
                    WHERE (p.psicologo_id = 1 OR p.psicologo_id IS NULL) AND c.fecha_programada >= ?
                    ORDER BY c.fecha_programada ASC, c.hora_programada ASC
                    LIMIT 200
                """
                cursor.execute(tool_sql, (yesterday_str,))
            else:
                tool_sql = """
                    SELECT c.id, c.paciente_id, c.herramienta_tipo, c.fecha_programada, c.hora_programada,
                           c.estado, c.enviado, c.pausado, c.token_id,
                           p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono,
                           t.token
                    FROM cola_recordatorios_herramientas c
                    JOIN pacientes p ON c.paciente_id = p.id
                    LEFT JOIN tokens_herramientas t ON c.token_id = t.id
                    WHERE p.psicologo_id = ? AND c.fecha_programada >= ?
                    ORDER BY c.fecha_programada ASC, c.hora_programada ASC
                    LIMIT 200
                """
                cursor.execute(tool_sql, (user_id, yesterday_str))
                
            tool_rows = cursor.fetchall()

            host_url = get_public_base_url()
            tool_names_map = {
                'mood_tracker': 'Mood Tracker',
                'sueno': 'Higiene del Sueño',
                'ansiedad': 'Diario de Ansiedad',
                'sobriedad': 'Registro de Consumo',
                'pantalla': 'Consumo de Pantallas',
                'adherencia': 'Adherencia Medicación',
                'activacion': 'Activación Conductual',
                'ingesta': 'Alimentos y Apetito',
                'cognitivo': 'Registro Cognitivo'
            }

            for tr in tool_rows:
                pat_name = f"{tr['pat_nombres']} {tr['pat_apellidos']}"
                phone = tr['pat_telefono'] or ''
                h_tipo = tr['herramienta_tipo']
                tok = tr['token']

                if h_tipo.startswith('pizarra'):
                    recurso_id = tr.get('token_id')
                    if not recurso_id and '_' in h_tipo:
                        try: recurso_id = int(h_tipo.split('_')[1])
                        except: pass
                    cursor.execute("SELECT titulo, token_compartido FROM paciente_recursos WHERE id = ?", (recurso_id,))
                    rec_row = cursor.fetchone()
                    if rec_row and rec_row['token_compartido']:
                        tok = rec_row['token_compartido']
                        h_nombre = rec_row['titulo'] or 'Pizarra de Trabajo'
                        link_tool = f"{host_url}/pizarra/compartida/{tok}"
                    else:
                        h_nombre = 'Pizarra Terapéutica'
                        link_tool = f"{host_url}/portal/paciente"
                else:
                    h_nombre = tool_names_map.get(h_tipo, 'Herramienta Terapéutica')
                    if not tok:
                        cursor.execute("SELECT token FROM tokens_herramientas WHERE paciente_id = ? AND herramienta_tipo = ? ORDER BY id DESC LIMIT 1", (tr['paciente_id'], h_tipo))
                        t_row = cursor.fetchone()
                        if t_row:
                            tok = t_row['token']
                    link_tool = f"{host_url}/herramienta/directa?token={tok}" if tok else ""
                
                st = tr['estado']
                pausado = tr['pausado']
                
                if st == 'cancelado' or pausado == 1:
                    pipeline_status = 'detenido_manual'
                    pipeline_label = '🛑 Recordatorio Pausado'
                    priority = 6
                    can_cancel = False
                elif st == 'completado' or tr['enviado'] == 1:
                    pipeline_status = 'completado'
                    pipeline_label = '🚀 Recordatorio Enviado'
                    priority = 4
                    can_cancel = False
                else:
                    pipeline_status = 'en_cola'
                    hora_disp = tr['hora_programada'] or '20:00'
                    if h_tipo.startswith('pizarra'):
                        pipeline_label = f'📋 Pizarra: {h_nombre} ({hora_disp})'
                    elif hora_disp == '08:00':
                        pipeline_label = '⏳ Recordatorio Sueño (08:00 AM)'
                    else:
                        pipeline_label = '⏳ Recordatorio Herramienta (08:00 PM)'
                    priority = 1
                    can_cancel = True

                # Ocultar del historial si es de un día anterior a hoy y ya está en estado final
                if tr['fecha_programada'] < today_str and (pipeline_status in ['detenido_manual', 'completado']):
                    continue

                queue.append({
                    'cita_id': f"tool_{tr['id']}",
                    'paciente_nombre': pat_name,
                    'telefono': phone,
                    'fecha': tr['fecha_programada'],
                    'hora': tr['hora_programada'] or '20:00',
                    'tipo_consulta': f"🛠️ Herramienta: {h_nombre}",
                    'pipeline_status': pipeline_status,
                    'pipeline_label': pipeline_label,
                    'priority': priority,
                    'can_cancel': can_cancel,
                    'token': tok,
                    'link': link_tool
                })
        except Exception as _tool_err:
            print("Aviso al consultar cola de herramientas en queue-status:", _tool_err)

        def get_state_weight(st):
            if st.startswith('en_cola'): return 1
            if st.startswith('esperando'): return 2
            return 3

        queue.sort(key=lambda x: (
            get_state_weight(x['pipeline_status']),
            str(x['fecha']),
            str(x['hora']),
            x.get('priority', 99)
        ))
    except Exception as e_q:
        import traceback
        print("Error en consulta de cola de WhatsApp:", e_q)
        traceback.print_exc()
        return jsonify({'queue': queue, 'debug_error': str(e_q)})

    return jsonify({'queue': queue})


@notificaciones_bp.route('/api/whatsapp/monitoring/tokens', methods=['GET'])
@login_required
def get_whatsapp_tokens_history():
    role = session.get('role', '')
    user_id = session.get('user_id')
    username = (session.get('username') or '').lower()
    is_superadmin = (role in ['admin', 'superadmin']) or (user_id == 1) or (username == 'pamoraro')
    if not is_superadmin:
        return jsonify({'error': 'Acceso no autorizado. Función exclusiva para monitoreo de administración.'}), 403

    import math
    page = int(request.args.get('page', 1))
    limit = int(request.args.get('limit', 10))
    tipo_filtro = request.args.get('tipo', 'todos').strip().lower()
    search = request.args.get('q', '').strip()

    base_url = get_public_base_url()

    tool_names = {
        'mood': 'Mood Tracker (Registro de Ánimo)',
        'mood_tracker': 'Mood Tracker (Registro de Ánimo)',
        'sueno': 'Higiene del Sueño (Registro)',
        'ansiedad': 'Registro de Ansiedad',
        'gratitud': 'Diario de Gratitud',
        'pantalla': 'Tiempo en Pantalla',
        'autocuidado': 'Plan de Autocuidado',
        'sobriedad': 'Contador de Sobriedad',
        'pensamientos': 'Registro de Pensamientos',
        'metas': 'Seguimiento de Metas',
        'adherencia': 'Adherencia a Medicación',
        'activacion': 'Activación Conductual',
        'ingesta': 'Alimentos y Apetito',
        'cognitivo': 'Registro Cognitivo'
    }

    db = get_db()
    cursor = db.cursor()
    items = []

    # Filtrar estrictamente por el psicólogo activo (Paulo Mora) para no mostrar pacientes de otros terapeutas
    psic_owner_id = user_id if (user_id and username != 'pamoraro') else 1

    # 1. HERRAMIENTAS TERAPÉUTICAS
    if tipo_filtro in ('todos', 'herramienta'):
        try:
            cursor.execute("""
                SELECT 
                    'herramienta' as tipo,
                    th.id,
                    th.token,
                    th.herramienta_tipo,
                    th.paciente_id,
                    COALESCE(p.nombres, '') || ' ' || COALESCE(p.apellidos, '') as paciente_nombre,
                    COALESCE(p.telefono, '') as paciente_telefono,
                    th.usado,
                    th.fecha_completado,
                    crh.enviado,
                    crh.fecha_envio,
                    crh.hora_programada,
                    COALESCE(crh.fecha_envio, th.fecha_registro, th.fecha_programada, '') as fecha_registro_envio
                FROM tokens_herramientas th
                LEFT JOIN cola_recordatorios_herramientas crh ON crh.token_id = th.id
                LEFT JOIN pacientes p ON th.paciente_id = p.id
                WHERE (th.psicologo_id = ? OR (th.psicologo_id IS NULL AND (p.psicologo_id = ? OR p.psicologo_id IS NULL)))
            """, (psic_owner_id, psic_owner_id))
            for r in cursor.fetchall():
                htipo = (r['herramienta_tipo'] or 'herramienta').lower()
                nombre_item = tool_names.get(htipo, f"Herramienta: {htipo.capitalize()}")
                link = f"{base_url}/herramienta/directa?token={r['token']}"

                if r['usado']:
                    estado = 'Respondido / Usado'
                    estado_badge = 'success'
                elif r['enviado']:
                    estado = 'Enviado por WhatsApp'
                    estado_badge = 'info'
                elif r['enviado'] == 0:
                    estado = 'Pendiente de Envío'
                    estado_badge = 'warning'
                else:
                    estado = 'Generado'
                    estado_badge = 'secondary'

                items.append({
                    'tipo': 'herramienta',
                    'tipo_label': 'Herramienta Terapéutica',
                    'id': r['id'],
                    'token': r['token'],
                    'nombre_item': nombre_item,
                    'paciente_nombre': r['paciente_nombre'].strip() or 'Sin Nombre',
                    'paciente_telefono': r['paciente_telefono'] or '',
                    'link': link,
                    'fecha_envio': r['fecha_registro_envio'] or '-',
                    'estado': estado,
                    'estado_badge': estado_badge
                })
        except Exception as ex_th:
            print("Aviso al consultar tokens_herramientas:", ex_th)

    # 2. TESTS PSICOLÓGICOS
    if tipo_filtro in ('todos', 'test'):
        try:
            cursor.execute("""
                SELECT 
                    'test' as tipo,
                    ta.id,
                    ta.uuid_token as token,
                    ta.test_code,
                    COALESCE(td.nombre, ta.test_code) as test_nombre,
                    ta.patient_id as paciente_id,
                    COALESCE(p.nombres, '') || ' ' || COALESCE(p.apellidos, '') as paciente_nombre,
                    COALESCE(p.telefono, '') as paciente_telefono,
                    ta.estado,
                    ta.fecha_asignacion as fecha_registro_envio,
                    ta.fecha_completado
                FROM test_asignaciones ta
                LEFT JOIN tests_definiciones td ON ta.test_code = td.code
                LEFT JOIN pacientes p ON ta.patient_id = p.id
                WHERE (ta.user_id = ? OR (ta.user_id IS NULL AND (p.psicologo_id = ? OR p.psicologo_id IS NULL)))
            """, (psic_owner_id, psic_owner_id))
            for r in cursor.fetchall():
                test_title = r['test_nombre'] if r['test_nombre'] else f"Test {r['test_code']}"
                link = f"{base_url}/evaluacion/{r['token']}"

                if (r['estado'] or '').lower() == 'completado':
                    estado = 'Completado'
                    estado_badge = 'success'
                else:
                    estado = 'Pendiente'
                    estado_badge = 'warning'

                items.append({
                    'tipo': 'test',
                    'tipo_label': 'Test Psicológico',
                    'id': r['id'],
                    'token': r['token'],
                    'nombre_item': f"{r['test_code']} - {test_title}",
                    'paciente_nombre': r['paciente_nombre'].strip() or 'Sin Nombre',
                    'paciente_telefono': r['paciente_telefono'] or '',
                    'link': link,
                    'fecha_envio': r['fecha_registro_envio'] or '-',
                    'estado': estado,
                    'estado_badge': estado_badge
                })
        except Exception as ex_ta:
            print("Aviso al consultar test_asignaciones:", ex_ta)

    # 3. CITAS AGENDADAS
    if tipo_filtro in ('todos', 'cita'):
        try:
            cursor.execute("""
                SELECT 
                    'cita' as tipo,
                    af.id,
                    af.token_confirmacion as token,
                    af.fecha,
                    af.hora,
                    af.confirmada,
                    af.confirmacion_enviada_wa,
                    af.paciente_id,
                    COALESCE(p.nombres, '') || ' ' || COALESCE(p.apellidos, '') as paciente_nombre,
                    COALESCE(p.telefono, '') as paciente_telefono,
                    af.fecha || ' ' || COALESCE(af.hora, '') as fecha_registro_envio
                FROM agenda_finanzas af
                LEFT JOIN pacientes p ON af.paciente_id = p.id
                WHERE af.token_confirmacion IS NOT NULL AND af.token_confirmacion != ''
                  AND (p.psicologo_id = ? OR af.creado_por_user_id = ? OR (p.psicologo_id IS NULL AND (af.creado_por_user_id IS NULL OR af.creado_por_user_id = ?)))
            """, (psic_owner_id, psic_owner_id, psic_owner_id))
            for r in cursor.fetchall():
                link = f"{base_url}/cita/confirmar/{r['token']}"
                hora_str = f" {r['hora']}" if r['hora'] else ""
                nombre_item = f"Confirmación de Cita ({r['fecha']}{hora_str})"

                if r['confirmada'] == 1:
                    estado = 'Confirmada'
                    estado_badge = 'success'
                elif r['confirmada'] == -1:
                    estado = 'Cancelada'
                    estado_badge = 'danger'
                elif r['confirmacion_enviada_wa'] == 1:
                    estado = 'Enviado por WhatsApp'
                    estado_badge = 'info'
                else:
                    estado = 'Pendiente'
                    estado_badge = 'warning'

                items.append({
                    'tipo': 'cita',
                    'tipo_label': 'Confirmación de Cita',
                    'id': r['id'],
                    'token': r['token'],
                    'nombre_item': nombre_item,
                    'paciente_nombre': r['paciente_nombre'].strip() or 'Sin Nombre',
                    'paciente_telefono': r['paciente_telefono'] or '',
                    'link': link,
                    'fecha_envio': r['fecha_registro_envio'] or '-',
                    'estado': estado,
                    'estado_badge': estado_badge
                })
        except Exception as ex_af:
            print("Aviso al consultar agenda_finanzas tokens:", ex_af)

    # 4. RECURSOS Y PIZARRAS TERAPÉUTICAS
    if tipo_filtro in ('todos', 'recurso'):
        try:
            cursor.execute("""
                SELECT 
                    'recurso' as tipo,
                    pr.id,
                    pr.token_compartido as token,
                    pr.titulo,
                    pr.paciente_id,
                    COALESCE(p.nombres, '') || ' ' || COALESCE(p.apellidos, '') as paciente_nombre,
                    COALESCE(p.telefono, '') as paciente_telefono,
                    crh.enviado,
                    crh.estado as cola_estado,
                    crh.fecha_envio,
                    COALESCE(crh.fecha_envio, pr.fecha_ultima_edicion, pr.fecha_creacion, '') as fecha_registro_envio
                FROM paciente_recursos pr
                LEFT JOIN pacientes p ON pr.paciente_id = p.id
                LEFT JOIN cola_recordatorios_herramientas crh ON crh.paciente_id = pr.paciente_id AND crh.herramienta_tipo = ('pizarra_' || pr.id)
                WHERE pr.token_compartido IS NOT NULL AND TRIM(pr.token_compartido) != ''
                  AND (pr.psicologo_id = ? OR (p.psicologo_id = ? OR p.psicologo_id IS NULL))
            """, (psic_owner_id, psic_owner_id))
            for r in cursor.fetchall():
                link = f"{base_url}/pizarra/compartida/{r['token']}"
                nombre_item = f"Recurso: {r['titulo'] or 'Pizarra Terapéutica'}"

                if r['enviado'] == 1 and r['cola_estado'] == 'enviado_app':
                    estado = 'Enviado por App (Push)'
                    estado_badge = 'success'
                elif r['enviado'] == 1:
                    estado = 'Enviado por WhatsApp'
                    estado_badge = 'info'
                elif r['enviado'] == 0:
                    estado = 'Pendiente'
                    estado_badge = 'warning'
                else:
                    estado = 'Enviado por WhatsApp' if r['fecha_envio'] else 'Activo'
                    estado_badge = 'info' if r['fecha_envio'] else 'secondary'

                items.append({
                    'tipo': 'recurso',
                    'tipo_label': 'Recurso / Pizarra',
                    'id': r['id'],
                    'token': r['token'],
                    'nombre_item': nombre_item,
                    'paciente_nombre': r['paciente_nombre'].strip() or 'Sin Nombre',
                    'paciente_telefono': r['paciente_telefono'] or '',
                    'link': link,
                    'fecha_envio': r['fecha_registro_envio'] or '-',
                    'estado': estado,
                    'estado_badge': estado_badge
                })
        except Exception as ex_pr:
            print("Aviso al consultar paciente_recursos tokens:", ex_pr)

    # Filtro de búsqueda
    if search:
        s_lower = search.lower()
        items = [
            it for it in items
            if s_lower in it['paciente_nombre'].lower()
            or s_lower in it['paciente_telefono'].lower()
            or s_lower in it['nombre_item'].lower()
            or s_lower in it['token'].lower()
        ]

    # Ordenar descendente por fecha de envío / registro
    items.sort(key=lambda x: str(x['fecha_envio']), reverse=True)

    total_items = len(items)
    total_pages = math.ceil(total_items / limit) if total_items > 0 else 1

    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages

    start_idx = (page - 1) * limit
    end_idx = start_idx + limit
    paginated_items = items[start_idx:end_idx]

    return jsonify({
        'page': page,
        'limit': limit,
        'total_items': total_items,
        'total_pages': total_pages,
        'tokens': paginated_items
    })


@notificaciones_bp.route('/api/whatsapp/cancel-queue-item', methods=['POST'])
@login_required
def cancel_whatsapp_queue_item():
    data = request.json or {}
    cita_id = str(data.get('cita_id') or '')
    if not cita_id:
        return jsonify({'error': 'cita_id es obligatorio'}), 400
    db = get_db()
    cursor = db.cursor()
    
    try:
        if cita_id.startswith('tool_'):
            tool_queue_id = int(cita_id.replace('tool_', ''))
            cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'cancelado', pausado = 1 WHERE id = ?", (tool_queue_id,))
        else:
            cid = int(cita_id)
            token_type = data.get('token_type')
            
            if token_type == 'confirmacion':
                cursor.execute("UPDATE agenda_finanzas SET confirmacion_enviada_wa = -1 WHERE id = ?", (cid,))
            elif token_type == 'recordatorio':
                cursor.execute("UPDATE agenda_finanzas SET recordatorio_enviado_wa = -1 WHERE id = ?", (cid,))
            elif token_type == 'cierre':
                cursor.execute("UPDATE agenda_finanzas SET cierre_enviado_wa = -1, reagendamiento_enviado_wa = -1 WHERE id = ?", (cid,))
            elif token_type == 'reagendamiento':
                cursor.execute("UPDATE agenda_finanzas SET reagendamiento_enviado_wa = -1 WHERE id = ?", (cid,))
            else:
                cursor.execute("""
                    UPDATE agenda_finanzas
                    SET confirmacion_enviada_wa = -1, recordatorio_enviado_wa = -1, reagendamiento_enviado_wa = -1, cierre_enviado_wa = -1
                    WHERE id = ?
                """, (cid,))

            try:
                if token_type == 'confirmacion':
                    cursor.execute("UPDATE citas SET confirmacion_enviada_wa = -1 WHERE id = ?", (cid,))
                elif token_type == 'recordatorio':
                    cursor.execute("UPDATE citas SET recordatorio_enviado_wa = -1 WHERE id = ?", (cid,))
                elif token_type in ('cierre', 'reagendamiento'):
                    cursor.execute("UPDATE citas SET reagendamiento_enviado_wa = -1 WHERE id = ?", (cid,))
            except:
                pass
            
            cursor.execute("SELECT paciente_id, fecha FROM agenda_finanzas WHERE id = ?", (cid,))
            row = cursor.fetchone()
            if row:
                try:
                    cursor.execute("""
                        UPDATE cola_recordatorios_herramientas
                        SET estado = 'cancelado'
                        WHERE paciente_id = ? AND fecha_programada = ?
                    """, (row['paciente_id'], row['fecha']))
                except Exception as _ex1:
                    print("Aviso actualizando cola_recordatorios_herramientas:", _ex1)
                    
                try:
                    cursor.execute("""
                        UPDATE tokens_herramientas
                        SET usado = 2
                        WHERE paciente_id = ? AND fecha_programada = ?
                    """, (row['paciente_id'], row['fecha']))
                except Exception as _ex2:
                    print("Aviso actualizando tokens_herramientas:", _ex2)
                
        db.commit()
        return jsonify({'success': 'Envío detenido y cancelado manualmente con éxito.'})
    except Exception as e:
        return jsonify({'error': f'Error al detener envío: {str(e)}'}), 500


# --- WEBHOOK PARA RECIBIR RESPUESTAS DE PACIENTES ---
@notificaciones_bp.route('/api/whatsapp/webhook', methods=['POST'])
def whatsapp_webhook():
    """Recibe mensajes entrantes del microservicio de WhatsApp y procesa confirmaciones"""
    data = request.json or {}
    phone = data.get('phone', '')
    text = data.get('text', '').strip().lower()
    user_id = data.get('user_id', 1)
    
    if not phone or not text:
        return jsonify({'status': 'ignored', 'reason': 'missing data'}), 200

    import unicodedata, re
    text_lower = text.lower().strip()
    text_norm = unicodedata.normalize('NFD', text_lower)
    text_clean = ''.join(c for c in text_norm if unicodedata.category(c) != 'Mn')
    text_clean = re.sub(r'[^a-z0-9\s👍]', ' ', text_clean).strip()
    
    # Normalizar letras repetidas (ej. 'siiiiii' -> 'si', 'siii' -> 'si')
    text_dedup = re.sub(r'i+', 'i', text_clean)
    words_set = set(text_clean.split()) | set(text_dedup.split())

    confirm_keywords = {
        'si', 'sip', 'sii', 'siii', 'siiii', 'siiiii', 'confirmo', 'confirmar', 'confirmado', 'confirmada',
        'asistire', 'ok', 'listo', '1', 's', 'voy', 'asisto', 'seguro', 'perfecto',
        'excelente', 'correcto', 'claro', 'dale', 'ahi', 'estare', 'allí', 'estaré', '👍'
    }

    cancel_keywords = {
        'no', 'nop', 'cancelo', 'cancelar', 'cancelado', 'cancelada', 'imposible',
        'podre', 'asisto', '2'
    }

    is_confirm = any(w in words_set for w in confirm_keywords) or ('si' in text_dedup.split()) or any(k in text_clean for k in ['si', 'confirmo', 'asistire', 'ahi estare', 'allí estaré', '👍'])
    is_cancel = ('no' in words_set and 'si' not in words_set and 'sii' not in words_set and 'siii' not in words_set) or any(k in text_clean for k in ['cancelo', 'cancelar', 'no podre', 'no asisto'])

    es_afirmacion = is_confirm
    es_negacion = is_cancel


    if not (es_afirmacion or es_negacion):
        # El mensaje no es un "sí" ni un "no" claro, no hacemos nada automático
        return jsonify({'status': 'ignored', 'reason': 'not a confirmation keyword'}), 200
        
    db = get_db()
    cursor = db.cursor()
    
    # Buscar paciente por teléfono (coincidencia de los últimos 8-10 dígitos)
    short_phone = phone[-8:]
    cursor.execute("SELECT id, nombres FROM pacientes WHERE telefono LIKE ?", ('%' + short_phone + '%',))
    patients = cursor.fetchall()
    
    if not patients:
        return jsonify({'status': 'ignored', 'reason': 'patient not found'}), 200
        
    # Encontrar la cita futura más próxima sin confirmar
    from datetime import datetime, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_local = datetime.now(tz)
    except:
        now_local = datetime.utcnow() - timedelta(hours=4)
        
    today_str = now_local.strftime('%Y-%m-%d')
    patient_ids = [str(p['id']) for p in patients]
    placeholders = ','.join(['?'] * len(patient_ids))
    
    # Buscar la cita más cercana (desde hoy en adelante) que no esté confirmada ni cancelada
    cursor.execute(f"""
        SELECT af.id, af.fecha, af.hora, af.hora_paciente, af.tipo_consulta, af.confirmada, af.paciente_id,
               p.nombres as pat_nombres, p.apellidos as pat_apellidos, p.telefono as pat_telefono, p.pais as pat_pais, p.psicologo_id,
               COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
        FROM agenda_finanzas af 
        JOIN pacientes p ON af.paciente_id = p.id
        LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = 1))
        WHERE af.paciente_id IN ({placeholders}) 
          AND af.fecha >= ? 
          AND COALESCE(af.confirmada, 0) = 0
          AND COALESCE(af.estado_pago, '') NOT LIKE 'Cancelada%'
        ORDER BY af.fecha ASC, af.hora ASC LIMIT 1
    """, patient_ids + [today_str])
    
    cita = cursor.fetchone()
    
    if not cita:
        return jsonify({'status': 'ignored', 'reason': 'no pending unconfirmed appointment'}), 200

    patient_dict = {
        'nombres': cita['pat_nombres'],
        'apellidos': cita['pat_apellidos'],
        'pais': cita['pat_pais'] or ''
    }
    cita_dict = {
        'nombre': f"{cita['pat_nombres']} {cita['pat_apellidos']}".strip(),
        'fecha': cita['fecha'],
        'hora': cita.get('hora_paciente') or cita['hora'],
        'modalidad': cita['tipo_consulta'] or 'Presencial'
    }
    psicologo_data = {
        'nombres': cita['psic_nombres'],
        'apellidos': cita['psic_apellidos']
    }
    psych_id = cita['psicologo_id'] or user_id or 1
    pat_full_name = f"{cita['pat_nombres']} {cita['pat_apellidos']}".strip()
    now_str = now_local.strftime("%Y-%m-%d %H:%M:%S")
        
    if es_afirmacion:
        cursor.execute("UPDATE agenda_finanzas SET confirmada = 1 WHERE id = ?", (cita['id'],))
        db.commit()

        # 1. Actualizar estado en Google Calendar (✅)
        try:
            from routes_agenda import _update_google_calendar_status_bg
            _update_google_calendar_status_bg(cita['id'], 'confirmada')
        except Exception as _gce:
            print("Aviso actualizando Google Calendar desde webhook WhatsApp:", _gce)

        # 2. Notificación en campana para el psicólogo
        try:
            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, 'cita', '✅ Cita Confirmada', ?, ?, 0, '/#agenda')
            """, (psych_id, f"{pat_full_name} ha confirmado su asistencia por WhatsApp para la consulta del {cita['fecha']} a las {cita['hora']}.", now_str))
            db.commit()
        except Exception as _ne:
            print("Error guardando notificacion de confirmacion en BD:", _ne)

        # 3. Notificación Push (FCM / WebPush) para el psicólogo
        try:
            from app import send_webpush_notification
            send_webpush_notification(
                user_id=psych_id,
                title="✅ Cita Confirmada",
                body=f"{pat_full_name} ha confirmado su asistencia por WhatsApp para el {cita['fecha']} a las {cita['hora']}.",
                url="/?view=agenda"
            )
        except Exception as _wp_ex:
            print("Error enviando WebPush de confirmacion al psicologo:", _wp_ex)
        
        # 4. Respuesta por WhatsApp al paciente
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_confirmacion_ok'")
        row = cursor.fetchone()
        template = row['valor'] if row and row['valor'] else "¡Excelente! ✅ Tu cita ha sido confirmada exitosamente. Nos vemos pronto en Espacio Terapéutico."
        respuesta = format_whatsapp_message(template, patient_dict, cita_dict, psicologo_data)

        try:
            make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': respuesta}, timeout=10, user_id=psych_id)
        except:
            pass
        return jsonify({'status': 'confirmed', 'cita_id': cita['id']}), 200
        
    if es_negacion:
        # En caso de negación, marcamos como Cancelada
        cursor.execute("UPDATE agenda_finanzas SET estado_pago = 'Cancelada', confirmada = 0 WHERE id = ?", (cita['id'],))
        db.commit()

        # 1. Actualizar estado en Google Calendar (Cancelada)
        try:
            from routes_agenda import _update_google_calendar_status_bg
            _update_google_calendar_status_bg(cita['id'], 'cancelada')
        except Exception as _gce:
            print("Aviso actualizando Google Calendar tras cancelacion WhatsApp:", _gce)

        # 2. Notificación en campana para el psicólogo
        try:
            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, 'cita', '❌ Cita Cancelada por Consultante', ?, ?, 0, '/#agenda')
            """, (psych_id, f"{pat_full_name} ha cancelado su cita por WhatsApp para el {cita['fecha']} a las {cita['hora']}.", now_str))
            db.commit()
        except Exception as _ne:
            print("Error guardando notificacion de cancelacion en BD:", _ne)

        # 3. Notificación Push (FCM / WebPush) para el psicólogo
        try:
            from app import send_webpush_notification
            send_webpush_notification(
                user_id=psych_id,
                title="❌ Cita Cancelada",
                body=f"{pat_full_name} ha cancelado su cita por WhatsApp para el {cita['fecha']} a las {cita['hora']}.",
                url="/?view=agenda"
            )
        except Exception as _wp_ex:
            print("Error enviando WebPush de cancelacion al psicologo:", _wp_ex)

        # 4. Respuesta por WhatsApp al paciente
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_cancelacion_ok'")
        row = cursor.fetchone()
        template = row['valor'] if row and row['valor'] else "Entendido. ❌ Tu cita ha sido cancelada. Si deseas reagendar o tienes alguna duda, por favor contáctanos."
        respuesta = format_whatsapp_message(template, patient_dict, cita_dict, psicologo_data)

        try:
            make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': respuesta}, timeout=10, user_id=psych_id)
        except:
            pass
        return jsonify({'status': 'cancelled', 'cita_id': cita['id']}), 200

    return jsonify({'status': 'processed'}), 200

@notificaciones_bp.route('/api/whatsapp/broadcast', methods=['POST'])
@login_required
def whatsapp_broadcast():
    data = request.json or {}
    target = data.get('target', 'all')
    message = data.get('message', '').strip()
    
    if not message:
        return jsonify({'error': 'El mensaje no puede estar vacío.'}), 400
        
    user_id = session.get('user_id') or 1
    
    db = get_db()
    cursor = db.cursor()
    
    # Dependiendo del target, extraemos los pacientes que tengan teléfono
    if target == 'activos':
        cursor.execute("SELECT nombres, apellidos, telefono FROM pacientes WHERE telefono IS NOT NULL AND telefono != '' AND (estado = 'Activo' OR estado IS NULL)")
    elif target == 'alta':
        cursor.execute("SELECT nombres, apellidos, telefono FROM pacientes WHERE telefono IS NOT NULL AND telefono != '' AND estado = 'De Alta'")
    elif target == 'sin_historia':
        cursor.execute("SELECT nombres, apellidos, telefono FROM pacientes WHERE telefono IS NOT NULL AND telefono != '' AND (cedula = '' OR cedula IS NULL)")
    else: # 'all'
        cursor.execute("SELECT nombres, apellidos, telefono FROM pacientes WHERE telefono IS NOT NULL AND telefono != ''")
        
    patients = [dict(r) for r in cursor.fetchall()]
    
    if not patients:
        return jsonify({'error': 'No se encontraron pacientes para este filtro que tengan un número de teléfono.'}), 404
        
    # Función en segundo plano
    def broadcast_task(patients_list, msg_template, psic_id):
        import time
        from routes_herramientas import clean_phone_number
        from flask import current_app
        print(f"[BROADCAST] Iniciando envío masivo a {len(patients_list)} pacientes...", flush=True)
        for p in patients_list:
            try:
                phone = clean_phone_number(p['telefono'])
                if not phone:
                    continue
                    
                nombre = p['nombres'] or ''
                apellido = p['apellidos'] or ''
                
                # Reemplazar tags
                personal_msg = msg_template.replace('{nombre}', nombre).replace('{apellido}', apellido).replace('{Nombre}', nombre).replace('{Apellido}', apellido)
                
                # Asumiendo make_wa_http_request ya existe en este archivo o es global.
                r = make_wa_http_request('POST', '/send', json_data={'phone': phone, 'text': personal_msg}, timeout=15, user_id=psic_id)
                print(f"[BROADCAST] Enviado a {nombre} ({phone}): {r.status_code if r else 'Fallido'}")
            except Exception as e:
                print(f"[BROADCAST] Error enviando a {p.get('nombres')}: {e}")
                
            # Pausa para evitar SPAM y baneos
            time.sleep(4)
            
        print("[BROADCAST] Envío masivo completado.", flush=True)
        
    import threading
    t = threading.Thread(target=broadcast_task, args=(patients, message, user_id), daemon=True)
    t.start()
    
    return jsonify({'success': f'Difusión iniciada. El mensaje se enviará progresivamente a {len(patients)} pacientes en segundo plano.'})

@notificaciones_bp.route('/api/sessions/<int:session_id>/whatsapp-cierre', methods=['GET', 'POST'])
@login_required
def send_session_cierre_whatsapp(session_id):
    user_id = session.get('user_id')
    db = get_db()
    cursor = db.cursor()
    try:
        # 1. Obtener la sesión y datos del paciente
        cursor.execute("""
            SELECT s.*, p.nombres, p.apellidos, p.telefono, p.pais, p.psicologo_id,
                   COALESCE(u.nombres, 'Paulo') as psic_nombres, COALESCE(u.apellidos, 'Mora') as psic_apellidos
            FROM sesiones s
            JOIN pacientes p ON s.paciente_id = p.id
            LEFT JOIN usuarios u ON (p.psicologo_id = u.id OR (p.psicologo_id IS NULL AND u.id = ?))
            WHERE s.id = ?
        """, (user_id or 1, session_id))
        ses = cursor.fetchone()
        if not ses:
            return jsonify({'error': 'Evolución / Sesión no encontrada'}), 404

        ses = dict(ses)
        phone = ses.get('telefono')
        if not phone or not str(phone).strip():
            return jsonify({'error': 'El consultante no tiene teléfono registrado para enviar WhatsApp.'}), 400

        psych_id = ses.get('psicologo_id') or user_id or 1
        psicologo_data = {'nombres': ses.get('psic_nombres'), 'apellidos': ses.get('psic_apellidos')}

        # 2. Obtener hora desde agenda si existe
        hora_sesion = ''
        if ses.get('agenda_id'):
            cursor.execute("SELECT hora FROM agenda_finanzas WHERE id = ?", (ses['agenda_id'],))
            ag_row = cursor.fetchone()
            if ag_row and ag_row['hora']:
                hora_sesion = ag_row['hora']

        cita_dict = {
            'nombre': f"{ses.get('nombres', '')} {ses.get('apellidos', '')}".strip(),
            'fecha': ses.get('fecha', ''),
            'hora': hora_sesion,
            'modalidad': ses.get('modalidad') or 'Presencial',
            'tareas': (ses.get('tareas_asignadas') or '').strip()
        }
        patient_dict = {
            'nombres': ses.get('nombres', ''),
            'apellidos': ses.get('apellidos', ''),
            'pais': ses.get('pais', '') or ''
        }

        # 3. Obtener plantilla de cierre
        cursor.execute("""
            SELECT clave, valor FROM configuracion 
            WHERE clave IN ('msg_cierre', ?)
        """, (f'msg_cierre_{psych_id}',))
        cfg_rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
        tmpl_cierre = cfg_rows.get(f'msg_cierre_{psych_id}') or cfg_rows.get('msg_cierre') or (
            "Hola *{nombre}*, gracias por compartir el espacio terapéutico hoy. 🌿\n\n"
            "📌 *Tus compromisos y tareas para esta semana:*\n{tareas}\n\n"
            "Si deseas agendar tu próxima sesión, puedes hacerlo desde tu portal o a través del siguiente enlace:\n"
            "https://www.espacioterapeutico.net/agendar/psic.paulomora"
        )

        mensaje_texto = format_whatsapp_message(tmpl_cierre, patient_dict, cita_dict, psicologo_data)

        from routes_herramientas import clean_phone_number
        clean_phone = clean_phone_number(phone)
        import urllib.parse
        wa_url = f"https://wa.me/{clean_phone}?text={urllib.parse.quote(mensaje_texto)}"

        action = request.args.get('action') or (request.json.get('action') if request.is_json and request.json else 'send')
        if request.method == 'GET' or action == 'preview':
            return jsonify({
                'success': True,
                'phone': clean_phone,
                'message': mensaje_texto,
                'wa_url': wa_url
            })

        # Enviar vía microservicio
        res_wa = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': mensaje_texto}, timeout=15, user_id=psych_id)
        if res_wa and res_wa.status_code == 200:
            if ses.get('agenda_id'):
                try:
                    cursor.execute("UPDATE agenda_finanzas SET cierre_enviado_wa = 1 WHERE id = ?", (ses['agenda_id'],))
                    db.commit()
                except:
                    pass
            return jsonify({
                'success': True,
                'message': f'Nota post-sesión enviada con éxito a {ses.get("nombres")}',
                'wa_url': wa_url
            })
        else:
            err_text = 'No se pudo enviar automáticamente mediante el microservicio WhatsApp.'
            try:
                err_text = res_wa.json().get('error', res_wa.text)
            except:
                pass
            return jsonify({
                'success': False,
                'error': err_text,
                'wa_url': wa_url
            }), 200
    except Exception as e:
        return jsonify({'error': f'Error procesando nota post-sesión: {str(e)}'}), 500


# --- SCHEDULER DE WHATSAPP EN SEGUNDO PLANO (AUTOMÁTICO) ---
_wa_cron_thread_started = False


def process_prepaid_packages_expiration_and_alerts(cursor, db, now_local):
    """
    1) Pasa automáticamente paquetes prepagados vencidos (fecha_vencimiento_paquete < hoy) de 'No consumida' a 'Vencida'.
    2) Envía 1 solo aviso automático por WhatsApp + Portal del Paciente cuando faltan <= N días (por defecto 7)
       y aún quedan sesiones disponibles en el paquete.
    """
    from datetime import datetime as _dt
    from routes_admin import expire_overdue_prepaid_packages, ensure_package_expiry_columns

    ensure_package_expiry_columns(cursor, db)
    today_str = now_local.strftime('%Y-%m-%d')
    today_date = _dt.strptime(today_str, '%Y-%m-%d').date()

    vencidos_cnt = expire_overdue_prepaid_packages(cursor, db, today_str)
    avisos_cnt = 0

    default_tmpl = (
        "Hola *{nombre}* 👋 Te recordamos que aún tienes *{sesiones} sesión(es)* pendientes de tu paquete prepagado, "
        "las cuales vencen el *{fecha_vencimiento}* (en {dias_restantes} día(s)).\n\n"
        "Agenda pronto tu próxima sesión para aprovecharlas. ¡Te esperamos! — {psicologo}"
    )

    cursor.execute("""
        SELECT af.id, af.paciente_id, af.cantidad_sesiones, af.fecha_vencimiento_paquete,
               p.nombres AS pat_nombres, p.apellidos AS pat_apellidos, p.telefono AS pat_telefono, p.psicologo_id,
               u.nombres AS psic_nombres, u.apellidos AS psic_apellidos
        FROM agenda_finanzas af
        JOIN pacientes p ON af.paciente_id = p.id
        LEFT JOIN usuarios u ON COALESCE(p.psicologo_id, 1) = u.id
        WHERE af.estado_pago = 'Prepagada'
          AND af.control_uso = 'No consumida'
          AND COALESCE(af.cantidad_sesiones, 0) > 0
          AND af.fecha_vencimiento_paquete IS NOT NULL
          AND TRIM(af.fecha_vencimiento_paquete) != ''
          AND af.fecha_vencimiento_paquete >= ?
          AND COALESCE(af.aviso_vencimiento_enviado_wa, 0) = 0
    """, (today_str,))
    candidates = cursor.fetchall()

    for pkg in candidates:
        try:
            exp_str = str(pkg['fecha_vencimiento_paquete']).strip()[:10]
            exp_date = _dt.strptime(exp_str, '%Y-%m-%d').date()
            dias_restantes = (exp_date - today_date).days
        except Exception:
            continue

        psic_id = pkg['psicologo_id'] or 1
        dias_aviso = 7
        tmpl = default_tmpl
        try:
            cursor.execute("SELECT valor FROM configuracion WHERE clave IN (?, 'dias_aviso_vencimiento_paquete') ORDER BY CASE WHEN clave = ? THEN 0 ELSE 1 END LIMIT 1", (f'dias_aviso_vencimiento_paquete_{psic_id}', f'dias_aviso_vencimiento_paquete_{psic_id}'))
            d_row = cursor.fetchone()
            if d_row and str(d_row['valor']).strip().isdigit():
                dias_aviso = max(1, int(str(d_row['valor']).strip()))
            cursor.execute("SELECT valor FROM configuracion WHERE clave IN (?, 'msg_vencimiento_paquete') ORDER BY CASE WHEN clave = ? THEN 0 ELSE 1 END LIMIT 1", (f'msg_vencimiento_paquete_{psic_id}', f'msg_vencimiento_paquete_{psic_id}'))
            t_row = cursor.fetchone()
            if t_row and (t_row['valor'] or '').strip():
                tmpl = t_row['valor'].strip()
        except Exception:
            pass

        if not (0 <= dias_restantes <= dias_aviso):
            continue

        pat_first = (pkg['pat_nombres'] or '').split()[0] if pkg['pat_nombres'] else 'Hola'
        psic_full = f"{pkg['psic_nombres'] or ''} {pkg['psic_apellidos'] or ''}".strip() or 'Espacio Terapéutico'
        psic_disp = psic_full if psic_full.lower().startswith(('psic', 'lic', 'dr')) else f"Psic. {psic_full}"
        sesiones = int(pkg['cantidad_sesiones'] or 0)

        msg = (tmpl
               .replace('{nombre}', pat_first)
               .replace('{sesiones}', str(sesiones))
               .replace('{fecha_vencimiento}', exp_str)
               .replace('{dias_restantes}', str(dias_restantes))
               .replace('{psicologo}', psic_disp))

        sent_ok = False
        if (pkg['pat_telefono'] or '').strip():
            try:
                sent_ok = bool(send_whatsapp_message(pkg['pat_telefono'], msg, psic_id))
            except Exception:
                sent_ok = False

        try:
            from app import notify_patient
            notify_patient(
                patient_id=pkg['paciente_id'],
                titulo="⌛ Tu paquete prepagado está próximo a vencer",
                mensaje=f"Te quedan {sesiones} sesión(es) disponibles y vencen el {exp_str}. ¡Agenda pronto!",
                link="/#patient-home",
                icon="⌛",
                tipo="paquete"
            )
            sent_ok = True
        except Exception:
            pass

        if sent_ok:
            cursor.execute("UPDATE agenda_finanzas SET aviso_vencimiento_enviado_wa = 1 WHERE id = ?", (pkg['id'],))
            db.commit()
            avisos_cnt += 1

    return {'paquetes_vencidos': vencidos_cnt, 'paquetes_avisos_enviados': avisos_cnt}
