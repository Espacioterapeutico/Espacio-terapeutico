# -*- coding: utf-8 -*-
"""
Módulo de Terapia de Pareja (routes_parejas.py)
Permite vincular dos expedientes individuales en una relación de pareja para:
- Agendar citas conjuntas (1 cita, 1 cobro, doble recordatorio por WhatsApp).
- Mantener la confidencialidad estricta de las sesiones individuales de cada integrante.
- Gestionar tarifas personalizadas de pareja o heredar tarifas por país y modalidad de pareja.
"""

import os
import json
import sqlite3
import datetime
import unicodedata
from functools import wraps
from flask import Blueprint, request, jsonify, session, g

parejas_bp = Blueprint('parejas', __name__)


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
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'No autorizado. Por favor inicia sesión.'}), 401
        return f(*args, **kwargs)
    return decorated_function


def ensure_parejas_schema(cursor, db=None):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parejas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER NOT NULL,
            paciente_1_id INTEGER NOT NULL,
            paciente_2_id INTEGER NOT NULL,
            nombre_pareja TEXT NOT NULL,
            costo_personalizado REAL,
            moneda_personalizada TEXT DEFAULT 'USD',
            costo_paquete_personalizado REAL,
            sesiones_paquete_personalizado INTEGER,
            notas TEXT DEFAULT '',
            estado TEXT DEFAULT 'Activa',
            fecha_creacion TEXT
        )
    """)
    for tbl in ('agenda_finanzas', 'sesiones'):
        try:
            cursor.execute(f"PRAGMA table_info({tbl})")
            cols = [r[1] for r in cursor.fetchall()]
            if cols and 'pareja_id' not in cols:
                cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN pareja_id INTEGER")
        except Exception:
            pass
    if db is not None:
        try:
            db.commit()
        except Exception:
            pass


def _norm_text(s):
    return ''.join(
        c for c in unicodedata.normalize('NFD', str(s or '').strip().lower())
        if unicodedata.category(c) != 'Mn'
    )


def psychologist_serves_couples(cursor, psicologo_id):
    """Determina si el psicólogo atiende parejas según su Perfil Público, Perfiles de Horarios o parejas existentes."""
    try:
        cursor.execute(
            "SELECT poblaciones_json, configuracion_horarios_visual FROM usuarios WHERE id = ?",
            (psicologo_id,)
        )
        row = cursor.fetchone()
        if row:
            pob_raw = row['poblaciones_json'] or ''
            if 'pareja' in _norm_text(pob_raw):
                return True
            cfg_raw = row['configuracion_horarios_visual'] or ''
            if cfg_raw:
                try:
                    cfg = json.loads(cfg_raw)
                    for pf in (cfg.get('perfiles') or []):
                        if isinstance(pf, dict):
                            if pf.get('es_pareja') or 'pareja' in _norm_text(pf.get('nombre') or ''):
                                return True
                except Exception:
                    pass
        cursor.execute("SELECT 1 FROM parejas WHERE psicologo_id = ? LIMIT 1", (psicologo_id,))
        if cursor.fetchone():
            return True
    except Exception:
        pass
    return False


def get_couple_appointment_fee(cursor, pareja_id, psicologo_id=None, modalidad=None):
    """
    Resuelve tarifa para una cita de pareja:
    1) Costo personalizado de la pareja (parejas.costo_personalizado)
    2) Tarifa general por país y modalidad (tarifas_pais) usando el país de los integrantes
    3) Costo base del perfil de horario en usuarios.configuracion_horarios_visual
    4) Respaldo 50.0 USD
    """
    ensure_parejas_schema(cursor)
    cursor.execute("""
        SELECT pr.*, p1.pais AS p1_pais, p2.pais AS p2_pais
        FROM parejas pr
        LEFT JOIN pacientes p1 ON pr.paciente_1_id = p1.id
        LEFT JOIN pacientes p2 ON pr.paciente_2_id = p2.id
        WHERE pr.id = ?
    """, (pareja_id,))
    row = cursor.fetchone()
    if not row:
        return 50.0, 'USD'
    d = dict(row)
    psic_id = psicologo_id or d.get('psicologo_id') or 1

    if d.get('costo_personalizado') is not None and float(d['costo_personalizado']) > 0:
        return float(d['costo_personalizado']), (d.get('moneda_personalizada') or 'USD').strip() or 'USD'

    # 2) Buscar en tarifas_pais por país del integrante 1 (o 2) y modalidad
    pais_obj = (d.get('p1_pais') or d.get('p2_pais') or '').strip()
    mod_norm = _norm_text(modalidad or 'Pareja Online')
    pais_norm = _norm_text(pais_obj)
    try:
        cursor.execute(
            "SELECT pais, modalidad, costo_individual, moneda FROM tarifas_pais WHERE psicologo_id = ?",
            (psic_id,)
        )
        rates = [dict(r) for r in cursor.fetchall()]
        if rates:
            # Coincidencia exacta país + modalidad
            for r in rates:
                if pais_norm and _norm_text(r['pais']) == pais_norm and _norm_text(r['modalidad']) == mod_norm:
                    if r.get('costo_individual') is not None and float(r['costo_individual']) > 0:
                        return float(r['costo_individual']), (r.get('moneda') or 'USD')
            # Coincidencia país + modalidad que contenga 'pareja'
            for r in rates:
                if pais_norm and _norm_text(r['pais']) == pais_norm and 'pareja' in _norm_text(r['modalidad']):
                    if r.get('costo_individual') is not None and float(r['costo_individual']) > 0:
                        return float(r['costo_individual']), (r.get('moneda') or 'USD')
            # Respaldo Internacional + modalidad
            for r in rates:
                if _norm_text(r['pais']) in ('internacional', 'general', 'otros', 'otros paises') and _norm_text(r['modalidad']) == mod_norm:
                    if r.get('costo_individual') is not None and float(r['costo_individual']) > 0:
                        return float(r['costo_individual']), (r.get('moneda') or 'USD')
    except Exception:
        pass

    # 3) Costo configurado en el perfil de horario
    try:
        cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psic_id,))
        urow = cursor.fetchone()
        if urow and urow['configuracion_horarios_visual']:
            cfg = json.loads(urow['configuracion_horarios_visual'])
            for pf in (cfg.get('perfiles') or []):
                if isinstance(pf, dict) and (_norm_text(pf.get('nombre')) == mod_norm or pf.get('es_pareja')):
                    c_pf = pf.get('costo') or pf.get('precio')
                    if c_pf not in (None, '') and float(c_pf) > 0:
                        return float(c_pf), (pf.get('moneda') or 'USD')
    except Exception:
        pass

    return 50.0, 'USD'


@parejas_bp.route('/api/parejas/status', methods=['GET'])
@login_required
def get_parejas_status():
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)
    atiende = psychologist_serves_couples(cursor, psic_id)
    cursor.execute("SELECT COUNT(*) FROM parejas WHERE psicologo_id = ? AND estado = 'Activa'", (psic_id,))
    cnt = cursor.fetchone()[0]
    return jsonify({'atiende_parejas': bool(atiende), 'activas': cnt})


@parejas_bp.route('/api/parejas', methods=['GET', 'POST'])
@login_required
def manage_parejas():
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    if request.method == 'GET':
        cursor.execute("""
            SELECT pr.*,
                   p1.nombres AS p1_nombres, p1.apellidos AS p1_apellidos, p1.cedula AS p1_cedula, p1.telefono AS p1_telefono, p1.pais AS p1_pais,
                   p2.nombres AS p2_nombres, p2.apellidos AS p2_apellidos, p2.cedula AS p2_cedula, p2.telefono AS p2_telefono, p2.pais AS p2_pais
            FROM parejas pr
            LEFT JOIN pacientes p1 ON pr.paciente_1_id = p1.id
            LEFT JOIN pacientes p2 ON pr.paciente_2_id = p2.id
            WHERE pr.psicologo_id = ?
            ORDER BY CASE WHEN pr.estado = 'Activa' THEN 0 ELSE 1 END, pr.id DESC
        """, (psic_id,))
        return jsonify([dict(r) for r in cursor.fetchall()])

    data = request.json or {}
    try:
        p1_id = int(data.get('paciente_1_id'))
        p2_id = int(data.get('paciente_2_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Debes seleccionar ambos integrantes de la pareja.'}), 400

    if p1_id == p2_id:
        return jsonify({'error': 'Los dos integrantes de la pareja deben ser personas diferentes.'}), 400

    cursor.execute("SELECT id, nombres, apellidos FROM pacientes WHERE id IN (?, ?) AND (psicologo_id = ? OR psicologo_id IS NULL)", (p1_id, p2_id, psic_id))
    found = {r['id']: dict(r) for r in cursor.fetchall()}
    if p1_id not in found or p2_id not in found:
        return jsonify({'error': 'Uno o ambos consultantes no fueron encontrados en tu consulta.'}), 404

    # Verificar si ya existe vínculo activo entre ambos
    cursor.execute("""
        SELECT id FROM parejas
        WHERE psicologo_id = ? AND estado = 'Activa'
          AND ((paciente_1_id = ? AND paciente_2_id = ?) OR (paciente_1_id = ? AND paciente_2_id = ?))
    """, (psic_id, p1_id, p2_id, p2_id, p1_id))
    if cursor.fetchone():
        return jsonify({'error': 'Ya existe un vínculo de pareja activo entre estos dos consultantes.'}), 400

    nombre_pareja = str(data.get('nombre_pareja') or '').strip()
    if not nombre_pareja:
        n1 = (found[p1_id].get('nombres') or '').split()[0]
        n2 = (found[p2_id].get('nombres') or '').split()[0]
        nombre_pareja = f"{n1} & {n2}".strip()

    def _opt_float(v):
        if v in (None, ''): return None
        try:
            f = float(v)
            return f if f > 0 else None
        except (TypeError, ValueError):
            return None

    def _opt_int(v):
        if v in (None, ''): return None
        try:
            i = int(v)
            return i if i > 0 else None
        except (TypeError, ValueError):
            return None

    costo_ind = _opt_float(data.get('costo_personalizado'))
    moneda = (data.get('moneda_personalizada') or 'USD').strip() or 'USD'
    costo_paq = _opt_float(data.get('costo_paquete_personalizado'))
    ses_paq = _opt_int(data.get('sesiones_paquete_personalizado'))
    notas = str(data.get('notas') or '').strip()

    try:
        cursor.execute("""
            INSERT INTO parejas (
                psicologo_id, paciente_1_id, paciente_2_id, nombre_pareja,
                costo_personalizado, moneda_personalizada,
                costo_paquete_personalizado, sesiones_paquete_personalizado,
                notas, estado, fecha_creacion
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Activa', ?)
        """, (psic_id, p1_id, p2_id, nombre_pareja, costo_ind, moneda, costo_paq, ses_paq, notas, datetime.datetime.now().isoformat()))
        db.commit()
        return jsonify({'success': 'Vínculo de pareja creado con éxito.', 'id': cursor.lastrowid})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@parejas_bp.route('/api/parejas/<int:pareja_id>', methods=['PUT', 'DELETE'])
@login_required
def update_or_delete_pareja(pareja_id):
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("SELECT * FROM parejas WHERE id = ? AND psicologo_id = ?", (pareja_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pareja no encontrada.'}), 404

    if request.method == 'DELETE':
        cursor.execute("UPDATE parejas SET estado = 'Inactiva' WHERE id = ? AND psicologo_id = ?", (pareja_id, psic_id))
        db.commit()
        return jsonify({'success': 'Vínculo de pareja desactivado (las historias individuales se conservan intactas).'})

    data = request.json or {}
    nombre_pareja = str(data.get('nombre_pareja') or row['nombre_pareja']).strip()
    estado = str(data.get('estado') or row['estado'] or 'Activa').strip()
    notas = str(data.get('notas') if data.get('notas') is not None else (row['notas'] or '')).strip()
    moneda = (data.get('moneda_personalizada') or row['moneda_personalizada'] or 'USD').strip() or 'USD'

    def _opt_float(v):
        if v in (None, ''): return None
        try:
            f = float(v)
            return f if f > 0 else None
        except (TypeError, ValueError):
            return None

    def _opt_int(v):
        if v in (None, ''): return None
        try:
            i = int(v)
            return i if i > 0 else None
        except (TypeError, ValueError):
            return None

    costo_ind = _opt_float(data.get('costo_personalizado'))
    costo_paq = _opt_float(data.get('costo_paquete_personalizado'))
    ses_paq = _opt_int(data.get('sesiones_paquete_personalizado'))

    cursor.execute("""
        UPDATE parejas SET
            nombre_pareja = ?, costo_personalizado = ?, moneda_personalizada = ?,
            costo_paquete_personalizado = ?, sesiones_paquete_personalizado = ?,
            notas = ?, estado = ?
        WHERE id = ? AND psicologo_id = ?
    """, (nombre_pareja, costo_ind, moneda, costo_paq, ses_paq, notas, estado, pareja_id, psic_id))
    db.commit()
    return jsonify({'success': 'Pareja actualizada con éxito.'})
