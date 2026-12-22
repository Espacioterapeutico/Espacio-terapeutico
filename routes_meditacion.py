import os
import uuid
import sqlite3
import json
from datetime import datetime
from functools import wraps
from flask import Blueprint, request, jsonify, render_template, current_app, redirect, session, g
from werkzeug.utils import secure_filename

meditaciones_bp = Blueprint('meditaciones', __name__)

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

def is_superadmin_user():
    role = session.get('role', '')
    username = session.get('username', '').lower()
    user_id = session.get('user_id')
    return (role in ['admin', 'superadmin']) or (username == 'pamoraro') or (user_id == 1)

def get_psicologo_id_filter():
    role = session.get('role')
    user_id = session.get('user_id')
    username = session.get('username', '')
    
    if (role in ['admin', 'superadmin']) and (username.lower() != 'pamoraro' and user_id != 1):
        return -1
        
    return user_id if user_id else 1

def ensure_meditaciones_tables(db=None):
    if db is None:
        db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cat_meditaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            psicologo_id INTEGER,
            titulo TEXT NOT NULL,
            tipo_contenido TEXT NOT NULL,
            url_contenido TEXT,
            es_publica INTEGER DEFAULT 0,
            fecha_creacion DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    try:
        cursor.execute("PRAGMA table_info(cat_meditaciones)")
        cols = [r[1] for r in cursor.fetchall()]
        if 'es_publica' not in cols:
            cursor.execute("ALTER TABLE cat_meditaciones ADD COLUMN es_publica INTEGER DEFAULT 0")
            db.commit()
    except Exception as _e:
        print("Aviso al verificar columna es_publica en cat_meditaciones:", _e)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS paciente_meditaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paciente_id INTEGER NOT NULL,
            psicologo_id INTEGER,
            meditacion_id INTEGER NOT NULL,
            hora_recordatorio TEXT,
            dias_semana_json TEXT DEFAULT '[1,2,3,4,5,6,7]',
            activa INTEGER DEFAULT 1,
            token_acceso TEXT UNIQUE,
            fecha_asignacion DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    try:
        cursor.execute("PRAGMA table_info(paciente_meditaciones)")
        cols = [r[1] for r in cursor.fetchall()]
        if 'dias_semana_json' not in cols:
            cursor.execute("ALTER TABLE paciente_meditaciones ADD COLUMN dias_semana_json TEXT DEFAULT '[1,2,3,4,5,6,7]'")
            db.commit()
    except Exception:
        pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS registro_meditaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asignacion_id INTEGER NOT NULL,
            paciente_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            completada INTEGER DEFAULT 0,
            animo_antes TEXT,
            animo_despues TEXT,
            comentarios TEXT,
            fecha_registro DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.commit()

ALLOWED_EXTENSIONS = {'mp3', 'wav', 'ogg', 'm4a'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ==========================================
# CATÁLOGO DE MEDITACIONES (PSICÓLOGO)
# ==========================================
@meditaciones_bp.route('/api/meditaciones', methods=['GET'])
@login_required
def get_catalogo():
    db = get_db()
    ensure_meditaciones_tables(db)
    cursor = db.cursor()
    user_id = session.get('user_id')
    is_super = is_superadmin_user()
    
    if is_super:
        cursor.execute("""
            SELECT m.*, TRIM(COALESCE(u.nombres, '') || ' ' || COALESCE(u.apellidos, '')) as autor_nombre
            FROM cat_meditaciones m
            LEFT JOIN usuarios u ON m.psicologo_id = u.id
            ORDER BY m.es_publica DESC, m.fecha_creacion DESC
        """)
    else:
        cursor.execute("""
            SELECT m.*, TRIM(COALESCE(u.nombres, '') || ' ' || COALESCE(u.apellidos, '')) as autor_nombre
            FROM cat_meditaciones m
            LEFT JOIN usuarios u ON m.psicologo_id = u.id
            WHERE m.psicologo_id = ? OR m.es_publica = 1 OR m.psicologo_id IS NULL
            ORDER BY m.es_publica DESC, m.fecha_creacion DESC
        """, (user_id,))
        
    rows = cursor.fetchall()
    meditaciones = []
    for r in rows:
        d = dict(r)
        d['es_publica'] = 1 if d.get('es_publica') else 0
        d['es_propia'] = (d.get('psicologo_id') == user_id)
        d['puede_editar'] = is_super or (d.get('psicologo_id') == user_id and not d['es_publica'])
        d['puede_publicar'] = is_super
        meditaciones.append(d)
        
    return jsonify({
        'meditaciones': meditaciones,
        'is_superadmin': is_super
    })

@meditaciones_bp.route('/api/meditaciones', methods=['POST'])
@login_required
def add_catalogo():
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter() or 1
    user_id = session.get('user_id')
    is_super = is_superadmin_user()
    
    titulo = request.form.get('titulo')
    tipo = request.form.get('tipo') # 'audio' o 'youtube'
    url_youtube = request.form.get('url_youtube')
    es_pub_raw = request.form.get('es_publica')
    es_publica = 1 if (is_super and es_pub_raw in ['1', 'true', 'on', True]) else 0
    
    if not titulo or not tipo:
        return jsonify({'error': 'Faltan campos obligatorios'}), 400
        
    url_contenido = ''
    if tipo == 'youtube':
        if not url_youtube:
            return jsonify({'error': 'Debe proveer el enlace de YouTube'}), 400
        url_contenido = url_youtube
    elif tipo == 'audio':
        if 'audio_file' not in request.files:
            return jsonify({'error': 'No se adjuntó archivo de audio'}), 400
        file = request.files['audio_file']
        if file.filename == '':
            return jsonify({'error': 'No seleccionó ningún archivo'}), 400
        if file and allowed_file(file.filename):
            ext = file.filename.rsplit('.', 1)[1].lower()
            filename = f"meditacion_{psic_id}_{uuid.uuid4().hex[:8]}.{ext}"
            
            upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'meditaciones')
            os.makedirs(upload_folder, exist_ok=True)
            
            filepath = os.path.join(upload_folder, filename)
            file.save(filepath)
            url_contenido = f"/static/uploads/meditaciones/{filename}"
        else:
            return jsonify({'error': 'Formato de audio no permitido'}), 400

    cursor.execute("""
        INSERT INTO cat_meditaciones (psicologo_id, titulo, tipo_contenido, url_contenido, es_publica)
        VALUES (?, ?, ?, ?, ?)
    """, (psic_id, titulo, tipo, url_contenido, es_publica))
    db.commit()
    
    return jsonify({'message': 'Meditación agregada al catálogo', 'id': cursor.lastrowid})

@meditaciones_bp.route('/api/meditaciones/<int:med_id>', methods=['PUT'])
@login_required
def update_catalogo(med_id):
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter() or 1
    user_id = session.get('user_id')
    is_super = is_superadmin_user()

    cursor.execute("SELECT id, psicologo_id, titulo, tipo_contenido, url_contenido, es_publica FROM cat_meditaciones WHERE id = ?", (med_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Meditación no encontrada'}), 404
    if not is_super and row['psicologo_id'] != user_id:
        return jsonify({'error': 'No tienes permisos para editar esta meditación.'}), 403

    titulo = (request.form.get('titulo') or '').strip()
    tipo = (request.form.get('tipo') or row['tipo_contenido'] or 'audio').strip()
    url_youtube = (request.form.get('url_youtube') or '').strip()
    es_pub_raw = request.form.get('es_publica')
    es_publica = (1 if es_pub_raw in ['1', 'true', 'on', True] else 0) if is_super else (row['es_publica'] or 0)

    if not titulo:
        return jsonify({'error': 'El título es obligatorio'}), 400

    old_url = row['url_contenido'] or ''
    url_contenido = old_url

    if tipo == 'youtube':
        if not url_youtube:
            return jsonify({'error': 'Debe proveer el enlace de YouTube'}), 400
        url_contenido = url_youtube
    elif tipo == 'audio':
        file = request.files.get('audio_file')
        if file and file.filename:
            if not allowed_file(file.filename):
                return jsonify({'error': 'Formato de audio no permitido'}), 400
            ext = file.filename.rsplit('.', 1)[1].lower()
            filename = f"meditacion_{psic_id}_{uuid.uuid4().hex[:8]}.{ext}"
            upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'meditaciones')
            os.makedirs(upload_folder, exist_ok=True)
            file.save(os.path.join(upload_folder, filename))
            url_contenido = f"/static/uploads/meditaciones/{filename}"
            # Limpiar archivo anterior si existía
            if old_url.startswith('/static/uploads/') and old_url != url_contenido:
                try:
                    old_fp = os.path.join(current_app.root_path, old_url.lstrip('/'))
                    if os.path.exists(old_fp):
                        os.remove(old_fp)
                except Exception:
                    pass
        elif row['tipo_contenido'] != 'audio' or not old_url:
            return jsonify({'error': 'Debes adjuntar un archivo de audio'}), 400

    cursor.execute("""
        UPDATE cat_meditaciones
        SET titulo = ?, tipo_contenido = ?, url_contenido = ?, es_publica = ?
        WHERE id = ?
    """, (titulo, tipo, url_contenido, es_publica, med_id))
    db.commit()
    return jsonify({'message': 'Meditación actualizada correctamente', 'id': med_id})

@meditaciones_bp.route('/api/meditaciones/<int:med_id>', methods=['DELETE'])
@login_required
def delete_catalogo(med_id):
    db = get_db()
    cursor = db.cursor()
    user_id = session.get('user_id')
    is_super = is_superadmin_user()
    
    cursor.execute("SELECT psicologo_id, url_contenido, tipo_contenido, es_publica FROM cat_meditaciones WHERE id = ?", (med_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Meditación no encontrada'}), 404
        
    if not is_super and row['psicologo_id'] != user_id:
        return jsonify({'error': 'No tienes permisos para eliminar este contenido oficial.'}), 403
        
    # Eliminar asignaciones vinculadas
    cursor.execute("DELETE FROM paciente_meditaciones WHERE meditacion_id = ?", (med_id,))
    
    # Eliminar meditación
    cursor.execute("DELETE FROM cat_meditaciones WHERE id = ?", (med_id,))
    db.commit()
    
    # Intentar borrar archivo físico
    if row['tipo_contenido'] == 'audio' and row['url_contenido'].startswith('/static/uploads/'):
        try:
            filepath = os.path.join(current_app.root_path, row['url_contenido'].lstrip('/'))
            if os.path.exists(filepath):
                os.remove(filepath)
        except Exception:
            pass
            
    return jsonify({'message': 'Meditación eliminada'})

@meditaciones_bp.route('/api/meditaciones/<int:med_id>/toggle-publica', methods=['POST'])
@login_required
def toggle_publica_meditacion(med_id):
    if not is_superadmin_user():
        return jsonify({'error': 'Solo el superadministrador puede habilitar o deshabilitar la visibilidad oficial de meditaciones.'}), 403
        
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, es_publica, titulo FROM cat_meditaciones WHERE id = ?", (med_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'error': 'Meditación no encontrada'}), 404
        
    current_status = 1 if row['es_publica'] else 0
    new_status = 0 if current_status == 1 else 1
    cursor.execute("UPDATE cat_meditaciones SET es_publica = ? WHERE id = ?", (new_status, med_id))
    db.commit()
    
    return jsonify({
        'success': True,
        'es_publica': new_status,
        'message': f"Meditación '{row['titulo']}' ahora es {'pública para todos los terapeutas' if new_status == 1 else 'privada (solo tú la ves)'}."
    })

# ==========================================
# ASIGNACIÓN A PACIENTES
# ==========================================
@meditaciones_bp.route('/api/pacientes/<int:paciente_id>/meditaciones', methods=['GET'])
@login_required
def get_paciente_meditaciones(paciente_id):
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute("""
        SELECT pm.id as asignacion_id, pm.hora_recordatorio, pm.activa, pm.token_acceso, pm.dias_semana_json,
               cm.id as meditacion_id, cm.titulo, cm.tipo_contenido, cm.url_contenido
        FROM paciente_meditaciones pm
        JOIN cat_meditaciones cm ON pm.meditacion_id = cm.id
        WHERE pm.paciente_id = ?
    """, (paciente_id,))
    asignaciones = [dict(row) for row in cursor.fetchall()]
    
    # Añadir rachas y completadas hoy
    today_str = datetime.now().strftime("%Y-%m-%d")
    for asig in asignaciones:
        cursor.execute("""
            SELECT completada, animo_antes, animo_despues FROM registro_meditaciones 
            WHERE asignacion_id = ? AND fecha = ?
        """, (asig['asignacion_id'], today_str))
        reg_hoy = cursor.fetchone()
        asig['completada_hoy'] = bool(reg_hoy and reg_hoy['completada'])
        asig['animo_antes'] = reg_hoy['animo_antes'] if reg_hoy else None
        asig['animo_despues'] = reg_hoy['animo_despues'] if reg_hoy else None
        
        # Calcular racha (días consecutivos completados hasta hoy/ayer)
        cursor.execute("""
            SELECT fecha, completada FROM registro_meditaciones
            WHERE asignacion_id = ? AND completada = 1
            ORDER BY fecha DESC LIMIT 30
        """, (asig['asignacion_id'],))
        regs = cursor.fetchall()
        racha = 0
        from datetime import timedelta
        check_dt = datetime.now().date()
        if not asig['completada_hoy']:
            check_dt -= timedelta(days=1)
            
        for r in regs:
            f = datetime.strptime(r['fecha'], "%Y-%m-%d").date()
            if f == check_dt:
                racha += 1
                check_dt -= timedelta(days=1)
            elif f > check_dt:
                pass # Ignorar futuros raros
            else:
                break
        asig['racha'] = racha
        
    return jsonify({'asignaciones': asignaciones})

@meditaciones_bp.route('/api/pacientes/<int:paciente_id>/meditaciones', methods=['POST'])
@login_required
def assign_meditacion(paciente_id):
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter() or 1
    
    data = request.json
    meditacion_id = data.get('meditacion_id')
    hora = data.get('hora_recordatorio')
    dias = data.get('dias_semana', [1, 2, 3, 4, 5, 6, 7])
    
    if not meditacion_id or not hora:
        return jsonify({'error': 'Debe seleccionar una meditación y una hora'}), 400
        
    if isinstance(hora, list):
        hora = ','.join(hora)
        
    token = str(uuid.uuid4())
    dias_json = json.dumps(dias) if isinstance(dias, list) else str(dias)
    
    cursor.execute("""
        INSERT INTO paciente_meditaciones (paciente_id, psicologo_id, meditacion_id, hora_recordatorio, dias_semana_json, token_acceso)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (paciente_id, psic_id, meditacion_id, hora, dias_json, token))
    cursor.execute("""
        INSERT INTO modulos_terapeuticos_paciente (paciente_id, modulo_clave, activo)
        VALUES (?, 'meditacion', 1)
        ON CONFLICT(paciente_id, modulo_clave) DO UPDATE SET activo = 1
    """, (paciente_id,))
    db.commit()
    
    return jsonify({'message': 'Meditación asignada al paciente'})

@meditaciones_bp.route('/api/pacientes/meditaciones/<int:asignacion_id>', methods=['PUT'])
@login_required
def edit_meditacion_assignment(asignacion_id):
    db = get_db()
    cursor = db.cursor()
    psic_id = get_psicologo_id_filter() or 1
    
    data = request.json
    meditacion_id = data.get('meditacion_id')
    hora = data.get('hora_recordatorio')
    dias = data.get('dias_semana')
    
    if not meditacion_id or not hora:
        return jsonify({'error': 'Debe seleccionar una meditación y una hora'}), 400
        
    if isinstance(hora, list):
        hora = ','.join(hora)
        
    dias_json = json.dumps(dias) if isinstance(dias, list) else (str(dias) if dias else '[1,2,3,4,5,6,7]')

    cursor.execute("""
        UPDATE paciente_meditaciones 
        SET meditacion_id = ?, hora_recordatorio = ?, dias_semana_json = ?
        WHERE id = ? AND psicologo_id = ?
    """, (meditacion_id, hora, dias_json, asignacion_id, psic_id))
    db.commit()
    
    if cursor.rowcount == 0:
        return jsonify({'error': 'Asignación no encontrada o sin permisos'}), 404
        
    return jsonify({'message': 'Asignación actualizada'})

@meditaciones_bp.route('/api/pacientes/meditaciones/<int:asignacion_id>', methods=['DELETE'])
@login_required
def unassign_meditacion(asignacion_id):
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute("SELECT paciente_id FROM paciente_meditaciones WHERE id = ?", (asignacion_id,))
    row = cursor.fetchone()
    pac_id = row['paciente_id'] if row else None
    
    cursor.execute("DELETE FROM registro_meditaciones WHERE asignacion_id = ?", (asignacion_id,))
    cursor.execute("DELETE FROM paciente_meditaciones WHERE id = ?", (asignacion_id,))
    
    if pac_id:
        cursor.execute("SELECT COUNT(*) as c FROM paciente_meditaciones WHERE paciente_id = ?", (pac_id,))
        c_row = cursor.fetchone()
        if c_row and c_row['c'] == 0:
            cursor.execute("UPDATE modulos_terapeuticos_paciente SET activo = 0 WHERE paciente_id = ? AND modulo_clave = 'meditacion'", (pac_id,))
            
    db.commit()
    return jsonify({'message': 'Asignación eliminada'})

# ==========================================
# PORTAL DEL PACIENTE (PÚBLICO CON TOKEN)
# ==========================================
@meditaciones_bp.route('/portal/meditacion/<token>', methods=['GET'])
def portal_meditacion_view(token):
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute("""
        SELECT pm.id as asignacion_id, pm.paciente_id, cm.titulo, cm.tipo_contenido, cm.url_contenido, p.nombres
        FROM paciente_meditaciones pm
        JOIN cat_meditaciones cm ON pm.meditacion_id = cm.id
        JOIN pacientes p ON pm.paciente_id = p.id
        WHERE pm.token_acceso = ? AND pm.activa = 1
    """, (token,))
    
    asig = cursor.fetchone()
    if not asig:
        return "Meditación no encontrada o desactivada.", 404
        
    # Transformar url de youtube si es necesario (para embed)
    url_embed = asig['url_contenido']
    if asig['tipo_contenido'] == 'youtube':
        if 'watch?v=' in url_embed:
            vid = url_embed.split('watch?v=')[1].split('&')[0]
            url_embed = f"https://www.youtube.com/embed/{vid}"
        elif 'youtu.be/' in url_embed:
            vid = url_embed.split('youtu.be/')[1].split('?')[0]
            url_embed = f"https://www.youtube.com/embed/{vid}"
            
    today_str = datetime.now().strftime("%Y-%m-%d")
    cursor.execute("SELECT completada FROM registro_meditaciones WHERE asignacion_id = ? AND fecha = ?", (asig['asignacion_id'], today_str))
    reg = cursor.fetchone()
    completada_hoy = bool(reg and reg['completada'])
    
    # Rachas
    cursor.execute("""
        SELECT fecha, completada FROM registro_meditaciones
        WHERE asignacion_id = ? AND completada = 1
        ORDER BY fecha DESC LIMIT 30
    """, (asig['asignacion_id'],))
    regs = cursor.fetchall()
    racha = 0
    from datetime import timedelta
    check_dt = datetime.now().date()
    if not completada_hoy:
        check_dt -= timedelta(days=1)
        
    for r in regs:
        f = datetime.strptime(r['fecha'], "%Y-%m-%d").date()
        if f == check_dt:
            racha += 1
            check_dt -= timedelta(days=1)
        elif f > check_dt:
            pass 
        else:
            break
            
    return render_template('portal_meditacion.html', 
                           asig=asig, 
                           url_embed=url_embed,
                           completada_hoy=completada_hoy,
                           racha=racha,
                           token=token)

@meditaciones_bp.route('/portal/meditacion/<token>/log', methods=['POST'])
def portal_meditacion_log(token):
    db = get_db()
    cursor = db.cursor()
    
    cursor.execute("""
        SELECT pm.id as asignacion_id, pm.paciente_id
        FROM paciente_meditaciones pm
        WHERE pm.token_acceso = ? AND pm.activa = 1
    """, (token,))
    
    asig = cursor.fetchone()
    if not asig:
        return jsonify({'error': 'Inválido'}), 404
        
    data = request.json
    animo_antes = data.get('animo_antes')
    animo_despues = data.get('animo_despues')
    
    today_str = datetime.now().strftime("%Y-%m-%d")
    
    cursor.execute("SELECT id FROM registro_meditaciones WHERE asignacion_id = ? AND fecha = ?", (asig['asignacion_id'], today_str))
    row = cursor.fetchone()
    if row:
        cursor.execute("""
            UPDATE registro_meditaciones 
            SET completada = 1, animo_antes = ?, animo_despues = ?
            WHERE id = ?
        """, (animo_antes, animo_despues, row['id']))
    else:
        cursor.execute("""
            INSERT INTO registro_meditaciones (asignacion_id, paciente_id, fecha, completada, animo_antes, animo_despues)
            VALUES (?, ?, ?, 1, ?, ?)
        """, (asig['asignacion_id'], asig['paciente_id'], today_str, animo_antes, animo_despues))
        
    db.commit()
    return jsonify({'message': 'Registro guardado'})
