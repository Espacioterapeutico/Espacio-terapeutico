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
    try:
        cursor.execute("PRAGMA table_info(parejas)")
        p_cols = [r[1] for r in cursor.fetchall()]
        if p_cols and 'historia_pareja_json' not in p_cols:
            cursor.execute("ALTER TABLE parejas ADD COLUMN historia_pareja_json TEXT DEFAULT '{}'")
    except Exception:
        pass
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


HISTORIA_PAREJA_FIELDS = [
    'tipo_relacion',
    'tiempo_relacion',
    'convivencia',
    'hijos_dependientes',
    'motivo_consulta',
    'historia_relacion',
    'dinamica_comunicacion',
    'manejo_conflictos',
    'afectividad_intimidad',
    'fortalezas_recursos',
    'objetivos_conjuntos',
    'impresion_clinica',
    'plan_intervencion',
    'acuerdos_confidencialidad',
]


def _get_crypto_helpers():
    try:
        from app import encrypt_clinical_text, decrypt_clinical_text
        return encrypt_clinical_text, decrypt_clinical_text
    except Exception:
        return (lambda s: s or ''), (lambda s: s or '')


@parejas_bp.route('/api/parejas/<int:pareja_id>/historia', methods=['GET', 'PUT'])
@login_required
def manage_pareja_historia(pareja_id):
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("""
        SELECT pr.*,
               p1.nombres AS p1_nombres, p1.apellidos AS p1_apellidos, p1.cedula AS p1_cedula,
               p2.nombres AS p2_nombres, p2.apellidos AS p2_apellidos, p2.cedula AS p2_cedula
        FROM parejas pr
        LEFT JOIN pacientes p1 ON pr.paciente_1_id = p1.id
        LEFT JOIN pacientes p2 ON pr.paciente_2_id = p2.id
        WHERE pr.id = ? AND pr.psicologo_id = ?
    """, (pareja_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pareja no encontrada.'}), 404

    encrypt_fn, decrypt_fn = _get_crypto_helpers()

    if request.method == 'GET':
        raw = row['historia_pareja_json'] or '{}'
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except Exception:
            parsed = {}
        historia = {}
        for k in HISTORIA_PAREJA_FIELDS:
            val = parsed.get(k, '')
            historia[k] = decrypt_fn(val) if val else ''
        historia['fecha_actualizacion'] = parsed.get('fecha_actualizacion', '')
        return jsonify({
            'pareja_id': row['id'],
            'nombre_pareja': row['nombre_pareja'],
            'p1_nombre': f"{row['p1_nombres'] or ''} {row['p1_apellidos'] or ''}".strip(),
            'p2_nombre': f"{row['p2_nombres'] or ''} {row['p2_apellidos'] or ''}".strip(),
            'p1_cedula': row['p1_cedula'] or '',
            'p2_cedula': row['p2_cedula'] or '',
            'historia': historia
        })

    data = request.json or {}
    stored = {}
    for k in HISTORIA_PAREJA_FIELDS:
        val = str(data.get(k) or '').strip()
        stored[k] = encrypt_fn(val) if val else ''
    stored['fecha_actualizacion'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')

    cursor.execute(
        "UPDATE parejas SET historia_pareja_json = ? WHERE id = ? AND psicologo_id = ?",
        (json.dumps(stored, ensure_ascii=False), pareja_id, psic_id)
    )
    db.commit()
    return jsonify({'success': 'Historia clínica de pareja guardada con éxito.', 'fecha_actualizacion': stored['fecha_actualizacion']})


@parejas_bp.route('/api/parejas/<int:pareja_id>/historia/print', methods=['GET'])
@login_required
def print_pareja_historia(pareja_id):
    import html as _html
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("""
        SELECT pr.*,
               p1.nombres AS p1_nombres, p1.apellidos AS p1_apellidos, p1.cedula AS p1_cedula,
               p2.nombres AS p2_nombres, p2.apellidos AS p2_apellidos, p2.cedula AS p2_cedula,
               u.nombres AS u_nombres, u.apellidos AS u_apellidos, u.nomenclatura AS u_nomenclatura
        FROM parejas pr
        LEFT JOIN pacientes p1 ON pr.paciente_1_id = p1.id
        LEFT JOIN pacientes p2 ON pr.paciente_2_id = p2.id
        LEFT JOIN usuarios u ON pr.psicologo_id = u.id
        WHERE pr.id = ? AND pr.psicologo_id = ?
    """, (pareja_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return "Pareja no encontrada", 404

    _, decrypt_fn = _get_crypto_helpers()
    raw = row['historia_pareja_json'] or '{}'
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else {}
    except Exception:
        parsed = {}
    h = {k: (decrypt_fn(parsed.get(k, '')) if parsed.get(k) else '') for k in HISTORIA_PAREJA_FIELDS}

    cursor.execute("""
        SELECT fecha, modalidad, resumen, tareas_asignadas
        FROM sesiones
        WHERE pareja_id = ? AND (estado IS NULL OR estado != 'Cancelada')
        ORDER BY fecha ASC, id ASC
    """, (pareja_id,))
    ses_rows = cursor.fetchall()

    e = lambda s: _html.escape(str(s or '')).replace('\n', '<br>')
    p1_full = f"{row['p1_nombres'] or ''} {row['p1_apellidos'] or ''}".strip()
    p2_full = f"{row['p2_nombres'] or ''} {row['p2_apellidos'] or ''}".strip()
    psic_full = f"{row['u_nombres'] or ''} {row['u_apellidos'] or ''}".strip() or 'Especialista'

    sec_labels = [
        ('motivo_consulta', 'Motivo de Consulta Conjunto'),
        ('historia_relacion', 'Historia de la Relación (Inicio, Hitos y Crisis Previas)'),
        ('dinamica_comunicacion', 'Dinámica de Comunicación'),
        ('manejo_conflictos', 'Manejo de Conflictos'),
        ('afectividad_intimidad', 'Afectividad e Intimidad'),
        ('fortalezas_recursos', 'Fortalezas y Recursos de la Pareja'),
        ('objetivos_conjuntos', 'Expectativas y Objetivos Terapéuticos Conjuntos'),
        ('impresion_clinica', 'Impresión Clínica Relacional'),
        ('plan_intervencion', 'Plan de Intervención'),
        ('acuerdos_confidencialidad', 'Acuerdos Terapéuticos y Confidencialidad'),
    ]
    sections_html = ''.join(
        f"<div class='sec'><h3>{title}</h3><p>{e(h.get(key)) or '<em>Sin registro</em>'}</p></div>"
        for key, title in sec_labels
    )

    evol_html = ''
    if ses_rows:
        items = []
        for idx, sr in enumerate(ses_rows, 1):
            res_txt = decrypt_fn(sr['resumen']) if sr['resumen'] else ''
            tar_txt = decrypt_fn(sr['tareas_asignadas']) if sr['tareas_asignadas'] else ''
            items.append(
                f"<div class='ev'><strong>Sesión #{idx} — {e(sr['fecha'])} ({e(sr['modalidad'] or 'Pareja')})</strong>"
                f"<p>{e(res_txt) or '<em>Sin notas</em>'}</p>"
                + (f"<p><strong>Tareas / Compromisos:</strong> {e(tar_txt)}</p>" if tar_txt else '')
                + "</div>"
            )
        evol_html = "<div class='sec'><h3>Evoluciones de Terapia de Pareja</h3>" + ''.join(items) + "</div>"

    html_doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>Historia Clínica de Pareja — {e(row['nombre_pareja'])}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #1e293b; max-width: 820px; margin: 24px auto; padding: 0 20px; line-height: 1.5; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #722f80; padding-bottom: 12px; margin-bottom: 18px; }}
  .hdr h1 {{ margin: 0; font-size: 1.35rem; color: #722f80; }}
  .meta-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px 16px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 16px; margin-bottom: 18px; font-size: 0.9rem; }}
  .sec {{ margin-bottom: 14px; page-break-inside: avoid; }}
  .sec h3 {{ margin: 0 0 4px 0; font-size: 0.95rem; color: #722f80; border-bottom: 1px solid #ede9fe; padding-bottom: 3px; }}
  .sec p {{ margin: 0; font-size: 0.9rem; }}
  .ev {{ border-left: 3px solid #722f80; padding: 6px 10px; margin: 8px 0; background: #faf5ff; border-radius: 0 6px 6px 0; font-size: 0.88rem; }}
  .no-print {{ text-align: right; margin-bottom: 12px; }}
  .btn {{ background: #722f80; color: #fff; border: none; padding: 8px 16px; border-radius: 8px; font-weight: 700; cursor: pointer; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 0; }} }}
</style>
</head>
<body>
  <div class="no-print"><button class="btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button></div>
  <div class="hdr">
    <div>
      <h1>HISTORIA CLÍNICA DE PAREJA</h1>
      <div style="font-size:0.88rem;color:#64748b;margin-top:2px;">{e(row['nombre_pareja'])}</div>
    </div>
    <div style="text-align:right;font-size:0.85rem;color:#475569;">
      <strong>{e(psic_full)}</strong><br>
      {e(row['u_nomenclatura'] or 'Psicología Clínica')}<br>
      <span style="font-size:0.78rem;">Actualizada: {e(parsed.get('fecha_actualizacion') or '—')}</span>
    </div>
  </div>
  <div class="meta-grid">
    <div><strong>Integrante 1:</strong> {e(p1_full)} {f"({e(row['p1_cedula'])})" if row['p1_cedula'] else ''}</div>
    <div><strong>Integrante 2:</strong> {e(p2_full)} {f"({e(row['p2_cedula'])})" if row['p2_cedula'] else ''}</div>
    <div><strong>Tipo de relación:</strong> {e(h.get('tipo_relacion')) or '—'}</div>
    <div><strong>Tiempo de relación:</strong> {e(h.get('tiempo_relacion')) or '—'}</div>
    <div><strong>Convivencia:</strong> {e(h.get('convivencia')) or '—'}</div>
    <div><strong>Hijos / Dependientes:</strong> {e(h.get('hijos_dependientes')) or '—'}</div>
  </div>
  {sections_html}
  {evol_html}
</body>
</html>"""
    return html_doc, 200, {'Content-Type': 'text/html; charset=utf-8'}


@parejas_bp.route('/api/parejas/quick-register', methods=['POST'])
@login_required
def quick_register_pareja():
    """Registra rápidamente a ambos integrantes (sin historia/evolución) y los vincula como pareja en 1 paso."""
    import re
    db = get_db()
    cursor = db.cursor()
    ensure_parejas_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    data = request.json or {}
    p1_data = data.get('p1') if isinstance(data.get('p1'), dict) else {}
    p2_data = data.get('p2') if isinstance(data.get('p2'), dict) else {}

    p1_nom = str(p1_data.get('nombres') or '').strip()
    p1_ape = str(p1_data.get('apellidos') or '').strip()
    p1_tel = str(p1_data.get('telefono') or '').strip()
    p1_ced = str(p1_data.get('cedula') or '').strip()

    p2_nom = str(p2_data.get('nombres') or '').strip()
    p2_ape = str(p2_data.get('apellidos') or '').strip()
    p2_tel = str(p2_data.get('telefono') or '').strip()
    p2_ced = str(p2_data.get('cedula') or '').strip()

    if not p1_nom or not p1_ape or not p2_nom or not p2_ape:
        return jsonify({'error': 'Nombres y apellidos de ambos integrantes son obligatorios.'}), 400

    def _find_or_create_quick_patient(nom, ape, tel, ced):
        ced_digits = re.sub(r'\D', '', ced or '')
        if ced_digits:
            cursor.execute("""
                SELECT id FROM pacientes
                WHERE psicologo_id = ? AND (
                    cedula = ? OR REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(cedula, ''), 'V-', ''), 'E-', ''), '.', ''), ' ', '') = ?
                ) LIMIT 1
            """, (psic_id, ced, ced_digits))
            ex = cursor.fetchone()
            if ex:
                return ex['id']
        pais_inf = ''
        try:
            from routes_agenda import infer_country_from_phone_prefix
            pais_inf = infer_country_from_phone_prefix(tel) or ''
        except Exception:
            pass
        cursor.execute("""
            INSERT INTO pacientes (
                nombres, apellidos, cedula, telefono, pais, username,
                psicologo_id, fecha_registro, estado
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Activo')
        """, (
            nom, ape, ced or None, tel, pais_inf,
            ced_digits or f"{nom.lower().split()[0]}.{ape.lower().split()[0]}",
            psic_id, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        ))
        return cursor.lastrowid

    p1_id = _find_or_create_quick_patient(p1_nom, p1_ape, p1_tel, p1_ced)
    p2_id = _find_or_create_quick_patient(p2_nom, p2_ape, p2_tel, p2_ced)
    if p1_id == p2_id:
        return jsonify({'error': 'Ambos integrantes no pueden tener la misma cédula.'}), 400

    nombre_pareja = str(data.get('nombre_pareja') or '').strip()
    if not nombre_pareja:
        nombre_pareja = f"{p1_nom.split()[0]} & {p2_nom.split()[0]}"

    costo_ind = None
    if data.get('costo_personalizado') not in (None, ''):
        try:
            f = float(data.get('costo_personalizado'))
            if f > 0:
                costo_ind = f
        except (TypeError, ValueError):
            pass
    moneda = str(data.get('moneda_personalizada') or 'USD').strip() or 'USD'

    cursor.execute("""
        SELECT id FROM parejas
        WHERE psicologo_id = ?
          AND ((paciente_1_id = ? AND paciente_2_id = ?) OR (paciente_1_id = ? AND paciente_2_id = ?))
    """, (psic_id, p1_id, p2_id, p2_id, p1_id))
    ex_pair = cursor.fetchone()
    if ex_pair:
        cursor.execute(
            "UPDATE parejas SET estado = 'Activa', nombre_pareja = ?, costo_personalizado = COALESCE(?, costo_personalizado), moneda_personalizada = ? WHERE id = ?",
            (nombre_pareja, costo_ind, moneda, ex_pair['id'])
        )
        db.commit()
        return jsonify({'success': 'Pareja vinculada y activada.', 'id': ex_pair['id'], 'paciente_1_id': p1_id, 'paciente_2_id': p2_id})

    cursor.execute("""
        INSERT INTO parejas (
            psicologo_id, paciente_1_id, paciente_2_id, nombre_pareja,
            costo_personalizado, moneda_personalizada, estado, fecha_creacion
        ) VALUES (?, ?, ?, ?, ?, ?, 'Activa', ?)
    """, (psic_id, p1_id, p2_id, nombre_pareja, costo_ind, moneda, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
    pair_id = cursor.lastrowid
    db.commit()
    return jsonify({'success': f'Pareja "{nombre_pareja}" registrada y vinculada con éxito.', 'id': pair_id, 'paciente_1_id': p1_id, 'paciente_2_id': p2_id})
