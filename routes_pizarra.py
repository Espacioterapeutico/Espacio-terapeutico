# -*- coding: utf-8 -*-
"""
Módulo de Pizarra Terapéutica (routes_pizarra.py)
Encapsula el registro de pensamientos/estado de ánimo del consultante, la sincronización en Firebase,
notificaciones Push/WebPush y las respuestas y consulta del psicólogo.
"""

import os
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g

pizarra_bp = Blueprint('pizarra', __name__)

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
            return jsonify({'error': 'Sesión de paciente no válida o no iniciada.'}), 401
        return f(*args, **kwargs)
    return decorated_function

def get_psicologo_id_filter():
    role = session.get('role')
    user_id = session.get('user_id')
    username = session.get('username', '')
    
    if (role in ['admin', 'superadmin']) and (username.lower() != 'pamoraro' and user_id != 1):
        return -1
        
    return user_id if user_id else 1

def _ensure_pizarra_columns(cursor):
    try:
        cursor.execute("PRAGMA table_info(pizarra_terapeutica)")
        cols = [r[1] for r in cursor.fetchall()]
        if cols:
            if 'archivo_adjunto' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN archivo_adjunto TEXT")
            if 'estado_animo' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN estado_animo TEXT")
            if 'comentario_animo' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN comentario_animo TEXT")
            if 'emoji_animo' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN emoji_animo TEXT")
            if 'respuesta_psicologo' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN respuesta_psicologo TEXT")
            if 'fecha_respuesta' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN fecha_respuesta TEXT")
            if 'leida_paciente' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN leida_paciente INTEGER DEFAULT 1")
            if 'origen' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN origen TEXT DEFAULT 'paciente'")
            if 'archivo_nombre' not in cols:
                cursor.execute("ALTER TABLE pizarra_terapeutica ADD COLUMN archivo_nombre TEXT")
    except Exception as _e:
        print("Error al asegurar columnas de pizarra:", _e)

@pizarra_bp.route('/api/patient/pizarra/marcar-leidas', methods=['POST'])
@patient_login_required
def patient_pizarra_marcar_leidas():
    patient_id = session['patient_id']
    db = get_db()
    cursor = db.cursor()
    _ensure_pizarra_columns(cursor)
    try:
        cursor.execute("""
            UPDATE pizarra_terapeutica
            SET leida_paciente = 1
            WHERE paciente_id = ? AND leida_paciente = 0 AND (respuesta_psicologo IS NOT NULL OR origen = 'psicologo')
        """, (patient_id,))
        db.commit()
        return jsonify({'success': 'Respuestas marcadas como leídas.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@pizarra_bp.route('/api/patient/pizarra', methods=['GET', 'POST'])
@patient_login_required
def patient_pizarra():
    patient_id = session['patient_id']
    db = get_db()
    cursor = db.cursor()
    _ensure_pizarra_columns(cursor)
    
    if request.method == 'POST':
        data = request.json or {}
        contenido = data.get('contenido', '').strip()
        archivo_adjunto = data.get('archivo_adjunto', None)
        estado_animo = data.get('estado_animo', '').strip()
        comentario_animo = data.get('comentario_animo', '').strip()
        emoji_animo = data.get('emoji_animo', '').strip()
        
        if estado_animo and not contenido:
            contenido = f"Estado de ánimo: {emoji_animo} {estado_animo}"
            if comentario_animo:
                contenido += f" — \"{comentario_animo}\""
        
        if not contenido and not archivo_adjunto:
            return jsonify({'error': 'El contenido o archivo adjunto es requerido.'}), 400
            
        fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        try:
            cursor.execute("""
                INSERT INTO pizarra_terapeutica (paciente_id, fecha, contenido, archivo_adjunto, estado_animo, comentario_animo, emoji_animo, leida_paciente)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """, (patient_id, fecha_actual, contenido, archivo_adjunto, estado_animo, comentario_animo, emoji_animo))
            
            cursor.execute("SELECT nombres, apellidos, psicologo_id FROM pacientes WHERE id = ?", (patient_id,))
            pac = cursor.fetchone()
            pac_nombre = f"{pac['nombres']} {pac['apellidos']}".strip() if pac else "Consultante"
            psicologo_id = (pac['psicologo_id'] if pac and pac['psicologo_id'] else 1)
            
            titulo_notif = "Registro de Estado de Ánimo" if estado_animo else "Actualización de Pizarra"
            mensaje_notif = f"{pac_nombre} registró su estado de ánimo: {emoji_animo} {estado_animo}." if estado_animo else f"{pac_nombre} escribió una reflexión en su pizarra terapéutica."

            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, ?, ?, ?, ?, 0, ?)
            """, (psicologo_id, 'pizarra', titulo_notif, mensaje_notif, fecha_actual, 'pizarra-visual'))
            
            db.commit()

            # Enviar notificación WebPush al psicólogo
            try:
                from app import send_webpush_notification
                send_webpush_notification(
                    user_id=psicologo_id,
                    title=titulo_notif,
                    body=mensaje_notif,
                    url="/?view=pizarra-visual"
                )
            except Exception as wp_ex:
                print("Error al enviar WebPush de actualización de pizarra:", wp_ex)
            
            try:
                import requests
                from app import FIREBASE_DB_URL
                firebase_payload = {
                    'fecha': fecha_actual,
                    'contenido': contenido,
                    'archivo_adjunto': archivo_adjunto,
                    'estado_animo': estado_animo,
                    'comentario_animo': comentario_animo,
                    'emoji_animo': emoji_animo
                }
                requests.post(f"{FIREBASE_DB_URL}/pizarra_terapeutica/{patient_id}.json", json=firebase_payload, timeout=2.0)
            except Exception as fb_ex:
                print("Error al sincronizar pizarra con Firebase:", fb_ex)
            
            return jsonify({'success': 'Actualización agregada a tu pizarra con éxito.', 'fecha': fecha_actual})
        except Exception as e:
            return jsonify({'error': f'Error al guardar en pizarra: {str(e)}'}), 500
            
    elif request.method == 'GET':
        try:
            cursor.execute("""
                SELECT id, fecha, contenido, archivo_adjunto, archivo_nombre, origen, estado_animo, comentario_animo, emoji_animo, respuesta_psicologo, fecha_respuesta, leida_paciente FROM pizarra_terapeutica
                WHERE paciente_id = ?
                ORDER BY fecha DESC
            """, (patient_id,))
            rows = cursor.fetchall()
            updates = []
            unread_count = 0
            for r in rows:
                r_keys = r.keys() if hasattr(r, 'keys') else []
                origen_val = (r['origen'] if 'origen' in r_keys and r['origen'] else 'paciente')
                has_therapist_msg = (('respuesta_psicologo' in r_keys and r['respuesta_psicologo']) or origen_val == 'psicologo')
                is_unread = (has_therapist_msg and ('leida_paciente' in r_keys and r['leida_paciente'] == 0))
                if is_unread:
                    unread_count += 1
                updates.append({
                    'id': r['id'],
                    'fecha': r['fecha'],
                    'contenido': r['contenido'],
                    'archivo_adjunto': r['archivo_adjunto'] if 'archivo_adjunto' in r_keys else None,
                    'archivo_nombre': r['archivo_nombre'] if 'archivo_nombre' in r_keys else None,
                    'origen': origen_val,
                    'estado_animo': r['estado_animo'] if 'estado_animo' in r_keys else None,
                    'comentario_animo': r['comentario_animo'] if 'comentario_animo' in r_keys else None,
                    'emoji_animo': r['emoji_animo'] if 'emoji_animo' in r_keys else None,
                    'respuesta_psicologo': r['respuesta_psicologo'] if 'respuesta_psicologo' in r_keys else None,
                    'fecha_respuesta': r['fecha_respuesta'] if 'fecha_respuesta' in r_keys else None,
                    'leida_paciente': r['leida_paciente'] if 'leida_paciente' in r_keys else 1
                })
            return jsonify({'updates': updates, 'unread_replies': unread_count})
        except Exception as e:
            return jsonify({'error': f'Error al obtener pizarra: {str(e)}'}), 500

@pizarra_bp.route('/api/admin/pizarra', methods=['GET', 'POST'])
@login_required
def admin_pizarra():
    db = get_db()
    cursor = db.cursor()
    _ensure_pizarra_columns(cursor)
    psic_id = get_psicologo_id_filter()

    if request.method == 'POST':
        data = request.json or {}
        patient_id = data.get('patient_id')
        contenido = (data.get('contenido') or '').strip()
        archivo_adjunto = data.get('archivo_adjunto') or None
        archivo_nombre = (data.get('archivo_nombre') or '').strip() or None

        if not patient_id:
            return jsonify({'error': 'Debes seleccionar un paciente.'}), 400
        if not contenido and not archivo_adjunto:
            return jsonify({'error': 'Escribe un mensaje o adjunta un archivo/libro.'}), 400

        try:
            if psic_id is not None and psic_id != -1:
                cursor.execute("SELECT id, nombres, apellidos FROM pacientes WHERE id = ? AND psicologo_id = ?", (patient_id, psic_id))
            else:
                cursor.execute("SELECT id, nombres, apellidos FROM pacientes WHERE id = ?", (patient_id,))
            pac = cursor.fetchone()
            if not pac:
                return jsonify({'error': 'Paciente no encontrado.'}), 404

            fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("""
                INSERT INTO pizarra_terapeutica (paciente_id, fecha, contenido, archivo_adjunto, archivo_nombre, origen, leida_paciente)
                VALUES (?, ?, ?, ?, ?, 'psicologo', 0)
            """, (patient_id, fecha_actual, contenido, archivo_adjunto, archivo_nombre))
            db.commit()

            try:
                from app import notify_patient
                if archivo_adjunto:
                    titulo_n = "📚 Nuevo material en tu Pizarra Terapéutica"
                    msg_n = f'Tu psicólogo/a te compartió "{archivo_nombre or "un archivo"}"' + (f': {contenido[:70]}' if contenido else '.')
                else:
                    titulo_n = "💬 Nuevo mensaje en tu Pizarra Terapéutica"
                    snippet = (contenido[:80] + '...') if len(contenido) > 80 else contenido
                    msg_n = f'Tu psicólogo/a dejó un mensaje: "{snippet}"'
                notify_patient(
                    patient_id=patient_id,
                    titulo=titulo_n,
                    mensaje=msg_n,
                    link="/#patient-home",
                    icon="📚" if archivo_adjunto else "💬",
                    tipo="pizarra"
                )
            except Exception as _epiz:
                print("Error notificando mensaje de terapeuta en pizarra:", _epiz)

            return jsonify({'success': 'Publicado en la pizarra del paciente.', 'fecha': fecha_actual})
        except Exception as e:
            return jsonify({'error': f'Error al publicar en pizarra: {str(e)}'}), 500

    patient_id = request.args.get('patient_id')
    try:
        if patient_id:
            if psic_id is not None and psic_id != -1:
                cursor.execute("""
                    SELECT p.id, p.paciente_id, p.fecha, p.contenido, p.archivo_adjunto, p.archivo_nombre, p.origen, p.estado_animo, p.comentario_animo, p.emoji_animo, p.respuesta_psicologo, p.fecha_respuesta, pac.nombres, pac.apellidos
                    FROM pizarra_terapeutica p
                    JOIN pacientes pac ON p.paciente_id = pac.id
                    WHERE p.paciente_id = ? AND pac.psicologo_id = ?
                    ORDER BY p.fecha DESC
                """, (patient_id, psic_id))
            else:
                cursor.execute("""
                    SELECT p.id, p.paciente_id, p.fecha, p.contenido, p.archivo_adjunto, p.archivo_nombre, p.origen, p.estado_animo, p.comentario_animo, p.emoji_animo, p.respuesta_psicologo, p.fecha_respuesta, pac.nombres, pac.apellidos
                    FROM pizarra_terapeutica p
                    JOIN pacientes pac ON p.paciente_id = pac.id
                    WHERE p.paciente_id = ?
                    ORDER BY p.fecha DESC
                """, (patient_id,))
        else:
            if psic_id is not None and psic_id != -1:
                cursor.execute("""
                    SELECT p.id, p.paciente_id, p.fecha, p.contenido, p.archivo_adjunto, p.archivo_nombre, p.origen, p.estado_animo, p.comentario_animo, p.emoji_animo, p.respuesta_psicologo, p.fecha_respuesta, pac.nombres, pac.apellidos
                    FROM pizarra_terapeutica p
                    JOIN pacientes pac ON p.paciente_id = pac.id
                    WHERE pac.psicologo_id = ?
                    ORDER BY p.fecha DESC
                """, (psic_id,))
            else:
                cursor.execute("""
                    SELECT p.id, p.paciente_id, p.fecha, p.contenido, p.archivo_adjunto, p.archivo_nombre, p.origen, p.estado_animo, p.comentario_animo, p.emoji_animo, p.respuesta_psicologo, p.fecha_respuesta, pac.nombres, pac.apellidos
                    FROM pizarra_terapeutica p
                    JOIN pacientes pac ON p.paciente_id = pac.id
                    ORDER BY p.fecha DESC
                """)
            
        rows = cursor.fetchall()
        updates = []
        for r in rows:
            r_keys = r.keys() if hasattr(r, 'keys') else []
            updates.append({
                'id': r['id'],
                'paciente_id': r['paciente_id'],
                'fecha': r['fecha'],
                'contenido': r['contenido'],
                'archivo_adjunto': r['archivo_adjunto'] if 'archivo_adjunto' in r_keys else None,
                'archivo_nombre': r['archivo_nombre'] if 'archivo_nombre' in r_keys else None,
                'origen': (r['origen'] if 'origen' in r_keys and r['origen'] else 'paciente'),
                'estado_animo': r['estado_animo'] if 'estado_animo' in r_keys else None,
                'comentario_animo': r['comentario_animo'] if 'comentario_animo' in r_keys else None,
                'emoji_animo': r['emoji_animo'] if 'emoji_animo' in r_keys else None,
                'respuesta_psicologo': r['respuesta_psicologo'] if 'respuesta_psicologo' in r_keys else None,
                'fecha_respuesta': r['fecha_respuesta'] if 'fecha_respuesta' in r_keys else None,
                'paciente_nombre': f"{r['nombres']} {r['apellidos']}"
            })
        
        return jsonify({'updates': updates})
    except Exception as e:
        return jsonify({'error': f'Error al obtener pizarra para el administrador: {str(e)}'}), 500

@pizarra_bp.route('/api/admin/pizarra/reply', methods=['POST'])
@login_required
def admin_pizarra_reply():
    data = request.json or {}
    update_id = data.get('update_id')
    respuesta = data.get('respuesta', '').strip()
    
    if not update_id or not respuesta:
        return jsonify({'error': 'Faltan parámetros requeridos (update_id, respuesta).'}), 400
        
    db = get_db()
    cursor = db.cursor()
    _ensure_pizarra_columns(cursor)
    
    fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    try:
        cursor.execute("""
            UPDATE pizarra_terapeutica
            SET respuesta_psicologo = ?, fecha_respuesta = ?, leida_paciente = 0
            WHERE id = ?
        """, (respuesta, fecha_actual, update_id))
        
        cursor.execute("SELECT paciente_id FROM pizarra_terapeutica WHERE id = ?", (update_id,))
        row = cursor.fetchone()
        if row and row['paciente_id']:
            patient_id = row['paciente_id']
            try:
                from app import notify_patient
                snippet = (respuesta[:80] + '...') if len(respuesta) > 80 else respuesta
                notify_patient(
                    patient_id=patient_id,
                    titulo="💬 Respuesta en tu Pizarra Terapéutica",
                    mensaje=f'Tu psicólogo/a ha respondido a tu apunte: "{snippet}"',
                    link="/#patient-home",
                    icon="💬",
                    tipo="pizarra"
                )
            except Exception as _epiz:
                print("Error notificando respuesta de pizarra al paciente:", _epiz)
            
        db.commit()
        return jsonify({'success': 'Respuesta registrada con éxito.', 'fecha_respuesta': fecha_actual, 'respuesta_psicologo': respuesta})
    except Exception as e:
        return jsonify({'error': f'Error al guardar respuesta: {str(e)}'}), 500
