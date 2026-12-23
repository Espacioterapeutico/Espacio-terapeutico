import os
import sys
import re
import sqlite3
import datetime
import time
import shutil
import json
import threading
from flask import Flask, request, jsonify, session, send_file, redirect, url_for, g, render_template, render_template_string, Response
from werkzeug.security import generate_password_hash, check_password_hash
try:
    import docx
    from docx.shared import Inches, Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

# Google Calendar API imports
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import Flow
    from googleapiclient.discovery import build
    from google.auth.transport.requests import Request
    GOOGLE_CALENDAR_AVAILABLE = True
except ImportError:
    GOOGLE_CALENDAR_AVAILABLE = False

VET_TZ = datetime.timezone(datetime.timedelta(hours=-4))

def get_now_vet():
    """Retorna datetime actual ajustado a la zona horaria de Venezuela (GMT-4)."""
    return datetime.datetime.now(VET_TZ)

def get_resource_path(relative_path):
    """ Obtener ruta absoluta del recurso, funciona para dev, WSGI y PyInstaller """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def get_firebase_sa_file():
    candidates = [
        os.path.join(BASE_DIR, 'firebase_service_account.json'),
        os.path.join(BASE_DIR, 'firebase-service-account.json'),
        os.path.join(BASE_DIR, 'espacio-terapeutico-firebase-adminsdk-fbsvc-a25e869231.json')
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    try:
        for f in os.listdir(BASE_DIR):
            if f.endswith('.json') and ('firebase' in f.lower() or 'adminsdk' in f.lower()):
                return os.path.join(BASE_DIR, f)
    except Exception:
        pass
    return None

FIREBASE_SA_FILE = get_firebase_sa_file() or os.path.join(BASE_DIR, 'firebase-service-account.json')

app = Flask(
    __name__,
    static_folder=get_resource_path('static'),
    template_folder=get_resource_path('templates')
)
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.secret_key = os.environ.get('SECRET_KEY', 'espacio_terapeutico_secret_key_2026_prod_fixed')
IS_PA = os.path.exists('/home/Espacioterapeutico') or 'PYTHONANYWHERE_SITE' in os.environ
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = True if IS_PA else False
app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(days=30)

# Registrar Blueprint del Módulo Corporativo / Clínicas
try:
    from routes_clinica import clinica_bp, ensure_clinica_tables
    app.register_blueprint(clinica_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Clínicas:", _e)

# Registrar Blueprint de Pizarra Terapéutica
try:
    from routes_pizarra import pizarra_bp
    app.register_blueprint(pizarra_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Pizarra:", _e)

# Registrar Blueprint de Tests Psicológicos
try:
    from routes_tests import tests_bp, ensure_tests_tables
    app.register_blueprint(tests_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Tests:", _e)

# Registrar Blueprint de Examen Mental Estructurado (MSE)
try:
    from routes_examen_mental import examen_mental_bp
    app.register_blueprint(examen_mental_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Examen Mental:", _e)

# Registrar Blueprint de Recursos Terapéuticos
try:
    from routes_recursos import recursos_bp
    app.register_blueprint(recursos_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Recursos:", _e)

# Registrar Blueprint de Herramientas Terapéuticas
try:
    from routes_herramientas import herramientas_bp
    app.register_blueprint(herramientas_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Herramientas:", _e)

# Registrar Blueprint de Agenda y Citas
try:
    from routes_agenda import agenda_bp
    app.register_blueprint(agenda_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Agenda:", _e)

# Registrar Blueprint de Finanzas y Honorarios
try:
    from routes_finanzas import finanzas_bp, auto_settle_patient_debts
    app.register_blueprint(finanzas_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Finanzas:", _e)

# Registrar Blueprint de Evoluciones e Historia Clínica
try:
    from routes_evoluciones import evoluciones_bp
    app.register_blueprint(evoluciones_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Evoluciones:", _e)

# Registrar Blueprint de Notificaciones y Comunicaciones Push
try:
    from routes_notificaciones import notificaciones_bp
    app.register_blueprint(notificaciones_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Notificaciones:", _e)

# Registrar Blueprint de Gestión de Expedientes de Pacientes
try:
    from routes_pacientes import pacientes_bp
    app.register_blueprint(pacientes_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Pacientes:", _e)

# Registrar Blueprint de Autenticación, Seguridad y Administración
try:
    from routes_admin import admin_bp
    app.register_blueprint(admin_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Administración:", _e)

# Registrar Blueprint de Meditaciones Guiadas y Mindfulness
try:
    from routes_meditacion import meditaciones_bp, ensure_meditaciones_tables
    app.register_blueprint(meditaciones_bp)
    with app.app_context():
        try:
            ensure_meditaciones_tables()
        except Exception as _et:
            print("Aviso al asegurar tablas de meditaciones:", _et)
except Exception as _e:
    print("Aviso al registrar Blueprint de Meditaciones:", _e)

# Registrar Blueprint de Estimulación Cognitiva (Bibliotecas y Rotación de Ejercicios)
try:
    from routes_estimulacion import estimulacion_bp, ensure_estimulacion_tables, auto_send_cognitive_reminders
    app.register_blueprint(estimulacion_bp)
    with app.app_context():
        try:
            ensure_estimulacion_tables()
        except Exception as _et:
            print("Aviso al asegurar tablas de estimulación cognitiva:", _et)
except Exception as _e:
    print("Aviso al registrar Blueprint de Estimulación Cognitiva:", _e)

# Registrar Blueprint de Pre-entrevista Clínica (Tokens de un solo uso y personalización)
try:
    from routes_preentrevista import preentrevista_bp
    app.register_blueprint(preentrevista_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Pre-entrevista:", _e)

# Registrar Blueprint de Terapia de Pareja
try:
    from routes_parejas import parejas_bp
    app.register_blueprint(parejas_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Parejas:", _e)

try:
    from routes_talleres import talleres_bp
    app.register_blueprint(talleres_bp)
except Exception as _e:
    print("Aviso al registrar Blueprint de Talleres:", _e)

import gzip

@app.after_request
def add_static_cache_and_gzip(response):
    if request.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'public, max-age=86400'
    
    # Compresión Gzip automática para respuestas HTML, JS, CSS y JSON > 500 bytes
    accept_encoding = request.headers.get('Accept-Encoding', '')
    if (
        'gzip' in accept_encoding.lower()
        and response.status_code == 200
        and not response.direct_passthrough
        and 'Content-Encoding' not in response.headers
        and response.mimetype in ('text/html', 'text/css', 'text/javascript', 'application/javascript', 'application/json')
    ):
        try:
            data = response.get_data()
            if len(data) > 500:
                compressed_data = gzip.compress(data)
                response.set_data(compressed_data)
                response.headers['Content-Encoding'] = 'gzip'
                response.headers['Content-Length'] = str(len(compressed_data))
                response.headers['Vary'] = 'Accept-Encoding'
        except Exception:
            pass

    return response
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, 'clinica.db')
SCHEMA_FILE = get_resource_path('schema.sql')
CLIENT_SECRETS_FILE = os.path.join(BASE_DIR, "credentials.json")
SCOPES = ['https://www.googleapis.com/auth/calendar']

# Deshabilitar HTTPS obligatorio para OAuth en entorno local de desarrollo
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

import base64
_fernet_cipher_cache = None

def get_fernet_cipher():
    global _fernet_cipher_cache
    if _fernet_cipher_cache is None:
        try:
            import base64
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            master_key = os.environ.get('SECRET_KEY', 'espacio_terapeutico_master_key_2026')
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=b'espacio_terapeutico_salt',
                iterations=100000,
            )
            fernet_key = base64.urlsafe_b64encode(kdf.derive(master_key.encode()))
            _fernet_cipher_cache = Fernet(fernet_key)
        except Exception as e:
            print(f"Error initializing Fernet: {e}")
            _fernet_cipher_cache = False
    return _fernet_cipher_cache if _fernet_cipher_cache else None

def normalize_slug_text(val):
    if not val:
        return ''
    import unicodedata
    val = unicodedata.normalize('NFKD', str(val)).encode('ASCII', 'ignore').decode('utf-8')
    val = val.lower().strip()
    for prefix in ['psicologa.', 'psicologa-', 'psicologa_', 'psicologo.', 'psicologo-', 'psicologo_', 'psico.', 'psico-', 'psic.', 'psic-', 'psic_']:
        if val.startswith(prefix):
            val = val[len(prefix):]
    return re.sub(r'[^a-z0-9]', '', val)

def heal_orphaned_slug_records(cursor, db=None):
    try:
        cursor.execute("SELECT id, username, slug FROM usuarios")
        users = cursor.fetchall()
        for u in users:
            uid = int(u['id'] if hasattr(u, 'keys') else u[0])
            u_slug = str((u['slug'] if hasattr(u, 'keys') else u[2]) or '').strip().lower()
            u_user = str((u['username'] if hasattr(u, 'keys') else u[1]) or '').strip().lower()
            
            slug_variants = {str(uid), u_slug, u_user}
            clean1 = u_slug.replace('psic.', '').replace('psic-', '').strip()
            if clean1:
                slug_variants.add(clean1)
                slug_variants.add(f"psic.{clean1}")
                slug_variants.add(f"psic-{clean1}")
            clean2 = u_user.replace('psic.', '').replace('psic-', '').strip()
            if clean2:
                slug_variants.add(clean2)
            if uid == 1:
                slug_variants.update({'paulo-mora', 'paulomora', 'psic.paulomora', 'pamoraro'})

            for s in slug_variants:
                if s:
                    cursor.execute("UPDATE agenda_finanzas SET creado_por_user_id = ? WHERE CAST(creado_por_user_id AS TEXT) = ?", (uid, s))
                    cursor.execute("UPDATE pacientes SET psicologo_id = ? WHERE CAST(psicologo_id AS TEXT) = ?", (uid, s))
                    cursor.execute("UPDATE notificaciones SET user_id = ? WHERE CAST(user_id AS TEXT) = ?", (uid, s))
        if db:
            db.commit()
    except Exception as e:
        print("Error en heal_orphaned_slug_records:", e)

def get_psychologist_by_id_or_slug(cursor, identifier):
    """
    Busca un psicólogo en la tabla usuarios por ID (int) o por slug / username / nombre.
    """
    if not identifier:
        return None
    ident_str = str(identifier).strip()
    if ident_str.isdigit():
        cursor.execute("SELECT * FROM usuarios WHERE id = ?", (int(ident_str),))
        row = cursor.fetchone()
        if row:
            return dict(row)
    norm_ident = normalize_slug_text(ident_str)
    cursor.execute("SELECT * FROM usuarios")
    rows = [dict(r) for r in cursor.fetchall()]
    for r in rows:
        u_slug = normalize_slug_text(r.get('slug'))
        u_user = normalize_slug_text(r.get('username'))
        u_full = normalize_slug_text(f"{r.get('nombres','')} {r.get('apellidos','')}")
        if norm_ident and (norm_ident == u_slug or norm_ident == u_user or norm_ident == u_full):
            return r
    for r in rows:
        u_slug = normalize_slug_text(r.get('slug'))
        u_user = normalize_slug_text(r.get('username'))
        u_full = normalize_slug_text(f"{r.get('nombres','')} {r.get('apellidos','')}")
        if norm_ident and len(norm_ident) >= 4:
            if norm_ident in u_slug or u_slug in norm_ident or norm_ident in u_user or norm_ident in u_full:
                return r
    if any(k in ident_str.lower() for k in ['paulo', 'mora', 'pamoraro']):
        cursor.execute("SELECT * FROM usuarios WHERE id = 1")
        row1 = cursor.fetchone()
        if row1:
            return dict(row1)
    return None


def encrypt_clinical_text(text):
    cipher = get_fernet_cipher()
    if not text or not cipher:
        return text or ""
    text_str = str(text)
    if text_str.startswith("enc:"):
        return text_str
    try:
        encrypted_bytes = cipher.encrypt(text_str.encode('utf-8'))
        return f"enc:{encrypted_bytes.decode('utf-8')}"
    except Exception as e:
        print(f"Error encrypting: {e}")
        return text_str

def decrypt_clinical_text(cipher_text):
    cipher = get_fernet_cipher()
    if not cipher_text or not isinstance(cipher_text, str) or not cipher:
        return cipher_text
    current = cipher_text
    while isinstance(current, str) and current.startswith("enc:"):
        try:
            raw_cipher = current[4:].encode('utf-8')
            decrypted_bytes = cipher.decrypt(raw_cipher)
            current = decrypted_bytes.decode('utf-8')
        except Exception as e:
            print(f"Error decrypting: {e}")
            break
    if isinstance(current, str) and current.startswith("gAAAAAB"):
        try:
            raw_cipher = current.encode('utf-8')
            decrypted_bytes = cipher.decrypt(raw_cipher)
            current = decrypted_bytes.decode('utf-8')
        except Exception as e:
            print(f"Error decrypting raw Fernet token: {e}")
    return current
def get_vapid_keys(cursor):
    cursor.execute("SELECT clave, valor FROM configuracion WHERE clave IN ('vapid_public_key', 'vapid_private_key')")
    cfg = dict(cursor.fetchall())
    if 'vapid_public_key' not in cfg or 'vapid_private_key' not in cfg:
        try:
            from cryptography.hazmat.primitives.asymmetric import ec
            import base64
            pk = ec.generate_private_key(ec.SECP256R1())
            priv_bytes = pk.private_numbers().private_value.to_bytes(32, 'big')
            pub_numbers = pk.public_key().public_numbers()
            pub_bytes = b'\x04' + pub_numbers.x.to_bytes(32, 'big') + pub_numbers.y.to_bytes(32, 'big')
            pub_key = base64.urlsafe_b64encode(pub_bytes).decode('utf-8').rstrip('=')
            priv_key = base64.urlsafe_b64encode(priv_bytes).decode('utf-8').rstrip('=')
            cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('vapid_public_key', ?)", (pub_key,))
            cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('vapid_private_key', ?)", (priv_key,))
            cfg = {'vapid_public_key': pub_key, 'vapid_private_key': priv_key}
        except Exception as e:
            print("Error generando VAPID keys:", e)
            cfg = {'vapid_public_key': '', 'vapid_private_key': ''}
    return cfg

def send_fcm_notification(user_id=None, patient_id=None, tokens_list=None, title="Mi Consultorio", body="Tienes una nueva notificación.", url="/"):
    sa_file = get_firebase_sa_file()
    if not sa_file or not os.path.exists(sa_file):
        return
        
    try:
        import json
        import urllib.request
        from google.oauth2 import service_account
        import google.auth.transport.requests
        
        # 1. Obtener tokens de FCM para el usuario/paciente
        db = get_db()
        cursor = db.cursor()
        tokens = []
        if tokens_list is not None:
            tokens = [t for t in tokens_list if t and str(t).strip()]
        elif user_id:
            cursor.execute("SELECT token FROM fcm_subscriptions WHERE user_id = ?", (user_id,))
            tokens = [row['token'] for row in cursor.fetchall()]
        elif patient_id:
            try:
                pid_int = int(patient_id)
            except (ValueError, TypeError):
                pid_int = patient_id
            cursor.execute("SELECT token FROM fcm_subscriptions WHERE patient_id = ? OR patient_id = ?", (pid_int, str(patient_id)))
            tokens = [row['token'] for row in cursor.fetchall()]
        else:
            return

        # Deduplicar manteniendo orden
        tokens = list(dict.fromkeys(tokens))
        if not tokens:
            return
            
        # 2. Obtener project_id y access_token del service account JSON
        with open(sa_file, 'r', encoding='utf-8') as f:
            sa_info = json.load(f)
            project_id = sa_info.get('project_id')
            
        if not project_id:
            return
            
        scopes = ["https://www.googleapis.com/auth/firebase.messaging"]
        creds = service_account.Credentials.from_service_account_file(
            sa_file, scopes=scopes
        )
        auth_req = google.auth.transport.requests.Request()
        creds.refresh(auth_req)
        access_token = creds.token
        
        # 3. Enviar por FCM a cada token
        fcm_url = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; UTF-8"
        }
        
        try:
            from flask import request
            base_url = request.host_url.rstrip('/') if request else ""
        except:
            base_url = ""
        if not base_url:
            base_url = "https://www.espacioterapeutico.net"

        icon_url = f"{base_url}/static/logo.png"
        badge_url = f"{base_url}/static/badge.png"

        import hashlib
        tag_id = f"notif-{hashlib.md5((title + body).encode('utf-8')).hexdigest()[:10]}"

        results = []
        for token in tokens:
            payload = {
                "message": {
                    "token": token,
                    "notification": {
                        "title": title,
                        "body": body
                    },
                    "data": {
                        "url": url,
                        "title": title,
                        "body": body,
                        "icon": icon_url,
                        "badge": badge_url,
                        "tag": tag_id,
                        "click_action": url
                    },
                    "webpush": {
                        "headers": {
                            "Urgency": "high"
                        },
                        "notification": {
                            "title": title,
                            "body": body,
                            "icon": icon_url,
                            "badge": badge_url,
                            "tag": tag_id,
                            "renotify": True,
                            "vibrate": [200, 100, 200]
                        },
                        "fcm_options": {
                            "link": url
                        }
                    },
                    "android": {
                        "priority": "high",
                        "notification": {
                            "title": title,
                            "body": body,
                            "sound": "default",
                            "tag": tag_id,
                            "color": "#ec4899",
                            "notification_priority": "PRIORITY_HIGH"
                        }
                    },
                    "apns": {
                        "payload": {
                            "aps": {
                                "alert": {
                                    "title": title,
                                    "body": body
                                },
                                "sound": "default"
                            }
                        }
                    }
                }
            }
            req = urllib.request.Request(
                fcm_url,
                data=json.dumps(payload).encode('utf-8'),
                headers=headers,
                method='POST'
            )
            try:
                with urllib.request.urlopen(req) as response:
                    resp_str = response.read().decode('utf-8')
                    results.append({"token": token[:15] + "...", "status": 200, "response": resp_str})
            except Exception as fcm_ex:
                resp_err = ""
                if hasattr(fcm_ex, 'read'):
                    try:
                        resp_err = fcm_ex.read().decode('utf-8')
                    except Exception:
                        pass
                print("Error de envío a token FCM individual:", fcm_ex, resp_err)
                status_code = getattr(fcm_ex, 'code', None) or 500
                results.append({"token": token[:15] + "...", "status": status_code, "error": str(fcm_ex), "detail": resp_err})
                if hasattr(fcm_ex, 'code') and fcm_ex.code in [400, 401, 403, 404, 410]:
                    try:
                        cursor.execute("DELETE FROM fcm_subscriptions WHERE token = ?", (token,))
                        db.commit()
                        print(f"Token FCM obsoleto ({fcm_ex.code}) eliminado de la base de datos.")
                    except Exception as db_ex:
                        print("Error eliminando token FCM inválido:", db_ex)
        return {"success": True, "tokens_count": len(tokens), "results": results}
    except Exception as e:
        print("Error global en send_fcm_notification:", e)
        return {"success": False, "error": str(e)}

def send_vapid_notification(user_id=None, patient_id=None, title="Mi Consultorio", body="Tienes una nueva notificación.", url="/"):
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        return

    try:
        db = get_db()
        cursor = db.cursor()
        vapid_keys = get_vapid_keys(cursor)
        private_key = vapid_keys.get('vapid_private_key')
        if not private_key:
            return

        if user_id:
            cursor.execute("SELECT id, endpoint, p256dh, auth FROM web_push_subscriptions WHERE user_id = ?", (user_id,))
        elif patient_id:
            try:
                pid_int = int(patient_id)
            except (ValueError, TypeError):
                pid_int = patient_id
            cursor.execute("SELECT id, endpoint, p256dh, auth FROM web_push_subscriptions WHERE patient_id = ? OR patient_id = ?", (pid_int, str(patient_id)))
        else:
            return

        subs = cursor.fetchall()
        if not subs:
            return

        # Deduplicar por endpoint
        seen_endpoints = set()
        unique_subs = []
        for s in subs:
            if s['endpoint'] not in seen_endpoints:
                seen_endpoints.add(s['endpoint'])
                unique_subs.append(s)

        import hashlib
        tag_id = f"notif-{hashlib.md5((title + body).encode('utf-8')).hexdigest()[:10]}"

        payload_data = json.dumps({
            "title": title,
            "body": body,
            "url": url,
            "tag": tag_id,
            "icon": "/static/logo.png",
            "badge": "/static/badge.png",
            "color": "#ec4899"
        })

        vapid_claims = {
            "sub": "mailto:soporte@espacioterapeutico.com"
        }

        for sub in unique_subs:
            subscription_info = {
                "endpoint": sub['endpoint'],
                "keys": {
                    "p256dh": sub['p256dh'],
                    "auth": sub['auth']
                }
            }
            try:
                webpush(
                    subscription_info=subscription_info,
                    data=payload_data,
                    vapid_private_key=private_key,
                    vapid_claims=vapid_claims
                )
            except WebPushException as ex:
                if ex.response is not None and getattr(ex.response, 'status_code', None) in (404, 410):
                    cursor.execute("DELETE FROM web_push_subscriptions WHERE id = ?", (sub['id'],))
                    db.commit()
            except Exception as e:
                print("Error enviando VAPID webpush:", e)
    except Exception as err:
        print("Error general en send_vapid_notification:", err)

def send_webpush_notification(user_id=None, patient_id=None, title="Mi Consultorio", body="Tienes una nueva notificación.", url="/"):
    fcm_success = False
    # 1. FCM (Firebase Cloud Messaging) - Principal y multidispositivo
    try:
        res = send_fcm_notification(user_id=user_id, patient_id=patient_id, title=title, body=body, url=url)
        if res and res.get('success') and res.get('tokens_count', 0) > 0:
            fcm_success = True
    except Exception as fcm_err:
        print("Error al disparar FCM en send_webpush_notification:", fcm_err)

    # 2. VAPID Web Push - Respaldo SOLO si el usuario no tiene dispositivos FCM activos (evita doble notificación)
    if not fcm_success:
        try:
            send_vapid_notification(user_id=user_id, patient_id=patient_id, title=title, body=body, url=url)
        except Exception as vapid_err:
            print("Error al disparar VAPID en send_webpush_notification:", vapid_err)

def send_push_notification_to_patient(patient_id, title="Mi Consultorio", body="Tienes una nueva notificación.", url="/"):
    """Alias compatible para despachar notificaciones Push (FCM + WebPush) al consultante."""
    return send_webpush_notification(patient_id=patient_id, title=title, body=body, url=url)

def patient_has_active_app(patient_id, db=None):
    """
    Verifica si un paciente tiene la aplicacion instalada y activa
    (cuenta con al menos un token de notificacion push / FCM registrado en la base de datos).
    """
    if not patient_id:
        return False
    try:
        if db is None:
            db = get_db()
        cursor = db.cursor() if hasattr(db, 'cursor') else db
        cursor.execute("""
            SELECT COUNT(*) FROM fcm_subscriptions 
            WHERE patient_id = ? AND token IS NOT NULL AND TRIM(token) != ''
        """, (patient_id,))
        row = cursor.fetchone()
        if not row:
            return False
        count = row[0] if isinstance(row, (tuple, list)) else (row['COUNT(*)'] if 'COUNT(*)' in row.keys() else row[0])
        return bool(count and count > 0)
    except Exception as ex:
        print("[WARN] Error en patient_has_active_app:", ex)
        return False

def clean_digits_only(s):
    if not s:
        return ""
    return re.sub(r'\D', '', str(s))

def normalize_date_str(d_str):
    if not d_str:
        return ""
    d_str = str(d_str).strip()
    try:
        dt = datetime.strptime(d_str, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except:
        pass
    try:
        dt = datetime.strptime(d_str, "%d/%m/%Y")
        return dt.strftime("%Y-%m-%d")
    except:
        pass
    try:
        parts = d_str.split('-')
        if len(parts) == 3 and len(parts[0]) == 4:
            return f"{parts[0]}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
    except:
        pass
    return d_str

def normalize_time_str(t_str):
    if not t_str:
        return "00:00"
    t_str = str(t_str).strip().lower()
    is_pm = 'pm' in t_str
    is_am = 'am' in t_str
    clean_t = re.sub(r'[^\d:]', '', t_str)
    parts = clean_t.split(':')
    if not parts or not parts[0]:
        return "00:00"
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 and parts[1] else 0
        if is_pm and h < 12:
            h += 12
        elif is_am and h == 12:
            h = 0
        return f"{h:02d}:{m:02d}"
    except:
        return t_str[:5]

def get_db():
    try:
        db = getattr(g, '_database', None)
        if db is None:
            db = g._database = sqlite3.connect(DATABASE, timeout=30.0)
            db.row_factory = sqlite3.Row
        return db
    except RuntimeError:
        conn = sqlite3.connect(DATABASE, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

CURRENT_SCHEMA_VER = "16"

def ensure_fcm_table_and_columns(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fcm_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            patient_id INTEGER,
            token TEXT UNIQUE
        )
    """)
    cursor.execute("PRAGMA table_info(fcm_subscriptions)")
    cols_fcm = [row[1] for row in cursor.fetchall()]
    if 'device_id' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN device_id TEXT")
        except: pass
    if 'dispositivo_info' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN dispositivo_info TEXT")
        except: pass
    if 'actualizado_en' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN actualizado_en TEXT")
        except: pass

def ensure_critical_migrations(cursor):
    """Garantiza la existencia de columnas críticas en startup para WSGI (PythonAnywhere) y escritorio."""
    try:
        cursor.execute("PRAGMA table_info(agenda_finanzas)")
        cols_af = [r[1] for r in cursor.fetchall()]
        if 'hora_paciente' not in cols_af:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN hora_paciente TEXT")
    except Exception as _ex1:
        pass

    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        cols_p = [r[1] for r in cursor.fetchall()]
        for col_name, col_type in [
            ('notas_baja', 'TEXT'),
            ('fecha_baja', 'TEXT'),
            ('archivo_respaldo_baja', 'TEXT'),
            ('zona_horaria', "TEXT DEFAULT 'America/Caracas'"),
            ('utc_offset', 'INTEGER DEFAULT 240'),
            ('ultimo_acceso', 'TEXT')
        ]:
            if col_name not in cols_p:
                cursor.execute(f"ALTER TABLE pacientes ADD COLUMN {col_name} {col_type}")
    except Exception as _ex2:
        pass

    try:
        cursor.execute("PRAGMA table_info(sesiones)")
        cols_s = [r[1] for r in cursor.fetchall()]
        if cols_s:
            for col_name, col_type in [
                ('estado', "TEXT DEFAULT 'Realizada'"),
                ('agenda_id', 'INTEGER'),
                ('diagnostico', 'TEXT'),
                ('test_aplicados', 'TEXT'),
                ('archivo_adjunto', 'TEXT'),
                ('resumen_paciente', 'TEXT'),
                ('examen_mental_id', 'INTEGER')
            ]:
                if col_name not in cols_s:
                    try: cursor.execute(f"ALTER TABLE sesiones ADD COLUMN {col_name} {col_type}")
                    except: pass
    except Exception as _ex3:
        pass

    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS citas_canceladas_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agenda_id INTEGER,
                token_confirmacion TEXT UNIQUE,
                paciente_id INTEGER,
                psicologo_id INTEGER,
                paciente_nombre TEXT,
                psicologo_nombre TEXT,
                psicologo_slug TEXT,
                psicologo_telefono TEXT,
                fecha_cita TEXT,
                hora_cita TEXT,
                tipo_consulta TEXT,
                motivo_cancelacion TEXT,
                fecha_cancelacion DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_token ON citas_canceladas_log(token_confirmacion)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_agenda ON citas_canceladas_log(agenda_id)")
    except Exception as _ex4:
        pass

    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS solicitudes_fuera_horario (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                psicologo_id INTEGER NOT NULL,
                paciente_id INTEGER,
                nombres TEXT NOT NULL,
                apellidos TEXT,
                cedula TEXT,
                telefono TEXT NOT NULL,
                email TEXT,
                tipo_consulta TEXT NOT NULL,
                fecha TEXT NOT NULL,
                hora_inicio TEXT NOT NULL,
                hora_fin TEXT NOT NULL,
                duracion_minutos INTEGER DEFAULT 50,
                monto REAL NOT NULL DEFAULT 0.0,
                moneda TEXT NOT NULL DEFAULT 'USD',
                estado TEXT DEFAULT 'Pendiente',
                motivo_rechazo TEXT,
                agenda_id INTEGER,
                creado_en DATETIME DEFAULT CURRENT_TIMESTAMP,
                respondido_en DATETIME
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_solicitudes_fuera_psicologo ON solicitudes_fuera_horario(psicologo_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_solicitudes_fuera_fecha ON solicitudes_fuera_horario(fecha)")
    except Exception as _ex5:
        pass

# Ejecutar migración al inicio para servidores WSGI (PythonAnywhere, Gunicorn)
try:
    with sqlite3.connect(DATABASE, timeout=30.0) as _db_init:
        _cur_init = _db_init.cursor()
        ensure_fcm_table_and_columns(_cur_init)
        ensure_critical_migrations(_cur_init)
        _db_init.commit()
except Exception as _e_init:
    print("Aviso al asegurar migraciones críticas en startup:", _e_init)

def init_db():
    db = sqlite3.connect(DATABASE, timeout=30.0)
    db.row_factory = sqlite3.Row
    cursor = db.cursor()
    
    # Always ensure demo user is seeded
    try:
        # Parches de consistencia y desvinculación:
        # 1. Limpiar notificaciones de respuestas de pizarra dirigidas a pacientes que quedaron históricamente en la tabla de psicólogos
        cursor.execute("DELETE FROM notificaciones WHERE titulo LIKE '%Tu Psicólogo%' OR mensaje LIKE '%Tu psicólogo%'")
        
        # 2. Reasignar a María Prado de la cuenta de prueba Valeria (id 29) a Paulo Mora (id 1)
        cursor.execute("UPDATE pacientes SET psicologo_id = 1 WHERE (id = 210 OR cedula = 'V30146043' OR (LOWER(nombres) LIKE '%maría%' AND LOWER(apellidos) LIKE '%prado%')) AND psicologo_id = 29")
        cursor.execute("UPDATE agenda SET psicologo_id = 1 WHERE paciente_id IN (SELECT id FROM pacientes WHERE id = 210 OR cedula = 'V30146043') AND psicologo_id = 29")
        
        # 3. Ocultar cuenta demo psicologa.valeria del directorio público y registro
        cursor.execute("UPDATE usuarios SET mostrar_en_directorio = 0 WHERE username = 'psicologa.valeria'")

        ensure_demo_user(db)
    except Exception as _e:
        print("Aviso al verificar usuario demo:", _e)

    try:
        from routes_clinica import ensure_clinica_tables
        ensure_clinica_tables(db)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tokens_herramientas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token TEXT UNIQUE NOT NULL,
                paciente_id INTEGER NOT NULL,
                psicologo_id INTEGER NOT NULL,
                herramienta_tipo TEXT NOT NULL,
                fecha_programada TEXT NOT NULL,
                fecha_expiracion TEXT NOT NULL,
                usado INTEGER DEFAULT 0,
                herramienta_id INTEGER
            )
        """)
        # Migraciones para tokens_herramientas (por si ya existia antes de agregar las nuevas columnas)
        cursor.execute("PRAGMA table_info(tokens_herramientas)")
        th_cols = [r_col[1] for r_col in cursor.fetchall()]
        if 'fecha_completado' not in th_cols:
            cursor.execute("ALTER TABLE tokens_herramientas ADD COLUMN fecha_completado DATETIME NULL")
        if 'fecha_registro' not in th_cols:
            cursor.execute("ALTER TABLE tokens_herramientas ADD COLUMN fecha_registro DATETIME NULL")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS cola_recordatorios_herramientas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                psicologo_id INTEGER NOT NULL,
                paciente_id INTEGER NOT NULL,
                herramienta_tipo TEXT NOT NULL,
                fecha_programada TEXT NOT NULL,
                hora_programada TEXT NOT NULL,
                estado TEXT DEFAULT 'programado',
                enviado INTEGER DEFAULT 0,
                pausado INTEGER DEFAULT 0,
                token_id INTEGER
            )
        """)
        try:
            cursor.execute("""
                DELETE FROM cola_recordatorios_herramientas 
                WHERE id NOT IN (
                    SELECT MIN(id) 
                    FROM cola_recordatorios_herramientas 
                    GROUP BY paciente_id, herramienta_tipo, fecha_programada
                )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cola_tool_pac_fecha_tipo ON cola_recordatorios_herramientas(paciente_id, herramienta_tipo, fecha_programada)")
        except Exception:
            pass
        db.commit()
    except Exception as _e:
        print("Aviso al asegurar tablas de clínica/herramientas:", _e)

    # Verificar si la tabla principal 'usuarios' existe
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='usuarios'")
    exists = cursor.fetchone()
    
    if not exists:
        with open(SCHEMA_FILE, 'r', encoding='utf-8') as f:
            db.executescript(f.read())
        db.commit()
    else:
        # Si ya existe usuarios y la versión de esquema está actualizada, saltar migraciones pesadas
        try:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='configuracion'")
            if cursor.fetchone():
                cursor.execute("SELECT valor FROM configuracion WHERE clave = 'schema_version'")
                ver_row = cursor.fetchone()
                if ver_row and ver_row[0] == CURRENT_SCHEMA_VER:
                    db.close()
                    return
        except Exception:
            pass
    # Migración automática de sesiones si la tabla existe
    cursor.execute("PRAGMA table_info(sesiones)")
    columns = [row[1] for row in cursor.fetchall()]
    if columns:
        if 'estado' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN estado TEXT DEFAULT 'Realizada'")
        if 'agenda_id' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN agenda_id INTEGER")
        if 'diagnostico' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN diagnostico TEXT")
        if 'test_aplicados' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN test_aplicados TEXT")
        if 'archivo_adjunto' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN archivo_adjunto TEXT")
        if 'resumen_paciente' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN resumen_paciente TEXT")
        if 'compromiso_completado' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN compromiso_completado INTEGER DEFAULT 0")
        if 'examen_mental_id' not in columns:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN examen_mental_id INTEGER")
        db.commit()
        
    # Migración automática de usuarios (psicólogos)
    cursor.execute("PRAGMA table_info(usuarios)")
    cols_usr = [row[1] for row in cursor.fetchall()]
    if cols_usr:
        if 'nombres' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN nombres TEXT")
        if 'apellidos' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN apellidos TEXT")
        if 'estudios' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN estudios TEXT")
        if 'federacion' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN federacion TEXT")
        if 'foto_titulo' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN foto_titulo TEXT")
        if 'foto_documento' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN foto_documento TEXT")
        if 'activo' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN activo INTEGER DEFAULT 1")
        if 'role' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN role TEXT DEFAULT 'psicologo'")
        if 'metodos_pago' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN metodos_pago TEXT")
        if 'disponibilidad_horarios' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN disponibilidad_horarios TEXT")
        if 'configuracion_horarios_visual' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN configuracion_horarios_visual TEXT")
        if 'bloqueo_registro' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_registro INTEGER DEFAULT 0")
        if 'bloqueo_evoluciones' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_evoluciones INTEGER DEFAULT 0")
        if 'bloqueo_finanzas' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_finanzas INTEGER DEFAULT 0")
        if 'bloqueo_agenda' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_agenda INTEGER DEFAULT 0")
        if 'bloqueo_mensajes' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_mensajes INTEGER DEFAULT 0")
        if 'bloqueo_herramientas' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_herramientas INTEGER DEFAULT 0")
        if 'bloqueo_confirmaciones' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_confirmaciones INTEGER DEFAULT 0")
        if 'bloqueo_examen_mental' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_examen_mental INTEGER DEFAULT 0")
        if 'bloqueo_tests' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_tests INTEGER DEFAULT 0")
        if 'bloqueo_recursos' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_recursos INTEGER DEFAULT 0")
        
        cursor.execute("UPDATE usuarios SET bloqueo_tests = 0 WHERE bloqueo_tests IS NULL OR bloqueo_tests = 1")
        cursor.execute("UPDATE usuarios SET bloqueo_examen_mental = 0 WHERE bloqueo_examen_mental IS NULL OR bloqueo_examen_mental = 1")
        cursor.execute("UPDATE usuarios SET bloqueo_herramientas = 0 WHERE bloqueo_herramientas IS NULL OR bloqueo_herramientas = 1")
        cursor.execute("UPDATE usuarios SET bloqueo_confirmaciones = 0 WHERE bloqueo_confirmaciones IS NULL OR bloqueo_confirmaciones = 1")
        cursor.execute("UPDATE usuarios SET bloqueo_recursos = 0 WHERE bloqueo_recursos IS NULL")
        if 'terminos_condiciones' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN terminos_condiciones TEXT")
        if 'nomenclatura' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN nomenclatura TEXT DEFAULT 'Psicólogo Clínico'")
        if 'especialidad_profesional' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN especialidad_profesional TEXT DEFAULT 'Psicología'")
        if 'prefijo_profesional' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN prefijo_profesional TEXT DEFAULT 'Psic.'")
        if 'descripcion_biografia' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN descripcion_biografia TEXT DEFAULT ''")
        if 'modalidades_json' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN modalidades_json TEXT DEFAULT '[\"Online\", \"Presencial\"]'")
        if 'whatsapp_publico' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN whatsapp_publico TEXT DEFAULT ''")
        if 'email_publico' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN email_publico TEXT DEFAULT ''")
        if 'redes_sociales_json' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN redes_sociales_json TEXT DEFAULT '{}'")
        if 'pregunta_seguridad_1' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN pregunta_seguridad_1 TEXT")
        if 'respuesta_seguridad_1_hash' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN respuesta_seguridad_1_hash TEXT")
        if 'pregunta_seguridad_2' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN pregunta_seguridad_2 TEXT")
        if 'respuesta_seguridad_2_hash' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN respuesta_seguridad_2_hash TEXT")
        if 'especialidades' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN especialidades TEXT DEFAULT ''")
        if 'poblaciones_json' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN poblaciones_json TEXT DEFAULT '[\"Adultos\", \"Adolescentes\"]'")
        if 'pais_ubicacion' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN pais_ubicacion TEXT DEFAULT ''")
        if 'clinica_id' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN clinica_id INTEGER")
        if 'tipo_clinica' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN tipo_clinica INTEGER DEFAULT 0")
        if 'consultorios_nombres' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN consultorios_nombres TEXT DEFAULT ''")
        if 'ultimo_acceso' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
        if 'bloqueo_talleres' not in cols_usr:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_talleres INTEGER DEFAULT 1")
        db.commit()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS clinicas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            slug TEXT UNIQUE NOT NULL,
            codigo_clinica TEXT UNIQUE NOT NULL,
            logo TEXT,
            descripcion TEXT,
            admin_id INTEGER NOT NULL,
            modo_whatsapp TEXT DEFAULT 'centralizado',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS solicitudes_clinica (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            clinica_id INTEGER NOT NULL,
            usuario_id INTEGER NOT NULL,
            tipo_solicitud TEXT NOT NULL, -- 'invitacion' o 'solicitud'
            estado TEXT DEFAULT 'pendiente', -- 'pendiente', 'aceptado', 'rechazado'
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.commit()
        
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fcm_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            patient_id INTEGER,
            token TEXT UNIQUE
        )
    """)
    db.commit()

    # Migración de columnas en fcm_subscriptions para soporte de dispositivo único y multidispositivo
    cursor.execute("PRAGMA table_info(fcm_subscriptions)")
    cols_fcm = [row[1] for row in cursor.fetchall()]
    if 'device_id' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN device_id TEXT")
        except: pass
    if 'dispositivo_info' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN dispositivo_info TEXT")
        except: pass
    if 'actualizado_en' not in cols_fcm:
        try: cursor.execute("ALTER TABLE fcm_subscriptions ADD COLUMN actualizado_en TEXT")
        except: pass
    db.commit()
        
    # Migración de columnas en pacientes
    cursor.execute("PRAGMA table_info(pacientes)")
    cols_pac = [row[1] for row in cursor.fetchall()]
    if 'metodos_pago' not in cols_pac:
        try:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN metodos_pago TEXT DEFAULT '[]'")
        except:
            pass
    db.commit()

    cursor.execute("SELECT id, nombres, apellidos, username FROM usuarios WHERE slug IS NULL OR slug = ''")
    unslugged = cursor.fetchall()
    for u_row in unslugged:
        u_id = u_row[0]
        u_nom = u_row[1] or ""
        u_ape = u_row[2] or ""
        u_user = u_row[3] or ""
        raw_n = f"psic.{u_nom}{u_ape}".lower().replace(" ", "").replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o").replace("ú", "u").replace("ñ", "n")
        if not raw_n or raw_n == "psic.":
            raw_n = f"psic.{u_user}".lower()
        cursor.execute("UPDATE usuarios SET slug = ? WHERE id = ?", (raw_n, u_id))

    # Asegurar usuario de prueba para revisores de Google Play Console
    try:
        cursor.execute("SELECT id FROM usuarios WHERE LOWER(username) = 'demo_google'")
        demo_u = cursor.fetchone()
        if not demo_u:
            cursor.execute('''
                INSERT INTO usuarios (
                    username, password_hash, nombres, apellidos, activo, role, email,
                    slug, nomenclatura, fecha_registro, suscripcion_paga
                ) VALUES (?, ?, ?, ?, 1, 'psicologo', ?, ?, 'Consultor', datetime('now'), 1)
            ''', (
                'demo_google',
                generate_password_hash('DemoPlay2026*'),
                'Usuario',
                'Demo',
                'demo_google@espacioterapeutico.net',
                'demo.google'
            ))
            db.commit()
    except Exception:
        pass

    # Migración automática de pacientes
    cursor.execute("PRAGMA table_info(pacientes)")
    cols_pac = [row[1] for row in cursor.fetchall()]
    if cols_pac:
        if 'estado' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN estado TEXT DEFAULT 'Activo'")
        if 'telefono' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN telefono TEXT")
        if 'email' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN email TEXT")
        if 'username' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN username TEXT")
        if 'password_hash' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN password_hash TEXT")
        if 'pregunta_seguridad_1' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN pregunta_seguridad_1 TEXT")
        if 'respuesta_seguridad_1_hash' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN respuesta_seguridad_1_hash TEXT")
        if 'pregunta_seguridad_2' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN pregunta_seguridad_2 TEXT")
        if 'respuesta_seguridad_2_hash' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN respuesta_seguridad_2_hash TEXT")
        if 'psicologo_id' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN psicologo_id INTEGER")
        if 'costo_personalizado' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN costo_personalizado REAL")
        if 'moneda_personalizada' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN moneda_personalizada TEXT")
        if 'costo_paquete_personalizado' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN costo_paquete_personalizado REAL")
        if 'sesiones_paquete_personalizado' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN sesiones_paquete_personalizado INTEGER")
        if 'pais' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN pais TEXT")
        if 'ciudad' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN ciudad TEXT")
        if 'etiqueta' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
        if 'pre_entrevista_extra' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN pre_entrevista_extra TEXT")
        if 'consentimiento_preentrevista_fecha' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN consentimiento_preentrevista_fecha TEXT")
        if 'consentimiento_preentrevista_json' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN consentimiento_preentrevista_json TEXT")
        try:
            cursor.execute("PRAGMA table_info(usuarios)")
            if 'pre_entrevista_config' not in [r[1] for r in cursor.fetchall()]:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN pre_entrevista_config TEXT")
        except Exception:
            pass
        if 'terminos_aceptados' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN terminos_aceptados INTEGER DEFAULT 0")
        if 'fecha_aceptacion_terminos' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN fecha_aceptacion_terminos TEXT")
        if 'zona_horaria' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN zona_horaria TEXT DEFAULT 'America/Caracas'")
        if 'utc_offset' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN utc_offset INTEGER DEFAULT 240")
        if 'notas_baja' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN notas_baja TEXT")
        if 'fecha_baja' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN fecha_baja TEXT")
        if 'archivo_respaldo_baja' not in cols_pac:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN archivo_respaldo_baja TEXT")
        
        # Asegurar que todos los consultantes antiguos tengan terminos_aceptados = 0 y psicologo_id por defecto si son NULL
        cursor.execute("UPDATE pacientes SET terminos_aceptados = 0 WHERE terminos_aceptados IS NULL")
        cursor.execute("UPDATE pacientes SET psicologo_id = 1 WHERE psicologo_id IS NULL")
        
        # Sincronizar consultantes que pertenecen a otros psicólogos según sus citas en agenda
        try:
            cursor.execute("""
                UPDATE pacientes 
                SET psicologo_id = (
                    SELECT af.creado_por_user_id 
                    FROM agenda_finanzas af 
                    WHERE af.paciente_id = pacientes.id 
                      AND af.creado_por_user_id IS NOT NULL 
                      AND af.creado_por_user_id > 0 
                    ORDER BY af.fecha DESC, af.id DESC LIMIT 1
                )
                WHERE id IN (
                    SELECT DISTINCT af.paciente_id 
                    FROM agenda_finanzas af 
                    WHERE af.creado_por_user_id IS NOT NULL 
                      AND af.creado_por_user_id > 0 
                      AND af.creado_por_user_id != 1
                ) AND (psicologo_id IS NULL OR psicologo_id = 1)
            """)
            db.commit()
        except Exception:
            pass
        
        # Normalizar fechas con barras en agenda_finanzas a formato ISO YYYY-MM-DD
        cursor.execute("SELECT id, fecha FROM agenda_finanzas WHERE fecha LIKE '%/%'")
        slash_rows = cursor.fetchall()
        for r_slash in slash_rows:
            norm_f = normalize_date_str(r_slash['fecha'])
            cursor.execute("UPDATE agenda_finanzas SET fecha = ? WHERE id = ?", (norm_f, r_slash['id']))
        db.commit()

    # Migración automática de pizarra_terapeutica
    cursor.execute("PRAGMA table_info(pizarra_terapeutica)")
    cols_piz = [row[1] for row in cursor.fetchall()]
    if cols_piz:
        if 'estado_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN estado_animo TEXT")
        if 'comentario_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN comentario_animo TEXT")
        if 'emoji_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN emoji_animo TEXT")
        db.commit()
        
    # Migración automática de agenda_finanzas
    cursor.execute("PRAGMA table_info(agenda_finanzas)")
    cols_fin = [row[1] for row in cursor.fetchall()]
    if cols_fin:
        if 'cantidad_sesiones' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN cantidad_sesiones INTEGER DEFAULT 1")
        if 'referencia' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN referencia TEXT")
        if 'metodo_pago' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN metodo_pago TEXT")
        if 'fecha_pago' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN fecha_pago TEXT")
        if 'confirmada' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN confirmada INTEGER DEFAULT 0")
        if 'confirmacion_enviada_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN confirmacion_enviada_wa INTEGER DEFAULT 0")
        if 'recordatorio_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN recordatorio_enviado_wa INTEGER DEFAULT 0")
        if 'reagendamiento_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN reagendamiento_enviado_wa INTEGER DEFAULT 0")
        if 'cierre_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN cierre_enviado_wa INTEGER DEFAULT 0")
        if 'fecha_vencimiento_paquete' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN fecha_vencimiento_paquete TEXT")
        if 'aviso_vencimiento_enviado_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN aviso_vencimiento_enviado_wa INTEGER DEFAULT 0")
        if 'respuesta_enviada_wa' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN respuesta_enviada_wa INTEGER DEFAULT 0")
        if 'token_confirmacion' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN token_confirmacion TEXT")
        if 'consultorio_nombre' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN consultorio_nombre TEXT")
        if 'hora_paciente' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN hora_paciente TEXT")
        if 'descartar_evolucion' not in cols_fin:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN descartar_evolucion INTEGER DEFAULT 0")
        db.commit()
        
    # Crear tabla de tarifas por país
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tarifas_pais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER NOT NULL,
            pais TEXT NOT NULL,
            modalidad TEXT NOT NULL,
            costo_individual REAL NOT NULL,
            costo_paquete REAL,
            sesiones_paquete INTEGER,
            moneda TEXT NOT NULL,
            FOREIGN KEY (psicologo_id) REFERENCES usuarios(id) ON DELETE CASCADE,
            UNIQUE(psicologo_id, pais, modalidad)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS web_push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            patient_id INTEGER,
            endpoint TEXT UNIQUE,
            p256dh TEXT,
            auth TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Migración automática de citas (recordatorio_enviado_wa y confirmacion_enviada_wa)
    cursor.execute("PRAGMA table_info(citas)")
    cols_citas = [row[1] for row in cursor.fetchall()]
    if cols_citas:
        if 'recordatorio_enviado_wa' not in cols_citas:
            cursor.execute("ALTER TABLE citas ADD COLUMN recordatorio_enviado_wa INTEGER DEFAULT 0")
        if 'confirmacion_enviada_wa' not in cols_citas:
            cursor.execute("ALTER TABLE citas ADD COLUMN confirmacion_enviada_wa INTEGER DEFAULT 0")
        if 'reagendamiento_enviado_wa' not in cols_citas:
            cursor.execute("ALTER TABLE citas ADD COLUMN reagendamiento_enviado_wa INTEGER DEFAULT 0")
        db.commit()
        
    # Sincronización inteligente de sesiones huérfanas y auto-reparación de filas de finanzas
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sesiones'")
    if cursor.fetchone():
        cursor.execute("""
            SELECT s.id, s.paciente_id, s.fecha, s.modalidad, s.estado
            FROM sesiones s
            LEFT JOIN agenda_finanzas af ON s.agenda_id = af.id
            WHERE s.agenda_id IS NULL OR af.id IS NULL
        """)
        missing = cursor.fetchall()
        if missing:
            for row in missing:
                session_id = row[0]
                patient_id = row[1]
                fecha = row[2]
                modalidad = row[3]
                estado = row[4]
                fecha_str = str(fecha)[:10] if fecha else ''
                
                # Primero verificar si YA existe una fila legítima en agenda_finanzas para ese paciente y fecha
                cursor.execute("""
                    SELECT id FROM agenda_finanzas
                    WHERE paciente_id = ? AND fecha LIKE ?
                    ORDER BY (monto > 0) DESC, id ASC LIMIT 1
                """, (patient_id, f"{fecha_str}%"))
                existing_af = cursor.fetchone()
                if existing_af:
                    cursor.execute("UPDATE sesiones SET agenda_id = ? WHERE id = ?", (existing_af[0], session_id))
                else:
                    # Si no existe ninguna fila, crearla como Paga / Consumida (histórica sin deuda)
                    cursor.execute("""
                        INSERT INTO agenda_finanzas (
                            paciente_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago,
                            control_uso, fecha_liquidacion, cantidad_sesiones, referencia, metodo_pago, fecha_pago
                        ) VALUES (?, ?, '00:00', ?, 0.0, 'USD', 'Paga', 'Consumida', ?, 1, 'Registro clínico histórico / Sin deuda', 'Histórico', ?)
                    """, (patient_id, fecha, modalidad, fecha, fecha))
                    agenda_id = cursor.lastrowid
                    cursor.execute("UPDATE sesiones SET agenda_id = ? WHERE id = ?", (agenda_id, session_id))
            db.commit()

        # Limpieza y curación de filas fantasma con monto 0.0 marcadas erróneamente como 'Pendiente'
        try:
            cursor.execute("""
                SELECT af.id, af.paciente_id, af.fecha
                FROM agenda_finanzas af
                WHERE af.estado_pago = 'Pendiente' AND (af.monto IS NULL OR af.monto <= 0.0)
            """)
            ghosts = cursor.fetchall()
            for g in ghosts:
                g_id = g[0]
                g_pac = g[1]
                g_fecha = str(g[2])[:10] if g[2] else ''
                
                cursor.execute("""
                    SELECT id FROM agenda_finanzas
                    WHERE paciente_id = ? AND fecha LIKE ? AND id != ?
                    ORDER BY (monto > 0) DESC, id ASC LIMIT 1
                """, (g_pac, f"{g_fecha}%", g_id))
                existing = cursor.fetchone()
                if existing:
                    cursor.execute("UPDATE sesiones SET agenda_id = ? WHERE agenda_id = ?", (existing[0], g_id))
                    cursor.execute("DELETE FROM agenda_finanzas WHERE id = ?", (g_id,))
                else:
                    cursor.execute("""
                        UPDATE agenda_finanzas 
                        SET estado_pago = 'Paga', control_uso = 'Consumida', monto = 0.0,
                            metodo_pago = 'Histórico', referencia = 'Registro clínico histórico / Sin deuda'
                        WHERE id = ?
                    """, (g_id,))
            db.commit()
        except Exception as _clean_err:
            print(f"[AVISO] Error en auto-reparación de finanzas: {_clean_err}", flush=True)
            
    # Inicializar disponibilidad horaria predeterminada si no existe
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'disponibilidad_horarios'")
    if not cursor.fetchone():
        default_avail = """[
          {"dia": 1, "nombre": "Lunes", "activo": true, "horas": ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]},
          {"dia": 2, "nombre": "Martes", "activo": true, "horas": ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]},
          {"dia": 3, "nombre": "Miércoles", "activo": true, "horas": ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]},
          {"dia": 4, "nombre": "Jueves", "activo": true, "horas": ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]},
          {"dia": 5, "nombre": "Viernes", "activo": true, "horas": ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]},
          {"dia": 6, "nombre": "Sábado", "activo": false, "horas": []},
          {"dia": 0, "nombre": "Domingo", "activo": false, "horas": []}
        ]"""
        cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('disponibilidad_horarios', ?)", (default_avail,))
    # Asegurar existencia de la tabla pizarra_terapeutica
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pizarra_terapeutica (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            contenido TEXT NOT NULL,
            archivo_adjunto TEXT,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registro_consumo_pantalla (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha_registro TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            dispositivos TEXT,
            tiempo_uso TEXT,
            aplicaciones TEXT,
            tipo_contenido TEXT,
            estado_emocional_posterior TEXT,
            interferencia_actividad TEXT,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("PRAGMA table_info(pizarra_terapeutica)")
    cols_piz = [row[1] for row in cursor.fetchall()]
    if cols_piz:
        if 'archivo_adjunto' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN archivo_adjunto TEXT")
        if 'estado_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN estado_animo TEXT")
        if 'comentario_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN comentario_animo TEXT")
        if 'emoji_animo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN emoji_animo TEXT")
        if 'respuesta_psicologo' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN respuesta_psicologo TEXT")
        if 'fecha_respuesta' not in cols_piz:
            cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN fecha_respuesta TEXT")
    db.commit()

    # Tabla de Bloqueos de Agenda Específicos (Eventos Personales / Convocatorias)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bloqueos_agenda_especificos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora_inicio TEXT,
            hora_fin TEXT,
            motivo TEXT,
            todo_el_dia INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (psicologo_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    db.commit()

    cursor.execute("PRAGMA table_info(bloqueos_agenda_especificos)")
    cols_blk = [c[1] for c in cursor.fetchall()]
    if 'modalidad' not in cols_blk:
        cursor.execute("ALTER TABLE bloqueos_agenda_especificos ADD COLUMN modalidad TEXT DEFAULT 'Todas'")
    if 'fecha_fin' not in cols_blk:
        cursor.execute("ALTER TABLE bloqueos_agenda_especificos ADD COLUMN fecha_fin TEXT")
    db.commit()

    # Asegurar existencia de la tabla notificaciones
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notificaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            tipo TEXT NOT NULL,
            titulo TEXT NOT NULL,
            mensaje TEXT NOT NULL,
            fecha TEXT NOT NULL,
            leida INTEGER DEFAULT 0,
            link TEXT NOT NULL
        )
    """)
    cursor.execute("PRAGMA table_info(notificaciones)")
    cols_notif = [row[1] for row in cursor.fetchall()]
    if 'user_id' not in cols_notif:
        cursor.execute("ALTER TABLE notificaciones ADD COLUMN user_id INTEGER")
    cursor.execute("UPDATE notificaciones SET user_id = 1 WHERE user_id IS NULL")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notificaciones_pacientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            tipo TEXT,
            titulo TEXT NOT NULL,
            mensaje TEXT NOT NULL,
            link TEXT,
            icon TEXT,
            fecha TEXT NOT NULL,
            leida INTEGER DEFAULT 0
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registro_cumpleanos_enviados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            psicologo_id INTEGER NOT NULL,
            ano INTEGER NOT NULL,
            fecha_envio TEXT NOT NULL,
            telefono TEXT,
            UNIQUE(paciente_id, ano)
        )
    """)
    db.commit()
    # Asegurar existencia de la tabla soporte
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS soporte (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER,
            rol_remitente TEXT,
            nombre_remitente TEXT,
            email_remitente TEXT,
            mensaje TEXT NOT NULL,
            fecha TEXT NOT NULL,
            leido INTEGER DEFAULT 0
        )
    """)
    # Asegurar existencia de la tabla pagos_notificados
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pagos_notificados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            monto REAL NOT NULL,
            moneda TEXT NOT NULL,
            metodo TEXT NOT NULL,
            referencia TEXT,
            fecha TEXT NOT NULL,
            estado TEXT DEFAULT 'Pendiente de verificación',
            motivo_rechazo TEXT,
            fecha_registro TEXT NOT NULL,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    # Inicializar plantillas de mensaje si no existen
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_confirmacion'")
    row = cursor.fetchone()
    if not row:
        cursor.execute("INSERT INTO configuracion (clave, valor) VALUES ('msg_confirmacion', ?)",
                       ("Hola {nombre}, espero te encuentres muy bien. Te escribo para recordar nuestra próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\nPor favor haz clic en el siguiente enlace para confirmar, reprogramar o cancelar tu asistencia:\n{link_confirmacion}\n\n¡Gracias!",))
    elif '{link_confirmacion}' not in row['valor']:
        cursor.execute("UPDATE configuracion SET valor = ? WHERE clave = 'msg_confirmacion'",
                       ("Hola {nombre}, espero te encuentres muy bien. Te escribo para recordar nuestra próxima sesión agendada para el *{fecha}* a las *{hora}* en modalidad *{modalidad}*.\n\nPor favor haz clic en el siguiente enlace para confirmar, reprogramar o cancelar tu asistencia:\n{link_confirmacion}\n\n¡Gracias!",))
                       
                       
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_recordatorio'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO configuracion (clave, valor) VALUES ('msg_recordatorio', ?)",
                       ("Hola {nombre}, te recuerdo que hoy tenemos nuestra sesión programada a las {hora} ({modalidad}). ¡Te espero!",))
                       
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_cierre'")
    row_cierre = cursor.fetchone()
    if not row_cierre:
        cursor.execute("INSERT INTO configuracion (clave, valor) VALUES ('msg_cierre', ?)",
                       ("Hola *{nombre}*, gracias por compartir el espacio terapéutico hoy. 🌿\n\n📌 *Tus compromisos y tareas para esta semana:*\n{tareas}\n\nSi deseas agendar tu próxima sesión, puedes hacerlo desde tu portal o a través del siguiente enlace:\nhttps://www.espacioterapeutico.net/agendar/psic.paulomora",))
    elif '{tareas}' not in row_cierre['valor']:
        cursor.execute("UPDATE configuracion SET valor = ? WHERE clave = 'msg_cierre'",
                       ("Hola *{nombre}*, gracias por compartir el espacio terapéutico hoy. 🌿\n\n📌 *Tus compromisos y tareas para esta semana:*\n{tareas}\n\nSi deseas agendar tu próxima sesión, puedes hacerlo desde tu portal o a través del siguiente enlace:\nhttps://www.espacioterapeutico.net/agendar/psic.paulomora",))
    
    # Asegurar existencia de la tabla historial_reprogramaciones
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS historial_reprogramaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            agenda_id INTEGER,
            fecha_anterior TEXT NOT NULL,
            hora_anterior TEXT NOT NULL,
            fecha_nueva TEXT NOT NULL,
            hora_nueva TEXT NOT NULL,
            modificado_por TEXT DEFAULT 'Paciente',
            motivo TEXT,
            fecha_registro TEXT NOT NULL,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    
    # Índices de aceleración para consultas financieras y de agenda
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agenda_paciente_estado ON agenda_finanzas(paciente_id, estado_pago)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agenda_fecha ON agenda_finanzas(fecha)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agenda_fecha_liq ON agenda_finanzas(fecha_liquidacion)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_sesiones_paciente ON sesiones(paciente_id, fecha)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_historial_reprog_paciente ON historial_reprogramaciones(paciente_id)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS citas_canceladas_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agenda_id INTEGER,
            token_confirmacion TEXT UNIQUE,
            paciente_id INTEGER,
            psicologo_id INTEGER,
            paciente_nombre TEXT,
            psicologo_nombre TEXT,
            psicologo_slug TEXT,
            psicologo_telefono TEXT,
            fecha_cita TEXT,
            hora_cita TEXT,
            tipo_consulta TEXT,
            motivo_cancelacion TEXT,
            fecha_cancelacion DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_token ON citas_canceladas_log(token_confirmacion)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_agenda ON citas_canceladas_log(agenda_id)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS web_push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            patient_id INTEGER,
            endpoint TEXT NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fcm_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            patient_id INTEGER,
            token TEXT UNIQUE
        )
    """)

    # Pre-cargar configuracion por defecto de Firebase FCM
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
    cursor.execute("INSERT OR IGNORE INTO configuracion (clave, valor) VALUES ('firebase_config', ?)", (_def_cfg,))
    cursor.execute("INSERT OR IGNORE INTO configuracion (clave, valor) VALUES ('firebase_vapid_key', ?)", (_def_vapid,))

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS modulos_terapeuticos_paciente (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            modulo_clave TEXT NOT NULL,
            activo INTEGER DEFAULT 1,
            configuracion_json TEXT,
            fecha_asignacion DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, modulo_clave)
        )
    """)
    try:
        cursor.execute("SELECT token_confirmacion FROM agenda_finanzas LIMIT 1")
    except sqlite3.OperationalError:
        try:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN token_confirmacion TEXT")
        except:
            pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_sueno (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            situaciones_dia TEXT,
            emociones_dia TEXT,
            proceso_dormir TEXT,
            hora_dormi TEXT,
            desperto_noche INTEGER DEFAULT 0,
            cant_despertares INTEGER DEFAULT 0,
            hora_desperto TEXT,
            senti_descanso INTEGER DEFAULT 1,
            somnolencia_dia INTEGER DEFAULT 0,
            pesadez_dia INTEGER DEFAULT 0,
            agotamiento_dia INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, fecha)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_ansiedad (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            nivel_ansiedad INTEGER NOT NULL,
            sintomas_json TEXT,
            situacion_desencadenante TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, fecha)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_sobriedad (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            sobrio INTEGER NOT NULL,
            nivel_ansiedad INTEGER,
            disparador_emocional TEXT,
            notas TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, fecha)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS adherencia_medicamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            nombre_medicamento TEXT NOT NULL,
            dosis TEXT,
            hora_prescrita TEXT,
            activo INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS adherencia_registros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            medicamento_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            tomado INTEGER NOT NULL,
            hora_tomado TEXT,
            notas TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            FOREIGN KEY (medicamento_id) REFERENCES adherencia_medicamentos(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, medicamento_id, fecha)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS activacion_actividades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            psicologo_id INTEGER,
            categoria TEXT NOT NULL,
            nombre_actividad TEXT NOT NULL,
            activa INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS activacion_registros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            actividad_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            completada INTEGER NOT NULL,
            notas TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            FOREIGN KEY (actividad_id) REFERENCES activacion_actividades(id) ON DELETE CASCADE,
            UNIQUE(paciente_id, actividad_id, fecha)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_ingesta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            tipo_comida TEXT NOT NULL,
            descripcion_plato TEXT,
            apetito_previo INTEGER DEFAULT 5,
            saciedad INTEGER DEFAULT 5,
            contexto TEXT,
            afectividad TEXT,
            pensamiento TEXT,
            conductas_json TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_cognitivos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            situacion TEXT NOT NULL,
            pensamiento TEXT NOT NULL,
            emocion_sensacion TEXT,
            conducta TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registros_mood_tracker (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            emociones_json TEXT NOT NULL,
            situaciones_detonantes TEXT,
            intensidad INTEGER DEFAULT 3,
            accion_conducta TEXT,
            fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_rmt_paciente_fecha ON registros_mood_tracker(paciente_id, fecha)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS configuracion (
            clave TEXT PRIMARY KEY,
            valor TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS examenes_mentales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER NOT NULL,
            paciente_id INTEGER NOT NULL,
            fecha_evaluacion TEXT NOT NULL,
            medio_evaluacion TEXT NOT NULL,
            datos_evaluacion_json TEXT NOT NULL,
            observaciones_generales TEXT,
            fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (psicologo_id) REFERENCES usuarios(id) ON DELETE CASCADE,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tokens_herramientas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT UNIQUE NOT NULL,
            paciente_id INTEGER NOT NULL,
            psicologo_id INTEGER NOT NULL,
            herramienta_tipo TEXT NOT NULL,
            fecha_programada DATE DEFAULT CURRENT_DATE,
            fecha_expiracion DATETIME NOT NULL,
            usado INTEGER DEFAULT 0,
            fecha_completado DATETIME NULL,
            fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE,
            FOREIGN KEY (psicologo_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    # Migraciones para tokens_herramientas (por si ya existia antes de agregar las nuevas columnas)
    cursor.execute("PRAGMA table_info(tokens_herramientas)")
    th_cols = [r_col[1] for r_col in cursor.fetchall()]
    if 'fecha_completado' not in th_cols:
        cursor.execute("ALTER TABLE tokens_herramientas ADD COLUMN fecha_completado DATETIME NULL")
    if 'fecha_registro' not in th_cols:
        cursor.execute("ALTER TABLE tokens_herramientas ADD COLUMN fecha_registro DATETIME NULL")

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

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS solicitudes_fuera_horario (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        psicologo_id INTEGER NOT NULL,
        paciente_id INTEGER,
        nombres TEXT NOT NULL,
        apellidos TEXT,
        cedula TEXT,
        telefono TEXT NOT NULL,
        email TEXT,
        tipo_consulta TEXT NOT NULL,
        fecha TEXT NOT NULL,
        hora_inicio TEXT NOT NULL,
        hora_fin TEXT NOT NULL,
        duracion_minutos INTEGER DEFAULT 50,
        monto REAL NOT NULL DEFAULT 0.0,
        moneda TEXT NOT NULL DEFAULT 'USD',
        estado TEXT NOT NULL DEFAULT 'Pendiente',
        motivo_rechazo TEXT,
        agenda_id INTEGER,
        creado_en DATETIME DEFAULT CURRENT_TIMESTAMP,
        respondido_en DATETIME,
        FOREIGN KEY (psicologo_id) REFERENCES usuarios(id),
        FOREIGN KEY (paciente_id) REFERENCES pacientes(id),
        FOREIGN KEY (agenda_id) REFERENCES agenda_finanzas(id)
    )
    """)
    
    # Parche automático de migración y normalización de datos para bases de datos viejas o restauradas
    try:
        cursor.execute("""
            UPDATE agenda_finanzas 
            SET control_uso = 'Consumida' 
            WHERE estado_pago = 'Paga' 
              AND (tipo_consulta IS NULL OR (tipo_consulta NOT LIKE '%Prepago%' AND tipo_consulta NOT LIKE '%Paquete%'))
        """)
        cursor.execute("UPDATE pacientes SET terminos_aceptados = 0 WHERE terminos_aceptados IS NULL")
        cursor.execute("UPDATE pacientes SET psicologo_id = 1 WHERE psicologo_id IS NULL")
        
        # Ejecución del sistema de migraciones versionadas y propagación de reglas
        try:
            from migrations import run_migrations
            run_migrations(db)
        except Exception as _mig_err:
            print(f"[MIGRATION] Error al ejecutar migraciones: {_mig_err}")
            
        ensure_usuarios_columns(db)
        ensure_tests_tables(db)

        def_landing_defaults = [
            ('landing_hero_title', 'Espacio Terapéutico'),
            ('landing_hero_subtitle', 'Red Profesional de Salud Mental y Gestión Clínica Integrada'),
            ('landing_quienes_somos', 'Somos una red de profesionales de la psicología enfocados en brindar acompañamiento terapéutico humano, ético y accesible. Nuestra plataforma integra tecnología avanzada para garantizar privacidad, agendamiento en vivo 24/7 y seguimiento personalizado en cada etapa del proceso.'),
            ('landing_mision', 'Promover el bienestar emocional y la salud mental ofreciendo espacios terapéuticos seguros, accesibles y profesionales, apoyados en herramientas clínicas digitales de vanguardia.'),
            ('landing_vision', 'Consolidarnos como la red de salud mental de referencia, conectando a consultantes con terapeutas altamente calificados a través de un ecosistema clínico seguro, transparente y accesible.'),
            ('landing_footer_text', 'Espacio Terapéutico — Todos los derechos reservados.')
        ]
        for key_d, val_d in def_landing_defaults:
            cursor.execute("INSERT OR IGNORE INTO configuracion (clave, valor) VALUES (?, ?)", (key_d, val_d))
        
        # Parches de consistencia y desvinculación:
        # 1. Limpiar notificaciones de respuestas de pizarra dirigidas a pacientes que quedaron históricamente en la tabla de psicólogos
        cursor.execute("DELETE FROM notificaciones WHERE titulo LIKE '%Tu Psicólogo%' OR mensaje LIKE '%Tu psicólogo%'")
        
        # 2. Reasignar a María Prado de la cuenta de prueba Valeria (id 29) a Paulo Mora (id 1)
        cursor.execute("UPDATE pacientes SET psicologo_id = 1 WHERE (id = 210 OR cedula = 'V30146043' OR (LOWER(nombres) LIKE '%maría%' AND LOWER(apellidos) LIKE '%prado%')) AND psicologo_id = 29")
        cursor.execute("UPDATE agenda SET psicologo_id = 1 WHERE paciente_id IN (SELECT id FROM pacientes WHERE id = 210 OR cedula = 'V30146043') AND psicologo_id = 29")
        
        # 3. Ocultar cuenta demo psicologa.valeria del directorio público y registro
        cursor.execute("UPDATE usuarios SET mostrar_en_directorio = 0 WHERE username = 'psicologa.valeria'")

        ensure_demo_user(db)
    except Exception as _patch_err:
        print(f"Aviso en parche de datos automático: {_patch_err}")

    cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('schema_version', ?)", (CURRENT_SCHEMA_VER,))
    db.commit()
        
    db.close()

def ensure_demo_user(db):
    try:
        cursor = db.cursor()
        cursor.execute("SELECT id FROM usuarios WHERE username = 'psicologa.valeria'")
        row = cursor.fetchone()
        if row:
            return
        
        from werkzeug.security import generate_password_hash
        from datetime import datetime, timedelta
        
        psychologist_username = "psicologa.valeria"
        psychologist_pass = "Prueba2026!"
        psychologist_pass_hash = generate_password_hash(psychologist_pass)

        disponibilidad_json = json.dumps({
            "Lunes": ["08:00", "09:00", "10:00", "11:00", "14:00", "15:00", "16:00"],
            "Miércoles": ["08:00", "09:00", "10:00", "11:00", "14:00", "15:00", "16:00"],
            "Viernes": ["08:00", "09:00", "10:00", "11:00", "14:00", "15:00"]
        }, ensure_ascii=False)

        visual_cfg_json = json.dumps({
            "dias_laborables": ["Lunes", "Miércoles", "Viernes"],
            "hora_inicio": "08:00",
            "hora_fin": "17:00",
            "duracion_sesion": 50,
            "descanso": 10
        }, ensure_ascii=False)

        metodos_pago_json = json.dumps([
            {"tipo": "Pago Móvil", "banco": "Banco de Venezuela (0102)", "cedula": "V-18492019", "telefono": "0414-1234567"},
            {"tipo": "Zelle", "email": "valeria.mendoza.psico@gmail.com", "titular": "Valeria Mendoza"}
        ], ensure_ascii=False)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        expiry_str = (datetime.now() + timedelta(days=365)).strftime("%Y-%m-%d %H:%M:%S")
        avatar_rel_url = "/static/uploads/psicologo_prueba_avatar.jpg"

        cursor.execute("""
            INSERT INTO usuarios (
                username, password_hash, nombres, apellidos, estudios, federacion,
                foto_titulo, role, activo, fecha_registro, fecha_expiracion_prueba,
                suscripcion_paga, slug, disponibilidad_horarios, configuracion_horarios_visual, metodos_pago
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'psicologo', 1, ?, ?, 1, 'psicologa-valeria-mendoza', ?, ?, ?)
        """, (
            psychologist_username,
            psychologist_pass_hash,
            "Valeria Sofía",
            "Mendoza Rivas",
            "Psicóloga Clínica - Especialista en Terapia Cognitivo-Conductual (TCC), Manejo de Ansiedad y Regulación Emocional",
            "FPV-18492",
            avatar_rel_url,
            now_str,
            expiry_str,
            disponibilidad_json,
            visual_cfg_json,
            metodos_pago_json
        ))
        psych_id = cursor.lastrowid

        patient_username = "camila.perez"
        patient_pass = "Paciente2026!"
        patient_pass_hash = generate_password_hash(patient_pass)

        cursor.execute("""
            INSERT INTO pacientes (
                nombres, apellidos, cedula, pronombre, genero, edad, lugar_nacimiento, fecha_nacimiento,
                residencia_actual, con_quien_reside, nivel_academico, ocupacion, estado_civil, telefono, email,
                antecedentes_medicos_familiares, antecedentes_medicos_personales, antecedentes_psicologicos_familiares,
                antecedentes_psicologicos_personales, asistencia_previa_psicologo, motivo_consulta, expectativas,
                farmacologia, contacto_emergencia_nombre, contacto_emergencia_parentesco, diagnostico,
                username, password_hash, fecha_registro, psicologo_id
            ) VALUES (
                'Camila Andrea', 'Pérez Castillo', 'V-24891023', 'Ella', 'Femenino', 26, 'Caracas', '1999-11-14',
                'Caracas, Venezuela', 'Pareja', 'Licenciatura', 'Diseñadora Gráfica Freelance', 'En relación', '0424-9876543', 'camila.perez.prueba@gmail.com',
                'Hipertensión arterial en rama materna.', 'Sin patologías crónicas. Cuadros migrañosos ocasionales.', 'Madre con antecedentes de ansiedad y somatización.',
                'Estrés académico moderado en 2022 durante entrega de tesis.', 'Sí, 4 sesiones en 2022 por orientación vocacional.', 'Siento episodios de angustia intensa y síntomas físicos de ansiedad (taquicardia, opresión en el pecho) ante entregas de proyectos bajo presión con clientes. Dificultad para conciliar el sueño por pensamientos rumiantes sobre el rendimiento.', 'Aprender técnicas efectivas de autorregulación emocional, reestructurar pensamientos de autoexigencia y mejorar la calidad del descanso.',
                'Ninguna en la actualidad.', 'Carlos Eduardo Pérez', 'Hermano', 'Trastorno de Ansiedad Generalizada (TAG) leve con rasgos de perfeccionismo disfuncional (CIE-10: F41.1)',
                ?, ?, ?, ?
            )
        """, (patient_username, patient_pass_hash, now_str, psych_id))
        patient_id = cursor.lastrowid

        past_date = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
        cursor.execute("""
            INSERT INTO sesiones (
                paciente_id, fecha, modalidad, estado, resumen, tareas_asignadas,
                recursos_entregados, anotaciones_proxima, compromisos_psicologo, diagnostico
            ) VALUES (?, ?, 'Online', 'Realizada', ?, ?, ?, ?, ?, ?)
        """, (
            patient_id,
            past_date,
            "Evaluación inicial y psicoeducación sobre la curva de ansiedad. La consultante expresa elevada autoexigencia ante plazos de entrega. Se aplicó escala HAD-A (puntaje 11/21 - Ansiedad Leve/Moderada). Se identifican pensamientos automáticos distorsionados de tipo 'todo o nada'.",
            "1) Registro diario de pensamientos automáticos en el módulo cognitivo. 2) Respiración diafragmática 4-7-8 durante 5 minutos antes de dormir.",
            "Guía PDF en Higiene del Sueño y Plantilla de Reestructuración Cognitiva.",
            "Revisar registros de ansiedad y sueño, profundizar en creencias nucleares de perfeccionismo.",
            "Enviar recordatorio de la guía de sueño por la plataforma.",
            "Trastorno de Ansiedad Generalizada (TAG) leve (F41.1)"
        ))

        next_date = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
        cursor.execute("""
            INSERT INTO agenda_finanzas (
                paciente_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago, confirmada, metodo_pago
            ) VALUES (?, ?, '10:00 AM', 'Terapia Individual Online', 35.00, 'USD', 'Pagado', 1, 'Zelle')
        """, (patient_id, next_date))

        for tool_clave in ['sueno', 'ansiedad', 'pantalla']:
            cursor.execute("""
                INSERT INTO modulos_terapeuticos_paciente (paciente_id, modulo_clave, activo, fecha_asignacion)
                VALUES (?, ?, 1, ?)
            """, (patient_id, tool_clave, now_str))

        db.commit()
    except Exception as _demo_err:
        print(f"Aviso en ensure_demo_user: {_demo_err}")

_db_initialized_flag = False

@app.before_request
def enforce_https_and_www_in_prod():
    """Fuerza HTTPS en producción sin rebotar entre dominios para evitar que la app de Android muestre la barra de navegación."""
    try:
        host = (request.host or '').lower().split(':')[0]
        if host in ('espacioterapeutico.net', 'www.espacioterapeutico.net'):
            proto = request.headers.get('X-Forwarded-Proto', request.scheme or 'http').lower()
            if proto != 'https' and request.method in ('GET', 'HEAD'):
                qs = f"?{request.query_string.decode('utf-8', 'ignore')}" if request.query_string else ""
                return redirect(f"https://{host}{request.path}{qs}", code=301)
    except Exception:
        pass

@app.before_request
def ensure_db_initialized():
    global _db_initialized_flag
    if not _db_initialized_flag:
        _db_initialized_flag = True
        try:
            init_db()
        except Exception as _db_err:
            print(f"Advertencia al inicializar BD: {_db_err}")

_last_seen_user_ts = {}
_ultimo_acceso_col_ensured = False

def ensure_ultimo_acceso_column(db):
    global _ultimo_acceso_col_ensured
    if _ultimo_acceso_col_ensured:
        return
    try:
        cols = [r[1] for r in db.execute("PRAGMA table_info(usuarios)").fetchall()]
        if 'ultimo_acceso' not in cols:
            db.execute("ALTER TABLE usuarios ADD COLUMN ultimo_acceso TEXT")
            db.commit()
        _ultimo_acceso_col_ensured = True
    except Exception as _ec:
        print("[ULTIMO_ACCESO] Error asegurando columna:", _ec)

@app.before_request
def track_psychologist_last_connection():
    """Registra la última conexión de usuarios/psicólogos autenticados (máx. 1 escritura cada 60s)."""
    try:
        uid = session.get('user_id')
        if not uid:
            return
        if request.path.startswith('/static/'):
            return
        import time as _t
        now_ts = _t.time()
        prev_ts = _last_seen_user_ts.get(uid, 0)
        if now_ts - prev_ts < 60:
            return
        from datetime import datetime as _dt, timedelta as _td
        try:
            import zoneinfo as _zi
            now_local = _dt.now(_zi.ZoneInfo("America/Caracas"))
        except Exception:
            now_local = _dt.utcnow() - _td(hours=4)
        now_str = now_local.strftime("%Y-%m-%d %H:%M:%S")
        db = get_db()
        ensure_ultimo_acceso_column(db)
        db.execute("UPDATE usuarios SET ultimo_acceso = ? WHERE id = ?", (now_str, uid))
        db.commit()
        _last_seen_user_ts[uid] = now_ts
    except Exception as _te:
        print("[ULTIMO_ACCESO] Error actualizando:", _te)

@app.before_request
def enforce_superadmin_pin_lock():
    """Exige desbloqueo con clave secundaria de SuperAdmin para cualquier ruta /api/superadmin/*."""
    path = request.path or ''
    if not path.startswith('/api/superadmin/'):
        return
    # Rutas del propio flujo de desbloqueo / consulta de métodos de pago públicos para terapeutas
    exempt_exact = (
        '/api/superadmin/pin-status',
        '/api/superadmin/pin-setup',
        '/api/superadmin/pin-unlock',
        '/api/superadmin/pin-lock',
        '/api/superadmin/pin-change',
        '/api/superadmin/drive-backup/callback',
    )
    if path in exempt_exact:
        return
    if request.method == 'GET' and path in (
        '/api/superadmin/subscription/payment-methods',
        '/api/superadmin/subscription-payment-methods',
    ):
        return
    if session.get('role') not in ('superadmin', 'admin'):
        return jsonify({'error': 'Acceso denegado.'}), 403
    if not session.get('superadmin_unlocked'):
        return jsonify({
            'error': 'Acceso a SuperAdmin protegido. Ingresa tu clave de SuperAdmin para continuar.',
            'superadmin_locked': True
        }), 403

FIREBASE_DB_URL = "https://espacio-terapeutico-default-rtdb.firebaseio.com"

def notify_patient(patient_id, titulo, mensaje, link='#', icon='🔔', tipo='general'):
    """
    Registra la notificación en SQLite (notificaciones_pacientes) y la despacha
    de forma garantizada mediante Push multidispositivo (FCM / WebPush) y Firebase RTDB.
    """
    if not patient_id:
        return
    try:
        from datetime import datetime
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn = sqlite3.connect(DATABASE, timeout=20.0)
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS notificaciones_pacientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paciente_id INTEGER NOT NULL,
                tipo TEXT,
                titulo TEXT NOT NULL,
                mensaje TEXT NOT NULL,
                link TEXT,
                icon TEXT,
                fecha TEXT NOT NULL,
                leida INTEGER DEFAULT 0
            )
        """)
        c.execute("""
            INSERT INTO notificaciones_pacientes (paciente_id, tipo, titulo, mensaje, link, icon, fecha, leida)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
        """, (int(patient_id), tipo, titulo, mensaje, link, icon, now_str))
        conn.commit()
        conn.close()
    except Exception as _e_db_notif:
        print(f"Error guardando notificación en BD para paciente #{patient_id}: {_e_db_notif}")

    # Despachar notificación Push Web/FCM y Firebase RTDB en hilo background
    def _send_push():
        try:
            with app.app_context():
                send_webpush_notification(patient_id=int(patient_id), title=titulo, body=mensaje, url=link)
        except Exception as _ep:
            print(f"Error enviando WebPush a paciente #{patient_id}: {_ep}")
        # Intento de respaldo a Firebase RTDB
        try:
            import requests
            from datetime import datetime
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            fb_payload = {
                'titulo': titulo,
                'mensaje': mensaje,
                'fecha': now_str,
                'leida': False,
                'link': link,
                'icon': icon,
                'tipo': tipo
            }
            requests.post(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/notificaciones.json", json=fb_payload, timeout=2.0)
        except Exception:
            pass

    import threading
    threading.Thread(target=_send_push, daemon=True).start()

def notify_patient_firebase(patient_id, titulo, mensaje, link='#', icon='🔔'):
    """Wrapper retrocompatible: guarda en SQLite y despacha Push y RTDB."""
    notify_patient(patient_id, titulo, mensaje, link=link, icon=icon, tipo='general')

def restore_patients_from_firebase():
    """Restaura y sincroniza consultantes desde Firebase Realtime Database a SQLite."""
    try:
        import urllib.request
        import json
        req = urllib.request.Request(f"{FIREBASE_DB_URL}/pacientes.json")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            fb_data = json.loads(resp.read().decode('utf-8'))
        if not fb_data or not isinstance(fb_data, dict):
            return
            
        conn = sqlite3.connect(DATABASE, timeout=30.0)
        c = conn.cursor()
        for pid_str, pinfo in fb_data.items():
            if pid_str == 'undefined' or not isinstance(pinfo, dict):
                continue
            try:
                pid = int(pid_str)
            except:
                continue
            
            perfil = pinfo.get('perfil', {})
            if not perfil:
                continue
                
            nombres = perfil.get('nombres', '')
            apellidos = perfil.get('apellidos', '')
            cedula = perfil.get('cedula', '')
            username = perfil.get('username', '')
            password_hash = perfil.get('password_hash', None)
            p1 = perfil.get('pregunta_seguridad_1', None)
            r1 = perfil.get('respuesta_seguridad_1_hash', None)
            p2 = perfil.get('pregunta_seguridad_2', None)
            r2 = perfil.get('respuesta_seguridad_2_hash', None)
            telefono = perfil.get('telefono', None)
            email = perfil.get('email', None)
            
            c.execute("SELECT id FROM pacientes WHERE id = ?", (pid,))
            row = c.fetchone()
            if not row:
                c.execute("""
                    INSERT INTO pacientes (
                        id, nombres, apellidos, cedula, username, password_hash,
                        pregunta_seguridad_1, respuesta_seguridad_1_hash,
                        pregunta_seguridad_2, respuesta_seguridad_2_hash,
                        telefono, email, psicologo_id, fecha_registro
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                """, (pid, nombres, apellidos, cedula, username, password_hash, p1, r1, p2, r2, telefono, email))
            else:
                c.execute("""
                    UPDATE pacientes SET 
                        psicologo_id = COALESCE(psicologo_id, 1),
                        nombres = CASE WHEN ? != '' THEN ? ELSE nombres END,
                        apellidos = CASE WHEN ? != '' THEN ? ELSE apellidos END,
                        username = CASE WHEN ? != '' THEN ? ELSE username END,
                        password_hash = COALESCE(password_hash, ?),
                        pregunta_seguridad_1 = COALESCE(pregunta_seguridad_1, ?),
                        respuesta_seguridad_1_hash = COALESCE(respuesta_seguridad_1_hash, ?),
                        pregunta_seguridad_2 = COALESCE(pregunta_seguridad_2, ?),
                        respuesta_seguridad_2_hash = COALESCE(respuesta_seguridad_2_hash, ?)
                    WHERE id = ?
                """, (nombres, nombres, apellidos, apellidos, username, username, password_hash, p1, r1, p2, r2, pid))
            # Reconciliar citas completadas desde Firebase si se restauró una base de datos antigua
            citas_completadas = pinfo.get('citas_completadas', [])
            if isinstance(citas_completadas, list) and len(citas_completadas) > 0:
                for ag_id in citas_completadas:
                    if isinstance(ag_id, int):
                        c.execute("SELECT id FROM sesiones WHERE agenda_id = ?", (ag_id,))
                        if not c.fetchone():
                            c.execute("SELECT paciente_id, fecha, modalidad FROM agenda_finanzas WHERE id = ?", (ag_id,))
                            ag_row = c.fetchone()
                            if ag_row:
                                c.execute("""
                                    INSERT INTO sesiones (paciente_id, agenda_id, fecha, modalidad, resumen, estado)
                                    VALUES (?, ?, ?, ?, 'Sesión realizada (Reconciliada automáticamente desde respaldo Firebase)', 'Realizada')
                                """, (ag_row[0], ag_id, ag_row[1], ag_row[2] or 'Online'))

        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Error restaurando consultantes desde Firebase: {e}")

def create_auto_cancellation_session(db, paciente_id, agenda_id, fecha, modalidad, estado, resumen_motivo):
    """
    Crea o actualiza automáticamente una nota de evolución ('sesiones') para una cita cancelada.
    """
    if not paciente_id:
        return
    cursor = db.cursor()
    try:
        if agenda_id:
            cursor.execute("SELECT id, estado, resumen, tareas_asignadas FROM sesiones WHERE agenda_id = ?", (agenda_id,))
            existing = cursor.fetchone()
            if existing:
                # Si la sesión ya fue realizada o contiene notas/tareas reales del psicólogo, ¡NUNCA sobreescribir!
                is_realizada = existing['estado'] == 'Realizada'
                has_tasks = bool(existing['tareas_asignadas'] and existing['tareas_asignadas'].strip())
                res_str = str(existing['resumen'] or '')
                has_human_notes = bool(res_str and 'cancelada automáticamente' not in res_str.lower())
                
                if is_realizada or has_tasks or has_human_notes:
                    return

                cursor.execute("""
                    UPDATE sesiones 
                    SET fecha = ?, modalidad = ?, resumen = ?, estado = ?
                    WHERE id = ?
                """, (fecha, modalidad or 'Online', resumen_motivo, estado, existing['id']))
                return
        
        cursor.execute("""
            INSERT INTO sesiones (
                paciente_id, agenda_id, fecha, modalidad, resumen,
                diagnostico, test_aplicados, tareas_asignadas, recursos_entregados,
                anotaciones_proxima, compromisos_psicologo, estado
            ) VALUES (?, ?, ?, ?, ?, '', '', '', '', '', '', ?)
        """, (paciente_id, agenda_id, fecha, modalidad or 'Online', resumen_motivo, estado))
    except Exception as e:
        print("Error al crear evolución automática de cancelación:", e)

def auto_cancel_unconfirmed_sessions(db):
    import sqlite3
    try:
        db.row_factory = sqlite3.Row
    except Exception:
        pass
    cursor = db.cursor()
    try:
        # Garantizar existencia de citas_canceladas_log antes de cualquier consulta
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS citas_canceladas_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agenda_id INTEGER,
                token_confirmacion TEXT UNIQUE,
                paciente_id INTEGER,
                psicologo_id INTEGER,
                paciente_nombre TEXT,
                psicologo_nombre TEXT,
                psicologo_slug TEXT,
                psicologo_telefono TEXT,
                fecha_cita TEXT,
                hora_cita TEXT,
                tipo_consulta TEXT,
                motivo_cancelacion TEXT,
                fecha_cancelacion DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_token ON citas_canceladas_log(token_confirmacion)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_citas_canceladas_agenda ON citas_canceladas_log(agenda_id)")

        from datetime import datetime, timedelta
        import threading
        import requests
        import json
        from routes_pacientes import get_deadline_datetime, create_auto_cancellation_session
        
        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo("America/Caracas")
            now_dt = datetime.now(tz).replace(tzinfo=None)
        except Exception:
            from datetime import timezone
            now_dt = datetime.now(timezone(timedelta(hours=-4))).replace(tzinfo=None)
            
        # Evaluar citas de los últimos 14 días en adelante
        start_date_str = (now_dt - timedelta(days=14)).strftime("%Y-%m-%d")
        
        # Obtener citas no confirmadas en estado 'Agendada' o 'Pendiente'
        cursor.execute("""
            SELECT af.id, af.paciente_id, af.fecha, af.hora, af.hora_paciente, af.tipo_consulta, af.google_event_id, af.token_confirmacion, af.creado_por_user_id, p.nombres, p.apellidos, p.psicologo_id, p.telefono, p.zona_horaria
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.confirmada = 0 
              AND (af.estado_pago IN ('Agendada', 'Pendiente', '') OR af.estado_pago IS NULL)
              AND (af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL)
              AND (af.referencia IS NULL OR (af.referencia NOT LIKE '%Cancelada%' AND af.referencia NOT LIKE '%cancelad%'))
              AND af.id NOT IN (SELECT agenda_id FROM citas_canceladas_log WHERE agenda_id IS NOT NULL)
              AND (COALESCE(af.confirmacion_enviada_wa, 0) = 1 OR p.telefono IS NULL OR TRIM(p.telefono) = '')
              AND af.fecha >= ?
        """, (start_date_str,))
        
        unconfirmed = cursor.fetchall()
        if not unconfirmed:
            return
            
        psic_configs = {}
        for appt in unconfirmed:
            appt_id = appt['id']
            try:
                patient_id = appt['paciente_id']
                psic_id = appt['psicologo_id'] or appt['creado_por_user_id'] or 1
                if isinstance(psic_id, str) and not psic_id.isdigit():
                    p_obj = get_psychologist_by_id_or_slug(cursor, psic_id)
                    psic_id = int(p_obj['id']) if p_obj else 1
                elif str(psic_id).isdigit():
                    psic_id = int(psic_id)
                
                if psic_id not in psic_configs:
                    cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psic_id,))
                    u_row = cursor.fetchone()
                    cfg = {}
                    if u_row and u_row[0]:
                        try:
                            cfg = json.loads(u_row[0])
                        except: pass
                    psic_configs[psic_id] = cfg
                    
                cfg = psic_configs[psic_id]
                rule_type = cfg.get('limite_auto_cancelacion_tipo') or cfg.get('limite_cancelacion_tipo', 'horas')
                rule_value = cfg.get('limite_auto_cancelacion_valor') if cfg.get('limite_auto_cancelacion_valor') is not None else cfg.get('limite_cancelacion_valor', 24)
                
                deadline_dt = get_deadline_datetime(appt['fecha'], appt['hora'], rule_type, rule_value)
                
                if now_dt < deadline_dt:
                    continue # Aún no vence el plazo

                fecha_cita = appt['fecha']
                hora_cita = appt['hora']
                pac_nombre = f"{appt['nombres']} {appt['apellidos']}"
                google_event_id = appt['google_event_id']
                target_psic = psic_id
                
                # 1. Actualizar estado en Google Calendar a Cancelada (si no está en Windows local sin sync)
                import sys, os
                can_sync_google = not (sys.platform == 'win32' and not os.environ.get('ENABLE_LOCAL_GOOGLE_SYNC'))
                if google_event_id and can_sync_google:
                    try:
                        from routes_admin import get_calendar_service, update_calendar_event_status
                        service = get_calendar_service(target_psic)
                        if service:
                            update_calendar_event_status(
                                service, google_event_id, 'cancelada',
                                paciente_nombre=pac_nombre,
                                tipo_consulta=appt['tipo_consulta'],
                                motivo=f"Cancelada automáticamente por el sistema al no confirmarse a tiempo ({fecha_cita} a las {hora_cita})"
                            )
                    except Exception as ge:
                        print("Error al actualizar evento de Google Calendar al auto-cancelar:", ge)
                
                # 2. Cancelar la cita en SQLite (preservando google_event_id para trazabilidad)
                cursor.execute("""
                    UPDATE agenda_finanzas
                    SET estado_pago = 'Cancelada con aviso', confirmada = 0, monto = 0.0,
                        referencia = CASE 
                            WHEN referencia IS NULL OR referencia = '' THEN 'Cancelada automáticamente por falta de confirmación'
                            ELSE referencia || ' | Cancelada automáticamente por falta de confirmación'
                        END
                    WHERE id = ?
                """, (appt_id,))
                try:
                    now_notif = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    n_title = "⛔ Cita Cancelada Automáticamente"
                    n_msg = f"La cita de {pac_nombre} ({fecha_cita} a las {hora_cita}) fue cancelada automáticamente por falta de confirmación."
                    cursor.execute("""
                        INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                        VALUES (?, 'cita_cancelada', ?, ?, ?, 0, ?)
                    """, (target_psic, n_title, n_msg, now_notif, f"agenda?fecha={fecha_cita}"))
                    try:
                        send_webpush_notification(user_id=target_psic, title=n_title, body=n_msg, url="/#agenda")
                    except Exception:
                        pass
                except Exception as _nc_ex:
                    print("Aviso al crear notificación de cancelación automática:", _nc_ex)
                
                # Verificar SI ya estaba en el log ANTES de insertar para no bloquear el WhatsApp
                cursor.execute("SELECT id FROM citas_canceladas_log WHERE agenda_id = ?", (appt_id,))
                ya_cancelada_previa = cursor.fetchone()

                # Registrar en citas_canceladas_log para proteger el enlace de confirmación
                token_val = appt['token_confirmacion'] if hasattr(appt, 'keys') and 'token_confirmacion' in appt.keys() else (appt['token_confirmacion'] if isinstance(appt, dict) else None)
                if token_val:
                    try:
                        cursor.execute("""
                            INSERT OR REPLACE INTO citas_canceladas_log (
                                agenda_id, token_confirmacion, paciente_id, psicologo_id,
                                paciente_nombre, fecha_cita, hora_cita, tipo_consulta, motivo_cancelacion
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            appt_id, token_val, patient_id, target_psic,
                            pac_nombre, fecha_cita, hora_cita, appt['tipo_consulta'],
                            'Cancelada por falta de confirmación'
                        ))
                    except Exception as _e_clog:
                        print("Error registrando en citas_canceladas_log:", _e_clog)
                
                # Auto-generar evolución clínica
                create_auto_cancellation_session(
                    db, patient_id, appt_id, fecha_cita, appt['tipo_consulta'],
                    'Cancelada con aviso',
                    f"Consulta cancelada automáticamente por el sistema al no confirmarse a tiempo ({fecha_cita} a las {hora_cita})."
                )
                
                # 3. Notificación al psicólogo
                fecha_notif = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute("""
                    INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                    VALUES (?, ?, ?, ?, ?, 0, ?)
                """, (
                    target_psic,
                    'cita', 
                    'Cita Auto-Cancelada por Falta de Confirmación', 
                    f"La consulta de {pac_nombre} para el {fecha_cita} a las {hora_cita} fue cancelada automáticamente por no confirmarse a tiempo.",
                    fecha_notif,
                    'agenda'
                ))
                
                # 4. Notificación al paciente en campanita y Push
                try:
                    notify_patient(
                        patient_id=patient_id,
                        titulo="⚠️ Consulta Cancelada por Falta de Confirmación",
                        mensaje=f"Tu consulta programada para el {fecha_cita} a las {hora_cita} fue cancelada automáticamente por no confirmarse a tiempo.",
                        link="/#patient-home",
                        icon="⚠️",
                        tipo="cita"
                    )
                except Exception as fe:
                    print("Error al notificar al paciente sobre cancelación por falta de confirmación:", fe)

                # 5. Notificación WhatsApp al paciente por cancelación por falta de confirmación
                from routes_herramientas import clean_phone_number
                clean_phone = clean_phone_number(appt['telefono'] or '')
                is_upcoming_or_today = (appt['fecha'] >= now_dt.strftime("%Y-%m-%d"))
                    
                if clean_phone and not ya_cancelada_previa and is_upcoming_or_today:
                    try:
                        cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_cancelacion_no_conf_{target_psic}",))
                        tmpl_row = cursor.fetchone()
                        if not tmpl_row or not tmpl_row[0]:
                            cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_cancelacion_no_conf'")
                            tmpl_row = cursor.fetchone()
                        
                        tmpl = tmpl_row[0] if tmpl_row and tmpl_row[0] else (
                            "Saludos *{nombre}*, espero estés bien. No he recibido tu confirmación de la cita para el *{fecha}* a las *{hora}*, "
                            "por ende procedemos a cancelarla. En caso de que desees volver a agendar:\n{link_agendar}"
                        )
                        
                        cursor.execute("SELECT nombres, apellidos, username, slug FROM usuarios WHERE id = ?", (target_psic,))
                        psic_row = cursor.fetchone()
                        psic_data = {
                            'nombres': psic_row['nombres'] if psic_row and 'nombres' in psic_row.keys() and psic_row['nombres'] else 'Paulo',
                            'apellidos': psic_row['apellidos'] if psic_row and 'apellidos' in psic_row.keys() and psic_row['apellidos'] else 'Mora',
                            'slug': psic_row['slug'] if (psic_row and 'slug' in psic_row.keys() and psic_row['slug']) else 'psic.paulomora'
                        }

                        from routes_agenda import convert_time_vet_to_tz
                        hora_paciente_calc = appt['hora_paciente'] if ('hora_paciente' in appt.keys() and appt['hora_paciente']) else None
                        if not hora_paciente_calc and appt['zona_horaria']:
                            hora_paciente_calc = convert_time_vet_to_tz(fecha_cita, hora_cita, appt['zona_horaria'])
                        hora_final = hora_paciente_calc or hora_cita
                        from routes_notificaciones import get_public_base_url, format_whatsapp_message, make_wa_http_request
                        domain_host = get_public_base_url()
                        slug_clean = psic_data.get('slug') or 'psic.paulomora'
                        link_agendar = f"{domain_host}/agendar/{slug_clean}"

                        patient_dict = {'nombres': appt['nombres'], 'apellidos': appt['apellidos'], 'telefono': clean_phone, 'link_agendar': link_agendar}
                        cita_dict = {'nombre': pac_nombre, 'fecha': fecha_cita, 'hora': hora_final, 'modalidad': appt['tipo_consulta'], 'link_agendar': link_agendar}
                        
                        msg_wa = format_whatsapp_message(tmpl, patient_dict, cita_dict, psic_data)
                        
                        res_wa = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': msg_wa, 'user_id': target_psic}, timeout=45, user_id=target_psic, bypass_dedup=True)
                        print(f"[AUTO-CANCEL-WA] Mensaje enviado a {clean_phone} cita {appt_id}: {res_wa.status_code if res_wa else 'No res'}")
                    except Exception as we:
                        print(f"[AUTO-CANCEL-WA] Error enviando WhatsApp al paciente:", we)

                # Sincronizar paciente en segundo plano
                try:
                    threading.Thread(target=sync_patient_to_firebase, args=(patient_id,)).start()
                except Exception:
                    pass
                db.commit()
                print(f"[OK] Cita #{appt_id} auto-cancelada exitosamente por falta de confirmación.")
            except Exception as appt_cancel_err:
                db.rollback()
                print(f"[AUTO-CANCEL] Error procesando cita #{appt_id}: {appt_cancel_err}")
                
        print("[OK] Evaluación de citas no confirmadas completada.")
    except Exception as e:
        print("Error en auto_cancel_unconfirmed_sessions:", e)

def auto_send_appointment_reminders(db):
    """
    Envia notificaciones automaticas de recordatorio de citas del dia
    al psicologo (24 horas continuas) y al paciente (Firebase + SQLite).
    """
    from datetime import datetime, timezone, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_dt = datetime.now(tz)
    except Exception:
        tz = timezone(timedelta(hours=-4))
        now_dt = datetime.now(tz)

    cursor = db.cursor()
    try:
        # El recordatorio de citas del día para el terapeuta se envía a partir de las 8:00 AM
        if now_dt.hour < 8:
            return

        import requests
        today_str = now_dt.strftime("%Y-%m-%d")
        
        # Buscar citas agendadas para el día de hoy no canceladas (excluyendo pagos puros sin cita)
        cursor.execute("""
            SELECT af.id, af.paciente_id, af.fecha, af.hora, af.hora_paciente, af.tipo_consulta, p.nombres, p.apellidos, p.psicologo_id
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.fecha = ?
              AND af.confirmada = 1
              AND af.estado_pago NOT LIKE 'Cancelada%'
              AND af.estado_pago != 'Reprogramada'
              AND (af.control_uso IS NULL OR af.control_uso != 'Consumida')
              AND af.hora != '00:00' AND af.hora != '' AND af.hora IS NOT NULL
              AND (af.tipo_consulta IS NULL OR (af.tipo_consulta NOT LIKE '%Pago%' AND af.tipo_consulta NOT LIKE '%Transacci%'))
        """, (today_str,))
        
        today_appts = cursor.fetchall()
        if not today_appts:
            return
            
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        for appt in today_appts:
            appt_id = appt['id']
            patient_id = appt['paciente_id']
            pac_nombre = f"{appt['nombres']} {appt['apellidos']}"
            hora_cita = appt['hora']
            hora_cita_paciente = appt['hora_paciente'] if appt['hora_paciente'] else hora_cita  # Hora en zona horaria del paciente
            notif_link = f"remind_{appt_id}_{today_str}"
            target_psic = appt['psicologo_id'] or 1
            
            # Evitar enviar más de 1 recordatorio al día por la misma cita
            cursor.execute("SELECT id FROM notificaciones WHERE link = ?", (notif_link,))
            if cursor.fetchone():
                continue
                
            # 1. Notificación al psicólogo (24 horas)
            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, 'cita', '⏰ Recordatorio de Consulta Hoy', ?, ?, 0, ?)
            """, (
                target_psic,
                f"Tienes consulta programada hoy con {pac_nombre} a las {hora_cita} ({appt['tipo_consulta']}).",
                now_str,
                notif_link
            ))
            # 2. Push notification al psicólogo (24 horas)
            try:
                send_webpush_notification(
                    user_id=target_psic,
                    title="⏰ Recordatorio de Consulta Hoy",
                    body=f"Tienes consulta programada hoy con {pac_nombre} a las {hora_cita} ({appt['tipo_consulta']}).",
                    url="/?view=agenda"
                )
            except Exception as wp_ex:
                print("Error al enviar WebPush de recordatorio de cita:", wp_ex)
            
            db.commit()
            
            # 3. Notificación al paciente en Firebase y Push (respetando descanso nocturno del consultante: 8 AM a 10 PM)
            if 8 <= now_dt.hour < 22:
                try:
                    notify_patient(
                        patient_id=patient_id,
                        titulo="⏰ Recordatorio de Consulta Hoy",
                        mensaje=f"Hola {appt['nombres']}, te recordamos tu consulta programada para hoy a las {hora_cita_paciente}.",
                        link="/#patient-home",
                        icon="⏰",
                        tipo="cita"
                    )
                except Exception as wp_pac_ex:
                    print("Error al notificar recordatorio al paciente:", wp_pac_ex)
                
        db.commit()
    except Exception as e:
        print("Error en auto_send_appointment_reminders:", e)

def auto_send_confirmation_requests(db):
    """
    Notifica al paciente cuando su cita entra dentro de la ventana de horas
    configurada por el psicólogo (alerta_confirmacion, ej: 24h antes) y aún no está confirmada.
    No se ejecutan fuera del horario laboral (10:00 PM a 7:59 AM).
    """
    from datetime import datetime, timezone, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_dt = datetime.now(tz)
    except Exception:
        tz = timezone(timedelta(hours=-4))
        now_dt = datetime.now(tz)

    if now_dt.hour < 8 or now_dt.hour >= 22:
        return

    cursor = db.cursor()
    try:
        import requests, json
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        today_str = now_dt.strftime("%Y-%m-%d")

        # Buscar citas no confirmadas en estado 'Agendada' desde hoy en adelante
        cursor.execute("""
            SELECT af.id, af.paciente_id, af.fecha, af.hora, af.tipo_consulta, p.nombres, p.psicologo_id
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.confirmada = 0
              AND af.estado_pago = 'Agendada'
              AND af.fecha >= ?
        """, (today_str,))

        unconfirmed_appts = cursor.fetchall()
        for appt in unconfirmed_appts:
            appt_id = appt['id']
            patient_id = appt['paciente_id']
            psicologo_id = appt['psicologo_id']
            fecha_cita = appt['fecha']
            hora_cita = appt['hora']

            # Obtener regla de confirmación del psicólogo
            conf_rule_type = 'previo'
            conf_rule_val = '08:00'
            if psicologo_id:
                cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psicologo_id,))
                u_row = cursor.fetchone()
                if u_row and u_row[0]:
                    try:
                        config = json.loads(u_row[0])
                        conf_rule_type = config.get('alerta_confirmacion_tipo') or 'previo'
                        conf_rule_val = config.get('alerta_confirmacion_valor')
                        if conf_rule_val is None:
                            conf_rule_val = '08:00' if conf_rule_type in ('previo', 'dia_previo', 'mismo_dia') else config.get('alerta_confirmacion', 24)
                    except:
                        pass

            # Calcular si ya se cumplió el momento de disparo
            try:
                from routes_pacientes import get_confirmation_trigger_datetime
                trigger_dt = get_confirmation_trigger_datetime(fecha_cita, hora_cita, conf_rule_type, conf_rule_val)
                session_dt = datetime.strptime(f"{fecha_cita} {hora_cita}", "%Y-%m-%d %H:%M")
                now_naive = now_dt.replace(tzinfo=None) if hasattr(now_dt, 'tzinfo') and now_dt.tzinfo else now_dt
            except:
                continue

            # Si ya se cumplió el momento de disparo de confirmación y aún no pasa la cita
            if trigger_dt <= now_naive < session_dt:
                notif_key = f"req_conf_{appt_id}"
                
                # Evitar enviar la notificación repetidamente
                try:
                    res_check = requests.get(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/notificaciones.json", timeout=2.0)
                    if res_check.ok and res_check.json():
                        existing_notifs = res_check.json()
                        already_sent = any(
                            n.get('notif_key') == notif_key for n in existing_notifs.values() if isinstance(n, dict)
                        )
                        if already_sent:
                            continue
                except:
                    pass

                # Enviar notificación a campanita y Push para el paciente
                try:
                    notify_patient(
                        patient_id=patient_id,
                        titulo="⚠️ Por favor confirma tu consulta",
                        mensaje=f"Tu consulta del {fecha_cita} a las {hora_cita} ya está disponible para confirmar. ¡Por favor confirma tu asistencia!",
                        link="/#patient-home",
                        icon="⚠️",
                        tipo="cita"
                    )
                except Exception as fe:
                    print("Error enviando notif confirmacion al paciente:", fe)

        db.commit()
    except Exception as e:
        print("Error en auto_send_confirmation_requests:", e)


def auto_send_meditation_reminders(db):
    """
    Envía recordatorios de meditación por WhatsApp a los pacientes a la hora configurada.
    """
    from datetime import datetime, timezone, timedelta
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_dt = datetime.now(tz)
    except Exception:
        tz = timezone(timedelta(hours=-4))
        now_dt = datetime.now(tz)

    now_time_str = now_dt.strftime("%H:%M")
    today_str = now_dt.strftime("%Y-%m-%d")
    now_full_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    meditaciones_enviadas = 0
    cursor = db.cursor()
    try:
        cursor.execute("""
            SELECT pm.id as asignacion_id, pm.paciente_id, pm.psicologo_id, pm.hora_recordatorio, pm.token_acceso,
                   pm.dias_semana_json,
                   p.nombres, p.telefono, cm.titulo
            FROM paciente_meditaciones pm
            JOIN pacientes p ON pm.paciente_id = p.id
            JOIN cat_meditaciones cm ON pm.meditacion_id = cm.id
            WHERE pm.activa = 1
        """)
        
        assignments = cursor.fetchall()
        current_weekday = now_dt.isoweekday() # 1=Lunes .. 7=Domingo
        
        for asig_raw in assignments:
            asig = dict(asig_raw)
            # Check weekday
            if 'dias_semana_json' in asig and asig['dias_semana_json']:
                try:
                    dias = json.loads(asig['dias_semana_json'])
                    if isinstance(dias, list) and current_weekday not in dias:
                        continue
                except Exception:
                    pass

            # Check time window
            hora_str = (asig.get('hora_recordatorio') or '20:00').strip()
            try:
                h_rec, m_rec = map(int, hora_str.split(':')[:2])
            except Exception:
                h_rec, m_rec = 20, 0

            if (now_dt.hour < h_rec) or (now_dt.hour == h_rec and now_dt.minute < m_rec) or (now_dt.hour >= h_rec + 4):
                continue

            # Check if notification was already sent today for this assignment
            notif_link = f"med_wa_{asig['asignacion_id']}_{today_str}"
            cursor.execute("""
                SELECT id FROM notificaciones 
                WHERE link = ? OR (tipo = 'meditacion_wa' AND user_id = ? AND mensaje LIKE ? AND fecha LIKE ?)
            """, (notif_link, asig['psicologo_id'], f"%ID_ASIG:{asig['asignacion_id']}%", f"{today_str}%"))
            
            if not cursor.fetchone() and asig['telefono']:
                from routes_notificaciones import make_wa_http_request
                
                # Check if patient already completed it today before sending reminder
                cursor.execute("SELECT completada FROM registro_meditaciones WHERE asignacion_id = ? AND fecha = ?", (asig['asignacion_id'], today_str))
                reg = cursor.fetchone()
                if reg and reg['completada']:
                    continue
                
                first_name = asig['nombres'].split()[0] if asig['nombres'] else 'Consultante'
                app_url = "https://www.espacioterapeutico.net" # O tu dominio real
                link = f"{app_url}/portal/meditacion/{asig['token_acceso']}"

                # Si el paciente tiene la app instalada, notificar por Push y omitir WhatsApp
                if patient_has_active_app(asig['paciente_id'], db):
                    try:
                        notify_patient_firebase(
                            asig['paciente_id'],
                            f"ðŸ§˜ MeditaciÃ³n: {asig['titulo']}",
                            f"Hola {first_name}, te recordamos tu sesiÃ³n de meditaciÃ³n de hoy.",
                            link=link,
                            icon="ðŸ§˜"
                        )
                        send_webpush_notification(
                            patient_id=asig['paciente_id'],
                            title=f"ðŸ§˜ MeditaciÃ³n: {asig['titulo']}",
                            body=f"Hola {first_name}, te recordamos tu sesiÃ³n de meditaciÃ³n de hoy.",
                            url=link
                        )
                        cursor.execute("""
                            INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                            VALUES (?, 'meditacion_app', 'ðŸ§˜ Recordatorio de MeditaciÃ³n Enviado por App', ?, ?, 1, ?)
                        """, (asig['psicologo_id'], f"Recordatorio de meditaciÃ³n enviado por App a {first_name} para {asig['titulo']} (ID_ASIG:{asig['asignacion_id']})", now_full_str, notif_link))
                        db.commit()
                        meditaciones_enviadas += 1
                    except Exception as _ex_m:
                        print("Error enviando push meditaciÃ³n:", _ex_m)
                    continue
                
                msg_wa = f"Hola *{first_name}* 👋\n\nTe recuerdo hacer tu sesión de meditación el día de hoy: *{asig['titulo']}*\n\nHaz clic en el siguiente enlace para escucharla y registrar tu progreso:\n{link}"
                
                log_msg = f"Recordatorio de meditación enviado a {first_name} para {asig['titulo']} (ID_ASIG:{asig['asignacion_id']})"
                
                # Pre-insertar registro con link único para bloquear llamadas concurrentes
                cursor.execute("""
                    INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                    VALUES (?, 'meditacion_wa', '🧘 Recordatorio de Meditación Enviado', ?, ?, 1, ?)
                """, (asig['psicologo_id'], log_msg, now_full_str, notif_link))
                db.commit()
                notif_id = cursor.lastrowid

                try:
                    res = make_wa_http_request('POST', '/send', json_data={'phone': asig['telefono'], 'text': msg_wa, 'user_id': asig['psicologo_id']}, timeout=15, user_id=asig['psicologo_id'])
                    if res and res.status_code == 200:
                        meditaciones_enviadas += 1
                    else:
                        cursor.execute("DELETE FROM notificaciones WHERE id = ?", (notif_id,))
                        db.commit()
                except Exception as ex_wa:
                    print("Error al enviar recordatorio de meditación:", ex_wa)
                    cursor.execute("DELETE FROM notificaciones WHERE id = ?", (notif_id,))
                    db.commit()
                    
    except Exception as e:
        print("Error en auto_send_meditation_reminders:", e)
    return meditaciones_enviadas

def auto_check_patient_birthdays(db, force=False, target_patient_id=None):
    """
    Verifica si algún consultante cumple años el día de hoy y genera
    una notificación en el panel del psicólogo asignado y mensaje por WhatsApp.
    """
    cursor = db.cursor()
    try:
        from datetime import datetime, timezone, timedelta
        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo("America/Caracas")
            now_dt = datetime.now(tz)
        except Exception:
            tz = timezone(timedelta(hours=-4))
            now_dt = datetime.now(tz)

        today_md = now_dt.strftime("%m-%d")
        today_str = now_dt.strftime("%Y-%m-%d")
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        if force:
            if target_patient_id:
                cursor.execute("""
                    DELETE FROM registro_cumpleanos_enviados
                    WHERE paciente_id = ? AND ano = ?
                """, (target_patient_id, now_dt.year))
                cursor.execute("""
                    DELETE FROM notificaciones
                    WHERE tipo IN ('cumpleanos', 'cumpleanos_wa')
                    AND (fecha LIKE ? OR fecha IS NULL)
                    AND (mensaje LIKE ? OR mensaje LIKE '%Venuska%')
                """, (f"{today_str}%", f"%ID: {target_patient_id}%"))
            else:
                cursor.execute("""
                    DELETE FROM registro_cumpleanos_enviados
                    WHERE ano = ?
                """, (now_dt.year,))
                cursor.execute("""
                    DELETE FROM notificaciones
                    WHERE tipo IN ('cumpleanos', 'cumpleanos_wa')
                    AND (fecha LIKE ? OR fecha IS NULL)
                """, (f"{today_str}%",))
            db.commit()

        cursor.execute("SELECT clave, valor FROM configuracion WHERE clave IN ('msg_cumpleanos', 'auto_cumpleanos_activo', 'hora_cumpleanos')")
        cfg_rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
        auto_cumple_activo = cfg_rows.get('auto_cumpleanos_activo', '1') == '1'
        tmpl_cumple_default = cfg_rows.get('msg_cumpleanos') or "¡Feliz cumpleaños, *{nombre}*! 🎉 🎂\n\nTe deseo un excelente día lleno de bienestar, paz y alegría."
        default_hora_cumple = cfg_rows.get('hora_cumpleanos') or '09:00'

        cursor.execute("""
            SELECT id, nombres, apellidos, fecha_nacimiento, telefono, psicologo_id
            FROM pacientes
            WHERE fecha_nacimiento IS NOT NULL AND fecha_nacimiento != ''
        """)
        patients = cursor.fetchall()
        for p in patients:
            dob_str = str(p['fecha_nacimiento']).strip()
            if not dob_str:
                continue
            dob_norm = normalize_date_str(dob_str)
            if len(dob_norm) >= 10 and dob_norm[5:10] == today_md:
                pac_id = p['id']
                psic_id = p['psicologo_id']

                # Determinar el psicólogo tratante real según historial de citas o asignaciones activas
                cursor.execute("""
                    SELECT creado_por_user_id 
                    FROM agenda_finanzas 
                    WHERE paciente_id = ? AND creado_por_user_id IS NOT NULL AND creado_por_user_id > 0
                    ORDER BY fecha DESC, id DESC LIMIT 1
                """, (pac_id,))
                af_psic = cursor.fetchone()
                if af_psic and af_psic['creado_por_user_id']:
                    real_psic = af_psic['creado_por_user_id']
                    if not psic_id or psic_id == 1 or psic_id != real_psic:
                        psic_id = real_psic
                        try:
                            cursor.execute("UPDATE pacientes SET psicologo_id = ? WHERE id = ?", (real_psic, pac_id))
                            db.commit()
                        except Exception:
                            pass
                elif not psic_id or psic_id == 1:
                    cursor.execute("""
                        SELECT psicologo_id FROM paciente_estimulacion_cognitiva
                        WHERE paciente_id = ? AND psicologo_id IS NOT NULL AND psicologo_id > 0
                        ORDER BY id DESC LIMIT 1
                    """, (pac_id,))
                    est_psic = cursor.fetchone()
                    if est_psic and est_psic['psicologo_id']:
                        real_psic = est_psic['psicologo_id']
                        psic_id = real_psic
                        try:
                            cursor.execute("UPDATE pacientes SET psicologo_id = ? WHERE id = ?", (real_psic, pac_id))
                            db.commit()
                        except Exception:
                            pass
                    else:
                        cursor.execute("""
                            SELECT psicologo_id FROM modulos_terapeuticos_paciente
                            WHERE paciente_id = ? AND psicologo_id IS NOT NULL AND psicologo_id > 0
                            ORDER BY id DESC LIMIT 1
                        """, (pac_id,))
                        mod_psic = cursor.fetchone()
                        if mod_psic and mod_psic['psicologo_id']:
                            real_psic = mod_psic['psicologo_id']
                            psic_id = real_psic
                            try:
                                cursor.execute("UPDATE pacientes SET psicologo_id = ? WHERE id = ?", (real_psic, pac_id))
                                db.commit()
                            except Exception:
                                pass

                if not psic_id:
                    psic_id = 1

                # Validar hora configurada para este psicólogo o global (ej. 09:00 AM)
                if not force:
                    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"hora_cumpleanos_{psic_id}",))
                    psic_hora_row = cursor.fetchone()
                    hora_target = (psic_hora_row['valor'] if psic_hora_row and psic_hora_row['valor'] else default_hora_cumple) or '09:00'
                    try:
                        h_parts = [int(x) for x in hora_target.split(':')]
                        target_mins = h_parts[0] * 60 + (h_parts[1] if len(h_parts) > 1 else 0)
                        curr_mins = now_dt.hour * 60 + now_dt.minute
                        if curr_mins < target_mins:
                            continue  # Aún no es la hora programada para este psicólogo
                    except Exception:
                        pass
                pac_nombre = f"{p['nombres']} {p['apellidos']}".strip()
                first_name = p['nombres'].strip().split()[0] if p['nombres'] else 'Consultante'
                notif_msg = f"¡Hoy es el cumpleaños de {pac_nombre}! Deséale un feliz día."

                # 1. Notificación interna
                cursor.execute("""
                    SELECT id FROM notificaciones
                    WHERE user_id = ? AND tipo = 'cumpleanos' AND mensaje LIKE ? AND fecha LIKE ?
                """, (psic_id, f"%{pac_nombre}%", f"{today_str}%"))

                if not cursor.fetchone():
                    cursor.execute("""
                        INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                        VALUES (?, 'cumpleanos', '🎉 Cumpleaños de Consultante', ?, ?, 0, '/#agenda')
                    """, (psic_id, notif_msg, now_str))
                    db.commit()

                    try:
                        send_webpush_notification(
                            user_id=psic_id,
                            title="🎉 Cumpleaños de Consultante",
                            body=notif_msg,
                            url="/#agenda"
                        )
                    except Exception:
                        pass

                # 2. Envío de WhatsApp automático de Feliz Cumpleaños (si el interruptor está activo)
                if auto_cumple_activo and p['telefono']:
                    current_year = now_dt.year
                    # A) Verificación a nivel de base de datos dedicada (inmune a vaciado de notificaciones)
                    cursor.execute("""
                        SELECT id FROM registro_cumpleanos_enviados
                        WHERE paciente_id = ? AND ano = ?
                    """, (pac_id, current_year))
                    if cursor.fetchone():
                        continue

                    # B) Verificación en historial de notificaciones del día
                    cursor.execute("""
                        SELECT id FROM notificaciones
                        WHERE user_id = ? AND tipo = 'cumpleanos_wa' AND mensaje LIKE ? AND fecha LIKE ?
                    """, (psic_id, f"%ID: {pac_id}%", f"{today_str}%"))
                    if cursor.fetchone():
                        continue

                    from routes_herramientas import clean_phone_number
                    clean_phone = clean_phone_number(p['telefono'])
                    msg_wa = tmpl_cumple_default.replace('{nombre}', first_name).replace('{nombre_completo}', pac_nombre)
                    try:
                        from routes_notificaciones import make_wa_http_request
                        res = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': msg_wa, 'user_id': psic_id}, timeout=15, user_id=psic_id)
                        if res and res.status_code == 200:
                            # Registrar en la tabla permanente con restricción UNIQUE(paciente_id, ano)
                            cursor.execute("""
                                INSERT OR IGNORE INTO registro_cumpleanos_enviados (paciente_id, psicologo_id, ano, fecha_envio, telefono)
                                VALUES (?, ?, ?, ?, ?)
                            """, (pac_id, psic_id, current_year, now_str, p['telefono']))

                            wa_log_msg = f"Mensaje de cumpleaños enviado por WhatsApp a {pac_nombre} (ID: {pac_id})"
                            cursor.execute("""
                                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                                VALUES (?, 'cumpleanos_wa', '🎂 WhatsApp de Cumpleaños Enviado', ?, ?, 1, '')
                            """, (psic_id, wa_log_msg, now_str))
                            db.commit()
                    except Exception as ex_wa:
                        print(f"Error al enviar WhatsApp de cumpleaños a {pac_nombre}:", ex_wa)
    except Exception as e:
        print("Error en auto_check_patient_birthdays:", e)

# ==========================================
# ENVÍO DE CORREOS ELECTRÓNICOS SMTP (@espacioterapeutico.net)
# ==========================================
def send_email_async(to_email, subject, html_content, text_content=None):
    """
    Envía un correo electrónico de forma asíncrona mediante SMTP configurado en BD.
    No bloquea la ejecución principal del servidor.
    """
    if not to_email or '@' not in str(to_email):
        return

    def _worker():
        try:
            with app.app_context():
                db = get_db()
                cursor = db.cursor()
                cursor.execute("""
                    SELECT clave, valor FROM configuracion 
                    WHERE clave IN ('smtp_host', 'smtp_port', 'smtp_user', 'smtp_password', 'smtp_from_email')
                """)
                cfg = {r['clave']: r['valor'] for r in cursor.fetchall()}

                smtp_host = cfg.get('smtp_host', '').strip() or 'smtp.gmail.com'
                smtp_port_raw = cfg.get('smtp_port', '587').strip()
                smtp_port = int(smtp_port_raw) if smtp_port_raw.isdigit() else 587
                smtp_user = cfg.get('smtp_user', '').strip() or 'espacioterapeuticoapp@gmail.com'
                smtp_pass = cfg.get('smtp_password', '').strip() or 'kinygwxtkovrtsjp'
                smtp_from = cfg.get('smtp_from_email', '').strip() or f"Espacio Terapéutico <{smtp_user}>"

                if not smtp_host or not smtp_user or not smtp_pass:
                    print(f"[SMTP] Configuración SMTP incompleta para enviar correo a {to_email}.")
                    return

                import smtplib
                from email.mime.multipart import MIMEMultipart
                from email.mime.text import MIMEText

                msg = MIMEMultipart('alternative')
                msg['Subject'] = subject
                msg['From'] = smtp_from
                msg['To'] = to_email

                if text_content:
                    msg.attach(MIMEText(text_content, 'plain', 'utf-8'))
                msg.attach(MIMEText(html_content, 'html', 'utf-8'))

                if smtp_port == 465:
                    server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15)
                else:
                    server = smtplib.SMTP(smtp_host, smtp_port, timeout=15)
                    server.starttls()

                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [to_email], msg.as_string())
                server.quit()
                print(f"[SMTP] Correo enviado exitosamente a {to_email}")
        except Exception as e:
            print(f"[SMTP ERROR] Falló el envío de correo a {to_email}: {e}")

    import threading
    threading.Thread(target=_worker, daemon=True).start()


def send_welcome_credentials_email(user_type, email, full_name, username, raw_password, p1=None, r1=None, p2=None, r2=None, login_url=None):
    """
    Construye y envía el correo HTML estilizado con credenciales y preguntas de seguridad.
    """
    if not email or '@' not in str(email):
        return

    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'auto_welcome_email_active'")
        row = cursor.fetchone()
        if row and row['valor'] == '0':
            print("[SMTP] Los correos automáticos de bienvenida están desactivados por configuración.")
            return
    except Exception:
        pass

    site_url = login_url or "https://www.espacioterapeutico.net"
    portal_label = "Plataforma de Consultorio Psicológico" if user_type == 'psicologo' else "Portal del Consultante"
    subject = f"🌿 Tus Credenciales de Acceso - Espacio Terapéutico ({full_name})"

    p1_text = p1 or "No especificada"
    r1_text = r1 or "No especificada"
    p2_text = p2 or "No especificada"
    r2_text = r2 or "No especificada"

    support_email = "espacioterapeuticoapp@gmail.com"

    html_content = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px 12px; color: #334155; }}
            .card {{ max-width: 580px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px -5px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }}
            .header {{ background: linear-gradient(135deg, #0d9488 0%, #0f766e 100%); padding: 32px 24px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
            .header p {{ margin: 6px 0 0 0; opacity: 0.92; font-size: 14px; font-weight: 500; }}
            .content {{ padding: 32px 28px; }}
            .greeting {{ font-size: 18px; font-weight: 700; color: #0f172a; margin-bottom: 12px; }}
            .intro {{ font-size: 14px; line-height: 1.6; color: #475569; margin-bottom: 24px; }}
            .box {{ background: #f8fafc; border: 1.5px solid #cbd5e1; border-radius: 12px; padding: 20px; margin-bottom: 20px; }}
            .box-title {{ font-size: 13px; font-weight: 800; text-transform: uppercase; color: #0d9488; letter-spacing: 0.5px; margin-bottom: 14px; border-bottom: 1px dashed #cbd5e1; padding-bottom: 6px; }}
            .field {{ margin-bottom: 10px; font-size: 14px; color: #334155; }}
            .field strong {{ color: #0f172a; width: 140px; display: inline-block; font-weight: 600; }}
            .field span {{ font-family: monospace; font-size: 15px; font-weight: 700; color: #0f766e; background: #ccfbf1; padding: 3px 10px; border-radius: 6px; border: 1px solid #99f6e4; }}
            .btn-wrap {{ text-align: center; margin: 30px 0 10px 0; }}
            .btn {{ background: #0d9488; color: #ffffff !important; padding: 14px 32px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 15px; display: inline-block; box-shadow: 0 4px 12px rgba(13,148,136,0.3); }}
            .footer {{ background: #f1f5f9; padding: 20px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; line-height: 1.5; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>🌿 Espacio Terapéutico</h1>
                <p>{portal_label}</p>
            </div>
            <div class="content">
                <div class="greeting">¡Hola, {full_name}! 👋</div>
                <div class="intro">
                    Te damos la bienvenida oficial a <strong>Espacio Terapéutico</strong>. Tu cuenta ha sido registrada exitosamente. A continuación encontrarás tus credenciales de acceso e información de seguridad guardada.
                </div>

                <div class="box">
                    <div class="box-title">🔐 Credenciales de Ingreso</div>
                    <div class="field"><strong>Usuario / Correo:</strong> <span>{username}</span></div>
                    <div class="field"><strong>Contraseña:</strong> <span>{raw_password}</span></div>
                    <div class="field"><strong>Enlace de Acceso:</strong> <a href="{site_url}" style="color:#0d9488; font-weight: 600;">{site_url}</a></div>
                </div>

                <div class="box" style="background:#f0fdf4; border-color:#bbf7d0;">
                    <div class="box-title" style="color:#047857;">🛡️ Preguntas de Seguridad</div>
                    <div class="field"><strong>Pregunta 1:</strong> {p1_text}</div>
                    <div class="field"><strong>Respuesta 1:</strong> <span>{r1_text}</span></div>
                    <div style="height: 8px;"></div>
                    <div class="field"><strong>Pregunta 2:</strong> {p2_text}</div>
                    <div class="field"><strong>Respuesta 2:</strong> <span>{r2_text}</span></div>
                </div>

                <div class="btn-wrap">
                    <a href="{site_url}" class="btn">🚀 Iniciar Sesión en la Plataforma</a>
                </div>
            </div>
            <div class="footer">
                Este es un correo automático generado por Espacio Terapéutico.<br>
                Si tienes alguna consulta, puedes escribirnos directamente a <a href="mailto:{support_email}" style="color:#0d9488;">{support_email}</a>.
            </div>
        </div>
    </body>
    </html>
    """
    send_email_async(email, subject, html_content)


def send_subscription_renewed_email(user_email, full_name, new_exp_str):
    """
    Envía un correo cuando la suscripción es activada o renovada por el superadministrador.
    """
    if not user_email or '@' not in str(user_email):
        return

    subject = f"🎉 ¡Tu Suscripción ha sido Activada/Renovada! - Espacio Terapéutico"
    site_url = "https://www.espacioterapeutico.net"

    html_content = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px 12px; color: #334155; }}
            .card {{ max-width: 580px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px -5px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }}
            .header {{ background: linear-gradient(135deg, #10b981 0%, #059669 100%); padding: 32px 24px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
            .header p {{ margin: 6px 0 0 0; opacity: 0.95; font-size: 14px; font-weight: 600; }}
            .content {{ padding: 32px 28px; }}
            .greeting {{ font-size: 18px; font-weight: 700; color: #0f172a; margin-bottom: 12px; }}
            .intro {{ font-size: 14px; line-height: 1.6; color: #475569; margin-bottom: 24px; }}
            .box {{ background: #f0fdf4; border: 1.5px solid #bbf7d0; border-radius: 12px; padding: 20px; margin-bottom: 20px; }}
            .box-title {{ font-size: 13px; font-weight: 800; text-transform: uppercase; color: #166534; letter-spacing: 0.5px; margin-bottom: 10px; }}
            .field {{ margin-bottom: 8px; font-size: 14px; color: #166534; }}
            .field strong {{ color: #0f172a; font-weight: 700; }}
            .btn-wrap {{ text-align: center; margin: 30px 0 10px 0; }}
            .btn {{ background: #10b981; color: #ffffff !important; padding: 14px 32px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 15px; display: inline-block; box-shadow: 0 4px 12px rgba(16,185,129,0.3); }}
            .footer {{ background: #f1f5f9; padding: 20px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; line-height: 1.5; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>🌿 Espacio Terapéutico</h1>
                <p>Suscripción Activada Exitosamente</p>
            </div>
            <div class="content">
                <div class="greeting">¡Hola, {full_name}! 👋</div>
                <div class="intro">
                    Nos complace informarte que tu suscripción en <strong>Espacio Terapéutico</strong> ha sido activada/renovada exitosamente. Tienes acceso completo a todas tus herramientas de consultorio, pacientes, evoluciones, agenda y finanzas.
                </div>
                
                <div class="box">
                    <div class="box-title">📋 Detalles de tu Membresía</div>
                    <div class="field"><strong>Estado:</strong> 🟢 Suscripción Activa / Solvente</div>
                    <div class="field"><strong>Válida hasta el:</strong> <span style="font-weight:700; background:#dcfce7; padding:2px 8px; border-radius:4px; color:#15803d;">{new_exp_str}</span></div>
                </div>

                <div class="btn-wrap">
                    <a href="{site_url}" class="btn">🌿 Ingresar a Mi Consultorio</a>
                </div>
            </div>
            <div class="footer">
                Espacio Terapéutico — Tu plataforma de gestión clínica.<br>
                Si tienes preguntas sobre tu plan o pagos, puedes escribirnos a soporte.
            </div>
        </div>
    </body>
    </html>
    """
    send_email_async(user_email, subject, html_content)


def send_psychologist_approved_email(user_email, full_name, username, exp_date_str):
    """
    Envía un correo cuando la cuenta del psicólogo es aprobada por el superadministrador.
    """
    if not user_email or '@' not in str(user_email):
        return

    subject = f"🎉 ¡Tu cuenta ha sido aprobada! - Espacio Terapéutico"
    site_url = "https://www.espacioterapeutico.net"

    html_content = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px 12px; color: #334155; }}
            .card {{ max-width: 580px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px -5px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }}
            .header {{ background: linear-gradient(135deg, #702e5e 0%, #984b80 100%); padding: 32px 24px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
            .header p {{ margin: 6px 0 0 0; opacity: 0.95; font-size: 14px; font-weight: 600; }}
            .content {{ padding: 32px 28px; }}
            .greeting {{ font-size: 18px; font-weight: 700; color: #0f172a; margin-bottom: 12px; }}
            .intro {{ font-size: 14px; line-height: 1.6; color: #475569; margin-bottom: 24px; }}
            .box {{ background: #fdf4ff; border: 1.5px solid #f5d0fe; border-radius: 12px; padding: 20px; margin-bottom: 20px; }}
            .box-title {{ font-size: 13px; font-weight: 800; text-transform: uppercase; color: #702e5e; letter-spacing: 0.5px; margin-bottom: 10px; }}
            .field {{ margin-bottom: 8px; font-size: 14px; color: #475569; }}
            .field strong {{ color: #0f172a; font-weight: 700; width: 140px; display: inline-block; }}
            .btn-wrap {{ text-align: center; margin: 30px 0 10px 0; }}
            .btn {{ background: linear-gradient(135deg, #702e5e, #984b80); color: #ffffff !important; padding: 14px 32px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 15px; display: inline-block; box-shadow: 0 4px 12px rgba(112,46,94,0.3); }}
            .footer {{ background: #f1f5f9; padding: 20px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; line-height: 1.5; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>🌿 Espacio Terapéutico</h1>
                <p>¡Cuenta Profesional Aprobada!</p>
            </div>
            <div class="content">
                <div class="greeting">¡Felicidades, {full_name}! 👋</div>
                <div class="intro">
                    Tus credenciales y documentos han sido revisados y <strong>aprobados exitosamente</strong> por la administración. A partir de este momento tienes acceso completo a la plataforma para gestionar tu consultorio.
                </div>
                
                <div class="box">
                    <div class="box-title">📋 Detalles de tu Cuenta</div>
                    <div class="field"><strong>Usuario:</strong> <span style="font-weight:700; color:#702e5e;">{username}</span></div>
                    <div class="field"><strong>Estado:</strong> 🟢 Cuenta Activa</div>
                    <div class="field"><strong>Prueba gratuita hasta:</strong> <span style="font-weight:700; background:#f5d0fe; padding:2px 8px; border-radius:4px; color:#702e5e;">{exp_date_str} (30 días)</span></div>
                </div>

                <div class="btn-wrap">
                    <a href="{site_url}" class="btn">🚀 Iniciar Sesión en Mi Consultorio</a>
                </div>
            </div>
            <div class="footer">
                Espacio Terapéutico — Plataforma de Gestión Clínica Psicológica.<br>
                Si tienes preguntas o necesitas ayuda con la configuración, puedes contactarnos a soporte.
            </div>
        </div>
    </body>
    </html>
    """
    send_email_async(user_email, subject, html_content)


def notify_superadmins_new_psychologist(nombres, apellidos, username, federacion=None, estudios=None):
    """
    Notifica a todos los Superadministradores alertando del registro de un nuevo psicólogo:
    1. Notificación interna en la BD (campanita / panel).
    2. Notificación Push multidispositivo (FCM + VAPID WebPush).
    3. Notificación por Correo Electrónico (SMTP) con botón de revisión.
    """
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT id, email FROM usuarios WHERE role IN ('superadmin', 'admin')")
        admin_rows = cursor.fetchall()
        
        full_name = f"Psic. {nombres or ''} {apellidos or ''}".strip() or f"@{username}"
        colegiado_txt = f" (Colegiado: {federacion})" if federacion else ""
        body_text = f"Nuevo profesional registrado: {full_name}{colegiado_txt}. Pendiente de aprobación."
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # 1. Notificación en Base de Datos e In-App Push para cada Superadmin
        for adm in admin_rows:
            try:
                # Guardar notificación interna para la campana / centro de alertas
                cursor.execute("""
                    INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                    VALUES (?, 'nuevo_psicologo', '🔔 Nuevo Psicólogo Registrado', ?, ?, 0, 'superadmin')
                """, (adm['id'], body_text, now_str))
            except Exception as _ex_db:
                print(f"[NOTIF ERROR] Error guardando notif interna para admin {adm['id']}: {_ex_db}")

            # Enviar notificación Push (usa FCM con respaldo VAPID automático)
            try:
                send_webpush_notification(
                    user_id=adm['id'],
                    title="🔔 Nuevo Psicólogo Registrado",
                    body=body_text,
                    url="/#sec-superadmin"
                )
            except Exception as _ex_adm:
                print(f"[PUSH ERROR] Error enviando webpush a admin {adm['id']}: {_ex_adm}")

        try:
            db.commit()
        except Exception:
            pass

        # 2. Notificación por Correo Electrónico (SMTP)
        try:
            admin_emails = set()
            for adm in admin_rows:
                em = (adm['email'] or '').strip()
                if em and '@' in em:
                    admin_emails.add(em)
            
            # Correos administrativos de respaldo por defecto
            admin_emails.add('espacioterapeuticoapp@gmail.com')
            admin_emails.add('psic.paulomora@gmail.com')

            email_subject = f"🔔 Nuevo Psicólogo Registrado: {full_name} - Pendiente de Aprobación"
            superadmin_url = "https://www.espacioterapeutico.net/#sec-superadmin"
            estudios_html = f'<div style="margin-bottom: 8px;"><strong>Especialidad/Estudios:</strong> {estudios}</div>' if estudios else ''
            colegiado_html = f'<div style="margin-bottom: 8px;"><strong>Colegio / Federación:</strong> {federacion}</div>' if federacion else ''

            html_email = f"""<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px 12px; color: #334155; }}
        .card {{ max-width: 580px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px -5px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }}
        .header {{ background: linear-gradient(135deg, #702e5e 0%, #3d1e3f 100%); padding: 28px 24px; text-align: center; color: #ffffff; }}
        .header h1 {{ margin: 0; font-size: 22px; font-weight: 800; }}
        .content {{ padding: 28px 24px; }}
        .box {{ background: #fdf4ff; border: 1.5px solid #f5d0fe; border-radius: 12px; padding: 18px; margin: 20px 0; font-size: 14px; color: #475569; }}
        .btn-wrap {{ text-align: center; margin: 28px 0 10px 0; }}
        .btn {{ background: linear-gradient(135deg, #702e5e, #984b80); color: #ffffff !important; padding: 14px 28px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 15px; display: inline-block; }}
        .footer {{ background: #f1f5f9; padding: 18px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; }}
    </style>
</head>
<body>
    <div class="card">
        <div class="header">
            <h1>🌿 Espacio Terapéutico</h1>
            <p style="margin: 6px 0 0; opacity: 0.9; font-size: 14px;">Solicitud de Registro Profesional</p>
        </div>
        <div class="content">
            <h2 style="font-size: 18px; color: #0f172a; margin-top: 0;">¡Nuevo psicólogo registrado! 👤</h2>
            <p style="font-size: 14px; line-height: 1.6; color: #475569;">
                Un nuevo profesional de la salud mental se ha registrado en la plataforma y se encuentra <strong>en espera de validación de documentos y activación</strong>.
            </p>
            
            <div class="box">
                <div style="font-weight: 800; color: #702e5e; margin-bottom: 10px; font-size: 13px; text-transform: uppercase;">📋 Datos del Solicitante</div>
                <div style="margin-bottom: 8px;"><strong>Nombre:</strong> {full_name}</div>
                <div style="margin-bottom: 8px;"><strong>Usuario:</strong> @{username}</div>
                {colegiado_html}
                {estudios_html}
                <div style="margin-bottom: 8px;"><strong>Fecha:</strong> {now_str}</div>
                <div style="margin-top: 10px; color: #b45309; font-weight: 600;">⏳ Estado: Pendiente de Aprobación</div>
            </div>

            <div class="btn-wrap">
                <a href="{superadmin_url}" class="btn">🔍 Revisar y Aprobar en Panel Superadmin</a>
            </div>
        </div>
        <div class="footer">
            Notificación automática del sistema Espacio Terapéutico para Superadministradores.
        </div>
    </div>
</body>
</html>"""

            for to_addr in admin_emails:
                send_email_async(to_addr, email_subject, html_email)

        except Exception as _ex_email:
            print(f"[EMAIL ERROR] Error enviando correo a superadmin: {_ex_email}")

    except Exception as e:
        print(f"[NOTIF ERROR] Error notificando a superadministradores: {e}")

def send_subscription_expiring_soon_email(user_email, full_name, days_left, exp_date_str):
    """
    Envía un correo recordatorio cuando la membresía está por vencer en 3 días o menos.
    """
    if not user_email or '@' not in str(user_email):
        return

    subject = f"⏳ Recordatorio: Tu membresía en Espacio Terapéutico vence en {days_left} días"
    site_url = "https://www.espacioterapeutico.net"

    html_content = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px 12px; color: #334155; }}
            .card {{ max-width: 580px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px -5px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }}
            .header {{ background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%); padding: 32px 24px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
            .header p {{ margin: 6px 0 0 0; opacity: 0.95; font-size: 14px; font-weight: 600; }}
            .content {{ padding: 32px 28px; }}
            .greeting {{ font-size: 18px; font-weight: 700; color: #0f172a; margin-bottom: 12px; }}
            .intro {{ font-size: 14px; line-height: 1.6; color: #475569; margin-bottom: 24px; }}
            .box {{ background: #fffbeb; border: 1.5px solid #fde68a; border-radius: 12px; padding: 20px; margin-bottom: 20px; }}
            .box-title {{ font-size: 13px; font-weight: 800; text-transform: uppercase; color: #b45309; letter-spacing: 0.5px; margin-bottom: 10px; }}
            .field {{ margin-bottom: 8px; font-size: 14px; color: #92400e; }}
            .field strong {{ color: #0f172a; font-weight: 700; }}
            .btn-wrap {{ text-align: center; margin: 30px 0 10px 0; }}
            .btn {{ background: #0d9488; color: #ffffff !important; padding: 14px 32px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 15px; display: inline-block; box-shadow: 0 4px 12px rgba(13,148,136,0.3); }}
            .footer {{ background: #f1f5f9; padding: 20px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; line-height: 1.5; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <h1>🌿 Espacio Terapéutico</h1>
                <p>Aviso de Próximo Vencimiento de Membresía</p>
            </div>
            <div class="content">
                <div class="greeting">¡Hola, {full_name}! 👋</div>
                <div class="intro">
                    Te escribimos para recordarte que tu membresía / período de prueba en <strong>Espacio Terapéutico</strong> está por vencer en <strong>{days_left} días</strong> ({exp_date_str}).
                </div>
                
                <div class="box">
                    <div class="box-title">⏳ Estado de tu Membresía</div>
                    <div class="field"><strong>Fecha de Vencimiento:</strong> <span style="font-weight:700; background:#fef3c7; padding:2px 8px; border-radius:4px; color:#b45309;">{exp_date_str}</span></div>
                    <div class="field"><strong>Días Restantes:</strong> {days_left} días</div>
                </div>

                <div class="intro" style="margin-top: 16px;">
                    Para mantener tu acceso ininterrumpido a tus historias clínicas, agenda y herramientas, comunícate con la administración para renovar tu plan.
                </div>

                <div class="btn-wrap">
                    <a href="{site_url}" class="btn">🌿 Ingresar a Mi Consultorio</a>
                </div>
            </div>
            <div class="footer">
                Espacio Terapéutico — Tu plataforma de gestión clínica.<br>
                Si ya realizaste tu pago o renovación, por favor ignora este mensaje.
            </div>
        </div>
    </body>
    </html>
    """
    send_email_async(user_email, subject, html_content)


def ensure_usuarios_columns(db=None):
    if db is None:
        db = get_db()
    cursor = db.cursor()
    columns = [
        ('mostrar_en_directorio', 'INTEGER DEFAULT 1'),
        ('aviso_pago', 'INTEGER DEFAULT 0'),
        ('bloqueo_registro', 'INTEGER DEFAULT 0'),
        ('bloqueo_registro_rapido', 'INTEGER DEFAULT 0'),
        ('bloqueo_examen_mental', 'INTEGER DEFAULT 0'),
        ('bloqueo_tests', 'INTEGER DEFAULT 0'),
        ('bloqueo_evoluciones', 'INTEGER DEFAULT 0'),
        ('bloqueo_finanzas', 'INTEGER DEFAULT 0'),
        ('bloqueo_agenda', 'INTEGER DEFAULT 0'),
        ('bloqueo_mensajes', 'INTEGER DEFAULT 0'),
        ('bloqueo_pizarra', 'INTEGER DEFAULT 0'),
        ('bloqueo_herramientas', 'INTEGER DEFAULT 0'),
        ('bloqueo_recursos', 'INTEGER DEFAULT 0'),
        ('bloqueo_confirmaciones', 'INTEGER DEFAULT 0'),
        ('cedula', 'TEXT DEFAULT \'\''),
        ('email', 'TEXT DEFAULT \'\''),
        ('nomenclatura', 'TEXT'),
        ('descripcion_biografia', 'TEXT'),
        ('modalidades_json', 'TEXT'),
        ('whatsapp_publico', 'TEXT'),
        ('email_publico', 'TEXT'),
        ('redes_sociales_json', 'TEXT'),
        ('especialidades', 'TEXT'),
        ('pais_ubicacion', 'TEXT'),
        ('poblaciones_json', 'TEXT'),
        ('paleta_colores', 'TEXT'),
        ('blog_json', 'TEXT'),
        ('faq_json', 'TEXT'),
        ('foto_forma', "TEXT DEFAULT 'curvo'"),
        ('recordatorio_expiracion_enviado', 'TEXT DEFAULT \'\'')
    ]
    for col_name, col_type in columns:
        try:
            cursor.execute(f"ALTER TABLE usuarios ADD COLUMN {col_name} {col_type}")
        except Exception:
            pass
    try:
        db.commit()
    except Exception:
        pass

def auto_check_subscription_expiration_reminders(db):
    """
    Verifica automáticamente psicólogos cuya membresía venza en 3 días o menos
    y les envía una notificación por correo (máximo una vez cada 6 horas).
    """
    try:
        ensure_usuarios_columns(db)
        cursor = db.cursor()
        
        # Verificar última ejecución en tabla configuracion (máximo 1 vez cada 6 horas)
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'last_sub_exp_check'")
        row = cursor.fetchone()
        now_dt = datetime.datetime.now()
        
        if row and row['valor']:
            try:
                last_run = datetime.datetime.fromisoformat(row['valor'])
                if (now_dt - last_run).total_seconds() < 21600:
                    return
            except Exception:
                pass

        cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('last_sub_exp_check', ?)", (now_dt.isoformat(),))
        db.commit()

        cursor.execute("""
            SELECT id, nombres, apellidos, username, email, email_publico, fecha_expiracion_prueba, recordatorio_expiracion_enviado
            FROM usuarios 
            WHERE role != 'superadmin' AND fecha_expiracion_prueba IS NOT NULL AND fecha_expiracion_prueba != ''
        """)
        users = cursor.fetchall()
        
        for u in users:
            u_dict = dict(u)
            user_id = u_dict['id']
            email = (u_dict.get('email') or u_dict.get('email_publico') or '').strip()
            exp_str = u_dict.get('fecha_expiracion_prueba') or ''
            already_sent_exp = u_dict.get('recordatorio_expiracion_enviado') or ''
            
            if not email or '@' not in email or not exp_str:
                continue

            try:
                import math
                if 'T' in exp_str:
                    exp_date = datetime.datetime.fromisoformat(exp_str)
                else:
                    exp_date = datetime.datetime.strptime(exp_str[:10], '%Y-%m-%d')

                diff = exp_date - now_dt
                days_left = math.ceil(diff.total_seconds() / 86400)
                
                # Si faltan 3 días o menos (1 <= days_left <= 3) y no se ha enviado recordatorio para esta fecha
                if 1 <= days_left <= 3 and already_sent_exp != exp_str[:10]:
                    full_name = f"{u_dict.get('nombres') or ''} {u_dict.get('apellidos') or ''}".strip() or u_dict.get('username')
                    exp_formatted = exp_date.strftime('%d/%m/%Y')
                    send_subscription_expiring_soon_email(email, full_name, days_left, exp_formatted)
                    
                    cursor.execute("UPDATE usuarios SET recordatorio_expiracion_enviado = ? WHERE id = ?", (exp_str[:10], user_id))
                    db.commit()
            except Exception as ex_u:
                print(f"Error procesando recordatorio de suscripción para usuario {user_id}:", ex_u)
    except Exception as e:
        print("Error en auto_check_subscription_expiration_reminders:", e)


def patient_has_filled_tool_today(cursor, paciente_id, mod_clave, today_str):
    """Verifica si el paciente ya completó el registro de la herramienta el día de hoy."""
    try:
        if mod_clave == 'sueno':
            cursor.execute("SELECT id FROM registros_sueno WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'ansiedad':
            cursor.execute("SELECT id FROM registros_ansiedad WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'sobriedad':
            cursor.execute("SELECT id FROM registros_sobriedad WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'pantalla':
            cursor.execute("SELECT id FROM registro_consumo_pantalla WHERE paciente_id = ? AND (DATE(fecha_registro) = ? OR fecha_registro LIKE ?)", (paciente_id, today_str, f"{today_str}%"))
        elif mod_clave == 'cognitivo':
            cursor.execute("SELECT id FROM registros_cognitivos WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'ingesta':
            cursor.execute("SELECT id FROM registros_ingesta WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'activacion':
            cursor.execute("SELECT id FROM activacion_registros WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'adherencia':
            cursor.execute("SELECT id FROM adherencia_registros WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ?)", (paciente_id, today_str, today_str))
        elif mod_clave == 'pizarra':
            cursor.execute("SELECT id FROM pizarra_terapeutica WHERE paciente_id = ? AND (fecha_registro LIKE ? OR DATE(fecha_registro) = ?)", (paciente_id, f"{today_str}%", today_str))
        elif mod_clave == 'mood_tracker':
            cursor.execute("SELECT id FROM registros_mood_tracker WHERE paciente_id = ? AND (fecha = ? OR DATE(fecha) = ? OR DATE(fecha_registro) = ?)", (paciente_id, today_str, today_str, today_str))
        else:
            return False
        return cursor.fetchone() is not None
    except Exception as e:
        print(f"Aviso comprobando registro diario de {mod_clave} para paciente {paciente_id}:", e)
        return False


_tool_reminders_lock = threading.Lock()

def send_hourly_patient_tool_reminders(db=None, force=False):
    """
    Evaluación de herramientas terapéuticas:
    1. Registro de Sueño ('sueno'): Se evalúa a las 7:30 AM (reloj del paciente) para enviarse a las 08:00 AM (ventana 8:00 AM - 11:59 AM).
       NUNCA se envía en la tarde o noche.
    2. Resto de herramientas diarias: Se evalúan a las 7:30 PM (reloj del paciente) para enviarse a las 20:00 PM (ventana 8:00 PM - 11:59 PM).
       NUNCA se envían por la mañana.
    """
    if not _tool_reminders_lock.acquire(blocking=False):
        return 0  # Evitar ejecuciones simultáneas concurrentes

    try:
        if db is None:
            db = get_db()
        cursor = db.cursor()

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

        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        try:
            cursor.execute("""
                SELECT DISTINCT p.id, p.nombres, p.apellidos, p.cedula, p.telefono, p.username, p.psicologo_id, p.zona_horaria, p.utc_offset
                FROM pacientes p
                JOIN modulos_terapeuticos_paciente mt ON p.id = mt.paciente_id
                WHERE mt.activo = 1
            """)
            patients_with_tools = cursor.fetchall()
        except Exception:
            return 0

        reminders_sent = 0

        # Verificar estado de WhatsApp globalmente
        wa_connected = False
        try:
            from routes_notificaciones import make_wa_http_request
            r_wa = make_wa_http_request('GET', '/status', timeout=5)
            if r_wa and r_wa.status_code == 200 and r_wa.json().get('status') == 'connected':
                wa_connected = True
        except Exception:
            wa_connected = False

        for p in patients_with_tools:
            p_id = p['id']
            psic_id = p['psicologo_id'] or 1
            offset_min = p['utc_offset'] if (p['utc_offset'] is not None) else 240
            
            # Calcular hora local y fecha local exacta del paciente a partir de UTC
            patient_local = now_utc - datetime.timedelta(minutes=offset_min)
            patient_today_str = patient_local.strftime("%Y-%m-%d")
            fecha_fmt = patient_local.strftime("%d/%m/%Y")
            current_hour = patient_local.hour
            current_minute = patient_local.minute

            cursor.execute("SELECT modulo_clave, configuracion_json FROM modulos_terapeuticos_paciente WHERE paciente_id = ? AND activo = 1", (p_id,))
            active_modules = cursor.fetchall()
            
            for mod_row in active_modules:
                mod_clave = mod_row['modulo_clave']
                # Excluir explícitamente herramientas que tienen su propio motor autónomo de recordatorios
                if mod_clave in ('estimulacion_cognitiva', 'estimulacion', 'meditacion', 'meditaciones') or mod_clave not in TOOL_NAME_MAP:
                    continue

                cfg_raw = mod_row['configuracion_json']
                cfg = {}
                if cfg_raw:
                    try:
                        cfg = json.loads(cfg_raw) if isinstance(cfg_raw, str) else cfg_raw
                    except Exception:
                        cfg = {}

                # Si el recordatorio está explícitamente pausado/desactivado
                if cfg.get('recordatorio_activo') is False:
                    continue

                # Días programados (1=Lunes .. 7=Domingo)
                scheduled_days = cfg.get('dias') or [1, 2, 3, 4, 5, 6, 7]
                if patient_local.isoweekday() not in scheduled_days and not force:
                    continue

                is_sleep = (mod_clave == 'sueno')
                default_hora = '08:00' if is_sleep else '20:00'
                target_hora_str = (cfg.get('hora') or default_hora).strip()

                try:
                    th_hour, th_minute = map(int, target_hora_str.split(':')[:2])
                except Exception:
                    th_hour, th_minute = (8, 0) if is_sleep else (20, 0)

                eval_window = False
                should_dispatch_wa = False

                if force:
                    eval_window = True
                    should_dispatch_wa = True
                else:
                    # Ventana de evaluación y despacho según la hora programada personalizada:
                    if current_hour == th_hour:
                        eval_window = (current_minute >= th_minute)
                        should_dispatch_wa = (current_minute >= th_minute)
                    elif current_hour == th_hour - 1 and th_minute == 0:
                        eval_window = (current_minute >= 30)
                        should_dispatch_wa = False
                    elif th_hour < current_hour < (th_hour + 4):
                        eval_window = True
                        should_dispatch_wa = True
                    else:
                        continue

                if not eval_window:
                    continue

                # 1. Chequeo de llenado previo con fecha local del paciente
                if patient_has_filled_tool_today(cursor, p_id, mod_clave, patient_today_str):
                    cursor.execute("""
                        UPDATE cola_recordatorios_herramientas
                        SET estado = 'completado'
                        WHERE paciente_id = ? AND herramienta_tipo = ? AND fecha_programada = ? AND enviado = 0
                    """, (p_id, mod_clave, patient_today_str))
                    db.commit()
                    continue

                # 2. Generar o recuperar Token de 1 solo uso para hoy (con fecha local)
                cursor.execute("""
                    SELECT id, token FROM tokens_herramientas
                    WHERE paciente_id = ? AND herramienta_tipo = ? AND fecha_programada = ? AND usado = 0
                    ORDER BY id DESC LIMIT 1
                """, (p_id, mod_clave, patient_today_str))
                t_row = cursor.fetchone()

                if t_row:
                    token = t_row['token']
                    token_id = t_row['id']
                else:
                    import secrets
                    token = secrets.token_urlsafe(32)
                    expiracion = now_utc + datetime.timedelta(days=7)
                    cursor.execute("""
                        INSERT INTO tokens_herramientas (
                            token, paciente_id, psicologo_id, herramienta_tipo, fecha_programada, fecha_expiracion, usado
                        ) VALUES (?, ?, ?, ?, ?, ?, 0)
                    """, (token, p_id, psic_id, mod_clave, patient_today_str, expiracion.strftime("%Y-%m-%d %H:%M:%S")))
                    token_id = cursor.lastrowid
                    db.commit()

                # 3. Insertar o verificar registro en cola_recordatorios_herramientas
                cursor.execute("""
                    SELECT id, estado, enviado, pausado FROM cola_recordatorios_herramientas
                    WHERE paciente_id = ? AND herramienta_tipo = ? AND fecha_programada = ?
                """, (p_id, mod_clave, patient_today_str))
                queue_row = cursor.fetchone()
                
                if queue_row:
                    q_dict = dict(queue_row)
                    if q_dict.get('enviado') == 1 or q_dict.get('pausado') == 1 or q_dict.get('estado') in ('completado', 'enviando', 'enviado'):
                        continue
                    else:
                        cursor.execute("""
                            UPDATE cola_recordatorios_herramientas
                            SET token_id = ?, hora_programada = ?
                            WHERE id = ?
                        """, (token_id, target_hora_str, q_dict['id']))
                        db.commit()
                        queue_id = q_dict['id']
                else:
                    try:
                        cursor.execute("""
                            INSERT INTO cola_recordatorios_herramientas (
                                psicologo_id, paciente_id, herramienta_tipo, fecha_programada, hora_programada, estado, enviado, pausado, token_id
                            ) VALUES (?, ?, ?, ?, ?, 'programado', 0, 0, ?)
                        """, (psic_id, p_id, mod_clave, patient_today_str, target_hora_str, token_id))
                        db.commit()
                        queue_id = cursor.lastrowid
                    except sqlite3.IntegrityError:
                        cursor.execute("""
                            SELECT id, estado, enviado, pausado FROM cola_recordatorios_herramientas
                            WHERE paciente_id = ? AND herramienta_tipo = ? AND fecha_programada = ?
                        """, (p_id, mod_clave, patient_today_str))
                        q_existing = cursor.fetchone()
                        if not q_existing or q_existing['enviado'] == 1 or q_existing['pausado'] == 1 or q_existing['estado'] in ('completado', 'enviando', 'enviado'):
                            continue
                        queue_id = q_existing['id']

                if not should_dispatch_wa:
                    continue

                # Si el paciente tiene la app instalada, notificar directamente por Push y omitir WhatsApp
                if patient_has_active_app(p_id, db):
                    cursor.execute("""
                        UPDATE cola_recordatorios_herramientas
                        SET estado = 'enviando', enviado = 1, fecha_envio = ?
                        WHERE id = ? AND enviado = 0
                    """, (now_str, queue_id))
                    db.commit()
                    if cursor.rowcount > 0:
                        domain_host = os.environ.get('APP_URL', 'https://www.espacioterapeutico.net').rstrip('/')
                        direct_link = f"{domain_host}/herramienta/directa?token={token}"
                        first_name = (p['nombres'] or '').strip().split()[0] if p['nombres'] else 'Consultante'
                        tool_title = TOOL_NAME_MAP.get(mod_clave, 'Herramienta TerapÃ©utica')
                        try:
                            notify_patient_firebase(
                                p_id,
                                f"ðŸ“‹ {tool_title}",
                                f"Hola {first_name}, te recordamos completar tu {tool_title}.",
                                link=direct_link,
                                icon="ðŸ“‹"
                            )
                            send_webpush_notification(
                                patient_id=p_id,
                                title=f"ðŸ“‹ {tool_title}",
                                body=f"Hola {first_name}, te recordamos completar tu {tool_title}.",
                                url=direct_link
                            )
                        except Exception as _e_push:
                            print(f"[WARN] Error push herramienta a paciente {p_id}:", _e_push)

                        cursor.execute("""
                            UPDATE cola_recordatorios_herramientas
                            SET estado = 'enviado_app', enviado = 1, fecha_envio = ?, token_id = ?
                            WHERE id = ?
                        """, (now_str, token_id, queue_id))
                        db.commit()
                        reminders_sent += 1
                        continue

                if not wa_connected:
                    cursor.execute("""
                        UPDATE cola_recordatorios_herramientas
                        SET estado = 'esperando_wa'
                        WHERE id = ?
                    """, (queue_id,))
                    db.commit()
                    continue

                # 4. Procesar envío WhatsApp con BLOQUEO ATÓMICO (Previene mensajes duplicados)
                if p['telefono']:
                    # Reclamar atómicamente la fila para evitar que otro worker la envíe en paralelo
                    cursor.execute("""
                        UPDATE cola_recordatorios_herramientas
                        SET estado = 'enviando', enviado = 1, fecha_envio = ?
                        WHERE id = ? AND enviado = 0
                    """, (now_str, queue_id))
                    db.commit()
                    if cursor.rowcount == 0:
                        # Ya fue reclamado o enviado por otro proceso concurrente
                        continue

                    domain_host = os.environ.get('APP_URL', 'https://www.espacioterapeutico.net').rstrip('/')
                    direct_link = f"{domain_host}/herramienta/directa?token={token}"
                    first_name = (p['nombres'] or '').strip().split()[0] if p['nombres'] else 'Consultante'
                    tool_title = TOOL_NAME_MAP.get(mod_clave, 'Herramienta Terapéutica')
                    
                    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_herramientas_{psic_id}",))
                    tmpl_row = cursor.fetchone()
                    if not tmpl_row or not tmpl_row['valor']:
                        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'msg_herramientas'")
                        tmpl_row = cursor.fetchone()

                    try:
                        h_val, m_val = map(int, str(target_hora_str).split(':')[:2])
                        ampm_val = "PM" if h_val >= 12 else "AM"
                        h_12 = h_val - 12 if h_val > 12 else (12 if h_val == 0 else h_val)
                        hora_fmt = f"{str(h_12).zfill(2)}:{str(m_val).zfill(2)} {ampm_val}"
                    except Exception:
                        hora_fmt = str(target_hora_str or '08:00 PM')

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
                    
                    try:
                        from routes_notificaciones import make_wa_http_request
                        from routes_herramientas import clean_phone_number
                        clean_phone = clean_phone_number(p['telefono'])
                        payload = {'phone': clean_phone, 'text': msg_wa, 'user_id': psic_id, 'linkPreview': False, 'options': {'linkPreview': False}}
                        res_wa = make_wa_http_request('POST', '/send', json_data=payload, timeout=15, user_id=psic_id)
                        
                        if res_wa and res_wa.status_code == 200:
                            cursor.execute("""
                                UPDATE cola_recordatorios_herramientas
                                SET estado = 'enviado', enviado = 1, fecha_envio = ?, token_id = ?
                                WHERE id = ?
                            """, (now_str, token_id, queue_id))
                            db.commit()
                            reminders_sent += 1
                        else:
                            # Revertir reclamo si falló la entrega para reintento posterior
                            cursor.execute("""
                                UPDATE cola_recordatorios_herramientas
                                SET estado = 'error_envio', enviado = 0
                                WHERE id = ?
                            """, (queue_id,))
                            db.commit()
                    except Exception as _ex_wa:
                        print(f"Error enviando WhatsApp directo a paciente {p_id}:", _ex_wa)
                        cursor.execute("""
                            UPDATE cola_recordatorios_herramientas
                            SET estado = 'error_envio', enviado = 0
                            WHERE id = ?
                        """, (queue_id,))
                        db.commit()

        return reminders_sent
    finally:
        _tool_reminders_lock.release()

_last_cleanup_timestamp = 0
_last_wa_cron_timestamp = 0
import threading
_cleanup_lock = threading.Lock()

@app.before_request
def before_request_cleanup():
    global _last_cleanup_timestamp, _last_wa_cron_timestamp
    # Evitar ejecutar en llamadas de archivos estáticos
    if request.path.startswith('/static/'):
        return
        
    if not _cleanup_lock.acquire(blocking=False):
        return  # Alguien más ya está ejecutando esto
        
    try:
        import time
        now_ts = time.time()
        if now_ts - _last_cleanup_timestamp < 60:
            return
        _last_cleanup_timestamp = now_ts

        db = get_db()
        for fn_name, fn in [
            ('auto_cancel_unconfirmed_sessions', auto_cancel_unconfirmed_sessions),
            ('auto_check_patient_birthdays', auto_check_patient_birthdays),
            ('auto_check_subscription_expiration_reminders', auto_check_subscription_expiration_reminders)
        ]:
            try:
                fn(db)
            except Exception as task_err:
                print(f"Aviso en tarea de segundo plano {fn_name}: {task_err}")

        # Disparar recordatorios y confirmaciones WhatsApp en segundo plano (asíncrono para mantener respuesta inmediata al usuario)
        if now_ts - _last_wa_cron_timestamp >= 120:
            _last_wa_cron_timestamp = now_ts
            def _bg_wa_worker():
                with app.app_context():
                    try:
                        from routes_notificaciones import execute_whatsapp_reminders, WHATSAPP_SERVICE_URL
                        import requests
                        try:
                            requests.get(f"{WHATSAPP_SERVICE_URL.rstrip('/')}/status", params={'user_id': '1'}, timeout=8)
                        except Exception:
                            pass
                        execute_whatsapp_reminders()
                    except Exception as _ex_bg_wa:
                        print("Aviso en bg execute_whatsapp_reminders:", _ex_bg_wa)
            threading.Thread(target=_bg_wa_worker, daemon=True).start()
    except Exception as e_bg:
        print("Aviso en ejecutor en segundo plano before_request_cleanup:", e_bg)
    finally:
        _cleanup_lock.release()

@app.route('/api/cron/process-notifications', methods=['GET', 'POST'])
def cron_process_notifications():
    """
    Endpoint dedicado para disparadores de cron externos (cron-job.org, uptime bots, etc.)
    Procesa todas las alertas y notificaciones periódicas (citas 24h para psicólogo,
    confirmaciones y recordatorios por WhatsApp, cumpleaños, meditaciones, tareas terapéuticas)
    y mantiene despierto el servidor de forma confiable.
    """
    CRON_SECRET = os.environ.get('CRON_SECRET', 'espacioterapeutico_cron_2024')
    provided_key = request.args.get('key') or request.headers.get('X-Cron-Key', '')
    user_agent = (request.headers.get('User-Agent') or '').lower()
    is_known_cron = 'cron-job.org' in user_agent or 'pythonanywhere' in user_agent
    
    # Autorizar si coincide la clave secreta, viene de cron-job.org o el usuario tiene sesión activa
    if provided_key != CRON_SECRET and not is_known_cron and 'user_id' not in session:
        return jsonify({'error': 'No autorizado. Se requiere clave de cron válida (?key=...) o sesión activa.'}), 401

    results = {}
    from datetime import datetime
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("America/Caracas")
        now_dt = datetime.now(tz)
    except Exception:
        now_dt = datetime.now()

    db = get_db()
    
    from routes_notificaciones import execute_whatsapp_reminders, WHATSAPP_SERVICE_URL
    def _ping_render_wa(d=None):
        try:
            import requests
            r = requests.get(f"{WHATSAPP_SERVICE_URL.rstrip('/')}/status", params={'user_id': '1'}, timeout=10)
            return {'status': 'ok', 'http_code': r.status_code}
        except Exception as _e:
            return {'status': 'warning', 'detail': str(_e)}

    tasks = [
        ('whatsapp_render_keepalive', _ping_render_wa),
        ('auto_send_whatsapp_reminders', lambda d: execute_whatsapp_reminders(d)),
        ('auto_send_appointment_reminders', auto_send_appointment_reminders),
        ('auto_send_confirmation_requests', auto_send_confirmation_requests),
        ('auto_check_patient_birthdays', auto_check_patient_birthdays),
        ('auto_check_subscription_expiration_reminders', auto_check_subscription_expiration_reminders)
    ]
    
    for task_name, task_func in tasks:
        try:
            r = task_func(db)
            results[task_name] = r if isinstance(r, dict) else 'ok'
        except Exception as err:
            results[task_name] = f"error: {str(err)}"

    return jsonify({
        'status': 'ok',
        'timestamp': now_dt.strftime('%Y-%m-%d %H:%M:%S'),
        'results': results
    })

def auto_settle_patient_debts(db, patient_id):
    if not patient_id:
        return
    cursor = db.cursor()
    
    cursor.execute("""
        SELECT id, estado_pago, monto, tipo_consulta, referencia 
        FROM agenda_finanzas 
        WHERE paciente_id = ? AND estado_pago IN ('Pendiente', 'Cancelada sin aviso')
          AND COALESCE(monto, 0) > 0
          AND (tipo_consulta IS NULL OR tipo_consulta NOT LIKE '%Fraccionad%')
          AND (referencia IS NULL OR referencia NOT LIKE '%pago parcial%')
        ORDER BY fecha ASC, id ASC
    """, (patient_id,))
    debts = cursor.fetchall()
    
    if not debts:
        return
        
    for debt in debts:
        cursor.execute("""
            SELECT id, cantidad_sesiones 
            FROM agenda_finanzas 
            WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
              AND id != ?
            ORDER BY fecha ASC, id ASC LIMIT 1
        """, (patient_id, debt['id']))
        pkg = cursor.fetchone()
        if not pkg:
            break
            
        debt_id = debt['id']
        debt_status = debt['estado_pago']
        new_status = 'Cancelada sin aviso - Paga' if debt_status == 'Cancelada sin aviso' else 'Paga'
        
        pkg_id = pkg['id']
        pkg_cant = pkg['cantidad_sesiones'] or 1
        if pkg_cant > 1:
            cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = ? WHERE id = ?", (pkg_cant - 1, pkg_id))
        else:
            cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = 0, control_uso = 'Consumida' WHERE id = ?", (pkg_id,))
            
        cursor.execute("""
            UPDATE agenda_finanzas 
            SET estado_pago = ?, control_uso = 'Consumida', monto = 0.0,
                metodo_pago = 'Descontado de Prepago', referencia = 'Prepago',
                fecha_liquidacion = datetime('now', 'localtime')
            WHERE id = ?
        """, (new_status, debt_id))
        
    db.commit()

def sync_patient_to_firebase(patient_id):
    try:
        import requests
        # Usar sqlite3 directo para evitar depender del contexto g si se corre fuera de una petición
        conn = sqlite3.connect(DATABASE, timeout=30.0)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM pacientes WHERE id = ?", (patient_id,))
        patient = cursor.fetchone()
        if not patient:
            conn.close()
            return False
            
        # Obtener el nombre del psicólogo y sus métodos de pago
        psic_nombre = "Psic. Paulo Mora"
        metodos_pago = ""
        if patient["psicologo_id"]:
            cursor.execute("SELECT nombres, apellidos, metodos_pago FROM usuarios WHERE id = ?", (patient["psicologo_id"],))
            psic = cursor.fetchone()
            if psic:
                psic_nombre = f"Psic. {psic['nombres']} {psic['apellidos']}"
                metodos_pago = psic['metodos_pago'] or ""

        patient_data = {
            "id": patient["id"],
            "nombres": patient["nombres"],
            "apellidos": patient["apellidos"],
            "cedula": patient["cedula"],
            "username": patient["username"] or patient["cedula"],
            "password_hash": patient["password_hash"],
            "pregunta_seguridad_1": patient["pregunta_seguridad_1"],
            "respuesta_seguridad_1_hash": patient["respuesta_seguridad_1_hash"],
            "pregunta_seguridad_2": patient["pregunta_seguridad_2"],
            "respuesta_seguridad_2_hash": patient["respuesta_seguridad_2_hash"],
            "email": patient["email"],
            "telefono": patient["telefono"],
            "psicologo_asignado": psic_nombre,
            "metodos_pago": metodos_pago
        }
        
        # Conciliar automáticamente deudas pendientes si el consultante tiene consultas prepagadas
        auto_settle_patient_debts(conn, patient_id)
        
        # 1. Consultas disponibles (prepagadas)
        cursor.execute("""
            SELECT SUM(cantidad_sesiones) FROM agenda_finanzas 
            WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
        """, (patient_id,))
        prepagadas = cursor.fetchone()[0] or 0
        
        # 2. Deuda agrupada por moneda (incluye Pendiente y Cancelada sin aviso con monto > 0)
        cursor.execute("""
            SELECT moneda, SUM(monto) FROM agenda_finanzas
            WHERE paciente_id = ? AND estado_pago IN ('Pendiente', 'Cancelada sin aviso')
              AND COALESCE(monto, 0) > 0
            GROUP BY moneda
        """, (patient_id,))
        deudas = {row[0]: row[1] or 0.0 for row in cursor.fetchall()}
        for currency in ['USD', 'EUR', 'BSD']:
            if currency not in deudas:
                deudas[currency] = 0.0
                
        # 3. Datos clínicos compartidos de la última evolución
        cursor.execute("""
            SELECT anotaciones_proxima, tareas_asignadas, recursos_entregados
            FROM sesiones
            WHERE paciente_id = ?
            ORDER BY fecha DESC, id DESC LIMIT 1
        """, (patient_id,))
        last_session = cursor.fetchone()
        
        compartido = {
            "temas_proxima_sesion": last_session["anotaciones_proxima"] if last_session else "",
            "tareas_asignadas": last_session["tareas_asignadas"] if last_session else "",
            "recursos_entregados": last_session["recursos_entregados"] if last_session else ""
        }
        
        # Obtener próxima cita agendada a partir de hoy que no haya sido evolucionada
        from datetime import datetime
        today_str = datetime.now().strftime("%Y-%m-%d")
        now_time_str = datetime.now().strftime("%H:%M")
        cursor.execute("""
            SELECT fecha, hora, tipo_consulta FROM agenda_finanzas
            WHERE paciente_id = ? 
              AND id NOT IN (SELECT DISTINCT agenda_id FROM sesiones WHERE agenda_id IS NOT NULL)
              AND estado_pago NOT IN ('Cancelada', 'Cancelada con aviso', 'Cancelada sin aviso', 'Cancelada sin aviso - Paga', 'Reprogramada')
              AND (fecha > ? OR (fecha = ? AND hora >= ?))
            ORDER BY fecha ASC, hora ASC LIMIT 1
        """, (patient_id, today_str, today_str, now_time_str))
        next_session_row = cursor.fetchone()
        
        proxima_cita = {
            "fecha": next_session_row["fecha"] if next_session_row else None,
            "hora": next_session_row["hora"] if next_session_row else None,
            "tipo_consulta": next_session_row["tipo_consulta"] if next_session_row else None
        }
        
        # 6. Sincronizar mapa ligero de IDs de citas evolucionadas/completadas para conciliar en restauraciones de respaldos
        cursor.execute("SELECT DISTINCT agenda_id FROM sesiones WHERE paciente_id = ? AND agenda_id IS NOT NULL", (patient_id,))
        completed_agenda_ids = [row[0] for row in cursor.fetchall()]

        conn.close()
        
        # 1. Guardar en /usuarios_pacientes/<username> para inicio de sesión rápido
        username_key = patient_data["username"].replace(".", "_").replace("$", "_").replace("[", "_").replace("]", "_").replace("#", "_").lower()
        requests.put(f"{FIREBASE_DB_URL}/usuarios_pacientes/{username_key}.json", json=patient_data, timeout=3.0)
        
        # 2. Guardar perfil completo en /pacientes/<id>/perfil
        requests.put(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/perfil.json", json=patient_data, timeout=3.0)
        
        # 3. Guardar resumen financiero en /pacientes/<id>/finanzas
        requests.put(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/finanzas.json", json={
            "prepagadas": prepagadas,
            "deuda": deudas
        }, timeout=3.0)
        
        # 4. Guardar seguimiento clínico compartido en /pacientes/<id>/compartido
        requests.put(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/compartido.json", json=compartido, timeout=3.0)
        
        # 5. Guardar próxima cita en /pacientes/<id>/proxima_cita
        requests.put(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/proxima_cita.json", json=proxima_cita, timeout=3.0)
        
        requests.put(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/citas_completadas.json", json=completed_agenda_ids, timeout=3.0)

        return True
    except Exception as e:
        print(f"Error syncing to Firebase: {e}")
        return False

def delete_patient_from_firebase(patient_id, u_key=None):
    """Elimina síncronamente los datos del paciente de Firebase Realtime Database para evitar reapariciones."""
    try:
        import requests
        key_to_delete = u_key
        if not key_to_delete:
            conn = sqlite3.connect(DATABASE, timeout=30.0)
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute("SELECT username, cedula FROM pacientes WHERE id = ?", (patient_id,))
            p = c.fetchone()
            conn.close()
            if p:
                key_to_delete = (p['username'] or p['cedula'] or '').strip()

        if key_to_delete:
            clean_key = key_to_delete.replace(".", "_").replace("$", "_").replace("[", "_").replace("]", "_").replace("#", "_").lower()
            requests.delete(f"{FIREBASE_DB_URL}/usuarios_pacientes/{clean_key}.json", timeout=4.0)
        
        requests.delete(f"{FIREBASE_DB_URL}/pacientes/{patient_id}.json", timeout=4.0)
    except Exception as e:
        print(f"Error deleting patient {patient_id} from Firebase: {e}")

def sync_all_psychologist_patients_to_firebase(psych_id):
    """Vuelve a sincronizar todos los pacientes de un psicólogo en Firebase (útil al cambiar métodos de pago)."""
    def _async_sync():
        try:
            conn = sqlite3.connect(DATABASE, timeout=30.0)
            c = conn.cursor()
            c.execute("SELECT id FROM pacientes WHERE psicologo_id = ?", (psych_id,))
            p_ids = [r[0] for r in c.fetchall()]
            conn.close()
            for pid in p_ids:
                sync_patient_to_firebase(pid)
        except Exception as e:
            print(f"Error syncing psychologist {psych_id} patients to Firebase: {e}")
    import threading
    threading.Thread(target=_async_sync).start()


# Decorador para requerir inicio de sesión
def login_required(f):
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Debe iniciar sesión.'}), 401
        return f(*args, **kwargs)
    return decorated_function

# Carpeta para archivos adjuntos de evoluciones (ubicación persistente junto al ejecutable/script)
import sys
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'archivos_adjuntos')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

@app.route('/api/upload', methods=['POST'])
def upload_file():
    if 'user_id' not in session and 'patient_id' not in session:
        return jsonify({'error': 'No autorizado. Debe iniciar sesión.'}), 401
        
    if 'file' not in request.files:
        return jsonify({'error': 'No se cargó ningún archivo.'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Nombre de archivo vacío.'}), 400
    
    try:
        import uuid
        ext = os.path.splitext(file.filename)[1]
        unique_name = f"{uuid.uuid4().hex}{ext}"
        filepath = os.path.join(UPLOAD_FOLDER, unique_name)
        file.save(filepath)
        return jsonify({
            'success': 'Archivo subido con éxito.',
            'filename': unique_name,
            'original_name': file.filename
        })
    except Exception as e:
        return jsonify({'error': f'Error al guardar archivo: {str(e)}'}), 500

@app.route('/api/files/<filename>', methods=['GET'])
@app.route('/uploads/<filename>', methods=['GET'])
def get_uploaded_file(filename):
    clean_filename = os.path.basename(filename)
    filepath = os.path.join(UPLOAD_FOLDER, clean_filename)
    if not os.path.exists(filepath):
        return jsonify({'error': 'Archivo no encontrado.'}), 404
    return send_file(filepath)


# ==========================================
@app.after_request
def add_header(r):
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    r.headers["Pragma"] = "no-cache"
    r.headers["Expires"] = "0"
    return r

@app.context_processor
def inject_asset_version():
    import time
    return {'asset_v': int(time.time())}

@app.route('/contacto-whatsapp')
@app.route('/contacto-whatsapp/<path:slug>')
@app.route('/whatsapp')
@app.route('/whatsapp/<path:slug>')
def bridge_contacto_whatsapp(slug=None):
    import urllib.parse
    slug_val = slug or request.args.get('slug')
    phone_param = request.args.get('phone')
    text_param = request.args.get('text')
    clean_phone = None
    therapist_name = 'Espacio Terapéutico'
    if phone_param:
        clean_phone = ''.join(ch for ch in phone_param if ch.isdigit())
    db = get_db()
    cursor = db.cursor()
    if not clean_phone and slug_val:
        clean_slug = slug_val.strip()
        cursor.execute('SELECT nombres, apellidos, whatsapp_publico FROM usuarios WHERE slug = ? OR slug = ?', (clean_slug, f'psic.{clean_slug.replace("psic.", "")}') )
        row = cursor.fetchone()
        if not row:
            cursor.execute('SELECT nombres, apellidos, whatsapp_publico FROM usuarios WHERE username = ? OR id = ?', (clean_slug, clean_slug))
            row = cursor.fetchone()
        if row:
            therapist_name = f"{row['nombres']} {row['apellidos']}".strip()
            if row['whatsapp_publico']:
                clean_phone = ''.join(ch for ch in str(row['whatsapp_publico']) if ch.isdigit())
    if not clean_phone:
        cursor.execute('SELECT nombres, apellidos, whatsapp_publico FROM usuarios WHERE id = 1')
        row1 = cursor.fetchone()
        if row1 and row1['whatsapp_publico']:
            therapist_name = f"{row1['nombres']} {row1['apellidos']}".strip()
            clean_phone = ''.join(ch for ch in str(row1['whatsapp_publico']) if ch.isdigit())
        else:
            clean_phone = '584245926114'
    if not text_param:
        if therapist_name and therapist_name != 'Espacio Terapéutico':
            msg_text = f'Hola {therapist_name}, me comunico desde la web de Espacio Terapéutico y me gustaría consultar información sobre tus servicios y disponibilidad.'
        else:
            msg_text = 'Hola, me comunico desde la web de Espacio Terapéutico y me gustaría consultar información sobre sus servicios de psicología.'
    else:
        msg_text = text_param
    encoded_text = urllib.parse.quote(msg_text)
    wa_url = f'https://wa.me/{clean_phone}?text={encoded_text}'
    return render_template('bridge_whatsapp.html', wa_url=wa_url, therapist_name=therapist_name)

@app.route('/')
@app.route('/inicio')
@app.route('/login')
@app.route('/para-psicologos')
@app.route('/psic.<path:slug>')
@app.route('/psic/<path:slug>')
@app.route('/psicologo/<path:slug>')
@app.route('/agendar/<path:slug>')
@app.route('/<path:slug>/agendar')
@app.route('/registro/<path:slug>')
def index(slug=None):
    path = request.path.strip('/')
    db = get_db()
    cursor = db.cursor()
    
    host_url = request.host_url.rstrip('/')
    
    # Meta tags por defecto para la portada principal de la plataforma
    og_title = "Espacio Terapéutico | Consultorio Digital"
    og_description = "Plataforma integral de gestión clínica y auto-agendamiento para psicólogos y profesionales de la salud mental."
    og_image = f"{host_url}/static/logo.png"
    og_url = request.url

    # Identificar si la ruta corresponde a un psicólogo específico (agendar, perfil o registro)
    identifier = None
    prof_palette = None
    initial_therapist_name = None
    initial_therapist_photo = None
    initial_therapist_nomenclatura = None
    initial_foto_forma = 'curvo'
    initial_therapist_data_json = None
    is_public_profile_route = False

    if path.startswith('psic.') or path.startswith('psicologo/') or path.startswith('psic/'):
        is_public_profile_route = True
    if path.startswith('agendar/'):
        identifier = path.replace('agendar/', '').strip()
    elif path.startswith('psicologo/'):
        identifier = path.replace('psicologo/', '').strip()
    elif path.startswith('psic/'):
        identifier = path.replace('psic/', '').strip()
    elif path.startswith('psic.'):
        identifier = path.strip()
    elif path.startswith('registro/'):
        identifier = path.replace('registro/', '').strip()
    elif request.args.get('fast_booking'):
        identifier = request.args.get('fast_booking').strip()

    active_profile_subtab = None
    if identifier and '/' in identifier:
        parts = identifier.split('/', 1)
        identifier = parts[0].strip()
        sub = parts[1].strip().lower().replace('%20', '-').replace(' ', '-')
        if 'servicio' in sub:
            active_profile_subtab = 'servicios'
        elif 'contact' in sub:
            active_profile_subtab = 'contacto'
        elif 'pregunta' in sub or 'faq' in sub:
            active_profile_subtab = 'faq'
        elif 'blog' in sub or 'articulo' in sub:
            active_profile_subtab = 'blog'
        elif 'conoce' in sub:
            active_profile_subtab = 'conoceme'

    if identifier:
        try:
            psych = get_psychologist_by_id_or_slug(cursor, identifier)
            if psych:
                _pref = (psych.get('prefijo_profesional') or 'Psic.').strip()
                nom_comp = f"{_pref} {psych.get('nombres') or ''} {psych.get('apellidos') or ''}".strip()
                if active_profile_subtab == 'servicios':
                    og_title = f"Servicios y Enfoque Clínico | {nom_comp}"
                    og_description = f"Descubre los servicios de psicoterapia online y presencial ofrecidos por {nom_comp}."
                elif active_profile_subtab == 'contacto':
                    og_title = f"Contacto y Agendamiento | {nom_comp}"
                    og_description = f"Comunícate directamente con {nom_comp} para iniciar tu proceso terapéutico."
                elif active_profile_subtab == 'faq':
                    og_title = f"Preguntas Frecuentes | {nom_comp}"
                    og_description = f"Respuestas a dudas comunes sobre sesiones, honorarios y metodología con {nom_comp}."
                elif active_profile_subtab == 'blog':
                    og_title = f"Artículos y Recursos de Psicología | {nom_comp}"
                    og_description = f"Lecturas y reflexiones sobre bienestar emocional y psicología por {nom_comp}."
                else:
                    og_title = f"{nom_comp} | Reserva tu Cita en Espacio Terapéutico"
                    og_description = f"Agenda tu consulta psicológica online o presencial con {nom_comp} de forma rápida y segura."
                
                # Datos para SSR / carga instantánea sin parpadeo del perfil público
                paleta_key = psych.get('paleta_colores') or 'violeta'
                profile_color_palettes = {
                    'violeta': {'heroBg': 'linear-gradient(135deg, #3b1940 0%, #17091b 100%)', 'accent': '#702e5e', 'accentLight': '#a855f7', 'soft': '#fdf4ff', 'border': '#f0abfc', 'pill': '#fce7f3'},
                    'oceano': {'heroBg': 'linear-gradient(135deg, #0f2942 0%, #071321 100%)', 'accent': '#0284c7', 'accentLight': '#38bdf8', 'soft': '#f0f9ff', 'border': '#7dd3fc', 'pill': '#e0f2fe'},
                    'salvia': {'heroBg': 'linear-gradient(135deg, #11362c 0%, #071a15 100%)', 'accent': '#0d9488', 'accentLight': '#2dd4bf', 'soft': '#f0fdfa', 'border': '#5eead4', 'pill': '#ccfbf1'},
                    'terracota': {'heroBg': 'linear-gradient(135deg, #431d17 0%, #1f0b08 100%)', 'accent': '#c2410c', 'accentLight': '#fb923c', 'soft': '#fff7ed', 'border': '#fdba74', 'pill': '#ffedd5'},
                    'indigo': {'heroBg': 'linear-gradient(135deg, #1e1b4b 0%, #0f172a 100%)', 'accent': '#4f46e5', 'accentLight': '#818cf8', 'soft': '#eef2ff', 'border': '#a5b4fc', 'pill': '#e0e7ff'},
                    'rosa': {'heroBg': 'linear-gradient(135deg, #4c1d3d 0%, #240b1c 100%)', 'accent': '#db2777', 'accentLight': '#f472b6', 'soft': '#fdf2f8', 'border': '#f9a8d4', 'pill': '#fce7f3'}
                }
                prof_palette = profile_color_palettes.get(paleta_key, profile_color_palettes['violeta'])
                initial_therapist_name = nom_comp
                initial_therapist_nomenclatura = psych.get('nomenclatura') or psych.get('estudios') or 'Psicólogo Clínico'
                
                redes_raw = psych.get('redes_sociales_json')
                redes_dict = {}
                if redes_raw:
                    try:
                        redes_dict = json.loads(redes_raw) if isinstance(redes_raw, str) else redes_raw
                    except Exception:
                        redes_dict = {}
                initial_foto_forma = psych.get('foto_forma') or (redes_dict.get('foto_forma') if isinstance(redes_dict, dict) else 'curvo') or 'curvo'

                try:
                    from routes_admin import serialize_public_therapist_dict
                    t_dict = serialize_public_therapist_dict(psych)
                    if t_dict.get('mostrar_tarifas_publicas'):
                        cursor.execute("""
                            SELECT id, pais, modalidad, costo_individual, costo_paquete, sesiones_paquete, moneda
                            FROM tarifas_pais
                            WHERE psicologo_id = ?
                            ORDER BY pais ASC, modalidad ASC
                        """, (psych['id'],))
                        t_dict['tarifas_pais'] = [dict(r) for r in cursor.fetchall()]
                    else:
                        t_dict['tarifas_pais'] = []
                    initial_therapist_data_json = json.dumps(t_dict)
                except Exception:
                    initial_therapist_data_json = None
                
                # Buscar foto de perfil / título del psicólogo
                foto_usr = psych.get('foto_perfil') or psych.get('foto_titulo')
                if foto_usr:
                    initial_therapist_photo = foto_usr
                    if foto_usr.startswith('http://') or foto_usr.startswith('https://'):
                        og_image = foto_usr
                    elif foto_usr.startswith('/'):
                        og_image = f"{host_url}{foto_usr}"
                    elif not foto_usr.startswith('data:'):
                        og_image = f"{host_url}/static/{foto_usr}"
        except Exception:
            pass

    has_active_session = bool(session.get('user_id') or session.get('patient_id'))
    session_user_type = 'therapist' if session.get('user_id') else ('patient' if session.get('patient_id') else None)

    return render_template('index.html', 
                           initial_profile_tab=active_profile_subtab,
                           og_title=og_title, 
                           og_description=og_description, 
                           og_image=og_image, 
                           og_url=og_url,
                           prof_palette=prof_palette,
                           initial_therapist_name=initial_therapist_name,
                           initial_therapist_photo=initial_therapist_photo,
                           initial_therapist_nomenclatura=initial_therapist_nomenclatura,
                           initial_foto_forma=initial_foto_forma,
                           initial_therapist_data_json=initial_therapist_data_json,
                           is_public_profile_route=is_public_profile_route,
                           has_active_session=has_active_session,
                           session_user_type=session_user_type,
                           asset_v=int(time.time()))

@app.route('/.well-known/assetlinks.json')
def serve_assetlinks():
    """Digital Asset Links declaration for Google Play Trusted Web Activity (TWA)."""
    pkg = os.environ.get("ANDROID_PACKAGE_NAME", "net.espacioterapeutico.app")
    fingerprints = os.environ.get(
        "ANDROID_SHA256_FINGERPRINTS",
        '["F3:C0:57:86:79:C3:6D:0C:F7:5D:56:8C:53:6F:EE:EB:83:95:99:79:31:5B:88:C5:47:42:5E:B4:AB:F5:7A:03", "B2:16:5F:78:30:3B:23:4F:8F:FC:E4:E4:14:CC:B4:AA:BA:11:AB:9D:31:10:2E:71:73:1D:DF:30:6C:D9:25:6A", "14:6D:E9:78:E2:3E:04:D9:6A:B9:94:05:A4:F0:4B:9B:F3:11:36:9C:CE:BD:86:EC:4A:26:A6:6F:E8:4A:8D:70"]'
    )
    try:
        fp_list = json.loads(fingerprints) if isinstance(fingerprints, str) else fingerprints
    except Exception:
        fp_list = [fingerprints]
    play_fp = "F3:C0:57:86:79:C3:6D:0C:F7:5D:56:8C:53:6F:EE:EB:83:95:99:79:31:5B:88:C5:47:42:5E:B4:AB:F5:7A:03"
    if play_fp not in fp_list:
        fp_list.insert(0, play_fp)
    data = [{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": pkg,
            "sha256_cert_fingerprints": fp_list
        }
    }]
    return jsonify(data)

@app.route('/google47ae4276c68599b9.html')
def serve_google_site_verification():
    return Response("google-site-verification: google47ae4276c68599b9.html", mimetype='text/html')

@app.route('/privacidad')
@app.route('/politica-de-privacidad')
def serve_privacidad():
    return render_template('privacidad.html')

@app.route('/manifest.json')
def serve_manifest():
    return send_file(get_resource_path('static/manifest.json'), mimetype='application/manifest+json')

@app.route('/firebase-messaging-sw.js')
@app.route('/sw.js')
def serve_sw():
    try:
        sw_path = get_resource_path('static/sw.js')
        with open(sw_path, 'r', encoding='utf-8') as f:
            sw_content = f.read()
    except Exception as e:
        sw_content = ""
        
    valid_cfg = {
        "apiKey": "AIzaSyDRQlUEv1SToy5ZdQQyUuYZDIhejeJ81zM",
        "authDomain": "espacio-terapeutico.firebaseapp.com",
        "databaseURL": "https://espacio-terapeutico-default-rtdb.firebaseio.com",
        "projectId": "espacio-terapeutico",
        "storageBucket": "espacio-terapeutico.firebasestorage.app",
        "messagingSenderId": "437385369836",
        "appId": "1:437385369836:web:f3745dc8d65d7ca418edc9",
        "measurementId": "G-M04FWL2963"
    }

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT valor FROM configuracion WHERE clave = 'firebase_config'")
    row = cursor.fetchone()
    
    import json
    if row and row[0]:
        try:
            saved = json.loads(row[0])
            saved["apiKey"] = valid_cfg["apiKey"]
            config_dict_str = json.dumps(saved)
        except Exception:
            config_dict_str = json.dumps(valid_cfg)
    else:
        config_dict_str = json.dumps(valid_cfg)
        
    if config_dict_str:
        firebase_sw_code = f"""
// === FIREBASE CLOUD MESSAGING INYECTADO ===
importScripts('https://www.gstatic.com/firebasejs/10.7.1/firebase-app-compat.js');
importScripts('https://www.gstatic.com/firebasejs/10.7.1/firebase-messaging-compat.js');

try {{
  firebase.initializeApp({config_dict_str});
  const messaging = firebase.messaging();
  messaging.onBackgroundMessage((payload) => {{
    console.log('[FCM] Mensaje en segundo plano recibido por SDK:', payload);
    const title = (payload.notification && payload.notification.title) || (payload.data && payload.data.title) || 'Espacio Terapéutico';
    const body = (payload.notification && payload.notification.body) || (payload.data && payload.data.body) || (payload.data && payload.data.mensaje) || 'Tienes una nueva notificación.';
    const url = (payload.data && payload.data.url) || (payload.data && payload.data.link) || (payload.data && payload.data.click_action) || '/';
    const icon = (payload.notification && payload.notification.icon) || (payload.data && payload.data.icon) || '/static/logo.png';
    const tag = (payload.notification && payload.notification.tag) || (payload.data && payload.data.tag) || ('notif-' + title).replace(/\\s+/g, '_').substring(0, 40);

    return self.registration.showNotification(title, {{
      body: body,
      icon: icon,
      badge: '/static/badge.png',
      tag: tag,
      renotify: true,
      vibrate: [200, 100, 200],
      data: {{ url: url }}
    }});
  }});
}} catch(err) {{
  console.error("Fallo al inicializar Firebase SDK en el SW:", err);
}}
// ===========================================
"""
        sw_content = firebase_sw_code + "\n" + sw_content
        
    response = Response(sw_content, mimetype='application/javascript')
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

def push_all_data_to_firebase():
    """
    Sincroniza y guarda FORZOSAMENTE todos los consultantes, citas (agenda_finanzas)
    y evoluciones (sesiones) de SQLite en Firebase Realtime Database.
    Además genera un respaldo local comprimido de seguridad en backups/.
    """
    import urllib.request
    import json
    import requests

    db = get_db()
    cursor = db.cursor()

    # 1. Crear snapshot local de respaldo en backups/
    try:
        backup_dir = os.path.join(BASE_DIR, 'backups')
        if not os.path.exists(backup_dir):
            os.makedirs(backup_dir)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        backup_path = os.path.join(backup_dir, f"copia_seguridad_clinica_{stamp}.db")
        backup_conn = sqlite3.connect(backup_path)
        db.backup(backup_conn)
        backup_conn.close()
    except Exception as b_err:
        print(f"Advertencia al crear backup local: {b_err}")

    # 2. Sincronizar pacientes hacia Firebase
    cursor.execute("SELECT * FROM pacientes")
    pacientes = [dict(row) for row in cursor.fetchall()]

    total_p = len(pacientes)
    total_a = 0
    total_s = 0

    for p in pacientes:
        p_id = p['id']
        p_username = (p.get('username') or '').strip().lower()

        # Datos de perfil
        perfil_payload = {
            'nombres': p.get('nombres') or '',
            'apellidos': p.get('apellidos') or '',
            'cedula': p.get('cedula') or '',
            'username': p.get('username') or '',
            'metodos_pago': p.get('metodos_pago') or '',
            'telefono': p.get('telefono') or '',
            'email': p.get('email') or '',
            'genero': p.get('genero') or '',
            'edad': p.get('edad') or '',
            'residencia_actual': p.get('residencia_actual') or ''
        }

        try:
            requests.put(f"{FIREBASE_DB_URL}/pacientes/{p_id}/perfil.json", json=perfil_payload, timeout=4.0)
            if p_username:
                requests.put(f"{FIREBASE_DB_URL}/usuarios_pacientes/{p_username}.json", json=perfil_payload, timeout=4.0)
        except Exception:
            pass

        # Sincronizar Citas/Agenda
        cursor.execute("SELECT * FROM agenda_finanzas WHERE paciente_id = ?", (p_id,))
        citas = [dict(row) for row in cursor.fetchall()]
        total_a += len(citas)
        citas_dict = {}
        for c in citas:
            c_id = str(c['id'])
            citas_dict[c_id] = {
                'codigo_cita': f"CITA-#{str(c['id']).zfill(4)}",
                'fecha': c.get('fecha'),
                'hora': c.get('hora'),
                'modalidad': c.get('modalidad', 'Online'),
                'monto': c.get('monto', 0.0),
                'estado_pago': c.get('estado_pago', 'Pendiente'),
                'metodo_pago': c.get('metodo_pago', ''),
                'fecha_registro': c.get('fecha_registro', '')
            }
        try:
            requests.put(f"{FIREBASE_DB_URL}/pacientes/{p_id}/citas_solicitadas.json", json=citas_dict, timeout=4.0)
        except Exception:
            pass

        # Sincronizar Evoluciones / Sesiones
        cursor.execute("SELECT * FROM sesiones WHERE paciente_id = ?", (p_id,))
        sesiones = [dict(row) for row in cursor.fetchall()]
        total_s += len(sesiones)
        diario_dict = {}
        for s in sesiones:
            s_id = str(s['id'])
            diario_dict[s_id] = {
                'agenda_id': s.get('agenda_id'),
                'fecha': s.get('fecha'),
                'modalidad': s.get('modalidad'),
                'estado': s.get('estado', 'Realizada'),
                'resumen': s.get('resumen', ''),
                'tareas_asignadas': s.get('tareas_asignadas', ''),
                'recursos_entregados': s.get('recursos_entregados', ''),
                'anotaciones_proxima': s.get('anotaciones_proxima', '')
            }
        try:
            requests.put(f"{FIREBASE_DB_URL}/pacientes/{p_id}/diario.json", json=diario_dict, timeout=4.0)
        except Exception:
            pass

    return {
        'total_pacientes': total_p,
        'total_citas': total_a,
        'total_evoluciones': total_s,
        'timestamp': datetime.datetime.now().isoformat()
    }

@app.route('/api/sync/force-firebase', methods=['POST', 'GET'])
def force_sync_firebase():
    if not session.get('user_id'):
        return jsonify({'error': 'No autenticado.'}), 401
    if session.get('role') not in ('superadmin', 'admin'):
        return jsonify({'error': 'Acceso denegado. Se requiere sesión de SuperAdmin.'}), 403
    try:
        # 1. Guardar y subir todos los datos a Firebase
        stats = push_all_data_to_firebase()
        # 2. Restaurar/combinar datos nuevos que vengan de Firebase
        restore_patients_from_firebase()
        return jsonify({
            'success': 'Todos los datos (consultantes, citas y evoluciones) fueron guardados y respaldados exitosamente en la nube.',
            'total_pacientes': stats['total_pacientes'],
            'total_citas': stats['total_citas'],
            'total_evoluciones': stats['total_evoluciones'],
            'timestamp': stats['timestamp']
        })
    except Exception as e:
        print(f"Error en guardado forzado a Firebase: {e}")
        return jsonify({'error': f'Error al guardar en nube: {str(e)}'}), 500

@app.route('/api/health', methods=['GET'])
def health_check():
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT COUNT(*) FROM pacientes")
        total_p = cursor.fetchone()[0]
        return jsonify({
            'status': 'ok',
            'database': 'connected',
            'total_pacientes': total_p,
            'schema_version': CURRENT_SCHEMA_VER,
            'timestamp': datetime.datetime.now().isoformat()
        })
    except Exception as e:
        return jsonify({'status': 'error', 'details': str(e)}), 500

if __name__ == '__main__':
    # Cerrar la pantalla de carga nativa si está disponible
    try:
        import pyi_splash
        pyi_splash.update_text("Iniciando base de datos...")
        init_db()
        pyi_splash.update_text("Cargando interfaz...")
        pyi_splash.close()
    except ImportError:
        init_db()

    import threading
    import webview

    def run_flask():
        # Ejecutar Flask en modo producción (debug=False)
        app.run(host='127.0.0.1', port=5001, debug=False)

    # Lanzar servidor en segundo plano
    t = threading.Thread(target=run_flask)
    t.daemon = True
    t.start()

    # Abrir ventana nativa de escritorio
    import time
    webview.create_window(
        "Espacio Terapéutico",
        f"http://127.0.0.1:5001?t={int(time.time())}",
        width=1280,
        height=850,
        min_size=(1024, 768)
    )
    webview.start()

