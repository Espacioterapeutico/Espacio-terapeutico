# -*- coding: utf-8 -*-
"""
Módulo de Recursos Terapéuticos (routes_recursos.py)
Gestión de fichas de trabajo psicoterapéuticas interactivas (Pros y Contras, Cuestionando Creencias,
Diversificando el Pensamiento, Pensamientos Negativos, Segmentación de Objetivos, Sobrepensamiento).
Soporta edición colaborativa en vivo (psicólogo y paciente), integración en el portal del paciente,
historial de versiones y exportación a Word (.docx) y PDF.
"""

import os
import io
import json
import uuid
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, session, g, send_file, render_template

recursos_bp = Blueprint('recursos', __name__)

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
        if 'user_id' not in session and 'patient_id' not in session:
            return jsonify({'error': 'No autorizado. Por favor inicia sesión.'}), 401
        return f(*args, **kwargs)
    return decorated_function

def psychologist_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Acceso reservado a terapeutas/administradores.'}), 403
        return f(*args, **kwargs)
    return decorated_function

# Catálogo oficial de recursos homologados
RECURSOS_CATALOGO = [
    {
        "id": "pros_contras",
        "titulo": "Pros y Contras (Toma de Decisiones)",
        "subtitulo": "Matriz cuantitativa y ponderada para desbloquear la indecisión entre dos alternativas.",
        "descripcion": "Evalúa y califica del 1 al 5 el impacto positivo y negativo de dos opciones (A vs B), calculando automáticamente subtotales, balance matemático y validación emocional.",
        "icono": "⚖️",
        "categoria": "Resolución de Problemas",
        "tiempo_estimado": "10-15 min",
        "color": "#7e22ce",
        "color_bg": "#f3e8ff",
        "default_content": {
            "alternativa_a": "",
            "alternativa_b": "",
            "pros_a": [{"texto": "", "pts": 0}],
            "contras_a": [{"texto": "", "pts": 0}],
            "pros_b": [{"texto": "", "pts": 0}],
            "contras_b": [{"texto": "", "pts": 0}],
            "reflexion_emocional": "",
            "decision_final": ""
        }
    },
    {
        "id": "cuestionando_creencias",
        "titulo": "Cuestionando Creencias (Diálogo Socrático)",
        "subtitulo": "Reestructuración profunda de pensamientos automáticos paso a paso.",
        "descripcion": "Identifica una creencia o pensamiento limitante y profundiza en él seleccionando 1 sola pregunta reflexiva a la vez para evitar la sobrecarga cognitiva.",
        "icono": "🔍",
        "categoria": "Reestructuración Cognitiva",
        "tiempo_estimado": "10-15 min",
        "color": "#2563eb",
        "color_bg": "#dbeafe",
        "preguntas_banco": [
            {"id": "p1", "categoria": "Evidencia", "texto": "¿Qué pruebas tienes de que esta creencia o pensamiento es cierta al 100%?"},
            {"id": "p2", "categoria": "Evidencia", "texto": "¿Qué pruebas tienes de que podría NO ser cierta o de que estás exagerando?"},
            {"id": "p3", "categoria": "Objetividad", "texto": "¿Qué hechos objetivos y comprobables apoyan o contradicen lo que piensas?"},
            {"id": "p4", "categoria": "Experiencia", "texto": "¿Has tenido alguna experiencia en el pasado que demuestre lo contrario?"},
            {"id": "p5", "categoria": "Perspectiva", "texto": "¿Qué le dirías a un buen amigo si tuviera exactamente esta misma creencia?"},
            {"id": "p6", "categoria": "Impacto Vital", "texto": "¿Qué efecto y consecuencias tiene en tu vida diaria mantener esta creencia?"},
            {"id": "p7", "categoria": "Flexibilidad", "texto": "¿Qué pasaría si dejaras de lado esta creencia o pensamiento, aunque sea por un momento?"},
            {"id": "p8", "categoria": "Descatastrofización", "texto": "¿Qué es lo peor que realmente podría pasar si esta creencia fuera cierta?"},
            {"id": "p9", "categoria": "Impacto Real", "texto": "Si eso peor llegara a pasar, ¿cómo te afectaría en tu vida real y por cuánto tiempo?"},
            {"id": "p10", "categoria": "Afrontamiento", "texto": "¿Qué recursos personales, fortalezas o apoyos externos podrías usar para afrontarlo?"},
            {"id": "p11", "categoria": "Resiliencia", "texto": "¿Has superado antes una situación parecida? ¿Qué aprendiste de esa experiencia?"}
        ],
        "default_content": {
            "pensamiento_central": "",
            "tipo_apertura": "Tengo el pensamiento de que:",
            "preguntas_seleccionadas": [],
            "respuestas": {},
            "conclusion_realista": ""
        }
    },
    {
        "id": "diversificando_pensamiento",
        "titulo": "Diversificando el Pensamiento (Lentes Cognitivos)",
        "subtitulo": "Flexibilidad cognitiva evaluando un dilema bajo 6 perspectivas distintas.",
        "descripcion": "Adapta los Seis Sombreros de De Bono para desmontar bloqueos: Racional, Emocional, Crítico, Optimista, Creativo y Organizado, con caso clínico de ejemplo.",
        "icono": "🧠",
        "categoria": "Flexibilidad Cognitiva",
        "tiempo_estimado": "15-20 min",
        "color": "#0d9488",
        "color_bg": "#ccfbf1",
        "lentes": [
            {"key": "racional", "nombre": "Pensamiento Racional", "icono": "⚪", "color": "#475569", "guia": "Neutralidad y hechos objetivos, centrado en datos verificables."},
            {"key": "emocional", "nombre": "Pensamiento Emocional", "icono": "🔴", "color": "#dc2626", "guia": "Intuición, sentimientos y temores sin necesidad de justificación."},
            {"key": "critico", "nombre": "Pensamiento Crítico", "icono": "⚫", "color": "#1e293b", "guia": "Juicio cauteloso, pesimismo lógico y riesgos potenciales."},
            {"key": "optimista", "nombre": "Pensamiento Optimista", "icono": "🟡", "color": "#d97706", "guia": "Búsqueda de beneficios, valor personal y viabilidad positiva."},
            {"key": "creativo", "nombre": "Pensamiento Creativo", "icono": "🟢", "color": "#16a34a", "guia": "Alternativas novedosas, pensamiento lateral y soluciones 'fuera de la caja'."},
            {"key": "organizado", "nombre": "Pensamiento Organizado", "icono": "🔵", "color": "#2563eb", "guia": "Gestión del proceso, visión panorámica y plan de acción."}
        ],
        "default_content": {
            "pensamiento_central": "",
            "racional": "",
            "emocional": "",
            "critico": "",
            "optimista": "",
            "creativo": "",
            "organizado": "",
            "sintesis": ""
        }
    },
    {
        "id": "pensamientos_negativos",
        "titulo": "Pensamientos Negativos (Real vs. Imaginario)",
        "subtitulo": "Separación consciente de hechos empíricos frente a suposiciones y distorsiones.",
        "descripcion": "Filtro en dos columnas para cortar la rumiación: situaciones reales con base fáctica vs. situaciones imaginarias (lecturas de pensamiento y miedos no demostrados).",
        "icono": "🛡️",
        "categoria": "Distorsiones Cognitivas",
        "tiempo_estimado": "10 min",
        "color": "#ea580c",
        "color_bg": "#ffedd5",
        "default_content": {
            "malestar_actual": "",
            "situaciones_reales": [""],
            "situaciones_imaginarias": [""],
            "conclusion_discriminativa": ""
        }
    },
    {
        "id": "segmentacion_objetivos",
        "titulo": "Segmentación de Objetivos (Plan de Acción)",
        "subtitulo": "Estrategia por etapas para evitar la parálisis por agobio de metas grandes.",
        "descripcion": "Divide el proyecto vital en: Corto plazo (lo que puedo hacer hoy con mis recursos), Mediano plazo (recursos que necesito adquirir) y Largo plazo (metas mayores alcanzables).",
        "icono": "🎯",
        "categoria": "Activación Conductual",
        "tiempo_estimado": "15 min",
        "color": "#16a34a",
        "color_bg": "#dcfce7",
        "default_content": {
            "meta_global": "",
            "corto_plazo": {"descripcion": "¿Qué puedo hacer hoy o esta semana con lo que ya tengo?", "items": [""]},
            "mediano_plazo": {"descripcion": "¿Qué recursos o habilidades necesito conseguir y cómo?", "items": [""]},
            "largo_plazo": {"descripcion": "¿Qué puedo construir con los recursos que habré conseguido?", "items": [""]}
        }
    },
    {
        "id": "sobrepensamiento",
        "titulo": "Sobre-pensamiento (De la Rumiación a la Acción)",
        "subtitulo": "Protocolo de 4 pasos para desbloquear el bucle mental hacia una micro-acción.",
        "descripcion": "Embudo terapéutico: Vaciar la Situación → Reconocer Limitaciones incontrolables → Identificar Ventajas disponibles → Fijar 1 Acción concreta para esta semana.",
        "icono": "🚀",
        "categoria": "Gestión del Malestar",
        "tiempo_estimado": "10-12 min",
        "color": "#9333ea",
        "color_bg": "#f3e8ff",
        "default_content": {
            "situaciones_cabeza": "",
            "limitaciones": "",
            "ventajas_recursos": "",
            "accion_concreta_semana": ""
        }
    },
    {
        "id": "areas_de_vida",
        "titulo": "Mis Áreas de Vida (Mapa Mental)",
        "subtitulo": "Mapa visual y reflexivo para explorar el equilibrio vital, bienestar y metas en 10 dimensiones clave.",
        "descripcion": "Herramienta terapéutica integral que organiza la vida del consultante en 10 áreas fundamentales con metáfora de nubes interactivas, puntuación de satisfacción (1-10) y reflexiones guiadas.",
        "icono": "☁️",
        "categoria": "Autoconocimiento y Valores",
        "tiempo_estimado": "15-25 min",
        "color": "#8b5cf6",
        "color_bg": "#f5f3ff",
        "areas": [
            {
                "key": "emociones",
                "nombre": "Emociones",
                "icono": "❤️",
                "color": "#ec4899",
                "definicion": "La gestión del mundo afectivo interno y la regulación emocional. Implica el reconocimiento, la aceptación y la expresión saludable de los estados de ánimo, así como la capacidad de sobrellevar el estrés, la frustración y la vulnerabilidad."
            },
            {
                "key": "laboral",
                "nombre": "Laboral",
                "icono": "💼",
                "color": "#f97316",
                "definicion": "El desempeño, el compromiso y la realización en el ámbito profesional o productivo. Abarca la gestión de responsabilidades, el sentido de logro, el crecimiento de habilidades y la integración equilibrada de las demandas del trabajo con el bienestar general."
            },
            {
                "key": "familiar",
                "nombre": "Familiar",
                "icono": "👨‍👩‍👧‍👦",
                "color": "#eab308",
                "definicion": "La dinámica, el vínculo y la convivencia con la familia de origen o extendida. Incluye el grado de apoyo mutuo, la resolución de conflictos generacionales, los afectos compartidos y el establecimiento de límites saludables en el núcleo familiar."
            },
            {
                "key": "economia",
                "nombre": "Economía",
                "icono": "💰",
                "color": "#10b981",
                "definicion": "La gestión autónoma o compartida de los recursos materiales, ingresos, gastos y decisiones financieras. Implica la planificación presupuestaria, la estabilidad, la seguridad material y la relación saludable que se establece en torno al dinero."
            },
            {
                "key": "proyectos_personales",
                "nombre": "Proyectos personales",
                "icono": "🚀",
                "color": "#06b6d4",
                "definicion": "Las metas, sueños e iniciativas individuales que se construyen a futuro. Implica la planificación, la motivación intrínseca, la constancia y el compromiso con el desarrollo de intereses propios, pasatiempos y propósitos de vida."
            },
            {
                "key": "pareja",
                "nombre": "Relaciones de pareja",
                "icono": "💞",
                "color": "#f43f5e",
                "definicion": "El vínculo afectivo íntimo con un otro significativo. Incluye la complicidad, la comunicación de necesidades, el proyecto de vida en común, la negociación de acuerdos y la disponibilidad emocional y física para sostener la relación."
            },
            {
                "key": "social",
                "nombre": "Social",
                "icono": "👥",
                "color": "#3b82f6",
                "definicion": "El entorno de relaciones interpersonales y amistades. Refleja la calidad de la conexión con la comunidad, la participación en grupos de pertenencia, la reciprocidad en el trato y el sentido de pertenencia y respaldo social."
            },
            {
                "key": "sexualidad",
                "nombre": "Sexualidad",
                "icono": "🔥",
                "color": "#d946ef",
                "definicion": "La expresión del deseo, el placer y la intimidad corporal desde una perspectiva integral. Abarca el auto(conocimiento), la aceptación de la propia identidad, el respeto por los ritmos personales y la vivencia libre de culpas o mandatos restrictivos."
            },
            {
                "key": "salud_fisica",
                "nombre": "Salud física",
                "icono": "🩺",
                "color": "#14b8a6",
                "definicion": "El cuidado, el bienestar y el funcionamiento integral del cuerpo. Abarca los hábitos de autocuidado, la nutrición, el descanso, la actividad física, la prevención de enfermedades y la atención oportuna a los síntomas o malestares corporales."
            },
            {
                "key": "academica",
                "nombre": "Académica",
                "icono": "📖",
                "color": "#8b5cf6",
                "definicion": "El desempeño, el aprendizaje y el desarrollo en el ámbito educativo o de formación intelectual. Incluye la adquisición de nuevos conocimientos, la gestión del tiempo de estudio, el cumplimiento de metas académicas y la superación de retos cognitivos."
            }
        ],
        "default_content": {
            "centro_titulo": "Mis Áreas de Vida",
            "centro_reflexion": "",
            "areas": {
                "emociones": {"texto": "", "puntuacion": 7},
                "laboral": {"texto": "", "puntuacion": 7},
                "familiar": {"texto": "", "puntuacion": 7},
                "economia": {"texto": "", "puntuacion": 7},
                "proyectos_personales": {"texto": "", "puntuacion": 7},
                "pareja": {"texto": "", "puntuacion": 7},
                "social": {"texto": "", "puntuacion": 7},
                "sexualidad": {"texto": "", "puntuacion": 7},
                "salud_fisica": {"texto": "", "puntuacion": 7},
                "academica": {"texto": "", "puntuacion": 7}
            },
            "conclusion_general": ""
        }
    },
    {
        "id": "flujo_decisiones",
        "titulo": "Brújula de Toma de Decisiones",
        "subtitulo": "Diagrama de flujo interactivo para pasar del bloqueo a una decisión clara y consciente.",
        "descripcion": "Guía paso a paso: define el problema, filtra si es emergencia, evalúa la regla de las 24 horas y elige conscientemente entre las 4 opciones (cambiar la situación, buscar calma, aceptar por ahora o reconocer si te estás quedando en la queja).",
        "icono": "🧭",
        "categoria": "Toma de Decisiones",
        "tiempo_estimado": "10-15 min",
        "color": "#0d9488",
        "color_bg": "#ccfbf1",
        "default_content": {
            "problema": "",
            "nivel_malestar": 5,
            "es_emergencia": "",
            "plan_emergencia": "",
            "puede_en_24h": "",
            "acciones_24h": [
                {"texto": "", "cuando": "", "hecho": False}
            ],
            "necesita_algo_previo": "",
            "paso_preparatorio": "",
            "cuando_preparatorio": "",
            "opcion_elegida": "",
            "que_hara_opcion": "",
            "nota_final": ""
        }
    },
    {
        "id": "termometro_emocional",
        "titulo": "Termómetro Emocional",
        "subtitulo": "Mapa visual de intensidad emocional: señales primarias, secundarias y punto de no retorno.",
        "descripcion": "Selecciona una emoción y registra sus síntomas, activaciones conductuales y estrategias de manejo desde la zona amarilla (manejable), pasando por naranja (alerta), hasta rojo (punto de no retorno).",
        "icono": "🌡️",
        "categoria": "Regulación Emocional",
        "tiempo_estimado": "10-15 min",
        "color": "#ea580c",
        "color_bg": "#ffedd5",
        "default_content": {
            "emocion": "Ira / Rabia",
            "emocion_personalizada": "",
            "rojo": {
                "signos": [""],
                "que_hacer": ""
            },
            "naranja": {
                "signos": [""],
                "que_hacer": ""
            },
            "amarillo": {
                "signos": [""],
                "que_hacer": ""
            },
            "nota_final": ""
        }
    }
]

def ensure_recursos_tables(cursor):
    """Crea las tablas necesarias para el módulo de recursos si no existen."""
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS paciente_recursos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                psicologo_id INTEGER NOT NULL,
                paciente_id INTEGER NOT NULL,
                recurso_tipo TEXT NOT NULL,
                titulo TEXT NOT NULL,
                contenido_json TEXT NOT NULL,
                estado TEXT DEFAULT 'activo',
                token_compartido TEXT UNIQUE,
                ultima_edicion_por TEXT DEFAULT 'psicologo',
                fecha_ultima_edicion DATETIME DEFAULT CURRENT_TIMESTAMP,
                fecha_creacion DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (psicologo_id) REFERENCES usuarios(id) ON DELETE CASCADE,
                FOREIGN KEY (paciente_id) REFERENCES pacientes(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS paciente_recursos_historial (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recurso_id INTEGER NOT NULL,
                contenido_json TEXT NOT NULL,
                editado_por TEXT NOT NULL,
                fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (recurso_id) REFERENCES paciente_recursos(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS recurso_adjuntos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recurso_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                file_size INTEGER DEFAULT 0,
                mime_type TEXT DEFAULT '',
                subido_por TEXT DEFAULT 'psicologo',
                fecha_subida DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (recurso_id) REFERENCES paciente_recursos(id) ON DELETE CASCADE
            )
        """)
        # Índice para búsquedas rápidas por paciente
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_recursos_paciente ON paciente_recursos(paciente_id, estado)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_recursos_psicologo ON paciente_recursos(psicologo_id)")
    except Exception as _e:
        print("Error en ensure_recursos_tables:", _e)

# =========================================================================
# ENDPOINTS DE CATÁLOGO Y ASIGNACIÓN
# =========================================================================

@recursos_bp.route('/api/recursos/activas', methods=['GET'])
@login_required
@psychologist_required
def get_pizarras_activas():
    """Retorna todas las pizarras activas del terapeuta ordenadas por fecha_ultima_edicion DESC con paginación de 5 en 5."""
    user_id = session.get('user_id')
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 5, type=int)
    if page < 1:
        page = 1
    if limit < 1 or limit > 50:
        limit = 5

    offset = (page - 1) * limit

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT COUNT(*) as total
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        WHERE r.psicologo_id = ?
    """, (user_id,))
    total_row = cursor.fetchone()
    total = total_row['total'] if total_row else 0

    cursor.execute("""
        SELECT r.*, p.nombres, p.apellidos, p.email, p.telefono, p.cedula
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        WHERE r.psicologo_id = ?
        ORDER BY r.fecha_ultima_edicion DESC
        LIMIT ? OFFSET ?
    """, (user_id, limit, offset))

    rows = cursor.fetchall()

    # Plantilla de WhatsApp para recursos / pizarras
    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_pizarra_{user_id}",))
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

    from routes_herramientas import get_public_base_url, clean_phone_number
    import urllib.parse
    host_url = get_public_base_url()

    result = []
    for row in rows:
        d = dict(row)
        try:
            d['contenido'] = json.loads(d['contenido_json'])
        except Exception:
            d['contenido'] = {}
        if not d.get('token_compartido'):
            d['token_compartido'] = uuid.uuid4().hex
            cursor.execute("UPDATE paciente_recursos SET token_compartido = ? WHERE id = ?", (d['token_compartido'], d['id']))
            db.commit()
        meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
        d['meta'] = meta

        direct_link = f"{host_url}/pizarra/compartida/{d['token_compartido']}"
        first_name = (d.get('nombres') or '').strip().split()[0] if d.get('nombres') else 'Consultante'
        titulo = d.get('titulo') or (meta['titulo'] if meta and 'titulo' in meta else 'Pizarra de Trabajo')
        msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{titulo}', titulo).replace('{link}', direct_link)
        clean_phone = clean_phone_number(d.get('telefono') or '')
        d['link_compartido'] = direct_link
        d['wa_message'] = msg_wa
        d['wa_url'] = f"https://wa.me/{clean_phone}?text={urllib.parse.quote(msg_wa)}" if clean_phone else f"https://api.whatsapp.com/send?text={urllib.parse.quote(msg_wa)}"

        result.append(d)

    total_pages = (total + limit - 1) // limit if total > 0 else 1

    return jsonify({
        'pizarras': result,
        'total': total,
        'page': page,
        'limit': limit,
        'total_pages': total_pages
    })

@recursos_bp.route('/api/recursos/catalogo', methods=['GET'])
@login_required
def get_catalogo():
    """Retorna la lista de recursos disponibles en el sistema."""
    return jsonify(RECURSOS_CATALOGO)

@recursos_bp.route('/api/recursos/paciente/<int:paciente_id>', methods=['GET'])
@login_required
def get_recursos_paciente(paciente_id):
    """Retorna todos los recursos creados/asignados a un paciente."""
    user_id = session.get('user_id')
    patient_id = session.get('patient_id')
    
    # Validar acceso
    if patient_id and patient_id != paciente_id:
        return jsonify({'error': 'No autorizado para ver recursos de otro consultante.'}), 403

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    if user_id:
        # Psicólogo / Admin
        cursor.execute("""
            SELECT r.*, p.nombres, p.apellidos, p.email, p.telefono
            FROM paciente_recursos r
            JOIN pacientes p ON r.paciente_id = p.id
            WHERE r.paciente_id = ? AND r.psicologo_id = ?
            ORDER BY r.fecha_ultima_edicion DESC
        """, (paciente_id, user_id))
    else:
        # Paciente autenticado
        cursor.execute("""
            SELECT r.*, u.nombres as psico_nombres, u.apellidos as psico_apellidos
            FROM paciente_recursos r
            JOIN usuarios u ON r.psicologo_id = u.id
            WHERE r.paciente_id = ?
            ORDER BY r.fecha_ultima_edicion DESC
        """, (paciente_id,))

    rows = cursor.fetchall()
    result = []

    # Plantilla de WhatsApp para recursos / pizarras
    psi_id = user_id or 1
    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_pizarra_{psi_id}",))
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

    from routes_herramientas import get_public_base_url, clean_phone_number
    import urllib.parse
    host_url = get_public_base_url()

    for row in rows:
        d = dict(row)
        try:
            d['contenido'] = json.loads(d['contenido_json'])
        except Exception:
            d['contenido'] = {}
        if not d.get('token_compartido'):
            d['token_compartido'] = uuid.uuid4().hex
            cursor.execute("UPDATE paciente_recursos SET token_compartido = ? WHERE id = ?", (d['token_compartido'], d['id']))
            db.commit()
        # Metadata del tipo de recurso
        meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
        d['meta'] = meta

        # Enlace y WhatsApp precalculado
        direct_link = f"{host_url}/pizarra/compartida/{d['token_compartido']}"
        first_name = (d.get('nombres') or '').strip().split()[0] if d.get('nombres') else 'Consultante'
        titulo = d.get('titulo') or (meta['titulo'] if meta and 'titulo' in meta else 'Pizarra de Trabajo')
        msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{titulo}', titulo).replace('{link}', direct_link)
        clean_phone = clean_phone_number(d.get('telefono') or '')
        d['link_compartido'] = direct_link
        d['wa_message'] = msg_wa
        d['wa_url'] = f"https://wa.me/{clean_phone}?text={urllib.parse.quote(msg_wa)}" if clean_phone else f"https://api.whatsapp.com/send?text={urllib.parse.quote(msg_wa)}"

        result.append(d)

    return jsonify(result)

@recursos_bp.route('/api/patient/recursos', methods=['GET'])
@login_required
def get_patient_portal_recursos():
    """Endpoint simplificado para que el paciente obtenga sus recursos asignados desde su portal."""
    patient_id = session.get('patient_id')
    if not patient_id:
        return jsonify({'error': 'Sesión de paciente no encontrada.'}), 401

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT r.*, u.nombres as psico_nombres, u.apellidos as psico_apellidos
        FROM paciente_recursos r
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.paciente_id = ? AND r.estado = 'activo'
        ORDER BY r.fecha_ultima_edicion DESC
    """, (patient_id,))

    rows = cursor.fetchall()
    result = []
    for row in rows:
        d = dict(row)
        try:
            d['contenido'] = json.loads(d['contenido_json'])
        except Exception:
            d['contenido'] = {}
        meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
        d['meta'] = meta
        result.append(d)

    return jsonify(result)

@recursos_bp.route('/api/recursos/asignar', methods=['POST'])
@psychologist_required
def asignar_recurso():
    """Crea una nueva pizarra de recurso para un paciente registrado."""
    user_id = session.get('user_id')
    data = request.json or {}

    paciente_id = data.get('paciente_id')
    recurso_tipo = data.get('recurso_tipo')
    titulo = data.get('titulo', '').strip()
    contenido_inicial = data.get('contenido')

    if not paciente_id or not recurso_tipo:
        return jsonify({'error': 'paciente_id y recurso_tipo son requeridos.'}), 400

    meta = next((r for r in RECURSOS_CATALOGO if r['id'] == recurso_tipo), None)
    if not meta:
        return jsonify({'error': 'Tipo de recurso no válido.'}), 400

    if not titulo:
        titulo = f"{meta['titulo']} - {datetime.now().strftime('%d/%m/%Y')}"

    if not contenido_inicial:
        contenido_inicial = meta.get('default_content', {})

    token_compartido = uuid.uuid4().hex

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    # Validar que el paciente pertenece al psicólogo o es admin
    cursor.execute("SELECT id, nombres, apellidos, telefono FROM pacientes WHERE id = ? AND psicologo_id = ?", (paciente_id, user_id))
    pac = cursor.fetchone()
    if not pac and session.get('role') != 'admin':
        return jsonify({'error': 'El paciente no pertenece a tu lista de consultantes registrados.'}), 403

    cursor.execute("""
        INSERT INTO paciente_recursos 
        (psicologo_id, paciente_id, recurso_tipo, titulo, contenido_json, estado, token_compartido, ultima_edicion_por)
        VALUES (?, ?, ?, ?, ?, 'activo', ?, 'psicologo')
    """, (user_id, paciente_id, recurso_tipo, titulo, json.dumps(contenido_inicial, ensure_ascii=False), token_compartido))
    
    recurso_id = cursor.lastrowid

    # Guardar snapshot inicial en historial
    cursor.execute("""
        INSERT INTO paciente_recursos_historial (recurso_id, contenido_json, editado_por)
        VALUES (?, ?, 'psicologo')
    """, (recurso_id, json.dumps(contenido_inicial, ensure_ascii=False)))

    db.commit()

    

    # Disparar notificacion push y en campanita del paciente
    try:
        from app import notify_patient_firebase, send_webpush_notification
        from routes_herramientas import get_public_base_url
        host_url = get_public_base_url()
        recurso_link = f"{host_url}/pizarra/compartida/{token_compartido}"
        
        notify_patient_firebase(
            paciente_id,
            "📋 Nuevo Recurso Asignado",
            f"Tu psicólogo te ha asignado el recurso interactivo: '{titulo}'.",
            link=recurso_link,
            icon="📋"
        )
        send_webpush_notification(
            patient_id=paciente_id,
            title="📋 Nuevo Recurso Asignado",
            body=f"Tu psicólogo te ha asignado el recurso: '{titulo}'.",
            url=recurso_link
        )
    except Exception as _re_err:
        print("Aviso al notificar recurso asignado:", _re_err)

    return jsonify({
        'success': True,
        'recurso_id': recurso_id,
        'titulo': titulo,
        'token_compartido': token_compartido,
        'recurso_tipo': recurso_tipo
    }), 201

# =========================================================================
# ENDPOINTS DE PIZARRA INTERACTIVA (EDICIÓN Y SINCRONIZACIÓN EN VIVO)
# =========================================================================

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>', methods=['GET'])
@login_required
def get_pizarra(recurso_id):
    """Obtiene los datos completos de una pizarra de recurso."""
    user_id = session.get('user_id')
    patient_id = session.get('patient_id')

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT r.*, 
               p.nombres as pac_nombres, p.apellidos as pac_apellidos, p.email as pac_email, p.telefono as pac_telefono,
               u.nombres as psi_nombres, u.apellidos as psi_apellidos, u.nomenclatura as psi_nom
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.id = ?
    """, (recurso_id,))
    row = cursor.fetchone()

    if not row:
        return jsonify({'error': 'Recurso no encontrado.'}), 404

    d = dict(row)

    # Validar permisos
    if patient_id and d['paciente_id'] != patient_id:
        return jsonify({'error': 'No tienes permiso para acceder a esta pizarra.'}), 403
    if user_id and d['psicologo_id'] != user_id and session.get('role') != 'admin':
        return jsonify({'error': 'No tienes permiso para acceder a esta pizarra.'}), 403

    try:
        d['contenido'] = json.loads(d['contenido_json'])
    except Exception:
        d['contenido'] = {}

    if not d.get('token_compartido'):
        d['token_compartido'] = uuid.uuid4().hex
        cursor.execute("UPDATE paciente_recursos SET token_compartido = ? WHERE id = ?", (d['token_compartido'], recurso_id))
        db.commit()

    meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
    d['meta'] = meta

    # Preparar mensaje WhatsApp con plantilla personalizada
    psi_id = d.get('psicologo_id') or user_id or 1
    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_pizarra_{psi_id}",))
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
    first_name = (d.get('pac_nombres') or '').strip().split()[0] if d.get('pac_nombres') else 'Consultante'
    titulo = d.get('titulo') or (meta['titulo'] if meta else 'Pizarra de Trabajo')

    from routes_herramientas import get_public_base_url, clean_phone_number
    host_url = get_public_base_url()
    direct_link = f"{host_url}/pizarra/compartida/{d['token_compartido']}"

    msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{titulo}', titulo).replace('{link}', direct_link)
    clean_phone = clean_phone_number(d.get('pac_telefono') or '')
    import urllib.parse
    d['link_compartido'] = direct_link
    d['direct_link'] = direct_link
    d['link'] = direct_link
    d['wa_message'] = msg_wa
    d['wa_url'] = f"https://wa.me/{clean_phone}?text={urllib.parse.quote(msg_wa)}" if clean_phone else f"https://api.whatsapp.com/send?text={urllib.parse.quote(msg_wa)}"

    return jsonify(d)

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>', methods=['PUT'])
@login_required
def update_pizarra(recurso_id):
    """
    Actualiza el contenido de una pizarra en tiempo real.
    Permite guardado tanto por el psicólogo como por el paciente.
    """
    user_id = session.get('user_id')
    patient_id = session.get('patient_id')
    data = request.json or {}

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("SELECT * FROM paciente_recursos WHERE id = ?", (recurso_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Recurso no encontrado.'}), 404

    r_dict = dict(row)
    editado_por = 'paciente' if patient_id else 'psicologo'

    if patient_id and r_dict['paciente_id'] != patient_id:
        return jsonify({'error': 'Acceso no autorizado.'}), 403
    if user_id and r_dict['psicologo_id'] != user_id and session.get('role') != 'admin':
        return jsonify({'error': 'Acceso no autorizado.'}), 403

    nuevo_contenido = data.get('contenido', {})
    nuevo_titulo = data.get('titulo', r_dict['titulo']).strip() or r_dict['titulo']
    nuevo_estado = data.get('estado', r_dict['estado'])

    contenido_str = json.dumps(nuevo_contenido, ensure_ascii=False)

    cursor.execute("""
        UPDATE paciente_recursos
        SET titulo = ?,
            contenido_json = ?,
            estado = ?,
            ultima_edicion_por = ?,
            fecha_ultima_edicion = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (nuevo_titulo, contenido_str, nuevo_estado, editado_por, recurso_id))

    # Guardar en historial de versiones si se solicita guardar versión o si no existe versión inicial
    crear_version = bool(data.get('crear_version') or data.get('guardar_version'))
    cursor.execute("SELECT COUNT(*) FROM paciente_recursos_historial WHERE recurso_id = ?", (recurso_id,))
    total_h = cursor.fetchone()[0] or 0

    if crear_version or total_h == 0:
        cursor.execute("""
            INSERT INTO paciente_recursos_historial (recurso_id, contenido_json, editado_por)
            VALUES (?, ?, ?)
        """, (recurso_id, contenido_str, editado_por))

    db.commit()

    # Si fue editada/respondida por el psicólogo, notificar al consultante en tiempo real y push
    if editado_por == 'psicologo' and r_dict.get('paciente_id'):
        try:
            from app import notify_patient
            pizarra_url = f"/pizarra/compartida/{r_dict['token_compartido']}"
            notify_patient(
                patient_id=r_dict['paciente_id'],
                titulo="✏️ Pizarra Terapéutica Actualizada",
                mensaje=f"Tu terapeuta ha respondido o actualizado tu pizarra: '{nuevo_titulo}'.",
                link=pizarra_url,
                icon="✏️",
                tipo="pizarra"
            )
        except Exception as _e_notif_pizarra:
            print("Error al notificar al consultante sobre pizarra actualizada:", _e_notif_pizarra)

    return jsonify({
        'success': True,
        'recurso_id': recurso_id,
        'ultima_edicion_por': editado_por,
        'fecha_ultima_edicion': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    })

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>/historial', methods=['GET'])
@login_required
def get_historial(recurso_id):
    """Retorna las versiones guardadas de la pizarra."""
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT h.*
        FROM paciente_recursos_historial h
        JOIN paciente_recursos r ON h.recurso_id = r.id
        WHERE h.recurso_id = ?
        ORDER BY h.fecha_registro DESC
        LIMIT 30
    """, (recurso_id,))
    rows = cursor.fetchall()

    result = []
    for row in rows:
        d = dict(row)
        try:
            d['contenido'] = json.loads(d['contenido_json'])
        except Exception:
            d['contenido'] = {}
        result.append(d)

    return jsonify(result)

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>', methods=['DELETE'])
@psychologist_required
def delete_recurso(recurso_id):
    """Archiva o elimina una pizarra de recurso."""
    user_id = session.get('user_id')
    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT psicologo_id FROM paciente_recursos WHERE id = ?", (recurso_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Recurso no encontrado.'}), 404
    if row['psicologo_id'] != user_id and session.get('role') != 'admin':
        return jsonify({'error': 'No autorizado.'}), 403

    cursor.execute("DELETE FROM paciente_recursos WHERE id = ?", (recurso_id,))
    db.commit()
    return jsonify({'success': 'Recurso eliminado correctamente.'})

# =========================================================================
# WHATSAPP Y ENCOLADO CRON DE PIZARRAS DE TRABAJO
# =========================================================================

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>/enviar-whatsapp', methods=['POST'])
@psychologist_required
def enviar_recurso_whatsapp(recurso_id):
    """
    Envía o programa el enlace directo a la pizarra colaborativa por WhatsApp:
    - modo 'inmediato': despacha al instante a través del microservicio WhatsApp / Bot.
    - modo 'cron': agenda en cola_recordatorios_herramientas para que el cron job lo envíe a la hora indicada.
    """
    user_id = session.get('user_id')
    data = request.json or {}
    modo = data.get('modo', 'inmediato')
    hora = (data.get('hora') or '20:00').strip()
    fecha_prog = data.get('fecha') or datetime.now().strftime("%Y-%m-%d")

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT r.*, 
               p.nombres as pac_nombres, p.apellidos as pac_apellidos, p.telefono as pac_telefono,
               u.nombres as psi_nombres, u.apellidos as psi_apellidos
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.id = ?
    """, (recurso_id,))
    row = cursor.fetchone()

    if not row:
        return jsonify({'error': 'Recurso o pizarra no encontrada.'}), 404

    d = dict(row)
    if d['psicologo_id'] != user_id and session.get('role') != 'admin':
        return jsonify({'error': 'No autorizado para gestionar este recurso.'}), 403

    phone = d.get('pac_telefono')
    if not phone or not str(phone).strip():
        return jsonify({'error': 'El consultante no tiene un número de teléfono registrado en su ficha.'}), 400

    token = d.get('token_compartido')
    if not token:
        token = uuid.uuid4().hex
        cursor.execute("UPDATE paciente_recursos SET token_compartido = ? WHERE id = ?", (token, recurso_id))
        db.commit()

    from routes_herramientas import get_public_base_url, clean_phone_number
    host_url = get_public_base_url()
    direct_link = f"{host_url}/pizarra/compartida/{token}"

    first_name = (d.get('pac_nombres') or '').strip().split()[0] if d.get('pac_nombres') else 'Consultante'
    titulo = d.get('titulo') or 'Pizarra de Trabajo'

    cursor.execute("SELECT valor FROM configuracion WHERE clave = ?", (f"msg_pizarra_{user_id}",))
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
    msg_wa = raw_tmpl.replace('{nombre}', first_name).replace('{titulo}', titulo).replace('{link}', direct_link)

    clean_phone = clean_phone_number(phone)

    has_app = False
    try:
        from app import patient_has_active_app
        has_app = patient_has_active_app(d['paciente_id'], db)
    except Exception as _app_err:
        print("[WARN] Error verificando app paciente en pizarra:", _app_err)

    if modo == 'inmediato':
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        today_str = datetime.now().strftime("%Y-%m-%d")

        if has_app:
            # Enviar directamente por Notificacion Push de la app y omitir WhatsApp
            try:
                from app import send_webpush_notification, notify_patient_firebase
                notify_patient_firebase(
                    d['paciente_id'],
                    f"ðŸŽ¨ Pizarra TerapÃ©utica: {titulo}",
                    f"Hola {first_name}, tu psicÃ³logo te ha compartido una nueva pizarra de trabajo.",
                    link=direct_link,
                    icon="ðŸŽ¨"
                )
                send_webpush_notification(
                    patient_id=d['paciente_id'],
                    title=f"ðŸŽ¨ Pizarra: {titulo}",
                    body=f"Hola {first_name}, tu psicÃ³logo te ha compartido una pizarra de trabajo.",
                    url=direct_link
                )
            except Exception as _ex_push:
                print("[WARN] Error notificando push pizarra:", _ex_push)

            cursor.execute("""
                INSERT INTO cola_recordatorios_herramientas (
                    psicologo_id, paciente_id, herramienta_tipo, fecha_programada, hora_programada, estado, enviado, fecha_envio, token_id
                ) VALUES (?, ?, ?, ?, ?, 'enviado_app', 1, ?, ?)
                ON CONFLICT(paciente_id, herramienta_tipo, fecha_programada) DO UPDATE SET
                    estado = 'enviado_app', enviado = 1, fecha_envio = ?, token_id = ?
            """, (user_id, d['paciente_id'], f"pizarra_{recurso_id}", today_str, now_str[11:16], now_str, recurso_id, now_str, recurso_id))
            db.commit()

            return jsonify({
                'success': True,
                'modo': 'app_push',
                'paciente_tiene_app': True,
                'message': f'Pizarra notificada a la app de {first_name}. Se omitiÃ³ WhatsApp porque tiene la app instalada.',
                'link': direct_link
            })
        try:
            from routes_notificaciones import make_wa_http_request
            res = make_wa_http_request(
                'POST',
                '/send',
                json_data={'phone': clean_phone, 'text': msg_wa, 'user_id': user_id, 'linkPreview': False},
                timeout=15,
                user_id=user_id
            )
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            today_str = datetime.now().strftime("%Y-%m-%d")

            # Registrar en cola de recordatorios como enviado para historial y monitor
            cursor.execute("""
                INSERT INTO cola_recordatorios_herramientas (
                    psicologo_id, paciente_id, herramienta_tipo, fecha_programada, hora_programada, estado, enviado, fecha_envio, token_id
                ) VALUES (?, ?, ?, ?, ?, 'enviado', 1, ?, ?)
                ON CONFLICT(paciente_id, herramienta_tipo, fecha_programada) DO UPDATE SET
                    estado = 'enviado', enviado = 1, fecha_envio = ?, token_id = ?
            """, (user_id, d['paciente_id'], f"pizarra_{recurso_id}", today_str, now_str[11:16], now_str, recurso_id, now_str, recurso_id))
            db.commit()

            if res and res.status_code == 200:
                return jsonify({
                    'success': True,
                    'modo': 'inmediato',
                    'message': f'Pizarra enviada exitosamente por WhatsApp a {first_name}.',
                    'link': direct_link
                })
            else:
                cursor.execute("UPDATE cola_recordatorios_herramientas SET estado = 'error_envio', enviado = 0 WHERE paciente_id = ? AND herramienta_tipo = ? AND fecha_programada = ?", (d['paciente_id'], f"pizarra_{recurso_id}", today_str))
                db.commit()
                err_msg = 'Error al enviar por microservicio de WhatsApp'
                try: err_msg = res.json().get('error', res.text)
                except: pass
                return jsonify({'error': f'El bot de WhatsApp no pudo entregar el mensaje: {err_msg}'}), 502

        except Exception as ex_wa:
            return jsonify({'error': f'Error de conexión con WhatsApp: {str(ex_wa)}'}), 500

    elif modo == 'cron':
        try:
            cursor.execute("""
                INSERT INTO cola_recordatorios_herramientas (
                    psicologo_id, paciente_id, herramienta_tipo, fecha_programada, hora_programada, estado, enviado, pausado, token_id
                ) VALUES (?, ?, ?, ?, ?, 'programado', 0, 0, ?)
                ON CONFLICT(paciente_id, herramienta_tipo, fecha_programada) DO UPDATE SET
                    hora_programada = ?, estado = 'programado', enviado = 0, pausado = 0, token_id = ?
            """, (user_id, d['paciente_id'], f"pizarra_{recurso_id}", fecha_prog, hora, recurso_id, hora, recurso_id))
            db.commit()

            return jsonify({
                'success': True,
                'modo': 'cron',
                'message': f'Pizarra programada exitosamente en el cron job para enviarse a las {hora}.',
                'hora': hora,
                'fecha': fecha_prog,
                'link': direct_link
            })
        except Exception as ex_cron:
            return jsonify({'error': f'Error al agendar en la cola cron: {str(ex_cron)}'}), 500

    else:
        return jsonify({'error': 'Modo no válido. Debe ser "inmediato" o "cron".'}), 400

# =========================================================================
# VISTA PÚBLICA Y SINCRONIZACIÓN EN TIEMPO REAL (ACCESO CON TOKEN)
# =========================================================================

@recursos_bp.route('/pizarra/compartida/<token>', methods=['GET'])
def view_pizarra_compartida(token):
    """
    Permite al paciente acceder a su pizarra de trabajo interactivo colaborativo
    directamente desde el enlace recibido por WhatsApp (sin requerir login previo).
    """
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT r.*, 
               p.nombres as pac_nombres, p.apellidos as pac_apellidos, p.email as pac_email, p.telefono as pac_telefono,
               u.nombres as psi_nombres, u.apellidos as psi_apellidos, u.nomenclatura as psi_nom
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.token_compartido = ?
    """, (token,))
    row = cursor.fetchone()
    if not row:
        return render_template('portal_recurso_pizarra.html', error_msg="La pizarra solicitada no existe o el enlace es inválido.", pizarra={}, token=token, meta={}), 404

    d = dict(row)
    try:
        d['contenido'] = json.loads(d['contenido_json'])
    except Exception:
        d['contenido'] = {}

    meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
    d['meta'] = meta

    # Formateo limpio del título y metadatos para optimizar espacio en pantalla
    import re
    raw_titulo = d.get('titulo') or (meta['titulo'] if meta and 'titulo' in meta else 'Pizarra de Trabajo')
    clean_titulo = raw_titulo
    subtitulo_fecha = ''
    subtitulo_tag = ''
    
    # Extraer fecha final si existe (ej. " - 19/10/2026")
    date_match = re.search(r'\s*-\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*$', clean_titulo)
    if date_match:
        subtitulo_fecha = date_match.group(1)
        clean_titulo = clean_titulo[:date_match.start()].strip()
        
    # Extraer subtítulo entre paréntesis si existe (ej. "(Plan de Acción)")
    tag_match = re.search(r'\s*\((.*?)\)\s*$', clean_titulo)
    if tag_match:
        subtitulo_tag = tag_match.group(1)
        clean_titulo = clean_titulo[:tag_match.start()].strip()

    # Si no hubo fecha en el título pero el registro tiene fecha_creacion
    if not subtitulo_fecha and d.get('fecha_creacion'):
        try:
            fc = str(d['fecha_creacion'])[:10]
            dt_c = datetime.strptime(fc, '%Y-%m-%d')
            subtitulo_fecha = dt_c.strftime('%d/%m/%Y')
        except: pass

    # Nombre abreviado elegante del paciente (ej. Gabriel Rodríguez)
    pac_nom = (d.get('pac_nombres') or '').strip()
    pac_ape = (d.get('pac_apellidos') or '').strip()
    p_nom1 = pac_nom.split()[0] if pac_nom else ''
    p_ape1 = pac_ape.split()[0] if pac_ape else ''
    short_pac = f"{p_nom1} {p_ape1}".strip() or pac_nom or 'Consultante'

    d['display_titulo'] = clean_titulo
    d['subtitulo_tag'] = subtitulo_tag
    d['subtitulo_fecha'] = subtitulo_fecha
    d['short_pac_name'] = short_pac

    return render_template('portal_recurso_pizarra.html', pizarra=d, token=token, meta=meta)


@recursos_bp.route('/api/recursos/compartido/<token>', methods=['GET'])
def api_get_pizarra_compartida(token):
    """Retorna los datos de la pizarra vía token para sincronización colaborativa."""
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT r.*, 
               p.nombres as pac_nombres, p.apellidos as pac_apellidos,
               u.nombres as psi_nombres, u.apellidos as psi_apellidos
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.token_compartido = ?
    """, (token,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pizarra no encontrada.'}), 404

    d = dict(row)
    try:
        d['contenido'] = json.loads(d['contenido_json'])
    except Exception:
        d['contenido'] = {}

    meta = next((r for r in RECURSOS_CATALOGO if r['id'] == d['recurso_tipo']), None)
    d['meta'] = meta
    return jsonify(d)


@recursos_bp.route('/api/recursos/compartido/<token>', methods=['PUT'])
def api_update_pizarra_compartida(token):
    """Guarda las modificaciones realizadas por el consultante desde su enlace público."""
    data = request.json or {}
    nuevo_contenido = data.get('contenido')
    if nuevo_contenido is None:
        return jsonify({'error': 'Contenido requerido.'}), 400

    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("""
        SELECT pr.id, pr.psicologo_id, pr.paciente_id, pr.titulo, p.nombres, p.apellidos
        FROM paciente_recursos pr
        LEFT JOIN pacientes p ON pr.paciente_id = p.id
        WHERE pr.token_compartido = ?
    """, (token,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pizarra no encontrada.'}), 404

    recurso_id = row['id']
    psic_id = row['psicologo_id'] or 1
    pac_nombre = f"{row['nombres'] or ''} {row['apellidos'] or ''}".strip() or 'Consultante'
    rec_titulo = row['titulo'] or 'Recurso Terapéutico'
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    cursor.execute("""
        UPDATE paciente_recursos
        SET contenido_json = ?,
            ultima_edicion_por = 'paciente',
            fecha_ultima_edicion = ?
        WHERE id = ?
    """, (json.dumps(nuevo_contenido, ensure_ascii=False), now_str, recurso_id))

    # Guardar en historial si el consultante solicita explícitamente guardar versión o si aún no hay historial
    crear_version = bool(data.get('crear_version') or data.get('guardar_version'))
    cursor.execute("SELECT COUNT(*) FROM paciente_recursos_historial WHERE recurso_id = ?", (recurso_id,))
    total_h = cursor.fetchone()[0] or 0

    if crear_version or total_h == 0:
        cursor.execute("""
            INSERT INTO paciente_recursos_historial (recurso_id, contenido_json, editado_por)
            VALUES (?, ?, 'paciente')
        """, (recurso_id, json.dumps(nuevo_contenido, ensure_ascii=False)))

    # Notificar al terapeuta cuando el consultante actualiza su recurso (con antispam de 10 min)
    try:
        link_rec = f"recurso:{recurso_id}"
        cursor.execute("""
            SELECT id, fecha FROM notificaciones
            WHERE user_id = ? AND link = ? AND leida = 0
            ORDER BY id DESC LIMIT 1
        """, (psic_id, link_rec))
        existing_n = cursor.fetchone()
        should_insert = True
        if existing_n and not crear_version:
            try:
                prev_dt = datetime.strptime(existing_n['fecha'], '%Y-%m-%d %H:%M:%S')
                if (datetime.now() - prev_dt).total_seconds() < 600:
                    cursor.execute("UPDATE notificaciones SET fecha = ? WHERE id = ?", (now_str, existing_n['id']))
                    should_insert = False
            except Exception:
                pass
        if should_insert:
            n_title = "🧩 Recurso Terapéutico Actualizado"
            n_msg = f"{pac_nombre} actualizó su recurso \"{rec_titulo}\"."
            cursor.execute("""
                INSERT INTO notificaciones (user_id, tipo, titulo, mensaje, fecha, leida, link)
                VALUES (?, 'recurso_terapeutico', ?, ?, ?, 0, ?)
            """, (psic_id, n_title, n_msg, now_str, link_rec))
            try:
                import threading
                from app import send_webpush_notification
                threading.Thread(
                    target=send_webpush_notification,
                    kwargs=dict(user_id=psic_id, title=n_title, body=n_msg, url="/#recursos"),
                    daemon=True
                ).start()
            except Exception:
                pass
    except Exception as _nr_ex:
        print("Aviso al notificar actualización de recurso:", _nr_ex)

    db.commit()

    return jsonify({
        'success': True,
        'fecha_ultima_edicion': now_str,
        'ultima_edicion_por': 'paciente',
        'version_guardada': crear_version or total_h == 0
    })


@recursos_bp.route('/api/recursos/compartido/<token>/historial', methods=['GET'])
def get_historial_compartido(token):
    """Retorna las versiones históricas registradas de la pizarra compartida para el consultante."""
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)

    cursor.execute("SELECT id FROM paciente_recursos WHERE token_compartido = ?", (token,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pizarra no encontrada.'}), 404

    recurso_id = row['id']
    cursor.execute("""
        SELECT h.*
        FROM paciente_recursos_historial h
        WHERE h.recurso_id = ?
        ORDER BY h.fecha_registro DESC
        LIMIT 50
    """, (recurso_id,))
    rows = cursor.fetchall()

    result = []
    for r in rows:
        d = dict(r)
        try:
            d['contenido'] = json.loads(d['contenido_json'])
        except Exception:
            d['contenido'] = {}
        result.append(d)
    return jsonify(result)


@recursos_bp.route('/pizarra/compartida/<token>/export-word', methods=['GET'])
def export_word_compartida(token):
    """Permite al consultante descargar su documento Word (.docx) directamente desde el enlace compartido."""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id FROM paciente_recursos WHERE token_compartido = ?", (token,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Pizarra no encontrada.'}), 404
    return _generate_word_file(row['id'])

# =========================================================================
# EXPORTACIÓN A WORD (.DOCX)
# =========================================================================

@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>/export-word', methods=['GET'])
@login_required
def export_word(recurso_id):
    """Genera y descarga un archivo .docx formateado con los datos de la pizarra."""
    return _generate_word_file(recurso_id)

def _generate_word_file(recurso_id):
    import docx
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT

    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT r.*, 
               p.nombres as pac_nombres, p.apellidos as pac_apellidos, p.cedula as pac_cedula,
               u.nombres as psi_nombres, u.apellidos as psi_apellidos, u.nomenclatura as psi_nom
        FROM paciente_recursos r
        JOIN pacientes p ON r.paciente_id = p.id
        JOIN usuarios u ON r.psicologo_id = u.id
        WHERE r.id = ?
    """, (recurso_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Recurso no encontrado.'}), 404

    d = dict(row)
    try:
        content = json.loads(d['contenido_json'])
    except Exception:
        content = {}

    doc = docx.Document()

    # Configuración de márgenes
    sections = doc.sections
    for section in sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.8)
        section.right_margin = Inches(0.8)

    # Encabezado institucional
    p_header = doc.add_paragraph()
    p_header.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_inst = p_header.add_run("ESPACIO TERAPÉUTICO | CONSULTORIO CLÍNICO\n")
    run_inst.font.name = "Arial"
    run_inst.font.size = Pt(11)
    run_inst.font.bold = True
    run_inst.font.color.rgb = RGBColor(112, 46, 94)

    run_title = p_header.add_run(d['titulo'].upper())
    run_title.font.name = "Arial"
    run_title.font.size = Pt(14)
    run_title.font.bold = True
    run_title.font.color.rgb = RGBColor(30, 41, 59)

    # Ficha técnica
    doc.add_paragraph()
    tbl_info = doc.add_table(rows=2, cols=2)
    tbl_info.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_info.autofit = True

    r0c0 = tbl_info.cell(0, 0).paragraphs[0]
    r0c0.add_run("Consultante: ").bold = True
    r0c0.add_run(f"{d['pac_nombres']} {d['pac_apellidos']}")

    r0c1 = tbl_info.cell(0, 1).paragraphs[0]
    r0c1.add_run("Terapeuta: ").bold = True
    r0c1.add_run(f"{d.get('psi_nom', 'Psic.')} {d['psi_nombres']} {d['psi_apellidos']}")

    r1c0 = tbl_info.cell(1, 0).paragraphs[0]
    r1c0.add_run("Fecha de emisión: ").bold = True
    r1c0.add_run(datetime.now().strftime('%d/%m/%Y'))

    r1c1 = tbl_info.cell(1, 1).paragraphs[0]
    r1c1.add_run("Última actualización: ").bold = True
    r1c1.add_run(str(d.get('fecha_ultima_edicion', ''))[:16])

    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    # Generación específica por tipo de recurso
    rtype = d['recurso_tipo']

    if rtype == 'pros_contras':
        alt_a = content.get('alternativa_a', 'Alternativa A')
        alt_b = content.get('alternativa_b', 'Alternativa B')

        p_desc = doc.add_paragraph()
        p_desc.add_run("Evaluación Cuantitativa Ponderada (Puntuación de 1 a 5 por impacto):\n").bold = True
        p_desc.add_run("Balance final = Suma de Pros - Suma de Contras.")

        tbl = doc.add_table(rows=1, cols=4)
        tbl.style = 'Table Grid'
        hdr_cells = tbl.rows[0].cells
        hdr_cells[0].paragraphs[0].add_run(f"PROS: {alt_a}").bold = True
        hdr_cells[1].paragraphs[0].add_run("Pts").bold = True
        hdr_cells[2].paragraphs[0].add_run(f"PROS: {alt_b}").bold = True
        hdr_cells[3].paragraphs[0].add_run("Pts").bold = True

        pros_a = content.get('pros_a', [])
        pros_b = content.get('pros_b', [])
        max_pros = max(len(pros_a), len(pros_b), 1)

        sum_pa = 0
        sum_pb = 0
        for i in range(max_pros):
            row_cells = tbl.add_row().cells
            item_a = pros_a[i] if i < len(pros_a) else {"texto": "", "pts": 0}
            item_b = pros_b[i] if i < len(pros_b) else {"texto": "", "pts": 0}
            row_cells[0].paragraphs[0].add_run(str(item_a.get('texto', '')))
            row_cells[1].paragraphs[0].add_run(str(item_a.get('pts', 0)))
            row_cells[2].paragraphs[0].add_run(str(item_b.get('texto', '')))
            row_cells[3].paragraphs[0].add_run(str(item_b.get('pts', 0)))
            sum_pa += int(item_a.get('pts') or 0)
            sum_pb += int(item_b.get('pts') or 0)

        r_subp = tbl.add_row().cells
        r_subp[0].paragraphs[0].add_run("SUBTOTAL PROS").bold = True
        r_subp[1].paragraphs[0].add_run(str(sum_pa)).bold = True
        r_subp[2].paragraphs[0].add_run("SUBTOTAL PROS").bold = True
        r_subp[3].paragraphs[0].add_run(str(sum_pb)).bold = True

        # Contras
        r_sep = tbl.add_row().cells
        r_sep[0].paragraphs[0].add_run(f"CONTRAS: {alt_a}").bold = True
        r_sep[1].paragraphs[0].add_run("Pts").bold = True
        r_sep[2].paragraphs[0].add_run(f"CONTRAS: {alt_b}").bold = True
        r_sep[3].paragraphs[0].add_run("Pts").bold = True

        contras_a = content.get('contras_a', [])
        contras_b = content.get('contras_b', [])
        max_contras = max(len(contras_a), len(contras_b), 1)

        sum_ca = 0
        sum_cb = 0
        for i in range(max_contras):
            row_cells = tbl.add_row().cells
            item_a = contras_a[i] if i < len(contras_a) else {"texto": "", "pts": 0}
            item_b = contras_b[i] if i < len(contras_b) else {"texto": "", "pts": 0}
            row_cells[0].paragraphs[0].add_run(str(item_a.get('texto', '')))
            row_cells[1].paragraphs[0].add_run(str(item_a.get('pts', 0)))
            row_cells[2].paragraphs[0].add_run(str(item_b.get('texto', '')))
            row_cells[3].paragraphs[0].add_run(str(item_b.get('pts', 0)))
            sum_ca += int(item_a.get('pts') or 0)
            sum_cb += int(item_b.get('pts') or 0)

        r_subc = tbl.add_row().cells
        r_subc[0].paragraphs[0].add_run("SUBTOTAL CONTRAS").bold = True
        r_subc[1].paragraphs[0].add_run(str(sum_ca)).bold = True
        r_subc[2].paragraphs[0].add_run("SUBTOTAL CONTRAS").bold = True
        r_subc[3].paragraphs[0].add_run(str(sum_cb)).bold = True

        bal_a = sum_pa - sum_ca
        bal_b = sum_pb - sum_cb
        r_tot = tbl.add_row().cells
        r_tot[0].paragraphs[0].add_run("BALANCE TOTAL (Pros - Contras)").bold = True
        r_tot[1].paragraphs[0].add_run(f"{bal_a:+d}").bold = True
        r_tot[2].paragraphs[0].add_run("BALANCE TOTAL (Pros - Contras)").bold = True
        r_tot[3].paragraphs[0].add_run(f"{bal_b:+d}").bold = True

        if content.get('reflexion_emocional'):
            doc.add_paragraph()
            p_ref = doc.add_paragraph()
            p_ref.add_run("Reflexión y validación emocional:\n").bold = True
            p_ref.add_run(content['reflexion_emocional'])

        if content.get('decision_final'):
            p_dec = doc.add_paragraph()
            p_dec.add_run("Decisión o camino a seguir acordado:\n").bold = True
            p_dec.add_run(content['decision_final'])

    elif rtype == 'cuestionando_creencias':
        p_c = doc.add_paragraph()
        p_c.add_run("Creencia / Pensamiento Identificado:\n").bold = True
        p_c.add_run(f"\"{content.get('tipo_apertura', 'Yo creo que:')} {content.get('pensamiento_central', '')}\"")

        doc.add_paragraph()
        p_q = doc.add_paragraph()
        p_q.add_run("Cuestionamiento Socrático Profundo:\n").bold = True

        respuestas = content.get('respuestas', {})
        for q_id, r_text in respuestas.items():
            # Buscar texto de la pregunta
            meta_recurso = next((r for r in RECURSOS_CATALOGO if r['id'] == 'cuestionando_creencias'), {})
            banco = meta_recurso.get('preguntas_banco', [])
            item_b = next((b for b in banco if b['id'] == q_id), None)
            q_text = item_b['texto'] if item_b else q_id

            p_item = doc.add_paragraph()
            p_item.add_run(f"• {q_text}\n").bold = True
            p_item.add_run(f"Respuesta: {r_text}\n")

        if content.get('conclusion_realista'):
            doc.add_paragraph()
            p_conc = doc.add_paragraph()
            p_conc.add_run("Pensamiento Alternativo / Más Realista:\n").bold = True
            p_conc.add_run(content['conclusion_realista'])

    elif rtype == 'diversificando_pensamiento':
        p_c = doc.add_paragraph()
        p_c.add_run("Pensamiento o Situación Central:\n").bold = True
        p_c.add_run(content.get('pensamiento_central', ''))

        doc.add_paragraph()
        lentes = [
            ("Racional (Datos objetivos)", content.get('racional', '')),
            ("Emocional (Sentimientos sin juzgar)", content.get('emocional', '')),
            ("Crítico (Riesgos y cautela)", content.get('critico', '')),
            ("Optimista (Beneficios y viabilidad)", content.get('optimista', '')),
            ("Creativo (Soluciones alternativas)", content.get('creativo', '')),
            ("Organizado (Plan y enfoque)", content.get('organizado', ''))
        ]
        for title, val in lentes:
            p_l = doc.add_paragraph()
            p_l.add_run(f"[{title}]:\n").bold = True
            p_l.add_run(val if val else "Sin anotaciones.")

        if content.get('sintesis'):
            doc.add_paragraph()
            p_s = doc.add_paragraph()
            p_s.add_run("Síntesis Global:\n").bold = True
            p_s.add_run(content['sintesis'])

    elif rtype == 'pensamientos_negativos':
        p_m = doc.add_paragraph()
        p_m.add_run("Malestar / Idea que genera ansiedad:\n").bold = True
        p_m.add_run(content.get('malestar_actual', ''))

        doc.add_paragraph()
        tbl = doc.add_table(rows=1, cols=2)
        tbl.style = 'Table Grid'
        hdr = tbl.rows[0].cells
        hdr[0].paragraphs[0].add_run("SITUACIONES REALES\n(Hechos comprobables)").bold = True
        hdr[1].paragraphs[0].add_run("SITUACIONES IMAGINARIAS\n(Supuestos sin evidencia)").bold = True

        reales = content.get('situaciones_reales', [])
        imag = content.get('situaciones_imaginarias', [])
        max_rows = max(len(reales), len(imag), 1)
        for i in range(max_rows):
            rc = tbl.add_row().cells
            txt_r = reales[i] if i < len(reales) else ""
            txt_i = imag[i] if i < len(imag) else ""
            rc[0].paragraphs[0].add_run(f"• {txt_r}" if txt_r else "")
            rc[1].paragraphs[0].add_run(f"• {txt_i}" if txt_i else "")

        if content.get('conclusion_discriminativa'):
            doc.add_paragraph()
            p_cd = doc.add_paragraph()
            p_cd.add_run("Conclusión Discriminativa:\n").bold = True
            p_cd.add_run(content['conclusion_discriminativa'])

    elif rtype == 'segmentacion_objetivos':
        p_mg = doc.add_paragraph()
        p_mg.add_run("Meta Global del Consultante:\n").bold = True
        p_mg.add_run(content.get('meta_global', ''))

        doc.add_paragraph()
        niveles = [
            ("Metas a Corto Plazo (¿Qué puedo hacer hoy/esta semana?)", content.get('corto_plazo', {}).get('items', [])),
            ("Metas a Mediano Plazo (Recursos a conseguir)", content.get('mediano_plazo', {}).get('items', [])),
            ("Metas a Largo Plazo (Con los recursos ya adquiridos)", content.get('largo_plazo', {}).get('items', []))
        ]
        for tit, items in niveles:
            p_n = doc.add_paragraph()
            p_n.add_run(f"{tit}:\n").bold = True
            for it in items:
                if it:
                    p_n.add_run(f"  ✓ {it}\n")

    elif rtype == 'sobrepensamiento':
        fases = [
            ("1. Situación (Ideas dando vueltas en la cabeza)", content.get('situaciones_cabeza', '')),
            ("2. Limitaciones (Lo que escapa de mi control actual)", content.get('limitaciones', '')),
            ("3. Ventajas y Recursos (Fortalezas y apoyos presentes hoy)", content.get('ventajas_recursos', '')),
            ("4. Micro-acción Concreta para esta semana", content.get('accion_concreta_semana', ''))
        ]
        for f_tit, f_val in fases:
            p_f = doc.add_paragraph()
            p_f.add_run(f"{f_tit}:\n").bold = True
            p_f.add_run(f_val if f_val else "Sin registro.")
            doc.add_paragraph()

    elif rtype == 'areas_de_vida':
        meta_recurso = next((r for r in RECURSOS_CATALOGO if r['id'] == 'areas_de_vida'), {})
        areas_cfg = meta_recurso.get('areas', [])
        
        p_desc = doc.add_paragraph()
        p_desc.add_run("MAPA MENTAL DE ÁREAS DE VIDA\n").bold = True
        p_desc.add_run("Evaluación multidimensional de bienestar y satisfacción personal (Escala de 1 a 10).\n")
        
        centro_ref = content.get('centro_reflexion', '')
        if centro_ref:
            p_cen = doc.add_paragraph()
            p_cen.add_run("Propósito / Foco Central: ").bold = True
            p_cen.add_run(centro_ref + "\n")
            
        tbl = doc.add_table(rows=1, cols=4)
        tbl.style = 'Table Grid'
        hdr = tbl.rows[0].cells
        hdr[0].paragraphs[0].add_run("Área").bold = True
        hdr[1].paragraphs[0].add_run("Sat. (1-10)").bold = True
        hdr[2].paragraphs[0].add_run("Definición Clínica").bold = True
        hdr[3].paragraphs[0].add_run("Reflexiones / Metas").bold = True
        
        areas_dict = content.get('areas', {})
        for a in areas_cfg:
            k = a['key']
            val = areas_dict.get(k, {}) if isinstance(areas_dict.get(k), dict) else {"texto": str(areas_dict.get(k, "")), "puntuacion": "-"}
            row_c = tbl.add_row().cells
            row_c[0].paragraphs[0].add_run(f"{a['icono']} {a['nombre']}").bold = True
            row_c[1].paragraphs[0].add_run(str(val.get('puntuacion', '-')))
            row_c[2].paragraphs[0].add_run(a.get('definicion', ''))
            row_c[3].paragraphs[0].add_run(str(val.get('texto', '')))
            
        concl = content.get('conclusion_general', '')
        if concl:
            doc.add_paragraph()
            p_concl = doc.add_paragraph()
            p_concl.add_run("Compromiso y Conclusión Global:\n").bold = True
            p_concl.add_run(concl)

    elif rtype == 'flujo_decisiones':
        p_prob = doc.add_paragraph()
        p_prob.add_run("1. Problema o Decisión:\n").bold = True
        p_prob.add_run(content.get('problema') or "Sin definir.")
        p_mal = doc.add_paragraph()
        p_mal.add_run("Nivel de malestar / urgencia (1-10): ").bold = True
        p_mal.add_run(str(content.get('nivel_malestar', 5)) + " / 10")

        es_em = content.get('es_emergencia', '')
        p_em = doc.add_paragraph()
        p_em.add_run("2. ¿Es una emergencia real ahora mismo?: ").bold = True
        p_em.add_run("Sí, requiere atención inmediata" if es_em == 'si' else ("No, puede esperar" if es_em == 'no' else "Sin responder"))
        if es_em == 'si' and content.get('plan_emergencia'):
            p_pe = doc.add_paragraph()
            p_pe.add_run("   Paso inmediato de seguridad / calma: ").bold = True
            p_pe.add_run(content.get('plan_emergencia', ''))

        puede_24 = content.get('puede_en_24h', '')
        if puede_24:
            p_24 = doc.add_paragraph()
            p_24.add_run("3. ¿Puedo hacer algo concreto en las próximas 24 horas?: ").bold = True
            p_24.add_run("Sí" if puede_24 == 'si' else "No")

        if puede_24 == 'si':
            p_acc_hdr = doc.add_paragraph()
            p_acc_hdr.add_run("Opción 1: Cambiar la situación — ¡Hazlo!\n").bold = True
            acciones = content.get('acciones_24h') or []
            valid_acc = [a for a in acciones if isinstance(a, dict) and (a.get('texto') or '').strip()]
            if valid_acc:
                for a in valid_acc:
                    chk = "☑" if a.get('hecho') else "☐"
                    cuando = f" (Cuándo: {a.get('cuando')})" if (a.get('cuando') or '').strip() else ""
                    doc.add_paragraph(f"  {chk} {a.get('texto', '').strip()}{cuando}")
            else:
                doc.add_paragraph("  Sin acciones registradas aún.")

        elif puede_24 == 'no':
            nec_prev = content.get('necesita_algo_previo', '')
            p_np = doc.add_paragraph()
            p_np.add_run("4. ¿Hay algo que necesito conseguir, preguntar o cambiar primero?: ").bold = True
            p_np.add_run("Sí" if nec_prev == 'si' else ("No" if nec_prev == 'no' else "Sin responder"))

            if nec_prev == 'si':
                p_prep = doc.add_paragraph()
                p_prep.add_run("   Qué necesito conseguir o cambiar: ").bold = True
                p_prep.add_run(content.get('paso_preparatorio') or "Sin especificar.")
                if content.get('cuando_preparatorio'):
                    p_cp = doc.add_paragraph()
                    p_cp.add_run("   Cuándo y cómo daré ese paso: ").bold = True
                    p_cp.add_run(content.get('cuando_preparatorio'))

            elif nec_prev == 'no':
                p_pausa = doc.add_paragraph()
                p_pausa.add_run("Toma una pausa — Elección consciente:\n").bold = True
                opt_map = {
                    'opcion_1': 'Opción 1: Cambiar la situación — ¡Hazlo!',
                    'opcion_2': 'Opción 2: Buscar calma y cuidarte',
                    'opcion_3': 'Opción 3: Aceptar por ahora y soltar el control',
                    'opcion_4': 'Opción 4: No aceptar y quedarse en la queja'
                }
                opt_sel = content.get('opcion_elegida', '')
                p_pausa.add_run(f"   Opción seleccionada: {opt_map.get(opt_sel, 'Sin seleccionar')}\n")
                if content.get('que_hara_opcion'):
                    p_pausa.add_run("   ¿Qué haré exactamente?: ").bold = True
                    p_pausa.add_run(content.get('que_hara_opcion'))

        nota_f = content.get('nota_final', '')
        if nota_f:
            doc.add_paragraph()
            p_nf = doc.add_paragraph()
            p_nf.add_run("Reflexión o compromiso final:\n").bold = True
            p_nf.add_run(nota_f)

    elif rtype == 'termometro_emocional':
        emocion_sel = content.get('emocion', '')
        if emocion_sel == 'Otra':
            emocion_lbl = content.get('emocion_personalizada') or 'Emoción personalizada'
        else:
            emocion_lbl = emocion_sel or 'Sin seleccionar'

        p_em = doc.add_paragraph()
        p_em.add_run("Emoción trabajada: ").bold = True
        p_em.add_run(emocion_lbl)
        doc.add_paragraph()

        niveles_te = [
            ("🔴 ZONA ROJA — Punto de no retorno (puedo herir a otros o a mí mismo/a y no logro calmarme)", content.get('rojo', {})),
            ("🟠 ZONA NARANJA — Signos secundarios (se manifiestan hacia otros o son difíciles de gestionar)", content.get('naranja', {})),
            ("🟡 ZONA AMARILLA — Signos primarios (señales iniciales, fácilmente manejables)", content.get('amarillo', {}))
        ]
        for titulo_nv, nv_data in niveles_te:
            if not isinstance(nv_data, dict):
                nv_data = {}
            p_nv = doc.add_paragraph()
            p_nv.add_run(titulo_nv + "\n").bold = True
            signos = [s.strip() for s in (nv_data.get('signos') or []) if isinstance(s, str) and s.strip()]
            if signos:
                p_nv.add_run("Síntomas / activaciones conductuales:\n").italic = True
                for s in signos:
                    p_nv.add_run(f"  • {s}\n")
            else:
                p_nv.add_run("  Sin signos registrados.\n")
            que_hacer = (nv_data.get('que_hacer') or '').strip()
            p_nv.add_run("¿Qué puedo hacer en este nivel?: ").bold = True
            p_nv.add_run(que_hacer if que_hacer else "Sin definir.")
            doc.add_paragraph()

        nota_f = content.get('nota_final', '')
        if nota_f:
            p_nf = doc.add_paragraph()
            p_nf.add_run("Notas adicionales / Acuerdos:\n").bold = True
            p_nf.add_run(nota_f)

    # Guardar en memoria y enviar
    stream = io.BytesIO()
    doc.save(stream)
    stream.seek(0)

    filename = f"{rtype}_{d['pac_apellidos']}_{datetime.now().strftime('%Y%m%d')}.docx"
    return send_file(
        stream,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )


# =========================================================================
# ADJUNTOS DE ARCHIVOS Y LIBROS EN LA PIZARRA TERAPÉUTICA
# =========================================================================
def _get_recursos_uploads_dir():
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads', 'recursos_adjuntos')
    os.makedirs(base, exist_ok=True)
    return base


@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>/adjuntos', methods=['GET', 'POST'])
@login_required
def api_recurso_adjuntos(recurso_id):
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)
    user_id = session.get('user_id')
    role = (session.get('role') or '').lower()

    cursor.execute("SELECT id, psicologo_id FROM paciente_recursos WHERE id = ?", (recurso_id,))
    rec = cursor.fetchone()
    if not rec:
        return jsonify({'error': 'Recurso no encontrado.'}), 404
    if role not in ('superadmin', 'admin') and rec['psicologo_id'] != user_id:
        return jsonify({'error': 'No autorizado.'}), 403

    if request.method == 'GET':
        cursor.execute("""
            SELECT id, original_name, file_size, mime_type, subido_por, fecha_subida
            FROM recurso_adjuntos
            WHERE recurso_id = ?
            ORDER BY id DESC
        """, (recurso_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        return jsonify({'adjuntos': rows})

    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo.'}), 400
    f = request.files['file']
    if not f or not f.filename:
        return jsonify({'error': 'Archivo inválido.'}), 400

    from werkzeug.utils import secure_filename
    orig_name = f.filename.strip()
    safe_base = secure_filename(orig_name) or 'archivo'
    stored_name = f"{recurso_id}_{uuid.uuid4().hex[:10]}_{safe_base}"
    dest_path = os.path.join(_get_recursos_uploads_dir(), stored_name)
    f.save(dest_path)
    size_bytes = os.path.getsize(dest_path)
    if size_bytes > 25 * 1024 * 1024:
        try:
            os.remove(dest_path)
        except Exception:
            pass
        return jsonify({'error': 'El archivo excede el límite de 25 MB.'}), 400

    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute("""
        INSERT INTO recurso_adjuntos (recurso_id, filename, original_name, file_size, mime_type, subido_por, fecha_subida)
        VALUES (?, ?, ?, ?, ?, 'psicologo', ?)
    """, (recurso_id, stored_name, orig_name, size_bytes, f.mimetype or '', now_str))
    db.commit()
    return jsonify({
        'success': True,
        'adjunto': {
            'id': cursor.lastrowid,
            'original_name': orig_name,
            'file_size': size_bytes,
            'mime_type': f.mimetype or '',
            'subido_por': 'psicologo',
            'fecha_subida': now_str
        }
    })


@recursos_bp.route('/api/recursos/pizarra/<int:recurso_id>/adjuntos/<int:adj_id>', methods=['DELETE'])
@login_required
def api_delete_recurso_adjunto(recurso_id, adj_id):
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)
    user_id = session.get('user_id')
    role = (session.get('role') or '').lower()

    cursor.execute("""
        SELECT a.id, a.filename, r.psicologo_id
        FROM recurso_adjuntos a
        JOIN paciente_recursos r ON a.recurso_id = r.id
        WHERE a.id = ? AND a.recurso_id = ?
    """, (adj_id, recurso_id))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Adjunto no encontrado.'}), 404
    if role not in ('superadmin', 'admin') and row['psicologo_id'] != user_id:
        return jsonify({'error': 'No autorizado.'}), 403

    try:
        fpath = os.path.join(_get_recursos_uploads_dir(), row['filename'])
        if os.path.exists(fpath):
            os.remove(fpath)
    except Exception:
        pass
    cursor.execute("DELETE FROM recurso_adjuntos WHERE id = ?", (adj_id,))
    db.commit()
    return jsonify({'success': True})


@recursos_bp.route('/api/recursos/compartido/<token>/adjuntos', methods=['GET'])
def api_recurso_compartido_adjuntos(token):
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)
    cursor.execute("SELECT id FROM paciente_recursos WHERE token_compartido = ?", (token,))
    rec = cursor.fetchone()
    if not rec:
        return jsonify({'adjuntos': []}), 404
    cursor.execute("""
        SELECT id, original_name, file_size, mime_type, subido_por, fecha_subida
        FROM recurso_adjuntos
        WHERE recurso_id = ?
        ORDER BY id DESC
    """, (rec['id'],))
    return jsonify({'adjuntos': [dict(r) for r in cursor.fetchall()]})


@recursos_bp.route('/api/recursos/adjuntos/descargar/<int:adj_id>', methods=['GET'])
def api_descargar_recurso_adjunto(adj_id):
    db = get_db()
    cursor = db.cursor()
    ensure_recursos_tables(cursor)
    cursor.execute("""
        SELECT a.filename, a.original_name, a.mime_type, r.psicologo_id, r.token_compartido
        FROM recurso_adjuntos a
        JOIN paciente_recursos r ON a.recurso_id = r.id
        WHERE a.id = ?
    """, (adj_id,))
    row = cursor.fetchone()
    if not row:
        return "Archivo no encontrado", 404

    token_q = (request.args.get('token') or '').strip()
    is_auth_user = bool(session.get('user_id'))
    is_valid_token = bool(token_q and row['token_compartido'] and token_q == row['token_compartido'])
    if not is_auth_user and not is_valid_token:
        return "No autorizado", 403

    fpath = os.path.join(_get_recursos_uploads_dir(), row['filename'])
    if not os.path.exists(fpath):
        return "Archivo no disponible en disco", 404
    return send_file(fpath, as_attachment=True, download_name=row['original_name'], mimetype=row['mime_type'] or None)
