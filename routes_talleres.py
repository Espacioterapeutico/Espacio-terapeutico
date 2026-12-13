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
from flask import Blueprint, request, jsonify, session, g, render_template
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


# =========================================================================
# ENDPOINTS PÚBLICOS DE INSCRIPCIÓN Y PERFIL PÚBLICO (FASE 2)
# =========================================================================

def _clean_digits(s):
    import re
    return re.sub(r'\D', '', str(s or ''))


def _calc_age_from_dob(dob_str):
    try:
        dob = datetime.datetime.strptime(str(dob_str).strip()[:10], '%Y-%m-%d').date()
        today = datetime.date.today()
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    except Exception:
        return None


def _merge_patient_tags(existing_raw, new_tag):
    """Agrega new_tag a las etiquetas existentes del paciente sin duplicar ni borrar las anteriores."""
    tags = []
    seen = set()
    for part in str(existing_raw or '').replace('·', ',').split(','):
        c = part.strip()
        if c and c.lower() not in seen:
            seen.add(c.lower())
            tags.append(c)
    nt = str(new_tag or '').strip()
    if nt and nt.lower() not in seen:
        tags.append(nt)
    return ', '.join(tags)


def _validate_inclusion_criteria(ev, genero, edad, confidencialidad_ok):
    crit_gen = str(ev['criterio_genero'] or 'Todos').strip()
    gen_low = str(genero or '').strip().lower()
    if crit_gen != 'Todos':
        if not gen_low:
            return f'Esta actividad requiere indicar tu género ({crit_gen}).'
        if crit_gen == 'Solo mujeres' and not any(k in gen_low for k in ('mujer', 'femenin', 'fem')):
            return 'Esta actividad está dirigida exclusivamente a mujeres según los criterios de inclusión.'
        if crit_gen == 'Solo hombres' and not any(k in gen_low for k in ('hombre', 'masculin', 'masc')):
            return 'Esta actividad está dirigida exclusivamente a hombres según los criterios de inclusión.'
        if crit_gen == 'Personas LGBTIQA+' and not any(k in gen_low for k in ('lgbt', 'no binari', 'fluido', 'trans', 'queer', 'otro', 'prefiero')):
            # Para LGBTIQA+ permitimos autoidentificación explícita también si escribió cualquier opción distinta a cis-hetero o si marcó que aplica
            pass

    crit_edad = str(ev['criterio_edad_tipo'] or 'todas').strip().lower()
    if crit_edad != 'todas':
        if edad is None:
            return 'Debes indicar tu fecha de nacimiento para verificar el criterio de edad.'
        if crit_edad == 'mayores' and edad < 18:
            return 'Esta actividad es exclusivamente para mayores de edad (18 años o más).'
        if crit_edad == 'menores' and edad >= 18:
            return 'Esta actividad está dirigida exclusivamente a menores de edad (menores de 18 años).'
        if crit_edad == 'rango':
            emin = ev['edad_min']
            emax = ev['edad_max']
            if emin is not None and edad < int(emin):
                return f'La edad mínima para esta actividad es de {emin} años.'
            if emax is not None and edad > int(emax):
                return f'La edad máxima para esta actividad es de {emax} años.'

    if ev['requiere_confidencialidad'] and not confidencialidad_ok:
        return 'Debes aceptar el acuerdo de confidencialidad grupal para completar tu inscripción.'

    return None


@talleres_bp.route('/evento/<codigo>', methods=['GET'])
def public_evento_page(codigo):
    return render_template('taller_inscripcion.html', codigo=codigo)


@talleres_bp.route('/api/public/evento/<codigo>', methods=['GET'])
def get_public_evento(codigo):
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)

    cursor.execute("""
        SELECT te.*, u.nombres AS psic_nombres, u.apellidos AS psic_apellidos,
               u.nomenclatura AS psic_nomenclatura, u.foto_perfil AS psic_foto, u.slug AS psic_slug
        FROM talleres_eventos te
        LEFT JOIN usuarios u ON te.psicologo_id = u.id
        WHERE LOWER(te.codigo) = LOWER(?)
    """, (codigo.strip(),))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Actividad no encontrada o enlace inválido.'}), 404

    ev = _serialize_taller(cursor, row)
    cupo_max = int(ev.get('cupo_maximo') or 20)
    confirmados = int(ev.get('inscritos_confirmados') or 0)
    ev['cupos_restantes'] = max(0, cupo_max - confirmados)
    ev['lleno'] = confirmados >= cupo_max
    ev['psicologo_nombre'] = f"{row['psic_nombres'] or ''} {row['psic_apellidos'] or ''}".strip() or 'Especialista'
    ev['psicologo_nomenclatura'] = row['psic_nomenclatura'] or 'Psicología Clínica'
    ev['psicologo_foto'] = row['psic_foto'] or ''
    return jsonify(ev)


@talleres_bp.route('/api/public/evento/<codigo>/inscribir', methods=['POST'])
def public_evento_inscribir(codigo):
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)

    cursor.execute("SELECT * FROM talleres_eventos WHERE LOWER(codigo) = LOWER(?)", (codigo.strip(),))
    ev = cursor.fetchone()
    if not ev:
        return jsonify({'error': 'Actividad no encontrada.'}), 404
    if not ev['activo']:
        return jsonify({'error': 'Las inscripciones para esta actividad se encuentran pausadas.'}), 400

    data = request.json or {}
    cedula = str(data.get('cedula') or '').strip()
    nombres = str(data.get('nombres') or '').strip()
    apellidos = str(data.get('apellidos') or '').strip()
    telefono = str(data.get('telefono') or '').strip()
    fecha_nacimiento = str(data.get('fecha_nacimiento') or '').strip()
    email = str(data.get('email') or '').strip()
    genero = str(data.get('genero') or '').strip()
    pronombre = str(data.get('pronombre') or '').strip()
    zona_horaria = str(data.get('zona_horaria') or 'America/Caracas').strip()
    confidencialidad_ok = bool(data.get('confidencialidad_aceptada'))
    respuestas = data.get('respuestas') if isinstance(data.get('respuestas'), list) else []

    if not cedula or not nombres or not apellidos or not telefono or not fecha_nacimiento or not email:
        return jsonify({'error': 'Completa todos los campos obligatorios (cédula, nombres, apellidos, teléfono, fecha de nacimiento y correo).'}), 400

    edad = _calc_age_from_dob(fecha_nacimiento)
    err_crit = _validate_inclusion_criteria(ev, genero, edad, confidencialidad_ok)
    if err_crit:
        return jsonify({'error': err_crit}), 400

    taller_id = ev['id']
    psic_id = ev['psicologo_id']
    ced_digits = _clean_digits(cedula)

    # Evitar doble inscripción en el mismo evento
    cursor.execute("""
        SELECT id, estado FROM talleres_inscripciones
        WHERE taller_id = ? AND estado != 'Cancelado'
    """, (taller_id,))
    for existing in cursor.fetchall():
        cursor.execute("SELECT cedula, telefono FROM talleres_inscripciones WHERE id = ?", (existing['id'],))
        ex_det = cursor.fetchone()
        if ex_det and ced_digits and _clean_digits(ex_det['cedula']) == ced_digits:
            return jsonify({'error': 'Ya existe una inscripción activa con esta cédula en esta actividad.'}), 400

    # Validar cupo
    cursor.execute("""
        SELECT COUNT(*) FROM talleres_inscripciones
        WHERE taller_id = ? AND estado IN ('Confirmado', 'Aprobado')
    """, (taller_id,))
    confirmados = int(cursor.fetchone()[0] or 0)
    cupo_max = int(ev['cupo_maximo'] or 20)
    is_full = confirmados >= cupo_max

    if is_full and not ev['lista_espera']:
        return jsonify({'error': 'Lo sentimos, los cupos disponibles para esta actividad ya se han agotado.'}), 400

    if is_full:
        estado_insc = 'Lista de espera'
    elif (ev['modo_admision'] or 'directa') == 'aprobacion':
        estado_insc = 'Pendiente'
    else:
        estado_insc = 'Confirmado'

    # Inferir país desde prefijo telefónico o zona horaria
    pais_inferred = ''
    try:
        from routes_agenda import infer_country_from_phone_prefix, infer_country_from_timezone
        pais_inferred = infer_country_from_phone_prefix(telefono) or infer_country_from_timezone(zona_horaria) or ''
    except Exception:
        pass

    # Etiqueta automática (Tipo: Título) preservando etiquetas previas (multi-etiquetas)
    new_tag = f"{ev['tipo'] or 'Taller'}: {ev['titulo']}"
    paciente_id = None

    # Buscar si ya existe el paciente por cédula para este psicólogo (sin duplicar)
    cursor.execute("""
        SELECT id, etiqueta, telefono, email, genero, pronombre, fecha_nacimiento, edad, pais
        FROM pacientes
        WHERE psicologo_id = ?
    """, (psic_id,))
    matched_pat = None
    for pr in cursor.fetchall():
        if ced_digits and _clean_digits(pr['cedula'] if 'cedula' in pr.keys() else '') == ced_digits:
            matched_pat = pr
            break
    # Búsqueda directa por cédula exacta o normalizada
    if not matched_pat:
        cursor.execute("""
            SELECT id, cedula, etiqueta, telefono, email, genero, pronombre, fecha_nacimiento, edad, pais
            FROM pacientes
            WHERE psicologo_id = ? AND (
                cedula = ? OR REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(cedula, ''), 'V-', ''), 'E-', ''), '.', ''), ' ', '') = ?
            )
            LIMIT 1
        """, (psic_id, cedula, ced_digits))
        matched_pat = cursor.fetchone()

    if matched_pat:
        paciente_id = matched_pat['id']
        merged_tags = _merge_patient_tags(matched_pat['etiqueta'], new_tag)
        cursor.execute("""
            UPDATE pacientes SET
                etiqueta = ?,
                telefono = COALESCE(NULLIF(TRIM(telefono), ''), ?),
                email = COALESCE(NULLIF(TRIM(email), ''), ?),
                genero = COALESCE(NULLIF(TRIM(genero), ''), ?),
                pronombre = COALESCE(NULLIF(TRIM(pronombre), ''), ?),
                fecha_nacimiento = COALESCE(NULLIF(TRIM(fecha_nacimiento), ''), ?),
                edad = COALESCE(edad, ?),
                pais = COALESCE(NULLIF(TRIM(pais), ''), ?)
            WHERE id = ?
        """, (merged_tags, telefono, email, genero, pronombre, fecha_nacimiento, edad, pais_inferred, paciente_id))
    else:
        cursor.execute("""
            INSERT INTO pacientes (
                nombres, apellidos, cedula, telefono, email, genero, pronombre,
                fecha_nacimiento, edad, pais, zona_horaria, username,
                psicologo_id, fecha_registro, etiqueta, estado
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Activo')
        """, (
            nombres, apellidos, cedula, telefono, email, genero, pronombre,
            fecha_nacimiento, edad, pais_inferred, zona_horaria, ced_digits or cedula,
            psic_id, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), new_tag
        ))
        paciente_id = cursor.lastrowid

    token_conf = secrets.token_urlsafe(12)
    cursor.execute("""
        INSERT INTO talleres_inscripciones (
            taller_id, paciente_id, nombres, apellidos, cedula, telefono,
            fecha_nacimiento, edad, email, genero, pronombre,
            respuestas_json, estado, pagado, token_confirmacion, fecha_inscripcion
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
    """, (
        taller_id, paciente_id, nombres, apellidos, cedula, telefono,
        fecha_nacimiento, edad, email, genero, pronombre,
        json.dumps(respuestas, ensure_ascii=False), estado_insc, token_conf,
        datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ))
    insc_id = cursor.lastrowid

    # Notificación en campanita para el psicólogo
    notif_title = f"🎓 Nueva inscripción en {ev['tipo'] or 'Actividad'}"
    notif_body = f"{nombres} {apellidos} se inscribió en \"{ev['titulo']}\" ({estado_insc})."
    try:
        cursor.execute("""
            INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
            VALUES (?, 'taller_inscripcion', ?, ?, CURRENT_TIMESTAMP, 0, 'talleres')
        """, (psic_id, notif_title, notif_body))
    except Exception as _ne:
        print("[TALLERES] Error guardando notificación en campanita:", _ne)

    db.commit()

    # Notificación WebPush en segundo plano para el psicólogo
    try:
        from app import send_webpush_notification
        send_webpush_notification(
            user_id=psic_id,
            title=notif_title,
            body=notif_body,
            url="/?view=talleres"
        )
    except Exception as _wp_e:
        print("[TALLERES] Error enviando WebPush:", _wp_e)

    cursor.execute("SELECT fecha, hora_inicio, hora_fin FROM talleres_fechas WHERE taller_id = ? ORDER BY fecha ASC, hora_inicio ASC", (taller_id,))
    fechas_out = [dict(f) for f in cursor.fetchall()]

    # Envío automático inmediato por WhatsApp al inscrito con todas las fechas registradas
    try:
        _send_taller_inscripcion_wa(cursor, psic_id, ev, nombres, apellidos, telefono, fechas_out, estado_insc)
    except Exception as _wa_ins_err:
        print("[TALLERES-WA] Error enviando WhatsApp de inscripción:", _wa_ins_err)

    return jsonify({
        'success': True,
        'inscripcion_id': insc_id,
        'estado': estado_insc,
        'titulo': ev['titulo'],
        'tipo': ev['tipo'],
        'modalidad': ev['modalidad'],
        'ubicacion_o_link': ev['ubicacion_o_link'] or '',
        'es_pago': bool(ev['es_pago']),
        'costo': ev['costo'],
        'moneda': ev['moneda'],
        'instrucciones_pago': ev['instrucciones_pago'] or '',
        'fechas': fechas_out
    })


@talleres_bp.route('/api/public/talleres/<psic_identifier>', methods=['GET'])
def get_public_talleres_by_psych(psic_identifier):
    """Lista las actividades públicas activas y próximas del psicólogo para su Perfil Público."""
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)

    psic_id = None
    ident = str(psic_identifier or '').strip()
    if ident.isdigit():
        psic_id = int(ident)
    else:
        cursor.execute("SELECT id FROM usuarios WHERE LOWER(slug) = LOWER(?) OR LOWER(username) = LOWER(?) LIMIT 1", (ident, ident))
        u = cursor.fetchone()
        if u:
            psic_id = u['id']

    if not psic_id or not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify([])

    cursor.execute("""
        SELECT * FROM talleres_eventos
        WHERE psicologo_id = ? AND activo = 1 AND visible_perfil = 1
        ORDER BY id DESC
    """, (psic_id,))
    today_str = datetime.datetime.now().strftime('%Y-%m-%d')
    out = []
    for r in cursor.fetchall():
        ev = _serialize_taller(cursor, r)
        fechas = ev.get('fechas') or []
        if fechas and fechas[-1]['fecha'] < today_str:
            continue
        cupo_max = int(ev.get('cupo_maximo') or 20)
        conf = int(ev.get('inscritos_confirmados') or 0)
        ev['cupos_restantes'] = max(0, cupo_max - conf)
        ev['lleno'] = conf >= cupo_max
        out.append(ev)
    return jsonify(out)


# =========================================================================
# PLANTILLAS EDITABLES Y AUTOMATIZACIÓN DE WHATSAPP PARA TALLERES (FASE 3)
# =========================================================================

DEFAULT_TALLER_MSG_INSCRIPCION = (
    "Hola *{nombre}* 👋 ¡Tu inscripción en el *{tipo}: {actividad}* ha sido registrada con éxito!\n\n"
    "📅 *Fechas y horarios:*\n{fechas}\n\n"
    "📍 *Modalidad:* {modalidad}{ubicacion_linea}\n\n"
    "¡Te esperamos! — {psicologo}"
)

DEFAULT_TALLER_MSG_CONFIRMACION = (
    "Hola *{nombre}* 👋 Mañana tenemos nuestro encuentro de *{tipo}: {actividad}*.\n\n"
    "📅 *Fecha:* {fecha}\n⏰ *Hora:* {hora}\n📍 *Modalidad:* {modalidad}\n\n"
    "✅ Confirma tu asistencia aquí:\n{link_confirmacion}"
)

DEFAULT_TALLER_MSG_RECORDATORIO = (
    "Hola *{nombre}* 👋 Te recordamos que *HOY* es nuestro encuentro de *{tipo}: {actividad}* a las *{hora}* ({modalidad}).{ubicacion_linea}\n\n"
    "¡Nos vemos pronto! — {psicologo}"
)


def _get_taller_wa_templates(cursor, psic_id):
    keys = (
        f'msg_taller_inscripcion_{psic_id}',
        f'msg_taller_confirmacion_{psic_id}',
        f'msg_taller_recordatorio_{psic_id}',
    )
    rows = {}
    try:
        cursor.execute(
            "SELECT clave, valor FROM configuracion WHERE clave IN (?, ?, ?)",
            keys
        )
        rows = {r['clave']: r['valor'] for r in cursor.fetchall()}
    except Exception:
        pass
    return {
        'inscripcion': rows.get(keys[0]) or DEFAULT_TALLER_MSG_INSCRIPCION,
        'confirmacion': rows.get(keys[1]) or DEFAULT_TALLER_MSG_CONFIRMACION,
        'recordatorio': rows.get(keys[2]) or DEFAULT_TALLER_MSG_RECORDATORIO,
    }


def _format_taller_wa_text(tmpl, ctx):
    txt = str(tmpl or '')
    for k, v in ctx.items():
        txt = txt.replace('{' + k + '}', str(v or ''))
    return txt


def _get_psicologo_display(cursor, psic_id):
    try:
        cursor.execute("SELECT nombres, apellidos FROM usuarios WHERE id = ?", (psic_id,))
        u = cursor.fetchone()
        if u:
            full = f"{u['nombres'] or ''} {u['apellidos'] or ''}".strip()
            if full:
                return f"Psic. {full}" if not full.lower().startswith(('psic', 'lic', 'dr')) else full
    except Exception:
        pass
    return 'Espacio Terapéutico'


def _send_taller_inscripcion_wa(cursor, psic_id, ev, nombres, apellidos, telefono, fechas_list, estado_insc):
    if not telefono or not str(telefono).strip():
        return False
    tmpls = _get_taller_wa_templates(cursor, psic_id)
    fechas_str = '\n'.join(f"• {f['fecha']} de {f['hora_inicio']} a {f['hora_fin']}" for f in (fechas_list or [])) or 'Por confirmar'
    ubic = (ev['ubicacion_o_link'] or '').strip()
    ctx = {
        'nombre': (nombres or '').split()[0] or nombres,
        'nombre_completo': f"{nombres} {apellidos}".strip(),
        'tipo': ev['tipo'] or 'Taller',
        'actividad': ev['titulo'] or '',
        'fechas': fechas_str,
        'modalidad': ev['modalidad'] or 'Online',
        'ubicacion': ubic,
        'ubicacion_linea': f"\n🔗 *Enlace / Ubicación:* {ubic}" if ubic else '',
        'estado': estado_insc,
        'psicologo': _get_psicologo_display(cursor, psic_id),
    }
    msg = _format_taller_wa_text(tmpls['inscripcion'], ctx)
    from routes_notificaciones import send_whatsapp_message
    return send_whatsapp_message(telefono, msg, psic_id)


@talleres_bp.route('/api/talleres/whatsapp-templates', methods=['GET', 'POST'])
@login_required
def manage_talleres_wa_templates():
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    if not psychologist_has_talleres_access(cursor, psic_id):
        return jsonify({'error': 'Módulo exclusivo del Plan Profesional Full.'}), 403

    if request.method == 'GET':
        return jsonify(_get_taller_wa_templates(cursor, psic_id))

    data = request.json or {}
    mapping = [
        (f'msg_taller_inscripcion_{psic_id}', str(data.get('inscripcion') or '').strip() or DEFAULT_TALLER_MSG_INSCRIPCION),
        (f'msg_taller_confirmacion_{psic_id}', str(data.get('confirmacion') or '').strip() or DEFAULT_TALLER_MSG_CONFIRMACION),
        (f'msg_taller_recordatorio_{psic_id}', str(data.get('recordatorio') or '').strip() or DEFAULT_TALLER_MSG_RECORDATORIO),
    ]
    for clave, valor in mapping:
        cursor.execute("INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)", (clave, valor))
    db.commit()
    return jsonify({'success': 'Plantillas de WhatsApp para Talleres y Grupos guardadas con éxito.'})


@talleres_bp.route('/evento/confirmar/<token>/<int:fecha_id>', methods=['GET'])
def public_taller_confirm_page(token, fecha_id):
    import html as _html
    db = get_db()
    cursor = db.cursor()
    ensure_talleres_schema(cursor, db)

    cursor.execute("""
        SELECT ti.*, te.titulo, te.tipo, te.modalidad, te.ubicacion_o_link,
               tf.fecha AS f_fecha, tf.hora_inicio AS f_hi, tf.hora_fin AS f_hf
        FROM talleres_inscripciones ti
        JOIN talleres_eventos te ON ti.taller_id = te.id
        JOIN talleres_fechas tf ON tf.taller_id = te.id AND tf.id = ?
        WHERE ti.token_confirmacion = ?
        LIMIT 1
    """, (fecha_id, token.strip()))
    row = cursor.fetchone()
    if not row:
        return "<h2 style='font-family:sans-serif;text-align:center;margin-top:40px;'>Enlace de confirmación inválido o expirado.</h2>", 404

    accion = (request.args.get('accion') or '').strip().lower()
    try:
        asist = json.loads(row['asistencia_json'] or '{}')
        if not isinstance(asist, dict):
            asist = {}
    except Exception:
        asist = {}

    status_msg = ''
    if accion in ('confirmar', 'no_asiste'):
        asist[str(fecha_id)] = 'Confirmado' if accion == 'confirmar' else 'No asiste'
        cursor.execute("UPDATE talleres_inscripciones SET asistencia_json = ? WHERE id = ?", (json.dumps(asist), row['id']))
        db.commit()
        status_msg = '✅ ¡Asistencia confirmada! Te esperamos.' if accion == 'confirmar' else '❌ Hemos registrado que no podrás asistir a esta sesión.'

    cur_st = asist.get(str(fecha_id), '')
    e = lambda s: _html.escape(str(s or ''))
    page = f"""<!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Confirmar Asistencia — {e(row['titulo'])}</title>
    <style>
      body{{font-family:-apple-system,Segoe UI,sans-serif;background:#f6f4f9;color:#1e293b;margin:0;padding:24px 14px;}}
      .card{{max-width:480px;margin:20px auto;background:#fff;border-radius:18px;padding:1.6rem;box-shadow:0 10px 28px rgba(15,23,42,.08);text-align:center;}}
      .btn{{display:inline-block;padding:0.72rem 1.2rem;border-radius:10px;text-decoration:none;font-weight:800;margin:6px;}}
      .btn-ok{{background:#722f80;color:#fff;}} .btn-no{{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;}}
      .pill{{display:inline-block;background:#faf5ff;color:#722f80;padding:4px 10px;border-radius:999px;font-size:.78rem;font-weight:800;}}
    </style></head><body><div class="card">
      <span class="pill">{e(row['tipo'])}</span>
      <h2 style="margin:10px 0 4px;">{e(row['titulo'])}</h2>
      <p style="color:#64748b;margin:0 0 14px;">Hola <strong>{e(row['nombres'])}</strong><br>📅 {e(row['f_fecha'])} · ⏰ {e(row['f_hi'])} a {e(row['f_hf'])} ({e(row['modalidad'])})</p>
      {f'<div style="background:#ecfdf5;color:#065f46;padding:10px;border-radius:10px;font-weight:700;margin-bottom:12px;">{e(status_msg)}</div>' if status_msg else ''}
      {f'<p style="font-size:.86rem;color:#475569;">Estado actual: <strong>{e(cur_st)}</strong></p>' if cur_st and not status_msg else ''}
      <div>
        <a class="btn btn-ok" href="?accion=confirmar">✅ Confirmo mi asistencia</a>
        <a class="btn btn-no" href="?accion=no_asiste">❌ No podré asistir</a>
      </div>
    </div></body></html>"""
    return page, 200, {'Content-Type': 'text/html; charset=utf-8'}


def process_talleres_whatsapp_cron(cursor, db, now_local):
    """
    Procesa envíos automáticos de WhatsApp para Talleres, Conferencias y Grupos:
    - 1 día antes: envía confirmación de asistencia con enlace individual.
    - El mismo día: envía recordatorio con hora y enlace/ubicación.
    """
    sent_conf = 0
    sent_rec = 0
    try:
        ensure_talleres_schema(cursor, db)
        today_str = now_local.strftime('%Y-%m-%d')
        tomorrow_str = (now_local + datetime.timedelta(days=1)).strftime('%Y-%m-%d')

        from routes_notificaciones import send_whatsapp_message, get_public_base_url
        domain_host = get_public_base_url()

        # 1. Confirmaciones 1 día antes
        cursor.execute("""
            SELECT tf.id AS fecha_id, tf.fecha, tf.hora_inicio, tf.hora_fin,
                   te.id AS taller_id, te.psicologo_id, te.tipo, te.titulo, te.modalidad, te.ubicacion_o_link
            FROM talleres_fechas tf
            JOIN talleres_eventos te ON tf.taller_id = te.id
            WHERE te.activo = 1
              AND tf.fecha = ?
              AND COALESCE(tf.confirmacion_enviada_wa, 0) = 0
        """, (tomorrow_str,))
        for frow in cursor.fetchall():
            psic_id = frow['psicologo_id']
            if not psychologist_has_talleres_access(cursor, psic_id):
                continue
            tmpls = _get_taller_wa_templates(cursor, psic_id)
            psic_disp = _get_psicologo_display(cursor, psic_id)
            cursor.execute("""
                SELECT id, nombres, apellidos, telefono, token_confirmacion
                FROM talleres_inscripciones
                WHERE taller_id = ? AND estado IN ('Confirmado', 'Aprobado')
            """, (frow['taller_id'],))
            inscs = cursor.fetchall()
            for ins in inscs:
                if not (ins['telefono'] or '').strip():
                    continue
                tok = ins['token_confirmacion'] or secrets.token_urlsafe(12)
                if not ins['token_confirmacion']:
                    cursor.execute("UPDATE talleres_inscripciones SET token_confirmacion = ? WHERE id = ?", (tok, ins['id']))
                link = f"{domain_host}/evento/confirmar/{tok}/{frow['fecha_id']}"
                ctx = {
                    'nombre': (ins['nombres'] or '').split()[0] or ins['nombres'],
                    'nombre_completo': f"{ins['nombres']} {ins['apellidos']}".strip(),
                    'tipo': frow['tipo'] or 'Taller',
                    'actividad': frow['titulo'] or '',
                    'fecha': frow['fecha'],
                    'hora': f"{frow['hora_inicio']} a {frow['hora_fin']}",
                    'modalidad': frow['modalidad'] or 'Online',
                    'link_confirmacion': link,
                    'psicologo': psic_disp,
                }
                msg = _format_taller_wa_text(tmpls['confirmacion'], ctx)
                if link not in msg:
                    msg += f"\n\n✅ Confirma tu asistencia aquí:\n{link}"
                if send_whatsapp_message(ins['telefono'], msg, psic_id):
                    sent_conf += 1
            cursor.execute("UPDATE talleres_fechas SET confirmacion_enviada_wa = 1 WHERE id = ?", (frow['fecha_id'],))
            db.commit()

        # 2. Recordatorios el mismo día
        cursor.execute("""
            SELECT tf.id AS fecha_id, tf.fecha, tf.hora_inicio, tf.hora_fin,
                   te.id AS taller_id, te.psicologo_id, te.tipo, te.titulo, te.modalidad, te.ubicacion_o_link
            FROM talleres_fechas tf
            JOIN talleres_eventos te ON tf.taller_id = te.id
            WHERE te.activo = 1
              AND tf.fecha = ?
              AND COALESCE(tf.recordatorio_enviado_wa, 0) = 0
        """, (today_str,))
        for frow in cursor.fetchall():
            psic_id = frow['psicologo_id']
            if not psychologist_has_talleres_access(cursor, psic_id):
                continue
            tmpls = _get_taller_wa_templates(cursor, psic_id)
            psic_disp = _get_psicologo_display(cursor, psic_id)
            ubic = (frow['ubicacion_o_link'] or '').strip()
            cursor.execute("""
                SELECT id, nombres, apellidos, telefono
                FROM talleres_inscripciones
                WHERE taller_id = ? AND estado IN ('Confirmado', 'Aprobado')
            """, (frow['taller_id'],))
            for ins in cursor.fetchall():
                if not (ins['telefono'] or '').strip():
                    continue
                ctx = {
                    'nombre': (ins['nombres'] or '').split()[0] or ins['nombres'],
                    'nombre_completo': f"{ins['nombres']} {ins['apellidos']}".strip(),
                    'tipo': frow['tipo'] or 'Taller',
                    'actividad': frow['titulo'] or '',
                    'fecha': frow['fecha'],
                    'hora': f"{frow['hora_inicio']} a {frow['hora_fin']}",
                    'modalidad': frow['modalidad'] or 'Online',
                    'ubicacion': ubic,
                    'ubicacion_linea': f"\n📍 *Enlace / Ubicación:* {ubic}" if ubic else '',
                    'psicologo': psic_disp,
                }
                msg = _format_taller_wa_text(tmpls['recordatorio'], ctx)
                if send_whatsapp_message(ins['telefono'], msg, psic_id):
                    sent_rec += 1
            cursor.execute("UPDATE talleres_fechas SET recordatorio_enviado_wa = 1 WHERE id = ?", (frow['fecha_id'],))
            db.commit()
    except Exception as _cr_e:
        print("[CRON-WA-TALLERES] Error:", _cr_e, flush=True)
    return {'talleres_confirmaciones': sent_conf, 'talleres_recordatorios': sent_rec}
