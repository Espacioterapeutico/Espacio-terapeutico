# -*- coding: utf-8 -*-
"""
Módulo de Finanzas, Honorarios y Cobros (routes_finanzas.py)
Encapsula la gestión de ingresos, conciliación automática de deudas de pacientes,
abonos rápidos, configuración de honorarios personalizados por consultante y liquidaciones de pagos.
"""

import os
import re
import json
import sqlite3
import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g

finanzas_bp = Blueprint('finanzas', __name__)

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

def auto_settle_patient_debts(db, patient_id):
    """
    Auto-liquidación de deudas del paciente utilizando sus saldos a favor o sesiones de paquetes prepagados.
    """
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
                fecha_pago = date('now', 'localtime'),
                fecha_liquidacion = datetime('now', 'localtime')
            WHERE id = ?
        """, (new_status, debt_id))
        
    db.commit()

# --- RUTAS DE API FINANCIERA ---

@finanzas_bp.route('/api/agenda/quick-pay', methods=['POST'])
@login_required
def agenda_quick_pay():
    """Registra un pago o abono directo y lo vincula a la cita del paciente."""
    data = request.json or {}
    db = get_db()
    cursor = db.cursor()

    paciente_id = data.get('paciente_id')
    if not paciente_id:
        return jsonify({'error': 'Paciente requerido.'}), 400

    monto           = float(data.get('monto', 0.0) or 0.0)
    moneda          = data.get('moneda', 'USD')
    tipo_consulta   = data.get('tipo_consulta', 'Individual')
    estado_pago     = data.get('estado_pago', 'Paga')
    cantidad_ses    = int(data.get('cantidad_sesiones', 1) or 1)
    referencia      = data.get('referencia', '')
    metodo_pago     = data.get('metodo_pago', 'Efectivo')
    fecha           = data.get('fecha') or datetime.datetime.now().strftime('%Y-%m-%d')
    fecha_pago      = data.get('fecha_pago') or fecha
    hora            = data.get('hora', '00:00')

    try:
        # 1. Si el paciente tiene una cita agendada pendiente, actualizar dicha cita
        cursor.execute("""
            SELECT id FROM agenda_finanzas
            WHERE paciente_id = ? AND estado_pago = 'Pendiente'
            ORDER BY ABS(JULIANDAY(fecha) - JULIANDAY(?)) ASC, id ASC LIMIT 1
        """, (paciente_id, fecha))
        pending_match = cursor.fetchone()

        is_paquete = estado_pago == 'Prepagada' or 'paquete' in (tipo_consulta or '').lower()
        if pending_match and not data.get('forzar_nuevo_registro') and not is_paquete:
            pending_id = pending_match['id']
            pay_date = (fecha_pago or '').strip() or (fecha or '').strip() or get_now_vet().strftime('%Y-%m-%d')
            cursor.execute("""
                UPDATE agenda_finanzas
                SET monto = ?, moneda = ?, tipo_consulta = ?, estado_pago = 'Paga',
                    control_uso = 'No consumida', cantidad_sesiones = ?,
                    referencia = ?, metodo_pago = ?, fecha_pago = ?, fecha_liquidacion = ?
                WHERE id = ?
            """, (monto, moneda, tipo_consulta, cantidad_ses, referencia, metodo_pago, pay_date, pay_date, pending_id))
            db.commit()
            auto_settle_patient_debts(db, paciente_id)
            
            try:
                from app import sync_patient_to_firebase
                import threading
                threading.Thread(target=sync_patient_to_firebase, args=(paciente_id,)).start()
            except Exception: pass
            
            return jsonify({'success': 'Pago asignado y vinculado a la cita agendada del consultante con éxito.'})

        # 2. Guardar nuevo registro financiero si no hay pendiente
        control_uso_val = data.get('control_uso') or 'No consumida'

        if 'paquete' in tipo_consulta.lower() and cantidad_ses <= 1:
            cursor.execute("SELECT sesiones_paquete_personalizado FROM pacientes WHERE id = ?", (paciente_id,))
            pac_pkg = cursor.fetchone()
            if pac_pkg and pac_pkg['sesiones_paquete_personalizado']:
                cantidad_ses = int(pac_pkg['sesiones_paquete_personalizado'])

        fecha_vencimiento_paquete = (data.get('fecha_vencimiento_paquete') or '').strip() or None
        if not is_paquete:
            fecha_vencimiento_paquete = None
        try:
            from routes_admin import ensure_package_expiry_columns
            ensure_package_expiry_columns(cursor, db)
        except Exception:
            pass

        cursor.execute("""
            INSERT INTO agenda_finanzas (
                paciente_id, fecha, hora, tipo_consulta, monto, moneda,
                estado_pago, control_uso, cantidad_sesiones,
                referencia, metodo_pago, fecha_pago, confirmada, fecha_vencimiento_paquete
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """, (
            paciente_id, fecha, hora, tipo_consulta, monto, moneda,
            estado_pago, control_uso_val, cantidad_ses,
            referencia, metodo_pago, fecha_pago, fecha_vencimiento_paquete
        ))
        db.commit()
        auto_settle_patient_debts(db, paciente_id)
        
        try:
            from app import sync_patient_to_firebase
            import threading
            threading.Thread(target=sync_patient_to_firebase, args=(paciente_id,)).start()
        except Exception: pass

        # Registrar deuda en pagos parciales/fraccionados
        deuda_generada = data.get('deuda_generada', 0)
        if deuda_generada and float(deuda_generada) > 0:
            cursor.execute("""
                INSERT INTO agenda_finanzas (
                    paciente_id, fecha, hora, tipo_consulta, monto, moneda,
                    estado_pago, control_uso, cantidad_sesiones,
                    referencia, metodo_pago, fecha_pago, confirmada
                ) VALUES (?, ?, '00:00', ?, ?, ?, 'Pendiente', 'Pendiente', 0, ?, ?, ?, 1)
            """, (
                paciente_id, fecha,
                tipo_consulta + ' (Deuda Pago Fraccionado)',
                float(deuda_generada), moneda,
                'Saldo pendiente por pago parcial de paquete', '', fecha_pago
            ))
            db.commit()

        return jsonify({
            'success': 'Pago registrado con éxito.',
            'deuda': float(deuda_generada) if deuda_generada else 0
        })
    except Exception as e:
        return jsonify({'error': f'Error al registrar pago: {str(e)}'}), 500

@finanzas_bp.route('/api/patient-profile/<int:patient_id>', methods=['GET'])
@login_required
def get_patient_profile_rates(patient_id):
    """Retorna datos del paciente incluyendo honorarios personalizados."""
    db = get_db()
    cursor = db.cursor()
    psicologo_id = session.get('user_id')
    cursor.execute("""
        SELECT id, nombres, apellidos, cedula,
               costo_personalizado, moneda_personalizada,
               costo_paquete_personalizado, sesiones_paquete_personalizado
        FROM pacientes WHERE id = ? AND psicologo_id = ?
    """, (patient_id, psicologo_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Paciente no encontrado.'}), 404
    return jsonify(dict(row))

@finanzas_bp.route('/api/patient-debts/<int:patient_id>', methods=['GET'])
@login_required
def get_patient_debts(patient_id):
    """Retorna las consultas pendientes de cobro de un paciente."""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT id, fecha, hora, tipo_consulta, monto, moneda, estado_pago
        FROM agenda_finanzas
        WHERE paciente_id = ?
          AND estado_pago IN ('Pendiente', 'Debe')
        ORDER BY fecha DESC
    """, (patient_id,))
    rows = cursor.fetchall()
    return jsonify([dict(r) for r in rows])

@finanzas_bp.route('/api/mark-debts-paid', methods=['POST'])
@login_required
def mark_debts_paid():
    """Marca múltiples registros de agenda_finanzas como pagados."""
    data = request.json or {}
    debt_ids = data.get('debt_ids', [])
    metodo_pago = data.get('metodo_pago', '')
    referencia = data.get('referencia', '')
    fecha_pago = (data.get('fecha_pago') or '').strip()
    if not fecha_pago:
        fecha_pago = get_now_vet().strftime('%Y-%m-%d')

    if not debt_ids:
        return jsonify({'error': 'No se indicaron deudas a pagar.'}), 400

    db = get_db()
    cursor = db.cursor()
    psicologo_id = session.get('user_id')

    updated = 0
    for did in debt_ids:
        cursor.execute("""
            UPDATE agenda_finanzas SET
                estado_pago = 'Paga',
                metodo_pago = ?,
                referencia = ?,
                fecha_pago = ?,
                fecha_liquidacion = ?
            WHERE id = ?
              AND paciente_id IN (
                  SELECT id FROM pacientes WHERE psicologo_id = ?
              )
        """, (metodo_pago, referencia, fecha_pago, fecha_pago, did, psicologo_id))
        updated += cursor.rowcount

    db.commit()
    return jsonify({'success': f'{updated} consultas marcadas como pagadas.'})

VET_TZ = datetime.timezone(datetime.timedelta(hours=-4))

def get_now_vet():
    """Retorna datetime actual ajustado a la zona horaria de Venezuela (GMT-4)."""
    return datetime.datetime.now(VET_TZ)

def get_psicologo_id_filter():
    role = session.get('role')
    user_id = session.get('user_id')
    username = session.get('username', '')
    
    if (role in ['admin', 'superadmin']) and (username.lower() != 'pamoraro' and user_id != 1):
        return -1
        
    return user_id if user_id else 1

@finanzas_bp.route('/api/finance/balance', methods=['GET'])
@login_required
def get_monthly_balance():
    now = get_now_vet()
    month = request.args.get('month', now.strftime('%m'))
    year = request.args.get('year', now.strftime('%Y'))
    
    date_prefix = f"{year}-{month}%"
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter()
    
    if psic_id is not None and psic_id != -1:
        cursor.execute("""
            SELECT af.moneda, af.tipo_consulta, SUM(af.monto) as total_monto
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE COALESCE(NULLIF(af.fecha_pago, ''), NULLIF(af.fecha_liquidacion, ''), af.fecha) LIKE ? 
              AND af.estado_pago IN ('Paga', 'Prepagada', 'Cancelada sin aviso - Paga')
              AND p.psicologo_id = ?
            GROUP BY af.moneda, af.tipo_consulta
        """, (date_prefix, psic_id))
        breakdown = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT af.*, 
                   COALESCE(p.nombres, 'Consultante') as nombres, 
                   COALESCE(p.apellidos, '') as apellidos, 
                   p.cedula,
                   COALESCE(p.telefono, '') as telefono
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.estado_pago IN ('Pendiente', 'Cancelada sin aviso')
              AND COALESCE(af.monto, 0) > 0
              AND p.psicologo_id = ?
            ORDER BY af.fecha ASC
        """, (psic_id,))
        pending_list = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT af.*, 
                   COALESCE(p.nombres, 'Consultante') as nombres, 
                   COALESCE(p.apellidos, '') as apellidos
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE COALESCE(NULLIF(af.fecha_pago, ''), NULLIF(af.fecha_liquidacion, ''), af.fecha) LIKE ? 
              AND af.estado_pago IN ('Paga', 'Prepagada', 'Cancelada sin aviso - Paga')
              AND af.monto > 0
              AND p.psicologo_id = ?
            ORDER BY COALESCE(NULLIF(af.fecha_pago, ''), NULLIF(af.fecha_liquidacion, ''), af.fecha) DESC, af.id DESC
        """, (date_prefix, psic_id))
        income_list = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("SELECT COUNT(id) FROM pacientes WHERE psicologo_id = ?", (psic_id,))
        total_pacientes = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT COALESCE(SUM(af.cantidad_sesiones), 0)
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE p.psicologo_id = ?
              AND af.estado_pago = 'Prepagada'
              AND af.control_uso = 'No consumida'
              AND COALESCE(af.cantidad_sesiones, 0) > 0
        """, (psic_id,))
        total_pagas = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT SUM(af.cantidad_sesiones) 
            FROM agenda_finanzas af
            JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.estado_pago IN ('Pendiente', 'Cancelada sin aviso')
              AND COALESCE(af.monto, 0) > 0
              AND p.psicologo_id = ?
        """, (psic_id,))
        total_pendientes = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT s.modalidad, s.estado, COUNT(s.id) as cantidad
            FROM sesiones s
            JOIN pacientes p ON s.paciente_id = p.id
            WHERE s.fecha LIKE ? AND p.psicologo_id = ?
            GROUP BY s.modalidad, s.estado
        """, (date_prefix, psic_id))
        session_stats = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT s.modalidad, COUNT(s.id)
            FROM sesiones s
            JOIN pacientes p ON s.paciente_id = p.id
            WHERE s.fecha LIKE ? AND p.psicologo_id = ?
              AND (s.estado IS NULL OR (s.estado != 'Cancelada' AND s.estado NOT LIKE 'Cancelada%' AND s.estado NOT LIKE '%cancelad%'))
              AND (s.estado = 'Realizada' OR (s.resumen IS NOT NULL AND TRIM(s.resumen) != ''))
            GROUP BY s.modalidad
        """, (date_prefix, psic_id))
        modality_counts = {}
        for row in cursor.fetchall():
            k = row[0]
            v = row[1]
            if not k or k in ['Prepago', 'Paquete Prepagado', 'Paquete Prepagado (Deuda Pago Fraccionado)']:
                continue
            modality_counts[k] = v
    else:
        cursor.execute("""
            SELECT moneda, tipo_consulta, SUM(monto) as total_monto
            FROM agenda_finanzas
            WHERE COALESCE(NULLIF(fecha_pago, ''), NULLIF(fecha_liquidacion, ''), fecha) LIKE ? 
              AND estado_pago IN ('Paga', 'Prepagada', 'Cancelada sin aviso - Paga')
            GROUP BY moneda, tipo_consulta
        """, (date_prefix,))
        breakdown = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT af.*, 
                   COALESCE(p.nombres, 'Consultante') as nombres, 
                   COALESCE(p.apellidos, '') as apellidos, 
                   p.cedula,
                   COALESCE(p.telefono, '') as telefono
            FROM agenda_finanzas af
            LEFT JOIN pacientes p ON af.paciente_id = p.id
            WHERE af.estado_pago IN ('Pendiente', 'Cancelada sin aviso')
              AND COALESCE(af.monto, 0) > 0
            ORDER BY af.fecha ASC
        """)
        pending_list = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT af.*, 
                   COALESCE(p.nombres, 'Consultante') as nombres, 
                   COALESCE(p.apellidos, '') as apellidos
            FROM agenda_finanzas af
            LEFT JOIN pacientes p ON af.paciente_id = p.id
            WHERE COALESCE(NULLIF(af.fecha_pago, ''), NULLIF(af.fecha_liquidacion, ''), af.fecha) LIKE ? 
              AND af.estado_pago IN ('Paga', 'Prepagada', 'Cancelada sin aviso - Paga')
              AND af.monto > 0
            ORDER BY COALESCE(NULLIF(af.fecha_pago, ''), NULLIF(af.fecha_liquidacion, ''), af.fecha) DESC, af.id DESC
        """, (date_prefix,))
        income_list = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("SELECT COUNT(id) FROM pacientes")
        total_pacientes = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT COALESCE(SUM(cantidad_sesiones), 0)
            FROM agenda_finanzas 
            WHERE estado_pago = 'Prepagada'
              AND control_uso = 'No consumida'
              AND COALESCE(cantidad_sesiones, 0) > 0
        """)
        total_pagas = cursor.fetchone()[0] or 0
        
        cursor.execute("SELECT SUM(cantidad_sesiones) FROM agenda_finanzas WHERE estado_pago IN ('Pendiente', 'Cancelada sin aviso') AND COALESCE(monto, 0) > 0")
        total_pendientes = cursor.fetchone()[0] or 0
        
        cursor.execute("""
            SELECT modalidad, estado, COUNT(id) as cantidad
            FROM sesiones
            WHERE fecha LIKE ?
            GROUP BY modalidad, estado
        """, (date_prefix,))
        session_stats = [dict(row) for row in cursor.fetchall()]
        
        cursor.execute("""
            SELECT modalidad, COUNT(id)
            FROM sesiones
            WHERE fecha LIKE ? 
              AND (estado IS NULL OR (estado != 'Cancelada' AND estado NOT LIKE 'Cancelada%' AND estado NOT LIKE '%cancelad%'))
              AND (estado = 'Realizada' OR (resumen IS NOT NULL AND TRIM(resumen) != ''))
            GROUP BY modalidad
        """, (date_prefix,))
        modality_counts = {}
        for row in cursor.fetchall():
            k = row[0]
            v = row[1]
            if not k or k in ['Prepago', 'Paquete Prepagado', 'Paquete Prepagado (Deuda Pago Fraccionado)']:
                continue
            modality_counts[k] = v
    
    active_modalities = ["Presencial", "Online"]
    if psic_id is not None and psic_id != -1:
        cursor.execute("SELECT configuracion_horarios_visual FROM usuarios WHERE id = ?", (psic_id,))
        u_row = cursor.fetchone()
        if u_row and u_row['configuracion_horarios_visual']:
            try:
                cfg = json.loads(u_row['configuracion_horarios_visual'])
                raw_perfiles = cfg.get('perfiles', [])
                custom_mods = []
                if isinstance(raw_perfiles, list):
                    for p in raw_perfiles:
                        if isinstance(p, dict) and (p.get('nombre') or p.get('modalidad')):
                            custom_mods.append(p.get('nombre') or p.get('modalidad'))
                elif isinstance(raw_perfiles, dict):
                    custom_mods = list(raw_perfiles.keys())
                if custom_mods:
                    active_modalities = custom_mods
            except Exception:
                pass

    def _norm_mod_words(name):
        ignore_words = {'horario', 'modalidad', 'consulta', 'atencion', 'atención', 'servicio'}
        return set(re.sub(r'[^a-záéíóúñ0-9\s]', ' ', (name or '').strip().lower()).split()) - ignore_words

    month_modalities = {m: 0 for m in active_modalities}
    for k, v in modality_counts.items():
        if not v:
            continue
        k_low = (k or '').strip().lower()
        k_words = _norm_mod_words(k)
        best_m = None
        # 1. Coincidencia exacta por nombre (ignorando mayúsculas)
        for m in active_modalities:
            if (m or '').strip().lower() == k_low:
                best_m = m
                break
        # 2. Coincidencia exacta por conjunto de palabras clave (evita mezclar "Online" con "UPTAEB Online")
        if best_m is None and k_words:
            for m in active_modalities:
                if _norm_mod_words(m) == k_words:
                    best_m = m
                    break
        if best_m is not None:
            month_modalities[best_m] = month_modalities.get(best_m, 0) + v
        else:
            month_modalities[k] = month_modalities.get(k, 0) + v

    return jsonify({
        'breakdown': breakdown,
        'pending_list': pending_list,
        'income_list': income_list,
        'session_stats': session_stats,
        'stats': {
            'total_pacientes': total_pacientes,
            'total_pagas': total_pagas,
            'total_pendientes': total_pendientes,
            'month_online': modality_counts.get('Online', 0),
            'month_presencial': modality_counts.get('Presencial', 0),
            'month_modalities': month_modalities
        }
    })

@finanzas_bp.route('/api/admin/patients-rates-list', methods=['GET'])
@login_required
def get_patients_rates_list():
    """Obtener lista de todos los pacientes con sus honorarios para la tabla unificada."""
    try:
        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute("PRAGMA table_info(pacientes)")
            if 'etiqueta' not in [r[1] for r in cursor.fetchall()]:
                cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
                db.commit()
        except Exception:
            pass
        psicologo_id = session.get('user_id')
        cursor.execute("""
            SELECT id, nombres, apellidos, cedula, pais, ciudad, etiqueta,
                   costo_personalizado, moneda_personalizada,
                   costo_paquete_personalizado, sesiones_paquete_personalizado
            FROM pacientes
            WHERE psicologo_id = ? OR psicologo_id IS NULL
            ORDER BY apellidos ASC, nombres ASC
        """, (psicologo_id,))
        patients = [dict(p) for p in cursor.fetchall()]
        return jsonify(patients)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

def _apply_initial_prepaid_expiry_backfill(cursor, db):
    """Aplica una sola vez las fechas de vencimiento iniciales acordadas para paquetes sin fecha."""
    try:
        cursor.execute("SELECT valor FROM configuracion WHERE clave = 'prepaid_expiry_backfill_20261218'")
        if cursor.fetchone():
            return
        cursor.execute("PRAGMA table_info(agenda_finanzas)")
        cols = [c[1] for c in cursor.fetchall()]
        if 'fecha_vencimiento_paquete' not in cols:
            cursor.execute("ALTER TABLE agenda_finanzas ADD COLUMN fecha_vencimiento_paquete TEXT")
            db.commit()

        # (patron_nombre_apellido, fecha_pago_o_fecha, fecha_vencimiento_objetivo)
        # Manu Sanchez y Maria Fernanda Osorio quedan intencionalmente sin fecha.
        targets = [
            ('%keilys%gimenez%', '2026-11-03', '2027-03-03'),
            ('%leonardo%cadenas%', '2026-11-12', '2027-02-12'),
            ('%paola%rossi%', '2026-11-26', '2027-03-26'),
            ('%luis%serrano%', '2026-12-01', '2027-03-01'),
            ('%maria jose%vilchez%', '2026-12-04', '2027-04-04'),
            ('%alejandra%sanchez%', '2026-11-26', '2027-03-26'),
            ('%theo%mora%', '2026-11-19', '2027-01-19'),
            ('%john%vargas%', '2026-09-25', '2027-01-25'),
        ]
        for name_like, pay_date, exp_date in targets:
            cursor.execute("""
                UPDATE agenda_finanzas
                SET fecha_vencimiento_paquete = ?
                WHERE estado_pago = 'Prepagada'
                  AND control_uso IN ('No consumida', 'Vencida')
                  AND COALESCE(cantidad_sesiones, 0) > 0
                  AND (fecha_vencimiento_paquete IS NULL OR TRIM(fecha_vencimiento_paquete) = '')
                  AND (SUBSTR(COALESCE(fecha_pago, fecha), 1, 10) = ?)
                  AND paciente_id IN (
                      SELECT id FROM pacientes
                      WHERE LOWER(COALESCE(nombres, '') || ' ' || COALESCE(apellidos, '')) LIKE ?
                  )
            """, (exp_date, pay_date, name_like))

        cursor.execute("""
            INSERT OR REPLACE INTO configuracion (clave, valor)
            VALUES ('prepaid_expiry_backfill_20261218', '1')
        """)
        db.commit()
    except Exception as _bf_err:
        print(f"[PREPAID-BACKFILL] Aviso: {_bf_err}")


@finanzas_bp.route('/api/finance/prepaid-consultations', methods=['GET'])
@login_required
def get_prepaid_consultations():
    """Retorna la lista de pacientes con consultas prepagadas disponibles y sus registros asociados."""
    try:
        db = get_db()
        cursor = db.cursor()
        _apply_initial_prepaid_expiry_backfill(cursor, db)
        try:
            from routes_admin import expire_overdue_prepaid_packages
            expire_overdue_prepaid_packages(cursor, db)
        except Exception:
            pass
        psic_id = get_psicologo_id_filter()

        if psic_id is not None and psic_id != -1:
            cursor.execute("""
                SELECT af.id, af.paciente_id, af.fecha, af.tipo_consulta, af.monto, af.moneda,
                       af.cantidad_sesiones, af.metodo_pago, af.referencia, af.fecha_pago,
                       af.control_uso, af.fecha_vencimiento_paquete,
                       p.nombres, p.apellidos, p.cedula, p.telefono, p.pais
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                WHERE p.psicologo_id = ?
                  AND af.estado_pago = 'Prepagada'
                  AND af.control_uso IN ('No consumida', 'Vencida')
                  AND COALESCE(af.cantidad_sesiones, 0) > 0
                ORDER BY p.apellidos ASC, p.nombres ASC, af.fecha DESC
            """, (psic_id,))
        else:
            cursor.execute("""
                SELECT af.id, af.paciente_id, af.fecha, af.tipo_consulta, af.monto, af.moneda,
                       af.cantidad_sesiones, af.metodo_pago, af.referencia, af.fecha_pago,
                       af.control_uso, af.fecha_vencimiento_paquete,
                       p.nombres, p.apellidos, p.cedula, p.telefono, p.pais
                FROM agenda_finanzas af
                JOIN pacientes p ON af.paciente_id = p.id
                WHERE af.estado_pago = 'Prepagada'
                  AND af.control_uso IN ('No consumida', 'Vencida')
                  AND COALESCE(af.cantidad_sesiones, 0) > 0
                ORDER BY p.apellidos ASC, p.nombres ASC, af.fecha DESC
            """)
        
        rows = [dict(r) for r in cursor.fetchall()]
        
        patients_map = {}
        total_sesiones_global = 0
        for r in rows:
            pid = r['paciente_id']
            cant = int(r['cantidad_sesiones'] or 0)
            is_venc = (r.get('control_uso') == 'Vencida')
            if not is_venc:
                total_sesiones_global += cant
            if pid not in patients_map:
                patients_map[pid] = {
                    'paciente_id': pid,
                    'nombres': r['nombres'] or '',
                    'apellidos': r['apellidos'] or '',
                    'cedula': r['cedula'] or '',
                    'telefono': r['telefono'] or '',
                    'pais': r['pais'] or '',
                    'total_disponibles': 0,
                    'paquetes': []
                }
            if not is_venc:
                patients_map[pid]['total_disponibles'] += cant
            patients_map[pid]['paquetes'].append({
                'id': r['id'],
                'fecha': r['fecha'],
                'tipo_consulta': r['tipo_consulta'],
                'cantidad_sesiones': cant,
                'monto': r['monto'],
                'moneda': r['moneda'],
                'metodo_pago': r['metodo_pago'],
                'referencia': r['referencia'],
                'fecha_pago': r['fecha_pago'],
                'control_uso': r.get('control_uso') or 'No consumida',
                'fecha_vencimiento_paquete': r.get('fecha_vencimiento_paquete') or '',
                'vencido': is_venc
            })

        return jsonify({
            'total_sesiones': total_sesiones_global,
            'total_pacientes': len(patients_map),
            'pacientes': list(patients_map.values())
        })
    except Exception as e:
        return jsonify({'error': f'Error al obtener consultas prepagadas: {str(e)}'}), 500


@finanzas_bp.route('/api/finance/send-reminders', methods=['POST'])
@login_required
def send_finance_reminders():
    """Envía recordatorios masivos por WhatsApp (Cuentas por Cobrar o Consultas Prepagadas) a los pacientes seleccionados."""
    import time, urllib.parse, re as _re
    data = request.json or {}
    items = data.get('items') or []
    user_id = session.get('user_id')

    if not items or not isinstance(items, list):
        return jsonify({'error': 'Debes seleccionar al menos un paciente.'}), 400

    from routes_notificaciones import make_wa_http_request

    results = []
    sent_count = 0
    for idx, item in enumerate(items):
        nombre = (item.get('nombre') or 'Paciente').strip()
        phone = (item.get('telefono') or '').strip()
        text = (item.get('mensaje') or '').strip()
        clean_digits = _re.sub(r'\D', '', phone)
        if clean_digits and len(clean_digits) == 10 and not clean_digits.startswith('58'):
            clean_digits = '58' + clean_digits
        wa_link = f"https://wa.me/{clean_digits}?text={urllib.parse.quote(text)}" if clean_digits else ""

        if not phone or not text:
            results.append({'nombre': nombre, 'sent': False, 'error': 'Sin teléfono registrado', 'wa_link': wa_link})
            continue

        try:
            r = make_wa_http_request(
                'POST',
                '/send',
                json_data={'phone': phone, 'text': text, 'user_id': user_id},
                timeout=15,
                user_id=user_id
            )
            ok = (200 <= r.status_code < 300)
            if ok:
                sent_count += 1
                results.append({'nombre': nombre, 'sent': True, 'error': '', 'wa_link': wa_link})
            else:
                err_txt = ''
                try:
                    err_txt = r.json().get('error') or r.text[:120]
                except Exception:
                    err_txt = f'HTTP {r.status_code}'
                results.append({'nombre': nombre, 'sent': False, 'error': err_txt, 'wa_link': wa_link})
        except Exception as e:
            results.append({'nombre': nombre, 'sent': False, 'error': str(e)[:120], 'wa_link': wa_link})

        if idx < len(items) - 1:
            time.sleep(0.6)

    return jsonify({
        'sent_count': sent_count,
        'total': len(items),
        'results': results
    })

@finanzas_bp.route('/api/admin/payments/notified', methods=['GET'])
@login_required
def get_admin_notified_payments():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT pn.id, pn.paciente_id, pn.monto, pn.moneda, pn.metodo, pn.referencia, pn.fecha, pn.estado, pn.fecha_registro,
               p.nombres, p.apellidos
        FROM pagos_notificados pn
        JOIN pacientes p ON pn.paciente_id = p.id
        WHERE pn.estado = 'Pendiente de verificación'
        ORDER BY pn.fecha_registro DESC
    """)
    rows = cursor.fetchall()
    return jsonify([dict(r) for r in rows])

@finanzas_bp.route('/api/admin/payments/verify/<int:payment_id>', methods=['POST'])
@login_required
def verify_admin_payment(payment_id):
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("SELECT * FROM pagos_notificados WHERE id = ?", (payment_id,))
        payment = cursor.fetchone()
        if not payment:
            return jsonify({'error': 'Pago notificado no encontrado.'}), 404

        paciente_id = payment['paciente_id']
        monto_pago = float(payment['monto']) if payment['monto'] else 0.0
        moneda_pago = payment['moneda'] or 'USD'
        metodo_pago = payment['metodo'] or ''
        referencia_pago = payment['referencia'] or ''
        fecha_pago = payment['fecha'] or datetime.datetime.now().strftime('%Y-%m-%d')

        cursor.execute("UPDATE pagos_notificados SET estado = 'Verificado' WHERE id = ?", (payment_id,))

        cursor.execute("""
            SELECT id, monto, estado_pago FROM agenda_finanzas
            WHERE paciente_id = ? AND moneda = ?
              AND estado_pago IN ('Pendiente', 'Cancelada sin aviso')
            ORDER BY fecha ASC, id ASC
        """, (paciente_id, moneda_pago))
        pending_rows = cursor.fetchall()

        remaining = monto_pago
        for row in pending_rows:
            if remaining <= 0:
                break
            row_monto = float(row['monto']) if row['monto'] else 0.0
            if row_monto <= 0:
                continue
            if remaining >= row_monto:
                new_estado = 'Cancelada sin aviso - Paga' if row['estado_pago'] == 'Cancelada sin aviso' else 'Paga'
                cursor.execute("""
                    UPDATE agenda_finanzas 
                    SET estado_pago = ?, control_uso = 'Consumida',
                        fecha_liquidacion = ?, metodo_pago = ?, referencia = ?, fecha_pago = ?
                    WHERE id = ?
                """, (new_estado, fecha_pago, metodo_pago, referencia_pago, fecha_pago, row['id']))
                remaining -= row_monto
            else:
                nuevo_saldo_deuda = row_monto - remaining
                cursor.execute("""
                    UPDATE agenda_finanzas 
                    SET monto = ? 
                    WHERE id = ?
                """, (nuevo_saldo_deuda, row['id']))
                
                cursor.execute("""
                    INSERT INTO agenda_finanzas (
                        paciente_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago,
                        control_uso, fecha_liquidacion, cantidad_sesiones, referencia, metodo_pago, fecha_pago, confirmada
                    ) VALUES (?, ?, '00:00', ?, ?, ?, 'Paga', 'Consumida', ?, 0, ?, ?, ?, 1)
                """, (
                    paciente_id, fecha_pago, row['tipo_consulta'] or 'Abono a Deuda',
                    remaining, moneda_pago, fecha_pago,
                    f"Abono parcial a deuda. Ref: {referencia_pago}", metodo_pago, fecha_pago
                ))
                remaining = 0

        if remaining > 0:
            cursor.execute("SELECT costo_paquete_personalizado, sesiones_paquete_personalizado, psicologo_id FROM pacientes WHERE id = ?", (paciente_id,))
            pac = cursor.fetchone()
            num_sesiones = 1
            if pac and pac['sesiones_paquete_personalizado']:
                pkg_cost = float(pac['costo_paquete_personalizado'] or 0)
                pkg_count = int(pac['sesiones_paquete_personalizado'])
                if pkg_cost > 0 and abs(remaining - pkg_cost) < 0.01:
                    num_sesiones = pkg_count
                elif pkg_cost > 0 and remaining >= pkg_cost:
                    calc = int((remaining / pkg_cost) * pkg_count)
                    if calc > 0:
                        num_sesiones = calc

            cursor.execute("""
                INSERT INTO agenda_finanzas (
                    paciente_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago,
                    control_uso, fecha_liquidacion, cantidad_sesiones, referencia, metodo_pago, fecha_pago
                ) VALUES (?, ?, '00:00', 'Online', ?, ?, 'Prepagada', 'No consumida', ?, ?, ?, ?, ?)
            """, (paciente_id, fecha_pago, remaining, moneda_pago, fecha_pago, num_sesiones, f"Saldo prepagado verificado ({num_sesiones} consultas). Ref: {referencia_pago}", metodo_pago, fecha_pago))

        db.commit()
        auto_settle_patient_debts(db, paciente_id)
        return jsonify({'success': 'Pago verificado y registrado con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@finanzas_bp.route('/api/admin/payments/reject/<int:payment_id>', methods=['POST'])
@login_required
def reject_admin_payment(payment_id):
    data = request.json or {}
    note = data.get('nota_rechazo', '').strip()
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""
            UPDATE pagos_notificados 
            SET estado = 'Requerir nuevos datos', motivo_rechazo = ? 
            WHERE id = ?
        """, (note, payment_id))
        db.commit()
        return jsonify({'success': 'Pago rechazado localmente con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@finanzas_bp.route('/api/admin/payments/delete/<int:payment_id>', methods=['POST', 'DELETE'])
@login_required
def delete_admin_payment_notified(payment_id):
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM pagos_notificados WHERE id = ?", (payment_id,))
        db.commit()
        return jsonify({'success': 'Notificación de pago eliminada correctamente.'})
    except Exception as e:
        return jsonify({'error': f'Error al eliminar notificación de pago: {str(e)}'}), 500


# --- RUTAS MIGRADAS AUTOMÁTICAMENTE DE AUDITORÍA ---

@finanzas_bp.route('/api/admin/country-rates', methods=['GET'])
@login_required
def get_country_rates():
    try:
        db = get_db()
        cursor = db.cursor()
        psicologo_id = session.get('user_id')
        cursor.execute("""
            SELECT id, pais, modalidad, costo_individual, costo_paquete, sesiones_paquete, moneda
            FROM tarifas_pais WHERE psicologo_id = ? ORDER BY pais, modalidad
        """, (psicologo_id,))
        rates = [dict(r) for r in cursor.fetchall()]
        return jsonify(rates)
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@finanzas_bp.route('/api/admin/country-rates', methods=['POST'])
@login_required
def save_country_rate():
    try:
        data = request.json or {}
        db = get_db()
        cursor = db.cursor()
        psicologo_id = session.get('user_id')
        pais = data.get('pais', '').strip()
        modalidad = data.get('modalidad', '').strip()
        try:
            costo_individual = float(data.get('costo_individual')) if data.get('costo_individual') not in (None, '') else None
        except (TypeError, ValueError):
            costo_individual = None
        try:
            costo_paquete = float(data.get('costo_paquete')) if data.get('costo_paquete') not in (None, '') else None
            if costo_paquete is not None and costo_paquete <= 0:
                costo_paquete = None
        except (TypeError, ValueError):
            costo_paquete = None
        try:
            sesiones_paquete = int(data.get('sesiones_paquete')) if data.get('sesiones_paquete') not in (None, '') else None
            if sesiones_paquete is not None and sesiones_paquete <= 0:
                sesiones_paquete = None
        except (TypeError, ValueError):
            sesiones_paquete = None
        moneda = (data.get('moneda') or 'USD').strip() or 'USD'
        
        if not pais or not modalidad or costo_individual is None or costo_individual < 0:
            return jsonify({'error': 'País, modalidad y costo individual válido son requeridos.'}), 400
        
        cursor.execute("""
            INSERT INTO tarifas_pais (psicologo_id, pais, modalidad, costo_individual, costo_paquete, sesiones_paquete, moneda)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(psicologo_id, pais, modalidad) DO UPDATE SET
                costo_individual = excluded.costo_individual,
                costo_paquete = excluded.costo_paquete,
                sesiones_paquete = excluded.sesiones_paquete,
                moneda = excluded.moneda
        """, (psicologo_id, pais, modalidad, costo_individual, costo_paquete, sesiones_paquete, moneda))
        db.commit()
        return jsonify({'success': 'Tarifa guardada con éxito.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@finanzas_bp.route('/api/admin/country-rates/<int:rate_id>', methods=['DELETE'])
@login_required
def delete_country_rate(rate_id):
    try:
        db = get_db()
        cursor = db.cursor()
        psicologo_id = session.get('user_id')
        cursor.execute("DELETE FROM tarifas_pais WHERE id = ? AND psicologo_id = ?", (rate_id, psicologo_id))
        db.commit()
        return jsonify({'success': 'Tarifa eliminada.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@finanzas_bp.route('/api/admin/country-rates/visibility', methods=['GET', 'POST'])
@login_required
def country_rates_visibility():
    """Lee o actualiza si las tarifas generales por país se muestran públicamente en el perfil del psicólogo."""
    import json
    db = get_db()
    cursor = db.cursor()
    psicologo_id = session.get('user_id')
    try:
        cursor.execute("SELECT configuracion_horarios_visual, pais_ubicacion FROM usuarios WHERE id = ?", (psicologo_id,))
        row = cursor.fetchone()
        cfg = {}
        if row and row['configuracion_horarios_visual']:
            try:
                cfg = json.loads(row['configuracion_horarios_visual'])
            except Exception:
                cfg = {}
        if request.method == 'GET':
            return jsonify({
                'mostrar_tarifas_publicas': bool(cfg.get('mostrar_tarifas_publicas', False)),
                'pais_ubicacion': (row['pais_ubicacion'] if row else '') or ''
            })
        data = request.json or {}
        is_pub = bool(data.get('mostrar_tarifas_publicas', False))
        cfg['mostrar_tarifas_publicas'] = is_pub
        cursor.execute("UPDATE usuarios SET configuracion_horarios_visual = ? WHERE id = ?", (json.dumps(cfg, ensure_ascii=False), psicologo_id))
        db.commit()
        return jsonify({'success': 'Visibilidad de tarifas actualizada.', 'mostrar_tarifas_publicas': is_pub})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
