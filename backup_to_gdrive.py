# -*- coding: utf-8 -*-
"""
Respaldo automático diario de clinica.db hacia Google Drive (backup_to_gdrive.py).
Pensado para ejecutarse en PythonAnywhere Scheduled Tasks (ej. todos los días a las 03:00 AM):
    python3 /home/<tu_usuario>/Espacio-terapeutico/backup_to_gdrive.py

Características:
- Usa sqlite3.backup() para copia atómica segura (sin corromper la BD aunque haya usuarios activos).
- Comprime en .zip antes de subir.
- Usa el scope mínimo `drive.file` (solo accede a la carpeta/archivos creados por esta app).
- Mantiene los últimos 30 respaldos y elimina automáticamente los más antiguos.
"""

import os
import sys
import json
import sqlite3
import zipfile
import tempfile
import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'clinica.db')
DRIVE_FOLDER_NAME = 'Respaldos Espacio Terapéutico'
DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.file']
MAX_BACKUPS_TO_KEEP = 30


def _get_drive_credentials(db_path=DB_PATH):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        cur.execute("SELECT valor FROM configuracion WHERE clave = 'google_drive_backup_token'")
        row = cur.fetchone()
        if not row or not row['valor']:
            raise RuntimeError(
                "Google Drive aún no está vinculado para respaldos. "
                "Conéctalo primero desde SuperAdmin -> Conectar Google Drive."
            )
        creds_data = json.loads(row['valor'])
        creds = Credentials.from_authorized_user_info(creds_data, DRIVE_SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            cur.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('google_drive_backup_token', ?)",
                (creds.to_json(),)
            )
            conn.commit()
        return creds
    finally:
        conn.close()


def _get_or_create_folder(service, folder_name=DRIVE_FOLDER_NAME):
    q = (
        f"name = '{folder_name}' and "
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    res = service.files().list(q=q, spaces='drive', fields='files(id, name)', pageSize=5).execute()
    files = res.get('files', [])
    if files:
        return files[0]['id']
    meta = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder'
    }
    created = service.files().create(body=meta, fields='id').execute()
    return created['id']


def run_gdrive_backup(db_path=DB_PATH, keep_last=MAX_BACKUPS_TO_KEEP):
    """Ejecuta respaldo atómico de SQLite, comprime en ZIP, sube a Google Drive y rota antiguos."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"No se encontró la base de datos en {db_path}")

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = _get_drive_credentials(db_path)
    service = build('drive', 'v3', credentials=creds)
    folder_id = _get_or_create_folder(service, DRIVE_FOLDER_NAME)

    now_str = datetime.datetime.now().strftime('%Y-%m-%d_%H%M')
    zip_name = f"espacio_terapeutico_backup_{now_str}.zip"

    with tempfile.TemporaryDirectory() as tmpdir:
        snap_db_path = os.path.join(tmpdir, f"clinica_{now_str}.db")
        zip_path = os.path.join(tmpdir, zip_name)

        # 1. Copia atómica en caliente con sqlite3.backup()
        src_conn = sqlite3.connect(db_path, timeout=30.0)
        dst_conn = sqlite3.connect(snap_db_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # 2. Comprimir en ZIP
        with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(snap_db_path, arcname=os.path.basename(snap_db_path))

        zip_size_kb = round(os.path.getsize(zip_path) / 1024.0, 1)

        # 3. Subir a Google Drive
        file_meta = {'name': zip_name, 'parents': [folder_id]}
        media = MediaFileUpload(zip_path, mimetype='application/zip', resumable=True)
        uploaded = service.files().create(
            body=file_meta,
            media_body=media,
            fields='id, name, webViewLink'
        ).execute()

    # 4. Rotación: conservar solo los últimos N respaldos
    deleted_old = 0
    try:
        q_list = f"'{folder_id}' in parents and trashed = false"
        res_list = service.files().list(
            q=q_list,
            orderBy='createdTime desc',
            fields='files(id, name, createdTime)',
            pageSize=100
        ).execute()
        all_files = res_list.get('files', [])
        if len(all_files) > keep_last:
            for old_f in all_files[keep_last:]:
                try:
                    service.files().delete(fileId=old_f['id']).execute()
                    deleted_old += 1
                except Exception:
                    pass
    except Exception as _rot_err:
        print("[BACKUP-GDRIVE] Aviso rotando respaldos antiguos:", _rot_err)

    # 5. Guardar fecha del último respaldo exitoso en configuracion
    try:
        conn = sqlite3.connect(db_path, timeout=30.0)
        conn.execute(
            "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('google_drive_last_backup', ?)",
            (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),)
        )
        conn.commit()
        conn.close()
    except Exception:
        pass

    return {
        'file_id': uploaded.get('id'),
        'file_name': uploaded.get('name'),
        'size_kb': zip_size_kb,
        'folder': DRIVE_FOLDER_NAME,
        'deleted_old': deleted_old
    }


if __name__ == '__main__':
    try:
        info = run_gdrive_backup()
        print(
            f"[OK] Respaldo subido a Google Drive ({info['folder']}): "
            f"{info['file_name']} ({info['size_kb']} KB). Antiguos eliminados: {info['deleted_old']}"
        )
    except Exception as e:
        print(f"[ERROR] Fallo respaldo a Google Drive: {e}", file=sys.stderr)
        sys.exit(1)
