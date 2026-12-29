# -*- coding: utf-8 -*-
"""
Módulo de Pre-entrevista Clínica con Tokens de un Solo Uso (routes_preentrevista.py)
Permite a cada psicólogo:
- Personalizar los campos, texto introductorio y consentimiento informado de su pre-entrevista en Ajustes.
- Generar enlaces con token único (con el nombre del psicólogo en el enlace y encabezado) desde Expedientes.
- Recibir respuestas cifradas/seguras que crean o completan la Historia Clínica sin duplicados (verificación por cédula).
"""

import os
import re
import json
import time
import secrets
import sqlite3
import datetime
import unicodedata
from functools import wraps
from flask import Blueprint, request, jsonify, session, g, render_template_string
from werkzeug.security import generate_password_hash

preentrevista_bp = Blueprint('preentrevista', __name__)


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


def ensure_preentrevista_schema(cursor, db=None):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pre_entrevista_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT UNIQUE NOT NULL,
            psicologo_id INTEGER NOT NULL,
            paciente_id INTEGER,
            etiqueta_sugerida TEXT DEFAULT '',
            nota_interna TEXT DEFAULT '',
            estado TEXT DEFAULT 'Pendiente',
            fecha_creacion TEXT,
            fecha_expiracion TEXT,
            fecha_completado TEXT
        )
    """)
    try:
        cursor.execute("PRAGMA table_info(usuarios)")
        u_cols = [r[1] for r in cursor.fetchall()]
        if 'pre_entrevista_config' not in u_cols:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN pre_entrevista_config TEXT")
    except Exception:
        pass
    try:
        cursor.execute("PRAGMA table_info(pacientes)")
        p_cols = [r[1] for r in cursor.fetchall()]
        if 'pre_entrevista_extra' not in p_cols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN pre_entrevista_extra TEXT")
        if 'consentimiento_preentrevista_fecha' not in p_cols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN consentimiento_preentrevista_fecha TEXT")
        if 'consentimiento_preentrevista_json' not in p_cols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN consentimiento_preentrevista_json TEXT")
        if 'encuadre_aceptacion_json' not in p_cols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN encuadre_aceptacion_json TEXT")
        if 'etiqueta' not in p_cols:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN etiqueta TEXT DEFAULT ''")
    except Exception:
        pass
    if db is not None:
        try:
            db.commit()
        except Exception:
            pass


DEFAULT_CONSENTIMIENTO_TEXTO = (
    "Declaro que la información proporcionada en esta pre-entrevista es veraz y la comparto de manera "
    "voluntaria con fines exclusivamente de evaluación y acompañamiento psicológico.\n\n"
    "Comprendo que los datos suministrados serán tratados bajo estricto secreto profesional y confidencialidad, "
    "resguardados dentro de mi historia clínica digital, y que únicamente podrán ser revelados en las excepciones "
    "éticas y legales vigentes: ante una situación de riesgo inminente para mi vida o integridad física, o la de "
    "terceras personas, {psicologo} podrá comunicarse con el contacto de emergencia que he proporcionado, con los "
    "cuerpos policiales o de emergencia, o con la institución que corresponda para resguardar la seguridad; así como "
    "por requerimiento judicial.\n\n"
    "Autorizo a {psicologo} a incorporar esta información en mi expediente clínico para la preparación y seguimiento "
    "de mi proceso terapéutico."
)

DEFAULT_PREENTREVISTA_FIELDS = [
    # Datos Personales (Cédula primero para evitar duplicados)
    {"key": "cedula", "label": "Cédula / Documento de identidad", "help": "Si ya has agendado antes, al escribir tu cédula vincularemos tus respuestas a tu expediente sin duplicarlo.", "type": "text", "section": "personal", "enabled": True, "required": True, "custom": False},
    {"key": "nombres", "label": "Nombres identitarios", "help": "", "type": "text", "section": "personal", "enabled": True, "required": True, "custom": False},
    {"key": "apellidos", "label": "Apellidos", "help": "", "type": "text", "section": "personal", "enabled": True, "required": True, "custom": False},
    {"key": "pronombre", "label": "Pronombre", "help": "Ej. Él, Ella, Elle", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "genero", "label": "Género", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "fecha_nacimiento", "label": "Fecha de nacimiento", "help": "", "type": "date", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "edad", "label": "Edad", "help": "", "type": "number", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "lugar_nacimiento", "label": "Lugar de nacimiento", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "residencia_actual", "label": "Lugar de residencia actual", "help": "País y ciudad", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "con_quien_reside", "label": "Con quién reside", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "nivel_academico", "label": "Nivel académico", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "ocupacion", "label": "Ocupación", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "estado_civil", "label": "Estado civil / relacional", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "telefono", "label": "Teléfono / WhatsApp", "help": "", "type": "text", "section": "personal", "enabled": True, "required": False, "custom": False},
    {"key": "email", "label": "Correo electrónico", "help": "", "type": "email", "section": "personal", "enabled": True, "required": False, "custom": False},
    # Antecedentes Médicos y Psicológicos
    {"key": "antecedentes_medicos_familiares", "label": "Antecedentes médicos familiares", "help": "Enfermedades crónicas, condiciones, intervenciones médicas (especificar el parentesco)", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "antecedentes_medicos_personales", "label": "Antecedentes médicos personales", "help": "Enfermedades crónicas, condiciones, intervenciones médicas", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "antecedentes_psicologicos_familiares", "label": "Antecedentes psicológicos familiares", "help": "Condiciones, trastornos o enfermedades mentales", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "antecedentes_psicologicos_personales", "label": "Antecedentes psicológicos personales", "help": "Condiciones, trastornos o enfermedades mentales", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "asistencia_previa_psicologo", "label": "¿Has asistido al psicólogo con anterioridad?", "help": "", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "motivo_consulta", "label": "¿Qué deseas trabajar en consulta?", "help": "", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "expectativas", "label": "Expectativas", "help": "", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    {"key": "farmacologia", "label": "¿Actualmente estás en tratamiento farmacológico?", "help": "Indica medicamento y dosis si aplica", "type": "textarea", "section": "clinico", "enabled": True, "required": False, "custom": False},
    # Contacto de Emergencia
    {"key": "contacto_emergencia_nombre", "label": "Contacto de emergencia", "help": "Nombre completo y teléfono", "type": "text", "section": "emergencia", "enabled": True, "required": False, "custom": False},
    {"key": "contacto_emergencia_parentesco", "label": "Parentesco o vinculación", "help": "", "type": "text", "section": "emergencia", "enabled": True, "required": False, "custom": False},
]

STANDARD_PATIENT_COLUMNS = {f["key"] for f in DEFAULT_PREENTREVISTA_FIELDS}


def get_default_preentrevista_config():
    return {
        "titulo": "PRE-ENTREVISTA CLÍNICA",
        "intro": "A continuación te comparto esta pre-entrevista, la cual deberás llenar y enviar antes de tu primera sesión. Tus respuestas llegarán directamente a tu historia clínica de forma confidencial y segura.",
        "enlace_activo": True,
        "consentimiento_activo": True,
        "consentimiento_obligatorio": True,
        "consentimiento_texto": DEFAULT_CONSENTIMIENTO_TEXTO,
        "encuadre_activo": False,
        "encuadre_obligatorio": True,
        "campos": [dict(f) for f in DEFAULT_PREENTREVISTA_FIELDS]
    }


def load_psych_preentrevista_config(cursor, psicologo_id):
    default_cfg = get_default_preentrevista_config()
    cursor.execute("SELECT pre_entrevista_config FROM usuarios WHERE id = ?", (psicologo_id,))
    row = cursor.fetchone()
    if not row or not row["pre_entrevista_config"]:
        return default_cfg
    try:
        saved = json.loads(row["pre_entrevista_config"])
        if not isinstance(saved, dict):
            return default_cfg
    except Exception:
        return default_cfg

    merged = {
        "titulo": saved.get("titulo") or default_cfg["titulo"],
        "intro": saved.get("intro") if saved.get("intro") is not None else default_cfg["intro"],
        "enlace_activo": bool(saved.get("enlace_activo", True)),
        "consentimiento_activo": bool(saved.get("consentimiento_activo", True)),
        "consentimiento_obligatorio": bool(saved.get("consentimiento_obligatorio", True)),
        "consentimiento_texto": saved.get("consentimiento_texto") or default_cfg["consentimiento_texto"],
        "encuadre_activo": bool(saved.get("encuadre_activo", False)),
        "encuadre_obligatorio": bool(saved.get("encuadre_obligatorio", True)),
        "campos": []
    }
    saved_fields = saved.get("campos") if isinstance(saved.get("campos"), list) else []
    if saved_fields:
        seen_keys = set()
        for f in saved_fields:
            if not isinstance(f, dict) or not f.get("key"):
                continue
            key = str(f["key"]).strip()
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged["campos"].append({
                "key": key,
                "label": str(f.get("label") or key).strip(),
                "help": str(f.get("help") or "").strip(),
                "type": str(f.get("type") or "text").strip(),
                "section": str(f.get("section") or "personal").strip(),
                "enabled": bool(f.get("enabled", True)),
                "required": bool(f.get("required", False)),
                "custom": bool(f.get("custom", key not in STANDARD_PATIENT_COLUMNS)),
                "options": f.get("options") if isinstance(f.get("options"), list) else []
            })
        # Asegurar que ningún campo estándar nuevo falte
        for df in DEFAULT_PREENTREVISTA_FIELDS:
            if df["key"] not in seen_keys:
                merged["campos"].append(dict(df))
    else:
        merged["campos"] = default_cfg["campos"]

    return merged


def slugify_psych_name(name_or_slug):
    raw = str(name_or_slug or "profesional").strip().lower()
    raw = re.sub(r'^psic\.', '', raw)
    raw = ''.join(c for c in unicodedata.normalize('NFD', raw) if unicodedata.category(c) != 'Mn')
    raw = re.sub(r'[^a-z0-9]+', '-', raw).strip('-')
    return raw or "profesional"


def get_psych_display_info(cursor, psicologo_id):
    cursor.execute("""
        SELECT id, nombres, apellidos, username, nomenclatura, slug, foto_titulo
        FROM usuarios WHERE id = ?
    """, (psicologo_id,))
    row = cursor.fetchone()
    if not row:
        return {
            "id": psicologo_id,
            "nombre": "Profesional de Psicología",
            "nomenclatura": "Psicólogo Clínico",
            "slug": "profesional",
            "foto": "/static/logo.png"
        }
    u = dict(row)
    full_name = f"{u.get('nombres') or ''} {u.get('apellidos') or ''}".strip() or (u.get("username") or "Profesional de Psicología")
    nomen = (u.get("nomenclatura") or "Psicólogo Clínico").strip()
    slug = slugify_psych_name(u.get("slug") or full_name)
    foto = u.get("foto_titulo") or "/static/logo.png"
    return {
        "id": u["id"],
        "nombre": full_name,
        "nomenclatura": nomen,
        "slug": slug,
        "foto": foto
    }


def build_token_url(psych_slug, token):
    host = request.host_url.rstrip('/')
    return f"{host}/pre-entrevista/{psych_slug}/{token}"


def build_fixed_url(psych_slug):
    host = request.host_url.rstrip('/')
    return f"{host}/pre-entrevista/{psych_slug}"


def find_psych_by_slug(cursor, raw_slug):
    target = slugify_psych_name(raw_slug)
    if not target:
        return None
    cursor.execute("SELECT id, nombres, apellidos, username, nomenclatura, slug, foto_titulo FROM usuarios")
    for row in cursor.fetchall():
        u = dict(row)
        full_name = f"{u.get('nombres') or ''} {u.get('apellidos') or ''}".strip()
        s_slug = slugify_psych_name(u.get("slug") or "")
        s_name = slugify_psych_name(full_name)
        s_user = slugify_psych_name(u.get("username") or "")
        if target in (s_slug, s_name, s_user) and (s_slug or s_name or s_user):
            return u
    return None


# =====================================================================
# ENDPOINTS DE ADMINISTRACIÓN (PSICÓLOGO AUTENTICADO)
# =====================================================================

@preentrevista_bp.route('/api/admin/pre-entrevista/config', methods=['GET', 'POST'])
@login_required
def admin_preentrevista_config():
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)
    psych = get_psych_display_info(cursor, psic_id)
    fixed_url = build_fixed_url(psych["slug"])
    wa_msg = (
        f"Hola 👋 Te comparto el enlace confidencial para completar tu *Pre-entrevista* con *{psych['nombre']}* "
        f"antes de nuestra primera sesión:\n\n{fixed_url}\n\n"
        f"Tus datos llegarán directamente a tu historia clínica de forma segura y confidencial."
    )

    if request.method == 'GET':
        cfg = load_psych_preentrevista_config(cursor, psic_id)
        cursor.execute("SELECT terminos_condiciones FROM usuarios WHERE id = ?", (psic_id,))
        t_row = cursor.fetchone()
        has_encuadre_texto = bool(t_row and (t_row["terminos_condiciones"] or "").strip())
        return jsonify({
            "config": cfg,
            "psicologo": psych,
            "fixed_url": fixed_url,
            "whatsapp_message": wa_msg,
            "has_encuadre_texto": has_encuadre_texto
        })

    data = request.json or {}
    cfg = {
        "titulo": str(data.get("titulo") or "PRE-ENTREVISTA CLÍNICA").strip(),
        "intro": str(data.get("intro") or "").strip(),
        "enlace_activo": bool(data.get("enlace_activo", True)),
        "consentimiento_activo": bool(data.get("consentimiento_activo", True)),
        "consentimiento_obligatorio": bool(data.get("consentimiento_obligatorio", True)),
        "consentimiento_texto": str(data.get("consentimiento_texto") or DEFAULT_CONSENTIMIENTO_TEXTO).strip(),
        "encuadre_activo": bool(data.get("encuadre_activo", False)),
        "encuadre_obligatorio": bool(data.get("encuadre_obligatorio", True)),
        "campos": []
    }
    raw_fields = data.get("campos") if isinstance(data.get("campos"), list) else []
    seen = set()
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key") or "").strip()
        if not key:
            lbl = str(f.get("label") or "").strip()
            if not lbl:
                continue
            key = f"custom_{slugify_psych_name(lbl).replace('-', '_')}_{int(time.time()) % 10000}"
        if key in seen:
            continue
        seen.add(key)
        ftype = str(f.get("type") or "text").strip()
        if ftype not in ("text", "textarea", "number", "date", "email", "select"):
            ftype = "text"
        section = str(f.get("section") or "personal").strip()
        if section not in ("personal", "clinico", "emergencia", "adicional"):
            section = "adicional"
        opts = []
        if isinstance(f.get("options"), list):
            opts = [str(o).strip() for o in f.get("options") if str(o).strip()]
        elif isinstance(f.get("options"), str):
            opts = [o.strip() for o in f.get("options").split(',') if o.strip()]

        cfg["campos"].append({
            "key": key,
            "label": str(f.get("label") or key).strip(),
            "help": str(f.get("help") or "").strip(),
            "type": ftype,
            "section": section,
            "enabled": bool(f.get("enabled", True)),
            "required": bool(f.get("required", False)),
            "custom": key not in STANDARD_PATIENT_COLUMNS,
            "options": opts
        })

    if not cfg["campos"]:
        cfg["campos"] = [dict(f) for f in DEFAULT_PREENTREVISTA_FIELDS]

    try:
        cursor.execute(
            "UPDATE usuarios SET pre_entrevista_config = ? WHERE id = ?",
            (json.dumps(cfg, ensure_ascii=False), psic_id)
        )
        # Sincronizar campos personalizados eliminados en las historias de este psicólogo
        active_custom_keys = {f["key"] for f in cfg["campos"] if f.get("custom")}
        cursor.execute(
            "SELECT id, pre_entrevista_extra FROM pacientes WHERE (psicologo_id = ? OR psicologo_id IS NULL) AND pre_entrevista_extra IS NOT NULL AND TRIM(pre_entrevista_extra) != ''",
            (psic_id,)
        )
        for prow in cursor.fetchall():
            try:
                arr = json.loads(prow["pre_entrevista_extra"])
                if isinstance(arr, list):
                    filtered = [item for item in arr if isinstance(item, dict) and item.get("key") in active_custom_keys]
                    if len(filtered) != len(arr):
                        cursor.execute(
                            "UPDATE pacientes SET pre_entrevista_extra = ? WHERE id = ?",
                            (json.dumps(filtered, ensure_ascii=False) if filtered else None, prow["id"])
                        )
            except Exception:
                pass
        db.commit()
        return jsonify({
            "success": "Configuración de pre-entrevista guardada.",
            "config": cfg,
            "fixed_url": fixed_url,
            "whatsapp_message": wa_msg
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@preentrevista_bp.route('/api/admin/pre-entrevista/tokens', methods=['GET', 'POST'])
@login_required
def admin_preentrevista_tokens():
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)
    psych = get_psych_display_info(cursor, psic_id)

    if request.method == 'GET':
        cursor.execute("""
            SELECT t.*, p.nombres, p.apellidos, p.cedula
            FROM pre_entrevista_tokens t
            LEFT JOIN pacientes p ON t.paciente_id = p.id
            WHERE t.psicologo_id = ?
            ORDER BY t.id DESC
            LIMIT 40
        """, (psic_id,))
        rows = []
        now_iso = datetime.datetime.now().isoformat()
        for r in cursor.fetchall():
            d = dict(r)
            if d.get("estado") == "Pendiente" and d.get("fecha_expiracion") and d["fecha_expiracion"] < now_iso:
                d["estado"] = "Expirada"
            d["url"] = build_token_url(psych["slug"], d["token"])
            d["psicologo_nombre"] = psych["nombre"]
            rows.append(d)
        return jsonify({"tokens": rows, "psicologo": psych})

    # POST: Crear nuevo token de un solo uso
    data = request.json or {}
    raw_pac_id = data.get("paciente_id")
    paciente_id = None
    if raw_pac_id not in (None, "", "null", 0, "0"):
        try:
            paciente_id = int(raw_pac_id)
        except (TypeError, ValueError):
            paciente_id = None

    etiqueta_sugerida = str(data.get("etiqueta_sugerida") or "").strip()
    nota_interna = str(data.get("nota_interna") or "").strip()
    try:
        dias_validez = int(data.get("dias_validez") or 7)
        dias_validez = max(1, min(dias_validez, 30))
    except (TypeError, ValueError):
        dias_validez = 7

    token = secrets.token_urlsafe(24)
    now = datetime.datetime.now()
    exp = now + datetime.timedelta(days=dias_validez)

    try:
        cursor.execute("""
            INSERT INTO pre_entrevista_tokens (
                token, psicologo_id, paciente_id, etiqueta_sugerida, nota_interna,
                estado, fecha_creacion, fecha_expiracion
            ) VALUES (?, ?, ?, ?, ?, 'Pendiente', ?, ?)
        """, (token, psic_id, paciente_id, etiqueta_sugerida, nota_interna, now.isoformat(), exp.isoformat()))
        db.commit()
        token_id = cursor.lastrowid
        url = build_token_url(psych["slug"], token)
        wa_msg = (
            f"Hola 👋 Te comparto el enlace confidencial para completar tu *Pre-entrevista* con *{psych['nombre']}* "
            f"antes de nuestra primera sesión:\n\n{url}\n\n"
            f"Este enlace es personal y de un solo uso para proteger tu privacidad."
        )
        return jsonify({
            "success": True,
            "id": token_id,
            "token": token,
            "url": url,
            "psicologo_nombre": psych["nombre"],
            "fecha_expiracion": exp.strftime("%Y-%m-%d"),
            "whatsapp_message": wa_msg
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@preentrevista_bp.route('/api/admin/pre-entrevista/tokens/<int:token_id>', methods=['DELETE'])
@login_required
def revoke_preentrevista_token(token_id):
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)
    cursor.execute("""
        UPDATE pre_entrevista_tokens
        SET estado = 'Revocada'
        WHERE id = ? AND psicologo_id = ? AND estado = 'Pendiente'
    """, (token_id, psic_id))
    db.commit()
    return jsonify({"success": True})


# =====================================================================
# ENDPOINTS PÚBLICOS (PACIENTE CON TOKEN)
# =====================================================================

def _get_valid_token_row(cursor, token):
    cursor.execute("SELECT * FROM pre_entrevista_tokens WHERE token = ?", (token,))
    row = cursor.fetchone()
    if not row:
        return None, "El enlace de pre-entrevista no existe o es inválido."
    d = dict(row)
    if d.get("estado") == "Completada":
        return None, "Esta pre-entrevista ya fue completada y enviada de forma segura. El enlace ha sido cerrado por privacidad."
    if d.get("estado") == "Revocada":
        return None, "Este enlace fue desactivado por el profesional. Solicita un nuevo enlace si aún necesitas llenarla."
    now_iso = datetime.datetime.now().isoformat()
    if d.get("fecha_expiracion") and d["fecha_expiracion"] < now_iso:
        return None, "Este enlace de pre-entrevista ha expirado. Por favor solicita un nuevo enlace a tu psicólogo."
    return d, None


def _get_psych_encuadre_text(cursor, psic_id):
    try:
        cursor.execute("SELECT terminos_condiciones FROM usuarios WHERE id = ?", (psic_id,))
        r = cursor.fetchone()
        return (r["terminos_condiciones"] or "").strip() if r else ""
    except Exception:
        return ""


@preentrevista_bp.route('/pre-entrevista/<token>', methods=['GET'])
@preentrevista_bp.route('/pre-entrevista/<psych_slug>/<token>', methods=['GET'])
def render_public_preentrevista_page(token, psych_slug=None):
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)

    # 1. Si viene solo /pre-entrevista/<slug>, intentar resolver como enlace fijo del psicólogo
    if psych_slug is None:
        psych_row = find_psych_by_slug(cursor, token)
        if psych_row:
            psic_id = psych_row["id"]
            psych = get_psych_display_info(cursor, psic_id)
            cfg = load_psych_preentrevista_config(cursor, psic_id)
            if not cfg.get("enlace_activo", True):
                return render_template_string(PUBLIC_ERROR_HTML, error_message="Este enlace de pre-entrevista se encuentra pausado temporalmente por el profesional."), 200
            consent_rendered = (cfg.get("consentimiento_texto") or DEFAULT_CONSENTIMIENTO_TEXTO).replace("{psicologo}", psych["nombre"])
            encuadre_text = _get_psych_encuadre_text(cursor, psic_id)
            return render_template_string(
                PUBLIC_PREENTREVISTA_HTML,
                api_prefix=f"/api/public/pre-entrevista-slug/{psych['slug']}",
                psych=psych,
                config_json=json.dumps(cfg, ensure_ascii=False),
                titulo=cfg.get("titulo") or "PRE-ENTREVISTA CLÍNICA",
                intro=cfg.get("intro") or "",
                consent_active=bool(cfg.get("consentimiento_activo", True)),
                consent_required=bool(cfg.get("consentimiento_obligatorio", True)),
                consent_text=consent_rendered,
                encuadre_active=bool(cfg.get("encuadre_activo", False) and encuadre_text),
                encuadre_required=bool(cfg.get("encuadre_obligatorio", True)),
                encuadre_text=encuadre_text,
                linked_existing=False,
                is_fixed_link=True
            )

    # 2. Fallback: token único heredado
    token_row, err_msg = _get_valid_token_row(cursor, token)
    if err_msg:
        return render_template_string(PUBLIC_ERROR_HTML, error_message=err_msg), 200

    psic_id = token_row["psicologo_id"]
    psych = get_psych_display_info(cursor, psic_id)
    cfg = load_psych_preentrevista_config(cursor, psic_id)
    consent_rendered = (cfg.get("consentimiento_texto") or DEFAULT_CONSENTIMIENTO_TEXTO).replace("{psicologo}", psych["nombre"])
    encuadre_text = _get_psych_encuadre_text(cursor, psic_id)
    linked_existing = bool(token_row.get("paciente_id"))

    return render_template_string(
        PUBLIC_PREENTREVISTA_HTML,
        api_prefix=f"/api/public/pre-entrevista/{token}",
        psych=psych,
        config_json=json.dumps(cfg, ensure_ascii=False),
        titulo=cfg.get("titulo") or "PRE-ENTREVISTA CLÍNICA",
        intro=cfg.get("intro") or "",
        consent_active=bool(cfg.get("consentimiento_activo", True)),
        consent_required=bool(cfg.get("consentimiento_obligatorio", True)),
        consent_text=consent_rendered,
        encuadre_active=bool(cfg.get("encuadre_activo", False) and encuadre_text),
        encuadre_required=bool(cfg.get("encuadre_obligatorio", True)),
        encuadre_text=encuadre_text,
        linked_existing=linked_existing,
        is_fixed_link=False
    )


def _check_cedula_filled_fields(cursor, psic_id, cedula):
    """Verifica por cédula si el paciente existe y devuelve SOLO los nombres de campos ya llenos (sin exponer valores privados)."""
    clean_digits = re.sub(r'[^a-zA-Z0-9]', '', str(cedula or '')).lower()
    if not clean_digits:
        return {"exists": False, "filled_fields": []}
    cursor.execute("""
        SELECT * FROM pacientes
        WHERE (psicologo_id = ? OR psicologo_id IS NULL)
          AND (fecha_baja IS NULL OR fecha_baja = '')
          AND cedula IS NOT NULL AND TRIM(cedula) != ''
    """, (psic_id,))
    for r in cursor.fetchall():
        c_val = re.sub(r'[^a-zA-Z0-9]', '', str(r["cedula"] or '')).lower()
        if c_val and c_val == clean_digits:
            d = dict(r)
            filled = []
            for col in STANDARD_PATIENT_COLUMNS:
                val = d.get(col)
                if val is not None and str(val).strip() != '':
                    filled.append(col)
            if d.get("pre_entrevista_extra"):
                try:
                    arr = json.loads(d["pre_entrevista_extra"])
                    if isinstance(arr, list):
                        for item in arr:
                            if isinstance(item, dict) and item.get("key") and str(item.get("value") or "").strip():
                                filled.append(item["key"])
                except Exception:
                    pass
            return {
                "exists": True,
                "filled_fields": filled,
                "nombres": str(d.get("nombres") or "").strip(),
                "apellidos": str(d.get("apellidos") or "").strip()
            }
    return {"exists": False, "filled_fields": [], "nombres": "", "apellidos": ""}


@preentrevista_bp.route('/api/public/pre-entrevista-slug/<psych_slug>/check-cedula', methods=['POST'])
def public_check_cedula_by_slug(psych_slug):
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psych_row = find_psych_by_slug(cursor, psych_slug)
    if not psych_row:
        return jsonify({"error": "Profesional no encontrado."}), 404
    psic_id = psych_row["id"]
    cfg = load_psych_preentrevista_config(cursor, psic_id)
    if not cfg.get("enlace_activo", True):
        return jsonify({"error": "Enlace pausado."}), 403

    data = request.json or {}
    return jsonify(_check_cedula_filled_fields(cursor, psic_id, data.get("cedula")))


@preentrevista_bp.route('/api/public/pre-entrevista-slug/<psych_slug>/submit', methods=['POST'])
def public_submit_preentrevista_by_slug(psych_slug):
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psych_row = find_psych_by_slug(cursor, psych_slug)
    if not psych_row:
        return jsonify({"error": "Profesional no encontrado."}), 404
    psic_id = psych_row["id"]
    cfg = load_psych_preentrevista_config(cursor, psic_id)
    if not cfg.get("enlace_activo", True):
        return jsonify({"error": "Este enlace de pre-entrevista se encuentra pausado."}), 403
    return _process_preentrevista_submission(db, cursor, psic_id, cfg, token_row=None)


@preentrevista_bp.route('/api/public/pre-entrevista/<token>/check-cedula', methods=['POST'])
def public_check_cedula(token):
    """Verifica de forma privada si ya existe un paciente con esa cédula para este psicólogo (no expone datos)."""
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    token_row, err_msg = _get_valid_token_row(cursor, token)
    if err_msg:
        return jsonify({"error": err_msg}), 400

    data = request.json or {}
    return jsonify(_check_cedula_filled_fields(cursor, token_row["psicologo_id"], data.get("cedula")))


@preentrevista_bp.route('/api/public/pre-entrevista/<token>/submit', methods=['POST'])
def public_submit_preentrevista(token):
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    token_row, err_msg = _get_valid_token_row(cursor, token)
    if err_msg:
        return jsonify({"error": err_msg}), 400
    psic_id = token_row["psicologo_id"]
    cfg = load_psych_preentrevista_config(cursor, psic_id)
    return _process_preentrevista_submission(db, cursor, psic_id, cfg, token_row=token_row)


def _process_preentrevista_submission(db, cursor, psic_id, cfg, token_row=None):
    psych = get_psych_display_info(cursor, psic_id)
    data = request.json or {}
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    consent_accepted = bool(data.get("consent_accepted", False))
    firma_nombre = str(data.get("firma_nombre") or "").strip()
    firma_cedula = str(data.get("firma_cedula") or "").strip()
    firma_fecha = str(data.get("firma_fecha") or "").strip()

    encuadre_text = _get_psych_encuadre_text(cursor, psic_id)
    encuadre_enabled = bool(cfg.get("encuadre_activo", False) and encuadre_text)
    encuadre_accepted = bool(data.get("encuadre_accepted", False))
    enc_firma_nombre = str(data.get("encuadre_firma_nombre") or "").strip()
    enc_firma_apellido = str(data.get("encuadre_firma_apellido") or "").strip()
    enc_firma_cedula = str(data.get("encuadre_firma_cedula") or "").strip()

    if cfg.get("consentimiento_activo") and cfg.get("consentimiento_obligatorio"):
        if not consent_accepted:
            return jsonify({"error": "Debes aceptar el consentimiento informado para enviar tu pre-entrevista."}), 400
        if not firma_nombre or not firma_cedula or not firma_fecha:
            return jsonify({"error": "Para firmar digitalmente el consentimiento informado debes completar tu Nombre y Apellido, Cédula y Fecha."}), 400

    if encuadre_enabled and cfg.get("encuadre_obligatorio", True):
        if not encuadre_accepted:
            return jsonify({"error": "Debes aceptar el Encuadre Terapéutico para enviar tu pre-entrevista."}), 400
        if not enc_firma_nombre or not enc_firma_apellido or not enc_firma_cedula:
            return jsonify({"error": "Para aceptar el Encuadre Terapéutico debes escribir tu Nombre, Apellido y Cédula."}), 400

    now_dt = datetime.datetime.now()
    now_dt_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    ip_origen = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()

    consent_snapshot_json = None
    if consent_accepted:
        texto_firmado = (cfg.get("consentimiento_texto") or DEFAULT_CONSENTIMIENTO_TEXTO).replace("{psicologo}", psych["nombre"])
        consent_snapshot_json = json.dumps({
            "texto_firmado": texto_firmado,
            "firma_nombre": firma_nombre or f"{answers.get('nombres', '')} {answers.get('apellidos', '')}".strip(),
            "firma_cedula": firma_cedula or str(answers.get("cedula") or "").strip(),
            "firma_fecha": firma_fecha or now_dt.strftime("%Y-%m-%d"),
            "fecha_hora_aceptacion": now_dt_str,
            "psicologo_nombre": psych["nombre"],
            "psicologo_nomenclatura": psych["nomenclatura"],
            "timestamp_servidor": now_dt.isoformat(),
            "ip_origen": ip_origen
        }, ensure_ascii=False)

    encuadre_snapshot_json = None
    if encuadre_enabled and encuadre_accepted:
        encuadre_snapshot_json = json.dumps({
            "texto_firmado": encuadre_text,
            "firma_nombre": enc_firma_nombre or str(answers.get("nombres") or "").strip(),
            "firma_apellido": enc_firma_apellido or str(answers.get("apellidos") or "").strip(),
            "firma_nombre_completo": f"{enc_firma_nombre} {enc_firma_apellido}".strip() or f"{answers.get('nombres', '')} {answers.get('apellidos', '')}".strip(),
            "firma_cedula": enc_firma_cedula or str(answers.get("cedula") or "").strip(),
            "fecha_hora_aceptacion": now_dt_str,
            "psicologo_nombre": psych["nombre"],
            "psicologo_nomenclatura": psych["nomenclatura"],
            "timestamp_servidor": now_dt.isoformat(),
            "ip_origen": ip_origen
        }, ensure_ascii=False)

    # Buscar si ya existe un paciente (por token vinculado o por cédula)
    existing_patient = None
    if token_row and token_row.get("paciente_id"):
        cursor.execute("SELECT * FROM pacientes WHERE id = ? AND (psicologo_id = ? OR psicologo_id IS NULL)", (token_row["paciente_id"], psic_id))
        row = cursor.fetchone()
        if row:
            existing_patient = dict(row)

    cedula_raw = str(answers.get("cedula") or "").strip()
    if not existing_patient and cedula_raw:
        clean_digits = re.sub(r'[^a-zA-Z0-9]', '', cedula_raw).lower()
        cursor.execute("""
            SELECT * FROM pacientes
            WHERE (psicologo_id = ? OR psicologo_id IS NULL)
              AND (fecha_baja IS NULL OR fecha_baja = '')
              AND cedula IS NOT NULL AND TRIM(cedula) != ''
        """, (psic_id,))
        for r in cursor.fetchall():
            c_val = re.sub(r'[^a-zA-Z0-9]', '', str(r["cedula"] or '')).lower()
            if c_val and c_val == clean_digits:
                existing_patient = dict(r)
                break

    # Validar campos requeridos (si ya existe el paciente, solo exigir si no tiene dato previo)
    for f in cfg.get("campos", []):
        if not f.get("enabled") or not f.get("required"):
            continue
        k = f["key"]
        val = str(answers.get(k) or "").strip()
        if not val:
            if existing_patient and k in existing_patient and str(existing_patient.get(k) or "").strip():
                continue
            return jsonify({"error": f"Por favor completa el campo obligatorio: {f.get('label', k)}"}), 400

    # Separar respuestas estándar y personalizadas
    std_updates = {}
    custom_answers = []
    for f in cfg.get("campos", []):
        if not f.get("enabled"):
            continue
        k = f["key"]
        val = str(answers.get(k) or "").strip()
        if k in STANDARD_PATIENT_COLUMNS:
            if val:
                std_updates[k] = val
        else:
            if val:
                custom_answers.append({"key": k, "label": f.get("label", k), "value": val})

    now_iso = datetime.datetime.now().isoformat()
    etiqueta_sug = (token_row.get("etiqueta_sugerida") or "").strip() if token_row else ""
    zona_horaria = str(data.get("zona_horaria") or "").strip() or None
    detected_pais = ""
    try:
        from routes_agenda import infer_country_from_timezone, infer_country_from_phone_prefix
        detected_pais = infer_country_from_timezone(zona_horaria) or infer_country_from_phone_prefix(std_updates.get("telefono"))
    except Exception:
        detected_pais = ""

    try:
        if existing_patient:
            patient_id = existing_patient["id"]
            # Mezclar respuestas personalizadas previas
            prev_extra = []
            if existing_patient.get("pre_entrevista_extra"):
                try:
                    prev_extra = json.loads(existing_patient["pre_entrevista_extra"])
                    if not isinstance(prev_extra, list):
                        prev_extra = []
                except Exception:
                    prev_extra = []
            extra_by_key = {item.get("key") or item.get("label"): item for item in prev_extra if isinstance(item, dict)}
            for item in custom_answers:
                extra_by_key[item["key"]] = item
            merged_extra = list(extra_by_key.values())

            set_clauses = []
            params = []
            for col, val in std_updates.items():
                if col == "edad":
                    try:
                        val = int(val)
                    except (TypeError, ValueError):
                        continue
                set_clauses.append(f"{col} = ?")
                params.append(val)

            if etiqueta_sug and not (existing_patient.get("etiqueta") or "").strip():
                set_clauses.append("etiqueta = ?")
                params.append(etiqueta_sug)

            if detected_pais and not (existing_patient.get("pais") or "").strip():
                set_clauses.append("pais = ?")
                params.append(detected_pais)
            if zona_horaria and not (existing_patient.get("zona_horaria") or "").strip():
                set_clauses.append("zona_horaria = ?")
                params.append(zona_horaria)

            if merged_extra:
                set_clauses.append("pre_entrevista_extra = ?")
                params.append(json.dumps(merged_extra, ensure_ascii=False))

            if consent_accepted:
                set_clauses.append("consentimiento_preentrevista_fecha = ?")
                params.append(now_dt_str)
                set_clauses.append("consentimiento_preentrevista_json = ?")
                params.append(consent_snapshot_json)

            if encuadre_enabled and encuadre_accepted:
                set_clauses.append("terminos_aceptados = 1")
                set_clauses.append("fecha_aceptacion_terminos = ?")
                params.append(now_dt_str)
                set_clauses.append("encuadre_aceptacion_json = ?")
                params.append(encuadre_snapshot_json)

            if set_clauses:
                params.append(patient_id)
                cursor.execute(f"UPDATE pacientes SET {', '.join(set_clauses)} WHERE id = ?", tuple(params))

            pac_nombre_final = f"{std_updates.get('nombres') or existing_patient.get('nombres') or ''} {std_updates.get('apellidos') or existing_patient.get('apellidos') or ''}".strip()
        else:
            nombres = std_updates.get("nombres", "").strip()
            apellidos = std_updates.get("apellidos", "").strip()
            if not nombres or not apellidos:
                return jsonify({"error": "Nombres y Apellidos son obligatorios para crear tu ficha."}), 400

            cedula_final = std_updates.get("cedula") or None
            if cedula_final:
                base_username = cedula_final
                cursor.execute("SELECT id FROM pacientes WHERE username = ?", (base_username,))
                if cursor.fetchone() is not None:
                    base_username = f"{cedula_final}_{psic_id}"
                username = base_username
                password_hash = generate_password_hash(cedula_final)
            else:
                username = f"user_{int(time.time())}_{psic_id}"
                password_hash = ""

            edad_val = None
            if std_updates.get("edad"):
                try:
                    edad_val = int(std_updates["edad"])
                except (TypeError, ValueError):
                    edad_val = None

            cursor.execute("""
                INSERT INTO pacientes (
                    nombres, apellidos, cedula, pronombre, genero, edad,
                    lugar_nacimiento, fecha_nacimiento, residencia_actual, pais, zona_horaria,
                    con_quien_reside, nivel_academico, ocupacion, estado_civil,
                    telefono, email,
                    antecedentes_medicos_familiares, antecedentes_medicos_personales,
                    antecedentes_psicologicos_familiares, antecedentes_psicologicos_personales,
                    asistencia_previa_psicologo, motivo_consulta, expectativas, farmacologia,
                    contacto_emergencia_nombre, contacto_emergencia_parentesco,
                    etiqueta, pre_entrevista_extra,
                    terminos_aceptados, fecha_aceptacion_terminos, consentimiento_preentrevista_fecha, consentimiento_preentrevista_json, encuadre_aceptacion_json,
                    username, password_hash, psicologo_id, estado
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Activo')
            """, (
                nombres, apellidos, cedula_final,
                std_updates.get("pronombre"), std_updates.get("genero"), edad_val,
                std_updates.get("lugar_nacimiento"), std_updates.get("fecha_nacimiento"), std_updates.get("residencia_actual"),
                detected_pais or None, zona_horaria or 'America/Caracas',
                std_updates.get("con_quien_reside"), std_updates.get("nivel_academico"), std_updates.get("ocupacion"), std_updates.get("estado_civil"),
                std_updates.get("telefono"), std_updates.get("email"),
                std_updates.get("antecedentes_medicos_familiares"), std_updates.get("antecedentes_medicos_personales"),
                std_updates.get("antecedentes_psicologicos_familiares"), std_updates.get("antecedentes_psicologicos_personales"),
                std_updates.get("asistencia_previa_psicologo"), std_updates.get("motivo_consulta"), std_updates.get("expectativas"), std_updates.get("farmacologia"),
                std_updates.get("contacto_emergencia_nombre"), std_updates.get("contacto_emergencia_parentesco"),
                etiqueta_sug,
                json.dumps(custom_answers, ensure_ascii=False) if custom_answers else None,
                1 if (encuadre_enabled and encuadre_accepted) else 0,
                now_dt_str if (encuadre_enabled and encuadre_accepted) else None,
                now_dt_str if consent_accepted else None,
                consent_snapshot_json,
                encuadre_snapshot_json,
                username, password_hash, psic_id
            ))
            patient_id = cursor.lastrowid
            pac_nombre_final = f"{nombres} {apellidos}".strip()

        # Si vino por token de un solo uso, marcarlo como completado
        if token_row and token_row.get("id"):
            cursor.execute("""
                UPDATE pre_entrevista_tokens
                SET estado = 'Completada', paciente_id = ?, fecha_completado = ?
                WHERE id = ?
            """, (patient_id, now_iso, token_row["id"]))
        db.commit()

        # Notificar al psicólogo en segundo plano si la función existe
        try:
            from app import notify_psychologist
            if existing_patient:
                notify_psychologist(
                    psic_id,
                    "📝 Pre-entrevista actualizada",
                    f"{pac_nombre_final} (consultante existente) completó su pre-entrevista y actualizó su historia clínica.",
                    tipo="preentrevista"
                )
            else:
                notify_psychologist(
                    psic_id,
                    "📝 Nueva Pre-entrevista recibida",
                    f"{pac_nombre_final} llenó su pre-entrevista y se creó su nueva historia clínica.",
                    tipo="preentrevista"
                )
        except Exception:
            pass

        return jsonify({
            "success": True,
            "updated_existing": bool(existing_patient),
            "message": "¡Gracias! Tu pre-entrevista fue enviada de forma confidencial y tu historia clínica ya quedó actualizada."
        })
    except Exception as e:
        return jsonify({"error": f"No se pudo guardar la pre-entrevista: {str(e)}"}), 500


# =====================================================================
# PLANTILLAS HTML PÚBLICAS (STANDALONE, MOBILE-FIRST)
# =====================================================================

PUBLIC_ERROR_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Pre-entrevista Clínica — Espacio Terapéutico</title>
    <style>
        body { margin: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background: #f8fafc; color: #0f172a; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 1.5rem; }
        .card { max-width: 460px; width: 100%; background: #ffffff; border-radius: 20px; padding: 2rem; text-align: center; box-shadow: 0 12px 32px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }
        .icon { font-size: 2.5rem; margin-bottom: 0.75rem; }
        h1 { font-size: 1.25rem; margin: 0 0 0.65rem 0; color: #702e5e; }
        p { font-size: 0.94rem; color: #475569; line-height: 1.55; margin: 0; }
    </style>
</head>
<body>
    <div class="card">
        <div class="icon">🔒</div>
        <h1>Enlace no disponible</h1>
        <p>{{ error_message }}</p>
    </div>
</body>
</html>
"""

PUBLIC_PREENTREVISTA_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ titulo }} — {{ psych.nombre }}</title>
    <style>
        :root { --primary: #702e5e; --primary-soft: #faf4f8; --border: #e2e8f0; --text: #0f172a; --muted: #64748b; }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background: linear-gradient(180deg, #faf4f8 0%, #f8fafc 300px); color: var(--text); padding: 1.25rem 0.9rem 3rem; }
        .container { max-width: 720px; margin: 0 auto; }
        .psych-header { background: #ffffff; border: 1px solid var(--border); border-radius: 20px; padding: 1.25rem 1.4rem; display: flex; align-items: center; gap: 1rem; box-shadow: 0 8px 24px rgba(15,23,42,0.05); margin-bottom: 1rem; }
        .psych-avatar { width: 64px; height: 64px; border-radius: 16px; object-fit: cover; border: 2px solid #f3e0ed; flex-shrink: 0; background: #faf4f8; }
        .psych-badge { display: inline-flex; align-items: center; gap: 4px; font-size: 0.72rem; font-weight: 700; color: var(--primary); background: var(--primary-soft); padding: 3px 10px; border-radius: 999px; margin-bottom: 0.25rem; }
        .psych-name { margin: 0; font-size: 1.15rem; font-weight: 800; color: var(--text); }
        .psych-role { margin: 0.1rem 0 0 0; font-size: 0.84rem; color: var(--muted); font-weight: 600; }
        .card { background: #ffffff; border: 1px solid var(--border); border-radius: 20px; padding: 1.4rem; box-shadow: 0 8px 24px rgba(15,23,42,0.04); margin-bottom: 1rem; }
        .title { margin: 0 0 0.45rem 0; font-size: 1.3rem; font-weight: 800; color: var(--primary); }
        .intro { margin: 0; font-size: 0.92rem; color: #334155; line-height: 1.55; white-space: pre-line; }
        .section-title { margin: 0 0 0.9rem 0; font-size: 1rem; font-weight: 800; color: var(--primary); padding-bottom: 0.5rem; border-bottom: 1.5px solid #f3e0ed; display: flex; align-items: center; gap: 0.45rem; }
        .field-group { margin-bottom: 0.95rem; }
        .field-label { display: block; font-size: 0.86rem; font-weight: 700; color: #1e293b; margin-bottom: 0.3rem; }
        .req { color: #dc2626; margin-left: 2px; }
        .field-help { font-size: 0.76rem; color: var(--muted); margin: -0.15rem 0 0.35rem 0; font-style: italic; }
        input[type="text"], input[type="number"], input[type="date"], input[type="email"], select, textarea {
            width: 100%; padding: 0.65rem 0.8rem; border: 1.5px solid #cbd5e1; border-radius: 10px; font-size: 0.92rem; font-family: inherit; color: var(--text); background: #ffffff; transition: border-color 0.15s;
        }
        input:focus, select:focus, textarea:focus { outline: none; border-color: var(--primary); box-shadow: 0 0 0 3px rgba(112,46,94,0.1); }
        textarea { min-height: 82px; resize: vertical; }
        .cedula-banner { margin-top: 0.55rem; padding: 0.65rem 0.85rem; border-radius: 10px; background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; font-size: 0.82rem; font-weight: 600; display: none; line-height: 1.45; }
        .consent-box { background: #faf8fc; border: 1.5px solid #e9d5ff; border-radius: 14px; padding: 1rem 1.1rem; }
        .consent-text { font-size: 0.84rem; color: #334155; line-height: 1.55; white-space: pre-line; margin-bottom: 0.85rem; }
        .consent-check { display: flex; align-items: flex-start; gap: 0.6rem; cursor: pointer; font-size: 0.86rem; font-weight: 700; color: #1e293b; }
        .consent-check input { width: 18px; height: 18px; margin-top: 2px; accent-color: var(--primary); flex-shrink: 0; }
        .submit-btn { width: 100%; padding: 0.9rem 1.4rem; border: none; border-radius: 12px; background: linear-gradient(135deg, #702e5e, #984b80); color: #ffffff; font-size: 1rem; font-weight: 800; cursor: pointer; box-shadow: 0 8px 20px rgba(112,46,94,0.28); transition: transform 0.12s, opacity 0.12s; }
        .submit-btn:hover { opacity: 0.95; }
        .submit-btn:disabled { opacity: 0.6; cursor: not-allowed; }
        .err-box { display: none; margin-bottom: 1rem; padding: 0.75rem 1rem; border-radius: 10px; background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; font-size: 0.86rem; font-weight: 600; }
        .success-card { display: none; text-align: center; padding: 2.2rem 1.5rem; }
        .success-card .check { font-size: 3rem; margin-bottom: 0.75rem; }
        .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 0.75rem; }
    </style>
</head>
<body>
    <div class="container">
        <div class="psych-header">
            <img src="{{ psych.foto }}" alt="{{ psych.nombre }}" class="psych-avatar" onerror="this.src='/static/logo.png'">
            <div>
                <div class="psych-badge">🔒 Enlace confidencial de un solo uso</div>
                <h2 class="psych-name">{{ psych.nombre }}</h2>
                <p class="psych-role">{{ psych.nomenclatura }}</p>
            </div>
        </div>

        <div id="form-wrapper">
            <div class="card">
                <h1 class="title">{{ titulo }}</h1>
                {% if intro %}<p class="intro">{{ intro }}</p>{% endif %}
            </div>

            <form id="preentrevista-form">
                <div id="dynamic-sections"></div>

                {% if consent_active %}
                <div class="card">
                    <h3 class="section-title">📜 Consentimiento Informado y Confidencialidad</h3>
                    <div class="consent-box">
                        <div class="consent-text">{{ consent_text }}</div>
                        <div style="border-top: 1px dashed #d8b4fe; padding-top: 0.9rem; margin-bottom: 0.85rem;">
                            <div style="font-size: 0.8rem; font-weight: 800; color: #702e5e; margin-bottom: 0.55rem;">✍️ Firma Digital del Consultante</div>
                            <div class="grid-2">
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="firma-nombre">Nombre y Apellido completo {% if consent_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="text" id="firma-nombre" placeholder="Ej. María Alejandra Pérez" {% if consent_required %}required{% endif %}>
                                </div>
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="firma-cedula">Cédula / Documento {% if consent_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="text" id="firma-cedula" placeholder="Ej. V-25123456" {% if consent_required %}required{% endif %}>
                                </div>
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="firma-fecha">Fecha {% if consent_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="date" id="firma-fecha" {% if consent_required %}required{% endif %}>
                                </div>
                            </div>
                        </div>
                        <label class="consent-check">
                            <input type="checkbox" id="consent-checkbox" {% if consent_required %}required{% endif %}>
                            <span>He leído, comprendo y firmo digitalmente el consentimiento informado y el tratamiento confidencial de mis datos.</span>
                        </label>
                    </div>
                </div>
                {% endif %}

                {% if encuadre_active and encuadre_text %}
                <div class="card">
                    <h3 class="section-title" style="color: #0369a1;">📋 Encuadre Terapéutico</h3>
                    <div class="consent-box" style="background: #f0f9ff; border-color: #bae6fd;">
                        <div class="consent-text" style="max-height: 290px; overflow-y: auto; padding-right: 0.45rem;">{{ encuadre_text }}</div>
                        <div style="border-top: 1px dashed #7dd3fc; padding-top: 0.9rem; margin-bottom: 0.85rem;">
                            <div style="font-size: 0.8rem; font-weight: 800; color: #0369a1; margin-bottom: 0.55rem;">✍️ Aceptación y Firma Digital del Encuadre Terapéutico</div>
                            <div class="grid-2">
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="encuadre-firma-nombre">Nombre {% if encuadre_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="text" id="encuadre-firma-nombre" placeholder="Ej. María Alejandra" {% if encuadre_required %}required{% endif %}>
                                </div>
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="encuadre-firma-apellido">Apellido {% if encuadre_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="text" id="encuadre-firma-apellido" placeholder="Ej. Pérez Gómez" {% if encuadre_required %}required{% endif %}>
                                </div>
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="encuadre-firma-cedula">Cédula / Documento {% if encuadre_required %}<span class="req">*</span>{% endif %}</label>
                                    <input type="text" id="encuadre-firma-cedula" placeholder="Ej. V-25123456" {% if encuadre_required %}required{% endif %}>
                                </div>
                                <div class="field-group" style="margin-bottom: 0;">
                                    <label class="field-label" for="encuadre-firma-fechahora">Fecha y hora de aceptación</label>
                                    <input type="text" id="encuadre-firma-fechahora" readonly style="background: #e0f2fe; color: #0c4a6e; font-weight: 700; cursor: default;">
                                </div>
                            </div>
                        </div>
                        <label class="consent-check">
                            <input type="checkbox" id="encuadre-checkbox" {% if encuadre_required %}required{% endif %}>
                            <span>He leído, comprendo y acepto los términos del Encuadre Terapéutico, registrando mi nombre, apellido, cédula, fecha y hora de aceptación.</span>
                        </label>
                    </div>
                </div>
                {% endif %}

                <div id="form-error" class="err-box"></div>
                <button type="submit" id="submit-btn" class="submit-btn">🔒 Enviar Pre-entrevista Confidencial</button>
            </form>
        </div>

        <div id="success-wrapper" class="card success-card">
            <div class="check">✅</div>
            <h2 style="margin:0 0 0.5rem 0; color:#065f46;">¡Pre-entrevista enviada con éxito!</h2>
            <p id="success-message" style="color:#334155; font-size:0.95rem; line-height:1.55; max-width:480px; margin:0 auto;">
                Tus respuestas se guardaron de forma segura y confidencial en tu historia clínica con <strong>{{ psych.nombre }}</strong>.
            </p>
        </div>
    </div>

    <script>
        const API_PREFIX = {{ api_prefix|tojson }};
        const CONFIG = {{ config_json|safe }};
        const PSYCH_NAME = {{ psych.nombre|tojson }};
        let EXISTING_PATIENT_FOUND = {{ 'true' if linked_existing else 'false' }};

        const SECTION_META = {
            personal: { title: '👤 Datos Personales' },
            clinico: { title: '🩺 Antecedentes Médicos y Psicológicos' },
            emergencia: { title: '🚨 Contacto de Emergencia' },
            adicional: { title: '📝 Información Adicional' }
        };

        function escapeHtml(str) {
            return String(str || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
        }

        function renderForm() {
            const root = document.getElementById('dynamic-sections');
            const enabledFields = (CONFIG.campos || []).filter(f => f.enabled);
            const grouped = { personal: [], clinico: [], emergencia: [], adicional: [] };
            enabledFields.forEach(f => {
                const sec = grouped[f.section] ? f.section : 'adicional';
                grouped[sec].push(f);
            });

            let html = '';
            ['personal', 'clinico', 'emergencia', 'adicional'].forEach(secKey => {
                const list = grouped[secKey];
                if (!list || list.length === 0) return;
                html += `<div class="card"><h3 class="section-title">${SECTION_META[secKey].title}</h3>`;
                list.forEach(f => {
                    const id = `fld_${f.key}`;
                    const reqMark = f.required ? '<span class="req">*</span>' : '';
                    const reqAttr = (f.required && !EXISTING_PATIENT_FOUND) ? 'required' : '';
                    const helpHtml = f.help ? `<div class="field-help">${escapeHtml(f.help)}</div>` : '';
                    let inputHtml = '';
                    if (f.key === 'telefono') {
                        inputHtml = `
                            <div style="display:flex;gap:0.45rem;align-items:stretch;">
                                <select id="fld_telefono_prefix" aria-label="Prefijo de país" style="width:118px;flex-shrink:0;font-weight:700;">
                                    <option value="+58">🇻🇪 +58</option>
                                    <option value="+57">🇨🇴 +57</option>
                                    <option value="+51">🇵🇪 +51</option>
                                    <option value="+56">🇨🇱 +56</option>
                                    <option value="+54">🇦🇷 +54</option>
                                    <option value="+52">🇲🇽 +52</option>
                                    <option value="+593">🇪🇨 +593</option>
                                    <option value="+34">🇪🇸 +34</option>
                                    <option value="+1">🇺🇸 +1</option>
                                    <option value="+507">🇵🇦 +507</option>
                                    <option value="+1809">🇩🇴 +1809</option>
                                    <option value="+598">🇺🇾 +598</option>
                                    <option value="+506">🇨🇷 +506</option>
                                    <option value="+55">🇧🇷 +55</option>
                                    <option value="+351">🇵🇹 +351</option>
                                    <option value="+595">🇵🇾 +595</option>
                                    <option value="+591">🇧🇴 +591</option>
                                    <option value="+44">🇬🇧 +44</option>
                                    <option value="">🌐 Otro</option>
                                </select>
                                <input type="tel" id="${id}" name="${escapeHtml(f.key)}" placeholder="Ej. 4123456789" style="flex:1;min-width:0;" ${reqAttr}>
                            </div>`;
                    } else if (f.type === 'textarea') {
                        inputHtml = `<textarea id="${id}" name="${escapeHtml(f.key)}" ${reqAttr}></textarea>`;
                    } else if (f.type === 'select' && Array.isArray(f.options) && f.options.length > 0) {
                        inputHtml = `<select id="${id}" name="${escapeHtml(f.key)}" ${reqAttr}><option value="">Seleccionar...</option>${f.options.map(o => `<option value="${escapeHtml(o)}">${escapeHtml(o)}</option>`).join('')}</select>`;
                    } else {
                        const t = ['number','date','email'].includes(f.type) ? f.type : 'text';
                        inputHtml = `<input type="${t}" id="${id}" name="${escapeHtml(f.key)}" ${reqAttr}>`;
                    }
                    const cedulaExtra = f.key === 'cedula'
                        ? `<div id="cedula-found-banner" class="cedula-banner">✅ Ya encontramos tu registro previo con ${escapeHtml(PSYCH_NAME)}. Completa o actualiza los campos que necesites; los campos que dejes en blanco conservarán la información que ya teníamos guardada.</div>`
                        : '';
                    html += `<div class="field-group"><label class="field-label" for="${id}">${escapeHtml(f.label)}${reqMark}</label>${helpHtml}${inputHtml}${cedulaExtra}</div>`;
                });
                html += `</div>`;
            });
            root.innerHTML = html;

            if (EXISTING_PATIENT_FOUND) {
                const banner = document.getElementById('cedula-found-banner');
                if (banner) banner.style.display = 'block';
            }

            // Verificar cédula al salir del campo para evitar duplicados
            const cedInput = document.getElementById('fld_cedula');
            if (cedInput) {
                let lastChecked = '';
                const checkCed = async () => {
                    const val = cedInput.value.trim();
                    if (!val || val === lastChecked || val.length < 4) return;
                    lastChecked = val;
                    try {
                        const res = await fetch(`${API_PREFIX}/check-cedula`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ cedula: val })
                        });
                        const data = await res.json();
                        const banner = document.getElementById('cedula-found-banner');
                        if (data && data.exists) {
                            EXISTING_PATIENT_FOUND = true;
                            const filledSet = new Set(Array.isArray(data.filled_fields) ? data.filled_fields : []);
                            let hiddenCount = 0;
                            (CONFIG.campos || []).filter(f => f.enabled).forEach(f => {
                                if (f.key === 'cedula') return;
                                const el = document.getElementById(`fld_${f.key}`);
                                if (!el) return;
                                const grp = el.closest('.field-group');

                                // Mostrar Nombres y Apellidos precargados pero bloqueados para confirmar identidad
                                if ((f.key === 'nombres' && data.nombres) || (f.key === 'apellidos' && data.apellidos)) {
                                    el.value = f.key === 'nombres' ? data.nombres : data.apellidos;
                                    el.readOnly = true;
                                    el.removeAttribute('required');
                                    el.style.background = '#f1f5f9';
                                    el.style.color = '#334155';
                                    el.style.cursor = 'not-allowed';
                                    if (grp) grp.style.display = '';
                                    return;
                                }

                                if (filledSet.has(f.key)) {
                                    el.removeAttribute('required');
                                    if (grp) grp.style.display = 'none';
                                    hiddenCount++;
                                } else {
                                    if (grp) grp.style.display = '';
                                }
                            });
                            // Ocultar secciones completas si todos sus campos ya estaban llenos
                            document.querySelectorAll('#dynamic-sections .card').forEach(card => {
                                const visibleGroups = [...card.querySelectorAll('.field-group')].filter(g => g.style.display !== 'none');
                                card.style.display = visibleGroups.length > 0 ? '' : 'none';
                            });
                            if (banner) {
                                banner.innerHTML = hiddenCount > 0
                                    ? `✅ Ya encontramos tu registro previo con ${escapeHtml(PSYCH_NAME)}. Ocultamos los <strong>${hiddenCount} campos</strong> que ya teníamos guardados; solo completa los datos que faltan abajo.`
                                    : `✅ Ya encontramos tu registro previo con ${escapeHtml(PSYCH_NAME)}. Completa los datos que faltan abajo.`;
                                banner.style.display = 'block';
                            }
                        }
                    } catch (e) {}
                };
                cedInput.addEventListener('blur', checkCed);
            }

            // Autocalcular edad al seleccionar fecha de nacimiento
            const dobInput = document.getElementById('fld_fecha_nacimiento');
            const ageInput = document.getElementById('fld_edad');
            if (dobInput && ageInput) {
                dobInput.addEventListener('change', () => {
                    if (!dobInput.value) return;
                    const dob = new Date(dobInput.value + 'T00:00:00');
                    const now = new Date();
                    let age = now.getFullYear() - dob.getFullYear();
                    const m = now.getMonth() - dob.getMonth();
                    if (m < 0 || (m === 0 && now.getDate() < dob.getDate())) age--;
                    if (age >= 0 && age < 130) ageInput.value = age;
                });
            }
        }

        document.getElementById('preentrevista-form').addEventListener('submit', async (e) => {
            e.preventDefault();
            const errBox = document.getElementById('form-error');
            const btn = document.getElementById('submit-btn');
            errBox.style.display = 'none';

            const answers = {};
            (CONFIG.campos || []).filter(f => f.enabled).forEach(f => {
                const el = document.getElementById(`fld_${f.key}`);
                if (!el) return;
                let val = el.value.trim();
                if (f.key === 'telefono' && val) {
                    const pref = document.getElementById('fld_telefono_prefix')?.value || '';
                    if (val.startsWith('+')) {
                        val = '+' + val.replace(/\D/g, '');
                    } else if (pref) {
                        const prefDigits = pref.replace(/\D/g, '');
                        let digits = val.replace(/\D/g, '');
                        if (digits.startsWith(prefDigits) && digits.length >= prefDigits.length + 7) {
                            val = '+' + digits;
                        } else {
                            digits = digits.replace(/^0+/, '');
                            val = digits ? ('+' + prefDigits + digits) : '';
                        }
                    }
                }
                answers[f.key] = val;
            });
            const consentEl = document.getElementById('consent-checkbox');
            const consentAccepted = consentEl ? consentEl.checked : false;
            const firmaNombre = document.getElementById('firma-nombre')?.value?.trim() || '';
            const firmaCedula = document.getElementById('firma-cedula')?.value?.trim() || '';
            const firmaFecha = document.getElementById('firma-fecha')?.value?.trim() || '';
            const encEl = document.getElementById('encuadre-checkbox');
            const encAccepted = encEl ? encEl.checked : false;
            const encFirmaNombre = document.getElementById('encuadre-firma-nombre')?.value?.trim() || '';
            const encFirmaApellido = document.getElementById('encuadre-firma-apellido')?.value?.trim() || '';
            const encFirmaCedula = document.getElementById('encuadre-firma-cedula')?.value?.trim() || '';

            btn.disabled = true;
            btn.textContent = 'Enviando de forma segura...';
            try {
                const res = await fetch(`${API_PREFIX}/submit`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        answers,
                        consent_accepted: consentAccepted,
                        firma_nombre: firmaNombre,
                        firma_cedula: firmaCedula,
                        firma_fecha: firmaFecha,
                        encuadre_accepted: encAccepted,
                        encuadre_firma_nombre: encFirmaNombre,
                        encuadre_firma_apellido: encFirmaApellido,
                        encuadre_firma_cedula: encFirmaCedula,
                        zona_horaria: (Intl && Intl.DateTimeFormat ? Intl.DateTimeFormat().resolvedOptions().timeZone : '') || ''
                    })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'No se pudo enviar la pre-entrevista.');
                document.getElementById('form-wrapper').style.display = 'none';
                document.getElementById('success-wrapper').style.display = 'block';
                window.scrollTo({ top: 0, behavior: 'smooth' });
            } catch (err) {
                errBox.textContent = err.message || 'Ocurrió un error al enviar.';
                errBox.style.display = 'block';
                btn.disabled = false;
                btn.textContent = '🔒 Enviar Pre-entrevista Confidencial';
            }
        });

        renderForm();
        (function initFirmaFechaYPrefijo() {
            const pad2 = n => String(n).padStart(2, '0');
            const formatNowDateTime = () => {
                const now = new Date();
                return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())} ${pad2(now.getHours())}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())}`;
            };
            const f = document.getElementById('firma-fecha');
            if (f && !f.value) {
                const now = new Date();
                f.value = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`;
            }
            const encDtEl = document.getElementById('encuadre-firma-fechahora');
            if (encDtEl) {
                encDtEl.value = formatNowDateTime();
                setInterval(() => { encDtEl.value = formatNowDateTime(); }, 1000);
            }
            const prefSel = document.getElementById('fld_telefono_prefix');
            if (prefSel) {
                const tz = (Intl && Intl.DateTimeFormat ? Intl.DateTimeFormat().resolvedOptions().timeZone : '') || '';
                const map = {
                    'America/Caracas': '+58', 'America/Bogota': '+57', 'America/Lima': '+51',
                    'America/Santiago': '+56', 'America/Argentina/Buenos_Aires': '+54', 'America/Buenos_Aires': '+54',
                    'America/Mexico_City': '+52', 'America/Guayaquil': '+593', 'Europe/Madrid': '+34',
                    'Atlantic/Canary': '+34', 'America/New_York': '+1', 'America/Chicago': '+1',
                    'America/Denver': '+1', 'America/Los_Angeles': '+1', 'America/Miami': '+1',
                    'America/Panama': '+507', 'America/Santo_Domingo': '+1809', 'America/Montevideo': '+598',
                    'America/Costa_Rica': '+506', 'America/Sao_Paulo': '+55', 'Europe/Lisbon': '+351',
                    'America/Asuncion': '+595', 'America/La_Paz': '+591', 'Europe/London': '+44'
                };
                let pref = map[tz] || '';
                if (!pref && tz.startsWith('America/Argentina/')) pref = '+54';
                if (!pref && (tz.startsWith('America/Mexico') || tz.startsWith('Mexico/'))) pref = '+52';
                if (pref && [...prefSel.options].some(o => o.value === pref)) prefSel.value = pref;
            }
        })();
    </script>
</body>
</html>
"""


@preentrevista_bp.route('/api/patients/<int:patient_id>/consentimiento/imprimir', methods=['GET'])
@login_required
def print_patient_signed_consent(patient_id):
    """Muestra un documento oficial imprimible / exportable a PDF del Consentimiento Informado firmado."""
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("""
        SELECT id, nombres, apellidos, cedula, psicologo_id,
               consentimiento_preentrevista_fecha, consentimiento_preentrevista_json,
               terminos_aceptados, fecha_aceptacion_terminos, encuadre_aceptacion_json
        FROM pacientes
        WHERE id = ? AND (psicologo_id = ? OR psicologo_id IS NULL)
    """, (patient_id, psic_id))
    row = cursor.fetchone()
    if not row:
        return "Paciente no encontrado.", 404

    p = dict(row)
    psych = get_psych_display_info(cursor, p.get("psicologo_id") or psic_id)
    snap = {}
    if p.get("consentimiento_preentrevista_json"):
        try:
            snap = json.loads(p["consentimiento_preentrevista_json"])
        except Exception:
            snap = {}

    enc_snap = {}
    if p.get("encuadre_aceptacion_json"):
        try:
            enc_snap = json.loads(p["encuadre_aceptacion_json"])
        except Exception:
            enc_snap = {}

    if not snap and not p.get("consentimiento_preentrevista_fecha") and not enc_snap:
        return render_template_string(PUBLIC_ERROR_HTML, error_message="Este paciente aún no tiene un consentimiento informado ni encuadre firmado en pre-entrevista."), 200

    has_consent = bool(snap or p.get("consentimiento_preentrevista_fecha"))
    texto_firmado = snap.get("texto_firmado") or DEFAULT_CONSENTIMIENTO_TEXTO.replace("{psicologo}", psych["nombre"])
    firma_nombre = snap.get("firma_nombre") or f"{p.get('nombres') or ''} {p.get('apellidos') or ''}".strip()
    firma_cedula = snap.get("firma_cedula") or p.get("cedula") or "N/A"
    firma_fecha = snap.get("fecha_hora_aceptacion") or snap.get("firma_fecha") or (str(p.get("consentimiento_preentrevista_fecha") or "").split("T")[0])
    ts_srv = snap.get("timestamp_servidor") or p.get("consentimiento_preentrevista_fecha") or ""
    psic_nombre = snap.get("psicologo_nombre") or enc_snap.get("psicologo_nombre") or psych["nombre"]
    psic_role = snap.get("psicologo_nomenclatura") or enc_snap.get("psicologo_nomenclatura") or psych["nomenclatura"]

    has_encuadre = bool(enc_snap)
    encuadre_texto = enc_snap.get("texto_firmado") or ""
    encuadre_nombre = enc_snap.get("firma_nombre_completo") or f"{enc_snap.get('firma_nombre') or ''} {enc_snap.get('firma_apellido') or ''}".strip() or firma_nombre
    encuadre_cedula = enc_snap.get("firma_cedula") or p.get("cedula") or "N/A"
    encuadre_fecha_hora = enc_snap.get("fecha_hora_aceptacion") or p.get("fecha_aceptacion_terminos") or ""
    encuadre_ts = enc_snap.get("timestamp_servidor") or ""

    return render_template_string(
        SIGNED_CONSENT_PRINT_HTML,
        psic_nombre=psic_nombre,
        psic_role=psic_role,
        has_consent=has_consent,
        texto_firmado=texto_firmado,
        firma_nombre=firma_nombre,
        firma_cedula=firma_cedula,
        firma_fecha=firma_fecha,
        ts_srv=ts_srv,
        has_encuadre=has_encuadre,
        encuadre_texto=encuadre_texto,
        encuadre_nombre=encuadre_nombre,
        encuadre_cedula=encuadre_cedula,
        encuadre_fecha_hora=encuadre_fecha_hora,
        encuadre_ts=encuadre_ts,
        patient_id=patient_id
    )


SIGNED_CONSENT_PRINT_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Consentimiento Informado — {{ firma_nombre }}</title>
    <style>
        body { margin: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background: #f1f5f9; color: #0f172a; padding: 1.5rem; }
        .toolbar { max-width: 760px; margin: 0 auto 1rem; display: flex; justify-content: flex-end; gap: 0.5rem; }
        .btn { padding: 0.55rem 1.15rem; border-radius: 10px; border: none; font-weight: 700; font-size: 0.88rem; cursor: pointer; }
        .btn-primary { background: #702e5e; color: #ffffff; }
        .btn-secondary { background: #ffffff; color: #334155; border: 1px solid #cbd5e1; }
        .sheet { max-width: 760px; margin: 0 auto; background: #ffffff; border-radius: 16px; padding: 2.2rem 2.4rem; box-shadow: 0 10px 30px rgba(15,23,42,0.08); border: 1px solid #e2e8f0; }
        .header { border-bottom: 2px solid #702e5e; padding-bottom: 1rem; margin-bottom: 1.5rem; display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 0.75rem; }
        .header h1 { margin: 0; font-size: 1.35rem; color: #702e5e; }
        .header .sub { font-size: 0.86rem; color: #475569; font-weight: 600; margin-top: 0.2rem; }
        .badge { background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 4px 12px; border-radius: 999px; font-size: 0.78rem; font-weight: 800; }
        .body-text { font-size: 0.96rem; line-height: 1.7; color: #1e293b; white-space: pre-line; margin-bottom: 2rem; }
        .sig-box { background: #faf8fc; border: 1.5px solid #e9d5ff; border-radius: 12px; padding: 1.25rem 1.4rem; }
        .sig-title { font-size: 0.85rem; font-weight: 800; color: #702e5e; margin-bottom: 0.85rem; text-transform: uppercase; letter-spacing: 0.03em; }
        .sig-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 0.85rem; }
        .sig-label { font-size: 0.74rem; color: #64748b; font-weight: 700; text-transform: uppercase; }
        .sig-val { font-size: 0.98rem; font-weight: 800; color: #0f172a; margin-top: 0.15rem; }
        .meta-foot { margin-top: 1.25rem; padding-top: 0.85rem; border-top: 1px dashed #cbd5e1; font-size: 0.74rem; color: #64748b; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 0.5rem; }
        @media print {
            body { background: #ffffff; padding: 0; }
            .toolbar { display: none !important; }
            .sheet { box-shadow: none; border: none; padding: 1rem; }
        }
    </style>
</head>
<body>
    <div class="toolbar">
        <button class="btn btn-secondary" onclick="window.close()">Cerrar</button>
        <button class="btn btn-primary" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
    </div>
    <div class="sheet">
        {% if has_consent %}
        <div class="header">
            <div>
                <h1>Consentimiento Informado y Confidencialidad</h1>
                <div class="sub">{{ psic_nombre }} · {{ psic_role }}</div>
            </div>
            <span class="badge">✅ Firmado Digitalmente</span>
        </div>

        <div class="body-text">{{ texto_firmado }}</div>

        <div class="sig-box">
            <div class="sig-title">Registro de Firma Digital del Consultante</div>
            <div class="sig-grid">
                <div>
                    <div class="sig-label">Nombre y Apellido</div>
                    <div class="sig-val">{{ firma_nombre }}</div>
                </div>
                <div>
                    <div class="sig-label">Cédula / Documento</div>
                    <div class="sig-val">{{ firma_cedula }}</div>
                </div>
                <div>
                    <div class="sig-label">Fecha y Hora de Firma</div>
                    <div class="sig-val">{{ firma_fecha }}</div>
                </div>
            </div>
            <div class="meta-foot">
                <span>Expediente #P-{{ patient_id }}</span>
                <span>Registro electrónico: {{ ts_srv }}</span>
            </div>
        </div>
        {% endif %}

        {% if has_encuadre %}
        <div style="{% if has_consent %}margin-top: 2.2rem; padding-top: 2rem; border-top: 2px dashed #cbd5e1;{% endif %}">
            <div class="header" style="border-bottom-color: #0369a1;">
                <div>
                    <h1 style="color: #0369a1;">Encuadre Terapéutico</h1>
                    <div class="sub">{{ psic_nombre }} · {{ psic_role }}</div>
                </div>
                <span class="badge">✅ Aceptado y Firmado</span>
            </div>

            <div class="body-text">{{ encuadre_texto }}</div>

            <div class="sig-box" style="background: #f0f9ff; border-color: #bae6fd;">
                <div class="sig-title" style="color: #0369a1;">Registro de Aceptación del Encuadre Terapéutico</div>
                <div class="sig-grid">
                    <div>
                        <div class="sig-label">Nombre y Apellido</div>
                        <div class="sig-val">{{ encuadre_nombre }}</div>
                    </div>
                    <div>
                        <div class="sig-label">Cédula / Documento</div>
                        <div class="sig-val">{{ encuadre_cedula }}</div>
                    </div>
                    <div>
                        <div class="sig-label">Fecha y Hora de Aceptación</div>
                        <div class="sig-val">{{ encuadre_fecha_hora }}</div>
                    </div>
                </div>
                <div class="meta-foot">
                    <span>Expediente #P-{{ patient_id }}</span>
                    <span>Registro electrónico: {{ encuadre_ts or encuadre_fecha_hora }}</span>
                </div>
            </div>
        </div>
        {% endif %}
    </div>
</body>
</html>
"""


# =========================================================================
# LISTADO DE CONSENTIMIENTOS INFORMADOS Y GENERADOR DE NÓMINA EXCEL
# =========================================================================

NOMINA_COLUMNS_CATALOG = [
    ('nombres', 'Nombre(s)'),
    ('apellidos', 'Apellido(s)'),
    ('cedula', 'Cédula / ID'),
    ('email', 'Correo Electrónico'),
    ('telefono', 'Teléfono'),
    ('ultima_atencion', 'Última Fecha de Atención'),
    ('total_sesiones', 'Total Sesiones Realizadas'),
    ('edad', 'Edad'),
    ('fecha_nacimiento', 'Fecha de Nacimiento'),
    ('genero', 'Género'),
    ('pronombre', 'Pronombre'),
    ('pais', 'País'),
    ('residencia_actual', 'Residencia Actual'),
    ('ocupacion', 'Ocupación'),
    ('nivel_academico', 'Nivel Académico'),
    ('estado_civil', 'Estado Civil / Relacional'),
    ('etiqueta', 'Etiqueta(s)'),
    ('estado', 'Estado del Expediente'),
    ('fecha_registro', 'Fecha de Registro'),
    ('saldo_prepagado', 'Sesiones Prepagadas Disponibles'),
    ('deuda_pendiente', 'Deuda Pendiente'),
    ('consentimiento_firmado', 'Consentimiento Informado'),
]


@preentrevista_bp.route('/api/patients/consentimientos', methods=['GET'])
@login_required
def list_signed_consents():
    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    cursor.execute("""
        SELECT id, nombres, apellidos, cedula, telefono, email, etiqueta,
               consentimiento_preentrevista_fecha, consentimiento_preentrevista_json
        FROM pacientes
        WHERE psicologo_id = ?
          AND (estado IS NULL OR estado != 'Archivado')
          AND (
              (consentimiento_preentrevista_fecha IS NOT NULL AND TRIM(consentimiento_preentrevista_fecha) != '')
              OR (consentimiento_preentrevista_json IS NOT NULL AND TRIM(consentimiento_preentrevista_json) != '')
          )
        ORDER BY COALESCE(consentimiento_preentrevista_fecha, '') DESC, id DESC
    """, (psic_id,))
    items = []
    for r in cursor.fetchall():
        snap = {}
        try:
            snap = json.loads(r['consentimiento_preentrevista_json'] or '{}') if r['consentimiento_preentrevista_json'] else {}
        except Exception:
            snap = {}
        fecha_firma = snap.get('firma_fecha') or str(r['consentimiento_preentrevista_fecha'] or '').split('T')[0]
        items.append({
            'id': r['id'],
            'nombres': r['nombres'] or '',
            'apellidos': r['apellidos'] or '',
            'cedula': r['cedula'] or '',
            'etiqueta': r['etiqueta'] or '',
            'firma_nombre': snap.get('firma_nombre') or f"{r['nombres'] or ''} {r['apellidos'] or ''}".strip(),
            'firma_cedula': snap.get('firma_cedula') or (r['cedula'] or ''),
            'firma_fecha': fecha_firma,
            'print_url': f"/api/patients/{r['id']}/consentimiento/imprimir"
        })
    return jsonify(items)


@preentrevista_bp.route('/api/patients/nomina/export', methods=['POST'])
@login_required
def export_patients_nomina_excel():
    import io
    from flask import send_file

    db = get_db()
    cursor = db.cursor()
    ensure_preentrevista_schema(cursor, db)
    psic_id = session.get('user_id', 1)

    data = request.json or {}
    req_cols = data.get('columns') if isinstance(data.get('columns'), list) else []
    etiqueta_filter = str(data.get('etiqueta') or '').strip()
    estado_filter = str(data.get('estado') or 'todos').strip()

    valid_map = dict(NOMINA_COLUMNS_CATALOG)
    selected_cols = [c for c in req_cols if c in valid_map]
    if not selected_cols:
        selected_cols = ['nombres', 'apellidos', 'cedula', 'email', 'telefono', 'ultima_atencion']

    cursor.execute("""
        SELECT p.*,
               (SELECT MAX(s.fecha) FROM sesiones s WHERE s.paciente_id = p.id AND s.estado = 'Realizada') AS max_ses_fecha,
               (SELECT COUNT(*) FROM sesiones s WHERE s.paciente_id = p.id AND s.estado = 'Realizada') AS cnt_sesiones,
               (SELECT MAX(af.fecha) FROM agenda_finanzas af
                WHERE af.paciente_id = p.id
                  AND (af.estado_pago IS NULL OR (af.estado_pago NOT LIKE 'Cancelada%' AND af.estado_pago != 'Reprogramada'))
                  AND af.fecha <= DATE('now')) AS max_ag_fecha,
               (SELECT COALESCE(SUM(af.cantidad_sesiones), 0) FROM agenda_finanzas af
                WHERE af.paciente_id = p.id AND af.estado_pago = 'Prepagada' AND af.control_uso = 'No consumida') AS saldo_prepagado,
               (SELECT COALESCE(SUM(af.monto), 0) FROM agenda_finanzas af
                WHERE af.paciente_id = p.id AND af.estado_pago IN ('Pendiente', 'Cancelada sin aviso')) AS deuda_pendiente
        FROM pacientes p
        WHERE p.psicologo_id = ?
          AND (p.estado IS NULL OR p.estado != 'Archivado')
        ORDER BY p.apellidos ASC, p.nombres ASC
    """, (psic_id,))
    raw_rows = cursor.fetchall()

    filtered = []
    for r in raw_rows:
        d = dict(r)
        st = (d.get('estado') or 'Activo').strip()
        if estado_filter and estado_filter.lower() != 'todos':
            if st.lower() != estado_filter.lower():
                continue
        if etiqueta_filter:
            pat_tags = [t.strip().lower() for t in str(d.get('etiqueta') or '').replace('·', ',').split(',') if t.strip()]
            if etiqueta_filter == '__sin_etiqueta__':
                if pat_tags:
                    continue
            elif etiqueta_filter.lower() not in pat_tags:
                continue

        d['ultima_atencion'] = d.get('max_ses_fecha') or d.get('max_ag_fecha') or 'Sin atención'
        d['total_sesiones'] = int(d.get('cnt_sesiones') or 0)
        d['saldo_prepagado'] = int(d.get('saldo_prepagado') or 0)
        deuda_val = float(d.get('deuda_pendiente') or 0.0)
        d['deuda_pendiente'] = round(deuda_val, 2) if deuda_val > 0 else 0
        has_cons = bool((d.get('consentimiento_preentrevista_fecha') or '').strip() or (d.get('consentimiento_preentrevista_json') or '').strip())
        c_fecha = str(d.get('consentimiento_preentrevista_fecha') or '').split('T')[0]
        d['consentimiento_firmado'] = f"Sí ({c_fecha})" if (has_cons and c_fecha) else ('Sí' if has_cons else 'No')
        if d.get('fecha_registro'):
            d['fecha_registro'] = str(d['fecha_registro'])[:10]
        filtered.append(d)

    today_tag = datetime.datetime.now().strftime('%Y-%m-%d')

    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Nómina de Pacientes"

        hdr_fill = PatternFill(start_color="722F80", end_color="722F80", fill_type="solid")
        hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        zebra_fill = PatternFill(start_color="FAF5FF", end_color="FAF5FF", fill_type="solid")
        thin_border = Border(
            left=Side(style='thin', color='E2E8F0'),
            right=Side(style='thin', color='E2E8F0'),
            top=Side(style='thin', color='E2E8F0'),
            bottom=Side(style='thin', color='E2E8F0'),
        )

        headers = [valid_map[c] for c in selected_cols]
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = thin_border
        ws.row_dimensions[1].height = 24

        for row_idx, item in enumerate(filtered, start=2):
            vals = [item.get(c, '') if item.get(c) is not None else '' for c in selected_cols]
            ws.append(vals)
            for col_idx in range(1, len(selected_cols) + 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.border = thin_border
                if row_idx % 2 == 1:
                    cell.fill = zebra_fill

        # Auto-ajustar ancho de columnas
        for col_idx, col_key in enumerate(selected_cols, start=1):
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            max_len = len(valid_map[col_key])
            for row_idx in range(2, len(filtered) + 2):
                v = str(ws.cell(row=row_idx, column=col_idx).value or '')
                if len(v) > max_len:
                    max_len = len(v)
            ws.column_dimensions[col_letter].width = min(max_len + 4, 42)

        ws.freeze_panes = "A2"

        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        return send_file(
            out,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=f"Nomina_Pacientes_{today_tag}.xlsx"
        )
    except Exception:
        import csv
        sio = io.StringIO()
        writer = csv.writer(sio)
        writer.writerow([valid_map[c] for c in selected_cols])
        for item in filtered:
            writer.writerow([item.get(c, '') if item.get(c) is not None else '' for c in selected_cols])
        mem = io.BytesIO(('\ufeff' + sio.getvalue()).encode('utf-8'))
        return send_file(
            mem,
            mimetype='text/csv; charset=utf-8',
            as_attachment=True,
            download_name=f"Nomina_Pacientes_{today_tag}.csv"
        )
