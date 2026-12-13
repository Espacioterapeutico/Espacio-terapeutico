# -*- coding: utf-8 -*-
"""
Módulo de Talleres, Conferencias y Trabajo Grupal (routes_talleres.py)
Exclusivo para Plan Profesional Full (usuarios.bloqueo_talleres == 0) o SuperAdmin.
- Campañas con 1 o múltiples fechas/horarios, flyer, cupo máximo y criterios de inclusión/exclusión.
- Bloqueo automático en Agenda (get_talleres_busy_intervals).
- Gestión de inscritos (aprobación, pago, asistencia por fecha).
"""

import os
import json
import sqlite3
import secrets
import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g
from werkzeug.utils import secure_filename

talleres_bp = Blueprint('talleres', __name__)


def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        db_path = os.path.join(base_dir, 'clinica.db')
        db = g._database = sqlite3.connect(db_path, timeout=30.0)
        db.row_factory = sqlite3.Row
    return db


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Por favor inicia sesión.'}), 401
        return f(*args, **kwargs)
    return decorated


def ensure_talleres_schema(cursor, db=None):
    """Crea tablas de Talleres/Conferencias/Grupos y columna bloqueo_talleres (DEFAULT 1) si no existen."""
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        u_cols = [r[1] for r in cursor.fetchall()]
        if u_cols and 'bloqueo_talleres' not in u_cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_talleres INTEGER DEFAULT 1")
    except Exception:
        pass

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS talleres_eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER NOT NULL,
            codigo TEXT UNIQUE NOT NULL,
            tipo TEXT DEFAULT 'Taller',
            titulo TEXT NOT NULL,
            descripcion TEXT DEFAULT '',
            flyer_url TEXT DEFAULT '',
            modalidad TEXT DEFAULT 'Online',
            ubicacion_o_link TEXT DEFAULT '',
            es_pago INTEGER DEFAULT 0,
            costo REAL DEFAULT 0,
            moneda TEXT DEFAULT 'USD',
            instrucciones_pago TEXT DEFAULT '',
            cupo_maximo INTEGER DEFAULT 20,
            lista_espera INTEGER DEFAULT 0,
            modo_admision TEXT DEFAULT 'directa',
            criterio_genero TEXT DEFAULT 'Todos',
            criterio_edad_tipo TEXT DEFAULT 'todas',
            edad_min INTEGER,
            edad_max INTEGER,
            preguntas_json TEXT DEFAULT '[]',
            requiere_confidencialidad INTEGER DEFAULT 0,
            visible_perfil INTEGER DEFAULT 1,
            activo INTEGER DEFAULT 1,
            fecha_creacion TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS talleres_fechas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            taller_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora_inicio TEXT NOT NULL,
            hora_fin TEXT NOT NULL,
            notas TEXT DEFAULT '',
            confirmacion_enviada_wa INTEGER DEFAULT 0,
            recordatorio_enviado_wa INTEGER DEFAULT 0
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS talleres_inscripciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            taller_id INTEGER NOT NULL,
            paciente_id INTEGER,
            nombres TEXT NOT NULL,
            apellidos TEXT NOT NULL,
            cedula TEXT DEFAULT '',
            telefono TEXT DEFAULT '',
            fecha_nacimiento TEXT DEFAULT '',
            edad INTEGER,
            email TEXT DEFAULT '',
            genero TEXT DEFAULT '',
            pronombre TEXT DEFAULT '',
            respuestas_json TEXT DEFAULT '[]',
            estado TEXT DEFAULT 'Confirmado',
            pagado INTEGER DEFAULT 0,
            asistencia_json TEXT DEFAULT '{}',
            token_confirmacion TEXT DEFAULT '',
            fecha_inscripcion TEXT
        )
    """)

    if db is not None:
        try:
            db.commit()
        except Exception:
            pass


def psychologist_has_talleres_access(cursor, psicologo_id):
    """Retorna True solo si el usuario es Admin/SuperAdmin o tiene bloqueo_talleres == 0 (Plan Profesional Full)."""
    if not psicologo_id:
        return False
    try:
        ensure_talleres_schema(cursor)
        cursor.execute("SELECT role, COALESCE(bloqueo_talleres, 1) AS blq FROM usuarios WHERE id = ?", (psicologo_id,))
        row = cursor.fetchone()
        if not row:
            return False
        role = str(row['role'] or '').strip().lower()
        if role in ('admin', 'superadmin'):
            return True
        return int(row['blq']) == 0
    except Exception:
        return False


def get_talleres_busy_intervals(cursor, psicologo_id, target_date_str):
    """
    Retorna lista de tuplas (hora_inicio, hora_fin, titulo) de talleres/conferencias/grupos activos
    del psicólogo en target_date_str (YYYY-MM-DD), para bloquear automáticamente esos horarios en Agenda.
    """
    intervals = []
    try:
        ensure_talleres_schema(cursor)
        cursor.execute("""
            SELECT tf.hora_inicio, tf.hora_fin, te.titulo
            FROM talleres_fechas tf
            JOIN talleres_eventos te ON tf.taller_id = te.id
            WHERE te.psicologo_id = ?
              AND te.activo = 1
              AND tf.fecha = ?
            ORDER BY tf.hora_inicio ASC
        """, (psicologo_id, target_date_str))
        for r in cursor.fetchall():
            h_in = (r['hora_inicio'] or '').strip()
            h_fi = (r['hora_fin'] or '').strip()
            if h_in and h_fi:
                intervals.append((h_in, h_fi, r['titulo'] or 'Actividad Grupal'))
    except Exception:
        pass
    return intervals


def _serialize_taller(cursor, row):
    d = dict(row)
    tid = d['id']
    cursor.execute("""
        SELECT id, fecha, hora_inicio, hora_fin, notas, confirmacion_enviada_wa, recordatorio_enviado_wa
        FROM talleres_fechas
        WHERE taller_id = ?
        ORDER BY fecha ASC, hora_inicio ASC
    """, (tid,))
    fechas = [dict(f) for f in cursor.fetchall()]
    d['fechas'] = fechas

    cursor.execute("""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN estado IN ('Confirmado', 'Aprobado') THEN 1 ELSE 0 END) AS confirmados,
               SUM(CASE WHEN estado = 'Pendiente' THEN 1 ELSE 0 END) AS pendientes,
               SUM(CASE WHEN estado = 'Lista de espera' THEN 1 ELSE 0 END) AS espera
        FROM talleres_inscripciones
        WHERE taller_id = ? AND estado != 'Cancelado'
    """, (tid,))
    cnt_row = cursor.fetchone()
    d['inscritos_total'] = int(cnt_row['total'] or 0) if cnt_row else 0
    d['inscritos_confirmados'] = int(cnt_row['confirmados'] or 0) if cnt_row else 0
    d['inscritos_pendientes'] = int(cnt_row['pendientes'] or 0) if cnt_row else 0
    d['inscritos_espera'] = int(cnt_row['espera'] or 0) if cnt_row else 0

    try:
        d['preguntas'] = json.loads(d.get('preguntas_json') or '[]')
        if not isinstance(d['preguntas'], list):
            d['preguntas'] = []
    except Exception:
        d['preguntas'] = []

    today_str = datetime.datetime.now().strftime('%Y-%m-%d')
    last_date = fechas[-1]['fecha'] if fechas else ''
    if not d.get('activo'):
        d['estado_actividad'] = 'Pausado'
    elif last_date and last_date < today_str:
        d['estado_actividad'] = 'Finalizado'
    else:
        d['estado_actividad'] = 'Activo'
    return d


@talleres_bp.route('/api/talleres', methods=['GET', 'POST'])
@login_required
def manage_talleres():
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    if not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify({'error': 'Módulo exclusivo del Plan Profesional Full.'}), 403

    if request.method == 'GET':
        cursor.execute("""
            SELECT * FROM talleres_eventos
            WHERE psicologo_id = ?
            ORDER BY id DESC
        """, (psic_id,))
        rows = cursor.fetchall()
        return jsonify([_serialize_taller(cursor, r) for r in rows])

    data = request.json or {}
    titulo = str(data.get('titulo') or '').strip()
    tipo = str(data.get('tipo') or 'Taller').strip() or 'Taller'
    fechas = data.get('fechas') if isinstance(data.get('fechas'), list) else []

    if not titulo:
        return jsonify({'error': 'El título de la actividad es obligatorio.'}), 400
    valid_fechas = []
    for f in fechas:
        if not isinstance(f, dict):
            continue
        fd = str(f.get('fecha') or '').strip()
        hi = str(f.get('hora_inicio') or '').strip()
        hf = str(f.get('hora_fin') or '').strip()
        if fd and hi and hf and hi < hf:
            valid_fechas.append({'fecha': fd, 'hora_inicio': hi, 'hora_fin': hf, 'notas': str(f.get('notas') or '').strip()})
    if not valid_fechas:
        return jsonify({'error': 'Debes agregar al menos una fecha con hora de inicio y fin válidas.'}), 400

    codigo = secrets.token_urlsafe(6).replace('_', '').replace('-', '')[:8].lower()
    preguntas = data.get('preguntas') if isinstance(data.get('preguntas'), list) else []
    preguntas_clean = [str(q).strip() for q in preguntas if str(q).strip()]

    def _opt_int(v, default=None):
        if v in (None, ''):
            return default
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def _opt_float(v, default=0.0):
        if v in (None, ''):
            return default
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    cursor.execute("""
        INSERT INTO talleres_eventos (
            psicologo_id, codigo, tipo, titulo, descripcion, flyer_url,
            modalidad, ubicacion_o_link, es_pago, costo, moneda, instrucciones_pago,
            cupo_maximo, lista_espera, modo_admision,
            criterio_genero, criterio_edad_tipo, edad_min, edad_max,
            preguntas_json, requiere_confidencialidad, visible_perfil, activo, fecha_creacion
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        psic_id,
        codigo,
        tipo,
        titulo,
        str(data.get('descripcion') or '').strip(),
        str(data.get('flyer_url') or '').strip(),
        str(data.get('modalidad') or 'Online').strip(),
        str(data.get('ubicacion_o_link') or '').strip(),
        1 if data.get('es_pago') else 0,
        _opt_float(data.get('costo'), 0.0),
        str(data.get('moneda') or 'USD').strip() or 'USD',
        str(data.get('instrucciones_pago') or '').strip(),
        max(1, _opt_int(data.get('cupo_maximo'), 20)),
        1 if data.get('lista_espera') else 0,
        str(data.get('modo_admision') or 'directa').strip(),
        str(data.get('criterio_genero') or 'Todos').strip(),
        str(data.get('criterio_edad_tipo') or 'todas').strip(),
        _opt_int(data.get('edad_min'), None),
        _opt_int(data.get('edad_max'), None),
        json.dumps(preguntas_clean, ensure_ascii=False),
        1 if data.get('requiere_confidencialidad') else 0,
        1 if data.get('visible_perfil', True) else 0,
        1 if data.get('activo', True) else 0,
        datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ))
    taller_id = cursor.lastrowid
    for vf in valid_fechas:
        cursor.execute("""
            INSERT INTO talleres_fechas (taller_id, fecha, hora_inicio, hora_fin, notas)
            VALUES (?, ?, ?, ?, ?)
        """, (taller_id, vf['fecha'], vf['hora_inicio'], vf['hora_fin'], vf['notas']))
    db.commit()
    return jsonify({'success': 'Actividad creada y horarios bloqueados en tu agenda.', 'id': taller_id, 'codigo': codigo})


@talleres_bp.route('/api/talleres/<int:taller_id>', methods=['GET', 'PUT', 'DELETE'])
@login_required
def manage_taller_item(taller_id):
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    if not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify({'error': 'Módulo exclusivo del Plan Profesional Full.'}), 403

    cursor.execute("SELECT * FROM talleres_eventos WHERE id = ? AND psicologo_id = ?", (taller_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Actividad no encontrada.'}), 404

    if request.method == 'GET':
        return jsonify(_serialize_taller(cursor, row))

    if request.method == 'DELETE':
        cursor.execute("DELETE FROM talleres_fechas WHERE taller_id = ?", (taller_id,))
        cursor.execute("DELETE FROM talleres_inscripciones WHERE taller_id = ?", (taller_id,))
        cursor.execute("DELETE FROM talleres_eventos WHERE id = ? AND psicologo_id = ?", (taller_id, psic_id))
        db.commit()
        return jsonify({'success': 'Actividad eliminada correctamente.'})

    data = request.json or {}
    # Permite toggle rápido de activo/visible_perfil sin enviar todo el formulario
    if set(data.keys()).issubset({'activo', 'visible_perfil'}):
        if 'activo' in data:
            cursor.execute("UPDATE talleres_eventos SET activo = ? WHERE id = ? AND psicologo_id = ?", (1 if data['activo'] else 0, taller_id, psic_id))
        if 'visible_perfil' in data:
            cursor.execute("UPDATE talleres_eventos SET visible_perfil = ? WHERE id = ? AND psicologo_id = ?", (1 if data['visible_perfil'] else 0, taller_id, psic_id))
        db.commit()
        return jsonify({'success': 'Estado de la actividad actualizado.'})

    titulo = str(data.get('titulo') or row['titulo']).strip()
    tipo = str(data.get('tipo') or row['tipo'] or 'Taller').strip()
    fechas = data.get('fechas')
    valid_fechas = None
    if isinstance(fechas, list):
        valid_fechas = []
        for f in fechas:
            if not isinstance(f, dict):
                continue
            fd = str(f.get('fecha') or '').strip()
            hi = str(f.get('hora_inicio') or '').strip()
            hf = str(f.get('hora_fin') or '').strip()
            if fd and hi and hf and hi < hf:
                valid_fechas.append({'fecha': fd, 'hora_inicio': hi, 'hora_fin': hf, 'notas': str(f.get('notas') or '').strip()})
        if not valid_fechas:
            return jsonify({'error': 'Debes mantener al menos una fecha con horario válido.'}), 400

    preguntas = data.get('preguntas')
    preguntas_json = row['preguntas_json'] or '[]'
    if isinstance(preguntas, list):
        preguntas_json = json.dumps([str(q).strip() for q in preguntas if str(q).strip()], ensure_ascii=False)

    def _opt_int(v, default=None):
        if v in (None, ''):
            return default
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def _opt_float(v, default=0.0):
        if v in (None, ''):
            return default
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    cursor.execute("""
        UPDATE talleres_eventos SET
            tipo = ?, titulo = ?, descripcion = ?, flyer_url = ?,
            modalidad = ?, ubicacion_o_link = ?, es_pago = ?, costo = ?, moneda = ?, instrucciones_pago = ?,
            cupo_maximo = ?, lista_espera = ?, modo_admision = ?,
            criterio_genero = ?, criterio_edad_tipo = ?, edad_min = ?, edad_max = ?,
            preguntas_json = ?, requiere_confidencialidad = ?, visible_perfil = ?, activo = ?
        WHERE id = ? AND psicologo_id = ?
    """, (
        tipo,
        titulo,
        str(data.get('descripcion') if data.get('descripcion') is not None else row['descripcion']).strip(),
        str(data.get('flyer_url') if data.get('flyer_url') is not None else row['flyer_url']).strip(),
        str(data.get('modalidad') or row['modalidad'] or 'Online').strip(),
        str(data.get('ubicacion_o_link') if data.get('ubicacion_o_link') is not None else row['ubicacion_o_link']).strip(),
        1 if data.get('es_pago', bool(row['es_pago'])) else 0,
        _opt_float(data.get('costo'), row['costo'] or 0.0),
        str(data.get('moneda') or row['moneda'] or 'USD').strip(),
        str(data.get('instrucciones_pago') if data.get('instrucciones_pago') is not None else row['instrucciones_pago']).strip(),
        max(1, _opt_int(data.get('cupo_maximo'), row['cupo_maximo'] or 20)),
        1 if data.get('lista_espera', bool(row['lista_espera'])) else 0,
        str(data.get('modo_admision') or row['modo_admision'] or 'directa').strip(),
        str(data.get('criterio_genero') or row['criterio_genero'] or 'Todos').strip(),
        str(data.get('criterio_edad_tipo') or row['criterio_edad_tipo'] or 'todas').strip(),
        _opt_int(data.get('edad_min'), None) if 'edad_min' in data else row['edad_min'],
        _opt_int(data.get('edad_max'), None) if 'edad_max' in data else row['edad_max'],
        preguntas_json,
        1 if data.get('requiere_confidencialidad', bool(row['requiere_confidencialidad'])) else 0,
        1 if data.get('visible_perfil', bool(row['visible_perfil'])) else 0,
        1 if data.get('activo', bool(row['activo'])) else 0,
        taller_id,
        psic_id
    ))

    if valid_fechas is not None:
        cursor.execute("DELETE FROM talleres_fechas WHERE taller_id = ?", (taller_id,))
        for vf in valid_fechas:
            cursor.execute("""
                INSERT INTO talleres_fechas (taller_id, fecha, hora_inicio, hora_fin, notas)
                VALUES (?, ?, ?, ?, ?)
            """, (taller_id, vf['fecha'], vf['hora_inicio'], vf['hora_fin'], vf['notas']))

    db.commit()
    return jsonify({'success': 'Actividad actualizada correctamente.'})


@talleres_bp.route('/api/talleres/upload-flyer', methods=['POST'])
@login_required
def upload_taller_flyer():
    db = get_db()
    cursor = db.cursor()
    psic_id = session.get('user_id', 1)
    if not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify({'error': 'Módulo exclusivo del Plan Profesional Full.'}), 403

    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo.'}), 400
    f = request.files['file']
    if not f or not f.filename:
        return jsonify({'error': 'Archivo inválido.'}), 400

    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        return jsonify({'error': 'Solo se permiten imágenes JPG, PNG, WEBP o GIF.'}), 400

    base_dir = os.path.dirname(os.path.abspath(__file__))
    up_dir = os.path.join(base_dir, 'static', 'uploads', 'talleres')
    os.makedirs(up_dir, exist_ok=True)
    fname = secure_filename(f"flyer_{psic_id}_{secrets.token_hex(6)}{ext}")
    f.save(os.path.join(up_dir, fname))
    return jsonify({'url': f"/static/uploads/talleres/{fname}"})


@talleres_bp.route('/api/talleres/<int:taller_id>/inscripciones', methods=['GET'])
@login_required
def get_taller_inscripciones(taller_id):
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    if not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify({'error': 'Módulo exclusivo del Plan Profesional Full.'}), 403

    cursor.execute("SELECT * FROM talleres_eventos WHERE id = ? AND psicologo_id = ?", (taller_id, psic_id))
    ev = cursor.fetchone()
    if not ev:
        return jsonify({'error': 'Actividad no encontrada.'}), 404

    cursor.execute("SELECT id, fecha, hora_inicio, hora_fin FROM talleres_fechas WHERE taller_id = ? ORDER BY fecha ASC, hora_inicio ASC", (taller_id,))
    fechas = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
        SELECT * FROM talleres_inscripciones
        WHERE taller_id = ?
        ORDER BY id DESC
    """, (taller_id,))
    inscs = []
    for r in cursor.fetchall():
        d = dict(r)
        try:
            d['respuestas'] = json.loads(d.get('respuestas_json') or '[]')
        except Exception:
            d['respuestas'] = []
        try:
            d['asistencia'] = json.loads(d.get('asistencia_json') or '{}')
        except Exception:
            d['asistencia'] = {}
        inscs.append(d)

    return jsonify({
        'evento': {'id': ev['id'], 'titulo': ev['titulo'], 'tipo': ev['tipo'], 'es_pago': bool(ev['es_pago']), 'cupo_maximo': ev['cupo_maximo']},
        'fechas': fechas,
        'inscripciones': inscs
    })


@talleres_bp.route('/api/talleres/inscripciones/<int:insc_id>', methods=['PUT', 'DELETE'])
@login_required
def update_taller_inscripcion(insc_id):
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("""
        SELECT ti.*, te.psicologo_id
        FROM talleres_inscripciones ti
        JOIN talleres_eventos te ON ti.taller_id = te.id
        WHERE ti.id = ? AND te.psicologo_id = ?
    """, (insc_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Inscripción no encontrada.'}), 404

    if request.method == 'DELETE':
        cursor.execute("DELETE FROM talleres_inscripciones WHERE id = ?", (insc_id,))
        db.commit()
        return jsonify({'success': 'Inscripción eliminada.'})

    data = request.json or {}
    estado = str(data.get('estado') or row['estado']).strip()
    pagado = 1 if data.get('pagado', bool(row['pagado'])) else 0
    asistencia_json = row['asistencia_json'] or '{}'
    if isinstance(data.get('asistencia'), dict):
        asistencia_json = json.dumps(data['asistencia'], ensure_ascii=False)

    cursor.execute("""
        UPDATE talleres_inscripciones
        SET estado = ?, pagado = ?, asistencia_json = ?
        WHERE id = ?
    """, (estado, pagado, asistencia_json, insc_id))
    db.commit()
    return jsonify({'success': 'Inscripción actualizada.'})
