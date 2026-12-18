# -*- coding: utf-8 -*-
"""
Módulo de Tests Psicológicos y Baterías Psicométricas (routes_tests.py)
Encapsula el catálogo de pruebas, asignación de evaluaciones, auto-aplicación en portal público y de pacientes,
algoritmos de corrección/puntuación (BDI-II, BAI, MCMI-II, RAVEN, HOLLAND, AQ, RAADS-R, CAT-Q, ASRS-ADHD, UGDS-GS, TCS)
y la generación de informes clínicos en formato Word y PDF.
"""

import os
import re
import uuid
import json
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g, render_template, render_template_string, make_response, send_file
from barsit_test_data import ensure_barsit_definition, process_barsit_scoring
from mcmi2_scoring import process_mcmi2_scoring
from psychometric_scoring import (
    calculate_test_scoring,
    process_asrs_adhd_scoring,
    process_bdi2_scoring,
    process_bai_scoring,
    process_aq_scoring,
    process_catq_scoring,
    process_tcs_scoring,
    process_ugds_scoring,
    process_raads_scoring,
    process_holland_scoring,
    process_tas20_scoring,
    process_erq_scoring,
    process_tmms24_scoring,
    process_ders_scoring,
    process_cast_scoring,
    process_cudit_r_scoring
)

tests_bp = Blueprint('tests', __name__)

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

def ensure_usuarios_columns(db):
    try:
        cursor = db.cursor()
        cursor.execute("PRAGMA table_info(usuarios)")
        cols = [r[1] for r in cursor.fetchall()]
        if cols and 'bloqueo_tests' not in cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN bloqueo_tests INTEGER DEFAULT 0")
            db.commit()
    except Exception as e:
        print("Error al asegurar columnas de usuarios en tests:", e)

def ensure_tests_tables(db):
    cursor = db.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tests_definiciones (
            code TEXT PRIMARY KEY,
            nombre TEXT NOT NULL,
            siglas TEXT NOT NULL,
            categoria TEXT,
            descripcion TEXT,
            instrucciones TEXT,
            escala_opciones_json TEXT,
            items_json TEXT NOT NULL,
            reglas_correccion_json TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS test_asignaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uuid_token TEXT UNIQUE NOT NULL,
            patient_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            test_code TEXT NOT NULL,
            estado TEXT DEFAULT 'pendiente',
            modo_aplicacion TEXT DEFAULT 'link',
            fecha_asignacion DATETIME DEFAULT CURRENT_TIMESTAMP,
            fecha_completado DATETIME,
            respuestas_json TEXT,
            puntaje_total REAL,
            subescalas_json TEXT,
            clasificacion_resultado TEXT,
            interpretacion_clinica TEXT,
            notas_terapeuta TEXT,
            FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE,
            FOREIGN KEY (patient_id) REFERENCES pacientes(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("PRAGMA table_info(test_asignaciones)")
    ta_cols = [r[1] for r in cursor.fetchall()]
    if ta_cols:
        if 'modo_aplicacion' not in ta_cols:
            cursor.execute("ALTER TABLE test_asignaciones ADD COLUMN modo_aplicacion TEXT DEFAULT 'link'")
        if 'subescalas_json' not in ta_cols:
            cursor.execute("ALTER TABLE test_asignaciones ADD COLUMN subescalas_json TEXT")
        if 'clasificacion_resultado' not in ta_cols:
            cursor.execute("ALTER TABLE test_asignaciones ADD COLUMN clasificacion_resultado TEXT")
        if 'interpretacion_clinica' not in ta_cols:
            cursor.execute("ALTER TABLE test_asignaciones ADD COLUMN interpretacion_clinica TEXT")
        if 'notas_terapeuta' not in ta_cols:
            cursor.execute("ALTER TABLE test_asignaciones ADD COLUMN notas_terapeuta TEXT")
    db.commit()
    ensure_zung_sds_definition(db)
    ensure_hamilton_d_definition(db)
    ensure_idare_stai_definition(db)
    ensure_scl90r_definition(db)
    ensure_bsi_definition(db)
    ensure_beck_bhs_definition(db)
    ensure_mmpi2_definition(db)
    ensure_new_latin_tests_definitions(db)
    ensure_new_sexology_and_cognitive_tests_definitions(db)
    ensure_violence_and_psychotic_tests_definitions(db)
    ensure_emotional_management_tests_definitions(db)
    ensure_substance_abuse_tests_definitions(db)
    ensure_social_anxiety_tests_definitions(db)
    ensure_hypersexuality_tests_definitions(db)
    ensure_ados2_mod4_definition(db)
    ensure_aq_retro_definition(db)
    ensure_asrs_inf_definition(db)
    ensure_baars_inf_definition(db)
    ensure_wurs_definition(db)
    ensure_tdc_tca_tests_definitions(db)
    ensure_barsit_definition(db)
    ensure_sexual_desire_and_satisfaction_tests_definitions(db)
    sync_existing_completed_tests_to_evoluciones(db)

def create_session_evolution_from_test(db, assignment_id):
    """
    Crea o actualiza automáticamente una nota de evolución clínica en la tabla `sesiones`
    a partir de una evaluación psicológica completada.
    """
    try:
        try:
            from app import encrypt_clinical_text, sync_patient_to_firebase
        except Exception:
            encrypt_clinical_text = lambda t: t or ""
            sync_patient_to_firebase = lambda pid: None

        cursor = db.cursor()

        # Asegurar columna test_asignacion_id en sesiones
        cursor.execute("PRAGMA table_info(sesiones)")
        s_cols = [r[1] for r in cursor.fetchall()]
        if s_cols and 'test_asignacion_id' not in s_cols:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN test_asignacion_id INTEGER")
            db.commit()

        cursor.execute("""
            SELECT a.*, p.id as patient_id, p.nombres, p.apellidos,
                   COALESCE(td.nombre, a.test_code) as test_nombre,
                   COALESCE(td.siglas, a.test_code) as test_siglas
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            LEFT JOIN tests_definiciones td ON a.test_code = td.code
            WHERE a.id = ?
        """, (assignment_id,))
        row = cursor.fetchone()
        if not row:
            return None

        data = dict(row)
        paciente_id = data['patient_id']
        test_nombre = data.get('test_nombre') or data.get('test_code')
        test_siglas = data.get('test_siglas') or data.get('test_code')
        puntaje = data.get('puntaje_total')
        clasificacion = data.get('clasificacion_resultado') or 'Completado'
        interpretacion = data.get('interpretacion_clinica') or ''
        fecha_comp = data.get('fecha_completado') or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fecha = str(fecha_comp)[:10]

        # Desglose de subescalas si existen
        subescalas_str = ""
        if data.get('subescalas_json'):
            try:
                sub = json.loads(data['subescalas_json']) if isinstance(data['subescalas_json'], str) else data['subescalas_json']
                if isinstance(sub, dict) and sub:
                    sub_lines = []
                    for k, v in sub.items():
                        sub_lines.append(f"• {k}: {v}")
                    if sub_lines:
                        subescalas_str = "\n\nDimensiones y Subescalas:\n" + "\n".join(sub_lines)
            except Exception:
                pass

        resumen_text = (
            f"🧪 EVALUACIÓN PSICOMÉTRICA: {test_nombre} ({test_siglas})\n\n"
            f"• Modalidad: {data.get('modo_aplicacion', 'Online')}\n"
            f"• Puntuación Global: {puntaje if puntaje is not None else 'N/A'} pts\n"
            f"• Clasificación: {clasificacion}\n\n"
            f"Interpretación Clínica:\n{interpretacion}"
            f"{subescalas_str}"
        )

        test_aplicados_text = f"{test_nombre} ({test_siglas}) | Puntuación: {puntaje if puntaje is not None else 'N/A'} pts | Nivel: {clasificacion}"
        diagnostico_text = f"{test_siglas}: {clasificacion}"
        resumen_paciente_text = f"Completaste la prueba '{test_nombre}'. Tu especialista revisará e integrará estos resultados en tu proceso terapéutico."
        anotaciones_text = f"Revisar y profundizar en sesión clínica los resultados e índices obtenidos en {test_siglas}."
        compromiso_text = f"Analizar e integrar el perfil psicométrico de {test_siglas} en la formulación clínica del caso."

        # Verificar si ya existe una evolución vinculada a esta asignación
        cursor.execute("SELECT id FROM sesiones WHERE test_asignacion_id = ?", (assignment_id,))
        existing_session = cursor.fetchone()

        if existing_session:
            session_id = existing_session['id']
            cursor.execute("""
                UPDATE sesiones
                SET fecha = ?,
                    modalidad = 'Evaluación Psicométrica',
                    estado = 'Realizada',
                    resumen = ?,
                    resumen_paciente = ?,
                    diagnostico = ?,
                    test_aplicados = ?,
                    anotaciones_proxima = ?,
                    compromisos_psicologo = ?
                WHERE id = ?
            """, (
                fecha,
                encrypt_clinical_text(resumen_text),
                encrypt_clinical_text(resumen_paciente_text),
                encrypt_clinical_text(diagnostico_text),
                encrypt_clinical_text(test_aplicados_text),
                encrypt_clinical_text(anotaciones_text),
                encrypt_clinical_text(compromiso_text),
                session_id
            ))
        else:
            cursor.execute("""
                INSERT INTO sesiones (
                    paciente_id, agenda_id, test_asignacion_id, fecha, modalidad, estado,
                    resumen, resumen_paciente, tareas_asignadas, recursos_entregados,
                    anotaciones_proxima, compromisos_psicologo, diagnostico, test_aplicados, archivo_adjunto
                ) VALUES (?, NULL, ?, ?, 'Evaluación Psicométrica', 'Realizada', ?, ?, '', '', ?, ?, ?, ?, '')
            """, (
                paciente_id,
                assignment_id,
                fecha,
                encrypt_clinical_text(resumen_text),
                encrypt_clinical_text(resumen_paciente_text),
                encrypt_clinical_text(anotaciones_text),
                encrypt_clinical_text(compromiso_text),
                encrypt_clinical_text(diagnostico_text),
                encrypt_clinical_text(test_aplicados_text)
            ))
            session_id = cursor.lastrowid

        db.commit()

        try:
            sync_patient_to_firebase(paciente_id)
        except Exception:
            pass

        return session_id
    except Exception as err:
        import traceback
        print("Error al crear nota de evolución desde test:", traceback.format_exc())
        return None

def sync_existing_completed_tests_to_evoluciones(db):
    """Sincroniza las evaluaciones completadas existentes que aún no tengan nota en sesiones."""
    try:
        cursor = db.cursor()
        cursor.execute("PRAGMA table_info(sesiones)")
        cols = [r[1] for r in cursor.fetchall()]
        if not cols:
            return
        if 'test_asignacion_id' not in cols:
            cursor.execute("ALTER TABLE sesiones ADD COLUMN test_asignacion_id INTEGER")
            db.commit()

        cursor.execute("""
            SELECT id FROM test_asignaciones
            WHERE estado = 'completado'
              AND id NOT IN (SELECT test_asignacion_id FROM sesiones WHERE test_asignacion_id IS NOT NULL)
        """)
        missing = [r[0] for r in cursor.fetchall()]
        for asg_id in missing:
            create_session_evolution_from_test(db, asg_id)
        if missing:
            db.commit()
    except Exception as e:
        print("Aviso al sincronizar tests previos a evoluciones:", e)

def ensure_zung_sds_definition(db):
    cursor = db.cursor()
    escala_opciones = [
        {"val": 1, "text": "Un poco del tiempo / Rara vez"},
        {"val": 2, "text": "Algo del tiempo / A veces"},
        {"val": 3, "text": "Buena parte del tiempo / Con frecuencia"},
        {"val": 4, "text": "La mayor parte del tiempo / Casi siempre"}
    ]
    
    items = [
        {"id": 1, "texto": "Me siento desanimado(a) y triste.", "reverse": False},
        {"id": 2, "texto": "Por la mañana es cuando me siento mejor.", "reverse": True},
        {"id": 3, "texto": "Tengo accesos de llanto o me siento a punto de llorar.", "reverse": False},
        {"id": 4, "texto": "Tengo problemas para dormir por la noche.", "reverse": False},
        {"id": 5, "texto": "Como igual de bien que antes.", "reverse": True},
        {"id": 6, "texto": "Todavía disfruto del sexo y de las relaciones afectivas.", "reverse": True},
        {"id": 7, "texto": "Noto que estoy perdiendo peso sin razón aparente.", "reverse": False},
        {"id": 8, "texto": "Tengo problemas de estreñimiento o malestar digestivo.", "reverse": False},
        {"id": 9, "texto": "El corazón me late más de prisa de lo habitual.", "reverse": False},
        {"id": 10, "texto": "Me canso sin motivo aparente.", "reverse": False},
        {"id": 11, "texto": "Mi mente está tan despejada como antes.", "reverse": True},
        {"id": 12, "texto": "Hago las cosas con la misma facilidad que antes.", "reverse": True},
        {"id": 13, "texto": "Me siento intranquilo(a) y no puedo estar quieto(a).", "reverse": False},
        {"id": 14, "texto": "Siento esperanza y confianza respecto al futuro.", "reverse": True},
        {"id": 15, "texto": "Estoy más irritable de lo habitual.", "reverse": False},
        {"id": 16, "texto": "Me resulta fácil tomar decisiones.", "reverse": True},
        {"id": 17, "texto": "Siento que soy útil y que me necesitan.", "reverse": True},
        {"id": 18, "texto": "Mi vida es bastante plena e interesante.", "reverse": True},
        {"id": 19, "texto": "Siento que los demás estarían mejor si yo estuviera muerto(a).", "reverse": False},
        {"id": 20, "texto": "Todavía disfruto con las mismas cosas de siempre.", "reverse": True}
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'ZUNG-SDS'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'ZUNG-SDS',
            'ZUNG-SDS — Escala Autoaplicada de Depresión de Zung',
            'ZUNG-SDS',
            'Depresión y Ansiedad',
            'Evaluación cuantitativa de 20 reactivos orientada a cuantificar los síntomas afectivos, fisiológicos y psicológicos de la depresión.',
            'Por favor lea cada frase y seleccione la opción que mejor describa cómo se ha sentido usted durante la última semana.',
            json.dumps(escala_opciones, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
        db.commit()

def process_zung_sds_scoring(answers):
    reverse_items = {2, 5, 6, 11, 12, 14, 16, 17, 18, 20}
    raw_score = 0
    valid_count = 0

    for item_id in range(1, 21):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            try:
                v = int(val)
                score = (5 - v) if item_id in reverse_items else v
                raw_score += score
                valid_count += 1
            except (ValueError, TypeError):
                pass

    zung_index = round((raw_score / 80.0) * 100, 1) if raw_score > 0 else 0.0

    if zung_index < 50:
        classification = "Normal / Sin Depresión Clínicamente Significativa"
        interpretation = f"Puntuación Bruta: {raw_score}/80 — Índice Zung: {zung_index}%. El consultante se ubica dentro del rango normal (sin síntomas depresivos de relevancia clínica)."
    elif 50 <= zung_index <= 59:
        classification = "Depresión Leve a Moderada"
        interpretation = f"Puntuación Bruta: {raw_score}/80 — Índice Zung: {zung_index}%. Presencia de sintomatología depresiva de intensidad leve a moderada. Se sugiere profundización en afecto y patrones de descanso/actividad."
    elif 60 <= zung_index <= 69:
        classification = "Depresión Moderadamente Grave"
        interpretation = f"Puntuación Bruta: {raw_score}/80 — Índice Zung: {zung_index}%. Presencia de sintomatología depresiva moderadamente grave. Requiere abordaje psicoterapéutico estructurado e intervenciones de autorregulación."
    else:
        classification = "Depresión Severa / Grave"
        interpretation = f"Puntuación Bruta: {raw_score}/80 — Índice Zung: {zung_index}%. Indicadores de depresión severa. Se recomienda evaluación psiquiátrica complementaria y plan de contención e intervención terapéutica inmediato."

    subscales = {
        "Puntuación Bruta": f"{raw_score} / 80",
        "Índice Zung (SDS)": f"{zung_index}%",
        "Respuestas Registradas": f"{valid_count} / 20"
    }

    return zung_index, subscales, classification, interpretation

def ensure_hamilton_d_definition(db):
    cursor = db.cursor()
    items = [
        {
            "id": 1,
            "texto": "1. Humor deprimido (tristeza, desamparo, inutilidad):",
            "opciones": [
                {"val": 0, "text": "Ausente"},
                {"val": 1, "text": "Estas sensaciones las expresa sólo al ser preguntado"},
                {"val": 2, "text": "Estas sensaciones las relata espontáneamente"},
                {"val": 3, "text": "Sensaciones no verbales (expresión facial, llanto, voz)"},
                {"val": 4, "text": "El paciente manifiesta estas sensaciones en su comunicación verbal y no verbal"}
            ]
        },
        {
            "id": 2,
            "texto": "2. Sentimientos de culpa:",
            "opciones": [
                {"val": 0, "text": "Ausentes"},
                {"val": 1, "text": "Se culpa a sí mismo, cree haber decepcionado a la gente"},
                {"val": 2, "text": "Ideas de culpabilidad o meditación sobre errores pasados"},
                {"val": 3, "text": "La enfermedad actual es un castigo. Ideas delirantes de culpa"},
                {"val": 4, "text": "Oye voces acusatorias o de denuncia y/o experimenta alucinaciones visuales amenazadoras"}
            ]
        },
        {
            "id": 3,
            "texto": "3. Suicidio / Ideación autolítica:",
            "opciones": [
                {"val": 0, "text": "Ausente"},
                {"val": 1, "text": "Le parece que la vida no vale la pena ser vivida"},
                {"val": 2, "text": "Desearía estar muerto o tiene pensamientos sobre la posibilidad de morir"},
                {"val": 3, "text": "Ideas o gestos de suicidio"},
                {"val": 4, "text": "Intentos de suicidio (cualquier intento serio)"}
            ]
        },
        {
            "id": 4,
            "texto": "4. Insomnio precoz (dificultad para conciliar el sueño):",
            "opciones": [
                {"val": 0, "text": "Ausente (no hay dificultad para dormirse)"},
                {"val": 1, "text": "Quejas ocasionales de dificultad para dormirse (más de 30 minutos)"},
                {"val": 2, "text": "Queja constante de dificultad para dormirse cada noche"}
            ]
        },
        {
            "id": 5,
            "texto": "5. Insomnio medio (despertar durante la noche):",
            "opciones": [
                {"val": 0, "text": "Ausente (duerme de corrido)"},
                {"val": 1, "text": "El paciente se queja de estar inquieto y desvelarse a mitad de la noche"},
                {"val": 2, "text": "Despierta varias veces durante la noche o se levanta de la cama"}
            ]
        },
        {
            "id": 6,
            "texto": "6. Insomnio tardío (despertar precoz por la mañana):",
            "opciones": [
                {"val": 0, "text": "Ausente"},
                {"val": 1, "text": "Despierta a primera hora de la mañana pero vuelve a dormirse"},
                {"val": 2, "text": "No puede volver a dormirse si se levanta de la cama precozmente"}
            ]
        },
        {
            "id": 7,
            "texto": "7. Trabajo y actividades (rendimiento y motivación):",
            "opciones": [
                {"val": 0, "text": "Sin dificultad"},
                {"val": 1, "text": "Ideas y sentimientos de incapacidad, fatiga o debilidad relacionadas con el trabajo"},
                {"val": 2, "text": "Pérdida de interés en su actividad (trabajo o aficiones)"},
                {"val": 3, "text": "Disminución del tiempo dedicado a actividades o descenso en la productividad"},
                {"val": 4, "text": "Dejó de trabajar por la presente enfermedad"}
            ]
        },
        {
            "id": 8,
            "texto": "8. Inhibición psicomotora (lentitud de pensamiento y palabra, torpeza emotiva):",
            "opciones": [
                {"val": 0, "text": "Palabra y pensamiento normales"},
                {"val": 1, "text": "Ligera lentitud en la conversación"},
                {"val": 2, "text": "Evidente lentitud en la conversación"},
                {"val": 3, "text": "Evaluación difícil, respuesta muy diferida"},
                {"val": 4, "text": "Estupor completo"}
            ]
        },
        {
            "id": 9,
            "texto": "9. Agitación psicomotora:",
            "opciones": [
                {"val": 0, "text": "Ninguna"},
                {"val": 1, "text": "Juega con sus manos, cabello, etc."},
                {"val": 2, "text": "Se retuerce las manos, se muerde los labios, inquietud motora"},
                {"val": 3, "text": "No puede permanecer sentado, camina de un lado a otro"},
                {"val": 4, "text": "Se retuerce continuamente, se arranca el cabello o la ropa"}
            ]
        },
        {
            "id": 10,
            "texto": "10. Ansiedad psíquica (tensión mental, irritabilidad, aprensión):",
            "opciones": [
                {"val": 0, "text": "No hay dificultad"},
                {"val": 1, "text": "Tensión subjetiva e irritabilidad"},
                {"val": 2, "text": "Preocupación por pequeñas cuestiones"},
                {"val": 3, "text": "Actitud aprensiva reflejada en la expresión o en el habla"},
                {"val": 4, "text": "El paciente expresa sus temores sin que se le pregunte"}
            ]
        },
        {
            "id": 11,
            "texto": "11. Ansiedad somática (boca seca, molestias digestivas, taquicardia, cefaleas):",
            "opciones": [
                {"val": 0, "text": "Ausente"},
                {"val": 1, "text": "Ligera"},
                {"val": 2, "text": "Moderada"},
                {"val": 3, "text": "Grave"},
                {"val": 4, "text": "Incapacitante"}
            ]
        },
        {
            "id": 12,
            "texto": "12. Síntomas somáticos gastrointestinales (pérdida de apetito, estreñimiento):",
            "opciones": [
                {"val": 0, "text": "Ninguno"},
                {"val": 1, "text": "Pérdida del apetito pero come sin necesidad de estímulo. Pesadez abdominal"},
                {"val": 2, "text": "Dificultad grande en comer sin insistencia. Solicita laxantes o purgantes"}
            ]
        },
        {
            "id": 13,
            "texto": "13. Síntomas somáticos generales (fatiga, pesadez en extremidades o espalda):",
            "opciones": [
                {"val": 0, "text": "Ninguno"},
                {"val": 1, "text": "Pesadez en las extremidades, espalda o cabeza. Dolores musculares, pérdida de energía"},
                {"val": 2, "text": "Cualquier síntoma bien definido se valora como 2"}
            ]
        },
        {
            "id": 14,
            "texto": "14. Síntomas genitales (pérdida de la libido, trastornos menstruales):",
            "opciones": [
                {"val": 0, "text": "Ausente"},
                {"val": 1, "text": "Débil / Ligero trastorno"},
                {"val": 2, "text": "Grave / Ausencia total de deseo sexual"}
            ]
        },
        {
            "id": 15,
            "texto": "15. Hipocondría / Preocupación somática:",
            "opciones": [
                {"val": 0, "text": "No la hay"},
                {"val": 1, "text": "Autoobservación corporal aumentada"},
                {"val": 2, "text": "Preocupación por la salud física"},
                {"val": 3, "text": "Lamentos frecuentes, solicitudes de ayuda"},
                {"val": 4, "text": "Ideas delirantes hipocondríacas"}
            ]
        },
        {
            "id": 16,
            "texto": "16. Pérdida de peso:",
            "opciones": [
                {"val": 0, "text": "No hay pérdida de peso"},
                {"val": 1, "text": "Pérdida de peso asociada a la enfermedad actual (probablemente medio kilo a la semana)"},
                {"val": 2, "text": "Pérdida de peso acusada (más de un kilo a la semana)"}
            ]
        },
        {
            "id": 17,
            "texto": "17. Insight / Conciencia de enfermedad:",
            "opciones": [
                {"val": 0, "text": "Reconoce estar deprimido y enfermo"},
                {"val": 1, "text": "Reconoce estar enfermo pero lo atribuye a mala comida, clima, sobretrabajo, etc."},
                {"val": 2, "text": "Niega estar enfermo de ningún modo"}
            ]
        }
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'HAMILTON-D'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'HAMILTON-D',
            'HAMILTON-D — Escala de Depresión de Hamilton (HDRS-17)',
            'HAM-D',
            'Depresión y Ansiedad',
            'Escala de 17 ítems para la evaluación cuantitativa de la severidad del cuadro depresivo y seguimiento del tratamiento.',
            'Seleccione en cada ítem la alternativa que mejor describa la intensidad del síntoma durante los últimos días.',
            json.dumps([], ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
        db.commit()

def process_hamilton_d_scoring(answers):
    total_score = 0
    valid_count = 0

    for item_id in range(1, 18):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            try:
                v = int(val)
                total_score += v
                valid_count += 1
            except (ValueError, TypeError):
                pass

    if total_score <= 7:
        classification = "Normal / Eutimia (Sin Depresión)"
        interpretation = f"Puntuación Bruta: {total_score}/52 pts. Criterio dentro del rango normal (ausencia de sintomatología depresiva significativa)."
    elif 8 <= total_score <= 13:
        classification = "Depresión Leve"
        interpretation = f"Puntuación Bruta: {total_score}/52 pts. Sintomatología depresiva de intensidad leve. Se sugiere monitoreo y apoyo terapéutico."
    elif 14 <= total_score <= 18:
        classification = "Depresión Moderada"
        interpretation = f"Puntuación Bruta: {total_score}/52 pts. Cuadro depresivo de intensidad moderada. Requiere abordaje psicoterapéutico activo."
    elif 19 <= total_score <= 22:
        classification = "Depresión Severa / Grave"
        interpretation = f"Puntuación Bruta: {total_score}/52 pts. Sintomatología depresiva severa. Se recomienda plan de tratamiento psicoterapéutico e interconsulta médica."
    else:
        classification = "Depresión Muy Grave / Severidad Máxima"
        interpretation = f"Puntuación Bruta: {total_score}/52 pts. Indicadores de depresión muy grave con alto impacto funcional. Requiere abordaje interdisciplinario prioritario."

    subscales = {
        "Puntuación Total": f"{total_score} / 52",
        "Ítems Evaluados": f"{valid_count} / 17"
    }

    return float(total_score), subscales, classification, interpretation

def ensure_idare_stai_definition(db):
    cursor = db.cursor()
    escala_ae = [
        {"val": 1, "text": "No, en absoluto / Nada"},
        {"val": 2, "text": "Un poco / Algo"},
        {"val": 3, "text": "Bastante"},
        {"val": 4, "text": "Mucho / Totalmente"}
    ]
    
    items = [
        {"id": 1, "texto": "Me siento calmado(a).", "seccion": "AE", "reverse": True},
        {"id": 2, "texto": "Me siento seguro(a).", "seccion": "AE", "reverse": True},
        {"id": 3, "texto": "Estoy tenso(a).", "seccion": "AE", "reverse": False},
        {"id": 4, "texto": "Estoy contrariado(a) / angustiado(a).", "seccion": "AE", "reverse": False},
        {"id": 5, "texto": "Me siento a gusto.", "seccion": "AE", "reverse": True},
        {"id": 6, "texto": "Me siento alterado(a) o inquieto(a).", "seccion": "AE", "reverse": False},
        {"id": 7, "texto": "Estoy preocupado(a) por posibles desgracias.", "seccion": "AE", "reverse": False},
        {"id": 8, "texto": "Me siento satisfecho(a).", "seccion": "AE", "reverse": True},
        {"id": 9, "texto": "Me siento asustado(a) / atemorizado(a).", "seccion": "AE", "reverse": False},
        {"id": 10, "texto": "Me siento confortable / cómodo(a).", "seccion": "AE", "reverse": True},
        {"id": 11, "texto": "Tengo confianza en mí mismo(a).", "seccion": "AE", "reverse": True},
        {"id": 12, "texto": "Me siento nervioso(a).", "seccion": "AE", "reverse": False},
        {"id": 13, "texto": "Estoy intranquilo(a).", "seccion": "AE", "reverse": False},
        {"id": 14, "texto": "Me siento indeciso(a).", "seccion": "AE", "reverse": False},
        {"id": 15, "texto": "Estoy relajado(a).", "seccion": "AE", "reverse": True},
        {"id": 16, "texto": "Me siento contento(a).", "seccion": "AE", "reverse": True},
        {"id": 17, "texto": "Estoy preocupado(a).", "seccion": "AE", "reverse": False},
        {"id": 18, "texto": "Me siento perplejo(a) / desorientado(a).", "seccion": "AE", "reverse": False},
        {"id": 19, "texto": "Me siento sereno(a) y equilibrado(a).", "seccion": "AE", "reverse": True},
        {"id": 20, "texto": "Me siento bien.", "seccion": "AE", "reverse": True},

        {"id": 21, "texto": "Me siento bien y alegre.", "seccion": "AR", "reverse": True},
        {"id": 22, "texto": "Me canso rápidamente.", "seccion": "AR", "reverse": False},
        {"id": 23, "texto": "Siento ganas de llorar.", "seccion": "AR", "reverse": False},
        {"id": 24, "texto": "Desearía ser tan feliz como otros parecen serlo.", "seccion": "AR", "reverse": False},
        {"id": 25, "texto": "Pierdo oportunidades por no decidirme pronto.", "seccion": "AR", "reverse": False},
        {"id": 26, "texto": "Me siento descansado(a).", "seccion": "AR", "reverse": True},
        {"id": 27, "texto": "Soy una persona serena, tranquila y ecuánime.", "seccion": "AR", "reverse": True},
        {"id": 28, "texto": "Siento que las dificultades se me acumulan sin poder superarlas.", "seccion": "AR", "reverse": False},
        {"id": 29, "texto": "Me preocupo demasiado por cosas que no tienen importancia.", "seccion": "AR", "reverse": False},
        {"id": 30, "texto": "Soy feliz.", "seccion": "AR", "reverse": True},
        {"id": 31, "texto": "Tomo las cosas muy a pecho.", "seccion": "AR", "reverse": False},
        {"id": 32, "texto": "Me falta confianza en mí mismo(a).", "seccion": "AR", "reverse": False},
        {"id": 33, "texto": "Me siento seguro(a).", "seccion": "AR", "reverse": True},
        {"id": 34, "texto": "Procuro evitar enfrentarme a las crisis o problemas.", "seccion": "AR", "reverse": False},
        {"id": 35, "texto": "Me siento melancólico(a) / abatido(a).", "seccion": "AR", "reverse": False},
        {"id": 36, "texto": "Me siento satisfecho(a).", "seccion": "AR", "reverse": True},
        {"id": 37, "texto": "Algunos pensamientos inútiles me rondan la cabeza y me molestan.", "seccion": "AR", "reverse": False},
        {"id": 38, "texto": "Me afectan tanto los desengaños que no puedo olvidarlos.", "seccion": "AR", "reverse": False},
        {"id": 39, "texto": "Soy una persona estable.", "seccion": "AR", "reverse": True},
        {"id": 40, "texto": "Cuando pienso en mis asuntos actuales me pongo tenso(a).", "seccion": "AR", "reverse": False}
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code IN ('IDARE-STAI', 'IDARE')")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'IDARE-STAI',
            'IDARE / STAI — Inventario de Ansiedad Rasgo-Estado',
            'IDARE',
            'Depresión y Ansiedad',
            'Evaluación dual de 40 reactivos que distingue la ansiedad transitoria (Estado) de la predisposición ansiosa permanente (Rasgo).',
            'Responda las primeras 20 frases según cómo se siente EN ESTE MOMENTO. Responda las frases 21 a 40 según cómo se siente GENERALMENTE.',
            json.dumps(escala_ae, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
        db.commit()

def process_idare_stai_scoring(answers):
    ae_reverse = {1, 2, 5, 8, 10, 11, 15, 16, 19, 20}
    ar_reverse = {21, 26, 27, 30, 33, 36, 39}

    score_ae = 0
    score_ar = 0

    for item_id in range(1, 41):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            try:
                v = int(val)
                if item_id <= 20:
                    score = (5 - v) if item_id in ae_reverse else v
                    score_ae += score
                else:
                    score = (5 - v) if item_id in ar_reverse else v
                    score_ar += score
            except (ValueError, TypeError):
                pass

    total_score = score_ae + score_ar

    if score_ae < 30:
        cat_ae = "Baja / Mínima"
    elif 30 <= score_ae <= 44:
        cat_ae = "Moderada"
    elif 45 <= score_ae <= 59:
        cat_ae = "Alta"
    else:
        cat_ae = "Severa / Muy Alta"

    if score_ar < 30:
        cat_ar = "Baja / Mínima"
    elif 30 <= score_ar <= 44:
        cat_ar = "Moderada"
    elif 45 <= score_ar <= 59:
        cat_ar = "Alta"
    else:
        cat_ar = "Severa / Muy Alta"

    classification = f"Estado: {cat_ae} | Rasgo: {cat_ar}"
    interpretation = (
        f"Puntuación Ansiedad-Estado (AE): {score_ae}/80 pts ({cat_ae}). "
        f"Puntuación Ansiedad-Rasgo (AR): {score_ar}/80 pts ({cat_ar}). "
        f"Puntuación Combinada Total: {total_score}/160 pts."
    )

    subscales = {
        "Ansiedad-Estado (AE)": f"{score_ae} / 80 pts ({cat_ae})",
        "Ansiedad-Rasgo (AR)": f"{score_ar} / 80 pts ({cat_ar})",
        "Puntuación Total Dual": f"{total_score} / 160 pts"
    }

    return float(total_score), subscales, classification, interpretation

# ==============================================================================
# BAREMOS E INTERPRETACIÓN SCL-90-R (CASULLO & PÉREZ, UBA/CONICET)
# ==============================================================================
SCL90_CASULLO_NORMS = {
    'adol_fem': {
        'T': [30, 35, 40, 45, 50, 55, 60, 63, 65, 70, 75, 80],
        'SOM': [0.00, 0.08, 0.25, 0.42, 0.75, 1.18, 1.58, 1.89, 2.08, 2.84, 3.34, 3.42],
        'OBS': [0.10, 0.20, 0.50, 0.80, 1.20, 1.66, 2.10, 2.40, 2.60, 3.20, 3.30, 3.30],
        'SI':  [0.11, 0.22, 0.44, 0.78, 1.11, 1.56, 2.00, 2.33, 2.44, 3.11, 3.57, 3.78],
        'DEP': [0.08, 0.15, 0.38, 0.70, 1.00, 1.54, 1.92, 2.31, 2.46, 3.23, 3.65, 5.25],
        'ANS': [0.00, 0.10, 0.30, 0.50, 0.90, 1.40, 1.90, 2.20, 2.40, 3.15, 4.02, 4.38],
        'HOS': [0.00, 0.17, 0.29, 0.50, 0.83, 1.33, 2.00, 2.50, 2.81, 3.55, 4.00, 4.00],
        'FOB': [0.00, 0.00, 0.00, 0.14, 0.29, 0.57, 1.00, 1.29, 1.57, 2.57, 2.89, 3.43],
        'PAR': [0.00, 0.00, 0.17, 0.50, 0.83, 1.50, 2.05, 2.50, 2.67, 3.26, 3.35, 3.67],
        'PSIC': [0.00, 0.00, 0.10, 0.20, 0.60, 0.90, 1.40, 1.60, 1.80, 2.50, 3.01, 3.20],
        'IGS': [0.07, 0.19, 0.37, 0.56, 0.84, 1.17, 1.53, 1.71, 1.86, 2.33, 2.78, 3.12],
        'TSP': [7.0, 13.0, 22.0, 32.13, 43.0, 52.0, 63.0, 69.7, 72.39, 80.62, 88.06, 89.0],
        'IMSP': [1.00, 1.10, 1.30, 1.50, 1.76, 2.02, 2.40, 2.54, 2.66, 3.10, 3.36, 3.37]
    },
    'adol_masc': {
        'T': [30, 35, 40, 45, 50, 55, 60, 63, 65, 70, 75, 80],
        'SOM': [0.00, 0.00, 0.02, 0.17, 0.33, 0.58, 0.92, 1.08, 1.31, 1.75, 2.23, 3.08],
        'OBS': [0.00, 0.10, 0.30, 0.50, 0.90, 1.30, 1.80, 2.01, 2.20, 2.72, 3.48, 3.89],
        'SI':  [0.00, 0.11, 0.22, 0.36, 0.67, 1.00, 1.33, 1.56, 1.67, 2.24, 2.84, 3.00],
        'DEP': [0.00, 0.00, 0.15, 0.35, 0.54, 0.77, 1.23, 1.46, 1.62, 2.11, 2.83, 3.00],
        'ANS': [0.00, 0.00, 0.10, 0.20, 0.40, 0.70, 1.00, 1.31, 1.43, 2.07, 2.89, 3.70],
        'HOS': [0.00, 0.00, 0.17, 0.33, 0.67, 1.17, 1.67, 2.02, 2.33, 3.21, 3.62, 3.67],
        'FOB': [0.00, 0.00, 0.00, 0.00, 0.14, 0.29, 0.57, 0.71, 0.86, 1.32, 3.37, 4.00],
        'PAR': [0.00, 0.00, 0.00, 0.33, 0.67, 1.00, 1.50, 1.83, 2.00, 2.71, 3.49, 4.83],
        'PSIC': [0.00, 0.00, 0.00, 0.10, 0.30, 0.50, 0.80, 1.01, 1.28, 1.92, 2.43, 2.50],
        'IGS': [0.06, 0.12, 0.19, 0.33, 0.52, 0.71, 0.97, 1.10, 1.27, 1.60, 2.26, 2.39],
        'TSP': [3.56, 8.0, 13.0, 20.0, 30.0, 39.0, 47.0, 52.1, 56.0, 71.0, 74.53, 76.0],
        'IMSP': [0.90, 1.00, 1.17, 1.33, 1.54, 1.80, 2.14, 2.29, 2.47, 2.81, 3.72, 4.00]
    },
    'adult_fem': {
        'T': [30, 35, 40, 45, 50, 55, 60, 63, 65, 70, 75, 80],
        'SOM': [0.00, 0.17, 0.25, 0.42, 0.75, 1.00, 1.49, 1.83, 2.00, 2.36, 2.87, 3.00],
        'OBS': [0.00, 0.20, 0.40, 0.70, 1.00, 1.40, 1.80, 2.10, 2.20, 2.90, 3.41, 3.50],
        'SI':  [0.00, 0.11, 0.22, 0.44, 0.67, 1.11, 1.44, 1.67, 1.89, 2.60, 3.00, 3.00],
        'DEP': [0.05, 0.23, 0.38, 0.62, 0.85, 1.23, 1.77, 2.00, 2.23, 2.80, 3.31, 3.69],
        'ANS': [0.00, 0.20, 0.30, 0.60, 0.80, 1.20, 1.60, 1.80, 2.13, 2.50, 3.04, 3.10],
        'HOS': [0.00, 0.00, 0.17, 0.33, 0.67, 1.00, 1.50, 1.67, 1.83, 2.56, 3.17, 3.33],
        'FOB': [0.00, 0.00, 0.00, 0.00, 0.29, 0.57, 0.86, 1.14, 1.29, 2.00, 2.63, 3.14],
        'PAR': [0.00, 0.00, 0.17, 0.33, 0.67, 1.17, 1.67, 2.00, 2.17, 3.00, 3.78, 4.00],
        'PSIC': [0.00, 0.00, 0.10, 0.20, 0.40, 0.70, 1.00, 1.10, 1.30, 1.97, 2.57, 2.70],
        'IGS': [0.15, 0.28, 0.37, 0.52, 0.73, 1.04, 1.36, 1.62, 1.74, 2.18, 2.46, 2.54],
        'TSP': [9.0, 15.0, 21.12, 29.0, 37.0, 47.0, 57.0, 62.0, 66.0, 74.0, 77.71, 82.0],
        'IMSP': [1.12, 1.25, 1.43, 1.59, 1.85, 2.12, 2.41, 2.53, 2.67, 2.99, 3.15, 3.27]
    },
    'adult_masc': {
        'T': [30, 35, 40, 45, 50, 55, 60, 63, 65, 70, 75, 80],
        'SOM': [0.00, 0.00, 0.08, 0.25, 0.42, 0.75, 1.08, 1.25, 1.42, 1.75, 2.31, 2.50],
        'OBS': [0.00, 0.20, 0.30, 0.50, 0.80, 1.30, 1.70, 1.90, 2.20, 2.60, 3.40, 3.60],
        'SI':  [0.00, 0.00, 0.11, 0.33, 0.56, 0.89, 1.33, 1.56, 1.67, 2.38, 3.00, 3.22],
        'DEP': [0.00, 0.08, 0.23, 0.38, 0.69, 1.02, 1.38, 1.62, 1.77, 2.42, 2.88, 3.15],
        'ANS': [0.00, 0.10, 0.20, 0.40, 0.60, 0.90, 1.30, 1.60, 1.70, 2.28, 2.67, 2.70],
        'HOS': [0.00, 0.00, 0.17, 0.33, 0.67, 1.00, 1.33, 1.67, 1.83, 2.57, 3.17, 3.83],
        'FOB': [0.00, 0.00, 0.00, 0.00, 0.14, 0.29, 0.57, 0.86, 1.00, 1.43, 1.88, 2.71],
        'PAR': [0.00, 0.00, 0.17, 0.33, 0.67, 1.17, 1.50, 1.83, 2.07, 2.67, 2.95, 3.17],
        'PSIC': [0.00, 0.00, 0.00, 0.20, 0.30, 0.50, 0.90, 1.20, 1.40, 1.74, 2.17, 2.30],
        'IGS': [0.11, 0.17, 0.29, 0.41, 0.61, 0.88, 1.10, 1.32, 1.49, 1.84, 2.17, 2.22],
        'TSP': [5.6, 10.0, 16.0, 23.8, 32.0, 41.2, 52.0, 57.0, 61.0, 75.0, 79.72, 85.0],
        'IMSP': [1.05, 1.22, 1.36, 1.56, 1.75, 2.00, 2.25, 2.40, 2.53, 2.91, 3.30, 3.65]
    }
}

def interpolate_casullo_t(raw_val, t_list, val_list):
    """Interpola puntuación T normalizada a partir de los baremos UBA-CONICET."""
    try:
        raw_val = float(raw_val)
    except (ValueError, TypeError):
        return 50
    if raw_val <= val_list[0]:
        return t_list[0]
    if raw_val >= val_list[-1]:
        return t_list[-1]
    for i in range(len(val_list) - 1):
        v1, v2 = val_list[i], val_list[i+1]
        t1, t2 = t_list[i], t_list[i+1]
        if v1 <= raw_val <= v2:
            if v2 == v1:
                return t1
            t = t1 + (raw_val - v1) / float(v2 - v1) * (t2 - t1)
            return int(round(t))
    return 50

# ==============================================================================
# BAREMOS BSI (DEROGATIS 1993 / RUIPÉREZ ET AL. 2001)
# ==============================================================================
BSI_DEROGATIS_NORMS = {
    'adult_fem': {
        'SOM': (0.35, 0.48), 'OBS': (0.55, 0.58), 'SI': (0.42, 0.54),
        'DEP': (0.41, 0.55), 'ANS': (0.43, 0.53), 'HOS': (0.38, 0.48),
        'FOB': (0.23, 0.42), 'PAR': (0.45, 0.56), 'PSI': (0.21, 0.38),
        'GSI': (0.35, 0.34), 'PST': (14.5, 11.2), 'PSDI': (1.23, 0.38)
    },
    'adult_masc': {
        'SOM': (0.26, 0.40), 'OBS': (0.47, 0.55), 'SI': (0.33, 0.49),
        'DEP': (0.31, 0.48), 'ANS': (0.30, 0.43), 'HOS': (0.37, 0.51),
        'FOB': (0.13, 0.32), 'PAR': (0.40, 0.52), 'PSI': (0.17, 0.35),
        'GSI': (0.28, 0.31), 'PST': (12.1, 10.5), 'PSDI': (1.17, 0.35)
    },
    'adol_fem': {
        'SOM': (0.52, 0.55), 'OBS': (0.92, 0.72), 'SI': (0.75, 0.68),
        'DEP': (0.73, 0.69), 'ANS': (0.68, 0.64), 'HOS': (0.78, 0.68),
        'FOB': (0.35, 0.52), 'PAR': (0.75, 0.67), 'PSI': (0.42, 0.50),
        'GSI': (0.64, 0.48), 'PST': (20.8, 12.5), 'PSDI': (1.52, 0.45)
    },
    'adol_masc': {
        'SOM': (0.38, 0.48), 'OBS': (0.78, 0.65), 'SI': (0.58, 0.61),
        'DEP': (0.52, 0.58), 'ANS': (0.49, 0.53), 'HOS': (0.68, 0.63),
        'FOB': (0.24, 0.42), 'PAR': (0.65, 0.62), 'PSI': (0.35, 0.45),
        'GSI': (0.50, 0.42), 'PST': (17.2, 11.8), 'PSDI': (1.44, 0.42)
    }
}

def calc_bsi_t_score(raw_val, mean_val, sd_val):
    """Calcula puntuación T para BSI a partir de la media y desvío de la muestra."""
    try:
        raw_val = float(raw_val)
        sd_val = float(sd_val)
        mean_val = float(mean_val)
    except (ValueError, TypeError):
        return 50
    if sd_val <= 0:
        return 50
    t = 50.0 + 10.0 * ((raw_val - mean_val) / sd_val)
    return int(round(max(30, min(80, t))))

def ensure_scl90r_definition(db):
    cursor = db.cursor()
    escala = [
        {"val": 0, "text": "0 - Nada en absoluto"},
        {"val": 1, "text": "1 - Muy poco / Un poco"},
        {"val": 2, "text": "2 - Moderadamente"},
        {"val": 3, "text": "3 - Bastante"},
        {"val": 4, "text": "4 - Mucho / Extremadamente"}
    ]
    
    textos = [
        "Dolores de cabeza", "Nerviosismo o tensión interior", "Pensamientos no deseados que no se le van de la cabeza",
        "Sensación de mareo o desmayo", "Pérdida de interés o del placer por el sexo", "Criticado o maltratado por los demás",
        "Sentir que otras personas pueden controlar sus pensamientos", "Sentir que otros son culpables de la mayoría de sus problemas",
        "Dificultad para recordar las cosas", "Preocupación por el desaliño o descuido", "Sentirse fácilmente irritado o enojado",
        "Dolores en el pecho o en el corazón", "Temor a las plazas o lugares abiertos", "Sensación de falta de energía o lentitud",
        "Pensamientos de acabar con su vida", "Oír voces que otras personas no oyen", "Temblores en el cuerpo",
        "Sentir que no se puede confiar en la mayoría de la gente", "Poco apetito", "Llorar fácilmente",
        "Sentirse tímido o vergonzoso con personas del sexo opuesto", "Sensación de estar atrapado o atrapada",
        "Repentino asustadizo sin razón aparente", "Arrebatos de ira que no podía controlar", "Temor a salir solo o sola de casa",
        "Culparse a sí mismo por las cosas", "Dolores en la parte baja de la espalda", "Sentirse bloqueado o con dificultad para hacer las cosas",
        "Sentirse solo o sola", "Sentirse triste o melancólico", "Preocuparse demasiado por las cosas", "Ningún interés por las cosas",
        "Sentimiento de temor o miedo", "Sentimientos heridos con facilidad", "Que los demás sepan lo que usted piensa",
        "Sentir que las personas no son comprensivas o amigables", "Sentirse inferior a los demás",
        "Tener que hacer las cosas muy despacio para asegurar la perfección", "Palpitaciones o taquicardia",
        "Náuseas o malestar en el estómago", "Sentirse inferior a los demás en comparación", "Dolores o calambres musculares",
        "Sentir que le observan o hablan de usted", "Dificultad para dormirse", "Tener que comprobar una y otra vez lo que hace",
        "Dificultad para tomar decisiones", "Temor a viajar en autobuses, metros o trenes", "Sensación de falta de aire o ahogo",
        "Accesos de calor o frío", "Evitar ciertas cosas, lugares o actividades por temor", "Mente en blanco",
        "Entumecimiento o cosquilleo en partes del cuerpo", "Nudo en la garganta", "Sentir desesperanza con respecto al futuro",
        "Dificultad para concentrarse", "Sentirse débil en partes del cuerpo", "Sentirse tenso o agitado",
        "Pesadez en los brazos o piernas", "Pensamiento sobre la muerte o sobre morir", "Comer en exceso",
        "Sentirse incómodo cuando le miran o hablan de usted", "Tener pensamientos que no son suyos",
        "Impulsos de golpear, herir o hacer daño a alguien", "Despertarse temprano por la mañana",
        "Tener que repetir los mismos actos como contar o lavar", "Sueño inquieto o perturbado", "Deseos de romper o destrozar cosas",
        "Tener ideas o creencias que otros no comparten", "Sentirse muy cohibido con los demás", "Sentirse incómodo en muchedumbres",
        "Sentir que todo exige un gran esfuerzo", "Ataques de terror o pánico", "Sentirse incómodo comiendo o bebiendo en público",
        "Meterse en discusiones frecuentemente", "Sentirse nervioso cuando se queda solo o sola",
        "Que los demás no reconozcan adecuadamente sus méritos", "Sentirse solo incluso con más personas",
        "Sentirse tan inquieto que no puede estar sentado", "Sentimiento de inutilidad o falta de valor",
        "Sensación de que algo malo va a suceder", "Gritar o tirar cosas", "Miedo a desmayarse en público",
        "Sentir que la gente se aprovecha de usted si la deja", "Tener pensamientos sobre el sexo que le molestan",
        "La idea de que debe ser castigado por sus pecados", "Pensamientos o imágenes pavorosas",
        "La idea de que algo serio anda mal en su cuerpo", "Nunca sentirse cercano a otra persona",
        "Sentimiento de culpa por cosas del pasado", "La idea de que algo ande mal en su mente"
    ]

    items = [{"id": i+1, "texto": f"{i+1}. {txt}"} for i, txt in enumerate(textos)]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'SCL-90-R'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'SCL-90-R',
            'SCL-90-R — Cuestionario de 90 Síntomas Revisado',
            'SCL-90-R',
            'Inventarios de Síntomas',
            'Evaluación multidimensional autoadministrada de 90 ítems (Derogatis / Casullo UBA-CONICET) que explora 9 dimensiones sintomáticas y 3 índices globales con baremos por edad y género.',
            'Por favor lea cada problema y seleccione qué tanto le ha molestado durante los últimos 7 días (incluyendo el día de hoy).',
            json.dumps(escala, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
    db.commit()

def process_scl90r_scoring(answers, patient_info=None):
    """
    Algoritmo de corrección del SCL-90-R con baremos de Casullo & Pérez (UBA / CONICET).
    Evalúa 9 dimensiones primarias, 7 ítems adicionales y 3 índices globales (IGS, TSP, IMSP).
    Punto de corte clínico: Puntuación T >= 63 indica persona en riesgo.
    """
    dims = {
        "SOM": ("Somatización", [1, 4, 12, 27, 40, 42, 48, 49, 52, 53, 56, 58]),
        "OBS": ("Obsesiones-Compulsiones", [3, 9, 10, 28, 38, 45, 46, 51, 55, 65]),
        "SI":  ("Sensibilidad Interpersonal", [6, 21, 34, 36, 37, 41, 61, 69, 73]),
        "DEP": ("Depresión", [5, 14, 15, 20, 22, 26, 29, 30, 31, 32, 54, 71, 79]),
        "ANS": ("Ansiedad", [2, 17, 23, 33, 39, 57, 72, 78, 80, 86]),
        "HOS": ("Hostilidad", [11, 24, 63, 67, 74, 81]),
        "FOB": ("Ansiedad Fóbica", [13, 25, 47, 50, 70, 75, 82]),
        "PAR": ("Ideación Paranoide", [8, 18, 43, 68, 76, 83]),
        "PSIC": ("Psicoticismo", [7, 16, 35, 62, 77, 84, 85, 87, 88, 90])
    }
    adicionales = [19, 44, 59, 60, 64, 66, 89]

    total_sum = 0
    pst = 0

    for item_id in range(1, 91):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            try:
                v = int(float(val))
                total_sum += v
                if v > 0:
                    pst += 1
            except (ValueError, TypeError):
                pass

    gsi = round(total_sum / 90.0, 2)
    psdi = round(total_sum / float(pst), 2) if pst > 0 else 0.0

    # Determinación del grupo de baremo (Adolescentes 12-19 vs Adultos 20-65 | Sexo)
    edad = None
    genero_str = ''
    if patient_info and isinstance(patient_info, dict):
        try:
            if patient_info.get('edad') is not None:
                edad = int(patient_info['edad'])
        except (ValueError, TypeError):
            pass
        genero_str = (patient_info.get('genero') or '').strip().lower()

    is_male = (
        genero_str in ['m', 'masculino', 'hombre', 'varon', 'varón']
        or any(genero_str.startswith(g) for g in ['masc', 'homb', 'var'])
    )
    is_adol = (edad is not None and 12 <= edad <= 19)

    if is_adol:
        group_key = 'adol_masc' if is_male else 'adol_fem'
        group_label = f"Adolescentes ({'Varones' if is_male else 'Mujeres'}, 12-19 años)"
    else:
        group_key = 'adult_masc' if is_male else 'adult_fem'
        group_label = f"Adultos ({'Varones' if is_male else 'Mujeres'}, 20-65 años)"

    norm_table = SCL90_CASULLO_NORMS.get(group_key, SCL90_CASULLO_NORMS['adult_fem'])

    t_igs = interpolate_casullo_t(gsi, norm_table['T'], norm_table['IGS'])
    t_tsp = interpolate_casullo_t(pst, norm_table['T'], norm_table['TSP'])
    t_imsp = interpolate_casullo_t(psdi, norm_table['T'], norm_table['IMSP'])

    dim_scores = {}
    elevated_dims = []

    for dcode, (dtitle, item_list) in dims.items():
        dsum = 0
        dcount = 0
        for it in item_list:
            key = str(it)
            val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{it}")
            if val is not None:
                try:
                    dsum += int(float(val))
                    dcount += 1
                except (ValueError, TypeError):
                    pass
        prom = round(dsum / float(len(item_list)), 2)
        dt = interpolate_casullo_t(prom, norm_table['T'], norm_table[dcode])
        is_elevated = (dt >= 63)
        if is_elevated:
            elevated_dims.append(dtitle)
        alert_tag = " ⚠️ [RIESGO]" if is_elevated else ""
        dim_scores[f"{dtitle} ({dcode})"] = f"Media: {prom} (Suma: {dsum}/{len(item_list)*4}) | T={dt}{alert_tag}"

    # Criterio clínico de Casullo / Derogatis: T >= 63 en IGS o >= 2 dimensiones primarias T >= 63
    is_clinical_case = (t_igs >= 63) or (len(elevated_dims) >= 2)

    if is_clinical_case:
        classification = f"⚠️ EN RIESGO CLÍNICO (T={t_igs} ≥ 63 / {len(elevated_dims)} dimensiones elevadas)"
    elif len(elevated_dims) == 1:
        classification = f"Sintomatología Elevada en Dimensión Específica ({elevated_dims[0]}, T≥63)"
    elif t_igs >= 55:
        classification = f"Malestar Sintomático Subclínico / Moderado (T={t_igs})"
    else:
        classification = f"Normal / Sin Riesgo Clínico Significativo (T={t_igs})"

    subscales = {
        "Índice de Severidad Global (IGS / GSI)": f"{gsi} | T={t_igs} ({'⚠️ En Riesgo' if t_igs >= 63 else 'Normal'})",
        "Total de Síntomas Positivos (TSP / PST)": f"{pst}/90 ítems | T={t_tsp}",
        "Índice de Malestar Positivo (IMSP / PSDI)": f"{psdi} | T={t_imsp}",
        "Baremo Aplicado": f"{group_label} (UBA - CONICET / Casullo)",
        **dim_scores
    }

    elevated_str = f" Dimensiones en riesgo (T≥63): {', '.join(elevated_dims)}." if elevated_dims else " Ninguna dimensión primaria supera el umbral de riesgo clínico (T<63)."
    interpretation = (
        f"Evaluación SCL-90-R ({group_label}): "
        f"Índice de Severidad Global (IGS): {gsi} (T={t_igs}). "
        f"Total de Síntomas Positivos (TSP): {pst}/90 ítems (T={t_tsp}). "
        f"Índice de Malestar Positivo (IMSP): {psdi} (T={t_imsp}). "
        f"{classification}.{elevated_str}"
    )

    return float(gsi), subscales, classification, interpretation

def ensure_bsi_definition(db):
    """Inicializa o actualiza la definición del BSI (53 ítems) en tests_definiciones."""
    cursor = db.cursor()
    escala = [
        {"val": 0, "text": "0 - Nada en absoluto"},
        {"val": 1, "text": "1 - Muy poco / Un poco"},
        {"val": 2, "text": "2 - Moderadamente"},
        {"val": 3, "text": "3 - Bastante"},
        {"val": 4, "text": "4 - Mucho / Extremadamente"}
    ]
    
    textos = [
        "Nerviosismo o temblor interior",
        "Sensación de mareo, debilidad o desmayo",
        "La idea de que alguien puede controlar sus pensamientos",
        "Sentir que otros tienen la culpa de la mayoría de sus problemas",
        "Dificultad para recordar las cosas",
        "Sentirse fácilmente molesto o irritable",
        "Dolores en el pecho o en el corazón",
        "Sentirse temeroso en los espacios abiertos",
        "Pensamientos de acabar con su vida",
        "Sentimiento de que no se puede confiar en la mayoría de la gente",
        "Poco apetito",
        "Susto o pavor repentino sin razón aparente",
        "Arrebatos de cólera o ira que no puede controlar",
        "Sentimientos de soledad aunque se encuentre con otras personas",
        "Sensación de bloqueo o dificultad para hacer las cosas",
        "Sentimientos de soledad",
        "Sentimientos de tristeza o melancolía",
        "Sensación de desinterés por las cosas",
        "Sentimientos de temor o miedo",
        "Sus sentimientos se pueden herir fácilmente",
        "Sentir que las personas no son amables ni comprensivas",
        "Sentimientos de inferioridad frente a los demás",
        "Náuseas o malestar en el estómago",
        "Sentir que otros le observan o hablan de usted",
        "Dificultad para conciliar el sueño",
        "Tener que verificar una y otra vez las cosas que hace",
        "Dificultades para tomar decisiones",
        "Temor a viajar en autobús, metro o trenes",
        "Dificultad para respirar o sensación de falta de aire",
        "Episodios o accesos de frío o calor",
        "Evitar ciertas cosas, lugares o actividades porque le asustan",
        "Sentir que la mente se le queda en blanco",
        "Adormecimiento, entumecimiento o calambres en partes del cuerpo",
        "La idea de que usted debe ser castigado por sus pecados",
        "Sentimientos de desesperanza sobre el futuro",
        "Dificultades para concentrarse",
        "Sensación de debilidad en partes de su cuerpo",
        "Sentimientos de tensión o agarrotamiento",
        "Pensamientos sobre la muerte o sobre morir",
        "Impulsos de golpear, herir o hacer daño a alguien",
        "Impulsos de romper o destrozar cosas",
        "Sentimientos de timidez, vergüenza o cohibición con los demás",
        "Sensación de inquietud o incomodidad en lugares con mucha gente",
        "Dificultad para sentirse cercano a otras personas",
        "Crisis o ataques de terror o pánico",
        "Meterse en discusiones o querellas frecuentemente",
        "Sentirse nervioso o con miedo cuando está solo",
        "Sentir que los demás no le dan suficiente crédito por sus logros",
        "Sentirse tan inquieto que no puede estar sentado",
        "Sentimientos de desvalorización o falta de valor",
        "Sensación de que la gente se aprovechará de usted si la deja",
        "Sentimientos de culpa por cosas del pasado",
        "La idea de que algo anda mal en su mente"
    ]

    items = [{"id": i+1, "texto": f"{i+1}. {txt}"} for i, txt in enumerate(textos)]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'BSI'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'BSI',
            'BSI — Inventario Breve de Síntomas (53 Ítems)',
            'BSI',
            'Inventarios de Síntomas',
            'Versión breve de 53 ítems (Derogatis & Melisaratos / Ruipérez et al.) que evalúa 9 dimensiones de malestar sintomático y 3 índices globales (GSI, PST, PSDI) con baremos normativos.',
            'Por favor lea cada problema y seleccione la opción que mejor describa cuánto le ha molestado o preocupado durante los últimos 7 días (incluyendo hoy).',
            json.dumps(escala, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
    db.commit()

def process_bsi_scoring(answers, patient_info=None):
    """
    Algoritmo de puntuación e interpretación del BSI (53 ítems de Derogatis & Melisaratos).
    9 dimensiones primarias, 4 ítems adicionales y 3 índices globales (GSI, PST, PSDI).
    Criterio de caso clínico (Derogatis, 1993): GSI T >= 63 o al menos 2 dimensiones con T >= 63.
    """
    dims = {
        "SOM": ("Somatización", [2, 7, 23, 29, 30, 33, 37]),
        "OBS": ("Obsesión-Compulsión", [5, 15, 26, 27, 32, 36]),
        "SI":  ("Sensibilidad Interpersonal", [20, 21, 22, 42]),
        "DEP": ("Depresión", [9, 16, 17, 18, 35, 50]),
        "ANS": ("Ansiedad", [1, 12, 19, 38, 45, 49]),
        "HOS": ("Hostilidad", [6, 13, 40, 41, 46]),
        "FOB": ("Ansiedad Fóbica", [8, 28, 31, 43, 47]),
        "PAR": ("Ideación Paranoide", [4, 10, 24, 48, 51]),
        "PSI": ("Psicoticismo", [3, 14, 34, 44, 53])
    }
    adicionales = [11, 25, 39, 52]

    total_sum = 0
    pst = 0

    for item_id in range(1, 54):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            try:
                v = int(float(val))
                total_sum += v
                if v > 0:
                    pst += 1
            except (ValueError, TypeError):
                pass

    gsi = round(total_sum / 53.0, 2)
    psdi = round(total_sum / float(pst), 2) if pst > 0 else 0.0

    # Determinación del grupo de baremo (Adolescentes 13-19 vs Adultos 20+ | Género)
    edad = None
    genero_str = ''
    if patient_info and isinstance(patient_info, dict):
        try:
            if patient_info.get('edad') is not None:
                edad = int(patient_info['edad'])
        except (ValueError, TypeError):
            pass
        genero_str = (patient_info.get('genero') or '').strip().lower()

    is_male = (
        genero_str in ['m', 'masculino', 'hombre', 'varon', 'varón']
        or any(genero_str.startswith(g) for g in ['masc', 'homb', 'var'])
    )
    is_adol = (edad is not None and 13 <= edad <= 19)

    if is_adol:
        group_key = 'adol_masc' if is_male else 'adol_fem'
        group_label = f"Adolescentes ({'Varones' if is_male else 'Mujeres'}, 13-19 años)"
    else:
        group_key = 'adult_masc' if is_male else 'adult_fem'
        group_label = f"Adultos ({'Varones' if is_male else 'Mujeres'}, Población General)"

    norm_table = BSI_DEROGATIS_NORMS.get(group_key, BSI_DEROGATIS_NORMS['adult_fem'])

    gsi_m, gsi_s = norm_table['GSI']
    pst_m, pst_s = norm_table['PST']
    psdi_m, psdi_s = norm_table['PSDI']

    t_gsi = calc_bsi_t_score(gsi, gsi_m, gsi_s)
    t_pst = calc_bsi_t_score(pst, pst_m, pst_s)
    t_psdi = calc_bsi_t_score(psdi, psdi_m, psdi_s)

    dim_scores = {}
    elevated_dims = []

    for dcode, (dtitle, item_list) in dims.items():
        dsum = 0
        for it in item_list:
            key = str(it)
            val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{it}")
            if val is not None:
                try:
                    dsum += int(float(val))
                except (ValueError, TypeError):
                    pass
        prom = round(dsum / float(len(item_list)), 2)
        dm, ds = norm_table.get(dcode, (0.4, 0.5))
        dt = calc_bsi_t_score(prom, dm, ds)
        is_elevated = (dt >= 63)
        if is_elevated:
            elevated_dims.append(dtitle)
        alert_tag = " ⚠️ [RIESGO]" if is_elevated else ""
        dim_scores[f"{dtitle} ({dcode})"] = f"Media: {prom} (Suma: {dsum}/{len(item_list)*4}) | T={dt}{alert_tag}"

    # Criterio clínico de Derogatis: GSI T >= 63 o >= 2 dimensiones primarias T >= 63
    is_clinical_case = (t_gsi >= 63) or (len(elevated_dims) >= 2)

    if is_clinical_case:
        classification = f"⚠️ CASO CLÍNICO / EN RIESGO (Criterio Derogatis: GSI T={t_gsi} o {len(elevated_dims)} dimensiones ≥ 63)"
    elif len(elevated_dims) == 1:
        classification = f"Sintomatología Elevada en Dimensión Aislada ({elevated_dims[0]}, T≥63)"
    elif t_gsi >= 55:
        classification = f"Malestar Sintomático Subclínico / Moderado (T={t_gsi})"
    else:
        classification = f"Normal / Sin Riesgo Clínico Significativo (T={t_gsi})"

    subscales = {
        "Índice de Severidad Global (GSI)": f"{gsi} | T={t_gsi} ({'⚠️ En Riesgo' if t_gsi >= 63 else 'Normal'})",
        "Total de Síntomas Positivos (PST)": f"{pst}/53 ítems | T={t_pst}",
        "Índice de Malestar Positivo (PSDI)": f"{psdi} | T={t_psdi}",
        "Baremo Aplicado": f"{group_label} (Derogatis 1993 / Ruipérez et al. 2001)",
        **dim_scores
    }

    elevated_str = f" Dimensiones en riesgo (T≥63): {', '.join(elevated_dims)}." if elevated_dims else " Ninguna dimensión primaria supera el umbral clínico (T<63)."
    interpretation = (
        f"Evaluación BSI ({group_label}): "
        f"Índice de Severidad Global (GSI): {gsi} (T={t_gsi}). "
        f"Total de Síntomas Positivos (PST): {pst}/53 ítems (T={t_pst}). "
        f"Índice de Malestar Positivo (PSDI): {psdi} (T={t_psdi}). "
        f"{classification}.{elevated_str}"
    )

    return float(gsi), subscales, classification, interpretation


def ensure_beck_bhs_definition(db):
    cursor = db.cursor()
    escala = [
        {"val": "V", "text": "Verdadero"},
        {"val": "F", "text": "Falso"}
    ]

    items = [
        {"id": 1, "texto": "1. Espero el futuro con esperanza y entusiasmo."},
        {"id": 2, "texto": "2. Puedo darme por vencido, renunciar, ya que no puedo hacer mejor las cosas por mí mismo."},
        {"id": 3, "texto": "3. Cuando las cosas van mal me alivia saber que no pueden permanecer así para siempre."},
        {"id": 4, "texto": "4. No puedo imaginar cómo será mi vida dentro de diez años."},
        {"id": 5, "texto": "5. Tengo suficiente tiempo para lograr las cosas que más deseo hacer."},
        {"id": 6, "texto": "6. En el futuro, espero lograr lo que me preocupa más."},
        {"id": 7, "texto": "7. Mi futuro me parece oscuro e incierto."},
        {"id": 8, "texto": "8. Espero conseguir más cosas buenas de la vida que lo que la persona promedio consigue."},
        {"id": 9, "texto": "9. Realmente no puedo conseguir un buen descanso y no hay razón por la cual debiera intentar conseguirlo."},
        {"id": 10, "texto": "10. Mis pasadas experiencias me han preparado bien para el futuro."},
        {"id": 11, "texto": "11. Todo lo que veo delante de mí parece más desdicha que felicidad."},
        {"id": 12, "texto": "12. No espero conseguir lo que realmente quiero."},
        {"id": 13, "texto": "13. Cuando miro hacia el futuro, espero ser más feliz que lo que soy ahora."},
        {"id": 14, "texto": "14. Las cosas no van a resultar como yo quiero."},
        {"id": 15, "texto": "15. Tengo gran fe en el futuro."},
        {"id": 16, "texto": "16. Nunca consigo lo que quiero, así que es tonto querer algo."},
        {"id": 17, "texto": "17. Es muy poco probable que obtenga alguna satisfacción real en el futuro."},
        {"id": 18, "texto": "18. El futuro me parece vago e incierto."},
        {"id": 19, "texto": "19. Puedo esperar más tiempos buenos que tiempos malos."},
        {"id": 20, "texto": "20. No tiene sentido intentar conseguir algo que quiero porque probablemente no lo lograré."}
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code IN ('BECK-BHS', 'BHS')")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'BECK-BHS',
            'BHS — Escala de Desesperanza de Beck',
            'BHS',
            'Depresión y Ansiedad',
            'Inventario de 20 frases Verdadero/Falso diseñado para evaluar las actitudes negativas y desesperanza hacia el futuro.',
            'Por favor lea cada una de las siguientes afirmaciones y señale si es Verdadero o Falso según su situación personal.',
            json.dumps(escala, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
        db.commit()

def process_beck_bhs_scoring(answers):
    v_items = {2, 4, 7, 9, 11, 12, 14, 16, 17, 18, 20}
    f_items = {1, 3, 5, 6, 8, 10, 13, 15, 19}

    total_score = 0
    valid_count = 0

    for item_id in range(1, 21):
        key = str(item_id)
        val = answers.get(key) if answers.get(key) is not None else answers.get(f"item_{item_id}")
        if val is not None:
            v_str = str(val).strip().upper()
            if item_id in v_items and v_str in ('V', 'VERDADERO', '1', 'TRUE'):
                total_score += 1
            elif item_id in f_items and v_str in ('F', 'FALSO', '0', '2', 'FALSE'):
                total_score += 1
            valid_count += 1

    if total_score <= 3:
        classification = "Desesperanza Mínima / Ausente (Rango Normal)"
        interpretation = f"Puntuación Bruta: {total_score}/20 pts. Indicadores de actitud positiva y esperanza razonable hacia el futuro."
    elif 4 <= total_score <= 8:
        classification = "Desesperanza Leve"
        interpretation = f"Puntuación Bruta: {total_score}/20 pts. Leve pesimismo o duda situacional sobre el futuro. Se sugiere monitoreo de afecto."
    elif 9 <= total_score <= 14:
        classification = "Desesperanza Moderada"
        interpretation = f"Puntuación Bruta: {total_score}/20 pts. Presencia de desesperanza moderada. Punto de corte clínico alcanzado (≥8). Se recomienda evaluación de ideación afectiva."
    else:
        classification = "Desesperanza Severa / Alto Riesgo Clínico"
        interpretation = f"Puntuación Bruta: {total_score}/20 pts. Indicadores de desesperanza severa y actitud negativa marcada hacia el futuro. Factor de riesgo clínico significativo que requiere contención inmediata."

    subscales = {
        "Puntuación de Desesperanza (BHS)": f"{total_score} / 20 pts",
        "Reactivos Respondidos": f"{valid_count} / 20"
    }

    return float(total_score), subscales, classification, interpretation

def ensure_mmpi2_definition(db):
    cursor = db.cursor()
    escala = [
        {"val": "V", "text": "Verdadero"},
        {"val": "F", "text": "Falso"}
    ]

    items = []
    items_file = os.path.join(os.path.dirname(__file__), 'static', 'test_materials', 'mmpi2_clean_items.json')
    if os.path.exists(items_file):
        try:
            with open(items_file, 'r', encoding='utf-8') as f:
                items = json.load(f)
        except Exception as _e:
            print("Error cargando mmpi2_clean_items.json:", _e)

    cursor.execute("SELECT code FROM tests_definiciones WHERE code IN ('MMPI-2', 'MMPI2', 'MMPI')")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'MMPI-2',
            'MMPI-2 — Inventario Multifásico de Personalidad de Minnesota',
            'MMPI-2',
            'Personalidad y Psicopatología',
            'Inventario clínico estandarizado de 567 reactivos V/F para la evaluación multiaxial de la personalidad, validez y psicopatología.',
            'Por favor responda cada frase seleccionando Verdadero o Falso según se aplique a su caso.',
            json.dumps(escala, ensure_ascii=False),
            json.dumps(items, ensure_ascii=False)
        ))
        db.commit()

def ensure_new_latin_tests_definitions(db):
    cursor = db.cursor()
    
    # 1. RCMAS-2
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'RCMAS-2'")
    if not cursor.fetchone():
        rcmas_opciones = [{"val": 1, "text": "Sí"}, {"val": 0, "text": "No"}]
        rcmas_items = [
            {"id": 1, "texto": "Me preocupan las cosas del colegio o mis responsabilidades."},
            {"id": 2, "texto": "Me canso fácilmente durante el día."},
            {"id": 3, "texto": "Muchas personas son celosas o exigentes conmigo."},
            {"id": 4, "texto": "Me da miedo cuando alguien se molesta o se enoja conmigo."},
            {"id": 5, "texto": "Siento que las demás personas son más inteligentes que yo."},
            {"id": 6, "texto": "Me cuesta conciliar el sueño por las noches pensando en el día."},
            {"id": 7, "texto": "Siento que la gente me juzga o me observa constantemente."},
            {"id": 8, "texto": "A veces siento agitación o que no puedo respirar bien."},
            {"id": 9, "texto": "Siempre soy amable con todas las personas sin excepción."},
            {"id": 10, "texto": "Siento malestar de estómago con frecuencia cuando estoy nervioso(a)."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'RCMAS-2', 'RCMAS-2 — Escala de Ansiedad Manifiesta en Niños Revisada', 'RCMAS-2', 'Clínica e Infantil',
            'Evaluación estandarizada de reactivos para detectar niveles de ansiedad fisiológica, inquietud e hipersensibilidad en niños y adolescentes.',
            'Por favor lee cada frase y selecciona "Sí" si describe cómo te sientes habitualmente o "No" si no te describe.',
            json.dumps(rcmas_opciones, ensure_ascii=False), json.dumps(rcmas_items, ensure_ascii=False)
        ))

    # 2. CDS-CTI
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'CDS-CTI'")
    if not cursor.fetchone():
        cds_opciones = [
            {"val": 1, "text": "En absoluto"}, {"val": 2, "text": "Un poco"},
            {"val": 3, "text": "Moderadamente"}, {"val": 4, "text": "Mucho"}, {"val": 5, "text": "Totalmente de acuerdo"}
        ]
        cds_items = [
            {"id": 1, "texto": "Si algo malo puede pasar, estoy seguro de que me pasará a mí."},
            {"id": 2, "texto": "Si no hago las cosas perfectamente, entonces considero que he fracasado."},
            {"id": 3, "texto": "Sé exactamente lo que la gente piensa negativamente de mí sin necesidad de preguntarlo."},
            {"id": 4, "texto": "Un solo error arruina todo el trabajo positivo que he realizado previamente."},
            {"id": 5, "texto": "Siento que si muestro debilidad o dudas, los demás se aprovecharán de mí."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'CDS-CTI', 'CDS / CTI — Cuestionario de Distorsiones Cognitivas', 'CDS', 'Cognición y Estrés',
            'Evaluación autoadministrada de pensamientos automáticos y errores en el procesamiento cognitivo.',
            'Selecciona el nivel en el que estos pensamientos se presentan en tu vida cotidiana.',
            json.dumps(cds_opciones, ensure_ascii=False), json.dumps(cds_items, ensure_ascii=False)
        ))

    # 3. CSI
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'CSI'")
    if not cursor.fetchone():
        csi_opciones = [
            {"val": 0, "text": "En absoluto"}, {"val": 1, "text": "Algo"},
            {"val": 2, "text": "Bastante"}, {"val": 3, "text": "Mucho"}, {"val": 4, "text": "Totalmente"}
        ]
        csi_items = [
            {"id": 1, "texto": "Luché por resolver la situación buscando información y soluciones reales."},
            {"id": 2, "texto": "Me culpé por lo sucedido y me sentí responsable del malestar."},
            {"id": 3, "texto": "Expresé mis emociones abiertamente para desahogarme con otros."},
            {"id": 4, "texto": "Deseé que la situación desapareciera milagrosamente sin tener que enfrentarla."},
            {"id": 5, "texto": "Busqué el consejo y apoyo de personas cercanas o profesionales."},
            {"id": 6, "texto": "Traté de ver el lado positivo y aprender de la experiencia difícil."},
            {"id": 7, "texto": "Traté de no pensar en el problema y distraerme con otras actividades."},
            {"id": 8, "texto": "Me aislé de los demás para evitar hablar del tema o sentirme juzgado(a)."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'CSI', 'CSI — Cuestionario de Estrategias de Afrontamiento', 'CSI', 'Cognición y Estrés',
            'Evaluación de 40 ítems Likert para cuantificar 8 estilos de afrontamiento ante situaciones estresantes.',
            'Indica en qué medida utilizas cada una de estas formas de afrontar los problemas.',
            json.dumps(csi_opciones, ensure_ascii=False), json.dumps(csi_items, ensure_ascii=False)
        ))

    # 4. DVQ-R
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'DVQ-R'")
    if not cursor.fetchone():
        dvq_opciones = [
            {"val": 0, "text": "Nunca"}, {"val": 1, "text": "A veces"},
            {"val": 2, "text": "Frecuentemente"}, {"val": 3, "text": "Casi siempre"}, {"val": 4, "text": "Siempre"}
        ]
        dvq_items = [
            {"id": 1, "texto": "Mi pareja ignora mis sentimientos o se muestra distante sin razón."},
            {"id": 2, "texto": "Mi pareja me insulta, descalifica o me ridiculiza en privado o frente a otros."},
            {"id": 3, "texto": "Mi pareja intenta controlar con quién hablo, cómo me visto o a dónde voy."},
            {"id": 4, "texto": "Mi pareja ha llegado a empujarme, sujetarme con fuerza o agredirme físicamente."},
            {"id": 5, "texto": "Mi pareja me presiona a tener relaciones o conductas sexuales no deseadas."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'DVQ-R', 'DVQ-R — Cuestionario de Violencia en el Noviazgo', 'DVQ-R', 'Pareja y Violencia',
            'Evaluación estandarizada de 20 ítems para detectar conductas de abuso físico, verbal, coercitivo y sexual en relaciones de pareja.',
            'Responde con qué frecuencia se presentan o se han presentado estas situaciones con tu pareja.',
            json.dumps(dvq_opciones, ensure_ascii=False), json.dumps(dvq_items, ensure_ascii=False)
        ))

    # 5. EAQ
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'EAQ'")
    if not cursor.fetchone():
        eaq_opciones = [
            {"val": 1, "text": "No es verdad"}, {"val": 2, "text": "Un poco verdad"}, {"val": 3, "text": "Muy verdad"}
        ]
        eaq_items = [
            {"id": 1, "texto": "Me resulta fácil identificar si me siento triste, alegre o molesto(a)."},
            {"id": 2, "texto": "Presto atención a cómo reacciona mi cuerpo cuando me siento estresado(a)."},
            {"id": 3, "texto": "Prefiero no mostrar mis emociones reales frente a otras personas."},
            {"id": 4, "texto": "A veces no entiendo la causa exacta por la que me siento de cierta manera."},
            {"id": 5, "texto": "Me resulta fácil hablar sobre mis sentimientos con personas en las que confío."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'EAQ', 'EAQ — Cuestionario de Conciencia Emocional Infanto-Juvenil', 'EAQ', 'Clínica e Infantil',
            'Evaluación para identificar diferenciación de emociones, atención a señales emocionales y ocultación emocional.',
            'Indica qué tan cierta es cada afirmación respecto a ti.',
            json.dumps(eaq_opciones, ensure_ascii=False), json.dumps(eaq_items, ensure_ascii=False)
        ))

    # 6. CUSES-SAS
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'CUSES-SAS'")
    if not cursor.fetchone():
        cuses_opciones = [
            {"val": 1, "text": "Totalmente en desacuerdo"}, {"val": 2, "text": "En desacuerdo"},
            {"val": 3, "text": "Neutral"}, {"val": 4, "text": "De acuerdo"}, {"val": 5, "text": "Totalmente de acuerdo"}
        ]
        cuses_items = [
            {"id": 1, "texto": "Me siento seguro(a) para proponer abiertamente el uso de métodos de protección a mi pareja."},
            {"id": 2, "texto": "Tengo la capacidad de negarme a tener relaciones si no se cuenta con la protección adecuada."},
            {"id": 3, "texto": "Puedo conversar libremente sobre salud sexual y prevención con mi pareja."},
            {"id": 4, "texto": "Sé cómo adquirir y utilizar correctamente los métodos de cuidado e higiene sexual."},
            {"id": 5, "texto": "Me siento cómodo(a) expresando mis límites personales y preferencias en la intimidad."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'CUSES-SAS', 'CUSES / SAS — Autoeficacia y Asertividad Sexual', 'CUSES', 'Salud y Sexología',
            'Evaluación de autoeficacia en salud sexual, prevención de ITS y capacidad de negociación/asertividad en la conducta sexual.',
            'Selecciona tu grado de acuerdo con cada afirmación sobre tu confianza en situaciones de salud sexual.',
            json.dumps(cuses_opciones, ensure_ascii=False), json.dumps(cuses_items, ensure_ascii=False)
        ))
    db.commit()

def ensure_new_sexology_and_cognitive_tests_definitions(db):
    cursor = db.cursor()

    # 1. SWLS — Escala de Satisfacción con la Vida (Diener)
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'SWLS'")
    if not cursor.fetchone():
        swls_opciones = [
            {"val": 1, "text": "1 - Totalmente en desacuerdo"},
            {"val": 2, "text": "2 - En desacuerdo"},
            {"val": 3, "text": "3 - Ligeramente en desacuerdo"},
            {"val": 4, "text": "4 - Ni de acuerdo ni en desacuerdo"},
            {"val": 5, "text": "5 - Ligeramente de acuerdo"},
            {"val": 6, "text": "6 - De acuerdo"},
            {"val": 7, "text": "7 - Totalmente de acuerdo"}
        ]
        swls_items = [
            {"id": 1, "texto": "En la mayoría de los aspectos, mi vida es como yo quiero que sea."},
            {"id": 2, "texto": "Las condiciones de mi vida son excelentes."},
            {"id": 3, "texto": "Estoy satisfecho(a) con mi vida."},
            {"id": 4, "texto": "Hasta ahora, he conseguido las cosas que son importantes para mí en la vida."},
            {"id": 5, "texto": "Si pudiera vivir mi vida de nuevo, no cambiaría casi nada."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'SWLS', 'SwLS — Escala de Satisfacción con la Vida (Diener)', 'SwLS', 'Bienestar y Calidad de Vida',
            'Evaluación psicométrica cuantitativa de 5 reactivos para medir el juicio cognitivo global sobre la satisfacción con la propia vida.',
            'Por favor lea cada una de las 5 afirmaciones y seleccione la opción que mejor refleje su nivel de acuerdo o desacuerdo.',
            json.dumps(swls_opciones, ensure_ascii=False), json.dumps(swls_items, ensure_ascii=False)
        ))

    # 2. SHIM / IIEF-5 — Inventario de Salud Sexual para Hombres
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'SHIM'")
    if not cursor.fetchone():
        shim_opciones = [
            {"val": 1, "text": "1 - Muy bajo / Casi nunca o nunca / Extremadamente difícil"},
            {"val": 2, "text": "2 - Bajo / Pocas veces / Muy difícil"},
            {"val": 3, "text": "3 - Moderado / A veces / Difícil"},
            {"val": 4, "text": "4 - Alto / La mayoría de las veces / Algo difícil"},
            {"val": 5, "text": "5 - Muy alto / Casi siempre o siempre / No fue difícil"}
        ]
        shim_items = [
            {"id": 1, "texto": "¿Cómo calificaría su grado de confianza en poder conseguir y mantener una erección?"},
            {"id": 2, "texto": "Cuando tuvo erecciones con estímulo sexual, ¿con qué frecuencia fueron lo suficientemente rígidas para la penetración?"},
            {"id": 3, "texto": "Durante la relación sexual, ¿con qué frecuencia pudo mantener su erección después de haber penetrado a su pareja?"},
            {"id": 4, "texto": "Durante la relación sexual, ¿qué tan difícil le resultó mantener su erección hasta el final de la relación?"},
            {"id": 5, "texto": "Cuando intentó la relación sexual, ¿con qué frecuencia se sintió satisfecho en general?"}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'SHIM', 'SHIM / IIEF-5 — Inventario de Salud Sexual para Hombres', 'SHIM', 'Sexología y Salud Sexual',
            'Herramienta clínica abreviada de 5 reactivos para la evaluación y estadificación de la función eréctil y salud sexual masculina.',
            'Responda a las siguientes 5 preguntas eligiendo la respuesta que mejor describa su situación durante los últimos 6 meses.',
            json.dumps(shim_opciones, ensure_ascii=False), json.dumps(shim_items, ensure_ascii=False)
        ))

    # 3. NSSS-S — Nueva Escala de Satisfacción Sexual (Forma Corta)
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'NSSS-S'")
    if not cursor.fetchone():
        nsss_opciones = [
            {"val": 1, "text": "1 - Nada satisfecho(a)"},
            {"val": 2, "text": "2 - Poco satisfecho(a)"},
            {"val": 3, "text": "3 - Moderadamente satisfecho(a)"},
            {"val": 4, "text": "4 - Muy satisfecho(a)"},
            {"val": 5, "text": "5 - Extremadamente satisfecho(a)"}
        ]
        nsss_items = [
            {"id": 1, "texto": "La intensidad de mis sensaciones sexuales en el cuerpo."},
            {"id": 2, "texto": "El nivel y frecuencia de mi deseo sexual."},
            {"id": 3, "texto": "La frecuencia de mis orgasmos."},
            {"id": 4, "texto": "Mi capacidad para alcanzar el orgasmo."},
            {"id": 5, "texto": "Mi grado de libertad e inhibición sexual."},
            {"id": 6, "texto": "El equilibrio entre lo que doy y recibo en la intimidad."},
            {"id": 7, "texto": "La variedad de nuestras actividades y prácticas sexuales."},
            {"id": 8, "texto": "La frecuencia de nuestras relaciones o encuentros sexuales."},
            {"id": 9, "texto": "El comportamiento y respuesta de mi pareja durante el acto sexual."},
            {"id": 10, "texto": "La estimulación sexual y placer que le proporciono a mi pareja."},
            {"id": 11, "texto": "La iniciativa y entusiasmo de mi pareja para la actividad sexual."},
            {"id": 12, "texto": "El nivel de conexión y cercanía emocional durante la intimidad."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'NSSS-S', 'NSSS-S — Nueva Escala de Satisfacción Sexual (Forma Corta)', 'NSSS-S', 'Sexología y Salud Sexual',
            'Evaluación psicométrica de 12 ítems Likert para medir la satisfacción sexual en dimensiones egocéntrica y centrada en la pareja.',
            'Valore el grado de satisfacción que le producen los siguientes aspectos de su vida sexual durante los últimos 6 meses.',
            json.dumps(nsss_opciones, ensure_ascii=False), json.dumps(nsss_items, ensure_ascii=False)
        ))

    # 4. FSFI — Índice de Función Sexual Femenina
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'FSFI'")
    if not cursor.fetchone():
        fsfi_opciones = [
            {"val": 1, "text": "1 - Muy bajo / Casi nunca o nunca / Extremadamente difícil"},
            {"val": 2, "text": "2 - Bajo / Pocas veces / Muy difícil"},
            {"val": 3, "text": "3 - Moderado / A veces / Difícil"},
            {"val": 4, "text": "4 - Alto / La mayoría de las veces / Algo difícil"},
            {"val": 5, "text": "5 - Muy alto / Casi siempre o siempre / No fue difícil"}
        ]
        fsfi_items = [
            {"id": 1, "texto": "¿Con qué frecuencia sintió deseo o interés sexual en las últimas 4 semanas?"},
            {"id": 2, "texto": "¿Cómo calificaría su nivel de deseo o interés sexual?"},
            {"id": 3, "texto": "¿Con qué frecuencia se sintió excitada sexualmente durante la actividad sexual?"},
            {"id": 4, "texto": "¿Cómo calificaría su nivel de excitación sexual durante la actividad sexual?"},
            {"id": 5, "texto": "¿Qué tan confiada se sintió de lograr la excitación sexual?"},
            {"id": 6, "texto": "¿Con qué frecuencia estuvo satisfecha con su excitación sexual?"},
            {"id": 7, "texto": "¿Con qué frecuencia se lubricó (humedeció) durante la actividad sexual?"},
            {"id": 8, "texto": "¿Qué tan difícil fue mantener la lubricación hasta completar la relación?"},
            {"id": 9, "texto": "¿Con qué frecuencia mantuvo su lubricación hasta el final?"},
            {"id": 10, "texto": "¿Con qué frecuencia alcanzó el orgasmo al estar sexualmente estimulada?"},
            {"id": 11, "texto": "¿Qué tan difícil fue para usted alcanzar el orgasmo?"},
            {"id": 12, "texto": "¿Qué tan satisfecha estuvo con su capacidad para alcanzar el orgasmo?"},
            {"id": 13, "texto": "¿Qué tan satisfecha estuvo con el nivel de cercanía emocional con su pareja?"},
            {"id": 14, "texto": "¿Qué tan satisfecha estuvo con su relación sexual en general?"},
            {"id": 15, "texto": "¿Qué tan satisfecha estuvo con su vida sexual en general?"},
            {"id": 16, "texto": "¿Con qué frecuencia sintió dolor o malestar durante o después de la penetración?"},
            {"id": 17, "texto": "¿Con qué frecuencia sintió dolor intenso durante la penetración?"},
            {"id": 18, "texto": "¿Cómo calificaría el nivel de dolor o molestia durante la relación sexual?"},
            {"id": 19, "texto": "¿Con qué frecuencia el dolor impidió continuar con la relación sexual?"}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'FSFI', 'FSFI — Índice de Función Sexual Femenina', 'FSFI', 'Sexología y Salud Sexual',
            'Cuestionario clínico multidimensional de 19 ítems para evaluar deseo, excitación, lubricación, orgasmo, satisfacción y dolor femenino.',
            'Por favor responda a las siguientes preguntas según su vivencia sexual durante las últimas 4 semanas.',
            json.dumps(fsfi_opciones, ensure_ascii=False), json.dumps(fsfi_items, ensure_ascii=False)
        ))

    # 5. MMSE — Mini-Mental State Examination (Folstein / Lobo)
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'MMSE'")
    if not cursor.fetchone():
        mmse_opciones = [
            {"val": 1, "text": "1 - Correcto / Presente (1 punto)"},
            {"val": 0, "text": "0 - Incorrecto / Ausente (0 puntos)"}
        ]
        mmse_items = [
            {"id": 1, "texto": "Orientación Temporal: Año correcto."},
            {"id": 2, "texto": "Orientación Temporal: Estación del año correcta."},
            {"id": 3, "texto": "Orientación Temporal: Día del mes correcto."},
            {"id": 4, "texto": "Orientación Temporal: Día de la semana correcto."},
            {"id": 5, "texto": "Orientación Temporal: Mes correcto."},
            {"id": 6, "texto": "Orientación Espacial: País correcto."},
            {"id": 7, "texto": "Orientación Espacial: Provincia / Estado / Región correcta."},
            {"id": 8, "texto": "Orientación Espacial: Ciudad / Municipio correcto."},
            {"id": 9, "texto": "Orientación Espacial: Lugar u hospital / consultorio correcto."},
            {"id": 10, "texto": "Orientación Espacial: Planta / Piso o habitación correcta."},
            {"id": 11, "texto": "Fijación / Memoria Inmediata: Repite palabra 1 (ej: Peseta / Manzana)."},
            {"id": 12, "texto": "Fijación / Memoria Inmediata: Repite palabra 2 (ej: Caballo / Mesa)."},
            {"id": 13, "texto": "Fijación / Memoria Inmediata: Repite palabra 3 (ej: Manzana / Moneda)."},
            {"id": 14, "texto": "Atención y Cálculo: Resta 100 - 7 (93)."},
            {"id": 15, "texto": "Atención y Cálculo: Resta 93 - 7 (86)."},
            {"id": 16, "texto": "Atención y Cálculo: Resta 86 - 7 (79)."},
            {"id": 17, "texto": "Atención y Cálculo: Resta 79 - 7 (72)."},
            {"id": 18, "texto": "Atención y Cálculo: Resta 72 - 7 (65)."},
            {"id": 19, "texto": "Recuerdo Diferido: Recuerda palabra 1."},
            {"id": 20, "texto": "Recuerdo Diferido: Recuerda palabra 2."},
            {"id": 21, "texto": "Recuerdo Diferido: Recuerda palabra 3."},
            {"id": 22, "texto": "Lenguaje (Denominación): Nombrar correctamente un Reloj."},
            {"id": 23, "texto": "Lenguaje (Denominación): Nombrar correctamente un Lápiz."},
            {"id": 24, "texto": "Lenguaje (Repetición): Repetir la frase: 'Ni sí, ni no, ni peros'."},
            {"id": 25, "texto": "Lenguaje (Comprensión 3 Tiempos): Toma el papel con la mano derecha."},
            {"id": 26, "texto": "Lenguaje (Comprensión 3 Tiempos): Dóblalo por la mitad."},
            {"id": 27, "texto": "Lenguaje (Comprensión 3 Tiempos): Ponlo en el suelo / mesa."},
            {"id": 28, "texto": "Lenguaje (Lectura): Lee y ejecuta la orden escrita ('Cierre los ojos')."},
            {"id": 29, "texto": "Lenguaje (Escritura): Escribe una frase completa con sentido."},
            {"id": 30, "texto": "Visoconstrucción (Copia): Copia correctamente el dibujo de dos pentágonos intersectados."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'MMSE', 'MMSE — Mini-Mental State Examination (Folstein)', 'MMSE', 'Neuropsicología y Capacidad Intelectual',
            'Evaluación neuropsicológica cuantitativa de 30 puntos para el cribado y seguimiento del deterioro cognitivo y memoria.',
            'Coteje el desempeño del consultante en cada uno de los 30 ítems evaluados marcando 1 para respuesta correcta y 0 para incorrecta.',
            json.dumps(mmse_opciones, ensure_ascii=False), json.dumps(mmse_items, ensure_ascii=False)
        ))

    # 6. AtAS — Escala de Adaptación al Envejecimiento
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'AtAS'")
    if not cursor.fetchone():
        atas_opciones = [
            {"val": 1, "text": "1 - En total desacuerdo"},
            {"val": 2, "text": "2 - En desacuerdo"},
            {"val": 3, "text": "3 - Ni de acuerdo ni en desacuerdo"},
            {"val": 4, "text": "4 - De acuerdo"},
            {"val": 5, "text": "5 - Totalmente de acuerdo"}
        ]
        atas_items = [
            {"id": 1, "texto": "Siento que mi vida tiene sentido y metas claras en esta etapa."},
            {"id": 2, "texto": "Mantengo entusiasmo por aprender y realizar actividades nuevas."},
            {"id": 3, "texto": "Me siento en paz con los logros y elecciones de mi pasado."},
            {"id": 4, "texto": "Acepto los cambios naturales de mi cuerpo con tranquilidad."},
            {"id": 5, "texto": "Cuento con familiares o amigos a quienes puedo recurrir si necesito ayuda."},
            {"id": 6, "texto": "Mantengo autonomía e independencia en mis decisiones cotidianas."},
            {"id": 7, "texto": "Siento que la sociedad valora la experiencia de los adultos mayores."},
            {"id": 8, "texto": "Conservo una perspectiva optimista sobre mi futuro."},
            {"id": 9, "texto": "Tengo actividades de ocio y convivencia que disfruto plenamente."},
            {"id": 10, "texto": "Me adapto con flexibilidad a las transformaciones de mi entorno."}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'AtAS', 'AtAS — Escala de Adaptación al Envejecimiento', 'AtAS', 'Psicogerontología y Salud',
            'Evaluación psicométrica de reactivos Likert para medir propósito, adaptación emocional, salud y apoyo social en adultos mayores.',
            'Marque su grado de acuerdo con cada afirmación respecto a su vivencia del envejecimiento y etapa actual.',
            json.dumps(atas_opciones, ensure_ascii=False), json.dumps(atas_items, ensure_ascii=False)
        ))

    # 7. BSSC — Lista de Chequeo Breve de Síntomas Sexuales
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'BSSC'")
    if not cursor.fetchone():
        bssc_opciones = [
            {"val": 1, "text": "Sí"},
            {"val": 0, "text": "No"}
        ]
        bssc_items = [
            {"id": 1, "texto": "¿Está satisfecho(a) con su vida sexual actual?"},
            {"id": 2, "texto": "Si no está satisfecho(a), ¿ha notado alguna dificultad en su deseo, excitación, erección o lubricación?"},
            {"id": 3, "texto": "¿Ha experimentado dolor o dificultad para alcanzar el orgasmo durante la intimidad?"},
            {"id": 4, "texto": "¿Le gustaría recibir orientación o abordar estos síntomas en consulta clínica?"}
        ]
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'BSSC', 'BSSC — Lista de Chequeo Breve de Síntomas Sexuales', 'BSSC', 'Sexología y Salud Sexual',
            'Herramienta de cribado clínico rápido de 4 ítems para la identificación temprana de inquietudes o síntomas sexuales.',
            'Seleccione Sí o No para cada una de las 4 preguntas de tamizaje inicial.',
            json.dumps(bssc_opciones, ensure_ascii=False), json.dumps(bssc_items, ensure_ascii=False)
        ))

    db.commit()

def process_swls_scoring(answers):
    score = 0
    for i in range(1, 6):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: score += int(v)
        except: pass
    if score >= 30: cls = "Extremadamente Satisfecho(a)"
    elif score >= 25: cls = "Satisfecho(a)"
    elif score >= 20: cls = "Ligeramente Satisfecho(a)"
    elif score >= 15: cls = "Ligeramente por debajo de la media"
    elif score >= 10: cls = "Insatisfecho(a)"
    else: cls = "Extremadamente Insatisfecho(a)"
    interp = f"Puntuación Total SWLS: {score}/35. Clasificación: {cls}."
    return score, {'Puntuacion_Total': score}, cls, interp

def process_shim_scoring(answers):
    score = 0
    for i in range(1, 6):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: score += int(v)
        except: pass
    if score >= 22: cls = "Sin Disfunción Eréctil (Función Normal)"
    elif score >= 17: cls = "Disfunción Eréctil Leve"
    elif score >= 12: cls = "Disfunción Eréctil Leve a Moderada"
    elif score >= 8: cls = "Disfunción Eréctil Moderada"
    else: cls = "Disfunción Eréctil Grave"
    interp = f"Puntuación Total SHIM / IIEF-5: {score}/25. Clasificación: {cls}."
    return score, {'Puntuacion_Total': score}, cls, interp

def process_nsss_s_scoring(answers):
    ego_score, partner_score = 0, 0
    for i in range(1, 7):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: ego_score += int(v)
        except: pass
    for i in range(7, 13):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: partner_score += int(v)
        except: pass
    total_score = ego_score + partner_score
    if total_score >= 48: cls = "Alta Satisfacción Sexual"
    elif total_score >= 36: cls = "Satisfacción Sexual Moderada"
    else: cls = "Baja Satisfacción Sexual / Requiere atención"
    subscales = {'Subescala_Egocentrica': ego_score, 'Subescala_Pareja_Actividad': partner_score, 'Puntuacion_Total': total_score}
    interp = f"Puntuación Total NSSS-S: {total_score}/60 (Egocéntrica: {ego_score}/30, Pareja/Actividad: {partner_score}/30). Clasificación: {cls}."
    return total_score, subscales, cls, interp

def process_fsfi_scoring(answers):
    score = 0
    for i in range(1, 20):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: score += int(v)
        except: pass
    if score >= 65: cls = "Función Sexual Adecuada / Sin Disfunción Significativa"
    elif score >= 45: cls = "Disfunción Sexual Femenina Leve/Moderada"
    else: cls = "Riesgo / Elevada Probabilidad de Disfunción Sexual Femenina"
    interp = f"Puntuación Total FSFI: {score}/95. Clasificación: {cls}."
    return score, {'Puntuacion_Total': score}, cls, interp

def process_mmse_scoring(answers):
    score = 0
    for i in range(1, 31):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: score += int(v)
        except: pass
    if score >= 27: cls = "Función Cognitiva Normal / Sin Deterioro"
    elif score >= 24: cls = "Deterioro Cognitivo Dudoso o Leve"
    elif score >= 19: cls = "Deterioro Cognitivo Moderado"
    elif score >= 10: cls = "Deterioro Cognitivo Moderadamente Grave"
    else: cls = "Deterioro Cognitivo Grave"
    interp = f"Puntuación Total MMSE: {score}/30 puntos. Clasificación: {cls}."
    return score, {'Puntuacion_Total': score}, cls, interp

def process_atas_scoring(answers):
    score = 0
    for i in range(1, 11):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try: score += int(v)
        except: pass
    if score >= 40: cls = "Alta Adaptación al Envejecimiento"
    elif score >= 28: cls = "Adaptación Moderada al Envejecimiento"
    else: cls = "Baja Adaptación / Dificultades de Ajuste"
    interp = f"Puntuación Total AtAS: {score}/50. Clasificación: {cls}."
    return score, {'Puntuacion_Total': score}, cls, interp

def process_bssc_scoring(answers):
    yes_count = 0
    for i in range(1, 5):
        v = answers.get(str(i)) or answers.get(f"item_{i}") or 0
        try:
            if int(v) == 1: yes_count += 1
        except: pass
    if yes_count > 0:
        cls = "Tamizaje Positivo para Inquietudes/Síntomas Sexuales"
        interp = f"Tamizaje BSSC: El consultante identifica {yes_count} área(s) con inquietudes sexuales para abordar en consulta."
    else:
        cls = "Sin Inquietudes Sexuales Reportadas"
        interp = "Tamizaje BSSC: El consultante no reporta inquietudes ni síntomas sexuales en este momento."
    return yes_count, {'Inquietudes_Detectadas': yes_count}, cls, interp

def process_mmpi2_scoring(answers, patient_info=None):
    """
    Delega el procesamiento al motor psicométrico oficial MMPI-2 (mmpi2_scoring.py),
    calculando puntuaciones directas, corrección K, puntuaciones T normadas por sexo,
    subescalas diagnósticas, codetypes e informe narrativo.
    """
    from mmpi2_scoring import process_mmpi2_scoring as _proc
    return _proc(answers, patient_info=patient_info)


# --- ALGORITMOS DE EVALUACIÓN Y PUNTUACIÓN Y RUTAS DEL DECORADOR TESTS_BP ---

@tests_bp.route('/evaluacion/<token>', methods=['GET'])
def render_public_test_page(token):
    db = get_db()
    cursor = db.cursor()
    clean_token = (token or '').strip().replace('-', '').lower()
    test_title = "Evaluación Psicológica"
    try:
        cursor.execute("""
            SELECT ta.test_code, td.nombre as test_nombre
            FROM test_asignaciones ta
            LEFT JOIN tests_definiciones td ON ta.test_code = td.code
            WHERE LOWER(REPLACE(ta.uuid_token, '-', '')) = ?
        """, (clean_token,))
        row = cursor.fetchone()
        if row and row['test_nombre']:
            test_title = f"{row['test_nombre']} ({row['test_code']})"
        elif row and row['test_code']:
            test_title = f"Test {row['test_code']}"
    except Exception as _ex:
        pass

    base_url = request.host_url.rstrip('/')
    return render_template(
        'index.html',
        og_title=f"📋 {test_title} | Espacio Terapéutico",
        og_description="Enlace directo y seguro para responder tu evaluación psicológica asignada.",
        og_image=f"{base_url}/static/logo.png",
        og_url=request.url,
        no_og=False
    )

@tests_bp.route('/api/tests/catalogo', methods=['GET'])
def api_get_tests_catalogo():
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()
    cursor.execute("SELECT code, nombre, siglas, categoria, descripcion FROM tests_definiciones")
    rows = cursor.fetchall()
    return jsonify({'tests': [dict(r) for r in rows]})

@tests_bp.route('/api/tests/asignar', methods=['POST'])
def api_asignar_test():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'No autorizado.'}), 401

    try:
        db = get_db()
        ensure_usuarios_columns(db)
        ensure_tests_tables(db)
        cursor = db.cursor()

        role = session.get('role', '')
        is_admin = role in ['admin', 'superadmin'] or user_id == 1

        cursor.execute("SELECT bloqueo_tests, role FROM usuarios WHERE id = ?", (user_id,))
        usr = cursor.fetchone()
        if usr:
            usr_dict = dict(usr)
            if usr_dict.get('role') in ['admin', 'superadmin']:
                is_admin = True
            if usr_dict.get('bloqueo_tests') == 1 and not is_admin:
                return jsonify({'error': 'El módulo de Tests Psicológicos se encuentra restringido para tu usuario.'}), 403

        from routes_admin import is_user_subscription_expired
        if is_user_subscription_expired(cursor, user_id) and not is_admin:
            return jsonify({'error': 'Tu suscripción o período de prueba ha finalizado. Tu cuenta se encuentra en modo solo lectura (consulta y descarga). No es posible asignar nuevos tests.'}), 403

        data = request.json or {}
        patient_id = data.get('patient_id')
        test_code = data.get('test_code')
        modo = data.get('modo_aplicacion', 'link')

        if not patient_id or not test_code:
            return jsonify({'error': 'Faltan datos obligatorios.'}), 400

        cursor.execute("SELECT id, nombres, apellidos, telefono FROM pacientes WHERE id = ? AND (psicologo_id = ? OR psicologo_id IS NULL)", (patient_id, user_id))
        pac = cursor.fetchone()
        if not pac:
            return jsonify({'error': 'Acceso denegado: El consultante no pertenece a tu consulta activa.'}), 404

        token = uuid.uuid4().hex
        cursor.execute("""
            INSERT INTO test_asignaciones (uuid_token, patient_id, user_id, test_code, estado, modo_aplicacion)
            VALUES (?, ?, ?, ?, 'pendiente', ?)
        """, (token, patient_id, user_id, test_code, modo))
        db.commit()

        base_h = request.host_url.rstrip('/') if (request and request.host_url and 'localhost' not in request.host_url and '127.0.0.1' not in request.host_url) else 'https://www.espacioterapeutico.net'
        if base_h.startswith('http://'):
            base_h = 'https://' + base_h[7:]
        url_test = f"{base_h}/evaluacion/{token}"
        clean_phone = (pac['telefono'] or '').replace(' ', '').replace('-', '').replace('+', '')

        try:
            from app import notify_patient_firebase, send_fcm_notification, send_webpush_notification
            notify_patient_firebase(
                patient_id,
                "🧪 Nuevo Test Psicológico Asignado",
                f"Tu psicólogo te ha asignado una evaluación psicológica ({test_code}) para responder.",
                link=url_test,
                icon="🧪"
            )
            send_webpush_notification(
                patient_id=patient_id,
                title="🧪 Nuevo Test Psicológico Asignado",
                body=f"Tu psicólogo te ha asignado una evaluación psicológica para responder.",
                url=url_test
            )
        except Exception as _ne:
            print("Aviso al notificar test a paciente:", _ne)

        has_app = False
        try:
            from app import patient_has_active_app
            has_app = patient_has_active_app(patient_id, db)
        except Exception as _app_err:
            print("[WARN] Error verificando app paciente en test:", _app_err)

        whatsapp_url = None
        whatsapp_sent = False
        whatsapp_omitted_app = False

        if has_app:
            whatsapp_omitted_app = True
            # El paciente tiene la app instalada: se notifica directamente por Push y se omite WhatsApp para no saturar
        elif clean_phone:
            import urllib.parse
            msg_text = f"Hola {pac['nombres']}, te comparto el enlace para responder tu evaluaciÃ³n psicolÃ³gica: {url_test}"
            whatsapp_url = f"https://api.whatsapp.com/send?phone={clean_phone}&text={urllib.parse.quote(msg_text)}"
            
            try:
                from routes_notificaciones import make_wa_http_request
                wa_res = make_wa_http_request('POST', '/send', json_data={'phone': clean_phone, 'text': msg_text, 'user_id': user_id}, timeout=25, user_id=user_id)
                if wa_res and getattr(wa_res, 'status_code', 0) == 200:
                    res_data = wa_res.json()
                    if res_data.get('success'):
                        whatsapp_sent = True
            except Exception as _wa_err:
                print("Aviso al intentar enviar WhatsApp automÃ¡tico de test:", _wa_err)

        return jsonify({
            'success': 'Test asignado exitosamente.' + (' (Notificado por la App)' if has_app else ''),
            'assignment_id': cursor.lastrowid,
            'token': token,
            'url': url_test,
            'url_test': url_test,
            'whatsapp_phone': clean_phone if not has_app else None,
            'whatsapp_url': whatsapp_url,
            'whatsapp_sent': whatsapp_sent,
            'whatsapp_omitted_app': whatsapp_omitted_app,
            'paciente_tiene_app': has_app,
            'paciente_nombre': f"{pac['nombres']} {pac['apellidos']}".strip()
        })
    except Exception as e:
        import traceback
        print("ERROR EN API_ASIGNAR_TEST:", traceback.format_exc())
        return jsonify({'error': f'Error al asignar test: {str(e)}'}), 500

@tests_bp.route('/api/public/evaluacion/<token>', methods=['GET'])
def api_get_public_evaluacion(token):
    try:
        db = get_db()
        ensure_tests_tables(db)
        cursor = db.cursor()

        raw_token = (token or '').strip()
        clean_token = raw_token.replace('-', '').lower()

        cursor.execute("""
            SELECT a.id, a.uuid_token, a.patient_id, a.user_id, a.test_code, a.estado, a.modo_aplicacion,
                   a.fecha_asignacion, a.fecha_completado, a.respuestas_json, a.puntaje_total,
                   a.subescalas_json, a.clasificacion_resultado, a.interpretacion_clinica, a.notas_terapeuta,
                   p.nombres as patient_nombres, p.apellidos as patient_apellidos, p.cedula as patient_cedula,
                   td.nombre as test_nombre, td.siglas as test_siglas, td.categoria as test_categoria,
                   td.descripcion as test_descripcion, td.instrucciones as test_instrucciones,
                   td.escala_opciones_json, td.items_json,
                   u.username as psicologo_username
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            LEFT JOIN tests_definiciones td ON a.test_code = td.code
            LEFT JOIN usuarios u ON a.user_id = u.id
            WHERE LOWER(REPLACE(a.uuid_token, '-', '')) = ?
        """, (clean_token,))

        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Enlace de evaluación no válido o inexistente.'}), 404

        data = dict(row)
        patient_nombre = f"{data.get('patient_nombres') or ''} {data.get('patient_apellidos') or ''}".strip()
        psicologo_nombre = f"Psic. {data.get('psicologo_username') or 'Clínico'}".strip()

        respuestas_guardadas = {}
        if data.get('respuestas_json'):
            try:
                respuestas_guardadas = json.loads(data['respuestas_json']) if isinstance(data['respuestas_json'], str) else data['respuestas_json']
            except Exception:
                respuestas_guardadas = {}

        assignment = {
            'id': data['id'],
            'assignment_id': data['id'],
            'token': data['uuid_token'],
            'uuid_token': data['uuid_token'],
            'estado': data['estado'],
            'test_code': data['test_code'],
            'paciente_nombre': patient_nombre,
            'psicologo_nombre': psicologo_nombre or 'Psicólogo Clínico',
            'psicologo_foto': data.get('psicologo_foto') or '/static/logo.png',
            'psicologo_titulo': data.get('psicologo_titulo') or 'Consulta',
            'fecha_asignacion': data['fecha_asignacion'],
            'fecha_completado': data['fecha_completado'],
            'respuestas': respuestas_guardadas,
            'respuestas_guardadas': respuestas_guardadas
        }
        test_definition = {
            'code': data['test_code'],
            'nombre': data['test_nombre'] or data['test_code'],
            'siglas': data['test_siglas'] or data['test_code'],
            'categoria': data['test_categoria'] or 'Evaluación Clínica',
            'descripcion': data['test_instrucciones'] or 'Por favor responde con sinceridad cada una de las siguientes afirmaciones.',
            'instrucciones': data['test_instrucciones'] or '',
            'escala_opciones': json.loads(data['escala_opciones_json']) if data.get('escala_opciones_json') else [],
            'items': json.loads(data['items_json']) if data.get('items_json') else []
        }
        return jsonify({
            'assignment': assignment,
            'test_definition': test_definition,
            'assignment_id': data['id'],
            'token': data['uuid_token'],
            'estado': data['estado'],
            'test_code': data['test_code'],
            'test_nombre': data['test_siglas'] or data['test_code'],
            'test_siglas': data['test_siglas'] or data['test_code'],
            'test_categoria': data['test_categoria'] or 'Evaluación Clínica',
            'test_descripcion': data.get('test_instrucciones') or 'Por favor responde con sinceridad cada una de las siguientes afirmaciones.',
            'test_instrucciones': data.get('test_instrucciones') or '',
            'escala_opciones': json.loads(data['escala_opciones_json']) if data.get('escala_opciones_json') else [],
            'items': json.loads(data['items_json']) if data.get('items_json') else [],
            'patient_nombre': patient_nombre,
            'fecha_asignacion': data['fecha_asignacion'],
            'fecha_completado': data['fecha_completado'],
            'respuestas': respuestas_guardadas,
            'respuestas_guardadas': respuestas_guardadas
        })
    except Exception as e:
        return jsonify({'error': f'Error al cargar evaluación: {str(e)}'}), 500

@tests_bp.route('/api/public/evaluacion/<token>/guardar-progreso', methods=['POST'])
def api_post_public_evaluacion_progreso(token):
    """
    Guarda de forma continua y asíncrona las respuestas parciales del consultante
    sin marcar el test como completado ni generar notificaciones/evoluciones prematuras.
    """
    try:
        db = get_db()
        ensure_tests_tables(db)
        cursor = db.cursor()

        raw_token = (token or '').strip()
        clean_token = raw_token.replace('-', '').lower()

        cursor.execute("""
            SELECT id, test_code, estado, respuestas_json
            FROM test_asignaciones
            WHERE LOWER(REPLACE(uuid_token, '-', '')) = ?
        """, (clean_token,))

        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Evaluación no encontrada.'}), 404

        assignment = dict(row)
        if assignment['estado'] == 'completado':
            return jsonify({'info': 'Esta evaluación ya fue completada.', 'completado': True}), 200

        data = request.json or {}
        answers = data.get('respuestas')
        if answers is None or not isinstance(answers, dict):
            return jsonify({'error': 'Formato de respuestas inválido.'}), 400

        # Fusionar con respuestas previas si existen para no sobrescribir nada por omisión accidental
        current_answers = {}
        if assignment.get('respuestas_json'):
            try:
                current_answers = json.loads(assignment['respuestas_json']) if isinstance(assignment['respuestas_json'], str) else assignment['respuestas_json']
                if not isinstance(current_answers, dict):
                    current_answers = {}
            except Exception:
                current_answers = {}

        current_answers.update(answers)

        cursor.execute("""
            UPDATE test_asignaciones
            SET respuestas_json = ?
            WHERE id = ?
        """, (json.dumps(current_answers), assignment['id']))
        db.commit()

        return jsonify({
            'success': True,
            'guardadas': len(current_answers),
            'estado': assignment['estado'],
            'mensaje': 'Progreso guardado automáticamente.'
        })
    except Exception as e:
        return jsonify({'error': f'Error al guardar progreso: {str(e)}'}), 500


@tests_bp.route('/api/public/evaluacion/<token>/responder', methods=['POST'])
def api_post_public_evaluacion(token):
    try:
        db = get_db()
        ensure_tests_tables(db)
        cursor = db.cursor()

        raw_token = (token or '').strip()
        clean_token = raw_token.replace('-', '').lower()

        cursor.execute("""
            SELECT a.*, p.nombres as patient_nombres, p.apellidos as patient_apellidos,
                   p.edad as patient_edad, p.genero as patient_genero
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            WHERE LOWER(REPLACE(a.uuid_token, '-', '')) = ?
        """, (clean_token,))

        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Evaluación no encontrada.'}), 404

        assignment = dict(row)
        if assignment['estado'] == 'completado':
            return jsonify({'error': 'Esta evaluación ya fue completada previamente.'}), 400

        data = request.json or {}
        answers = data.get('respuestas', {})
        if not answers:
            return jsonify({'error': 'Por favor responde todas las preguntas requeridas.'}), 400

        patient_info = {
            'edad': assignment.get('patient_edad'),
            'genero': assignment.get('patient_genero')
        }

        total_score, subscales_dict, classification, interpretation = calculate_test_scoring(
            assignment['test_code'], answers, patient_info=patient_info, db=db
        )

        fecha_completado = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("""
            UPDATE test_asignaciones
            SET estado = 'completado',
                fecha_completado = ?,
                respuestas_json = ?,
                puntaje_total = ?,
                subescalas_json = ?,
                clasificacion_resultado = ?,
                interpretacion_clinica = ?
            WHERE id = ?
        """, (
            fecha_completado,
            json.dumps(answers),
            total_score,
            json.dumps(subscales_dict),
            classification,
            interpretation,
            assignment['id']
        ))

        # Generar notificación para el psicólogo
        pac_nombre = f"{assignment['patient_nombres']} {assignment['patient_apellidos']}".strip()
        cursor.execute("""
            INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
            VALUES (?, ?, ?, ?, ?, 0, ?)
        """, (
            assignment['user_id'],
            'test',
            '🧪 Test Psicológico Completado',
            f'El consultante {pac_nombre} completó la evaluación {assignment["test_code"]}. Puntuación: {total_score} ({classification}).',
            fecha_completado,
            'tests-psicologicos'
        ))

        # Crear automáticamente una nota de evolución clínica en `sesiones`
        create_session_evolution_from_test(db, assignment['id'])

        db.commit()

        try:
            from app import send_webpush_notification
            send_webpush_notification(
                user_id=assignment['user_id'],
                title="🧪 Test Psicológico Completado",
                body=f"El consultante {pac_nombre} completó la evaluación {assignment['test_code']}. Puntuación: {total_score} ({classification}).",
                url="/#tests-psicologicos"
            )
        except Exception as _fcm_psic_err:
            print("Aviso al enviar push de test completado a psicólogo:", _fcm_psic_err)

        return jsonify({
            'success': '¡Evaluación completada con éxito! Tus respuestas han sido registradas para tu especialista.'
        })
    except Exception as e:
        db.rollback()
        import traceback
        print("ERROR AL RESPONDER TEST:", traceback.format_exc())
        return jsonify({'error': f'Error al guardar respuestas: {str(e)}'}), 500

@tests_bp.route('/api/tests/historial', methods=['GET'])
@login_required
def api_get_tests_historial():
    user_id = session.get('user_id')
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()

    patient_id = request.args.get('patient_id')

    if patient_id:
        cursor.execute("""
            SELECT a.*, p.nombres as patient_nombres, p.apellidos as patient_apellidos,
                   COALESCE(td.nombre, a.test_code) as test_nombre,
                   COALESCE(td.siglas, a.test_code) as test_siglas,
                   COALESCE(td.categoria, 'Evaluación Clínica') as test_categoria,
                   td.items_json, td.escala_opciones_json
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            LEFT JOIN tests_definiciones td ON a.test_code = td.code
            WHERE a.patient_id = ? AND p.psicologo_id = ?
            ORDER BY a.fecha_asignacion DESC
        """, (patient_id, user_id))
    else:
        cursor.execute("""
            SELECT a.*, p.nombres as patient_nombres, p.apellidos as patient_apellidos,
                   COALESCE(td.nombre, a.test_code) as test_nombre,
                   COALESCE(td.siglas, a.test_code) as test_siglas,
                   COALESCE(td.categoria, 'Evaluación Clínica') as test_categoria,
                   td.items_json, td.escala_opciones_json
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            LEFT JOIN tests_definiciones td ON a.test_code = td.code
            WHERE p.psicologo_id = ?
            ORDER BY a.fecha_asignacion DESC LIMIT 100
        """, (user_id,))

    base_h = request.host_url.rstrip('/') if (request and request.host_url and 'localhost' not in request.host_url and '127.0.0.1' not in request.host_url) else 'https://www.espacioterapeutico.net'
    if base_h.startswith('http://'):
        base_h = 'https://' + base_h[7:]

    rows = cursor.fetchall()
    data_list = []
    for r in rows:
        item = dict(r)
        if item.get('uuid_token'):
            item['url_test'] = f"{base_h}/evaluacion/{item['uuid_token']}"
        import json
        if item.get('respuestas_json'):
            try: item['respuestas'] = json.loads(item['respuestas_json'])
            except: item['respuestas'] = {}
        if item.get('subescalas_json'):
            try: item['subescalas'] = json.loads(item['subescalas_json'])
            except: item['subescalas'] = {}
        if item.get('items_json'):
            try: item['items'] = json.loads(item['items_json'])
            except: item['items'] = []
        if item.get('escala_opciones_json'):
            try: item['escala_opciones'] = json.loads(item['escala_opciones_json'])
            except: item['escala_opciones'] = []
        data_list.append(item)
    return jsonify({'asignaciones': data_list, 'tests': data_list, 'success': True})

@tests_bp.route('/api/tests/paciente/<int:patient_id>', methods=['GET'])
@login_required
def api_get_tests_paciente(patient_id):
    user_id = session.get('user_id')
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()

    base_h = request.host_url.rstrip('/') if (request and request.host_url and 'localhost' not in request.host_url and '127.0.0.1' not in request.host_url) else 'https://www.espacioterapeutico.net'
    if base_h.startswith('http://'):
        base_h = 'https://' + base_h[7:]

    cursor.execute("""
        SELECT a.*,
               COALESCE(td.nombre, a.test_code) as test_nombre,
               COALESCE(td.siglas, a.test_code) as test_siglas,
               COALESCE(td.categoria, 'Evaluación Clínica') as test_categoria,
               td.items_json, td.escala_opciones_json
        FROM test_asignaciones a
        JOIN pacientes p ON a.patient_id = p.id
        LEFT JOIN tests_definiciones td ON a.test_code = td.code
        WHERE a.patient_id = ? AND p.psicologo_id = ?
        ORDER BY a.fecha_asignacion DESC
    """, (patient_id, user_id))

    rows = cursor.fetchall()
    data_list = []
    for r in rows:
        item = dict(r)
        if item.get('uuid_token'):
            item['url_test'] = f"{base_h}/evaluacion/{item['uuid_token']}"
        import json
        if item.get('respuestas_json'):
            try: item['respuestas'] = json.loads(item['respuestas_json'])
            except: item['respuestas'] = {}
        if item.get('subescalas_json'):
            try: item['subescalas'] = json.loads(item['subescalas_json'])
            except: item['subescalas'] = {}
        if item.get('items_json'):
            try: item['items'] = json.loads(item['items_json'])
            except: item['items'] = []
        if item.get('escala_opciones_json'):
            try: item['escala_opciones'] = json.loads(item['escala_opciones_json'])
            except: item['escala_opciones'] = []
        data_list.append(item)
    return jsonify({'asignaciones': data_list, 'tests': data_list, 'success': True})

@tests_bp.route('/api/tests/asignacion/<int:assignment_id>', methods=['DELETE'])
@login_required
def api_eliminar_test_asignacion(assignment_id):
    user_id = session.get('user_id')
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()

    try:
        cursor.execute("DELETE FROM sesiones WHERE test_asignacion_id = ?", (assignment_id,))
        cursor.execute("DELETE FROM test_asignaciones WHERE id = ? AND user_id = ?", (assignment_id, user_id))
        db.commit()
        return jsonify({'success': 'Asignación eliminada correctamente.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': str(e)}), 500

@tests_bp.route('/api/patient-portal/tests', methods=['GET'])
@patient_login_required
def api_patient_portal_tests():
    patient_id = session.get('patient_id')
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()

    cursor.execute("""
        SELECT a.*, td.nombre as test_nombre, td.siglas as test_siglas, td.categoria as test_categoria,
               u.username as psic_username
        FROM test_asignaciones a
        JOIN tests_definiciones td ON a.test_code = td.code
        JOIN usuarios u ON a.user_id = u.id
        WHERE a.patient_id = ?
        ORDER BY a.fecha_asignacion DESC
    """, (patient_id,))

    rows = cursor.fetchall()
    tests_list = []
    for r in rows:
        d = dict(r)
        d['psicologo_nombre'] = f"Psic. {d.get('psic_username') or 'Clínico'}".strip()
        d['url_evaluacion'] = f"/evaluacion/{d['uuid_token']}"
        import json
        if d.get('respuestas_json'):
            try: d['respuestas'] = json.loads(d.get('respuestas_json'))
            except: d['respuestas'] = {}
        if d.get('subescalas_json'):
            try: d['subescalas'] = json.loads(d.get('subescalas_json'))
            except: d['subescalas'] = {}
        tests_list.append(d)

    return jsonify({'tests': tests_list, 'success': True})

@tests_bp.route('/api/tests/asignacion/<int:assignment_id>/resultado-manual', methods=['POST'])
@login_required
def api_guardar_resultado_manual_test(assignment_id):
    user_id = session.get('user_id')
    db = get_db()
    ensure_tests_tables(db)
    cursor = db.cursor()

    try:
        data = request.json or {}
        puntaje_total = data.get('puntaje_total')
        clasificacion = data.get('clasificacion_resultado', '')
        interpretacion = data.get('interpretacion_clinica', '')
        notas = data.get('notas_terapeuta', '')
        subescalas = data.get('subescalas_json', {})

        cursor.execute("""
            SELECT a.id, a.user_id, p.psicologo_id
            FROM test_asignaciones a
            JOIN pacientes p ON a.patient_id = p.id
            WHERE a.id = ? AND (a.user_id = ? OR p.psicologo_id = ?)
        """, (assignment_id, user_id, user_id))
        row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'Acceso denegado: No tienes autorización para calificar la evaluación de este paciente.'}), 403

        fecha_completado = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("""
            UPDATE test_asignaciones
            SET estado = 'completado',
                fecha_completado = ?,
                puntaje_total = ?,
                subescalas_json = ?,
                clasificacion_resultado = ?,
                interpretacion_clinica = ?,
                notas_terapeuta = ?
            WHERE id = ?
        """, (
            fecha_completado,
            puntaje_total,
            json.dumps(subescalas) if isinstance(subescalas, dict) else subescalas,
            clasificacion,
            interpretacion,
            notas,
            assignment_id
        ))

        # Crear o actualizar nota de evolución clínica en `sesiones`
        create_session_evolution_from_test(db, assignment_id)

        db.commit()
        return jsonify({'success': 'Resultado manual registrado e incorporado al historial con éxito.'})
    except Exception as e:
        db.rollback()
        return jsonify({'error': f'Error al registrar resultado: {str(e)}'}), 500


@tests_bp.route('/api/tests/materials/<path:filename>', methods=['GET'])
def download_test_material_file(filename):
    try:
        from app import get_resource_path
        static_folder = get_resource_path('static')
        materials_dir = os.path.join(static_folder, 'test_materials')
        file_path = os.path.join(materials_dir, filename)
        if os.path.exists(file_path):
            return send_file(file_path, as_attachment=False)
        return "Archivo de test no encontrado.", 404
    except Exception as e:
        return f"Error al servir archivo: {str(e)}", 500

@tests_bp.route('/api/tests/asignacion/<int:assignment_id>/export/pdf', methods=['GET'])
def api_export_test_pdf(assignment_id):
    if 'user_id' not in session and 'patient_id' not in session:
        return "Debe iniciar sesión para exportar el test.", 401
    try:
        db = get_db()
        ensure_tests_tables(db)
        cursor = db.cursor()

        if 'user_id' in session:
            user_id = session['user_id']
            cursor.execute("""
                SELECT a.*, p.nombres as patient_nombres, p.apellidos as patient_apellidos, p.cedula as patient_cedula,
                       p.genero as patient_genero, p.edad as patient_edad,
                       td.nombre as test_nombre, td.siglas as test_siglas, td.categoria as test_categoria,
                       td.items_json, td.escala_opciones_json,
                       u.nombres as psicologo_nombres, u.apellidos as psicologo_apellidos, u.estudios as psicologo_titulo
                FROM test_asignaciones a
                LEFT JOIN pacientes p ON a.patient_id = p.id
                LEFT JOIN tests_definiciones td ON a.test_code = td.code
                LEFT JOIN usuarios u ON a.user_id = u.id
                WHERE a.id = ? AND (p.psicologo_id = ? OR a.user_id = ?)
            """, (assignment_id, user_id, user_id))
        else:
            patient_id = session.get('patient_id')
            cursor.execute("""
                SELECT a.*, p.nombres as patient_nombres, p.apellidos as patient_apellidos, p.cedula as patient_cedula,
                       p.genero as patient_genero, p.edad as patient_edad,
                       td.nombre as test_nombre, td.siglas as test_siglas, td.categoria as test_categoria,
                       td.items_json, td.escala_opciones_json,
                       u.nombres as psicologo_nombres, u.apellidos as psicologo_apellidos, u.estudios as psicologo_titulo
                FROM test_asignaciones a
                LEFT JOIN pacientes p ON a.patient_id = p.id
                LEFT JOIN tests_definiciones td ON a.test_code = td.code
                LEFT JOIN usuarios u ON a.user_id = u.id
                WHERE a.id = ? AND a.patient_id = ?
            """, (assignment_id, patient_id))

        row = cursor.fetchone()
        if not row:
            return "Error: Asignación de test no encontrada.", 404

        data = dict(row)
        pac_nombre = f"{data.get('patient_nombres') or ''} {data.get('patient_apellidos') or ''}".strip()
        psic_nombre = f"Psic. {data.get('psicologo_nombres') or ''} {data.get('psicologo_apellidos') or ''}".strip()

        subescalas = {}
        if data.get('subescalas_json'):
            try:
                subescalas = json.loads(data['subescalas_json']) if isinstance(data['subescalas_json'], str) else data['subescalas_json']
            except Exception:
                subescalas = {}

        # Auto-recalificación al vuelo si las respuestas existen pero no tienen baremos completos (MCMI-II / MMPI-2)
        test_code = (data.get('test_code') or '').strip().upper()
        raw_resp = data.get('respuestas_json')
        respuestas = {}
        if raw_resp:
            try:
                respuestas = json.loads(raw_resp) if isinstance(raw_resp, str) else raw_resp
            except Exception:
                respuestas = {}

        patient_info = {
            'genero': data.get('patient_genero'),
            'edad': data.get('patient_edad')
        }

        # Auto-recalificación al vuelo si las respuestas existen pero no tienen baremos completos
        test_code = (data.get('test_code') or '').strip().upper()
        raw_resp = data.get('respuestas_json')
        respuestas = {}
        if raw_resp:
            try:
                respuestas = json.loads(raw_resp) if isinstance(raw_resp, str) else raw_resp
            except Exception:
                respuestas = {}

        patient_info = {
            'genero': data.get('patient_genero'),
            'edad': data.get('patient_edad')
        }

        # Conjunto de tests con baremos psicométricos reconocidos
        tests_with_baremo = {
            'ASRS-ADHD', 'TDAH', 'ADHD', 'ASRS',
            'BDI-II', 'BDI2', 'BDI', 'BAI', 'AQ', 'AQ-RETRO', 'AQ-INVERSO', 'AQ-INFORMANTES', 'ASRS-INF', 'ASRS-ADHD-INF', 'BAARS-IV-INF', 'BAARS-INF', 'WURS-PADRES', 'WURS-INF', 'WURS-25', 'WURS', 'CAT-Q', 'CATQ', 'ADOS-2', 'ADOS2', 'ADOS-2-M4', 'ADOS-M4',
            'TCS', 'UGDS-GS', 'UGDS', 'RAADS-R', 'RAADS', 'HOLLAND', 'RIASEC',
            'MCMI-II', 'MCMI2', 'MCMI', 'MILLON', 'MILLON-II',
            'MMPI-2', 'MMPI2', 'MMPI', 'ZUNG-SDS', 'HAMILTON-D', 'IDARE-STAI', 'IDARE',
            'SCL-90-R', 'BSI', 'BSI-53', 'BECK-BHS', 'BHS', 'BARSIT', 'SWLS', 'SHIM', 'IIEF-5',
            'FSFI', 'MMSE', 'ATAS', 'CUVINO', 'ABUSO-COERCITIVO', 'VIOLENCIA-ECON', 'BPRS', 'PANSS-POS', 'JUICIO-REALIDAD', 'BSSC', 'LSAS', 'LSAS-SR', 'SPIN',
            'HBI-19', 'HBI', 'SAST', 'SAST-25', 'CAST', 'CUDIT-R', 'CUDIT', 'BDDQ', 'DCQ', 'MDDI', 'SCOFF', 'EAT-26', 'EAT26', 'BSQ', 'BSQ-34', 'EDE-Q', 'EDEQ',
            'SDI-2', 'SDI2', 'SDI', 'SAI-E', 'SAIE', 'GRISS-M', 'GRISS-H', 'GRISS', 'IIS', 'WSID', 'PFSF', 'PFSF-37',
            'IIEF-15', 'IIEF15', 'IIEF', 'CSFQ-14', 'CSFQ14', 'CSFQ', 'SEAR'
        }

        should_recalc = False
        is_known_baremo = test_code in tests_with_baremo or any(k in test_code for k in ('ADHD', 'TDAH', 'BAARS', 'WURS', 'BDI', 'BAI', 'AQ', 'CAT', 'RAADS', 'MILLON', 'MMPI', 'HOLLAND', 'ZUNG', 'HAM', 'LSAS', 'SPIN', 'HBI', 'SAST', 'CAST', 'CUDIT', 'BDDQ', 'DCQ', 'MDDI', 'SCOFF', 'EAT', 'BSQ', 'EDE', 'SDI', 'SAI', 'GRISS', 'IIS', 'WSID', 'PFSF', 'IIEF', 'CSFQ', 'SEAR'))
        if respuestas and is_known_baremo:
            if not subescalas or list(subescalas.keys()) == ['Puntuación Total'] or not data.get('clasificacion_resultado') or data.get('clasificacion_resultado') == 'Completado':
                should_recalc = True
            elif test_code in ('MCMI-II', 'MCMI2', 'MCMI', 'MILLON', 'MILLON-II') and not any(isinstance(v, dict) and 'tb' in v for v in subescalas.values()):
                should_recalc = True
            elif test_code in ('MMPI-2', 'MMPI2', 'MMPI') and not any(isinstance(v, dict) and ('t' in v or 'tb' in v) for v in subescalas.values()):
                should_recalc = True

        if should_recalc:
            try:
                tot, sub, clas, interp = calculate_test_scoring(test_code, respuestas, patient_info=patient_info, db=db)
                cursor.execute("""
                    UPDATE test_asignaciones
                    SET puntaje_total = ?,
                        subescalas_json = ?,
                        clasificacion_resultado = ?,
                        interpretacion_clinica = ?
                    WHERE id = ?
                """, (tot, json.dumps(sub), clas, interp, data['id']))
                db.commit()

                data['puntaje_total'] = tot
                data['subescalas_json'] = json.dumps(sub)
                data['clasificacion_resultado'] = clas
                data['interpretacion_clinica'] = interp
                subescalas = sub
            except Exception as _recalc_err:
                pass

        sub_html = ""
        has_tb = isinstance(subescalas, dict) and any(isinstance(v, dict) and 'tb' in v for v in subescalas.values())
        has_t = isinstance(subescalas, dict) and any(isinstance(v, dict) and 't' in v for v in subescalas.values())
        has_structured = isinstance(subescalas, dict) and any(isinstance(v, dict) and ('pd' in v or 'nivel' in v or 'baremo' in v or 'criterio' in v) for v in subescalas.values())

        if isinstance(subescalas, dict) and subescalas:
            if has_tb or has_t:
                is_t_test = has_t and not has_tb
                score_col_name = "Puntaje T" if is_t_test else "Tasa Base (TB)"
                sub_html = f"""
                <div class="section">
                    <div class="section-title">Perfil Psicométrico de Escalas y Dimensiones Clínicas</div>
                    <table style="width:100%; border-collapse:collapse; margin-top:10px; font-size:13px;">
                        <thead>
                            <tr style="background:#f1f5f9; color:#334155;">
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:left;">Escala / Dimensión</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:100px;">PD Directa</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:120px;">{score_col_name}</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:160px;">Significación Clínica</th>
                            </tr>
                        </thead>
                        <tbody>
                """
                for s_key, s_val in subescalas.items():
                    if isinstance(s_val, dict):
                        nom = s_val.get('nombre') or s_key
                        pd_val = s_val.get('pd', '-')
                        k_val = s_val.get('k_corr')
                        pd_display = f"{pd_val} (+{k_val}K)" if k_val else str(pd_val)
                        
                        score_num = s_val.get('tb') if s_val.get('tb') is not None else s_val.get('t', '-')
                        sev_thresh = 75 if is_t_test else 85
                        sug_thresh = 65 if is_t_test else 75
                        
                        try:
                            num_val = float(score_num)
                        except (ValueError, TypeError):
                            num_val = 0
                            
                        if num_val >= sev_thresh:
                            badge = '<span style="background:#fee2e2; color:#991b1b; padding:3px 10px; border-radius:12px; font-weight:bold; font-size:11px; border:1px solid #fca5a5;">⚠️ Patrón Severo</span>'
                        elif num_val >= sug_thresh:
                            badge = '<span style="background:#ffedd5; color:#c2410c; padding:3px 10px; border-radius:12px; font-weight:bold; font-size:11px; border:1px solid #fdba74;">🔸 Significativo</span>'
                        else:
                            badge = '<span style="color:#64748b; font-size:12px;">Dentro de límites</span>'
                            
                        sub_html += f"""
                            <tr>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1;"><strong>{nom}</strong></td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center; color:#475569;">{pd_display}</td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center; font-weight:bold; font-size:14px; color:#702e5e;">{score_num}</td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center;">{badge}</td>
                            </tr>
                        """
                sub_html += "</tbody></table></div>"
            elif has_structured:
                sub_html = f"""
                <div class="section">
                    <div class="section-title">Perfil Psicométrico de Escalas y Dimensiones Clínicas</div>
                    <table style="width:100%; border-collapse:collapse; margin-top:10px; font-size:13px;">
                        <thead>
                            <tr style="background:#f1f5f9; color:#334155;">
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:left;">Escala / Dimensión</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:120px;">Puntaje Directo (PD)</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:180px;">Baremo / Rango Normativo</th>
                                <th style="padding:9px 12px; border:1px solid #cbd5e1; text-align:center; width:180px;">Significación Clínica</th>
                            </tr>
                        </thead>
                        <tbody>
                """
                for s_key, s_val in subescalas.items():
                    if isinstance(s_val, dict):
                        nom = s_val.get('nombre') or s_key
                        pd_display = str(s_val.get('pd', '-'))
                        baremo_display = str(s_val.get('baremo', '-'))
                        nivel_display = str(s_val.get('nivel', ''))
                        criterio_display = str(s_val.get('criterio', ''))
                        alerta = s_val.get('alerta', 'normal')

                        badge_color = "#15803d"
                        badge_bg = "#f0fdf4"
                        badge_border = "#bbf7d0"
                        icon = "✓"

                        nivel_lower = nivel_display.lower()
                        if alerta == 'severo' or 'sever' in nivel_lower or 'positivo' in nivel_lower or 'elevad' in nivel_lower or 'grave' in nivel_lower:
                            badge_color = "#991b1b"
                            badge_bg = "#fee2e2"
                            badge_border = "#fca5a5"
                            icon = "⚠️"
                        elif alerta in ('moderado', 'leve') or 'moderad' in nivel_lower or 'leve' in nivel_lower:
                            badge_color = "#c2410c"
                            badge_bg = "#ffedd5"
                            badge_border = "#fdba74"
                            icon = "🔸"

                        badge = f'<span style="background:{badge_bg}; color:{badge_color}; padding:3px 10px; border-radius:12px; font-weight:bold; font-size:11px; border:1px solid {badge_border}; display:inline-block;">{icon} {nivel_display or "Registrado"}</span>'
                        crit_html = f'<div style="font-size:11px; color:#64748b; margin-top:2px;">{criterio_display}</div>' if criterio_display else ''

                        sub_html += f"""
                            <tr>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1;"><strong>{nom}</strong></td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center; font-weight:bold; color:#702e5e;">{pd_display}</td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center; font-size:11.5px; color:#475569;">{baremo_display}</td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center;">
                                    {badge}
                                    {crit_html}
                                </td>
                            </tr>
                        """
                    else:
                        sub_html += f"""
                            <tr>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1;"><strong>{s_key}</strong></td>
                                <td style="padding:8px 12px; border:1px solid #cbd5e1; text-align:center; font-weight:bold; color:#702e5e;" colspan="3">{s_val}</td>
                            </tr>
                        """
                sub_html += "</tbody></table></div>"
            else:
                sub_html = "<div class='section'><div class='section-title'>Subescalas y Dimensiones</div><table style='width:100%; border-collapse:collapse; margin-top:10px; font-size:13px;'><tr style='background:#f1f5f9;'><th style='padding:8px 12px; border:1px solid #cbd5e1; text-align:left;'>Escala / Dimensión</th><th style='padding:8px 12px; border:1px solid #cbd5e1; text-align:center; width:120px;'>Puntaje</th></tr>"
                for k, v in subescalas.items():
                    sub_html += f"<tr><td style='padding:8px 12px; border:1px solid #cbd5e1;'>{k}</td><td style='padding:8px 12px; border:1px solid #cbd5e1; text-align:center; font-weight:bold;'>{v}</td></tr>"
                sub_html += "</table></div>"

        # Bloque de resultado destacado según baremo oficial
        is_baremo_applied = has_tb or has_t or has_structured or (data.get('clasificacion_resultado') and data.get('clasificacion_resultado') not in ('Completado', 'Pendiente', ''))
        if is_baremo_applied:
            titulo_res = "Resultado e Interpretación según Baremo Oficial"
            score_display = data.get('clasificacion_resultado') or 'Evaluación Completada'
            score_num = f"{data.get('puntaje_total')} pts" if data.get('puntaje_total') is not None else ""
            score_html = f"""
                <div style="font-size: 20px; font-weight: 800; color: #702e5e; padding: 6px 0; line-height: 1.3;">{score_display}</div>
                {f'<div style="font-size: 13px; color: #475569; font-weight: 600; margin-bottom: 6px;">Puntaje Directo Global: <span style="color:#702e5e;">{score_num}</span></div>' if score_num else ''}
            """
            badge_html = '<div class="badge" style="background:#15803d; border:1px solid #86efac;">✓ Corrección Psicométrica Oficial Aplicada</div>'
        else:
            titulo_res = "Puntaje Global Obtenido"
            score_display = f"{data.get('puntaje_total')} pts" if data.get('puntaje_total') is not None else 'N/A'
            score_html = f'<div class="score">{score_display}</div>'
            badge_html = f'<div class="badge">{data.get("clasificacion_resultado") or "Completado"}</div>'

        # Construcción del Registro Completo de Ítems y Respuestas del Paciente / Informante
        items_respuestas_html = ""
        items_def = []
        if data.get('items_json'):
            try:
                items_def = json.loads(data['items_json']) if isinstance(data['items_json'], str) else data['items_json']
            except Exception:
                items_def = []

        escala_def = []
        if data.get('escala_opciones_json'):
            try:
                escala_def = json.loads(data['escala_opciones_json']) if isinstance(data['escala_opciones_json'], str) else data['escala_opciones_json']
            except Exception:
                escala_def = []

        escala_map = {}
        for op_idx, op in enumerate(escala_def):
            val = op_idx
            txt = str(op)
            if isinstance(op, dict):
                val = op.get('val', op.get('valor', op_idx))
                txt = op.get('text') or op.get('txt') or op.get('texto') or op.get('label') or op.get('titulo') or str(val)
            escala_map[str(val)] = txt

        items_map = {}
        for idx, it in enumerate(items_def):
            num = it.get('num', it.get('id', idx + 1))
            items_map[str(num)] = it

        if respuestas and (items_map or len(respuestas) > 0):
            def _sort_key(k):
                try:
                    return (0, int(k))
                except (ValueError, TypeError):
                    return (1, str(k))

            sorted_keys = sorted(respuestas.keys(), key=_sort_key)
            rows_html = []
            for q_num in sorted_keys:
                q_val = respuestas[q_num]
                it_info = items_map.get(str(q_num), {})
                q_text = it_info.get('texto') or it_info.get('txt') or it_info.get('titulo') or it_info.get('enunciado') or f"Ítem {q_num}"

                ans_str = str(q_val)
                if it_info.get('opciones') and isinstance(it_info['opciones'], list):
                    for o in it_info['opciones']:
                        o_val = o.get('val', o.get('valor')) if isinstance(o, dict) else o
                        if str(o_val) == str(q_val):
                            ans_str = o.get('text') or o.get('txt') or o.get('texto') or str(o_val) if isinstance(o, dict) else str(o)
                            break
                elif str(q_val) in escala_map:
                    ans_str = escala_map[str(q_val)]

                is_open_text = it_info.get('tipo') in ('textarea', 'texto') or len(str(q_val)) > 35

                if is_open_text:
                    resp_badge = f'<div style="background:#fdf4ff; border:1px solid #f0abfc; padding:8px 10px; border-radius:6px; color:#4a044e; font-weight:600; line-height:1.45; white-space:pre-wrap;">{ans_str}</div>'
                else:
                    resp_badge = f'<span style="display:inline-block; background:#f0fdf4; border:1px solid #bbf7d0; color:#166534; font-weight:bold; padding:3px 8px; border-radius:4px; font-size:12px;">{ans_str}</span>'

                rows_html.append(f"""
                    <tr style="border-bottom: 1px solid #e2e8f0;">
                        <td style="padding: 7px 8px; border: 1px solid #cbd5e1; text-align: center; font-weight: bold; color: #702e5e; vertical-align: top;">{q_num}</td>
                        <td style="padding: 7px 10px; border: 1px solid #cbd5e1; color: #1e293b; line-height: 1.4; vertical-align: top;">{q_text}</td>
                        <td style="padding: 7px 10px; border: 1px solid #cbd5e1; vertical-align: top;">{resp_badge}</td>
                    </tr>
                """)

            items_respuestas_html = f"""
            <div class="section" style="page-break-before: auto; margin-top: 25px;">
                <div class="section-title">Registro Detallado de Ítems y Respuestas del Consultante</div>
                <div style="font-size: 11.5px; color: #64748b; margin-bottom: 8px;">
                    A continuación se desglosa cada ítem de la evaluación con la alternativa u observación marcada por el consultante o informante:
                </div>
                <table style="width:100%; border-collapse:collapse; margin-top:6px; font-size:12px;">
                    <thead>
                        <tr style="background:#702e5e; color:#ffffff;">
                            <th style="padding:8px 6px; border:1px solid #541d45; text-align:center; width:45px;">N°</th>
                            <th style="padding:8px 10px; border:1px solid #541d45; text-align:left;">Ítem / Pregunta</th>
                            <th style="padding:8px 10px; border:1px solid #541d45; text-align:left; width:220px;">Respuesta Registrada</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join(rows_html)}
                    </tbody>
                </table>
            </div>
            """

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <title>Informe de Evaluación Psicológica - {data.get('test_siglas') or data.get('test_code')}</title>
            <style>
                body {{ font-family: 'Helvetica Neue', Arial, sans-serif; margin: 40px; color: #1e293b; font-size: 14px; line-height: 1.6; }}
                .header {{ border-bottom: 3px solid #702e5e; padding-bottom: 15px; margin-bottom: 25px; display: flex; justify-content: space-between; align-items: center; }}
                .title {{ font-size: 22px; font-weight: bold; color: #702e5e; margin: 0; }}
                .subtitle {{ font-size: 13px; color: #64748b; margin-top: 4px; }}
                .info-box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 15px; margin-bottom: 20px; }}
                .info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
                .result-box {{ background: #fdf4ff; border: 2px solid #f0abfc; border-radius: 10px; padding: 18px; margin: 20px 0; text-align: center; }}
                .score {{ font-size: 30px; font-weight: bold; color: #702e5e; }}
                .badge {{ display: inline-block; background: #702e5e; color: white; padding: 4px 14px; border-radius: 20px; font-weight: bold; font-size: 13px; margin-top: 5px; }}
                .section {{ margin-top: 25px; }}
                .section-title {{ font-size: 16px; font-weight: bold; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px; margin-bottom: 10px; }}
                .footer {{ margin-top: 50px; text-align: center; font-size: 11px; color: #94a3b8; border-top: 1px solid #e2e8f0; padding-top: 15px; }}
                @media print {{
                    body {{ margin: 20px; }}
                    .no-print {{ display: none; }}
                }}
            </style>
        </head>
        <body>
            <div class="no-print" style="text-align: right; margin-bottom: 20px;">
                <button onclick="window.print()" style="background:#702e5e; color:white; border:none; padding:8px 18px; border-radius:6px; font-weight:bold; cursor:pointer;">🖨️ Imprimir / Guardar como PDF</button>
            </div>
            <div class="header">
                <div>
                    <h1 class="title">INFORME DE EVALUACIÓN PSICOMÉTRICA</h1>
                    <div class="subtitle">Espacio Terapéutico — Sistema de Gestión Clínica</div>
                </div>
            </div>

            <div class="info-box">
                <div class="info-grid">
                    <div><strong>Consultante:</strong> {pac_nombre}</div>
                    <div><strong>Cédula / ID:</strong> {data.get('patient_cedula') or 'N/A'}</div>
                    <div><strong>Evaluación:</strong> {data.get('test_nombre') or data.get('test_code')} ({data.get('test_siglas') or data.get('test_code')})</div>
                    <div><strong>Categoría:</strong> {data.get('test_categoria') or 'Psicometría'}</div>
                    <div><strong>Especialista:</strong> {psic_nombre}</div>
                    <div><strong>Fecha de Evaluación:</strong> {data.get('fecha_completado') or data.get('fecha_asignacion') or 'N/A'}</div>
                </div>
            </div>

            <div class="result-box">
                <div style="font-size: 13px; font-weight: bold; color: #702e5e; text-transform: uppercase;">{titulo_res}</div>
                {score_html}
                {badge_html}
            </div>

            {sub_html}

            <div class="section">
                <div class="section-title">Interpretación Clínica / Juicio Profesional</div>
                <div style="background: white; padding: 16px; border-left: 4px solid #702e5e; background: #fafafa; border-radius: 6px; white-space: pre-wrap; font-size: 13.5px; line-height: 1.7; color: #1e293b;">
                    {data.get('interpretacion_clinica') or 'Respuestas evaluadas satisfactoriamente.'}
                </div>
            </div>

            {f'<div class="section"><div class="section-title">Observaciones del Terapeuta</div><div>{data.get("notas_terapeuta")}</div></div>' if data.get('notas_terapeuta') else ''}

            {items_respuestas_html}

            <div class="footer">
                Documento confidencial emitido por {psic_nombre} a través de la plataforma Espacio Terapéutico.<br>
                Válido para fines clínicos y de seguimiento terapéutico.
            </div>
        </body>
        </html>
        """
        response = make_response(html_content)
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        return response
    except Exception as e:
        return f"Error al generar informe PDF: {str(e)}", 500


@tests_bp.route('/api/tests/asignacion/<int:assignment_id>/export/word', methods=['GET'])
@login_required
def api_export_test_word(assignment_id):
    return api_export_test_pdf(assignment_id)




# ==========================================
# DEFINICIONES NUEVAS: VIOLENCIA Y PSICOSIS
# ==========================================

def ensure_violence_and_psychotic_tests_definitions(db):
    import json
    cursor = db.cursor()
    
    # 1. CUVINO (Frecuencia 0 a 4)
    opciones_frecuencia_cuvino = [
        {"val": 0, "text": "0 - Nunca", "txt": "0 - Nunca"},
        {"val": 1, "text": "1 - A veces", "txt": "1 - A veces"},
        {"val": 2, "text": "2 - Frecuentemente", "txt": "2 - Frecuentemente"},
        {"val": 3, "text": "3 - Casi siempre", "txt": "3 - Casi siempre"},
        {"val": 4, "text": "4 - Siempre", "txt": "4 - Siempre"}
    ]
    items_cuvino = [
        {"id": 1, "num": 1, "texto": "(Castigo) Me ha ignorado o me ha dejado de hablar.", "txt": "(Castigo) Me ha ignorado o me ha dejado de hablar.", "reverse": False},
        {"id": 2, "num": 2, "texto": "(Castigo) Se ha negado a darme afecto o apoyo.", "txt": "(Castigo) Se ha negado a darme afecto o apoyo.", "reverse": False},
        {"id": 3, "num": 3, "texto": "(Castigo) Me ha hecho sentir culpable de sus problemas.", "txt": "(Castigo) Me ha hecho sentir culpable de sus problemas.", "reverse": False},
        {"id": 4, "num": 4, "texto": "(Desapego) Muestra frialdad hacia mí.", "txt": "(Desapego) Muestra frialdad hacia mí.", "reverse": False},
        {"id": 5, "num": 5, "texto": "(Desapego) No presta atención a lo que digo o siento.", "txt": "(Desapego) No presta atención a lo que digo o siento.", "reverse": False},
        {"id": 6, "num": 6, "texto": "(Desapego) Siento que no se compromete con la relación.", "txt": "(Desapego) Siento que no se compromete con la relación.", "reverse": False},
        {"id": 7, "num": 7, "texto": "(Humillación) Me ha ridiculizado en público o privado.", "txt": "(Humillación) Me ha ridiculizado en público o privado.", "reverse": False},
        {"id": 8, "num": 8, "texto": "(Humillación) Critica constantemente mi forma de ser o actuar.", "txt": "(Humillación) Critica constantemente mi forma de ser o actuar.", "reverse": False},
        {"id": 9, "num": 9, "texto": "(Humillación) Me ha insultado o usado palabras despectivas.", "txt": "(Humillación) Me ha insultado o usado palabras despectivas.", "reverse": False},
        {"id": 10, "num": 10, "texto": "(Coerción) Me obliga a hacer cosas que no quiero.", "txt": "(Coerción) Me obliga a hacer cosas que no quiero.", "reverse": False},
        {"id": 11, "num": 11, "texto": "(Coerción) Me amenaza si no cumplo lo que dice.", "txt": "(Coerción) Me amenaza si no cumplo lo que dice.", "reverse": False},
        {"id": 12, "num": 12, "texto": "(Coerción) Controla cómo me visto o me arreglo.", "txt": "(Coerción) Controla cómo me visto o me arreglo.", "reverse": False},
        {"id": 13, "num": 13, "texto": "(Control) Revisa mi teléfono, mensajes o redes sociales.", "txt": "(Control) Revisa mi teléfono, mensajes o redes sociales.", "reverse": False},
        {"id": 14, "num": 14, "texto": "(Control) Me prohíbe o dificulta ver a ciertas amistades o familiares.", "txt": "(Control) Me prohíbe o dificulta ver a ciertas amistades o familiares.", "reverse": False},
        {"id": 15, "num": 15, "texto": "(Control) Me interroga sobre dónde he estado y con quién.", "txt": "(Control) Me interroga sobre dónde he estado y con quién.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'CUVINO'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('CUVINO', 'CUVINO - Cuestionario de Violencia entre Novios', 'CUVINO', 'Violencia y Abuso', 'Evalúa multidimensionalmente la violencia (castigo, desapego, humillación, coerción, control).', 'Por favor, indique con qué frecuencia ocurren estas situaciones en su relación.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_cuvino, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'CUVINO'
        """, ('CUVINO - Cuestionario de Violencia entre Novios', 'CUVINO', 'Violencia y Abuso', 'Evalúa multidimensionalmente la violencia (castigo, desapego, humillación, coerción, control).', 'Por favor, indique con qué frecuencia ocurren estas situaciones en su relación.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_cuvino, ensure_ascii=False)))

    # 2. ABUSO COERCITIVO (EAPC)
    items_coercitivo = [
        {"id": 1, "num": 1, "texto": "Me aísla de mis redes de apoyo (amigos, familia).", "txt": "Me aísla de mis redes de apoyo (amigos, familia).", "reverse": False},
        {"id": 2, "num": 2, "texto": "Supervisa o controla mis rutinas diarias.", "txt": "Supervisa o controla mis rutinas diarias.", "reverse": False},
        {"id": 3, "num": 3, "texto": "Me impide salir de casa sin su permiso.", "txt": "Me impide salir de casa sin su permiso.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Limita mis medios de transporte o movilidad.", "txt": "Limita mis medios de transporte o movilidad.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Usa la intimidación o miradas amenazantes para controlarme.", "txt": "Usa la intimidación o miradas amenazantes para controlarme.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Destruye mis pertenencias personales para castigarme.", "txt": "Destruye mis pertenencias personales para castigarme.", "reverse": False},
        {"id": 7, "num": 7, "texto": "Utiliza a los niños, mascotas o seres queridos para chantajearme.", "txt": "Utiliza a los niños, mascotas o seres queridos para chantajearme.", "reverse": False},
        {"id": 8, "num": 8, "texto": "Minimiza o niega el abuso diciendo que yo exagero.", "txt": "Minimiza o niega el abuso diciendo que yo exagero.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Me culpa de su comportamiento violento o controlador.", "txt": "Me culpa de su comportamiento violento o controlador.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Muestra celos excesivos o posesividad.", "txt": "Muestra celos excesivos o posesividad.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'ABUSO-COERCITIVO'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('ABUSO-COERCITIVO', 'Escala de Abuso Psicológico y Control Coercitivo', 'EAPC', 'Violencia y Abuso', 'Basado en la Rueda de Poder y Control de Duluth. Identifica tácticas de aislamiento y restricción.', 'Indique con qué frecuencia experimenta lo siguiente.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_coercitivo, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'ABUSO-COERCITIVO'
        """, ('Escala de Abuso Psicológico y Control Coercitivo', 'EAPC', 'Violencia y Abuso', 'Basado en la Rueda de Poder y Control de Duluth. Identifica tácticas de aislamiento y restricción.', 'Indique con qué frecuencia experimenta lo siguiente.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_coercitivo, ensure_ascii=False)))

    # 3. VIOLENCIA ECONOMICA (IVEP)
    items_econ = [
        {"id": 1, "num": 1, "texto": "Me prohíbe o me desanima trabajar o estudiar.", "txt": "Me prohíbe o me desanima trabajar o estudiar.", "reverse": False},
        {"id": 2, "num": 2, "texto": "Me restringe el acceso a mis propias cuentas bancarias o tarjetas.", "txt": "Me restringe el acceso a mis propias cuentas bancarias o tarjetas.", "reverse": False},
        {"id": 3, "num": 3, "texto": "Me obliga a pedirle dinero para gastos básicos.", "txt": "Me obliga a pedirle dinero para gastos básicos.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Esconde los ingresos reales de la familia o miente sobre el dinero.", "txt": "Esconde los ingresos reales de la familia o miente sobre el dinero.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Me exige justificar cada centavo que gasto.", "txt": "Me exige justificar cada centavo que gasto.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Gasta dinero necesario para el hogar en él/ella mismo(a) sin consultarme.", "txt": "Gasta dinero necesario para el hogar en él/ella mismo(a) sin consultarme.", "reverse": False},
        {"id": 7, "num": 7, "texto": "Toma dinero de mis ingresos sin mi permiso.", "txt": "Toma dinero de mis ingresos sin mi permiso.", "reverse": False},
        {"id": 8, "num": 8, "texto": "Genera deudas a mi nombre sin mi consentimiento.", "txt": "Genera deudas a mi nombre sin mi consentimiento.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Se niega a aportar dinero para la manutención de los hijos o del hogar.", "txt": "Se niega a aportar dinero para la manutención de los hijos o del hogar.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Me obliga a darle acceso total a mis contraseñas bancarias.", "txt": "Me obliga a darle acceso total a mis contraseñas bancarias.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'VIOLENCIA-ECON'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('VIOLENCIA-ECON', 'Inventario de Violencia Económica y Patrimonial', 'IVEP', 'Violencia y Abuso', 'Mide la restricción y abuso económico en la pareja.', 'Indique la frecuencia de estas situaciones.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_econ, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'VIOLENCIA-ECON'
        """, ('Inventario de Violencia Económica y Patrimonial', 'IVEP', 'Violencia y Abuso', 'Mide la restricción y abuso económico en la pareja.', 'Indique la frecuencia de estas situaciones.', json.dumps(opciones_frecuencia_cuvino, ensure_ascii=False), json.dumps(items_econ, ensure_ascii=False)))

    # 4. BPRS (Escala 1 a 7 completa con descriptores clínicos)
    opciones_bprs = [
        {"val": 1, "text": "1 - Ausente (No presente)", "txt": "1 - Ausente (No presente)"},
        {"val": 2, "text": "2 - Muy leve", "txt": "2 - Muy leve"},
        {"val": 3, "text": "3 - Leve", "txt": "3 - Leve"},
        {"val": 4, "text": "4 - Moderado", "txt": "4 - Moderado"},
        {"val": 5, "text": "5 - Moderadamente grave", "txt": "5 - Moderadamente grave"},
        {"val": 6, "text": "6 - Grave", "txt": "6 - Grave"},
        {"val": 7, "text": "7 - Muy grave / Extremadamente grave", "txt": "7 - Muy grave / Extremadamente grave"}
    ]
    items_bprs = [
        {"id": 1, "num": 1, "texto": "Preocupación somática", "txt": "Preocupación somática", "reverse": False},
        {"id": 2, "num": 2, "texto": "Ansiedad", "txt": "Ansiedad", "reverse": False},
        {"id": 3, "num": 3, "texto": "Aislamiento emocional", "txt": "Aislamiento emocional", "reverse": False},
        {"id": 4, "num": 4, "texto": "Desorganización conceptual", "txt": "Desorganización conceptual", "reverse": False},
        {"id": 5, "num": 5, "texto": "Sentimientos de culpa", "txt": "Sentimientos de culpa", "reverse": False},
        {"id": 6, "num": 6, "texto": "Tensión", "txt": "Tensión", "reverse": False},
        {"id": 7, "num": 7, "texto": "Manierismos y posturas inusuales", "txt": "Manierismos y posturas inusuales", "reverse": False},
        {"id": 8, "num": 8, "texto": "Grandiosidad", "txt": "Grandiosidad", "reverse": False},
        {"id": 9, "num": 9, "texto": "Humor depresivo", "txt": "Humor depresivo", "reverse": False},
        {"id": 10, "num": 10, "texto": "Hostilidad", "txt": "Hostilidad", "reverse": False},
        {"id": 11, "num": 11, "texto": "Suspicacia", "txt": "Suspicacia", "reverse": False},
        {"id": 12, "num": 12, "texto": "Comportamiento alucinatorio", "txt": "Comportamiento alucinatorio", "reverse": False},
        {"id": 13, "num": 13, "texto": "Retardo motor", "txt": "Retardo motor", "reverse": False},
        {"id": 14, "num": 14, "texto": "Falta de cooperación", "txt": "Falta de cooperación", "reverse": False},
        {"id": 15, "num": 15, "texto": "Contenido del pensamiento inusual", "txt": "Contenido del pensamiento inusual", "reverse": False},
        {"id": 16, "num": 16, "texto": "Afecto embotado", "txt": "Afecto embotado", "reverse": False},
        {"id": 17, "num": 17, "texto": "Excitación", "txt": "Excitación", "reverse": False},
        {"id": 18, "num": 18, "texto": "Desorientación", "txt": "Desorientación", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'BPRS'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('BPRS', 'BPRS - Escala Breve de Psiquiatría', 'BPRS', 'Psicopatología y Clínica', 'Evalúa la gravedad de síntomas psicopatológicos generales (aislamiento, suspicacia, alteración del pensamiento).', 'PARA EL CLÍNICO: Evalúe del 1 al 7 la gravedad del síntoma observado.', json.dumps(opciones_bprs, ensure_ascii=False), json.dumps(items_bprs, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'BPRS'
        """, ('BPRS - Escala Breve de Psiquiatría', 'BPRS', 'Psicopatología y Clínica', 'Evalúa la gravedad de síntomas psicopatológicos generales (aislamiento, suspicacia, alteración del pensamiento).', 'PARA EL CLÍNICO: Evalúe del 1 al 7 la gravedad del síntoma observado.', json.dumps(opciones_bprs, ensure_ascii=False), json.dumps(items_bprs, ensure_ascii=False)))

    # 5. PANSS POSITIVA (Escala 1 a 7 estandarizada PANSS)
    opciones_panss = [
        {"val": 1, "text": "1 - Ausente", "txt": "1 - Ausente"},
        {"val": 2, "text": "2 - Mínimo", "txt": "2 - Mínimo"},
        {"val": 3, "text": "3 - Leve", "txt": "3 - Leve"},
        {"val": 4, "text": "4 - Moderado", "txt": "4 - Moderado"},
        {"val": 5, "text": "5 - Moderadamente grave", "txt": "5 - Moderadamente grave"},
        {"val": 6, "text": "6 - Grave", "txt": "6 - Grave"},
        {"val": 7, "text": "7 - Extremo", "txt": "7 - Extremo"}
    ]
    items_panss = [
        {"id": 1, "num": 1, "texto": "P1. Delirios", "txt": "P1. Delirios", "reverse": False},
        {"id": 2, "num": 2, "texto": "P2. Desorganización conceptual", "txt": "P2. Desorganización conceptual", "reverse": False},
        {"id": 3, "num": 3, "texto": "P3. Alucinaciones", "txt": "P3. Alucinaciones", "reverse": False},
        {"id": 4, "num": 4, "texto": "P4. Excitación", "txt": "P4. Excitación", "reverse": False},
        {"id": 5, "num": 5, "texto": "P5. Grandiosidad", "txt": "P5. Grandiosidad", "reverse": False},
        {"id": 6, "num": 6, "texto": "P6. Suspicacia / Persecución", "txt": "P6. Suspicacia / Persecución", "reverse": False},
        {"id": 7, "num": 7, "texto": "P7. Hostilidad", "txt": "P7. Hostilidad", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'PANSS-POS'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('PANSS-POS', 'PANSS - Subescala Positiva', 'PANSS-P', 'Psicopatología y Clínica', 'Valora la presencia focalizada de ideas delirantes, suspicacia o distorsiones severas de la realidad.', 'PARA EL CLÍNICO: Evalúe del 1 al 7 la gravedad del síntoma positivo.', json.dumps(opciones_panss, ensure_ascii=False), json.dumps(items_panss, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'PANSS-POS'
        """, ('PANSS - Subescala Positiva', 'PANSS-P', 'Psicopatología y Clínica', 'Valora la presencia focalizada de ideas delirantes, suspicacia o distorsiones severas de la realidad.', 'PARA EL CLÍNICO: Evalúe del 1 al 7 la gravedad del síntoma positivo.', json.dumps(opciones_panss, ensure_ascii=False), json.dumps(items_panss, ensure_ascii=False)))

    # 6. JUICIO-REALIDAD (IPRJC)
    opciones_juicio = [
        {"val": 1, "text": "1 - Intacto / Normal", "txt": "1 - Intacto / Normal"},
        {"val": 2, "text": "2 - Levemente alterado", "txt": "2 - Levemente alterado"},
        {"val": 3, "text": "3 - Moderadamente alterado", "txt": "3 - Moderadamente alterado"},
        {"val": 4, "text": "4 - Gravemente alterado", "txt": "4 - Gravemente alterado"},
        {"val": 5, "text": "5 - Pérdida total de juicio", "txt": "5 - Pérdida total de juicio"}
    ]
    items_juicio = [
        {"id": 1, "num": 1, "texto": "Orientación en tiempo, espacio y persona.", "txt": "Orientación en tiempo, espacio y persona.", "reverse": False},
        {"id": 2, "num": 2, "texto": "Prueba de Realidad (distinción entre lo interno/subjetivo y externo/objetivo).", "txt": "Prueba de Realidad (distinción entre lo interno/subjetivo y externo/objetivo).", "reverse": False},
        {"id": 3, "num": 3, "texto": "Congruencia entre el relato de persecución/confinamiento y los hechos observables.", "txt": "Congruencia entre el relato de persecución/confinamiento y los hechos observables.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Presencia de distorsiones paranoicas no explicadas por abuso real.", "txt": "Presencia de distorsiones paranoicas no explicadas por abuso real.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Capacidad para anticipar consecuencias de sus actos.", "txt": "Capacidad para anticipar consecuencias de sus actos.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Juicio social y adherencia a normas aceptables.", "txt": "Juicio social y adherencia a normas aceptables.", "reverse": False},
        {"id": 7, "num": 7, "texto": "Capacidad de introspección clínica (insight).", "txt": "Capacidad de introspección clínica (insight).", "reverse": False},
        {"id": 8, "num": 8, "texto": "Lógica del discurso y formación de conceptos.", "txt": "Lógica del discurso y formación de conceptos.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Riesgo inminente para sí mismo/a debido a alteraciones del pensamiento.", "txt": "Riesgo inminente para sí mismo/a debido a alteraciones del pensamiento.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Riesgo inminente para terceros debido a alteraciones del pensamiento.", "txt": "Riesgo inminente para terceros debido a alteraciones del pensamiento.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'JUICIO-REALIDAD'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('JUICIO-REALIDAD', 'Inventario de Percepción de Realidad y Juicio Clínico', 'IPRJC', 'Psicopatología y Clínica', 'Explora la congruencia entre los hechos percibidos y el entorno observable (entrevista clínica).', 'PARA EL CLÍNICO: Califique del 1 al 5 el juicio y percepción de realidad.', json.dumps(opciones_juicio, ensure_ascii=False), json.dumps(items_juicio, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'JUICIO-REALIDAD'
        """, ('Inventario de Percepción de Realidad y Juicio Clínico', 'IPRJC', 'Psicopatología y Clínica', 'Explora la congruencia entre los hechos percibidos y el entorno observable (entrevista clínica).', 'PARA EL CLÍNICO: Califique del 1 al 5 el juicio y percepción de realidad.', json.dumps(opciones_juicio, ensure_ascii=False), json.dumps(items_juicio, ensure_ascii=False)))
    db.commit()


def process_cuvino_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Presencia de Violencia (CUVINO)" if total > 15 else "Riesgo Bajo o Ausente"
    interpretation = f"Puntuación Total CUVINO: {total} puntos. (Cualquier puntuación mayor a 0 en ítem específico requiere atención al tipo de violencia correspondiente: Castigo, Desapego, Humillación, Coerción, Control)."
    return total, {"Total": total}, classification, interpretation

def process_coercitivo_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Abuso/Control Significativo" if total > 10 else "Bajo o Nulo"
    interpretation = f"Puntuación Total EAPC: {total} puntos. Puntuaciones altas sugieren aislamiento y control coercitivo en la relación."
    return total, {"Total": total}, classification, interpretation

def process_econ_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Violencia Económica Significativa" if total > 10 else "Bajo o Nulo"
    interpretation = f"Puntuación Total IVEP: {total} puntos. Muestra el grado de restricción o abuso financiero ejercido sobre el paciente."
    return total, {"Total": total}, classification, interpretation

def process_bprs_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Sintomatología Grave" if total > 35 else "Sintomatología Leve/Moderada"
    interpretation = f"Puntuación Total BPRS: {total} puntos (Rango 18-126). Sugiere la severidad global de los síntomas psiquiátricos."
    return total, {"Total": total}, classification, interpretation

def process_panss_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Síntomas Positivos Graves" if total > 14 else "Leves/Ausentes"
    interpretation = f"Puntuación Total PANSS-P: {total} puntos (Rango 7-49). Puntuaciones más altas indican mayor presencia de delirios, alucinaciones o suspicacia clínica."
    return total, {"Total": total}, classification, interpretation

def process_juicio_scoring(answers):
    total = sum(int(v) for v in answers.values() if str(v).isdigit())
    classification = "Juicio Alterado" if total > 15 else "Juicio Conservado"
    interpretation = f"Puntuación Total IPRJC: {total} puntos. Evalúa si el paciente conserva la capacidad de comprobar la realidad de forma adecuada."
    return total, {"Total": total}, classification, interpretation


def ensure_emotional_management_tests_definitions(db):
    """
    Registra y homologa las evaluaciones psicométricas de Gestión y Regulación Emocional:
    1. TAS-20 (Escala de Alexitimia de Toronto - Bagby, Parker & Taylor, 1994)
    2. ERQ (Cuestionario de Regulación Emocional - Gross & John, 2003 / Canales et al., 2022)
    3. TMMS-24 (Escala de Inteligencia Emocional Percibida - Fernández-Berrocal et al., 2004)
    4. DERS-E (Escala de Dificultades en la Regulación Emocional - Hervás & Jódar, 2008)
    """
    cursor = db.cursor()

    # 1. TAS-20
    opciones_tas20 = [
        {"val": 1, "text": "1 - Totalmente en desacuerdo", "txt": "1 - Totalmente en desacuerdo"},
        {"val": 2, "text": "2 - En desacuerdo", "txt": "2 - En desacuerdo"},
        {"val": 3, "text": "3 - Ni de acuerdo ni en desacuerdo", "txt": "3 - Ni de acuerdo ni en desacuerdo"},
        {"val": 4, "text": "4 - De acuerdo", "txt": "4 - De acuerdo"},
        {"val": 5, "text": "5 - Totalmente de acuerdo", "txt": "5 - Totalmente de acuerdo"}
    ]
    items_tas20 = [
        {"id": 1, "num": 1, "texto": "A menudo estoy confuso(a) acerca de qué emoción estoy sintiendo.", "txt": "A menudo estoy confuso(a) acerca de qué emoción estoy sintiendo.", "reverse": False},
        {"id": 2, "num": 2, "texto": "Me es difícil encontrar las palabras correctas para expresar mis sentimientos.", "txt": "Me es difícil encontrar las palabras correctas para expresar mis sentimientos.", "reverse": False},
        {"id": 3, "num": 3, "texto": "Tengo sensaciones físicas que incluso los médicos no entienden.", "txt": "Tengo sensaciones físicas que incluso los médicos no entienden.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Soy capaz de describir mis sentimientos fácilmente.", "txt": "Soy capaz de describir mis sentimientos fácilmente.", "reverse": True},
        {"id": 5, "num": 5, "texto": "Prefiero analizar los problemas en lugar de sólo describirlos.", "txt": "Prefiero analizar los problemas en lugar de sólo describirlos.", "reverse": True},
        {"id": 6, "num": 6, "texto": "Cuando estoy disgustado(a), no sé si estoy triste, asustado(a) o enfadado(a).", "txt": "Cuando estoy disgustado(a), no sé si estoy triste, asustado(a) o enfadado(a).", "reverse": False},
        {"id": 7, "num": 7, "texto": "A menudo me siento intrigado(a) por sensaciones en mi cuerpo.", "txt": "A menudo me siento intrigado(a) por sensaciones en mi cuerpo.", "reverse": False},
        {"id": 8, "num": 8, "texto": "Prefiero dejar que las cosas sucedan en vez de entender por qué sucedieron de esa manera.", "txt": "Prefiero dejar que las cosas sucedan en vez de entender por qué sucedieron de esa manera.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Tengo sentimientos que no puedo identificar del todo.", "txt": "Tengo sentimientos que no puedo identificar del todo.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Ser capaz de contactar con las emociones es esencial.", "txt": "Ser capaz de contactar con las emociones es esencial.", "reverse": True},
        {"id": 11, "num": 11, "texto": "Me resulta difícil decir lo que siento sobre otras personas.", "txt": "Me resulta difícil decir lo que siento sobre otras personas.", "reverse": False},
        {"id": 12, "num": 12, "texto": "Las personas me dicen que describa más detalladamente mis sentimientos.", "txt": "Las personas me dicen que describa más detalladamente mis sentimientos.", "reverse": False},
        {"id": 13, "num": 13, "texto": "No sé lo que está pasando dentro de mí.", "txt": "No sé lo que está pasando dentro de mí.", "reverse": False},
        {"id": 14, "num": 14, "texto": "Con frecuencia no sé por qué estoy enfadado(a).", "txt": "Con frecuencia no sé por qué estoy enfadado(a).", "reverse": False},
        {"id": 15, "num": 15, "texto": "Prefiero hablar con las personas sobre sus actividades cotidianas que sobre sus sentimientos.", "txt": "Prefiero hablar con las personas sobre sus actividades cotidianas que sobre sus sentimientos.", "reverse": False},
        {"id": 16, "num": 16, "texto": "Prefiero ver espectáculos de entretenimiento ligero más que dramas psicológicos.", "txt": "Prefiero ver espectáculos de entretenimiento ligero más que dramas psicológicos.", "reverse": False},
        {"id": 17, "num": 17, "texto": "Me es difícil revelar mis sentimientos más íntimos, incluso a los amigos cercanos.", "txt": "Me es difícil revelar mis sentimientos más íntimos, incluso a los amigos cercanos.", "reverse": False},
        {"id": 18, "num": 18, "texto": "Puedo sentirme cercano(a) a alguien incluso en momentos de silencio.", "txt": "Puedo sentirme cercano(a) a alguien incluso en momentos de silencio.", "reverse": True},
        {"id": 19, "num": 19, "texto": "Encuentro útil examinar mis sentimientos para resolver problemas personales.", "txt": "Encuentro útil examinar mis sentimientos para resolver problemas personales.", "reverse": True},
        {"id": 20, "num": 20, "texto": "La búsqueda de significados ocultos en las películas o en las obras de teatro distrae del placer de contemplarlas.", "txt": "La búsqueda de significados ocultos en las películas o en las obras de teatro distrae del placer de contemplarlas.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'TAS-20'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('TAS-20', 'TAS-20 — Escala de Alexitimia de Toronto', 'TAS-20', 'Gestión Emocional',
             'Instrumento de referencia internacional de 20 ítems para evaluar alexitimia, dificultad para identificar y describir sentimientos y estilo de pensamiento externamente orientado.',
             'Indique en qué medida está de acuerdo o en desacuerdo con cada una de las afirmaciones seleccionando del 1 al 5.',
             json.dumps(opciones_tas20, ensure_ascii=False), json.dumps(items_tas20, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'TAS-20'
        """, ('TAS-20 — Escala de Alexitimia de Toronto', 'TAS-20', 'Gestión Emocional',
             'Instrumento de referencia internacional de 20 ítems para evaluar alexitimia, dificultad para identificar y describir sentimientos y estilo de pensamiento externamente orientado.',
             'Indique en qué medida está de acuerdo o en desacuerdo con cada una de las afirmaciones seleccionando del 1 al 5.',
             json.dumps(opciones_tas20, ensure_ascii=False), json.dumps(items_tas20, ensure_ascii=False)))

    # 2. ERQ
    opciones_erq = [
        {"val": 1, "text": "1 - Totalmente en desacuerdo", "txt": "1 - Totalmente en desacuerdo"},
        {"val": 2, "text": "2 - Bastante en desacuerdo", "txt": "2 - Bastante en desacuerdo"},
        {"val": 3, "text": "3 - Algo en desacuerdo", "txt": "3 - Algo en desacuerdo"},
        {"val": 4, "text": "4 - Neutral / Ni de acuerdo ni en desacuerdo", "txt": "4 - Neutral / Ni de acuerdo ni en desacuerdo"},
        {"val": 5, "text": "5 - Algo de acuerdo", "txt": "5 - Algo de acuerdo"},
        {"val": 6, "text": "6 - Bastante de acuerdo", "txt": "6 - Bastante de acuerdo"},
        {"val": 7, "text": "7 - Totalmente de acuerdo", "txt": "7 - Totalmente de acuerdo"}
    ]
    items_erq = [
        {"id": 1, "num": 1, "texto": "Cuando quiero sentir más emociones positivas (como alegría o diversión), cambio la forma en que estoy pensando.", "txt": "Cuando quiero sentir más emociones positivas (como alegría o diversión), cambio la forma en que estoy pensando.", "reverse": False},
        {"id": 2, "num": 2, "texto": "Mantengo mis emociones para mí mismo(a).", "txt": "Mantengo mis emociones para mí mismo(a).", "reverse": False},
        {"id": 3, "num": 3, "texto": "Cuando quiero sentir menos emociones negativas (como tristeza o ira), cambio la forma en que estoy pensando.", "txt": "Cuando quiero sentir menos emociones negativas (como tristeza o ira), cambio la forma en que estoy pensando.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Cuando estoy sintiendo emociones positivas, tengo cuidado de no expresarlas.", "txt": "Cuando estoy sintiendo emociones positivas, tengo cuidado de no expresarlas.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Cuando me enfrento a una situación estresante, me obligo a pensar en ella de una manera que me ayude a mantener la calma.", "txt": "Cuando me enfrento a una situación estresante, me obligo a pensar en ella de una manera que me ayude a mantener la calma.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Controlo mis emociones no expresándolas.", "txt": "Controlo mis emociones no expresándolas.", "reverse": False},
        {"id": 7, "num": 7, "texto": "Cuando quiero sentir más emociones positivas, cambio la forma de pensar acerca de la situación.", "txt": "Cuando quiero sentir más emociones positivas, cambio la forma de pensar acerca de la situación.", "reverse": False},
        {"id": 8, "num": 8, "texto": "Controlo mis emociones cambiando la forma de pensar sobre la situación en la que me encuentro.", "txt": "Controlo mis emociones cambiando la forma de pensar sobre la situación en la que me encuentro.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Cuando estoy sintiendo emociones negativas, me aseguro de no expresarlas.", "txt": "Cuando estoy sintiendo emociones negativas, me aseguro de no expresarlas.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Cuando quiero sentir menos emociones negativas, cambio la forma de pensar sobre la situación.", "txt": "Cuando quiero sentir menos emociones negativas, cambio la forma de pensar sobre la situación.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'ERQ'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('ERQ', 'ERQ — Cuestionario de Regulación Emocional', 'ERQ', 'Gestión Emocional',
             'Evalúa el uso habitual de dos estrategias fundamentales de regulación emocional: Reevaluación Cognitiva y Supresión Expresiva (Gross & John / Canales et al.).',
             'Responda del 1 al 7 el grado en que está de acuerdo con cada frase sobre el manejo de sus emociones positivas y negativas.',
             json.dumps(opciones_erq, ensure_ascii=False), json.dumps(items_erq, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'ERQ'
        """, ('ERQ — Cuestionario de Regulación Emocional', 'ERQ', 'Gestión Emocional',
             'Evalúa el uso habitual de dos estrategias fundamentales de regulación emocional: Reevaluación Cognitiva y Supresión Expresiva (Gross & John / Canales et al.).',
             'Responda del 1 al 7 el grado en que está de acuerdo con cada frase sobre el manejo de sus emociones positivas y negativas.',
             json.dumps(opciones_erq, ensure_ascii=False), json.dumps(items_erq, ensure_ascii=False)))

    # 3. TMMS-24
    opciones_tmms24 = [
        {"val": 1, "text": "1 - Nada de acuerdo", "txt": "1 - Nada de acuerdo"},
        {"val": 2, "text": "2 - Algo de acuerdo", "txt": "2 - Algo de acuerdo"},
        {"val": 3, "text": "3 - Bastante de acuerdo", "txt": "3 - Bastante de acuerdo"},
        {"val": 4, "text": "4 - Muy de acuerdo", "txt": "4 - Muy de acuerdo"},
        {"val": 5, "text": "5 - Totalmente de acuerdo", "txt": "5 - Totalmente de acuerdo"}
    ]
    items_tmms24 = [
        {"id": 1, "num": 1, "texto": "Presto mucha atención a los sentimientos.", "txt": "Presto mucha atención a los sentimientos.", "reverse": False},
        {"id": 2, "num": 2, "texto": "Normalmente me preocupo por lo que siento.", "txt": "Normalmente me preocupo por lo que siento.", "reverse": False},
        {"id": 3, "num": 3, "texto": "Normalmente dedico tiempo a pensar en mis emociones.", "txt": "Normalmente dedico tiempo a pensar en mis emociones.", "reverse": False},
        {"id": 4, "num": 4, "texto": "Pienso que merece la pena prestar atención a mis emociones o estados de ánimo.", "txt": "Pienso que merece la pena prestar atención a mis emociones o estados de ánimo.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Dejo que mis sentimientos afecten a mis pensamientos.", "txt": "Dejo que mis sentimientos afecten a mis pensamientos.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Pienso en mi estado de ánimo constantemente.", "txt": "Pienso en mi estado de ánimo constantemente.", "reverse": False},
        {"id": 7, "num": 7, "texto": "A menudo pienso en mis sentimientos.", "txt": "A menudo pienso en mis sentimientos.", "reverse": False},
        {"id": 8, "num": 8, "texto": "Presto mucha atención a cómo me siento.", "txt": "Presto mucha atención a cómo me siento.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Tengo claros mis sentimientos.", "txt": "Tengo claros mis sentimientos.", "reverse": False},
        {"id": 10, "num": 10, "texto": "Frecuentemente puedo definir mis sentimientos.", "txt": "Frecuentemente puedo definir mis sentimientos.", "reverse": False},
        {"id": 11, "num": 11, "texto": "Casi siempre sé cómo me siento.", "txt": "Casi siempre sé cómo me siento.", "reverse": False},
        {"id": 12, "num": 12, "texto": "Normalmente conozco mis sentimientos sobre las personas.", "txt": "Normalmente conozco mis sentimientos sobre las personas.", "reverse": False},
        {"id": 13, "num": 13, "texto": "A menudo me doy cuenta de mis sentimientos en diferentes situaciones.", "txt": "A menudo me doy cuenta de mis sentimientos en diferentes situaciones.", "reverse": False},
        {"id": 14, "num": 14, "texto": "Siempre puedo decir cómo me siento.", "txt": "Siempre puedo decir cómo me siento.", "reverse": False},
        {"id": 15, "num": 15, "texto": "A veces puedo decir cuáles son mis emociones.", "txt": "A veces puedo decir cuáles son mis emociones.", "reverse": False},
        {"id": 16, "num": 16, "texto": "Puedo llegar a comprender mis sentimientos.", "txt": "Puedo llegar a comprender mis sentimientos.", "reverse": False},
        {"id": 17, "num": 17, "texto": "Aunque a veces me siento triste, suelo tener una visión optimista.", "txt": "Aunque a veces me siento triste, suelo tener una visión optimista.", "reverse": False},
        {"id": 18, "num": 18, "texto": "Aunque me sienta mal, procuro pensar en cosas agradables.", "txt": "Aunque me sienta mal, procuro pensar en cosas agradables.", "reverse": False},
        {"id": 19, "num": 19, "texto": "Cuando estoy triste, pienso en todos los placeres de la vida.", "txt": "Cuando estoy triste, pienso en todos los placeres de la vida.", "reverse": False},
        {"id": 20, "num": 20, "texto": "Intento tener pensamientos positivos aunque me sienta mal.", "txt": "Intento tener pensamientos positivos aunque me sienta mal.", "reverse": False},
        {"id": 21, "num": 21, "texto": "Si doy demasiadas vueltas a las cosas, complicándolas, trato de calmarme.", "txt": "Si doy demasiadas vueltas a las cosas, complicándolas, trato de calmarme.", "reverse": False},
        {"id": 22, "num": 22, "texto": "Me preocupo por tener un buen estado de ánimo.", "txt": "Me preocupo por tener un buen estado de ánimo.", "reverse": False},
        {"id": 23, "num": 23, "texto": "Tengo mucha energía cuando me siento feliz.", "txt": "Tengo mucha energía cuando me siento feliz.", "reverse": False},
        {"id": 24, "num": 24, "texto": "Cuando estoy enfadado(a) intento cambiar mi estado de ánimo.", "txt": "Cuando estoy enfadado(a) intento cambiar mi estado de ánimo.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'TMMS-24'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('TMMS-24', 'TMMS-24 — Escala de Inteligencia Emocional Percibida', 'TMMS-24', 'Gestión Emocional',
             'Versión adaptada al español de 24 ítems que evalúa la inteligencia emocional percibida a través de tres dimensiones clave: Atención, Claridad y Reparación Emocional (Fernández-Berrocal et al., 2004).',
             'Lea atentamente cada afirmación e indique en qué grado está de acuerdo con cada una seleccionando del 1 al 5.',
             json.dumps(opciones_tmms24, ensure_ascii=False), json.dumps(items_tmms24, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'TMMS-24'
        """, ('TMMS-24 — Escala de Inteligencia Emocional Percibida', 'TMMS-24', 'Gestión Emocional',
             'Versión adaptada al español de 24 ítems que evalúa la inteligencia emocional percibida a través de tres dimensiones clave: Atención, Claridad y Reparación Emocional (Fernández-Berrocal et al., 2004).',
             'Lea atentamente cada afirmación e indique en qué grado está de acuerdo con cada una seleccionando del 1 al 5.',
             json.dumps(opciones_tmms24, ensure_ascii=False), json.dumps(items_tmms24, ensure_ascii=False)))

    # 4. DERS-E (28 ítems, Hervás & Jódar, 2008)
    opciones_ders = [
        {"val": 1, "text": "1 - Casi nunca (0-10% de las veces)", "txt": "1 - Casi nunca (0-10% de las veces)"},
        {"val": 2, "text": "2 - A veces (11-35% de las veces)", "txt": "2 - A veces (11-35% de las veces)"},
        {"val": 3, "text": "3 - La mitad de las veces (36-65% de las veces)", "txt": "3 - La mitad de las veces (36-65% de las veces)"},
        {"val": 4, "text": "4 - La mayoría de las veces (66-90% de las veces)", "txt": "4 - La mayoría de las veces (66-90% de las veces)"},
        {"val": 5, "text": "5 - Casi siempre (91-100% de las veces)", "txt": "5 - Casi siempre (91-100% de las veces)"}
    ]
    items_ders = [
        {"id": 1, "num": 1, "texto": "Tengo claros mis sentimientos.", "txt": "Tengo claros mis sentimientos.", "reverse": True},
        {"id": 2, "num": 2, "texto": "Presto atención a cómo me siento.", "txt": "Presto atención a cómo me siento.", "reverse": True},
        {"id": 3, "num": 3, "texto": "Experimento mis emociones como algo arrollador y fuera de control.", "txt": "Experimento mis emociones como algo arrollador y fuera de control.", "reverse": False},
        {"id": 4, "num": 4, "texto": "No tengo idea de cómo me siento.", "txt": "No tengo idea de cómo me siento.", "reverse": False},
        {"id": 5, "num": 5, "texto": "Tengo dificultades para dar sentido a lo que siento.", "txt": "Tengo dificultades para dar sentido a lo que siento.", "reverse": False},
        {"id": 6, "num": 6, "texto": "Me mantengo atento(a) a mis sentimientos.", "txt": "Me mantengo atento(a) a mis sentimientos.", "reverse": True},
        {"id": 7, "num": 7, "texto": "Sé exactamente cómo me siento.", "txt": "Sé exactamente cómo me siento.", "reverse": True},
        {"id": 8, "num": 8, "texto": "Me preocupa lo que estoy sintiendo.", "txt": "Me preocupa lo que estoy sintiendo.", "reverse": False},
        {"id": 9, "num": 9, "texto": "Me doy cuenta de cómo me siento.", "txt": "Me doy cuenta de cómo me siento.", "reverse": True},
        {"id": 10, "num": 10, "texto": "Cuando me siento mal, me enfado conmigo mismo(a) por sentirme de esa manera.", "txt": "Cuando me siento mal, me enfado conmigo mismo(a) por sentirme de esa manera.", "reverse": False},
        {"id": 11, "num": 11, "texto": "Cuando me siento mal, me da vergüenza sentirme así.", "txt": "Cuando me siento mal, me da vergüenza sentirme así.", "reverse": False},
        {"id": 12, "num": 12, "texto": "Cuando me siento mal, me resulta difícil concentrarme en hacer mis tareas.", "txt": "Cuando me siento mal, me resulta difícil concentrarme en hacer mis tareas.", "reverse": False},
        {"id": 13, "num": 13, "texto": "Cuando me siento mal, pierdo el control sobre mis conductas.", "txt": "Cuando me siento mal, pierdo el control sobre mis conductas.", "reverse": False},
        {"id": 14, "num": 14, "texto": "Cuando me siento mal, me siento fuera de control.", "txt": "Cuando me siento mal, me siento fuera de control.", "reverse": False},
        {"id": 15, "num": 15, "texto": "Cuando me siento mal, creo que seguiré sintiéndome así durante mucho tiempo.", "txt": "Cuando me siento mal, creo que seguiré sintiéndome así durante mucho tiempo.", "reverse": False},
        {"id": 16, "num": 16, "texto": "Cuando me siento mal, me cuesta concentrarme en otras cosas.", "txt": "Cuando me siento mal, me cuesta concentrarme en otras cosas.", "reverse": False},
        {"id": 17, "num": 17, "texto": "Cuando me siento mal, creo que acabaré sintiéndome muy deprimido(a).", "txt": "Cuando me siento mal, creo que acabaré sintiéndome muy deprimido(a).", "reverse": False},
        {"id": 18, "num": 18, "texto": "Cuando me siento mal, me siento culpable por sentirme de esa manera.", "txt": "Cuando me siento mal, me siento culpable por sentirme de esa manera.", "reverse": False},
        {"id": 19, "num": 19, "texto": "Cuando me siento mal, me siento como una persona débil por sentirme así.", "txt": "Cuando me siento mal, me siento como una persona débil por sentirme así.", "reverse": False},
        {"id": 20, "num": 20, "texto": "Cuando me siento mal, siento vergüenza por tener esos sentimientos.", "txt": "Cuando me siento mal, siento vergüenza por tener esos sentimientos.", "reverse": False},
        {"id": 21, "num": 21, "texto": "Cuando me siento mal, me resulta difícil concentrarme en el trabajo o estudio.", "txt": "Cuando me siento mal, me resulta difícil concentrarme en el trabajo o estudio.", "reverse": False},
        {"id": 22, "num": 22, "texto": "Cuando me siento mal, siento que pierdo totalmente el control.", "txt": "Cuando me siento mal, siento que pierdo totalmente el control.", "reverse": False},
        {"id": 23, "num": 23, "texto": "Cuando me siento mal, me juzgo negativamente por sentirme así.", "txt": "Cuando me siento mal, me juzgo negativamente por sentirme así.", "reverse": False},
        {"id": 24, "num": 24, "texto": "Cuando me siento mal, siento que no debería sentirme de esa manera.", "txt": "Cuando me siento mal, siento que no debería sentirme de esa manera.", "reverse": False},
        {"id": 25, "num": 25, "texto": "Cuando me siento mal, me siento culpable por tener esos sentimientos.", "txt": "Cuando me siento mal, me siento culpable por tener esos sentimientos.", "reverse": False},
        {"id": 26, "num": 26, "texto": "Cuando me siento mal, me cuesta concentrarme en cualquier actividad.", "txt": "Cuando me siento mal, me cuesta concentrarme en cualquier actividad.", "reverse": False},
        {"id": 27, "num": 27, "texto": "Cuando me siento mal, me resulta muy difícil terminar las cosas que tengo que hacer.", "txt": "Cuando me siento mal, me resulta muy difícil terminar las cosas que tengo que hacer.", "reverse": False},
        {"id": 28, "num": 28, "texto": "Cuando me siento mal, me siento completamente abrumado(a) por mis emociones.", "txt": "Cuando me siento mal, me siento completamente abrumado(a) por mis emociones.", "reverse": False}
    ]
    for ders_code in ['DERS-E', 'DERS']:
        cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (ders_code,))
        if not cursor.fetchone():
            cursor.execute("INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ders_code, 'DERS-E — Escala de Dificultades en la Regulación Emocional', 'DERS-E', 'Gestión Emocional',
                 'Evaluación psicométrica multidimensional de 28 ítems y 5 factores adaptada al español por Hervás & Jódar (2008) a partir de Gratz & Roemer.',
                 'Indique con qué frecuencia experimenta cada una de las siguientes afirmaciones (del 1: Casi nunca al 5: Casi siempre).',
                 json.dumps(opciones_ders, ensure_ascii=False), json.dumps(items_ders, ensure_ascii=False)))
        else:
            cursor.execute("""
                UPDATE tests_definiciones 
                SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
                WHERE code = ?
            """, ('DERS-E — Escala de Dificultades en la Regulación Emocional', 'DERS-E', 'Gestión Emocional',
                 'Evaluación psicométrica multidimensional de 28 ítems y 5 factores adaptada al español por Hervás & Jódar (2008) a partir de Gratz & Roemer.',
                 'Indique con qué frecuencia experimenta cada una de las siguientes afirmaciones (del 1: Casi nunca al 5: Casi siempre).',
                 json.dumps(opciones_ders, ensure_ascii=False), json.dumps(items_ders, ensure_ascii=False), ders_code))

    db.commit()


def ensure_substance_abuse_tests_definitions(db):
    """
    Registra y sincroniza las definiciones oficiales de los tests de Abuso de Sustancias / Adicciones:
    1. CAST (Cannabis Abuse Screening Test - Legleye et al., 2007; OFDT / EMCDDA / OEDA)
    2. CUDIT-R (Cannabis Use Disorders Identification Test - Revised - Adamson et al., 2010; DSM-5 / CIE-11)
    """
    cursor = db.cursor()

    # =========================================================================
    # 1. CAST (Cannabis Abuse Screening Test)
    # =========================================================================
    opciones_cast = [
        {"val": 0, "text": "0 - Nunca", "txt": "0 - Nunca"},
        {"val": 1, "text": "1 - Raramente / Rara vez", "txt": "1 - Raramente / Rara vez"},
        {"val": 2, "text": "2 - De vez en cuando", "txt": "2 - De vez en cuando"},
        {"val": 3, "text": "3 - Bastante a menudo", "txt": "3 - Bastante a menudo"},
        {"val": 4, "text": "4 - Muy a menudo", "txt": "4 - Muy a menudo"}
    ]

    items_cast = [
        {"id": 1, "num": 1, "texto": "¿Ha fumado o consumido cannabis antes del mediodía?", "txt": "¿Ha fumado o consumido cannabis antes del mediodía?"},
        {"id": 2, "num": 2, "texto": "¿Ha fumado o consumido cannabis cuando estaba solo(a)?", "txt": "¿Ha fumado o consumido cannabis cuando estaba solo(a)?"},
        {"id": 3, "num": 3, "texto": "¿Ha tenido problemas de memoria cuando fuma o consume cannabis?", "txt": "¿Ha tenido problemas de memoria cuando fuma o consume cannabis?"},
        {"id": 4, "num": 4, "texto": "¿Le han dicho sus amigos, familiares o conocidos que debería reducir o dejar de consumir cannabis?", "txt": "¿Le han dicho sus amigos, familiares o conocidos que debería reducir o dejar de consumir cannabis?"},
        {"id": 5, "num": 5, "texto": "¿Ha intentado reducir o dejar de consumir cannabis sin conseguirlo?", "txt": "¿Ha intentado reducir o dejar de consumir cannabis sin conseguirlo?"},
        {"id": 6, "num": 6, "texto": "¿Ha tenido problemas derivados de su consumo de cannabis (discusiones, peleas, accidentes, bajo rendimiento escolar o laboral)?", "txt": "¿Ha tenido problemas derivados de su consumo de cannabis (discusiones, peleas, accidentes, bajo rendimiento escolar o laboral)?"}
    ]

    cast_desc = (
        "Instrumento psicométrico de despistaje rápido desarrollado por el Observatorio Francés de Drogas y Toxicomanías (OFDT) "
        "y validado internacionalmente (Legleye et al., 2007; EMCDDA). Evalúa patrones de consumo de riesgo y problemático de cannabis "
        "en los últimos 12 meses mediante baremo aditivo continuo (0-24) y baremo dicotomizado europeo (0-6)."
    )
    cast_instruc = (
        "Las siguientes preguntas se refieren a su consumo de cannabis (marihuana, hachís u otros derivados) durante los últimos 12 meses. "
        "Por favor, marque la opción que mejor describa la frecuencia con la que le ha ocurrido cada una de las siguientes situaciones."
    )

    for cast_code in ['CAST']:
        cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (cast_code,))
        if not cursor.fetchone():
            cursor.execute("""
                INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                cast_code,
                'CAST — Cannabis Abuse Screening Test (Despistaje de Consumo Problemático de Cannabis)',
                'CAST',
                'Abuso de Sustancias / Adicciones',
                cast_desc,
                cast_instruc,
                json.dumps(opciones_cast, ensure_ascii=False),
                json.dumps(items_cast, ensure_ascii=False)
            ))
        else:
            cursor.execute("""
                UPDATE tests_definiciones
                SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
                WHERE code = ?
            """, (
                'CAST — Cannabis Abuse Screening Test (Despistaje de Consumo Problemático de Cannabis)',
                'CAST',
                'Abuso de Sustancias / Adicciones',
                cast_desc,
                cast_instruc,
                json.dumps(opciones_cast, ensure_ascii=False),
                json.dumps(items_cast, ensure_ascii=False),
                cast_code
            ))

    # =========================================================================
    # 2. CUDIT-R (Cannabis Use Disorders Identification Test - Revised)
    # =========================================================================
    opciones_cudit_gral = [
        {"val": 0, "text": "0 - Nunca", "txt": "0 - Nunca"},
        {"val": 1, "text": "1 - Menos de una vez al mes", "txt": "1 - Menos de una vez al mes"},
        {"val": 2, "text": "2 - Mensualmente", "txt": "2 - Mensualmente"},
        {"val": 3, "text": "3 - Semanalmente", "txt": "3 - Semanalmente"},
        {"val": 4, "text": "4 - A diario o casi a diario", "txt": "4 - A diario o casi a diario"}
    ]

    items_cudit_r = [
        {
            "id": 1,
            "num": 1,
            "texto": "¿Con qué frecuencia consume cannabis (marihuana, hachís, extractos)?",
            "txt": "¿Con qué frecuencia consume cannabis (marihuana, hachís, extractos)?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Mensualmente o menos (1)", "txt": "Mensualmente o menos"},
                {"val": 2, "text": "De 2 a 4 veces al mes (2)", "txt": "De 2 a 4 veces al mes"},
                {"val": 3, "text": "De 2 a 3 veces por semana (3)", "txt": "De 2 a 3 veces por semana"},
                {"val": 4, "text": "4 o más veces por semana (4)", "txt": "4 o más veces por semana"}
            ]
        },
        {
            "id": 2,
            "num": 2,
            "texto": "¿Cuántas horas estuvo «colocado/a», «volado/a» o bajo los efectos del cannabis en un día típico en que consumió?",
            "txt": "¿Cuántas horas estuvo «colocado/a», «volado/a» o bajo los efectos del cannabis en un día típico en que consumió?",
            "opciones": [
                {"val": 0, "text": "Menos de 1 hora (0)", "txt": "Menos de 1 hora"},
                {"val": 1, "text": "De 1 a 2 horas (1)", "txt": "De 1 a 2 horas"},
                {"val": 2, "text": "De 3 a 4 horas (2)", "txt": "De 3 a 4 horas"},
                {"val": 3, "text": "De 5 a 6 horas (3)", "txt": "De 5 a 6 horas"},
                {"val": 4, "text": "7 o más horas (4)", "txt": "7 o más horas"}
            ]
        },
        {
            "id": 3,
            "num": 3,
            "texto": "¿Con qué frecuencia durante los últimos 6 meses se encontró con que no podía parar de consumir cannabis una vez que había empezado?",
            "txt": "¿Con qué frecuencia durante los últimos 6 meses se encontró con que no podía parar de consumir cannabis una vez que había empezado?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Menos de una vez al mes (1)", "txt": "Menos de una vez al mes"},
                {"val": 2, "text": "Mensualmente (2)", "txt": "Mensualmente"},
                {"val": 3, "text": "Semanalmente (3)", "txt": "Semanalmente"},
                {"val": 4, "text": "A diario o casi a diario (4)", "txt": "A diario o casi a diario"}
            ]
        },
        {
            "id": 4,
            "num": 4,
            "texto": "¿Con qué frecuencia durante los últimos 6 meses dejó de hacer lo que se esperaba de usted debido al consumo de cannabis?",
            "txt": "¿Con qué frecuencia durante los últimos 6 meses dejó de hacer lo que se esperaba de usted debido al consumo de cannabis?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Menos de una vez al mes (1)", "txt": "Menos de una vez al mes"},
                {"val": 2, "text": "Mensualmente (2)", "txt": "Mensualmente"},
                {"val": 3, "text": "Semanalmente (3)", "txt": "Semanalmente"},
                {"val": 4, "text": "A diario o casi a diario (4)", "txt": "A diario o casi a diario"}
            ]
        },
        {
            "id": 5,
            "num": 5,
            "texto": "¿Con qué frecuencia durante los últimos 6 meses dedicó una gran cantidad de tiempo a conseguir, consumir o recuperarse de los efectos del cannabis?",
            "txt": "¿Con qué frecuencia durante los últimos 6 meses dedicó una gran cantidad de tiempo a conseguir, consumir o recuperarse de los efectos del cannabis?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Menos de una vez al mes (1)", "txt": "Menos de una vez al mes"},
                {"val": 2, "text": "Mensualmente (2)", "txt": "Mensualmente"},
                {"val": 3, "text": "Semanalmente (3)", "txt": "Semanalmente"},
                {"val": 4, "text": "A diario o casi a diario (4)", "txt": "A diario o casi a diario"}
            ]
        },
        {
            "id": 6,
            "num": 6,
            "texto": "¿Con qué frecuencia durante los últimos 6 meses tuvo problemas de memoria o concentración después de haber consumido cannabis?",
            "txt": "¿Con qué frecuencia durante los últimos 6 meses tuvo problemas de memoria o concentración después de haber consumido cannabis?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Menos de una vez al mes (1)", "txt": "Menos de una vez al mes"},
                {"val": 2, "text": "Mensualmente (2)", "txt": "Mensualmente"},
                {"val": 3, "text": "Semanalmente (3)", "txt": "Semanalmente"},
                {"val": 4, "text": "A diario o casi a diario (4)", "txt": "A diario o casi a diario"}
            ]
        },
        {
            "id": 7,
            "num": 7,
            "texto": "¿Con qué frecuencia durante los últimos 6 meses consumió cannabis en situaciones que implicaban peligro físico (por ejemplo, al conducir un vehículo o manejar maquinaria peligrosa)?",
            "txt": "¿Con qué frecuencia durante los últimos 6 meses consumió cannabis en situaciones que implicaban peligro físico (por ejemplo, al conducir un vehículo o manejar maquinaria peligrosa)?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 1, "text": "Menos de una vez al mes (1)", "txt": "Menos de una vez al mes"},
                {"val": 2, "text": "Mensualmente (2)", "txt": "Mensualmente"},
                {"val": 3, "text": "Semanalmente (3)", "txt": "Semanalmente"},
                {"val": 4, "text": "A diario o casi a diario (4)", "txt": "A diario o casi a diario"}
            ]
        },
        {
            "id": 8,
            "num": 8,
            "texto": "¿Ha intentado alguna vez reducir o dejar de consumir cannabis sin tener éxito?",
            "txt": "¿Ha intentado alguna vez reducir o dejar de consumir cannabis sin tener éxito?",
            "opciones": [
                {"val": 0, "text": "Nunca (0)", "txt": "Nunca"},
                {"val": 2, "text": "Sí, pero no en los últimos 6 meses (2)", "txt": "Sí, pero no en los últimos 6 meses"},
                {"val": 4, "text": "Sí, durante los últimos 6 meses (4)", "txt": "Sí, durante los últimos 6 meses"}
            ]
        }
    ]

    cudit_desc = (
        "Cuestionario psicométrico de 8 ítems adaptado del AUDIT de la OMS por Adamson et al. (2010). "
        "Evalúa consumo de riesgo y probable Trastorno por Consumo de Cannabis (TCC según criterios DSM-5 y CIE-11) "
        "en los últimos 6 meses, identificando patrones de uso, pérdida de control y consecuencias negativas."
    )
    cudit_instruc = (
        "Las siguientes preguntas indagan sobre su consumo de cannabis durante los últimos 6 meses. "
        "Por favor, seleccione para cada pregunta la alternativa que describa con mayor exactitud su situación."
    )

    for cudit_code in ['CUDIT-R', 'CUDIT']:
        cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (cudit_code,))
        if not cursor.fetchone():
            cursor.execute("""
                INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                cudit_code,
                'CUDIT-R — Test de Identificación de Trastornos por Consumo de Cannabis (Revisado)',
                'CUDIT-R',
                'Abuso de Sustancias / Adicciones',
                cudit_desc,
                cudit_instruc,
                json.dumps(opciones_cudit_gral, ensure_ascii=False),
                json.dumps(items_cudit_r, ensure_ascii=False)
            ))
        else:
            cursor.execute("""
                UPDATE tests_definiciones
                SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
                WHERE code = ?
            """, (
                'CUDIT-R — Test de Identificación de Trastornos por Consumo de Cannabis (Revisado)',
                'CUDIT-R',
                'Abuso de Sustancias / Adicciones',
                cudit_desc,
                cudit_instruc,
                json.dumps(opciones_cudit_gral, ensure_ascii=False),
                json.dumps(items_cudit_r, ensure_ascii=False),
                cudit_code
            ))

    db.commit()


def ensure_social_anxiety_tests_definitions(db):
    import json
    cursor = db.cursor()
    # SPIN
    spin_opciones = [
        {"val": 0, "text": "Nada"},
        {"val": 1, "text": "Un poco"},
        {"val": 2, "text": "Algo"},
        {"val": 3, "text": "Mucho"},
        {"val": 4, "text": "Extremadamente"}
    ]
    spin_items = [
        {"id": 1, "texto": "Tengo miedo de las personas que tienen autoridad.", "reverse": False},
        {"id": 2, "texto": "Me molesta ruborizarme frente a las personas.", "reverse": False},
        {"id": 3, "texto": "Las fiestas y eventos sociales me asustan.", "reverse": False},
        {"id": 4, "texto": "Evito hablar con personas que no conozco.", "reverse": False},
        {"id": 5, "texto": "Me da mucho miedo que me critiquen.", "reverse": False},
        {"id": 6, "texto": "Evito hacer cosas o hablar con personas por miedo a avergonzarme.", "reverse": False},
        {"id": 7, "texto": "Transpirar frente a las personas me causa angustia.", "reverse": False},
        {"id": 8, "texto": "Evito ir a fiestas.", "reverse": False},
        {"id": 9, "texto": "Evito hacer actividades en las que sea el centro de atencin.", "reverse": False},
        {"id": 10, "texto": "Me da miedo hablar con extraos.", "reverse": False},
        {"id": 11, "texto": "Evito tener que dar discursos.", "reverse": False},
        {"id": 12, "texto": "Hara cualquier cosa por evitar que me critiquen.", "reverse": False},
        {"id": 13, "texto": "Las palpitaciones me molestan cuando estoy con otras personas.", "reverse": False},
        {"id": 14, "texto": "Tengo miedo de hacer las cosas mal cuando me estn observando.", "reverse": False},
        {"id": 15, "texto": "Siento miedo de que la gente me mire.", "reverse": False},
        {"id": 16, "texto": "Evito hablar con cualquier persona que tenga autoridad.", "reverse": False},
        {"id": 17, "texto": "Temblar frente a los dems me angustia.", "reverse": False}
    ]
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'SPIN'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'SPIN', 'Inventario de Fobia Social (SPIN)', 'SPIN', 'Ansiedad',
            'Evala la presencia y severidad de los sntomas de fobia social/ansiedad social.',
            'Indique cunto le han molestado las siguientes situaciones durante la ltima semana.',
            json.dumps(spin_opciones), json.dumps(spin_items)
        ))

    # LSAS
    lsas_opciones = [
        {"val": 0, "text": "0 - Ninguno (Miedo) / Nunca (Evitacin)"},
        {"val": 1, "text": "1 - Leve (Miedo) / Rara vez (Evitacin)"},
        {"val": 2, "text": "2 - Moderado (Miedo) / A veces (Evitacin)"},
        {"val": 3, "text": "3 - Severo (Miedo) / Normalmente (Evitacin)"}
    ]
    sit = [
        "Usar el telfono en pblico.",
        "Participar en grupos pequeos.",
        "Comer en lugares pblicos.",
        "Beber con otras personas en lugares pblicos.",
        "Hablar con alguien que tiene autoridad.",
        "Actuar, presentarse o hablar frente a una audiencia.",
        "Ir a una fiesta.",
        "Trabajar mientras lo observan.",
        "Escribir mientras lo observan.",
        "Llamar a alguien que no conoce muy bien.",
        "Hablar con personas que no conoce muy bien.",
        "Conocer a personas extraas.",
        "Orinar en un bao pblico.",
        "Entrar a una habitacin cuando los dems ya estn sentados.",
        "Ser el centro de atencin.",
        "Hablar sin preparacin (improvisar) en una reunin.",
        "Hacer una prueba o examen.",
        "Expresar desacuerdo o desaprobacin a personas que no conoce muy bien.",
        "Mirar a los ojos de personas que no conoce muy bien.",
        "Dar un informe a un grupo.",
        "Intentar conocer a alguien con fines romnticos/sexuales.",
        "Devolver productos a una tienda.",
        "Dar una fiesta.",
        "Resistir la presin de un vendedor."
    ]
    lsas_items = []
    idx = 1
    for s in sit:
        lsas_items.append({"id": idx, "texto": f"MIEDO: {s}", "reverse": False})
        lsas_items.append({"id": idx+1, "texto": f"EVITACIN: {s}", "reverse": False})
        idx += 2
        
    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'LSAS-SR'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'LSAS-SR', 'Escala de Ansiedad Social de Liebowitz (Auto-reporte)', 'LSAS-SR', 'Ansiedad',
            'Evala el miedo y la evitacin en situaciones sociales y de desempeo.',
            'Para cada situacin, indique el grado de MIEDO que siente y con qu frecuencia EVITA la situacin.',
            json.dumps(lsas_opciones), json.dumps(lsas_items)
        ))
    db.commit()


# =========================================================================
# EVALUACIONES: HIPERSEXUALIDAD Y ADICCIÓN SEXUAL (HBI-19 Y SAST)
# =========================================================================

def ensure_hypersexuality_tests_definitions(db):
    """
    Asegura las definiciones psicométricas en tests_definiciones:
    1. HBI-19: Inventario de Comportamiento Hipersexual (Reid et al.)
    2. SAST: Test de Detección de Adicción Sexual (Patrick Carnes)
    """
    import json
    cursor = db.cursor()

    # 1. HBI-19
    hbi_opciones = [
        {"val": 1, "text": "1 - Nunca"},
        {"val": 2, "text": "2 - Raramente"},
        {"val": 3, "text": "3 - A veces"},
        {"val": 4, "text": "4 - A menudo"},
        {"val": 5, "text": "5 - Muy a menudo"}
    ]
    hbi_items = [
        {"id": 1, "num": 1, "texto": "Utilizo el sexo para olvidarme de las preocupaciones de la vida diaria.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 2, "num": 2, "texto": "Aunque me prometo a mí mismo/a que no volveré a repetir una conducta sexual, vuelvo a caer en ella una y otra vez.", "subescala": "Control", "reverse": False},
        {"id": 3, "num": 3, "texto": "Hacer algo de naturaleza sexual me ayuda a sentirme menos solo/a.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 4, "num": 4, "texto": "Me involucro en actividades sexuales de las que sé que luego me arrepentiré.", "subescala": "Control", "reverse": False},
        {"id": 5, "num": 5, "texto": "Sacrifico cosas que realmente quiero en la vida con tal de tener actividad sexual.", "subescala": "Consecuencias", "reverse": False},
        {"id": 6, "num": 6, "texto": "Recurro a actividades sexuales cuando experimento sentimientos desagradables (ej. frustración, tristeza o enojo).", "subescala": "Afrontamiento", "reverse": False},
        {"id": 7, "num": 7, "texto": "Mis intentos por cambiar mi conducta sexual fracasan.", "subescala": "Control", "reverse": False},
        {"id": 8, "num": 8, "texto": "Cuando me siento inquieto/a o intranquilo/a, recurro al sexo para calmarme.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 9, "num": 9, "texto": "Mis pensamientos y fantasías sexuales me distraen de cumplir tareas importantes.", "subescala": "Consecuencias", "reverse": False},
        {"id": 10, "num": 10, "texto": "Hago cosas sexuales que van en contra de mis propios valores y creencias.", "subescala": "Control", "reverse": False},
        {"id": 11, "num": 11, "texto": "Aunque sé que mi conducta sexual es irresponsable o arriesgada, me resulta muy difícil parar.", "subescala": "Control", "reverse": False},
        {"id": 12, "num": 12, "texto": "Siento que mi conducta sexual me está llevando en una dirección a la que no deseo ir.", "subescala": "Control", "reverse": False},
        {"id": 13, "num": 13, "texto": "Hacer algo sexual me ayuda a sobrellevar el estrés.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 14, "num": 14, "texto": "Mi conducta sexual controla mi vida.", "subescala": "Consecuencias", "reverse": False},
        {"id": 15, "num": 15, "texto": "Mis deseos e impulsos sexuales son más fuertes que mi autodisciplina.", "subescala": "Control", "reverse": False},
        {"id": 16, "num": 16, "texto": "El sexo es una vía para lidiar con el dolor emocional que siento.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 17, "num": 17, "texto": "En el plano sexual, me comporto de formas que considero incorrectas.", "subescala": "Control", "reverse": False},
        {"id": 18, "num": 18, "texto": "Utilizo el sexo como una forma de intentar resolver mis problemas.", "subescala": "Afrontamiento", "reverse": False},
        {"id": 19, "num": 19, "texto": "Mis actividades sexuales interfieren con aspectos importantes de mi vida, como el trabajo o los estudios.", "subescala": "Consecuencias", "reverse": False}
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'HBI-19'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'HBI-19', 'HBI-19 — Inventario de Comportamiento Hipersexual (Reid et al.)', 'HBI-19', 'Sexología y Salud Sexual',
            'Evaluación clínica psicométrica de 19 reactivos para medir el comportamiento sexual compulsivo y la hipersexualidad en dimensiones de Control, Afrontamiento y Consecuencias.',
            'A continuación encontrará una serie de afirmaciones sobre pensamientos, sentimientos y conductas sexuales. Por favor, seleccione la opción que mejor describa la frecuencia con la que ha experimentado cada una durante los últimos 6 meses.',
            json.dumps(hbi_opciones, ensure_ascii=False), json.dumps(hbi_items, ensure_ascii=False)
        ))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'HBI-19'
        """, (
            'HBI-19 — Inventario de Comportamiento Hipersexual (Reid et al.)', 'HBI-19', 'Sexología y Salud Sexual',
            'Evaluación clínica psicométrica de 19 reactivos para medir el comportamiento sexual compulsivo y la hipersexualidad en dimensiones de Control, Afrontamiento y Consecuencias.',
            'A continuación encontrará una serie de afirmaciones sobre pensamientos, sentimientos y conductas sexuales. Por favor, seleccione la opción que mejor describa la frecuencia con la que ha experimentado cada una durante los últimos 6 meses.',
            json.dumps(hbi_opciones, ensure_ascii=False), json.dumps(hbi_items, ensure_ascii=False)
        ))

    # 2. SAST (Patrick Carnes)
    sast_opciones = [
        {"val": 1, "text": "Sí (1 punto)"},
        {"val": 0, "text": "No (0 puntos)"}
    ]
    sast_items = [
        {"id": 1, "num": 1, "texto": "¿Fue usted víctima de abuso sexual durante su infancia o adolescencia?", "subescala": "Antecedentes", "reverse": False},
        {"id": 2, "num": 2, "texto": "¿Tuvieron sus padres problemas con comportamientos sexuales inadecuados o adictivos?", "subescala": "Antecedentes", "reverse": False},
        {"id": 3, "num": 3, "texto": "¿Se encuentra a menudo preocupado/a o pensando de forma obsesiva en temas sexuales?", "subescala": "Preocupación", "reverse": False},
        {"id": 4, "num": 4, "texto": "¿Siente que su comportamiento sexual no es normal?", "subescala": "Consecuencias", "reverse": False},
        {"id": 5, "num": 5, "texto": "¿Alguna vez se siente mal, avergonzado/a o culpable por su conducta sexual?", "subescala": "Consecuencias", "reverse": False},
        {"id": 6, "num": 6, "texto": "¿Su comportamiento sexual le ha generado problemas a usted o a su familia?", "subescala": "Consecuencias", "reverse": False},
        {"id": 7, "num": 7, "texto": "¿Ha buscado alguna vez ayuda profesional para frenar una conducta sexual que no le gustaba?", "subescala": "Control", "reverse": False},
        {"id": 8, "num": 8, "texto": "¿Alguien ha salido lastimado/a emocionalmente debido a su comportamiento sexual?", "subescala": "Consecuencias", "reverse": False},
        {"id": 9, "num": 9, "texto": "¿Alguna de sus actividades o conductas sexuales está al margen de la ley?", "subescala": "Consecuencias", "reverse": False},
        {"id": 10, "num": 10, "texto": "¿Ha intentado dejar algún tipo de actividad sexual y ha fracasado en el intento?", "subescala": "Control", "reverse": False},
        {"id": 11, "num": 11, "texto": "¿Oculta o mantiene en secreto parte de sus conductas sexuales ante los demás?", "subescala": "Secretismo", "reverse": False},
        {"id": 12, "num": 12, "texto": "¿Ha intentado detener o controlar ciertas partes de su vida sexual sin éxito?", "subescala": "Control", "reverse": False},
        {"id": 13, "num": 13, "texto": "¿Alguna vez se ha sentido degradado/a o humillado/a por sus propias conductas sexuales?", "subescala": "Consecuencias", "reverse": False},
        {"id": 14, "num": 14, "texto": "Cuando tiene relaciones o actividad sexual, ¿se siente deprimido/a o vacío/a después?", "subescala": "Consecuencias", "reverse": False},
        {"id": 15, "num": 15, "texto": "¿Siente que está controlado/a por sus deseos sexuales?", "subescala": "Control", "reverse": False},
        {"id": 16, "num": 16, "texto": "¿Ha descuidado partes importantes de su vida (trabajo, familia, amigos) por dedicar demasiado tiempo al sexo?", "subescala": "Consecuencias", "reverse": False},
        {"id": 17, "num": 17, "texto": "¿Llega a pensar que su deseo o apetito sexual es más fuerte que usted?", "subescala": "Control", "reverse": False},
        {"id": 18, "num": 18, "texto": "¿Es el sexo prácticamente lo único en lo que piensa a lo largo del día?", "subescala": "Preocupación", "reverse": False},
        {"id": 19, "num": 19, "texto": "¿Ha sido el sexo (o las fantasías románticas) una vía para escapar de sus problemas cotidianos?", "subescala": "Secretismo", "reverse": False},
        {"id": 20, "num": 20, "texto": "¿Se ha convertido el sexo en lo más importante de su vida?", "subescala": "Preocupación", "reverse": False},
        {"id": 21, "num": 21, "texto": "¿Se encuentra actualmente en un estado de crisis personal o de pareja por cuestiones sexuales?", "subescala": "Consecuencias", "reverse": False},
        {"id": 22, "num": 22, "texto": "¿Siente que su impulso sexual le domina por completo?", "subescala": "Secretismo", "reverse": False},
        {"id": 23, "num": 23, "texto": "¿Ha llegado a poner en riesgo su salud, trabajo o economía debido a sus actividades sexuales?", "subescala": "Secretismo", "reverse": False},
        {"id": 24, "num": 24, "texto": "¿Siente que es incapaz de decir 'no' cuando se le presenta una oportunidad sexual?", "subescala": "Control", "reverse": False},
        {"id": 25, "num": 25, "texto": "¿Dedica una cantidad excesiva de energía mental a planificar o buscar encuentros sexuales?", "subescala": "Preocupación", "reverse": False}
    ]

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'SAST'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'SAST', 'SAST — Test de Detección de Adicción Sexual (Patrick Carnes)', 'SAST', 'Sexología y Salud Sexual',
            'Cuestionario clásico de cribado de 25 reactivos dicotómicos (Sí/No) para la detección temprana de indicadores de adicción al sexo, compulsividad y pérdida de control.',
            'Por favor responda a cada una de las siguientes 25 afirmaciones seleccionando Sí o No según corresponda a su experiencia de vida.',
            json.dumps(sast_opciones, ensure_ascii=False), json.dumps(sast_items, ensure_ascii=False)
        ))
    else:
        cursor.execute("""
            UPDATE tests_definiciones 
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'SAST'
        """, (
            'SAST — Test de Detección de Adicción Sexual (Patrick Carnes)', 'SAST', 'Sexología y Salud Sexual',
            'Cuestionario clásico de cribado de 25 reactivos dicotómicos (Sí/No) para la detección temprana de indicadores de adicción al sexo, compulsividad y pérdida de control.',
            'Por favor responda a cada una de las siguientes 25 afirmaciones seleccionando Sí o No según corresponda a su experiencia de vida.',
            json.dumps(sast_opciones, ensure_ascii=False), json.dumps(sast_items, ensure_ascii=False)
        ))

    db.commit()


def ensure_ados2_mod4_definition(db):
    """
    Registra y homologa en `tests_definiciones` el Protocolo de Entrevista Semiestructurada
    y Observación Clínica para Evaluación de TEA en Adultos (Estructura Módulo 4 - ADOS-2).
    Incluye los 12 ítems de codificación conductual estandarizada:
    - Dominio A (Afecto Social, A1 a A8)
    - Dominio B (Conductas Restringidas y Repetitivas, B1 a B4)
    """
    import json
    cursor = db.cursor()

    ados_opciones = [
        {"val": 0, "text": "0 — Típico / Sin alteración clínica", "txt": "0 — Típico / Sin alteración clínica"},
        {"val": 1, "text": "1 — Ligeramente atípico / Poco frecuente", "txt": "1 — Ligeramente atípico / Poco frecuente"},
        {"val": 2, "text": "2 — Claramente atípico / Interfiere en reciprocidad", "txt": "2 — Claramente atípico / Interfiere en reciprocidad"},
        {"val": 3, "text": "3 — Marcadamente atípico / Grave (convierte a 2 en algoritmo)", "txt": "3 — Marcadamente atípico / Grave (convierte a 2 en algoritmo)"}
    ]

    ados_items = [
        {
            "id": 1, "num": 1, "codigo": "A1", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A1. Regulación del Contacto Visual — Mirada flexible y modulada para iniciar, sostener y regular la interacción social (Evaluar en Bloques 1, 4, 5 y 6).",
            "txt": "A1. Regulación del Contacto Visual — Mirada flexible y modulada para iniciar, sostener y regular la interacción social."
        },
        {
            "id": 2, "num": 2, "codigo": "A2", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A2. Sonrisa Social Recíproca — Sonrisa espontánea y responsiva en correspondencia socioemocional con el evaluador (Evaluar en Bloques 1 y 3).",
            "txt": "A2. Sonrisa Social Recíproca — Sonrisa espontánea y responsiva en correspondencia socioemocional con el evaluador."
        },
        {
            "id": 3, "num": 3, "codigo": "A3", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A3. Integración de Gestos Descriptivos e Instrumentales con el Habla — Coordinación natural de gestos descriptivos, convencionales e instrumentales con la expresión verbal (Evaluar en Bloque 6: Tarea de Demostración).",
            "txt": "A3. Integración de Gestos Descriptivos e Instrumentales con el Habla — Coordinación natural de gestos descriptivos, convencionales e instrumentales con la expresión verbal."
        },
        {
            "id": 4, "num": 4, "codigo": "A4", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A4. Expresión Facial Dirigida al Evaluador — Variedad, congruencia afectiva y dirección comunicativa de las expresiones faciales (Evaluar en Bloques 3 y 6).",
            "txt": "A4. Expresión Facial Dirigida al Evaluador — Variedad, congruencia afectiva y dirección comunicativa de las expresiones faciales."
        },
        {
            "id": 5, "num": 5, "codigo": "A5", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A5. Disfrute Compartido en la Interacción — Placer genuino y sintonía afectiva compartida durante el intercambio conversacional (Evaluar en Bloques 2 y 3).",
            "txt": "A5. Disfrute Compartido en la Interacción — Placer genuino y sintonía afectiva compartida durante el intercambio conversacional."
        },
        {
            "id": 6, "num": 6, "codigo": "A6", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A6. Calidad y Reciprocidad de la Conversación (Ida y vuelta) — Flujo bidireccional, elaboración contingente sobre aportes del interlocutor y cesión de turnos (Evaluar en Bloques 1, 2, 4 y 5).",
            "txt": "A6. Calidad y Reciprocidad de la Conversación (Ida y vuelta) — Flujo bidireccional, elaboración contingente sobre aportes del interlocutor y cesión de turnos."
        },
        {
            "id": 7, "num": 7, "codigo": "A7", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A7. Empatía y Ofertas de Compartir Afecto — Reconocimiento, resonancia afectiva y respuesta empática ante estados emocionales ajenos (Evaluar en Bloques 3 y 4 ante presiones sociales).",
            "txt": "A7. Empatía y Ofertas de Compartir Afecto — Reconocimiento, resonancia afectiva y respuesta empática ante estados emocionales ajenos."
        },
        {
            "id": 8, "num": 8, "codigo": "A8", "subescala": "Dominio A: Afecto Social (AS)",
            "texto": "A8. Iniciativa y Cantidad de Comunicación Social Recíproca — Aperturas sociales espontáneas orientadas al vínculo más allá de demandas informativas (Evaluar en Bloques 1 y 4).",
            "txt": "A8. Iniciativa y Cantidad de Comunicación Social Recíproca — Aperturas sociales espontáneas orientadas al vínculo más allá de demandas informativas."
        },
        {
            "id": 9, "num": 9, "codigo": "B1", "subescala": "Dominio B: Conductas Restringidas y Repetitivas (CRR)",
            "texto": "B1. Lenguaje Estereotipado, Pedante o Prosodia Inusual — Habla formalizada/enciclopédica, frases idiosincrásicas o alteración en entonación/ritmo (Evaluar en Bloques 2 y 5).",
            "txt": "B1. Lenguaje Estereotipado, Pedante o Prosodia Inusual — Habla formalizada/enciclopédica, frases idiosincrásicas o alteración en entonación/ritmo."
        },
        {
            "id": 10, "num": 10, "codigo": "B2", "subescala": "Dominio B: Conductas Restringidas y Repetitivas (CRR)",
            "texto": "B2. Intereses Inusuales o Altamente Circunscritos — Absorción intensa o monólogo persistente en temas específicos que limita la reciprocidad (Evaluar en Bloque 2).",
            "txt": "B2. Intereses Inusuales o Altamente Circunscritos — Absorción intensa o monólogo persistente en temas específicos que limita la reciprocidad."
        },
        {
            "id": 11, "num": 11, "codigo": "B3", "subescala": "Dominio B: Conductas Restringidas y Repetitivas (CRR)",
            "texto": "B3. Manierismos Motores o Estereotipias — Movimientos repetitivos o tensión postural inusual de manos, dedos o cuerpo (Observación transversal y Bloque 6).",
            "txt": "B3. Manierismos Motores o Estereotipias — Movimientos repetitivos o tensión postural inusual de manos, dedos o cuerpo."
        },
        {
            "id": 12, "num": 12, "codigo": "B4", "subescala": "Dominio B: Conductas Restringidas y Repetitivas (CRR)",
            "texto": "B4. Rigidez Cognitiva / Resistencia ante Cambios o Interrupciones — Inflexibilidad mental, adherencia estricta a secuencias o malestar ante cambios o interrupciones (Evaluar en Bloques 1, 5 y 6).",
            "txt": "B4. Rigidez Cognitiva / Resistencia ante Cambios o Interrupciones — Inflexibilidad mental, adherencia estricta a secuencias o malestar ante cambios o interrupciones."
        }
    ]

    ados_nombre = "ADOS-2 (Módulo 4) — Protocolo de Entrevista Semiestructurada y Observación Clínica para Evaluación de TEA en Adultos"
    ados_desc = (
        "Guía de administración conversacional y codificación conductual estandarizada para adolescentes tardíos y adultos con fluidez verbal "
        "(Estructura Módulo 4). Evalúa Afecto Social (Dominio A: A1-A8) y Conductas Restringidas y Repetitivas (Dominio B: B1-B4) a través de 6 bloques temáticos."
    )
    ados_inst = (
        "EXCLUSIVO PARA EL EVALUADOR CLÍNICO: Mantenga una postura conversacional natural, aplique presiones sociales deliberadas "
        "(pausas, comentarios personales para evaluar reciprocidad, interrupción suave en tarea de demostración) y codifique cada ítem "
        "conductual de 0 a 3 (0 = Típico, 1 = Ligeramente atípico, 2 = Claramente atípico, 3 = Marcadamente atípico; en el algoritmo 3 se convierte a 2)."
    )

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'ADOS-2-M4'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'ADOS-2-M4', ados_nombre, 'ADOS-2 (M4)', 'Neurodesarrollo y Neuropsicología',
            ados_desc, ados_inst,
            json.dumps(ados_opciones, ensure_ascii=False), json.dumps(ados_items, ensure_ascii=False)
        ))
    else:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?
            WHERE code = 'ADOS-2-M4'
        """, (
            ados_nombre, 'ADOS-2 (M4)', 'Neurodesarrollo y Neuropsicología',
            ados_desc, ados_inst,
            json.dumps(ados_opciones, ensure_ascii=False), json.dumps(ados_items, ensure_ascii=False)
        ))

    db.commit()




def ensure_aq_retro_definition(db):
    """
    Registra y homologa en `tests_definiciones` el Cociente de Espectro Autista - Versión Retrospectiva
    para Informantes (Padres / Cuidadores) (Baron-Cohen et al., 2001).
    Contiene 50 afirmaciones Likert (1-4) de conducta en la infancia/adolescencia y 5 preguntas clínicas abiertas (A a E / 51-55).
    """
    import json
    cursor = db.cursor()

    aq_opciones = [
        {
                "val": 1,
                "text": "Totalmente de acuerdo (TA)",
                "txt": "Totalmente de acuerdo (TA)",
                "valor": 1
        },
        {
                "val": 2,
                "text": "Parcialmente de acuerdo (PA)",
                "txt": "Parcialmente de acuerdo (PA)",
                "valor": 2
        },
        {
                "val": 3,
                "text": "Parcialmente en desacuerdo (PD)",
                "txt": "Parcialmente en desacuerdo (PD)",
                "valor": 3
        },
        {
                "val": 4,
                "text": "Totalmente en desacuerdo (TD)",
                "txt": "Totalmente en desacuerdo (TD)",
                "valor": 4
        }
]

    aq_items = [
        {
                "id": 1,
                "num": 1,
                "texto": "Prefería hacer cosas o jugar con otros niños antes que hacerlo solo/ a.",
                "txt": "Prefería hacer cosas o jugar con otros niños antes que hacerlo solo/ a.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 2,
                "num": 2,
                "texto": "Tendía a realizar las cosas de una misma manera una y otra vez (le gustaban mucho las rutinas repetitivas).",
                "txt": "Tendía a realizar las cosas de una misma manera una y otra vez (le gustaban mucho las rutinas repetitivas).",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 3,
                "num": 3,
                "texto": "Si intentaba imaginar algo, le resultaba muy fácil formarse una imagen mental en su cabeza.",
                "txt": "Si intentaba imaginar algo, le resultaba muy fácil formarse una imagen mental en su cabeza.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 4,
                "num": 4,
                "texto": "Con frecuencia se concentraba tanto en una sola actividad o interés que se aislaba del entorno y parecía no escuchar a los demás.",
                "txt": "Con frecuencia se concentraba tanto en una sola actividad o interés que se aislaba del entorno y parecía no escuchar a los demás.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 5,
                "num": 5,
                "texto": "Solía notar ruidos leves o sonidos de fondo que otras personas de la casa no percibían.",
                "txt": "Solía notar ruidos leves o sonidos de fondo que otras personas de la casa no percibían.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 6,
                "num": 6,
                "texto": "Solía prestar mucha atención a los números de matrículas de autos, números de teléfono, fechas o tipos de información similar.",
                "txt": "Solía prestar mucha atención a los números de matrículas de autos, números de teléfono, fechas o tipos de información similar.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 7,
                "num": 7,
                "texto": "A menudo otras personas o familiares comentaban que lo que decía resultaba poco educado o fuera de lugar, aunque él/ ella no lo hiciera con mala intención.",
                "txt": "A menudo otras personas o familiares comentaban que lo que decía resultaba poco educado o fuera de lugar, aunque él/ ella no lo hiciera con mala intención.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 8,
                "num": 8,
                "texto": "Cuando leía un cuento o veía una película, podía imaginarse fácilmente cómo se sentían o qué aspecto tenían los personajes.",
                "txt": "Cuando leía un cuento o veía una película, podía imaginarse fácilmente cómo se sentían o qué aspecto tenían los personajes.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 9,
                "num": 9,
                "texto": "Le fascinaban las fechas, los calendarios o datos muy específicos.",
                "txt": "Le fascinaban las fechas, los calendarios o datos muy específicos.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 10,
                "num": 10,
                "texto": "En un grupo social o reunión familiar, era capaz de seguir fácilmente las conversaciones de varias personas al mismo tiempo.",
                "txt": "En un grupo social o reunión familiar, era capaz de seguir fácilmente las conversaciones de varias personas al mismo tiempo.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 11,
                "num": 11,
                "texto": "Le resultaban fáciles las situaciones sociales nuevas y hacer nuevos amigos en la escuela o el barrio.",
                "txt": "Le resultaban fáciles las situaciones sociales nuevas y hacer nuevos amigos en la escuela o el barrio.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 12,
                "num": 12,
                "texto": "Tendía a fijarse en detalles minuciosos de objetos, ropa o imágenes que a los demás les pasaban desapercibidos.",
                "txt": "Tendía a fijarse en detalles minuciosos de objetos, ropa o imágenes que a los demás les pasaban desapercibidos.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 13,
                "num": 13,
                "texto": "Prefería ir a una biblioteca o quedarse en su cuarto leyendo/investigando antes que ir a una fiesta de cumpleaños infantil.",
                "txt": "Prefería ir a una biblioteca o quedarse en su cuarto leyendo/investigando antes que ir a una fiesta de cumpleaños infantil.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 14,
                "num": 14,
                "texto": "Inventar juegos de fantasía o historias imaginarias con otros niños le resultaba fácil y natural.",
                "txt": "Inventar juegos de fantasía o historias imaginarias con otros niños le resultaba fácil y natural.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 15,
                "num": 15,
                "texto": "Se sentía atraído/ a e interesado/ a de forma espontánea por otros niños y buscaba interactuar con ellos.",
                "txt": "Se sentía atraído/ a e interesado/ a de forma espontánea por otros niños y buscaba interactuar con ellos.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 16,
                "num": 16,
                "texto": "Solía tener intereses o pasiones muy intensas y profundas, y se molestaba mucho si no se le permitía dedicarse a ellas.",
                "txt": "Solía tener intereses o pasiones muy intensas y profundas, y se molestaba mucho si no se le permitía dedicarse a ellas.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 17,
                "num": 17,
                "texto": "Disfrutaba de las charlas casuales o 'charlas superficiales' (charla social de cortesía) con otras personas.",
                "txt": "Disfrutaba de las charlas casuales o 'charlas superficiales' (charla social de cortesía) con otras personas.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 18,
                "num": 18,
                "texto": "Cuando hablaba, no siempre resultaba fácil para los demás intercalar una palabra o cambiar de tema de conversación.",
                "txt": "Cuando hablaba, no siempre resultaba fácil para los demás intercalar una palabra o cambiar de tema de conversación.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 19,
                "num": 19,
                "texto": "Le fascinaban los números, patrones matemáticos, horarios de trenes/ rutas o listas ordenadas.",
                "txt": "Le fascinaban los números, patrones matemáticos, horarios de trenes/ rutas o listas ordenadas.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 20,
                "num": 20,
                "texto": "Cuando veía una película o escuchaba un relato, le costaba comprender las verdaderas intenciones o motivos de los personajes.",
                "txt": "Cuando veía una película o escuchaba un relato, le costaba comprender las verdaderas intenciones o motivos de los personajes.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 21,
                "num": 21,
                "texto": "No disfrutaba especialmente con libros o juegos de ficción y fantasía; prefería los hechos reales y datos concretos.",
                "txt": "No disfrutaba especialmente con libros o juegos de ficción y fantasía; prefería los hechos reales y datos concretos.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 22,
                "num": 22,
                "texto": "Le resultaba difícil hacer amigos nuevos o mantener las amistades a lo largo del tiempo.",
                "txt": "Le resultaba difícil hacer amigos nuevos o mantener las amistades a lo largo del tiempo.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 23,
                "num": 23,
                "texto": "Notaba continuamente patrones o regularidades en las cosas que le rodeaban (formas, colores, números, secuencias).",
                "txt": "Notaba continuamente patrones o regularidades en las cosas que le rodeaban (formas, colores, números, secuencias).",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 24,
                "num": 24,
                "texto": "Prefería ir al teatro o a eventos culturales antes que a museos de ciencia, tecnología o historia natural.",
                "txt": "Prefería ir al teatro o a eventos culturales antes que a museos de ciencia, tecnología o historia natural.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 25,
                "num": 25,
                "texto": "No se alteraba ni se angustiaba si su rutina diaria cambiaba repentinamente sin previo aviso.",
                "txt": "No se alteraba ni se angustiaba si su rutina diaria cambiaba repentinamente sin previo aviso.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 26,
                "num": 26,
                "texto": "A menudo no sabía cómo iniciar, mantener o continuar una conversación fluida con sus compañeros de clase.",
                "txt": "A menudo no sabía cómo iniciar, mantener o continuar una conversación fluida con sus compañeros de clase.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 27,
                "num": 27,
                "texto": "Le resultaba fácil 'leer entre líneas' cuando alguien le hablaba (entender bromas, ironías, metáforas o sarcasmos).",
                "txt": "Le resultaba fácil 'leer entre líneas' cuando alguien le hablaba (entender bromas, ironías, metáforas o sarcasmos).",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 28,
                "num": 28,
                "texto": "Solía concentrarse más en el panorama general de una imagen o situación que en los detalles pequeños.",
                "txt": "Solía concentrarse más en el panorama general de una imagen o situación que en los detalles pequeños.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 29,
                "num": 29,
                "texto": "No era especialmente bueno/ a recordando fechas de cumpleaños o listas de números telefónicos.",
                "txt": "No era especialmente bueno/ a recordando fechas de cumpleaños o listas de números telefónicos.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 30,
                "num": 30,
                "texto": "Solía captar rápidamente si alguno de sus compañeros o familiares estaba aburrido o incómodo con lo que él/ ella decía.",
                "txt": "Solía captar rápidamente si alguno de sus compañeros o familiares estaba aburrido o incómodo con lo que él/ ella decía.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 31,
                "num": 31,
                "texto": "Le resultaba fácil realizar más de una actividad a la vez (por ejemplo, escuchar una instrucción mientras hacía otra tarea).",
                "txt": "Le resultaba fácil realizar más de una actividad a la vez (por ejemplo, escuchar una instrucción mientras hacía otra tarea).",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 32,
                "num": 32,
                "texto": "Cuando hablaba por teléfono, no estaba seguro/ a de cuándo era su turno de hablar o cuándo la otra persona quería terminar.",
                "txt": "Cuando hablaba por teléfono, no estaba seguro/ a de cuándo era su turno de hablar o cuándo la otra persona quería terminar.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 33,
                "num": 33,
                "texto": "Disfrutaba haciendo cosas espontáneas e imprevistas sobre la marcha.",
                "txt": "Disfrutaba haciendo cosas espontáneas e imprevistas sobre la marcha.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 34,
                "num": 34,
                "texto": "A menudo era el/ la último/ a en captar el sentido de un chiste, chiste de doble sentido o broma entre compañeros.",
                "txt": "A menudo era el/ la último/ a en captar el sentido de un chiste, chiste de doble sentido o broma entre compañeros.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 35,
                "num": 35,
                "texto": "Le resultaba muy fácil interpretar lo que otra persona sentía o pensaba con solo mirarle la cara o expresión.",
                "txt": "Le resultaba muy fácil interpretar lo que otra persona sentía o pensaba con solo mirarle la cara o expresión.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 36,
                "num": 36,
                "texto": "Si había una interrupción en lo que estaba haciendo, podía volver a su tarea anterior rápidamente y sin frustración.",
                "txt": "Si había una interrupción en lo que estaba haciendo, podía volver a su tarea anterior rápidamente y sin frustración.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 37,
                "num": 37,
                "texto": "Se le daba bien mantener una conversación social relajada y bidireccional con sus pares.",
                "txt": "Se le daba bien mantener una conversación social relajada y bidireccional con sus pares.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 38,
                "num": 38,
                "texto": "La gente solía decirle que repetía las mismas cosas o hablaba insistentemente de un mismo tema sin parar.",
                "txt": "La gente solía decirle que repetía las mismas cosas o hablaba insistentemente de un mismo tema sin parar.",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 39,
                "num": 39,
                "texto": "Cuando era pequeño/ a, solía disfrutar mucho jugando con otros niños a juegos que implicaran fingir o hacer como si (juego simbólico: jugar a papás/ mamás, profesiones, etc.).",
                "txt": "Cuando era pequeño/ a, solía disfrutar mucho jugando con otros niños a juegos que implicaran fingir o hacer como si (juego simbólico: jugar a papás/ mamás, profesiones, etc.).",
                "subescala": "Comunicación Pragmática",
                "tipo": "opcion"
        },
        {
                "id": 40,
                "num": 40,
                "texto": "Le gustaba recopilar información detallada sobre categorías de cosas (ej. razas de perros, tipos de aviones, minerales, marcas de autos, dinosaurios, etc.).",
                "txt": "Le gustaba recopilar información detallada sobre categorías de cosas (ej. razas de perros, tipos de aviones, minerales, marcas de autos, dinosaurios, etc.).",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 41,
                "num": 41,
                "texto": "Le resultaba difícil imaginarse a sí mismo/ a en el lugar de otra persona (ponerse en los zapatos del otro).",
                "txt": "Le resultaba difícil imaginarse a sí mismo/ a en el lugar de otra persona (ponerse en los zapatos del otro).",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 42,
                "num": 42,
                "texto": "Le gustaba planificar meticulosamente cualquier salida, paseo o actividad en la que fuera a participar.",
                "txt": "Le gustaba planificar meticulosamente cualquier salida, paseo o actividad en la que fuera a participar.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 43,
                "num": 43,
                "texto": "Disfrutaba mucho asistiendo a eventos sociales animados, fiestas concurridas o reuniones multitudinarias.",
                "txt": "Disfrutaba mucho asistiendo a eventos sociales animados, fiestas concurridas o reuniones multitudinarias.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 44,
                "num": 44,
                "texto": "Le resultaba difícil comprender las intenciones de otras personas o anticipar por qué actuaban de determinada manera.",
                "txt": "Le resultaba difícil comprender las intenciones de otras personas o anticipar por qué actuaban de determinada manera.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 45,
                "num": 45,
                "texto": "Las situaciones nuevas o encontrarse con personas desconocidas le causaban bastante ansiedad o incomodidad.",
                "txt": "Las situaciones nuevas o encontrarse con personas desconocidas le causaban bastante ansiedad o incomodidad.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 46,
                "num": 46,
                "texto": "Disfrutaba conociendo gente nueva y adaptándose a entornos sociales desconocidos.",
                "txt": "Disfrutaba conociendo gente nueva y adaptándose a entornos sociales desconocidos.",
                "subescala": "Cambio de Atención (Flexibilidad)",
                "tipo": "opcion"
        },
        {
                "id": 47,
                "num": 47,
                "texto": "Solía ser muy diplomático/ a y cuidadoso/ a para no herir los sentimientos de los demás con sus palabras.",
                "txt": "Solía ser muy diplomático/ a y cuidadoso/ a para no herir los sentimientos de los demás con sus palabras.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 48,
                "num": 48,
                "texto": "Le costaba recordar las fechas de cumpleaños o eventos sociales importantes de familiares o amigos.",
                "txt": "Le costaba recordar las fechas de cumpleaños o eventos sociales importantes de familiares o amigos.",
                "subescala": "Habilidades Sociales",
                "tipo": "opcion"
        },
        {
                "id": 49,
                "num": 49,
                "texto": "Le resultaba muy fácil jugar con otros niños a juegos de roles o actuar papeles en obras escolares.",
                "txt": "Le resultaba muy fácil jugar con otros niños a juegos de roles o actuar papeles en obras escolares.",
                "subescala": "Atención al Detalle",
                "tipo": "opcion"
        },
        {
                "id": 50,
                "num": 50,
                "texto": "Le resultaba muy fácil captar lo que los demás querían decir a través de sus gestos, miradas o lenguaje corporal.",
                "txt": "Le resultaba muy fácil captar lo que los demás querían decir a través de sus gestos, miradas o lenguaje corporal.",
                "subescala": "Imaginación y Empatía",
                "tipo": "opcion"
        },
        {
                "id": 51,
                "num": 51,
                "codigo": "A",
                "titulo": "A. Hitos del Neurodesarrollo y Primeros Años (0 a 4 años)",
                "texto": "A. Hitos del Neurodesarrollo y Primeros Años (0 a 4 años): ¿Recuerda cómo fue la adquisición del lenguaje (primeras palabras, frases), la respuesta cuando le llamaban por su nombre, el contacto ocular o la sonrisa en los primeros años? ¿Hubo alguna particularidad que le llamara la atención a usted o a los pediatras?",
                "subescala": "Preguntas Clínicas de Desarrollo Retrospectivo",
                "tipo": "textarea",
                "requerido": False
        },
        {
                "id": 52,
                "num": 52,
                "codigo": "B",
                "titulo": "B. Estilo de Juego e Imaginación en la Niñez (4 a 10 años)",
                "texto": "B. Estilo de Juego e Imaginación en la Niñez (4 a 10 años): ¿Cómo jugaba cuando estaba solo/ a y con otros niños? ¿Solía alinear juguetes, ordenar por colores, clasificar objetos o prefería juegos de ficción compartidos? ¿Le gustaba jugar con otros o prefería observar desde la distancia?",
                "subescala": "Preguntas Clínicas de Desarrollo Retrospectivo",
                "tipo": "textarea",
                "requerido": False
        },
        {
                "id": 53,
                "num": 53,
                "codigo": "C",
                "titulo": "C. Reactividad y Sensibilidad Sensorial",
                "texto": "C. Reactividad y Sensibilidad Sensorial: En su infancia y adolescencia, ¿mostraba molestias intensas ante ruidos fuertes (licuadoras, truenos, globos), etiquetas de ropa o texturas de telas, cortes de pelo, lavado de dientes o selectividad extrema con ciertos alimentos/ olores?",
                "subescala": "Preguntas Clínicas de Desarrollo Retrospectivo",
                "tipo": "textarea",
                "requerido": False
        },
        {
                "id": 54,
                "num": 54,
                "codigo": "D",
                "titulo": "D. Intereses Especiales y Pasiones Absorbentes",
                "texto": "D. Intereses Especiales y Pasiones Absorbentes: ¿Tuvo algún tema, área de estudio o afición a la que dedicara horas interminables de forma altamente focalizada (ej. dinosaurios, tecnología, dibujo, mapas, música, colecciones)? ¿Qué ocurría si se le interrumpía?",
                "subescala": "Preguntas Clínicas de Desarrollo Retrospectivo",
                "tipo": "textarea",
                "requerido": False
        },
        {
                "id": 55,
                "num": 55,
                "codigo": "E",
                "titulo": "E. Adaptación Escolar, Socialización y Manejo del Estrés",
                "texto": "E. Adaptación Escolar, Socialización y Manejo del Estrés: ¿Cómo fue su experiencia en la escuela primaria y secundaria? ¿Tuvo amigos íntimos estables, le costaba integrarse en grupos o sufrió acoso/ bullying escolar? Cuando se sentía sobrecargado/ a o frustrado/ a, ¿cómo reaccionaba (rabietas intensas, llanto, aislamiento total, encierro en su habitación)?",
                "subescala": "Preguntas Clínicas de Desarrollo Retrospectivo",
                "tipo": "textarea",
                "requerido": False
        }
]

    aq_nombre = "AQ (Retrospectivo / Inverso) — Cociente de Espectro Autista para Informantes (Padres / Cuidadores)"
    aq_siglas = "AQ-Retro / Inverso"
    aq_cat = "Neurodesarrollo y Neuropsicología"
    aq_desc = (
        "Cuestionario retrospectivo (AQ Inverso para Padres/Cuidadores) de 50 ítems sobre conducta en infancia/adolescencia "
        "(0 a 50 puntos, corte TEA >= 32), más 5 preguntas clínicas abiertas de neurodesarrollo temprano."
    )
    aq_inst = (
        "Estimados padres o cuidadores: Este cuestionario forma parte del proceso de evaluación clínica especializada. "
        "Por favor, responda a cada una de las 50 afirmaciones pensando en cómo era y se comportaba la persona evaluada durante su niñez y adolescencia "
        "(especialmente entre los 4 y los 16 años). Al finalizar, encontrará 5 preguntas abiertas donde podrá aportar detalles y anécdotas de su desarrollo."
    )

    aq_reglas = {
        "tipo_escala": "Likert 1-4",
        "opciones": {"1": "TA", "2": "PA", "3": "PD", "4": "TD"},
        "acuerdo_items": [2, 4, 5, 6, 7, 9, 12, 13, 16, 18, 19, 20, 21, 22, 23, 26, 32, 34, 38, 40, 41, 42, 44, 45, 48],
        "desacuerdo_items": [1, 3, 8, 10, 11, 14, 15, 17, 24, 25, 27, 28, 29, 30, 31, 33, 35, 36, 37, 39, 43, 46, 47, 49, 50],
        "criterio_puntuacion": "1 punto si acuerdo (TA/PA) en items acuerdo; 1 punto si desacuerdo (TD/PD) en items desacuerdo.",
        "puntuacion_maxima": 50,
        "subescalas": {
            "Habilidades Sociales": [1, 11, 13, 15, 22, 36, 44, 45, 47, 48],
            "Cambio de Atención (Flexibilidad)": [2, 4, 10, 16, 25, 32, 34, 37, 43, 46],
            "Atención al Detalle": [5, 6, 9, 12, 19, 23, 28, 29, 30, 49],
            "Comunicación Pragmática": [7, 17, 18, 26, 27, 31, 33, 35, 38, 39],
            "Imaginación y Empatía": [3, 8, 14, 20, 21, 24, 40, 41, 42, 50]
        },
        "puntos_de_corte": {
            "neurotipico": "0-21",
            "fenotipo_ampliado_bap": "22-25",
            "clinico_significativo": "26-31",
            "corte_tea": "32-50"
        },
        "preguntas_cualitativas_abiertas": [51, 52, 53, 54, 55]
    }

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'AQ-RETRO'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'AQ-RETRO', aq_nombre, aq_siglas, aq_cat,
            aq_desc, aq_inst,
            json.dumps(aq_opciones, ensure_ascii=False), json.dumps(aq_items, ensure_ascii=False),
            json.dumps(aq_reglas, ensure_ascii=False)
        ))
    else:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
            WHERE code = 'AQ-RETRO'
        """, (
            aq_nombre, aq_siglas, aq_cat,
            aq_desc, aq_inst,
            json.dumps(aq_opciones, ensure_ascii=False), json.dumps(aq_items, ensure_ascii=False),
            json.dumps(aq_reglas, ensure_ascii=False)
        ))

    db.commit()


def ensure_asrs_inf_definition(db):
    """
    Registra y homologa en `tests_definiciones` el ASRS v1.1 para Informantes / Familiares (OMS).
    18 ítems en 3ra persona evaluados por pareja o familiar del adulto.
    """
    import json
    cursor = db.cursor()

    asrs_opciones = [
        {"val": 0, "text": "Nunca", "txt": "Nunca", "valor": 0},
        {"val": 1, "text": "Raramente", "txt": "Raramente", "valor": 1},
        {"val": 2, "text": "Algunas veces", "txt": "Algunas veces", "valor": 2},
        {"val": 3, "text": "A menudo", "txt": "A menudo", "valor": 3},
        {"val": 4, "text": "Muy a menudo", "txt": "Muy a menudo", "valor": 4}
    ]

    asrs_items = [
        {"id": 1, "num": 1, "texto": "¿Con qué frecuencia tiene dificultades para finalizar los detalles de un proyecto una vez que las partes desafiantes han concluido?", "txt": "¿Con qué frecuencia tiene dificultades para finalizar los detalles de un proyecto una vez que las partes desafiantes han concluido?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 2, "num": 2, "texto": "¿Con qué frecuencia le resulta difícil ordenar las cosas cuando tiene que realizar una tarea que requiere organización?", "txt": "¿Con qué frecuencia le resulta difícil ordenar las cosas cuando tiene que realizar una tarea que requiere organización?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 3, "num": 3, "texto": "¿Con qué frecuencia tiene problemas para recordar citas u obligaciones cotidianas?", "txt": "¿Con qué frecuencia tiene problemas para recordar citas u obligaciones cotidianas?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 4, "num": 4, "texto": "Cuando tiene una tarea que requiere pensar mucho, ¿con qué frecuencia la evita o posterga empezarla?", "txt": "Cuando tiene una tarea que requiere pensar mucho, ¿con qué frecuencia la evita o posterga empezarla?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 5, "num": 5, "texto": "¿Con qué frecuencia mueve o retuerce las manos o los pies cuando tiene que permanecer sentado/a por mucho tiempo?", "txt": "¿Con qué frecuencia mueve o retuerce las manos o los pies cuando tiene que permanecer sentado/a por mucho tiempo?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 6, "num": 6, "texto": "¿Con qué frecuencia se siente excesivamente activo/a o impulsado/a a hacer cosas como si tuviera un motor interno?", "txt": "¿Con qué frecuencia se siente excesivamente activo/a o impulsado/a a hacer cosas como si tuviera un motor interno?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 7, "num": 7, "texto": "¿Con qué frecuencia comete errores por descuido cuando tiene que trabajar en un proyecto aburrido o difícil?", "txt": "¿Con qué frecuencia comete errores por descuido cuando tiene que trabajar en un proyecto aburrido o difícil?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 8, "num": 8, "texto": "¿Con qué frecuencia tiene dificultad para mantener la atención cuando está realizando un trabajo monótono o repetitivo?", "txt": "¿Con qué frecuencia tiene dificultad para mantener la atención cuando está realizando un trabajo monótono o repetitivo?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 9, "num": 9, "texto": "¿Con qué frecuencia tiene dificultades para concentrarse en lo que la gente le dice, incluso cuando le están hablando directamente?", "txt": "¿Con qué frecuencia tiene dificultades para concentrarse en lo que la gente le dice, incluso cuando le están hablando directamente?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 10, "num": 10, "texto": "¿Con qué frecuencia pierde o extravía cosas necesarias en la casa o en el trabajo (llaves, billetera, celular, documentos)?", "txt": "¿Con qué frecuencia pierde o extravía cosas necesarias en la casa o en el trabajo (llaves, billetera, celular, documentos)?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 11, "num": 11, "texto": "¿Con qué frecuencia se distrae con la actividad o el ruido que ocurre a su alrededor?", "txt": "¿Con qué frecuencia se distrae con la actividad o el ruido que ocurre a su alrededor?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 12, "num": 12, "texto": "¿Con qué frecuencia se levanta de su asiento en reuniones o en otras situaciones donde se espera que permanezca sentado/a?", "txt": "¿Con qué frecuencia se levanta de su asiento en reuniones o en otras situaciones donde se espera que permanezca sentado/a?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 13, "num": 13, "texto": "¿Con qué frecuencia se siente inquieto/a, intranquilo/a o con dificultad para estar en reposo?", "txt": "¿Con qué frecuencia se siente inquieto/a, intranquilo/a o con dificultad para estar en reposo?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 14, "num": 14, "texto": "¿Con qué frecuencia le cuesta relajarse o desconectar cuando tiene tiempo libre para sí mismo/a?", "txt": "¿Con qué frecuencia le cuesta relajarse o desconectar cuando tiene tiempo libre para sí mismo/a?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 15, "num": 15, "texto": "¿Con qué frecuencia habla en exceso o de forma atropellada en situaciones sociales?", "txt": "¿Con qué frecuencia habla en exceso o de forma atropellada en situaciones sociales?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 16, "num": 16, "texto": "Cuando está en una conversación, ¿con qué frecuencia termina las frases de los demás o contesta antes de que terminen la pregunta?", "txt": "Cuando está en una conversación, ¿con qué frecuencia termina las frases de los demás o contesta antes de que terminen la pregunta?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 17, "num": 17, "texto": "¿Con qué frecuencia tiene dificultades para esperar su turno en situaciones donde se requiere hacer fila o esperar?", "txt": "¿Con qué frecuencia tiene dificultades para esperar su turno en situaciones donde se requiere hacer fila o esperar?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 18, "num": 18, "texto": "¿Con qué frecuencia interrumpe a los demás cuando están ocupados o se entromete en conversaciones y actividades ajenas?", "txt": "¿Con qué frecuencia interrumpe a los demás cuando están ocupados o se entromete en conversaciones y actividades ajenas?", "subescala": "Impulsividad", "tipo": "opcion"}
    ]

    asrs_nombre = "ASRS v1.1 (Informantes / Familiares) — Escala de TDAH del Adulto para Observadores"
    asrs_siglas = "ASRS-Inf"
    asrs_cat = "Neurodesarrollo y Neuropsicología"
    asrs_desc = (
        "Versión para familiares, pareja o convivientes del ASRS v1.1 (OMS). Evalúa 18 síntomas DSM-5 observables "
        "en los últimos 6 meses en el adulto (Cribado Parte A: corte >= 4, y dimensiones de Desatención e Hiperactividad/Impulsividad)."
    )
    asrs_inst = (
        "Estimado(a) familiar o conviviente: Por favor, responda indicando con qué frecuencia ha observado en la persona evaluada "
        "las siguientes conductas durante los últimos 6 meses. Responda con base en su convivencia cotidiana."
    )
    asrs_reglas = {
        "tipo_escala": "Likert 0-4",
        "screener_items": [1, 2, 3, 4, 5, 6],
        "desatencion_items": [1, 2, 3, 4, 7, 8, 9, 10, 11],
        "hiperactividad_impulsividad_items": [5, 6, 12, 13, 14, 15, 16, 17, 18],
        "corte_screener": 4,
        "puntuacion_maxima": 72
    }

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'ASRS-INF'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ('ASRS-INF', asrs_nombre, asrs_siglas, asrs_cat, asrs_desc, asrs_inst, json.dumps(asrs_opciones, ensure_ascii=False), json.dumps(asrs_items, ensure_ascii=False), json.dumps(asrs_reglas, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
            WHERE code = 'ASRS-INF'
        """, (asrs_nombre, asrs_siglas, asrs_cat, asrs_desc, asrs_inst, json.dumps(asrs_opciones, ensure_ascii=False), json.dumps(asrs_items, ensure_ascii=False), json.dumps(asrs_reglas, ensure_ascii=False)))
    db.commit()


def ensure_baars_inf_definition(db):
    """
    Registra y homologa en `tests_definiciones` la Escala Barkley de Evaluación de TDAH para Informantes (BAARS-IV).
    18 ítems evaluados en escala Likert 1-4 por observadores (corte de síntoma >= 3; umbral clínico >= 5 síntomas en adultos).
    """
    import json
    cursor = db.cursor()

    baars_opciones = [
        {"val": 1, "text": "Nunca o casi nunca", "txt": "Nunca o casi nunca", "valor": 1},
        {"val": 2, "text": "A veces", "txt": "A veces", "valor": 2},
        {"val": 3, "text": "A menudo", "txt": "A menudo", "valor": 3},
        {"val": 4, "text": "Muy a menudo", "txt": "Muy a menudo", "valor": 4}
    ]

    baars_items = [
        {"id": 1, "num": 1, "texto": "No presta atención suficiente a los detalles o comete errores por descuido en el trabajo u otras actividades.", "txt": "No presta atención suficiente a los detalles o comete errores por descuido en el trabajo u otras actividades.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 2, "num": 2, "texto": "Tiene dificultades para mantener la atención en tareas laborales o actividades lúdicas.", "txt": "Tiene dificultades para mantener la atención en tareas laborales o actividades lúdicas.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 3, "num": 3, "texto": "Parece no escuchar cuando se le habla directamente.", "txt": "Parece no escuchar cuando se le habla directamente.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 4, "num": 4, "texto": "No sigue las instrucciones y no termina las tareas en el hogar o trabajo (no por rebeldía ni incomprensión).", "txt": "No sigue las instrucciones y no termina las tareas en el hogar o trabajo (no por rebeldía ni incomprensión).", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 5, "num": 5, "texto": "Tiene dificultades para organizar tareas, proyectos y actividades cotidianas.", "txt": "Tiene dificultades para organizar tareas, proyectos y actividades cotidianas.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 6, "num": 6, "texto": "Evita, le disgusta o se resiste a comprometerse en tareas que requieren esfuerzo mental sostenido.", "txt": "Evita, le disgusta o se resiste a comprometerse en tareas que requieren esfuerzo mental sostenido.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 7, "num": 7, "texto": "Extravía o pierde objetos necesarios para tareas o actividades (celular, llaves, anteojos, billetera, documentos).", "txt": "Extravía o pierde objetos necesarios para tareas o actividades (celular, llaves, anteojos, billetera, documentos).", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 8, "num": 8, "texto": "Se distrae fácilmente con estímulos externos irrelevantes o pensamientos ajenos.", "txt": "Se distrae fácilmente con estímulos externos irrelevantes o pensamientos ajenos.", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 9, "num": 9, "texto": "Es olvidadizo/a en las actividades y compromisos cotidianos (pagar cuentas, acudir a citas, recados).", "txt": "Es olvidadizo/a en las actividades y compromisos cotidianos (pagar cuentas, acudir a citas, recados).", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 10, "num": 10, "texto": "Mueve excesivamente las manos o los pies, o se remueve nervioso/a en su asiento.", "txt": "Mueve excesivamente las manos o los pies, o se remueve nervioso/a en su asiento.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 11, "num": 11, "texto": "Se levanta en situaciones en las que se espera que permanezca sentado/a.", "txt": "Se levanta en situaciones en las que se espera que permanezca sentado/a.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 12, "num": 12, "texto": "Se siente inquieto/a por dentro o con una necesidad interna constante de estar en movimiento.", "txt": "Se siente inquieto/a por dentro o con una necesidad interna constante de estar en movimiento.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 13, "num": 13, "texto": "Tiene dificultades para entretenerse o realizar actividades de ocio tranquilamente.", "txt": "Tiene dificultades para entretenerse o realizar actividades de ocio tranquilamente.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 14, "num": 14, "texto": "Está permanentemente 'en marcha' o actúa como si estuviese impulsado/a por un motor.", "txt": "Está permanentemente 'en marcha' o actúa como si estuviese impulsado/a por un motor.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 15, "num": 15, "texto": "Habla de forma excesiva en diversas situaciones.", "txt": "Habla de forma excesiva en diversas situaciones.", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 16, "num": 16, "texto": "Responde impulsivamente antes de que hayan terminado de formularle una pregunta.", "txt": "Responde impulsivamente antes de que hayan terminado de formularle una pregunta.", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 17, "num": 17, "texto": "Tiene dificultades para esperar su turno en filas, conversaciones o actividades.", "txt": "Tiene dificultades para esperar su turno en filas, conversaciones o actividades.", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 18, "num": 18, "texto": "Interrumpe a otros o se entromete en sus actividades o conversaciones ajenas.", "txt": "Interrumpe a otros o se entromete en sus actividades o conversaciones ajenas.", "subescala": "Impulsividad", "tipo": "opcion"}
    ]

    baars_nombre = "BAARS-IV (Informantes) — Escala Barkley de Evaluación de TDAH para Observadores"
    baars_siglas = "BAARS-IV-Inf"
    baars_cat = "Neurodesarrollo y Neuropsicología"
    baars_desc = (
        "Escala clínica oficial del Dr. Russell Barkley para observadores/informantes (pareja, padres o amigos cercanos). "
        "Evalúa los 18 síntomas DSM-5 de Desatención e Hiperactividad/Impulsividad con criterio de síntoma presente (corte >= 5 síntomas en adultos)."
    )
    baars_inst = (
        "Por favor, evalúe el comportamiento de la persona en los últimos 6 meses. Elija la opción que mejor describa la frecuencia "
        "e intensidad con que observa cada conducta en su vida cotidiana (1=Nunca o casi nunca, 2=A veces, 3=A menudo, 4=Muy a menudo)."
    )
    baars_reglas = {
        "tipo_escala": "Likert 1-4",
        "umbral_sintoma": 3,
        "desatencion_items": [1, 2, 3, 4, 5, 6, 7, 8, 9],
        "hiperactividad_impulsividad_items": [10, 11, 12, 13, 14, 15, 16, 17, 18],
        "corte_sintomas_adultos": 5,
        "puntuacion_maxima": 72
    }

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'BAARS-IV-INF'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ('BAARS-IV-INF', baars_nombre, baars_siglas, baars_cat, baars_desc, baars_inst, json.dumps(baars_opciones, ensure_ascii=False), json.dumps(baars_items, ensure_ascii=False), json.dumps(baars_reglas, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
            WHERE code = 'BAARS-IV-INF'
        """, (baars_nombre, baars_siglas, baars_cat, baars_desc, baars_inst, json.dumps(baars_opciones, ensure_ascii=False), json.dumps(baars_items, ensure_ascii=False), json.dumps(baars_reglas, ensure_ascii=False)))
    db.commit()


def ensure_wurs_definition(db):
    """
    Registra y homologa en `tests_definiciones` la Escala Wender Utah de Evaluación Retrospectiva para Padres (WURS - 25 ítems).
    Evalúa sintomatología infantil de TDAH entre los 6 y 10 años (Ward, Wender & Reimherr). Corte clínico oficial >= 46 pts.
    """
    import json
    cursor = db.cursor()

    wurs_opciones = [
        {"val": 0, "text": "Nada o casi nada", "txt": "Nada o casi nada", "valor": 0},
        {"val": 1, "text": "Ligeramente / Poco", "txt": "Ligeramente / Poco", "valor": 1},
        {"val": 2, "text": "Moderadamente", "txt": "Moderadamente", "valor": 2},
        {"val": 3, "text": "Bastante", "txt": "Bastante", "valor": 3},
        {"val": 4, "text": "Mucho / Muy intensamente", "txt": "Mucho / Muy intensamente", "valor": 4}
    ]

    wurs_items = [
        {"id": 1, "num": 1, "texto": "Como niño(a), ¿se mostraba activo/a, en movimiento constante, inquieto/a motrizmente?", "txt": "Como niño(a), ¿se mostraba activo/a, en movimiento constante, inquieto/a motrizmente?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 2, "num": 2, "texto": "¿Tenía dificultades de atención o concentración; se distraía con facilidad?", "txt": "¿Tenía dificultades de atención o concentración; se distraía con facilidad?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 3, "num": 3, "texto": "¿Se mostraba ansioso/a, preocupado/a o temeroso/a?", "txt": "¿Se mostraba ansioso/a, preocupado/a o temeroso/a?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 4, "num": 4, "texto": "¿Presentaba dificultades o problemas de conducta en el colegio?", "txt": "¿Presentaba dificultades o problemas de conducta en el colegio?", "subescala": "Conducta y Social", "tipo": "opcion"},
        {"id": 5, "num": 5, "texto": "¿Era tímido/a o retraído/a en situaciones sociales?", "txt": "¿Era tímido/a o retraído/a en situaciones sociales?", "subescala": "Conducta y Social", "tipo": "opcion"},
        {"id": 6, "num": 6, "texto": "¿Se mostraba soñador/a, ensimismado/a o 'en las nubes' cuando debía atender?", "txt": "¿Se mostraba soñador/a, ensimismado/a o 'en las nubes' cuando debía atender?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 7, "num": 7, "texto": "¿Era impulsivo/a, actuaba antes de pensar en las consecuencias?", "txt": "¿Era impulsivo/a, actuaba antes de pensar en las consecuencias?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 8, "num": 8, "texto": "¿Tenía rabietas, berrinches o enfados explosivos?", "txt": "¿Tenía rabietas, berrinches o enfados explosivos?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 9, "num": 9, "texto": "¿Se desanimaba o deprimía con facilidad ante las dificultades?", "txt": "¿Se desanimaba o deprimía con facilidad ante las dificultades?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 10, "num": 10, "texto": "¿Cambiaba de estado de ánimo rápidamente (humor inestable / cambiante)?", "txt": "¿Cambiaba de estado de ánimo rápidamente (humor inestable / cambiante)?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 11, "num": 11, "texto": "¿Se enfadaba fácilmente, tenía mal genio o 'poca mecha'?", "txt": "¿Se enfadaba fácilmente, tenía mal genio o 'poca mecha'?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 12, "num": 12, "texto": "¿Tenía baja autoestima o se sentía poco valioso/a comparado con otros niños?", "txt": "¿Tenía baja autoestima o se sentía poco valioso/a comparado con otros niños?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 13, "num": 13, "texto": "¿Tenía poca tolerancia a la frustración; se rendía si algo no le salía a la primera?", "txt": "¿Tenía poca tolerancia a la frustración; se rendía si algo no le salía a la primera?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 14, "num": 14, "texto": "¿Le costaba estarse sentado/a quieto/a en clases, comidas o ceremonias?", "txt": "¿Le costaba estarse sentado/a quieto/a en clases, comidas o ceremonias?", "subescala": "Hiperactividad", "tipo": "opcion"},
        {"id": 15, "num": 15, "texto": "¿Tenía dificultades para hacer o conservar amigos debido a su conducta?", "txt": "¿Tenía dificultades para hacer o conservar amigos debido a su conducta?", "subescala": "Conducta y Social", "tipo": "opcion"},
        {"id": 16, "num": 16, "texto": "¿Tenía problemas de aprendizaje o rendimiento escolar que no reflejaban su verdadera inteligencia?", "txt": "¿Tenía problemas de aprendizaje o rendimiento escolar que no reflejaban su verdadera inteligencia?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 17, "num": 17, "texto": "¿Tenía dificultades con las matemáticas o el cálculo numérico?", "txt": "¿Tenía dificultades con las matemáticas o el cálculo numérico?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 18, "num": 18, "texto": "¿Tenía dificultades en la lectura o comprensión de textos?", "txt": "¿Tenía dificultades en la lectura o comprensión de textos?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 19, "num": 19, "texto": "¿Olvidaba con frecuencia sus tareas, libros o materiales escolares?", "txt": "¿Olvidaba con frecuencia sus tareas, libros o materiales escolares?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 20, "num": 20, "texto": "¿Se mostraba terco/a, obstinado/a o discutidor/a frente a figuras de autoridad?", "txt": "¿Se mostraba terco/a, obstinado/a o discutidor/a frente a figuras de autoridad?", "subescala": "Desregulación Emocional", "tipo": "opcion"},
        {"id": 21, "num": 21, "texto": "¿Le costaba esperar su turno en juegos, filas o actividades grupales?", "txt": "¿Le costaba esperar su turno en juegos, filas o actividades grupales?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 22, "num": 22, "texto": "¿Interrumpía constantemente conversaciones o juegos de otros?", "txt": "¿Interrumpía constantemente conversaciones o juegos de otros?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 23, "num": 23, "texto": "¿Se mostraba desorganizado/a con sus juguetes, habitación y pertenencias?", "txt": "¿Se mostraba desorganizado/a con sus juguetes, habitación y pertenencias?", "subescala": "Desatención", "tipo": "opcion"},
        {"id": 24, "num": 24, "texto": "¿Buscaba sensaciones intensas o tomaba riesgos físicos sin medir el peligro?", "txt": "¿Buscaba sensaciones intensas o tomaba riesgos físicos sin medir el peligro?", "subescala": "Impulsividad", "tipo": "opcion"},
        {"id": 25, "num": 25, "texto": "En general, ¿era considerado/a por la familia o profesores como un niño(a) difícil o muy exigente de criar?", "txt": "En general, ¿era considerado/a por la familia o profesores como un niño(a) difícil o muy exigente de criar?", "subescala": "Desregulación Emocional", "tipo": "opcion"}
    ]

    wurs_nombre = "WURS (Retrospectivo Padres) — Escala Wender Utah de TDAH Infantil (25 Ítems)"
    wurs_siglas = "WURS-Padres"
    wurs_cat = "Neurodesarrollo y Neuropsicología"
    wurs_desc = (
        "Cuestionario retrospectivo validado (Ward et al., 25 ítems) para padres o cuidadores. Evalúa sintomatología "
        "de TDAH entre los 6 y 10 años (corte clínico >= 46 puntos). Permite confirmar el criterio DSM-5 de inicio infantil."
    )
    wurs_inst = (
        "Estimados padres o cuidadores: Por favor, califique las siguientes preguntas pensando en cómo se comportaba la persona evaluada "
        "durante su infancia (específicamente entre los 6 y los 10 años, etapa de primaria)."
    )
    wurs_reglas = {
        "tipo_escala": "Likert 0-4",
        "corte_clinico": 46,
        "puntuacion_maxima": 100,
        "subescalas": {
            "Desatención": [2, 6, 16, 17, 18, 19, 23],
            "Hiperactividad e Impulsividad": [1, 7, 14, 21, 22, 24],
            "Desregulación Emocional": [3, 8, 9, 10, 11, 12, 13, 20, 25],
            "Conducta y Social": [4, 5, 15]
        }
    }

    cursor.execute("SELECT code FROM tests_definiciones WHERE code = 'WURS-PADRES'")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ('WURS-PADRES', wurs_nombre, wurs_siglas, wurs_cat, wurs_desc, wurs_inst, json.dumps(wurs_opciones, ensure_ascii=False), json.dumps(wurs_items, ensure_ascii=False), json.dumps(wurs_reglas, ensure_ascii=False)))
    else:
        cursor.execute("""
            UPDATE tests_definiciones
            SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
            WHERE code = 'WURS-PADRES'
        """, (wurs_nombre, wurs_siglas, wurs_cat, wurs_desc, wurs_inst, json.dumps(wurs_opciones, ensure_ascii=False), json.dumps(wurs_items, ensure_ascii=False), json.dumps(wurs_reglas, ensure_ascii=False)))
    db.commit()


def ensure_tdc_tca_tests_definitions(db):
    """
    Registra y homologa en `tests_definiciones` los 7 instrumentos validados en población latinoamericana
    para Trastorno Dismórfico Corporal (TDC), Dismorfia Muscular y Trastornos de la Conducta Alimentaria (TCA):
      1. BDDQ (Body Dysmorphic Disorder Questionnaire - Phillips)
      2. DCQ (Dysmorphic Concern Questionnaire - Oosthuizen)
      3. MDDI (Muscle Dysmorphic Disorder Inventory - Hildebrandt / Compte)
      4. SCOFF (Cribado Breve de TCA - Morgan)
      5. EAT-26 (Eating Attitudes Test-26 - Garner)
      6. BSQ (Body Shape Questionnaire - 34 ítems - Cooper)
      7. EDE-Q (Eating Disorder Examination Questionnaire 6.0 - Fairburn)
    """
    import json
    cursor = db.cursor()

    def upsert_test(code, nombre, siglas, categoria, desc, inst, opciones, items, reglas):
        cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (code,))
        if not cursor.fetchone():
            cursor.execute("""
                INSERT INTO tests_definiciones (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (code, nombre, siglas, categoria, desc, inst, json.dumps(opciones, ensure_ascii=False), json.dumps(items, ensure_ascii=False), json.dumps(reglas, ensure_ascii=False)))
        else:
            cursor.execute("""
                UPDATE tests_definiciones
                SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?, escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
                WHERE code = ?
            """, (nombre, siglas, categoria, desc, inst, json.dumps(opciones, ensure_ascii=False), json.dumps(items, ensure_ascii=False), json.dumps(reglas, ensure_ascii=False), code))

    # 1. BDDQ
    op_si_no = [
        {"val": 0, "text": "No", "txt": "No", "valor": 0},
        {"val": 1, "text": "Sí", "txt": "Sí", "valor": 1}
    ]
    items_bddq = [
        {"id": 1, "num": 1, "texto": "¿Está usted muy preocupado/a por la apariencia de alguna(s) parte(s) de su cuerpo que considera especialmente poco atractiva(s) o defectuosa(s)?", "txt": "¿Está usted muy preocupado/a por la apariencia de alguna(s) parte(s) de su cuerpo que considera especialmente poco atractiva(s) o defectuosa(s)?", "subescala": "Preocupación", "tipo": "opcion", "opciones": op_si_no},
        {"id": 2, "num": 2, "texto": "¿Piensa mucho en este(os) defecto(s) y desearía poder pensar menos en ello?", "txt": "¿Piensa mucho en este(os) defecto(s) y desearía poder pensar menos en ello?", "subescala": "Preocupación", "tipo": "opcion", "opciones": op_si_no},
        {"id": 3, "num": 3, "texto": "¿Su preocupación principal respecto a su apariencia es ÚNICAMENTE no estar lo suficientemente delgado/a o sentir que está demasiado gordo/a?", "txt": "¿Su preocupación principal respecto a su apariencia es ÚNICAMENTE no estar lo suficientemente delgado/a o sentir que está demasiado gordo/a?", "subescala": "Diferencial TCA", "tipo": "opcion", "opciones": op_si_no},
        {"id": 4, "num": 4, "texto": "¿Esta preocupación por su apariencia le ha causado frecuentemente mucha angustia, malestar o sufrimiento emocional?", "txt": "¿Esta preocupación por su apariencia le ha causado frecuentemente mucha angustia, malestar o sufrimiento emocional?", "subescala": "Interferencia", "tipo": "opcion", "opciones": op_si_no},
        {"id": 5, "num": 5, "texto": "¿Esta preocupación ha interferido significativamente con su vida social, citas, salidas o relaciones con otras personas?", "txt": "¿Esta preocupación ha interferido significativamente con su vida social, citas, salidas o relaciones con otras personas?", "subescala": "Interferencia", "tipo": "opcion", "opciones": op_si_no},
        {"id": 6, "num": 6, "texto": "¿Esta preocupación ha interferido significativamente con su trabajo, estudios o capacidad para cumplir con sus actividades diarias?", "txt": "¿Esta preocupación ha interferido significativamente con su trabajo, estudios o capacidad para cumplir con sus actividades diarias?", "subescala": "Interferencia", "tipo": "opcion", "opciones": op_si_no},
        {"id": 7, "num": 7, "texto": "En promedio, ¿cuánto tiempo al día dedica a pensar en su(s) defecto(s) percibido(s) o a realizar conductas como mirarse al espejo, camuflarse, compararse o buscar aprobación?", "txt": "En promedio, ¿cuánto tiempo al día dedica a pensar en su(s) defecto(s) percibido(s) o a realizar conductas como mirarse al espejo, camuflarse, compararse o buscar aprobación?", "subescala": "Tiempo Diario", "tipo": "opcion", "opciones": [
            {"val": 0, "text": "Menos de 1 hora al día", "txt": "Menos de 1 hora al día", "valor": 0},
            {"val": 1, "text": "Entre 1 y 3 horas al día", "txt": "Entre 1 y 3 horas al día", "valor": 1},
            {"val": 2, "text": "Más de 3 horas al día", "txt": "Más de 3 horas al día", "valor": 2}
        ]}
    ]
    upsert_test(
        'BDDQ',
        'BDDQ — Cuestionario de Cribado de Trastorno Dismórfico Corporal (Phillips)',
        'BDDQ',
        'Imagen Corporal y Conducta Alimentaria',
        'Cuestionario breve de cribado (Katharine A. Phillips; validado en Colombia y México) para detectar señales de alerta de Trastorno Dismórfico Corporal (TDC) y diferenciarlo de preocupación exclusiva por peso/TCA.',
        'Por favor, responda con sinceridad a las siguientes 7 preguntas sobre cómo percibe su apariencia física y cuánto impacta en su vida diaria.',
        op_si_no, items_bddq,
        {"tipo": "cribado_phillips", "criterio_positivo": "Q1=1, Q2=1, (Q4|Q5|Q6)=1, Q7>=1, Q3=0"}
    )

    # 2. DCQ
    op_dcq = [
        {"val": 0, "text": "0 - Nada / En absoluto", "txt": "Nada / En absoluto", "valor": 0},
        {"val": 1, "text": "1 - Igual que la mayoría de la gente", "txt": "Igual que la mayoría", "valor": 1},
        {"val": 2, "text": "2 - Más que la mayoría de la gente", "txt": "Más que la mayoría", "valor": 2},
        {"val": 3, "text": "3 - Mucho más que la mayoría de la gente", "txt": "Mucho más que la mayoría", "valor": 3}
    ]
    dcq_texts = [
        "¿Alguna vez ha estado muy preocupado/a por algún aspecto de su apariencia física?",
        "¿Se ha considerado alguna vez malformado/a o desfigurado/a en alguna parte de su cuerpo?",
        "¿Ha considerado alguna vez que su cuerpo funciona mal de alguna forma (por ejemplo, mal olor corporal, sudoración excesiva, etc.)?",
        "¿Ha consultado o sentido deseos de consultar a cirujanos estéticos, dermatólogos u otros médicos por estos defectos percibidos?",
        "¿Le han dicho otras personas que usted es normal, pero a pesar de eso no logra creerles?",
        "¿Ha dedicado mucho tiempo a preocuparse por un defecto en su apariencia o funcionamiento corporal?",
        "¿Ha dedicado mucho tiempo a intentar cubrir, disimular u ocultar algún defecto percibido en su apariencia?"
    ]
    items_dcq = [{"id": i+1, "num": i+1, "texto": t, "txt": t, "subescala": "Preocupación Dismórfica", "tipo": "opcion"} for i, t in enumerate(dcq_texts)]
    upsert_test(
        'DCQ',
        'DCQ — Cuestionario de Preocupación Dismórfica (Oosthuizen et al.)',
        'DCQ',
        'Imagen Corporal y Conducta Alimentaria',
        'Escala breve de 7 ítems (Oosthuizen et al., 1998; validada en población hispana/LatAm, α = 0.80-0.88) que mide la severidad de preocupaciones dismórficas en un continuo (0-21 pts, corte sensible >= 9, estricto >= 14).',
        'Indique en qué medida ha experimentado cada una de las siguientes situaciones en comparación con la mayoría de las personas.',
        op_dcq, items_dcq,
        {"escala": "0-3", "max": 21, "corte_sensible": 9, "corte_estricto": 14}
    )

    # 3. MDDI
    op_mddi = [
        {"val": 1, "text": "1 - Nunca", "txt": "Nunca", "valor": 1},
        {"val": 2, "text": "2 - Raramente", "txt": "Raramente", "valor": 2},
        {"val": 3, "text": "3 - A veces", "txt": "A veces", "valor": 3},
        {"val": 4, "text": "4 - A menudo", "txt": "A menudo", "valor": 4},
        {"val": 5, "text": "5 - Siempre", "txt": "Siempre", "valor": 5}
    ]
    mddi_texts = [
        ("Creo que mi cuerpo es demasiado pequeño.", "Deseo de Tamaño"),
        ("Uso ropa holgada para que la gente no pueda ver mi cuerpo.", "Intolerancia a la Apariencia"),
        ("Odio mi cuerpo.", "Intolerancia a la Apariencia"),
        ("Desearía poder volverme más musculoso/a.", "Deseo de Tamaño"),
        ("Creo que mi pecho es demasiado pequeño.", "Deseo de Tamaño"),
        ("Creo que mis piernas son demasiado delgadas.", "Deseo de Tamaño"),
        ("Siento que tengo demasiada grasa corporal.", "Intolerancia a la Apariencia"),
        ("Desearía que mis brazos fueran más grandes.", "Deseo de Tamaño"),
        ("Me siento muy avergonzado/a cuando dejo que la gente vea mi cuerpo.", "Intolerancia a la Apariencia"),
        ("Siento ansiedad cuando pierdo uno o más días de entrenamiento.", "Deterioro Funcional"),
        ("Rechazo actividades sociales con amigos o familia debido a mi horario de entrenamiento.", "Deterioro Funcional"),
        ("Me siento deprimido/a cuando pierdo uno o más días de entrenamiento.", "Deterioro Funcional"),
        ("Pierdo oportunidades de conocer gente nueva debido a mi horario de entrenamiento.", "Deterioro Funcional")
    ]
    items_mddi = [{"id": i+1, "num": i+1, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion"} for i, (t, sub) in enumerate(mddi_texts)]
    upsert_test(
        'MDDI',
        'MDDI — Inventario de Dismorfia Muscular / Vigorexia (Hildebrandt / Compte)',
        'MDDI',
        'Imagen Corporal y Conducta Alimentaria',
        'Inventario validado en Latinoamérica (Compte et al., Argentina; ω > 0.80) de 13 ítems que evalúa Deseo de Tamaño, Intolerancia a la Apariencia y Deterioro Funcional (corte clínico >= 39 puntos).',
        'Indique con qué frecuencia experimenta cada uno de los siguientes pensamientos o conductas relacionados con su cuerpo y entrenamiento.',
        op_mddi, items_mddi,
        {"escala": "1-5", "min": 13, "max": 65, "corte_clinico": 39}
    )

    # 4. SCOFF
    scoff_texts = [
        "¿Se provoca el vómito porque se siente demasiado lleno/a?",
        "¿Le preocupa haber perdido el control sobre la cantidad de comida que ingiere?",
        "¿Ha perdido recientemente más de 6 kilogramos en un período de 3 meses?",
        "¿Cree que está gordo/a aunque los demás digan que está demasiado delgado/a?",
        "¿Diría que la comida domina su vida?"
    ]
    items_scoff = [{"id": i+1, "num": i+1, "texto": t, "txt": t, "subescala": "Cribado TCA", "tipo": "opcion"} for i, t in enumerate(scoff_texts)]
    upsert_test(
        'SCOFF',
        'SCOFF — Cuestionario Breve de Cribado de Trastornos de la Conducta Alimentaria',
        'SCOFF',
        'Imagen Corporal y Conducta Alimentaria',
        'Herramienta ultrarrápida de 5 preguntas Sí/No (Morgan et al., 1999; validada en Colombia, Chile, Perú y México) para detectar señales de alerta de TCA (punto de corte >= 2 respuestas afirmativas).',
        'Responda Sí o No a las siguientes 5 preguntas breves sobre su relación actual con la alimentación y su cuerpo.',
        op_si_no, items_scoff,
        {"escala": "0-1", "max": 5, "corte_clinico": 2}
    )

    # 5. EAT-26
    op_eat26 = [
        {"val": 0, "text": "Nunca", "txt": "Nunca", "valor": 0},
        {"val": 1, "text": "Raramente", "txt": "Raramente", "valor": 1},
        {"val": 2, "text": "A veces", "txt": "A veces", "valor": 2},
        {"val": 3, "text": "A menudo", "txt": "A menudo", "valor": 3},
        {"val": 4, "text": "Muy a menudo", "txt": "Muy a menudo", "valor": 4},
        {"val": 5, "text": "Siempre", "txt": "Siempre", "valor": 5}
    ]
    eat26_texts = [
        ("Me aterroriza la idea de tener sobrepeso.", "Dieta"),
        ("Evito comer cuando tengo hambre.", "Control Oral"),
        ("Me preocupo mucho por la comida.", "Bulimia"),
        ("He tenido atracones de comida en los que sentí que no podía parar.", "Bulimia"),
        ("Corto mis alimentos en trozos muy pequeños.", "Control Oral"),
        ("Conozco las calorías que tienen los alimentos que como.", "Dieta"),
        ("Evito especialmente los alimentos con alto contenido de carbohidratos (pan, arroz, papas, etc.).", "Dieta"),
        ("Siento que los demás preferirían que yo comiera más.", "Control Oral"),
        ("Vomito después de haber comido.", "Bulimia"),
        ("Me siento muy culpable después de comer.", "Dieta"),
        ("Me preocupa el deseo de estar más delgado/a.", "Dieta"),
        ("Pienso en quemar calorías cuando hago ejercicio.", "Dieta"),
        ("Los demás piensan que estoy demasiado delgado/a.", "Control Oral"),
        ("Me preocupa la idea de tener grasa en mi cuerpo.", "Dieta"),
        ("Tardo más tiempo que los demás en terminar de comer.", "Control Oral"),
        ("Evito los alimentos que contienen azúcar.", "Dieta"),
        ("Como alimentos dietéticos o bajos en calorías.", "Dieta"),
        ("Siento que la comida controla mi vida.", "Bulimia"),
        ("Demuestro autocontrol en relación con la comida.", "Control Oral"),
        ("Siento que los demás me presionan para que coma.", "Control Oral"),
        ("Dedico demasiado tiempo y pensamientos a la comida.", "Bulimia"),
        ("Me siento incómodo/a después de comer dulces.", "Dieta"),
        ("Me comprometo a hacer dietas.", "Dieta"),
        ("Me gusta sentir el estómago vacío.", "Dieta"),
        ("Tengo el impulso de vomitar después de las comidas.", "Bulimia"),
        ("Disfruto probando comidas nuevas y sabrosas.", "Bulimia (Inverso)")
    ]
    items_eat26 = [{"id": i+1, "num": i+1, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion"} for i, (t, sub) in enumerate(eat26_texts)]
    upsert_test(
        'EAT-26',
        'EAT-26 — Test de Actitudes Alimentarias (Garner et al.)',
        'EAT-26',
        'Imagen Corporal y Conducta Alimentaria',
        'Cuestionario estándar de tamizaje de TCA (Garner et al., 1982; ampliamente validado en Colombia, México, Argentina, Chile y Perú). 26 ítems en 3 factores: Dieta, Bulimia/Preocupación por la Comida y Control Oral (corte clínico >= 20 pts).',
        'Lea cuidadosamente cada afirmación y marque la opción que mejor describa la frecuencia con que le ocurre.',
        op_eat26, items_eat26,
        {"baremacion": "garner_000123", "item_inverso": 26, "max": 78, "corte_clinico": 20}
    )

    # 6. BSQ (34 ítems)
    op_bsq = [
        {"val": 1, "text": "1 - Nunca", "txt": "Nunca", "valor": 1},
        {"val": 2, "text": "2 - Es raro / Raramente", "txt": "Raramente", "valor": 2},
        {"val": 3, "text": "3 - A veces", "txt": "A veces", "valor": 3},
        {"val": 4, "text": "4 - A menudo", "txt": "A menudo", "valor": 4},
        {"val": 5, "text": "5 - Muy a menudo", "txt": "Muy a menudo", "valor": 5},
        {"val": 6, "text": "6 - Siempre", "txt": "Siempre", "valor": 6}
    ]
    bsq_texts = [
        "Cuando se aburre, ¿se preocupa por su figura?",
        "¿Ha estado tan preocupado/a por su figura que ha pensado que debería ponerse a dieta?",
        "¿Ha pensado que sus muslos, caderas o glúteos son demasiado grandes en proporción al resto de su cuerpo?",
        "¿Ha tenido miedo de engordar o ponerse más gordo/a?",
        "¿Le ha preocupado que su piel o carne no sea lo suficientemente firme?",
        "Sentirse lleno/a (por ejemplo, después de una gran comida), ¿le ha hecho sentirse gordo/a?",
        "¿Se ha sentido tan mal con su figura que ha llegado a llorar?",
        "¿Ha evitado correr o hacer ejercicio por miedo a que su piel/carne se mueva o tiemble?",
        "Estar con personas delgadas, ¿le ha hecho tomar conciencia o preocuparse por su figura?",
        "¿Le ha preocupado que sus muslos se ensanchen cuando se sienta?",
        "El solo hecho de comer una pequeña cantidad de alimento, ¿le ha hecho sentirse gordo/a?",
        "Al fijarse en la figura de otras personas, ¿la ha comparado con la suya desfavorablemente?",
        "Pensar en su figura, ¿ha interferido en su capacidad para concentrarse (al ver TV, leer o conversar)?",
        "Estar desnudo/a (por ejemplo, al bañarse), ¿le ha hecho sentirse gordo/a?",
        "¿Ha evitado llevar ropa que marque especialmente su figura?",
        "¿Se ha imaginado cortando partes carnosas o con grasa de su cuerpo?",
        "Comer dulces, pasteles u otros alimentos altos en calorías, ¿le ha hecho sentirse gordo/a?",
        "¿Ha dejado de ir a eventos sociales (como fiestas) porque se sentía mal con su figura?",
        "¿Se ha sentido excesivamente grande o redondeado/a?",
        "¿Se ha sentido avergonzado/a de su propio cuerpo?",
        "La preocupación por su figura, ¿le ha llevado a ponerse a dieta?",
        "¿Se ha sentido más contento/a con su figura cuando tiene el estómago vacío (por ejemplo, en la mañana)?",
        "¿Ha pensado que la figura que tiene se debe a su falta de autocontrol?",
        "¿Le ha preocupado que otras personas vean rollitos o grasa alrededor de su cintura o abdomen?",
        "¿Ha sentido que no es justo que otras personas sean más delgadas que usted?",
        "¿Ha vomitado para sentirse más delgado/a?",
        "Cuando está en compañía de otros, ¿le ha preocupado ocupar demasiado espacio (en un sofá o transporte)?",
        "¿Le ha preocupado que su piel tenga aspecto de «piel de naranja» o celulitis?",
        "Verse reflejado/a en un espejo o escaparate, ¿le ha hecho sentirse mal con su figura?",
        "¿Se ha pellizcado zonas de su cuerpo para comprobar cuánta grasa tiene?",
        "¿Ha evitado situaciones donde la gente pudiera ver su cuerpo (piscinas, playas, vestidores)?",
        "¿Ha tomado laxantes para sentirse más delgado/a?",
        "¿Se ha sentido especialmente consciente de su figura al estar en compañía de otras personas?",
        "La preocupación por su figura, ¿le ha hecho pensar que debería hacer ejercicio?"
    ]
    items_bsq = [{"id": i+1, "num": i+1, "texto": t, "txt": t, "subescala": "Imagen Corporal", "tipo": "opcion"} for i, t in enumerate(bsq_texts)]
    upsert_test(
        'BSQ',
        'BSQ — Cuestionario de Figura Corporal (Body Shape Questionnaire - 34 ítems)',
        'BSQ',
        'Imagen Corporal y Conducta Alimentaria',
        'Escala de 34 ítems (Cooper et al., 1987; validada en México, Colombia y Argentina, α > 0.90) que mide insatisfacción corporal, miedo a engordar y evitación en las últimas 4 semanas (<81 normal, 81-110 leve, 111-140 moderada, >140 extrema).',
        'Indique con qué frecuencia se ha sentido de la siguiente manera respecto a su aspecto físico durante las ÚLTIMAS 4 SEMANAS.',
        op_bsq, items_bsq,
        {"escala": "1-6", "min": 34, "max": 204, "cortes": {"normal": "<81", "leve": "81-110", "moderada": "111-140", "extrema": ">140"}}
    )

    # 7. EDE-Q 6.0 (28 ítems - últimos 28 días)
    op_edeq_dias = [
        {"val": 0, "text": "0 - Ningún día", "txt": "Ningún día", "valor": 0},
        {"val": 1, "text": "1 - 1 a 5 días", "txt": "1-5 días", "valor": 1},
        {"val": 2, "text": "2 - 6 a 12 días", "txt": "6-12 días", "valor": 2},
        {"val": 3, "text": "3 - 13 a 15 días", "txt": "13-15 días", "valor": 3},
        {"val": 4, "text": "4 - 16 a 22 días", "txt": "16-22 días", "valor": 4},
        {"val": 5, "text": "5 - 23 a 27 días", "txt": "23-27 días", "valor": 5},
        {"val": 6, "text": "6 - Todos los días", "txt": "Todos los días", "valor": 6}
    ]
    op_edeq_freq = [
        {"val": 0, "text": "0 veces (Ninguna)", "txt": "0 veces", "valor": 0},
        {"val": 2, "text": "1 a 3 veces", "txt": "1-3 veces", "valor": 2},
        {"val": 5, "text": "4 a 7 veces", "txt": "4-7 veces", "valor": 5},
        {"val": 11, "text": "8 a 14 veces", "txt": "8-14 veces", "valor": 11},
        {"val": 18, "text": "15 o más veces", "txt": "15+ veces", "valor": 18}
    ]
    op_edeq_intensidad = [
        {"val": 0, "text": "0 - Nada en absoluto", "txt": "Nada en absoluto", "valor": 0},
        {"val": 1, "text": "1 - Muy poco", "txt": "Muy poco", "valor": 1},
        {"val": 2, "text": "2 - Ligeramente", "txt": "Ligeramente", "valor": 2},
        {"val": 3, "text": "3 - Moderadamente", "txt": "Moderadamente", "valor": 3},
        {"val": 4, "text": "4 - Bastante", "txt": "Bastante", "valor": 4},
        {"val": 5, "text": "5 - Mucho", "txt": "Mucho", "valor": 5},
        {"val": 6, "text": "6 - Muchísimo / Extremadamente", "txt": "Extremadamente", "valor": 6}
    ]
    op_edeq_secreto = [
        {"val": 0, "text": "0 - Ninguna vez", "txt": "Ninguna vez", "valor": 0},
        {"val": 1, "text": "1 - Pocas veces", "txt": "Pocas veces", "valor": 1},
        {"val": 2, "text": "2 - Menos de la mitad de las veces", "txt": "Menos de la mitad", "valor": 2},
        {"val": 3, "text": "3 - La mitad de las veces", "txt": "La mitad", "valor": 3},
        {"val": 4, "text": "4 - Más de la mitad de las veces", "txt": "Más de la mitad", "valor": 4},
        {"val": 5, "text": "5 - Casi todas las veces", "txt": "Casi siempre", "valor": 5},
        {"val": 6, "text": "6 - Todas las veces", "txt": "Todas las veces", "valor": 6}
    ]

    edeq_specs = [
        (1, "¿Ha intentado deliberadamente limitar la cantidad de comida que ingiere para influir en su figura o peso?", "Restricción", op_edeq_dias),
        (2, "¿Ha pasado largos períodos de tiempo (8 horas o más despierto/a) sin comer nada para influir en su figura o peso?", "Restricción", op_edeq_dias),
        (3, "¿Ha intentado excluir de su dieta alimentos que le gustan para influir en su figura o peso?", "Restricción", op_edeq_dias),
        (4, "¿Ha intentado seguir reglas estrictas respecto a su alimentación (ej. límite de calorías) para influir en su figura o peso?", "Restricción", op_edeq_dias),
        (5, "¿Ha tenido un deseo definido de tener el estómago completamente vacío con el objetivo de influir en su figura o peso?", "Restricción", op_edeq_dias),
        (6, "¿Ha tenido un deseo definido de tener un abdomen totalmente plano?", "Preocupación Figura", op_edeq_dias),
        (7, "Pensar en la comida, comer o en calorías, ¿le ha dificultado mucho concentrarse en cosas que le interesan?", "Preocupación Comida", op_edeq_dias),
        (8, "Pensar en su figura o peso, ¿le ha dificultado mucho concentrarse en cosas que le interesan?", "Preocupación Figura/Peso", op_edeq_dias),
        (9, "¿Ha tenido miedo claro de perder el control sobre su alimentación?", "Preocupación Comida", op_edeq_dias),
        (10, "¿Ha tenido miedo claro de poder aumentar de peso?", "Preocupación Figura", op_edeq_dias),
        (11, "¿Se ha sentido gordo/a?", "Preocupación Figura", op_edeq_dias),
        (12, "¿Ha tenido un fuerte deseo de perder peso?", "Preocupación Peso", op_edeq_dias),
        (13, "En los últimos 28 días, ¿cuántas veces ha comido lo que otras personas considerarían una cantidad inusualmente grande de comida?", "Conductas (28 días)", op_edeq_freq),
        (14, "En esas ocasiones, ¿cuántas veces tuvo la sensación de haber perdido el control sobre su alimentación (atracones)?", "Conductas (28 días)", op_edeq_freq),
        (15, "En los últimos 28 días, ¿en cuántos DÍAS ocurrieron episodios de comer en exceso con sensación de pérdida de control?", "Conductas (28 días)", op_edeq_freq),
        (16, "En los últimos 28 días, ¿cuántas veces se provocó el vómito como medio para controlar su figura o peso?", "Conductas (28 días)", op_edeq_freq),
        (17, "En los últimos 28 días, ¿cuántas veces tomó laxantes como medio para controlar su figura o peso?", "Conductas (28 días)", op_edeq_freq),
        (18, "En los últimos 28 días, ¿cuántas veces hizo ejercicio de forma intensa o compulsiva para controlar su peso, figura o quemar calorías?", "Conductas (28 días)", op_edeq_freq),
        (19, "En los últimos 28 días, ¿en cuántos días ha comido a escondidas o en secreto?", "Preocupación Comida", op_edeq_dias),
        (20, "¿En qué proporción de las veces que ha comido se ha sentido culpable (sintió que hizo algo malo) por el efecto en su peso o figura?", "Preocupación Comida", op_edeq_secreto),
        (21, "En los últimos 28 días, ¿qué tan preocupado/a ha estado de que otras personas lo/la vean comer?", "Preocupación Comida", op_edeq_intensidad),
        (22, "¿En qué medida ha influido su PESO en cómo piensa o se juzga a sí mismo/a como persona?", "Preocupación Peso", op_edeq_intensidad),
        (23, "¿En qué medida ha influido su FIGURA CORPORAL en cómo piensa o se juzga a sí mismo/a como persona?", "Preocupación Figura", op_edeq_intensidad),
        (24, "¿Cuánto le molestaría si se le pidiera pesarse una vez a la semana (ni más ni menos) durante las próximas 4 semanas?", "Preocupación Peso", op_edeq_intensidad),
        (25, "¿Qué tan insatisfecho/a ha estado con su PESO?", "Preocupación Peso", op_edeq_intensidad),
        (26, "¿Qué tan insatisfecho/a ha estado con su FIGURA CORPORAL?", "Preocupación Figura", op_edeq_intensidad),
        (27, "¿Qué tan incómodo/a se ha sentido al ver su cuerpo (en el espejo, en un escaparate, al desvestirse o bañarse)?", "Preocupación Figura", op_edeq_intensidad),
        (28, "¿Qué tan incómodo/a se ha sentido de que otros vean su figura o cuerpo (en vestidores, piscinas o con ropa ajustada)?", "Preocupación Figura", op_edeq_intensidad)
    ]
    items_edeq = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion", "opciones": ops} for n, t, sub, ops in edeq_specs]
    upsert_test(
        'EDE-Q',
        'EDE-Q 6.0 — Cuestionario de Examen de Trastornos de la Conducta Alimentaria (Fairburn)',
        'EDE-Q',
        'Imagen Corporal y Conducta Alimentaria',
        'Cuestionario estándar de oro de 28 ítems (Fairburn & Beglin; validado en México UNAM, Chile y Argentina) sobre los últimos 28 días. Evalúa Restricción, Preocupación por Comida, Figura y Peso + frecuencia de atracones/purgas.',
        'Las siguientes preguntas se refieren ÚNICAMENTE a las últimas 4 semanas (últimos 28 días). Por favor, lea cada pregunta cuidadosamente y marque la respuesta que mejor refleje su experiencia.',
        op_edeq_dias, items_edeq,
        {"escala_actitudinal": "0-6", "corte_cribado": 2.8, "corte_severo": 4.0, "subescalas": ["Restricción", "Preocupación Comida", "Preocupación Figura", "Preocupación Peso"]}
    )

    db.commit()


# =========================================================================
# EVALUACIONES DE DESEO, EXCITACIÓN Y SATISFACCIÓN SEXUAL
# (SDI-2, SAI-E, GRISS-M, GRISS-H, IIS Y ENTREVISTA WSID)
# =========================================================================
def ensure_sexual_desire_and_satisfaction_tests_definitions(db):
    """
    Asegura en `tests_definiciones` los instrumentos de Sexología Clínica:
    1. SDI-2 (Inventario de Deseo Sexual — Moyano, Vallejo-Medina & Sierra, 2017)
    2. SAI-E (Inventario de Excitación Sexual Ampliado — Hoon / Aluja et al.)
    3. GRISS-M (Golombok Rust Inventory of Sexual Satisfaction — Mujer)
    4. GRISS-H (Golombok Rust Inventory of Sexual Satisfaction — Hombre)
    5. IIS (Inventario de Interacción Sexual — LoPiccolo & Steger)
    6. WSID (Women's Sexual Interest Diagnostic Interview — DeRogatis et al.)
    """
    import json
    cursor = db.cursor()

    def upsert_test(code, nombre, siglas, categoria, descripcion, instrucciones, escala, items, reglas):
        cursor.execute("SELECT code FROM tests_definiciones WHERE code = ?", (code,))
        if not cursor.fetchone():
            cursor.execute("""
                INSERT INTO tests_definiciones
                (code, nombre, siglas, categoria, descripcion, instrucciones, escala_opciones_json, items_json, reglas_correccion_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (code, nombre, siglas, categoria, descripcion, instrucciones,
                  json.dumps(escala, ensure_ascii=False), json.dumps(items, ensure_ascii=False), json.dumps(reglas, ensure_ascii=False)))
        else:
            cursor.execute("""
                UPDATE tests_definiciones
                SET nombre = ?, siglas = ?, categoria = ?, descripcion = ?, instrucciones = ?,
                    escala_opciones_json = ?, items_json = ?, reglas_correccion_json = ?
                WHERE code = ?
            """, (nombre, siglas, categoria, descripcion, instrucciones,
                  json.dumps(escala, ensure_ascii=False), json.dumps(items, ensure_ascii=False), json.dumps(reglas, ensure_ascii=False), code))

    # 1. SDI-2 (13 ítems con escalas diferenciadas 0-7 y 0-8)
    sdi_freq = [
        {"val": 0, "text": "0 - Ninguna vez"},
        {"val": 1, "text": "1 - Una vez al mes"},
        {"val": 2, "text": "2 - Una vez cada dos semanas"},
        {"val": 3, "text": "3 - Una vez a la semana"},
        {"val": 4, "text": "4 - Dos veces por semana"},
        {"val": 5, "text": "5 - Tres o cuatro veces por semana"},
        {"val": 6, "text": "6 - Una vez al día"},
        {"val": 7, "text": "7 - Más de una vez al día"}
    ]
    sdi_int = [
        {"val": 0, "text": "0 - Ningún deseo / Nada importante"},
        {"val": 1, "text": "1 - Muy bajo"},
        {"val": 2, "text": "2 - Bajo"},
        {"val": 3, "text": "3 - Algo bajo"},
        {"val": 4, "text": "4 - Moderado"},
        {"val": 5, "text": "5 - Algo alto"},
        {"val": 6, "text": "6 - Alto"},
        {"val": 7, "text": "7 - Muy alto"},
        {"val": 8, "text": "8 - Deseo muy fuerte / Extremadamente importante"}
    ]
    sdi_specs = [
        (1, "Durante el último mes, ¿con qué frecuencia le gustaría haber tenido actividad sexual con una pareja (ej. tocarse, besarse, relaciones sexuales)?", "Deseo Diádico (Pareja)", sdi_freq),
        (2, "Durante el último mes, ¿con qué frecuencia ha tenido pensamientos sexuales que involucren a su pareja?", "Deseo Diádico (Pareja)", sdi_freq),
        (3, "Cuando tiene pensamientos sexuales sobre su pareja, ¿qué tan fuerte es su deseo de tener actividad sexual con ella?", "Deseo Diádico (Pareja)", sdi_int),
        (4, "Cuando ve a una persona atractiva, ¿qué tan fuerte es su deseo sexual hacia esa persona?", "Deseo Diádico (Persona Atractiva)", sdi_int),
        (5, "Cuando pasa tiempo con una persona atractiva (por ejemplo, en el trabajo o en un evento social), ¿qué tan fuerte es su deseo sexual?", "Deseo Diádico (Persona Atractiva)", sdi_int),
        (6, "Cuando está en una situación romántica con su pareja (como una cena íntima o un paseo juntos), ¿qué tan fuerte es su deseo sexual?", "Deseo Diádico (Pareja)", sdi_int),
        (7, "¿Qué tan fuerte es su deseo de tener actividad sexual con su pareja?", "Deseo Diádico (Pareja)", sdi_int),
        (8, "En comparación con otras personas de su misma edad y sexo, ¿cómo calificaría su deseo de tener actividad sexual con una pareja?", "Deseo Diádico (Pareja)", sdi_int),
        (9, "¿Qué tan importante es para usted satisfacer su deseo sexual mediante la actividad sexual con su pareja?", "Deseo Diádico (Pareja)", sdi_int),
        (10, "Durante el último mes, ¿con qué frecuencia le habría gustado comportarse sexualmente a solas (ej. masturbación)?", "Deseo Solitario", sdi_freq),
        (11, "¿Qué tan fuerte es su deseo de tener actividad sexual a solas (autoerotismo)?", "Deseo Solitario", sdi_int),
        (12, "En comparación con otras personas de su misma edad y sexo, ¿cómo calificaría su deseo de tener actividad sexual a solas?", "Deseo Solitario", sdi_int),
        (13, "¿Qué tan importante es para usted satisfacer su deseo sexual a solas?", "Deseo Solitario", sdi_int)
    ]
    items_sdi = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion", "opciones": ops} for n, t, sub, ops in sdi_specs]
    upsert_test(
        'SDI-2',
        'SDI-2 — Inventario de Deseo Sexual (Spector / Moyano & Sierra)',
        'SDI-2',
        'Sexología y Salud Sexual',
        'Cuestionario validado en español de 13 ítems que evalúa la frecuencia e intensidad del deseo sexual en 3 dimensiones: Deseo Diádico hacia la Pareja, Deseo Diádico hacia Persona Atractiva y Deseo Solitario.',
        'Responda cada pregunta pensando en su experiencia durante el último mes. Seleccione el valor que mejor refleje la frecuencia o intensidad de su deseo sexual.',
        sdi_int, items_sdi,
        {"rango_total": "0-101", "subescalas": ["Deseo Diádico (Pareja)", "Deseo Diádico (Persona Atractiva)", "Deseo Solitario"]}
    )

    # 2. SAI-E (28 situaciones de Excitación Sexual [-1 a 5] + 10 ítems de Ansiedad Sexual [0 a 5])
    saie_exc_op = [
        {"val": -1, "text": "-1 - Afecta negativamente a la excitación / Me produce rechazo"},
        {"val": 0, "text": "0 - No afecta a mi excitación sexual"},
        {"val": 1, "text": "1 - Posiblemente me causa excitación sexual"},
        {"val": 2, "text": "2 - A veces me causa excitación sexual (leve)"},
        {"val": 3, "text": "3 - Generalmente me causa excitación sexual (moderada)"},
        {"val": 4, "text": "4 - Casi siempre me causa excitación sexual (alta)"},
        {"val": 5, "text": "5 - Siempre me causa excitación sexual extrema"}
    ]
    saie_anx_op = [
        {"val": 0, "text": "0 - Ninguna ansiedad / Me siento relajado(a)"},
        {"val": 1, "text": "1 - Ansiedad muy leve"},
        {"val": 2, "text": "2 - Ansiedad leve"},
        {"val": 3, "text": "3 - Ansiedad moderada"},
        {"val": 4, "text": "4 - Ansiedad alta"},
        {"val": 5, "text": "5 - Ansiedad extrema / Bloqueo"}
    ]
    saie_exc_texts = [
        ("Cuando una persona amada estimula mis genitales con la boca y la lengua", "Estimulación Genital y Oral"),
        ("Cuando veo o leo una historia, escena o película con contenido erótico", "Estímulos Visuales y Fantasía"),
        ("Cuando mi pareja me besa apasionadamente en la boca", "Juegos Previos y Caricias"),
        ("Cuando mi pareja acaricia directamente mis genitales con sus manos", "Estimulación Genital y Oral"),
        ("Cuando bailo muy pegado(a) o siento el cuerpo de alguien que me atrae", "Juegos Previos y Caricias"),
        ("Durante la penetración o el coito con mi pareja", "Coito y Orgasmo"),
        ("Cuando mi pareja acaricia mi espalda, cuello, orejas o muslos", "Juegos Previos y Caricias"),
        ("Cuando estimulo con mis manos los genitales de mi pareja", "Estimulación Genital y Oral"),
        ("Cuando fantaseo con encuentros sexuales placenteros", "Estímulos Visuales y Fantasía"),
        ("Cuando me desnudo lentamente frente a mi pareja", "Juegos Previos y Caricias"),
        ("Cuando siento que mi pareja alcanza el orgasmo conmigo", "Coito y Orgasmo"),
        ("Cuando practico sexo oral a mi pareja", "Estimulación Genital y Oral"),
        ("Cuando veo desnuda a una persona que me resulta muy atractiva", "Estímulos Visuales y Fantasía"),
        ("Cuando mi pareja me abraza y me susurra palabras eróticas al oído", "Juegos Previos y Caricias"),
        ("Cuando experimento un orgasmo durante el encuentro sexual", "Coito y Orgasmo"),
        ("Cuando mi pareja besa y acaricia mi pecho o zonas erógenas sensibles", "Estimulación Genital y Oral"),
        ("Cuando veo fotografías o videos eróticos", "Estímulos Visuales y Fantasía"),
        ("Cuando pienso en una experiencia sexual placentera pasada", "Estímulos Visuales y Fantasía"),
        ("Cuando recibo un masaje corporal sensual y sin prisas", "Juegos Previos y Caricias"),
        ("Cuando nos acariciamos íntimamente bajo la ducha o en la cama", "Estimulación Genital y Oral"),
        ("Cuando cambiamos de postura durante el encuentro sexual", "Coito y Orgasmo"),
        ("Cuando escucho a mi pareja expresar lo mucho que me desea", "Estímulos Visuales y Fantasía"),
        ("Cuando me visto con ropa interior o prendas que me hacen sentir atractivo(a)", "Estímulos Visuales y Fantasía"),
        ("Cuando mi pareja se masturba o se estimula frente a mí", "Estimulación Genital y Oral"),
        ("Cuando siento cercanía emocional intensa durante el acto sexual", "Coito y Orgasmo"),
        ("Cuando mantengo conversaciones eróticas o coqueteo intenso con mi pareja", "Estímulos Visuales y Fantasía"),
        ("Cuando me estimulo a mí mismo(a) (autoerotismo) en privado", "Estimulación Genital y Oral"),
        ("Cuando el encuentro sexual culmina con satisfacción mutua", "Coito y Orgasmo")
    ]
    saie_anx_texts = [
        "¿Cuánta ansiedad o tensión siente al iniciar un encuentro sexual con su pareja?",
        "¿Cuánta ansiedad le genera pensar que no podrá excitarse o responder adecuadamente?",
        "¿Cuánta incomodidad o vergüenza siente al mostrar su cuerpo desnudo frente a su pareja?",
        "¿Cuánta ansiedad le produce hablar abiertamente sobre lo que le gusta o no en el sexo?",
        "¿Cuánta tensión experimenta ante la estimulación genital directa u oral?",
        "¿Cuánto temor o preocupación siente por no alcanzar el orgasmo o decepcionar a su pareja?",
        "¿Cuánta ansiedad le genera sentir que su pareja espera tener relaciones sexuales?",
        "¿Con qué intensidad se distrae con pensamientos autocríticos durante el sexo?",
        "¿Cuánta incomodidad le provocan las fantasías o estímulos eróticos?",
        "¿Cuánta ansiedad anticipatoria siente cuando prevé que habrá intimidad sexual ese día?"
    ]
    items_saie = []
    for idx, (txt, sub) in enumerate(saie_exc_texts, 1):
        items_saie.append({"id": idx, "num": idx, "texto": f"[Excitación] {txt}", "txt": f"[Excitación] {txt}", "subescala": sub, "tipo": "opcion", "opciones": saie_exc_op})
    for idx, txt in enumerate(saie_anx_texts, 29):
        items_saie.append({"id": idx, "num": idx, "texto": f"[Ansiedad Sexual] {txt}", "txt": f"[Ansiedad Sexual] {txt}", "subescala": "Ansiedad Sexual", "tipo": "opcion", "opciones": saie_anx_op})

    upsert_test(
        'SAI-E',
        'SAI-E — Inventario de Excitación Sexual Ampliado (Hoon / Aluja et al.)',
        'SAI-E',
        'Sexología y Salud Sexual',
        'Evalúa la respuesta de excitación ante 28 situaciones eróticas y la ansiedad sexual asociada (10 ítems) para diferenciar baja excitabilidad de inhibición ansiosa.',
        'En los primeros 28 ítems indique el grado de excitación sexual que le produce cada situación (de -1 a 5). En los últimos 10 ítems indique el nivel de ansiedad o tensión que experimenta (de 0 a 5).',
        saie_exc_op, items_saie,
        {"rango_excitacion": "-28 a 140", "rango_ansiedad": "0 a 50"}
    )

    # 3 & 4. GRISS-M (Mujer) y GRISS-H (Hombre) — 28 ítems (0=Nunca a 4=Siempre)
    griss_op = [
        {"val": 0, "text": "0 - Nunca"},
        {"val": 1, "text": "1 - Casi nunca"},
        {"val": 2, "text": "2 - Ocasionalmente"},
        {"val": 3, "text": "3 - Generalmente"},
        {"val": 4, "text": "4 - Siempre"}
    ]
    griss_m_texts = [
        (1, "¿Tiene relaciones sexuales con su pareja más de dos veces por semana?", "Infrecuencia", True),
        (2, "¿Siente que evita tener relaciones sexuales con su pareja?", "Evitación", False),
        (3, "¿Disfruta acariciar y tocar el cuerpo de su pareja?", "No Sensualidad", True),
        (4, "¿Se siente insatisfecha con el tiempo que dedica su pareja a las caricias previas?", "Insatisfacción", False),
        (5, "¿Alcanza el orgasmo con facilidad durante la estimulación con su pareja?", "Anorgasmia", True),
        (6, "¿Le resulta fácil decirle a su pareja qué le gusta y qué no le gusta en el sexo?", "No Comunicación", True),
        (7, "¿Siente tensión o cierre involuntario vaginal que dificulta o impide la penetración?", "Vaginismo", False),
        (8, "¿Disfruta habitualmente de sus relaciones sexuales?", "Global", True),
        (9, "¿Busca excusas para no tener relaciones sexuales con su pareja?", "Evitación", False),
        (10, "¿Le disgusta que su pareja acaricie su cuerpo o la abrace íntimamente?", "No Sensualidad", False),
        (11, "¿Siente que falta variedad o interés en su vida sexual actual?", "Insatisfacción", False),
        (12, "¿Logra llegar al orgasmo durante las relaciones sexuales con penetración o estimulación clitoriana?", "Anorgasmia", True),
        (13, "¿Se siente cómoda con la cercanía física y el afecto en la cama?", "Global", True),
        (14, "¿Experimenta dolor o malestar físico cuando intenta la penetración?", "Vaginismo", False),
        (15, "¿Siente que la frecuencia de sus relaciones sexuales es adecuada y frecuente?", "Infrecuencia", True),
        (16, "¿Se muestra receptiva y dispuesta cuando su pareja inicia un acercamiento sexual?", "Evitación", True),
        (17, "¿Le agrada acariciar los genitales de su pareja?", "No Sensualidad", True),
        (18, "¿Siente decepción o frustración después de tener relaciones sexuales?", "Insatisfacción", False),
        (19, "¿Puede preguntarle a su pareja qué desea o qué le produce placer?", "No Comunicación", True),
        (20, "¿Le resulta muy difícil o imposible alcanzar el orgasmo incluso con suficiente estimulación?", "Anorgasmia", False),
        (21, "¿Puede relajarse físicamente para permitir la penetración sin dolor ni tensión?", "Vaginismo", True),
        (22, "¿Siente que su relación sexual se ha vuelto rutinaria o aburrida?", "Global", False),
        (23, "¿Siente rechazo o deseo de terminar pronto cuando inicia un encuentro sexual?", "Evitación", False),
        (24, "¿Disfruta los besos prolongados y el contacto piel con piel con su pareja?", "No Sensualidad", True),
        (25, "¿Está insatisfecha con la calidad general de su vida sexual?", "Insatisfacción", False),
        (26, "¿Alcanza el clímax sexual de forma satisfactoria con su pareja?", "Anorgasmia", True),
        (27, "¿Se preocupa por no poder responder sexualmente como le gustaría?", "Global", False),
        (28, "¿La contracción o el temor al dolor vaginal le impiden disfrutar el coito?", "Vaginismo", False)
    ]
    items_griss_m = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "reverse": rev} for n, t, sub, rev in griss_m_texts]
    upsert_test(
        'GRISS-M',
        'GRISS-M — Inventario de Satisfacción Sexual de Golombok-Rust (Mujer)',
        'GRISS-M',
        'Sexología y Salud Sexual',
        'Cuestionario estandarizado de 28 ítems para mujeres con baremación en estaninos (1-9) en 7 áreas: Infrecuencia, No Comunicación, Insatisfacción, Evitación, No Sensualidad, Vaginismo y Anorgasmia.',
        'Responda cada pregunta pensando en su vida sexual reciente con su pareja, eligiendo la frecuencia que mejor describa su experiencia (Nunca a Siempre).',
        griss_op, items_griss_m,
        {"version": "M", "escala": "0-4", "estanino_corte": 5}
    )

    griss_h_texts = [
        (1, "¿Tiene relaciones sexuales con su pareja más de dos veces por semana?", "Infrecuencia", True),
        (2, "¿Siente que evita tener relaciones sexuales con su pareja?", "Evitación", False),
        (3, "¿Disfruta acariciar y tocar el cuerpo de su pareja?", "No Sensualidad", True),
        (4, "¿Se siente insatisfecho con el tiempo que dedican a las caricias previas?", "Insatisfacción", False),
        (5, "¿Logra controlar el momento de la eyaculación durante el tiempo que desea?", "Eyaculación Precoz", True),
        (6, "¿Le resulta fácil decirle a su pareja qué le gusta y qué no le gusta en el sexo?", "No Comunicación", True),
        (7, "¿Tiene dificultades para lograr una erección firme cuando desea tener relaciones?", "Disfunción Eréctil (Impotencia)", False),
        (8, "¿Disfruta habitualmente de sus relaciones sexuales?", "Global", True),
        (9, "¿Busca excusas para no tener relaciones sexuales con su pareja?", "Evitación", False),
        (10, "¿Le disgusta que su pareja acaricie su cuerpo o lo abrace íntimamente?", "No Sensualidad", False),
        (11, "¿Siente que falta variedad o interés en su vida sexual actual?", "Insatisfacción", False),
        (12, "¿Puede mantener la relación sexual varios minutos sin eyacular antes de desearlo?", "Eyaculación Precoz", True),
        (13, "¿Se siente cómodo con la cercanía física y el afecto en la cama?", "Global", True),
        (14, "¿Pierde la erección durante el transcurso de la relación sexual?", "Disfunción Eréctil (Impotencia)", False),
        (15, "¿Siente que la frecuencia de sus relaciones sexuales es adecuada y frecuente?", "Infrecuencia", True),
        (16, "¿Se muestra receptivo y dispuesto cuando su pareja inicia un acercamiento sexual?", "Evitación", True),
        (17, "¿Le agrada acariciar los genitales de su pareja?", "No Sensualidad", True),
        (18, "¿Siente decepción o frustración después de tener relaciones sexuales?", "Insatisfacción", False),
        (19, "¿Puede preguntarle a su pareja qué desea o qué le produce placer?", "No Comunicación", True),
        (20, "¿Eyacula demasiado rápido (antes o inmediatamente después de la penetración)?", "Eyaculación Precoz", False),
        (21, "¿Mantiene una erección suficiente para completar satisfactoriamente el encuentro?", "Disfunción Eréctil (Impotencia)", True),
        (22, "¿Siente que su relación sexual se ha vuelto rutinaria o aburrida?", "Global", False),
        (23, "¿Siente rechazo o deseo de terminar pronto cuando inicia un encuentro sexual?", "Evitación", False),
        (24, "¿Disfruta los besos prolongados y el contacto piel con piel con su pareja?", "No Sensualidad", True),
        (25, "¿Está insatisfecho con la calidad general de su vida sexual?", "Insatisfacción", False),
        (26, "¿Se siente satisfecho con su control eyaculatorio durante el sexo?", "Eyaculación Precoz", True),
        (27, "¿Se preocupa por no poder responder sexualmente como le gustaría?", "Global", False),
        (28, "¿La falta de firmeza en la erección le impide tener o disfrutar la penetración?", "Disfunción Eréctil (Impotencia)", False)
    ]
    items_griss_h = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "reverse": rev} for n, t, sub, rev in griss_h_texts]
    upsert_test(
        'GRISS-H',
        'GRISS-H — Inventario de Satisfacción Sexual de Golombok-Rust (Hombre)',
        'GRISS-H',
        'Sexología y Salud Sexual',
        'Cuestionario estandarizado de 28 ítems para hombres con baremación en estaninos (1-9) en 7 áreas: Infrecuencia, No Comunicación, Insatisfacción, Evitación, No Sensualidad, Disfunción Eréctil y Eyaculación Precoz.',
        'Responda cada pregunta pensando en su vida sexual reciente con su pareja, eligiendo la frecuencia que mejor describa su experiencia (Nunca a Siempre).',
        griss_op, items_griss_h,
        {"version": "H", "escala": "0-4", "estanino_corte": 5}
    )

    # 5. IIS (Inventario de Interacción Sexual — LoPiccolo & Steger, 21 ítems, 1-6)
    iis_op = [
        {"val": 1, "text": "1 - Muy insatisfecho/a o muy desagradable"},
        {"val": 2, "text": "2 - Bastante insatisfecho/a"},
        {"val": 3, "text": "3 - Algo insatisfecho/a"},
        {"val": 4, "text": "4 - Algo satisfecho/a"},
        {"val": 5, "text": "5 - Bastante satisfecho/a"},
        {"val": 6, "text": "6 - Muy satisfecho/a o muy placentero"}
    ]
    iis_texts = [
        (1, "Ver a su pareja desnuda o desvestirse frente a usted", "Conductas Eróticas"),
        (2, "Que su pareja lo/la vea desnudo/a", "Conductas Eróticas"),
        (3, "Besarse prolongadamente con cercanía e intimidad", "Conductas Eróticas"),
        (4, "Abrazarse y acariciarse el cuerpo vestidos o semidesnudos", "Conductas Eróticas"),
        (5, "Acariciar y besar el cuerpo desnudo de su pareja (espalda, cuello, pecho, piernas)", "Conductas Eróticas"),
        (6, "Recibir caricias y besos en todo su cuerpo por parte de su pareja", "Conductas Eróticas"),
        (7, "Acariciar el pecho o zonas erógenas sensibles de su pareja", "Conductas Eróticas"),
        (8, "Que su pareja acaricie o bese su pecho y zonas erógenas", "Conductas Eróticas"),
        (9, "Estimular manualmente los genitales de su pareja", "Conductas Eróticas"),
        (10, "Que su pareja estimule manualmente sus genitales", "Conductas Eróticas"),
        (11, "Estimular manualmente los genitales de su pareja hasta el orgasmo", "Conductas Eróticas"),
        (12, "Recibir estimulación manual de su pareja hasta el orgasmo", "Conductas Eróticas"),
        (13, "Practicar estimulación oral a los genitales de su pareja", "Conductas Eróticas"),
        (14, "Recibir estimulación oral en sus genitales por parte de su pareja", "Conductas Eróticas"),
        (15, "Tener relaciones sexuales con penetración en la postura habitual", "Conductas Eróticas"),
        (16, "Explorar distintas posturas o variaciones durante el coito", "Conductas Eróticas"),
        (17, "Compartir intimidad, abrazos y afecto después del encuentro sexual", "Conductas Eróticas"),
        (18, "Grado de acuerdo con la frecuencia actual de las relaciones sexuales en la pareja", "Comunicación y Acuerdos"),
        (19, "Facilidad para expresar a su pareja qué le gusta o qué necesita en el sexo", "Comunicación y Acuerdos"),
        (20, "Sensación de que su pareja comprende y respeta sus ritmos y preferencias sexuales", "Comunicación y Acuerdos"),
        (21, "Satisfacción general con la interacción sexual y complicidad erótica con su pareja", "Comunicación y Acuerdos")
    ]
    items_iis = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub} for n, t, sub in iis_texts]
    upsert_test(
        'IIS',
        'IIS — Inventario de Interacción Sexual (LoPiccolo & Steger)',
        'IIS',
        'Sexología y Salud Sexual',
        'Evalúa el grado de satisfacción y disfrute en 17 conductas eróticas compartidas y 4 indicadores clave de comunicación y acuerdos sexuales en pareja.',
        'Indique en una escala del 1 al 6 qué tan satisfecho/a o cómodo/a se siente actualmente con cada una de las siguientes actividades en su relación de pareja.',
        iis_op, items_iis,
        {"rango_total": "21-126", "subescalas": ["Conductas Eróticas", "Comunicación y Acuerdos"]}
    )

    # 6. WSID (Women's Sexual Interest Diagnostic Interview — DeRogatis, 10 ítems de codificación clínica + PDF descargable)
    wsid_op_std = [
        {"val": 0, "text": "0 - Sin alteración / No presente"},
        {"val": 1, "text": "1 - Leve / Dudoso o situacional"},
        {"val": 2, "text": "2 - Marcado / Clínicamente significativo"}
    ]
    wsid_op_bin = [
        {"val": 0, "text": "0 - No cumple criterio"},
        {"val": 2, "text": "2 - Sí cumple criterio clínico"}
    ]
    wsid_op_excl = [
        {"val": 0, "text": "0 - Existe causa médica, farmacológica o relacional primaria que lo explica"},
        {"val": 2, "text": "2 - Descartado (no se explica mejor por fármacos, patología médica u otro trastorno)"}
    ]
    wsid_specs = [
        (1, "Nivel actual de interés y deseo sexual disminuido respecto a etapas previas o esperado", "Criterio A", wsid_op_std),
        (2, "Ausencia o marcada disminución de fantasías y pensamientos eróticos espontáneos", "Criterio A", wsid_op_std),
        (3, "Disminución de iniciativa y/o receptividad ante acercamientos sexuales de la pareja", "Criterio A", wsid_op_std),
        (4, "Baja o nula activación del deseo ante estímulos eróticos internos o externos", "Criterio A", wsid_op_std),
        (5, "Impacto negativo asociado en la excitación, lubricación o satisfacción del encuentro", "Criterio A", wsid_op_std),
        (6, "Criterio B — Duración persistente o recurrente de al menos 6 meses", "Criterio B", wsid_op_bin),
        (7, "Curso evolutivo: 0 = Adquirido tras periodo funcional | 1 = Fluctuante | 2 = Primario (de por vida)", "Curso", wsid_op_std),
        (8, "Alcance: 0 = Situacional (solo en ciertos contextos) | 1 = Mixto | 2 = Generalizado", "Alcance", wsid_op_std),
        (9, "Criterio C — Malestar personal clínicamente significativo (angustia/preocupación propia)", "Criterio C", wsid_op_std),
        (10, "Criterio D — Descarte de causas médicas, farmacológicas (ej. ISRS) o trastorno mental primario", "Criterio D", wsid_op_excl)
    ]
    items_wsid = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion", "opciones": ops} for n, t, sub, ops in wsid_specs]
    upsert_test(
        'WSID',
        'WSID — Entrevista Diagnóstica de Interés Sexual Femenino (DeRogatis)',
        'WSID',
        'Sexología y Salud Sexual',
        'Entrevista clínica estructurada estándar de oro (DeRogatis et al., 2008) para el diagnóstico de Deseo Sexual Hipoactivo (DSH/HSDD) en mujeres. Incluye protocolo PDF descargable y codificación clínica de Criterios A-D.',
        'EXCLUSIVO PARA EL EVALUADOR CLÍNICO: Aplique la entrevista usando el PDF descargable y codifique aquí los 10 criterios clínicos para obtener la síntesis diagnóstica automática.',
        wsid_op_std, items_wsid,
        {"tipo": "entrevista_clinica", "pdf": "/static/test_materials/WSID_Entrevista_Diagnostica_Deseo_Sexual_Femenino.pdf"}
    )

    # 7. PFSF (Perfil de la Función Sexual Femenina — McHorney / DeRogatis, 37 ítems, escala 1-6)
    pfsf_op = [
        {"val": 1, "text": "1 - Nunca"},
        {"val": 2, "text": "2 - Rara vez"},
        {"val": 3, "text": "3 - A veces"},
        {"val": 4, "text": "4 - A menudo"},
        {"val": 5, "text": "5 - Muy a menudo"},
        {"val": 6, "text": "6 - Siempre"}
    ]
    pfsf_texts = [
        # Deseo Sexual (1-9)
        (1, "Sentí deseo de tener relaciones sexuales.", "Deseo Sexual", False),
        (2, "Tuve pensamientos o fantasías sexuales placenteras.", "Deseo Sexual", False),
        (3, "Sentí falta de interés por el sexo.", "Deseo Sexual", True),
        (4, "Me sentí con ganas de iniciar un encuentro sexual con mi pareja.", "Deseo Sexual", False),
        (5, "Me sentí receptiva cuando mi pareja mostró interés sexual.", "Deseo Sexual", False),
        (6, "El sexo fue algo importante y presente en mi vida durante el último mes.", "Deseo Sexual", False),
        (7, "Evité situaciones que pudieran llevar a tener relaciones sexuales.", "Deseo Sexual", True),
        (8, "Sentí impulso o apetito sexual espontáneo.", "Deseo Sexual", False),
        (9, "Me ilusionó la idea de compartir intimidad sexual.", "Deseo Sexual", False),
        # Excitación (10-12)
        (10, "Me resultó fácil excitarme sexualmente durante la estimulación.", "Excitación", False),
        (11, "Me costó lograr una excitación o lubricación suficiente durante el encuentro.", "Excitación", True),
        (12, "Sentí sensaciones físicas intensas de excitación erótica.", "Excitación", False),
        # Orgasmo (13-16)
        (13, "Pude alcanzar el orgasmo durante la actividad sexual.", "Orgasmo", False),
        (14, "Mis orgasmos resultaron intensos y satisfactorios.", "Orgasmo", False),
        (15, "Me resultó difícil o imposible llegar al orgasmo.", "Orgasmo", True),
        (16, "Alcanzar el orgasmo me produjo una sensación plena de alivio y placer.", "Orgasmo", False),
        # Placer Sexual (17-23)
        (17, "Disfruté plenamente las relaciones sexuales que tuve.", "Placer Sexual", False),
        (18, "Me sentí físicamente satisfecha después del encuentro sexual.", "Placer Sexual", False),
        (19, "Disfruté las caricias, besos y juegos previos con mi pareja.", "Placer Sexual", False),
        (20, "Sentí que el sexo se había convertido en una obligación más que en un placer.", "Placer Sexual", True),
        (21, "Me sentí emocionalmente conectada y satisfecha durante la intimidad.", "Placer Sexual", False),
        (22, "El encuentro sexual cumplió con mis expectativas de disfrute.", "Placer Sexual", False),
        (23, "Sentí gratificación general con mi vida sexual en los últimos 30 días.", "Placer Sexual", False),
        # Preocupaciones Sexuales (24-26, todos inversos)
        (24, "Me sentí preocupada o angustiada por mi bajo nivel de deseo o respuesta sexual.", "Preocupaciones Sexuales", True),
        (25, "Me sentí frustrada o decepcionada conmigo misma en el plano sexual.", "Preocupaciones Sexuales", True),
        (26, "Sentí tensión o temor de que mis dificultades sexuales afecten mi relación.", "Preocupaciones Sexuales", True),
        # Respuesta Sexual (27-33)
        (27, "Respondí positivamente a los acercamientos afectivos y eróticos de mi pareja.", "Respuesta Sexual", False),
        (28, "Me dejé llevar con naturalidad por la experiencia erótica.", "Respuesta Sexual", False),
        (29, "Disfruté tocar y estimular el cuerpo de mi pareja.", "Respuesta Sexual", False),
        (30, "Me sentí distante o desconectada durante la actividad sexual.", "Respuesta Sexual", True),
        (31, "Pude mantener el interés y la concentración durante todo el encuentro.", "Respuesta Sexual", False),
        (32, "Sentí cercanía y complicidad sexual con mi pareja.", "Respuesta Sexual", False),
        (33, "Mi cuerpo respondió con agrado ante las caricias íntimas.", "Respuesta Sexual", False),
        # Imagen Propia Sexual (34-37)
        (34, "Me sentí sexualmente atractiva y deseable.", "Imagen Propia Sexual", False),
        (35, "Me sentí insegura o cohibida con mi cuerpo durante la intimidad.", "Imagen Propia Sexual", True),
        (36, "Me sentí cómoda y segura expresando mi sexualidad.", "Imagen Propia Sexual", False),
        (37, "Sentí que había perdido mi vitalidad o atractivo sexual.", "Imagen Propia Sexual", True)
    ]
    items_pfsf = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "reverse": rev} for n, t, sub, rev in pfsf_texts]
    upsert_test(
        'PFSF',
        'PFSF — Perfil de la Función Sexual Femenina (McHorney / DeRogatis)',
        'PFSF',
        'Sexología y Salud Sexual',
        'Cuestionario validado de 37 ítems que evalúa 7 dominios estandarizados (0-100) en los últimos 30 días: Deseo Sexual, Excitación, Orgasmo, Placer, Preocupaciones Sexuales, Respuesta Sexual e Imagen Propia Sexual.',
        'Responda cada afirmación pensando en su experiencia durante los últimos 30 días, seleccionando la frecuencia que mejor describa cómo se ha sentido (Nunca a Siempre).',
        pfsf_op, items_pfsf,
        {"escala": "1-6", "transformacion": "0-100", "corte_deseo": 40}
    )

    # 8. IIEF-15 (Índice Internacional de Función Eréctil Completo — Rosen et al., 1997, 15 ítems)
    iief_op_0_5_freq = [
        {"val": 0, "text": "0 - Sin actividad sexual"},
        {"val": 1, "text": "1 - Casi nunca o nunca"},
        {"val": 2, "text": "2 - Pocas veces (menos de la mitad)"},
        {"val": 3, "text": "3 - Algunas veces (alrededor de la mitad)"},
        {"val": 4, "text": "4 - La mayoría de las veces (más de la mitad)"},
        {"val": 5, "text": "5 - Casi siempre o siempre"}
    ]
    iief_op_0_5_diff = [
        {"val": 0, "text": "0 - No intenté tener relaciones sexuales"},
        {"val": 1, "text": "1 - Extremadamente difícil"},
        {"val": 2, "text": "2 - Muy difícil"},
        {"val": 3, "text": "3 - Difícil"},
        {"val": 4, "text": "4 - Ligeramente difícil"},
        {"val": 5, "text": "5 - Nada difícil"}
    ]
    iief_op_0_5_int = [
        {"val": 0, "text": "0 - Ningún intento"},
        {"val": 1, "text": "1 - 1 a 2 intentos"},
        {"val": 2, "text": "2 - 3 a 4 intentos"},
        {"val": 3, "text": "3 - 5 a 6 intentos"},
        {"val": 4, "text": "4 - 7 a 10 intentos"},
        {"val": 5, "text": "5 - 11 o más intentos"}
    ]
    iief_op_0_5_enjoy = [
        {"val": 0, "text": "0 - Sin relaciones sexuales"},
        {"val": 1, "text": "1 - Nada placenteras"},
        {"val": 2, "text": "2 - Poco placenteras"},
        {"val": 3, "text": "3 - Bastante placenteras"},
        {"val": 4, "text": "4 - Muy placenteras"},
        {"val": 5, "text": "5 - Extremadamente placenteras"}
    ]
    iief_op_1_5_freq = [
        {"val": 1, "text": "1 - Casi nunca o nunca"},
        {"val": 2, "text": "2 - Pocas veces (menos de la mitad)"},
        {"val": 3, "text": "3 - Algunas veces (alrededor de la mitad)"},
        {"val": 4, "text": "4 - La mayoría de las veces (más de la mitad)"},
        {"val": 5, "text": "5 - Casi siempre o siempre"}
    ]
    iief_op_1_5_nivel = [
        {"val": 1, "text": "1 - Muy bajo o ninguno"},
        {"val": 2, "text": "2 - Bajo"},
        {"val": 3, "text": "3 - Moderado"},
        {"val": 4, "text": "4 - Alto"},
        {"val": 5, "text": "5 - Muy alto"}
    ]
    iief_op_1_5_sat = [
        {"val": 1, "text": "1 - Muy insatisfecho"},
        {"val": 2, "text": "2 - Moderadamente insatisfecho"},
        {"val": 3, "text": "3 - Ni satisfecho ni insatisfecho"},
        {"val": 4, "text": "4 - Moderadamente satisfecho"},
        {"val": 5, "text": "5 - Muy satisfecho"}
    ]
    iief_specs = [
        (1, "Durante las últimas 4 semanas, ¿con qué frecuencia logró una erección durante la actividad sexual?", "Función Eréctil", iief_op_0_5_freq),
        (2, "Durante las últimas 4 semanas, cuando tuvo erecciones con estimulación sexual, ¿con qué frecuencia fueron lo suficientemente rígidas para la penetración?", "Función Eréctil", iief_op_0_5_freq),
        (3, "Durante las últimas 4 semanas, al intentar tener relaciones sexuales, ¿con qué frecuencia pudo penetrar a su pareja?", "Función Eréctil", iief_op_0_5_freq),
        (4, "Durante las últimas 4 semanas, durante las relaciones sexuales, ¿con qué frecuencia pudo mantener la erección después de haber penetrado a su pareja?", "Función Eréctil", iief_op_0_5_freq),
        (5, "Durante las últimas 4 semanas, durante las relaciones sexuales, ¿qué tan difícil fue mantener la erección hasta el final de la relación?", "Función Eréctil", iief_op_0_5_diff),
        (6, "Durante las últimas 4 semanas, ¿cuántas veces intentó tener relaciones sexuales?", "Satisfacción Coital", iief_op_0_5_int),
        (7, "Durante las últimas 4 semanas, cuando intentó tener relaciones sexuales, ¿con qué frecuencia le resultaron satisfactorias?", "Satisfacción Coital", iief_op_0_5_freq),
        (8, "Durante las últimas 4 semanas, ¿cuánto disfrutó las relaciones sexuales?", "Satisfacción Coital", iief_op_0_5_enjoy),
        (9, "Durante las últimas 4 semanas, cuando tuvo estimulación o relaciones sexuales, ¿con qué frecuencia eyaculó?", "Función Orgásmica", iief_op_0_5_freq),
        (10, "Durante las últimas 4 semanas, cuando tuvo estimulación o relaciones sexuales, ¿con qué frecuencia tuvo sensación de orgasmo o clímax (con o sin eyaculación)?", "Función Orgásmica", iief_op_0_5_freq),
        (11, "Durante las últimas 4 semanas, ¿con qué frecuencia sintió deseo sexual?", "Deseo Sexual", iief_op_1_5_freq),
        (12, "Durante las últimas 4 semanas, ¿cómo calificaría su nivel de deseo sexual?", "Deseo Sexual", iief_op_1_5_nivel),
        (13, "Durante las últimas 4 semanas, ¿qué tan satisfecho estuvo con su vida sexual en general?", "Satisfacción Global", iief_op_1_5_sat),
        (14, "Durante las últimas 4 semanas, ¿qué tan satisfecho estuvo con la relación sexual con su pareja?", "Satisfacción Global", iief_op_1_5_sat),
        (15, "Durante las últimas 4 semanas, ¿cómo calificaría su confianza para lograr y mantener una erección?", "Función Eréctil", iief_op_1_5_nivel)
    ]
    items_iief = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "tipo": "opcion", "opciones": ops} for n, t, sub, ops in iief_specs]
    upsert_test(
        'IIEF-15',
        'IIEF-15 — Índice Internacional de Función Eréctil (Rosen et al., 1997)',
        'IIEF-15',
        'Sexología y Salud Sexual',
        'Versión completa estándar de oro (15 ítems) para la evaluación multidimensional de la disfunción eréctil en las últimas 4 semanas: Función Eréctil, Función Orgásmica, Deseo Sexual, Satisfacción Coital y Satisfacción Global.',
        'Responda cada pregunta pensando en su experiencia sexual durante las últimas 4 semanas. Seleccione la opción que mejor describa su situación.',
        iief_op_0_5_freq, items_iief,
        {"dominios": ["Función Eréctil", "Función Orgásmica", "Deseo Sexual", "Satisfacción Coital", "Satisfacción Global"]}
    )

    # 9. CSFQ-14 (Cuestionario de Cambios en el Funcionamiento Sexual — Clayton et al., 1997, 14 ítems)
    csfq_op_std = [
        {"val": 1, "text": "1 - Nunca / Ninguno / Nada"},
        {"val": 2, "text": "2 - Rara vez / Poco"},
        {"val": 3, "text": "3 - A veces / Moderado"},
        {"val": 4, "text": "4 - A menudo / Mucho"},
        {"val": 5, "text": "5 - Todos los días / Siempre / Muchísimo"}
    ]
    csfq_specs = [
        (1, "En comparación con los momentos más placenteros de su vida, ¿qué tan placentera es su vida sexual actual?", "Placer", False),
        (2, "¿Con qué frecuencia participa actualmente en actividades sexuales (relaciones sexuales, masturbación o juegos eróticos)?", "Deseo / Frecuencia", False),
        (3, "¿Con qué frecuencia desea tener relaciones o actividad sexual?", "Deseo / Frecuencia", False),
        (4, "¿Con qué frecuencia tiene pensamientos o fantasías sobre el sexo?", "Deseo / Interés", False),
        (5, "¿Cuánto disfruta leyendo libros, viendo películas, revistas o contenidos de tema erótico?", "Deseo / Interés", False),
        (6, "¿Cuánto placer o alegría obtiene al pensar en el sexo?", "Deseo / Interés", False),
        (7, "¿Con qué frecuencia logra una erección o excitación física adecuada durante la actividad sexual?", "Excitación / Erección", False),
        (8, "¿Logra excitarse o alcanzar una erección con facilidad cuando lo desea?", "Excitación / Erección", False),
        (9, "¿Es capaz de mantener la erección o la excitación física durante toda la relación sexual?", "Excitación / Erección", False),
        (10, "¿Con qué frecuencia experimenta erecciones prolongadas dolorosas o malestar físico durante la excitación? (Ítem inverso)", "Malestar / Dificultad", True),
        (11, "¿Con qué frecuencia alcanza el orgasmo o la eyaculación durante la actividad sexual?", "Orgasmo / Eyaculación", False),
        (12, "¿Es capaz de eyacular o alcanzar el orgasmo cuando lo desea?", "Orgasmo / Eyaculación", False),
        (13, "¿Cuánto placer o satisfacción experimenta al alcanzar el orgasmo?", "Orgasmo / Eyaculación", False),
        (14, "¿Con qué frecuencia experimenta dolor o molestia durante el orgasmo o la eyaculación? (Ítem inverso)", "Malestar / Dificultad", True)
    ]
    items_csfq = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "reverse": rev} for n, t, sub, rev in csfq_specs]
    upsert_test(
        'CSFQ-14',
        'CSFQ-14 — Cuestionario de Cambios en el Funcionamiento Sexual (Clayton et al., 1997)',
        'CSFQ-14',
        'Sexología y Salud Sexual',
        'Instrumento clínico validado de 14 ítems especialmente útil para evaluar disfunción sexual y cambios asociados a psicofármacos (ISRS) o factores psicológicos en 5 fases: Placer, Deseo/Frecuencia, Deseo/Interés, Excitación/Erección y Orgasmo.',
        'Seleccione la opción de 1 a 5 que mejor refleje su funcionamiento sexual actual en cada aspecto.',
        csfq_op_std, items_csfq,
        {"escala": "1-5", "corte_total_hombre": 47, "corte_total_mujer": 41}
    )

    # 10. SEAR (Self-Esteem And Relationship Questionnaire — Cappelleri / Rejas-Gutiérrez et al., 2005, 14 ítems)
    sear_op = [
        {"val": 1, "text": "1 - Casi nunca o nunca"},
        {"val": 2, "text": "2 - Pocas veces (menos de la mitad)"},
        {"val": 3, "text": "3 - Algunas veces (alrededor de la mitad)"},
        {"val": 4, "text": "4 - La mayoría de las veces (más de la mitad)"},
        {"val": 5, "text": "5 - Casi siempre o siempre"}
    ]
    sear_specs = [
        # Relación Sexual (1-8; ítem 8 inverso)
        (1, "Me sentí relajado respecto a iniciar una relación sexual con mi pareja.", "Relación Sexual", False),
        (2, "Me sentí seguro de que durante la relación sexual mi erección duraría lo suficiente.", "Relación Sexual", False),
        (3, "Estuve satisfecho con mi desempeño sexual.", "Relación Sexual", False),
        (4, "Sentí que el sexo pudo ser espontáneo.", "Relación Sexual", False),
        (5, "Tuve ganas de iniciar relaciones sexuales con mi pareja.", "Relación Sexual", False),
        (6, "Me sentí seguro acerca de poder lograr una erección cuando lo deseara.", "Relación Sexual", False),
        (7, "Me sentí satisfecho con la calidad de mis relaciones sexuales.", "Relación Sexual", False),
        (8, "Sentí que mi pareja estaba insatisfecha con nuestra vida sexual. (Ítem inverso)", "Relación Sexual", True),
        # Confianza -> Autoestima (9-12; ítem 11 inverso)
        (9, "Tuve buena autoestima en general.", "Autoestima", False),
        (10, "Me sentí como un hombre completo y seguro de mí mismo.", "Autoestima", False),
        (11, "Me incliné a sentir que era un fracaso. (Ítem inverso)", "Autoestima", True),
        (12, "Me sentí confiado y seguro conmigo mismo en mi vida diaria.", "Autoestima", False),
        # Confianza -> Relación Global (13-14)
        (13, "Mi pareja estuvo feliz con nuestra relación en general.", "Relación Global", False),
        (14, "Estuve satisfecho con nuestra relación de pareja en general.", "Relación Global", False)
    ]
    items_sear = [{"id": n, "num": n, "texto": t, "txt": t, "subescala": sub, "reverse": rev} for n, t, sub, rev in sear_specs]
    upsert_test(
        'SEAR',
        'SEAR — Cuestionario de Autoestima y Relación (Rejas-Gutiérrez et al., 2005)',
        'SEAR',
        'Sexología y Salud Sexual',
        'Cuestionario psicométrico de 14 ítems diseñado específicamente para evaluar el impacto psicosocial de la disfunción eréctil en escalas estandarizadas (0-100): Relación Sexual, Confianza (Autoestima y Relación Global) y Puntuación Total.',
        'Responda cada afirmación pensando en las últimas 4 semanas, indicando con qué frecuencia se sintió de esa manera.',
        sear_op, items_sear,
        {"escala": "1-5", "transformacion": "0-100", "inversos": [8, 11]}
    )

    db.commit()
