# -*- coding: utf-8 -*-
"""
Módulo de Evoluciones Clínicas e Historia del Consultante (routes_evoluciones.py)
Encapsula el registro de sesiones terapéuticas (SOAP/Evolución),
ficha resumen del consultante, impresión de historia clínica y ajuste de saldos prepagados.
"""

import os
import json
import sqlite3
import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g, render_template_string

evoluciones_bp = Blueprint('evoluciones', __name__)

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

def get_psicologo_id_filter():
    role = session.get('role')
    user_id = session.get('user_id')
    username = session.get('username', '')
    if (role in ['admin', 'superadmin']) and (username.lower() != 'pamoraro' and user_id != 1):
        return -1
    return user_id if user_id else 1

def ensure_sesiones_columns(cursor):
    try:
        cursor.execute("PRAGMA table_info(sesiones)")
        cols_s = [r[1] for r in cursor.fetchall()]
        if cols_s:
            for col_name, col_type in [
                ('estado', "TEXT DEFAULT 'Realizada'"),
                ('agenda_id', 'INTEGER'),
                ('modalidad', "TEXT DEFAULT 'Online'"),
                ('resumen', 'TEXT'),
                ('resumen_paciente', 'TEXT'),
                ('tareas_asignadas', 'TEXT'),
                ('recursos_entregados', 'TEXT'),
                ('anotaciones_proxima', 'TEXT'),
                ('compromisos_psicologo', 'TEXT'),
                ('diagnostico', 'TEXT'),
                ('test_aplicados', 'TEXT'),
                ('archivo_adjunto', 'TEXT'),
                ('notas_supervision', 'TEXT'),
                ('test_asignacion_id', 'INTEGER'),
                ('examen_mental_id', 'INTEGER'),
                ('compromiso_completado', 'INTEGER DEFAULT 0')
            ]:
                if col_name not in cols_s:
                    try: cursor.execute(f"ALTER TABLE sesiones ADD COLUMN {col_name} {col_type}")
                    except Exception: pass
        cleanup_duplicate_sesiones(cursor)
    except Exception:
        pass

def cleanup_duplicate_sesiones(cursor):
    try:
        # Eliminar sesiones duplicadas asociadas a la misma cita (agenda_id), conservando la primera
        cursor.execute('''
            DELETE FROM sesiones 
            WHERE id NOT IN (
                SELECT MIN(id) 
                FROM sesiones 
                WHERE agenda_id IS NOT NULL 
                GROUP BY agenda_id
            ) AND agenda_id IS NOT NULL
        ''')
        # Eliminar sesiones duplicadas idénticas sin cita creadas por doble clic
        cursor.execute('''
            DELETE FROM sesiones 
            WHERE id NOT IN (
                SELECT MIN(id) 
                FROM sesiones 
                GROUP BY paciente_id, fecha, resumen
            ) AND agenda_id IS NULL AND resumen IS NOT NULL
        ''')
    except Exception:
        pass

# ==========================================
# FICHA RESUMEN Y HISTORIAL DEL CONSULTANTE
# ==========================================

@evoluciones_bp.route('/api/patients/<int:patient_id>/summary', methods=['GET'])
@login_required
def get_patient_summary(patient_id):
    db = get_db()
    cursor = db.cursor()
    ensure_sesiones_columns(cursor)
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        _ecols = [r[1] for r in cursor.fetchall()]
        if 'etiqueta' not in _ecols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
        for _rc in ('representante_nombre', 'representante_parentesco', 'representante_cedula', 'representante_telefono'):
            if _rc not in _ecols:
                cursor.execute(f"ALTER TABLE pacientes ADD COLUMN {_rc} TEXT DEFAULT ''")
        db.commit()
    except Exception:
        pass
    psic_id = get_psicologo_id_filter()
    
    if psic_id is not None:
        cursor.execute("""
            SELECT id, nombres, apellidos, cedula, edad, genero, pronombre, telefono, email, estado,
                   costo_personalizado, moneda_personalizada, costo_paquete_personalizado, sesiones_paquete_personalizado,
                   residencia_actual, pais, ciudad, diagnostico,
                   fecha_nacimiento, lugar_nacimiento, con_quien_reside, estado_civil, nivel_academico, ocupacion,
                   contacto_emergencia_nombre, contacto_emergencia_parentesco,
                   representante_nombre, representante_parentesco, representante_cedula, representante_telefono,
                   motivo_consulta, expectativas, asistencia_previa_psicologo, farmacologia,
                   antecedentes_medicos_personales, antecedentes_medicos_familiares,
                   antecedentes_psicologicos_personales, antecedentes_psicologicos_familiares,
                   pre_entrevista_extra, consentimiento_preentrevista_fecha, consentimiento_preentrevista_json, etiqueta
            FROM pacientes WHERE id = ? AND psicologo_id = ?
        """, (patient_id, psic_id))
    else:
        cursor.execute("""
            SELECT id, nombres, apellidos, cedula, edad, genero, pronombre, telefono, email, estado,
                   costo_personalizado, moneda_personalizada, costo_paquete_personalizado, sesiones_paquete_personalizado,
                   residencia_actual, pais, ciudad, diagnostico,
                   fecha_nacimiento, lugar_nacimiento, con_quien_reside, estado_civil, nivel_academico, ocupacion,
                   contacto_emergencia_nombre, contacto_emergencia_parentesco,
                   representante_nombre, representante_parentesco, representante_cedula, representante_telefono,
                   motivo_consulta, expectativas, asistencia_previa_psicologo, farmacologia,
                   antecedentes_medicos_personales, antecedentes_medicos_familiares,
                   antecedentes_psicologicos_personales, antecedentes_psicologicos_familiares,
                   pre_entrevista_extra, consentimiento_preentrevista_fecha, consentimiento_preentrevista_json, etiqueta
            FROM pacientes WHERE id = ?
        """, (patient_id,))
    patient = cursor.fetchone()
    if not patient:
        return jsonify({'error': 'Paciente no encontrado'}), 404
        
    try:
        from routes_finanzas import auto_settle_patient_debts
        auto_settle_patient_debts(db, patient_id)
    except Exception: pass
        
    cursor.execute("""
        SELECT id, fecha, modalidad, resumen, resumen_paciente, tareas_asignadas, anotaciones_proxima, compromisos_psicologo 
        FROM sesiones 
        WHERE paciente_id = ? 
        ORDER BY fecha DESC, id DESC LIMIT 50
    """, (patient_id,))
    session_rows = cursor.fetchall()
    
    cursor.execute("""
        SELECT 
            SUM(CASE WHEN estado_pago IN ('Paga', 'Cancelada sin aviso - Paga') THEN cantidad_sesiones ELSE 0 END) as pagas,
            SUM(CASE WHEN estado_pago IN ('Pendiente', 'Cancelada sin aviso') AND COALESCE(monto, 0) > 0 THEN cantidad_sesiones ELSE 0 END) as pendientes,
            SUM(CASE WHEN estado_pago = 'Prepagada' AND control_uso = 'No consumida' THEN cantidad_sesiones ELSE 0 END) as prepagadas_no_consumidas,
            SUM(CASE WHEN (estado_pago = 'Prepagada' AND control_uso = 'Consumida') OR (estado_pago = 'Paga' AND control_uso = 'Consumida') THEN cantidad_sesiones ELSE 0 END) as prepagadas_consumidas
        FROM agenda_finanzas 
        WHERE paciente_id = ?
    """, (patient_id,))
    finance_stats = cursor.fetchone()
    
    cursor.execute("""
        SELECT moneda, SUM(monto) as total
        FROM agenda_finanzas
        WHERE paciente_id = ? AND estado_pago IN ('Pendiente', 'Cancelada sin aviso') AND COALESCE(monto, 0) > 0
        GROUP BY moneda
    """, (patient_id,))
    deuda_monto_rows = cursor.fetchall()
    deuda_monto_str = ""
    for r in deuda_monto_rows:
        if r['total'] and r['total'] > 0:
            if deuda_monto_str:
                deuda_monto_str += " + "
            deuda_monto_str += f"{r['total']:,.2f} {r['moneda'] or 'USD'}"
    if not deuda_monto_str:
        deuda_monto_str = "0.00 USD"

    cursor.execute("""
        SELECT id, fecha, tipo_consulta, monto, moneda, estado_pago
        FROM agenda_finanzas
        WHERE paciente_id = ? AND estado_pago IN ('Pendiente', 'Cancelada sin aviso') AND COALESCE(monto, 0) > 0
        ORDER BY fecha DESC, id DESC
    """, (patient_id,))
    deudas_detalle = [dict(row) for row in cursor.fetchall()]
    
    cursor.execute("""
        SELECT estado, COUNT(id) as cnt
        FROM sesiones
        WHERE paciente_id = ?
        GROUP BY estado
    """, (patient_id,))
    session_counts_raw = cursor.fetchall()
    session_counts = {'Realizada': 0, 'Cancelada': 0, 'Reprogramada': 0, 'Agendada': 0}
    for row in session_counts_raw:
        if row['estado'] in session_counts:
            session_counts[row['estado']] = row['cnt']

    patient_dict = dict(patient)
    from app import decrypt_clinical_text
    for k in ['diagnostico', 'antecedentes_medicos_personales', 'antecedentes_psicologicos_personales']:
        if k in patient_dict and patient_dict[k]:
            patient_dict[k] = decrypt_clinical_text(patient_dict[k])
            
    previous_sessions = []
    for s_row in session_rows:
        s_dict = dict(s_row)
        for k in ['resumen', 'resumen_paciente', 'tareas_asignadas', 'anotaciones_proxima', 'compromisos_psicologo']:
            if k in s_dict and s_dict[k]:
                s_dict[k] = decrypt_clinical_text(s_dict[k])
        previous_sessions.append(s_dict)
        
    last_session_dict = previous_sessions[0] if previous_sessions else None

    summary = {
        'patient': patient_dict,
        'last_session': last_session_dict,
        'previous_sessions': previous_sessions,
        'finance': {
            'pagas': finance_stats['pagas'] or 0,
            'pendientes': finance_stats['pendientes'] or 0,
            'prepagadas_no_consumidas': finance_stats['prepagadas_no_consumidas'] or 0,
            'prepagadas_consumidas': finance_stats['prepagadas_consumidas'] or 0,
            'deuda_monto_str': deuda_monto_str,
            'deudas_detalle': deudas_detalle
        },
        'session_counts': session_counts
    }
    return jsonify(summary)

@evoluciones_bp.route('/api/patients/<int:patient_id>/adjust-prepay-balance', methods=['POST'])
@login_required
def adjust_patient_prepay_balance(patient_id):
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter()
    
    if psic_id is not None:
        cursor.execute("SELECT id FROM pacientes WHERE id = ? AND psicologo_id = ?", (patient_id, psic_id))
    else:
        cursor.execute("SELECT id FROM pacientes WHERE id = ?", (patient_id,))
    if not cursor.fetchone():
        return jsonify({'error': 'Paciente no encontrado'}), 404
        
    data = request.json or {}
    nueva_cantidad = data.get('cantidad_disponible')
    if nueva_cantidad is None or not isinstance(nueva_cantidad, int) or nueva_cantidad < 0:
        return jsonify({'error': 'Debes ingresar un número entero válido (>= 0)'}), 400

    cursor.execute("""
        SELECT SUM(cantidad_sesiones) FROM agenda_finanzas 
        WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
    """, (patient_id,))
    actual_sum = cursor.fetchone()[0] or 0

    if nueva_cantidad == actual_sum:
        return jsonify({'success': True, 'nueva_cantidad': nueva_cantidad, 'message': 'El saldo ya es igual al valor indicado.'})

    if nueva_cantidad < actual_sum:
        diff = actual_sum - nueva_cantidad
        cursor.execute("""
            SELECT id, cantidad_sesiones, control_uso FROM agenda_finanzas
            WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
            ORDER BY id ASC
        """, (patient_id,))
        rows = cursor.fetchall()
        for r in rows:
            if diff <= 0:
                break
            r_cant = r['cantidad_sesiones'] or 1
            if r_cant <= diff:
                cursor.execute("UPDATE agenda_finanzas SET control_uso = 'Consumida' WHERE id = ?", (r['id'],))
                diff -= r_cant
            else:
                nuevas_ses = r_cant - diff
                cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = ? WHERE id = ?", (nuevas_ses, r['id']))
                diff = 0
    else:
        diff = nueva_cantidad - actual_sum
        cursor.execute("""
            SELECT id, cantidad_sesiones FROM agenda_finanzas
            WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
            ORDER BY id DESC LIMIT 1
        """, (patient_id,))
        last_prep = cursor.fetchone()
        if last_prep:
            cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = cantidad_sesiones + ? WHERE id = ?", (diff, last_prep['id']))
        else:
            now_date = datetime.datetime.now().strftime('%Y-%m-%d')
            cursor.execute("""
                INSERT INTO agenda_finanzas (paciente_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago, control_uso, cantidad_sesiones, referencia)
                VALUES (?, ?, '00:00', 'Prepago', 0.0, 'USD', 'Prepagada', 'No consumida', ?, 'Ajuste manual de saldo')
            """, (patient_id, now_date, diff))

    db.commit()
    try:
        from app import sync_patient_to_firebase
        sync_patient_to_firebase(patient_id)
    except Exception as s_err:
        print(f"Error sincronizando prepago a Firebase: {s_err}")
    return jsonify({'success': True, 'nueva_cantidad': nueva_cantidad, 'message': f'Saldo de consultas prepagadas ajustado exitosamente a {nueva_cantidad}.'})

# --- ENDPOINTS DE GESTIÓN DE SESIONES / EVOLUCIONES ---

def _apply_session_finance_liquidation(cursor, agenda_id, paciente_id, fecha, modalidad, tipo_liq, raw_monto, moneda, metodo_pago, referencia, fecha_pago, user_id=None):
    try:
        monto = float(str(raw_monto).replace(',', '.')) if raw_monto is not None else 0.0
    except Exception:
        monto = 0.0

    moneda = moneda or 'USD'
    metodo_pago = metodo_pago or ''
    referencia = referencia or ''
    fecha_pago = fecha_pago or fecha
    fecha_liq = fecha_pago or fecha or datetime.datetime.now().strftime('%Y-%m-%d')

    # Normalizar valores de tipo_liq
    is_paga = tipo_liq in ['Cobrar ahora', 'Paga', 'Marcar como pagada en esta fecha', 'Pagada']
    is_exonerar = tipo_liq in ['Exonerar', 'Exonerada', 'Exonerar pago', 'Exonerar pago (Gratuita / Histórica)', 'Exonerar pago (Gratuita)']
    is_prepago = tipo_liq in ['Descontar prepago', 'Prepagada', 'Descontar de saldo prepagado', 'Ya prepagada en paquete', 'Vincular paquete fraccionado']
    is_cancelada_paga = tipo_liq in ['Cancelada sin aviso - Paga']
    is_cancelada_sin_aviso = tipo_liq in ['Cancelada sin aviso']

    if is_exonerar:
        monto = 0.0
        metodo_pago = metodo_pago or 'Exonerada'
        referencia = referencia or 'Exonerada / Gratuita'

    if is_prepago:
        metodo_pago = metodo_pago or 'Descontado de Prepago'
        referencia = referencia or 'Prepago consumido'

    if agenda_id:
        if is_paga or is_exonerar:
            cursor.execute("""
                UPDATE agenda_finanzas 
                SET estado_pago = 'Paga', control_uso = 'Consumida', monto = ?, moneda = ?, metodo_pago = ?, referencia = ?, fecha_pago = ?, fecha_liquidacion = ?
                WHERE id = ?
            """, (monto, moneda, metodo_pago, referencia, fecha_pago, fecha_liq, agenda_id))
        elif is_prepago:
            cursor.execute("SELECT estado_pago, control_uso, metodo_pago FROM agenda_finanzas WHERE id = ?", (agenda_id,))
            orig_state = cursor.fetchone()
            
            # Verificar si esta cita YA consumió saldo de prepago previamente
            already_deducted = False
            if orig_state:
                orig_ep = orig_state['estado_pago'] or ''
                orig_ctrl = orig_state['control_uso'] or ''
                orig_met = orig_state['metodo_pago'] or ''
                if orig_met == 'Descontado de Prepago' or (orig_ep == 'Prepagada' and orig_ctrl == 'Consumida'):
                    already_deducted = True
            
            cursor.execute("""
                UPDATE agenda_finanzas 
                SET estado_pago = 'Prepagada', control_uso = 'Consumida', metodo_pago = ?, referencia = ?, fecha_liquidacion = ?
                WHERE id = ?
            """, (metodo_pago, referencia, fecha_liq, agenda_id))
            
            if not already_deducted:
                cursor.execute("""
                    SELECT id, cantidad_sesiones FROM agenda_finanzas 
                    WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida' AND id != ?
                    ORDER BY fecha ASC, id ASC LIMIT 1
                """, (paciente_id, agenda_id))
                pkg = cursor.fetchone()
                if pkg:
                    cant = pkg['cantidad_sesiones'] or 1
                    if cant > 1:
                        cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = ? WHERE id = ?", (cant - 1, pkg['id']))
                    else:
                        cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = 0, control_uso = 'Consumida' WHERE id = ?", (pkg['id'],))
        elif is_cancelada_paga:
            cursor.execute("""
                UPDATE agenda_finanzas 
                SET estado_pago = 'Cancelada sin aviso - Paga', control_uso = 'Consumida', monto = ?, moneda = ?, metodo_pago = ?, referencia = ?, fecha_pago = ?, fecha_liquidacion = ?
                WHERE id = ?
            """, (monto, moneda, metodo_pago, referencia, fecha_pago, fecha_liq, agenda_id))
        elif is_cancelada_sin_aviso:
            cursor.execute("""
                UPDATE agenda_finanzas 
                SET estado_pago = 'Cancelada sin aviso', control_uso = 'Consumida', monto = ?, moneda = ?
                WHERE id = ?
            """, (monto, moneda, agenda_id))
        else:
            # Dejar pendiente
            cursor.execute("""
                UPDATE agenda_finanzas 
                SET estado_pago = 'Pendiente', control_uso = 'Consumida', monto = ?, moneda = ?
                WHERE id = ?
            """, (monto, moneda, agenda_id))
        return agenda_id
    else:
        estado_pago = 'Pendiente'
        if is_paga or is_exonerar:
            estado_pago = 'Paga'
        elif is_prepago:
            estado_pago = 'Prepagada'
        elif is_cancelada_paga:
            estado_pago = 'Cancelada sin aviso - Paga'
        elif is_cancelada_sin_aviso:
            estado_pago = 'Cancelada sin aviso'

        cursor.execute("""
            INSERT INTO agenda_finanzas (
                paciente_id, creado_por_user_id, fecha, hora, tipo_consulta, monto, moneda, estado_pago,
                metodo_pago, referencia, fecha_pago, fecha_liquidacion, confirmada, control_uso
            ) VALUES (?, ?, ?, '00:00', ?, ?, ?, ?, ?, ?, ?, ?, 1, 'Consumida')
        """, (paciente_id, user_id or 1, fecha, modalidad, monto, moneda, estado_pago, metodo_pago, referencia, fecha_pago, fecha_liq))
        new_agenda_id = cursor.lastrowid
        
        if estado_pago == 'Prepagada':
            cursor.execute("""
                SELECT id, cantidad_sesiones FROM agenda_finanzas 
                WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida' AND id != ?
                ORDER BY fecha ASC, id ASC LIMIT 1
            """, (paciente_id, new_agenda_id))
            pkg = cursor.fetchone()
            if pkg:
                cant = pkg['cantidad_sesiones'] or 1
                if cant > 1:
                    cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = ? WHERE id = ?", (cant - 1, pkg['id']))
                else:
                    cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = 0, control_uso = 'Consumida' WHERE id = ?", (pkg['id'],))
        return new_agenda_id

@evoluciones_bp.route('/api/sessions', methods=['GET', 'POST'])
@login_required
def manage_sessions():
    db = get_db()
    cursor = db.cursor()
    ensure_sesiones_columns(cursor)
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        if 'etiqueta' not in [r[1] for r in cursor.fetchall()]:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
            db.commit()
    except Exception:
        pass
    try:
        from routes_parejas import ensure_parejas_schema
        ensure_parejas_schema(cursor, db)
    except Exception:
        pass
    psic_id = get_psicologo_id_filter()
    from app import decrypt_clinical_text, encrypt_clinical_text, sync_patient_to_firebase

    if request.method == 'GET':
        patient_id = request.args.get('patient_id')
        if patient_id:
            if psic_id is not None:
                cursor.execute("""
                    SELECT s.*, p.etiqueta as paciente_etiqueta, pr.nombre_pareja
                    FROM sesiones s 
                    JOIN pacientes p ON s.paciente_id = p.id 
                    LEFT JOIN parejas pr ON s.pareja_id = pr.id
                    WHERE (
                        (s.paciente_id = ? AND (s.pareja_id IS NULL OR s.pareja_id = 0))
                        OR (s.pareja_id IS NOT NULL AND (pr.paciente_1_id = ? OR pr.paciente_2_id = ?))
                    ) AND p.psicologo_id = ? 
                    ORDER BY s.fecha DESC, s.id DESC
                """, (patient_id, patient_id, patient_id, psic_id))
            else:
                cursor.execute("""
                    SELECT s.*, p.etiqueta as paciente_etiqueta, pr.nombre_pareja
                    FROM sesiones s
                    LEFT JOIN pacientes p ON s.paciente_id = p.id
                    LEFT JOIN parejas pr ON s.pareja_id = pr.id
                    WHERE (s.paciente_id = ? AND (s.pareja_id IS NULL OR s.pareja_id = 0))
                       OR (s.pareja_id IS NOT NULL AND (pr.paciente_1_id = ? OR pr.paciente_2_id = ?))
                    ORDER BY s.fecha DESC, s.id DESC
                """, (patient_id, patient_id, patient_id))
        else:
            if psic_id is not None:
                cursor.execute("""
                    SELECT s.*, p.nombres, p.apellidos, p.etiqueta as paciente_etiqueta, pr.nombre_pareja
                    FROM sesiones s 
                    JOIN pacientes p ON s.paciente_id = p.id 
                    LEFT JOIN parejas pr ON s.pareja_id = pr.id
                    WHERE p.psicologo_id = ?
                    ORDER BY s.fecha DESC, s.id DESC
                """, (psic_id,))
            else:
                cursor.execute("""
                    SELECT s.*, p.nombres, p.apellidos, p.etiqueta as paciente_etiqueta, pr.nombre_pareja
                    FROM sesiones s 
                    JOIN pacientes p ON s.paciente_id = p.id 
                    LEFT JOIN parejas pr ON s.pareja_id = pr.id
                    ORDER BY s.fecha DESC, s.id DESC
                """)
            
        raw_sessions = [dict(row) for row in cursor.fetchall()]
        sessions = []
        for s in raw_sessions:
            s['resumen'] = decrypt_clinical_text(s.get('resumen'))
            s['resumen_paciente'] = decrypt_clinical_text(s.get('resumen_paciente'))
            s['anotaciones_proxima'] = decrypt_clinical_text(s.get('anotaciones_proxima'))
            s['compromisos_psicologo'] = decrypt_clinical_text(s.get('compromisos_psicologo'))
            s['diagnostico'] = decrypt_clinical_text(s.get('diagnostico'))
            s['test_aplicados'] = decrypt_clinical_text(s.get('test_aplicados'))
            sessions.append(s)
        return jsonify(sessions)

    # --- CREAR NUEVA EVOLUCIÓN CLÍNICA (POST) ---
    acting_user_id = session.get('user_id')
    from routes_admin import is_user_subscription_expired
    if is_user_subscription_expired(cursor, acting_user_id):
        return jsonify({'error': 'Tu suscripción o período de prueba ha finalizado. Tu cuenta se encuentra en modo solo lectura (consulta y descarga). No es posible crear nuevas evoluciones.'}), 403

    data = request.json or {}
    try:
        paciente_id = data.get('paciente_id')
        agenda_id = data.get('agenda_id')
        raw_pareja_id = data.get('pareja_id')
        pareja_id = None
        if raw_pareja_id not in (None, '', 'null', 0, '0'):
            try:
                pareja_id = int(raw_pareja_id)
            except (TypeError, ValueError):
                pareja_id = None
        if not pareja_id and agenda_id:
            try:
                cursor.execute("SELECT pareja_id FROM agenda_finanzas WHERE id = ?", (agenda_id,))
                ag_p = cursor.fetchone()
                if ag_p and ag_p['pareja_id']:
                    pareja_id = int(ag_p['pareja_id'])
            except Exception:
                pass
        if pareja_id and not paciente_id:
            cursor.execute("SELECT paciente_1_id FROM parejas WHERE id = ?", (pareja_id,))
            pr_p = cursor.fetchone()
            if pr_p:
                paciente_id = pr_p['paciente_1_id']
        if not paciente_id:
            return jsonify({'error': 'Debe seleccionar un consultante o pareja para guardar la evolución.'}), 400
        fecha = data.get('fecha') or datetime.datetime.now().strftime('%Y-%m-%d')
        modalidad = data.get('modalidad', 'Online')
        estado = data.get('estado', 'Realizada')

        # Protección estricta contra envíos concurrentes / doble clic:
        if agenda_id:
            cursor.execute("SELECT id FROM sesiones WHERE agenda_id = ?", (agenda_id,))
            existing_s = cursor.fetchone()
            if existing_s:
                return jsonify({'success': 'Evolución clínica ya registrada previamente.', 'session_id': existing_s['id'], 'duplicate_prevented': True}), 200

        resumen = encrypt_clinical_text(data.get('resumen'))
        resumen_paciente = encrypt_clinical_text(data.get('resumen_paciente'))

        # Si no tiene agenda_id, verificar si se insertó exactamente lo mismo hace instantes
        cursor.execute('''
            SELECT id FROM sesiones 
            WHERE paciente_id = ? AND fecha = ? AND resumen = ?
            ORDER BY id DESC LIMIT 1
        ''', (paciente_id, fecha, resumen))
        existing_dup = cursor.fetchone()
        if existing_dup:
            return jsonify({'success': 'Evolución clínica ya registrada exitosamente.', 'session_id': existing_dup['id'], 'duplicate_prevented': True}), 200
        tareas_asignadas = data.get('tareas_asignadas', '')
        recursos_entregados = data.get('recursos_entregados', '')
        anotaciones_proxima = encrypt_clinical_text(data.get('anotaciones_proxima'))
        compromisos_psicologo = encrypt_clinical_text(data.get('compromisos_psicologo'))
        diagnostico = encrypt_clinical_text(data.get('diagnostico'))
        test_aplicados = encrypt_clinical_text(data.get('test_aplicados'))
        archivo_adjunto = data.get('archivo_adjunto', '')
        examen_mental_id = data.get('examen_mental_id')

        cursor.execute("""
            INSERT INTO sesiones (
                paciente_id, agenda_id, fecha, modalidad, estado,
                resumen, resumen_paciente, tareas_asignadas, recursos_entregados,
                anotaciones_proxima, compromisos_psicologo, diagnostico, test_aplicados, archivo_adjunto,
                examen_mental_id, pareja_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            paciente_id, agenda_id, fecha, modalidad, estado,
            resumen, resumen_paciente, tareas_asignadas, recursos_entregados,
            anotaciones_proxima, compromisos_psicologo, diagnostico, test_aplicados, archivo_adjunto,
            examen_mental_id, pareja_id
        ))
        session_id = cursor.lastrowid
        # Comprometer inmediatamente la evolución clínica para blindarla contra cualquier error posterior
        db.commit()

        # Operaciones auxiliares financieras y sincronizaciones (aisladas para no revertir la nota clínica)
        try:
            tipo_liq = data.get('tipo_liquidacion')
            if tipo_liq:
                linked_agenda_id = _apply_session_finance_liquidation(
                    cursor=cursor,
                    agenda_id=agenda_id,
                    paciente_id=paciente_id,
                    fecha=fecha,
                    modalidad=modalidad,
                    tipo_liq=tipo_liq,
                    raw_monto=data.get('monto', 0.0),
                    moneda=data.get('moneda', 'USD'),
                    metodo_pago=data.get('metodo_pago', ''),
                    referencia=data.get('referencia', ''),
                    fecha_pago=data.get('fecha_pago'),
                    user_id=session.get('user_id')
                )
                if not agenda_id and linked_agenda_id:
                    cursor.execute("UPDATE sesiones SET agenda_id = ? WHERE id = ?", (linked_agenda_id, session_id))
            elif agenda_id and estado in ['Cancelada con aviso', 'Reprogramada']:
                cursor.execute("UPDATE agenda_finanzas SET estado_pago = ? WHERE id = ?", (estado, agenda_id))
            db.commit()
        except Exception as fin_err:
            print(f"[AVISO] Error al procesar finanzas de sesión #{session_id}: {fin_err}", flush=True)

        try:
            from routes_finanzas import auto_settle_patient_debts
            auto_settle_patient_debts(db, paciente_id)
            db.commit()
        except Exception as debt_err:
            print(f"[AVISO] Error al auto-saldar deudas de paciente #{paciente_id}: {debt_err}", flush=True)

        try:
            sync_patient_to_firebase(paciente_id)
        except Exception as _fb_err:
            print(f"[AVISO] Sincronización a Firebase de paciente #{paciente_id}: {_fb_err}", flush=True)

        return jsonify({'success': 'Evolución clínica registrada exitosamente.', 'session_id': session_id}), 201

    except Exception as e:
        db.rollback()
        print(f"Error crítico al guardar evolución clínica: {e}", flush=True)
        return jsonify({'error': f'Error al guardar evolución clínica: {str(e)}'}), 500

@evoluciones_bp.route('/api/sessions/<int:session_id>', methods=['GET', 'PUT'])
@login_required
def update_session_detail(session_id):
    db = get_db()
    cursor = db.cursor()
    ensure_sesiones_columns(cursor)
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        if 'etiqueta' not in [r[1] for r in cursor.fetchall()]:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
            db.commit()
    except Exception:
        pass
    from app import decrypt_clinical_text, encrypt_clinical_text
    
    if request.method == 'GET':
        cursor.execute("SELECT * FROM sesiones WHERE id = ?", (session_id,))
        ses = cursor.fetchone()
        if not ses:
            return jsonify({'error': 'Evolución no encontrada.'}), 404
        s_dict = dict(ses)
        s_dict['resumen'] = decrypt_clinical_text(s_dict.get('resumen'))
        s_dict['resumen_paciente'] = decrypt_clinical_text(s_dict.get('resumen_paciente'))
        s_dict['anotaciones_proxima'] = decrypt_clinical_text(s_dict.get('anotaciones_proxima'))
        s_dict['compromisos_psicologo'] = decrypt_clinical_text(s_dict.get('compromisos_psicologo'))
        s_dict['diagnostico'] = decrypt_clinical_text(s_dict.get('diagnostico'))
        s_dict['test_aplicados'] = decrypt_clinical_text(s_dict.get('test_aplicados'))
        return jsonify(s_dict)
        
    data = request.json or {}
    try:
        cursor.execute("SELECT * FROM sesiones WHERE id = ?", (session_id,))
        ses = cursor.fetchone()
        if not ses:
            return jsonify({'error': 'Evolución no encontrada.'}), 404
            
        estado = data.get('estado', ses['estado'])
        resumen = encrypt_clinical_text(data.get('resumen')) if 'resumen' in data else ses['resumen']
        resumen_paciente = encrypt_clinical_text(data.get('resumen_paciente')) if 'resumen_paciente' in data else ses['resumen_paciente']
        tareas_asignadas = data.get('tareas_asignadas') if 'tareas_asignadas' in data else ses['tareas_asignadas']
        recursos_entregados = data.get('recursos_entregados') if 'recursos_entregados' in data else ses['recursos_entregados']
        anotaciones_proxima = encrypt_clinical_text(data.get('anotaciones_proxima')) if 'anotaciones_proxima' in data else ses['anotaciones_proxima']
        compromisos_psicologo = encrypt_clinical_text(data.get('compromisos_psicologo')) if 'compromisos_psicologo' in data else ses['compromisos_psicologo']
        diagnostico = encrypt_clinical_text(data.get('diagnostico')) if 'diagnostico' in data else ses['diagnostico']
        test_aplicados = encrypt_clinical_text(data.get('test_aplicados')) if 'test_aplicados' in data else ses['test_aplicados']
        archivo_adjunto = data.get('archivo_adjunto') if 'archivo_adjunto' in data else ses['archivo_adjunto']
        examen_mental_id = data.get('examen_mental_id', ses['examen_mental_id'] if 'examen_mental_id' in ses.keys() else None)
        
        modalidad = data.get('modalidad', ses['modalidad'])
        fecha = data.get('fecha', ses['fecha'])
        patient_id = data.get('paciente_id', ses['paciente_id'])
        
        cursor.execute("""
            UPDATE sesiones 
            SET estado = ?, resumen = ?, resumen_paciente = ?, tareas_asignadas = ?, recursos_entregados = ?, anotaciones_proxima = ?, compromisos_psicologo = ?,
                diagnostico = ?, test_aplicados = ?, archivo_adjunto = ?, modalidad = ?, fecha = ?, paciente_id = ?,
                examen_mental_id = ?
            WHERE id = ?
        """, (estado, resumen, resumen_paciente, tareas_asignadas, recursos_entregados, anotaciones_proxima, compromisos_psicologo, diagnostico, test_aplicados, archivo_adjunto, modalidad, fecha, patient_id, examen_mental_id, session_id))
        db.commit()

        # Actualizar finanzas vinculadas (aislado para no revertir la edición clínica)
        try:
            tipo_liq = data.get('tipo_liquidacion')
            if tipo_liq:
                target_agenda_id = ses['agenda_id'] or data.get('agenda_id')
                linked_agenda_id = _apply_session_finance_liquidation(
                    cursor=cursor,
                    agenda_id=target_agenda_id,
                    paciente_id=patient_id,
                    fecha=fecha,
                    modalidad=modalidad,
                    tipo_liq=tipo_liq,
                    raw_monto=data.get('monto', 0.0),
                    moneda=data.get('moneda', 'USD'),
                    metodo_pago=data.get('metodo_pago', ''),
                    referencia=data.get('referencia', ''),
                    fecha_pago=data.get('fecha_pago'),
                    user_id=session.get('user_id')
                )
                if not target_agenda_id and linked_agenda_id:
                    cursor.execute("UPDATE sesiones SET agenda_id = ? WHERE id = ?", (linked_agenda_id, session_id))
            elif ses['agenda_id'] and estado in ['Cancelada con aviso', 'Reprogramada']:
                cursor.execute("UPDATE agenda_finanzas SET estado_pago = ? WHERE id = ?", (estado, ses['agenda_id']))
            db.commit()
        except Exception as fin_err:
            print(f"[AVISO] Error al actualizar finanzas de sesión #{session_id}: {fin_err}", flush=True)

        try:
            from routes_finanzas import auto_settle_patient_debts
            auto_settle_patient_debts(db, patient_id)
            db.commit()
        except Exception:
            pass

        return jsonify({'success': 'Evolución actualizada con éxito.'})
    except Exception as e:
        db.rollback()
        print(f"Error crítico al actualizar evolución #{session_id}: {e}", flush=True)
        return jsonify({'error': f'Error al actualizar evolución: {str(e)}'}), 500

@evoluciones_bp.route('/api/sessions/<int:session_id>', methods=['DELETE'])
@login_required
def delete_session_detail(session_id):
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("SELECT * FROM sesiones WHERE id = ?", (session_id,))
        ses_raw = cursor.fetchone()
        if not ses_raw:
            return jsonify({'error': 'Evolución no encontrada.'}), 404
        ses = dict(ses_raw)
            
        agenda_id = ses.get('agenda_id')
        patient_id = ses.get('paciente_id')
        ses_estado = str(ses.get('estado') or '').strip().lower()
        
        if agenda_id:
            cursor.execute("SELECT id, estado_pago, metodo_pago, fecha, confirmada FROM agenda_finanzas WHERE id = ?", (agenda_id,))
            af_raw = cursor.fetchone()
            if af_raw:
                af_row = dict(af_raw)
                af_estado = str(af_row.get('estado_pago') or '').strip().lower()
                
                # REGLA CRÍTICA:
                # Si la sesión eliminada era una nota de cancelación (auto-cancelada o cancelada por paciente/terapeuta)
                # o la cita en agenda_finanzas ya estaba cancelada/reprogramada:
                # ¡NUNCA REVERTIRLA A 'Agendada'! Revertirla a 'Agendada' resucita la cita y el cron automático
                # de citas vencidas la vuelve a cancelar enviando un WhatsApp al paciente y re-creando la evolución.
                es_cancelada = ('cancelad' in ses_estado) or ('cancelad' in af_estado) or (af_estado == 'reprogramada')
                
                if es_cancelada:
                    # Dejar la cita en su estado cancelado legítimo; solo se elimina la nota clínica de sesiones
                    pass
                else:
                    # Si fue pagada mediante prepago, restaurar el cupo al paquete
                    if af_row['estado_pago'] == 'Prepagada' or af_row['metodo_pago'] == 'Descontado de Prepago':
                        cursor.execute("""
                            SELECT id FROM agenda_finanzas 
                            WHERE paciente_id = ? AND estado_pago = 'Prepagada' AND control_uso = 'No consumida'
                            ORDER BY id DESC LIMIT 1
                        """, (patient_id,))
                        pkg = cursor.fetchone()
                        if pkg:
                            cursor.execute("UPDATE agenda_finanzas SET cantidad_sesiones = cantidad_sesiones + 1 WHERE id = ?", (pkg['id'],))
                    
                    from datetime import datetime
                    today_str = datetime.now().strftime("%Y-%m-%d")
                    # Si la fecha de la cita ya ocurrió en el pasado, NO dejarla como 'Agendada' no confirmada
                    # para evitar que el cron de auto-cancelación la detecte como expirada y le mande mensajes al consultante.
                    if af_row['fecha'] and af_row['fecha'] < today_str:
                        cursor.execute("""
                            UPDATE agenda_finanzas 
                            SET estado_pago = 'Pendiente', confirmada = 1, control_uso = 'No consumida', monto = 0.0, metodo_pago = NULL, fecha_pago = NULL
                            WHERE id = ?
                        """, (agenda_id,))
                    else:
                        cursor.execute("""
                            UPDATE agenda_finanzas 
                            SET estado_pago = 'Agendada', control_uso = 'No consumida', monto = 0.0, metodo_pago = NULL, referencia = NULL, fecha_pago = NULL
                            WHERE id = ?
                        """, (agenda_id,))
            
        cursor.execute("DELETE FROM sesiones WHERE id = ?", (session_id,))
        db.commit()
        
        try:
            from app import sync_patient_to_firebase, FIREBASE_DB_URL
            import requests
            import threading
            def _bg_firebase_cleanup():
                try:
                    if patient_id and session_id:
                        requests.delete(f"{FIREBASE_DB_URL}/pacientes/{patient_id}/diario/{session_id}.json", timeout=3.0)
                except Exception:
                    pass
                sync_patient_to_firebase(patient_id)
            threading.Thread(target=_bg_firebase_cleanup, daemon=True).start()
        except Exception: pass
        
        return jsonify({'success': 'Evolución eliminada con éxito.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al eliminar evolución: {str(e)}'}), 500

@evoluciones_bp.route('/api/sessions/<int:session_id>/remove-attachment', methods=['POST'])
@login_required
def remove_session_attachment(session_id):
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("UPDATE sesiones SET archivo_adjunto = NULL WHERE id = ?", (session_id,))
        db.commit()
        return jsonify({'success': 'Archivo adjunto eliminado con éxito de la evolución.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ==============================================================================
# MIS TAREAS DEL TERAPEUTA (Compromisos adquiridos en evoluciones clínicas)
# ==============================================================================

@evoluciones_bp.route('/api/therapist/tasks', methods=['GET'])
@login_required
def get_therapist_tasks():
    db = get_db()
    cursor = db.cursor()
    ensure_sesiones_columns(cursor)
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        if 'etiqueta' not in [r[1] for r in cursor.fetchall()]:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
            db.commit()
    except Exception:
        pass
    psic_id = get_psicologo_id_filter()
    from app import decrypt_clinical_text
    
    try:
        if psic_id is not None and psic_id != -1:
            cursor.execute("""
                SELECT s.id as session_id, s.paciente_id, s.fecha, s.modalidad, s.compromisos_psicologo,
                       COALESCE(s.compromiso_completado, 0) as compromiso_completado,
                       p.nombres, p.apellidos
                FROM sesiones s
                JOIN pacientes p ON s.paciente_id = p.id
                WHERE p.psicologo_id = ? AND s.compromisos_psicologo IS NOT NULL AND TRIM(s.compromisos_psicologo) != ''
                ORDER BY s.fecha DESC, s.id DESC
            """, (psic_id,))
        else:
            cursor.execute("""
                SELECT s.id as session_id, s.paciente_id, s.fecha, s.modalidad, s.compromisos_psicologo,
                       COALESCE(s.compromiso_completado, 0) as compromiso_completado,
                       p.nombres, p.apellidos
                FROM sesiones s
                JOIN pacientes p ON s.paciente_id = p.id
                WHERE s.compromisos_psicologo IS NOT NULL AND TRIM(s.compromisos_psicologo) != ''
                ORDER BY s.fecha DESC, s.id DESC
            """)
        
        rows = cursor.fetchall()
        tasks = []
        for r in rows:
            row_dict = dict(r)
            decrypted = decrypt_clinical_text(row_dict.get('compromisos_psicologo'))
            if decrypted and decrypted.strip():
                row_dict['compromisos_psicologo'] = decrypted.strip()
                tasks.append(row_dict)
                
        return jsonify({'tasks': tasks})
    except Exception as e:
        return jsonify({'error': f'Error al obtener tareas del terapeuta: {str(e)}'}), 500


@evoluciones_bp.route('/api/therapist/tasks/<int:session_id>/toggle', methods=['POST'])
@login_required
def toggle_therapist_task(session_id):
    db = get_db()
    cursor = db.cursor()
    ensure_sesiones_columns(cursor)
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        if 'etiqueta' not in [r[1] for r in cursor.fetchall()]:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
            db.commit()
    except Exception:
        pass
    psic_id = get_psicologo_id_filter()
    
    try:
        if psic_id is not None and psic_id != -1:
            cursor.execute("""
                SELECT s.id, COALESCE(s.compromiso_completado, 0) as completado
                FROM sesiones s
                JOIN pacientes p ON s.paciente_id = p.id
                WHERE s.id = ? AND p.psicologo_id = ?
            """, (session_id, psic_id))
        else:
            cursor.execute("""
                SELECT s.id, COALESCE(s.compromiso_completado, 0) as completado
                FROM sesiones s
                WHERE s.id = ?
            """, (session_id,))
        
        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Evolución no encontrada o sin permisos.'}), 404
            
        current_status = row['completado']
        data = request.get_json(silent=True) or {}
        if 'completado' in data:
            new_status = 1 if data['completado'] else 0
        else:
            new_status = 0 if current_status == 1 else 1
            
        cursor.execute("UPDATE sesiones SET compromiso_completado = ? WHERE id = ?", (new_status, session_id))
        db.commit()
        
        return jsonify({'success': True, 'session_id': session_id, 'compromiso_completado': new_status})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al actualizar tarea del terapeuta: {str(e)}'}), 500
