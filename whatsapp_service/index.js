const express = require('express');
const cors = require('cors');
const QRCode = require('qrcode');
const axios = require('axios');
const path = require('path');
const fs = require('fs');
const crypto = require('crypto');

let makeWASocket, useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion;
let _baileysReadyPromise = null;
async function ensureBaileysLoaded() {
    if (makeWASocket) return;
    if (!_baileysReadyPromise) {
        _baileysReadyPromise = import('@whiskeysockets/baileys').then((mod) => {
            makeWASocket = mod.default || mod.makeWASocket;
            useMultiFileAuthState = mod.useMultiFileAuthState;
            DisconnectReason = mod.DisconnectReason;
            fetchLatestBaileysVersion = mod.fetchLatestBaileysVersion;
        });
    }
    await _baileysReadyPromise;
}

const app = express();
app.use(cors());
app.use(express.json());

const PORT = process.env.PORT || 3001;
// Detectar entorno: si se ejecuta en Render o producción y FLASK_WEBHOOK_URL apunta a 127.0.0.1, redirigir al dominio oficial
let envWebhook = process.env.FLASK_WEBHOOK_URL || '';
if (!envWebhook || envWebhook.includes('127.0.0.1') || envWebhook.includes('localhost')) {
    if (process.env.RENDER || process.env.PORT || process.env.NODE_ENV === 'production') {
        envWebhook = 'https://www.espacioterapeutico.net/api/whatsapp/webhook';
    } else {
        envWebhook = 'http://127.0.0.1:5000/api/whatsapp/webhook';
    }
}
const FLASK_WEBHOOK_URL = envWebhook;
const FLASK_BASE_URL = FLASK_WEBHOOK_URL.replace('/api/whatsapp/webhook', '');
const AUTH_BASE_DIR = path.join(__dirname, 'auth_info_baileys');

// Mapa de sesiones activas por user_id: key = string(user_id) -> { userId, sock, connectionStatus, currentQR, connectedPhone }
const sessions = new Map();

// Almacén de mensajes para responder a solicitudes de reintento de descifrado (Signal Protocol Retries)
// Persistido en disco en cada carpeta auth_info_baileys/user_{id}/message_store.json para sobrevivir a hibernación/reinicios de Render
const messageStore = new Map();
const MAX_STORED_MESSAGES = 1500;
let _messageStoreSaveTimers = {};

function getMessageStorePath(userId) {
    return path.join(getUserAuthDir(userId), 'message_store.json');
}

function loadMessageStoreFromDisk(userId) {
    try {
        const filePath = getMessageStorePath(userId);
        if (fs.existsSync(filePath)) {
            const raw = JSON.parse(fs.readFileSync(filePath, 'utf8'));
            let count = 0;
            for (const [k, v] of Object.entries(raw)) {
                messageStore.set(k, v);
                count++;
            }
            console.log(`[User ${userId}] 🗄️ message_store.json cargado (${count} mensajes disponibles para descifrado E2EE).`);
        }
    } catch (_e) {}
}

function storeMessage(id, message, userId = '1') {
    if (!id || !message) return;
    if (messageStore.size >= MAX_STORED_MESSAGES) {
        const firstKey = messageStore.keys().next().value;
        messageStore.delete(firstKey);
    }
    messageStore.set(String(id), message);

    // Debounce de guardado a disco y sincronización a SQLite
    const key = String(userId || 1);
    if (_messageStoreSaveTimers[key]) clearTimeout(_messageStoreSaveTimers[key]);
    _messageStoreSaveTimers[key] = setTimeout(() => {
        try {
            const filePath = getMessageStorePath(key);
            const dataToSave = {};
            // Guardar hasta los últimos 1000 mensajes
            const entries = Array.from(messageStore.entries()).slice(-1000);
            for (const [k, v] of entries) {
                dataToSave[k] = v;
            }
            fs.writeFileSync(filePath, JSON.stringify(dataToSave), 'utf8');
            syncSessionToFlask(key, getUserAuthDir(key));
        } catch (_err) {}
        delete _messageStoreSaveTimers[key];
    }, 2500);
}

// Cache para conteo y control de reintentos de mensajes (persistido en disco)
const RETRY_CACHE_PATH = path.join(__dirname, 'auth_info_baileys', 'retry_cache.json');
const retryCache = new Map();

// Cargar cache desde disco al arrancar (para sobrevivir reinicios / hibernación de Render)
try {
    if (fs.existsSync(RETRY_CACHE_PATH)) {
        const raw = JSON.parse(fs.readFileSync(RETRY_CACHE_PATH, 'utf8'));
        for (const [k, v] of Object.entries(raw)) retryCache.set(k, v);
        console.log(`🗄️  retry_cache.json cargado (${retryCache.size} entradas).`);
    }
} catch (_e) {}

let _retryCacheSaveTimer = null;
function _saveRetryCacheToDisk() {
    if (_retryCacheSaveTimer) clearTimeout(_retryCacheSaveTimer);
    _retryCacheSaveTimer = setTimeout(() => {
        try {
            const dir = path.dirname(RETRY_CACHE_PATH);
            if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
            fs.writeFileSync(RETRY_CACHE_PATH, JSON.stringify(Object.fromEntries(retryCache)), 'utf8');
        } catch (_e) {}
        _retryCacheSaveTimer = null;
    }, 3000); // Debounce 3 s para no saturar disco
}

const msgRetryCounterCache = {
    get: (key) => retryCache.get(key),
    set: (key, value) => {
        if (retryCache.size >= 1000) {
            const first = retryCache.keys().next().value;
            retryCache.delete(first);
        }
        retryCache.set(key, value);
        _saveRetryCacheToDisk();
    },
    del: (key) => { retryCache.delete(key); _saveRetryCacheToDisk(); },
    flushAll: () => { retryCache.clear(); _saveRetryCacheToDisk(); }
};

function getSessionObj(userId) {
    const key = String(userId || 1);
    if (!sessions.has(key)) {
        sessions.set(key, {
            userId: key,
            sock: null,
            connectionStatus: 'disconnected', // 'disconnected' | 'qr_ready' | 'connecting' | 'connected'
            currentQR: null,
            connectedPhone: null
        });
    }
    return sessions.get(key);
}

function getUserAuthDir(userId) {
    const key = String(userId || 1);
    const userDir = path.join(AUTH_BASE_DIR, `user_${key}`);
    if (!fs.existsSync(userDir)) {
        fs.mkdirSync(userDir, { recursive: true });
    }
    return userDir;
}

// Persistencia remota optimizada en BD Flask (Sincronización diferencial para ahorro de ancho de banda)
const _syncDebounceMap = {};
const _syncedHashesMap = new Map(); // key = userId -> { filename: md5 }

async function _syncSessionToFlaskActual(userId, userAuthDir) {
    try {
        if (!fs.existsSync(userAuthDir)) return;
        const key = String(userId || 1);
        if (!_syncedHashesMap.has(key)) {
            _syncedHashesMap.set(key, {});
        }
        const userHashes = _syncedHashesMap.get(key);

        const fileNames = fs.readdirSync(userAuthDir);
        const filesMap = {};

        for (const f of fileNames) {
            const fullPath = path.join(userAuthDir, f);
            if (fs.statSync(fullPath).isFile()) {
                const content = fs.readFileSync(fullPath, 'utf8');
                const hash = crypto.createHash('md5').update(content).digest('hex');
                // Sincronizar ÚNICAMENTE si el archivo es nuevo o su contenido cambió
                if (userHashes[f] !== hash) {
                    filesMap[f] = content;
                    userHashes[f] = hash;
                }
            }
        }

        // Si ningún archivo cambió, evitar la petición HTTP por completo (0 consumo de ancho de banda)
        if (Object.keys(filesMap).length > 0) {
            const syncUrl = `${FLASK_BASE_URL}/api/whatsapp/sync-session`;
            await axios.post(syncUrl, { user_id: userId, files: filesMap }, { timeout: 8000 }).catch(() => {});
        }
    } catch(e) {
        // Silencioso
    }
}

function syncSessionToFlask(userId, userAuthDir) {
    if (_syncDebounceMap[userId]) {
        clearTimeout(_syncDebounceMap[userId]);
    }
    // Debounce de 15 segundos para agrupar micro-cambios y ahorrar peticiones
    _syncDebounceMap[userId] = setTimeout(() => {
        _syncSessionToFlaskActual(userId, userAuthDir);
        delete _syncDebounceMap[userId];
    }, 15000);
}

async function restoreSessionFromFlask(userId, userAuthDir) {
    try {
        if (!fs.existsSync(userAuthDir)) {
            fs.mkdirSync(userAuthDir, { recursive: true });
        }
        const existing = fs.readdirSync(userAuthDir);
        if (existing.length > 0) return; // Ya existen credenciales locales

        const syncUrl = `${FLASK_BASE_URL}/api/whatsapp/sync-session?user_id=${userId}`;
        const res = await axios.get(syncUrl, { timeout: 8000 }).catch(() => null);
        if (res && res.data && res.data.files && Object.keys(res.data.files).length > 0) {
            for (const [filename, content] of Object.entries(res.data.files)) {
                fs.writeFileSync(path.join(userAuthDir, filename), content, 'utf8');
            }
            console.log(`[User ${userId}] 🔄 Credenciales de WhatsApp restauradas exitosamente desde la BD.`);
        }
    } catch(e) {
        console.error(`[User ${userId}] Error al intentar restaurar credenciales de BD:`, e.message);
    }
}

async function clearSessionFromFlask(userId) {
    try {
        const syncUrl = `${FLASK_BASE_URL}/api/whatsapp/sync-session?user_id=${userId}`;
        await axios.delete(syncUrl, { timeout: 5000 }).catch(() => {});
    } catch(e) {}
}

async function connectToWhatsAppUser(userId, forceNew = false) {
    const key = String(userId || 1);
    const session = getSessionObj(key);
    const userAuthDir = getUserAuthDir(key);

    try {
        if (session.sock) {
            try { session.sock.ev.removeAllListeners(); } catch(e) {}
            try { session.sock.ws.close(); } catch(e) {}
            try { session.sock.end(); } catch(e) {}
            session.sock = null;
        }

        if (forceNew) {
            try {
                if (fs.existsSync(userAuthDir)) {
                    fs.rmSync(userAuthDir, { recursive: true, force: true });
                    fs.mkdirSync(userAuthDir, { recursive: true });
                }
                await clearSessionFromFlask(key);
            } catch(e) {
                console.error(`[User ${key}] Error al limpiar authDir:`, e.message);
            }
        } else {
            // Intentar restaurar sesión guardada en BD por si el servidor/plataforma se reinició
            await restoreSessionFromFlask(key, userAuthDir);
        }

        // Cargar mensajes previos desde disco para responder de inmediato a reintentos de Signal/E2EE
        loadMessageStoreFromDisk(key);

        await ensureBaileysLoaded();
        const { state, saveCreds } = await useMultiFileAuthState(userAuthDir);
        const { version } = await fetchLatestBaileysVersion();

        session.sock = makeWASocket({
            version,
            auth: state,
            printQRInTerminal: false,
            browser: ['Ubuntu', 'Chrome', '22.04'],     // Nombre estándar reconocido por WhatsApp
            connectTimeoutMs: 60000,
            defaultQueryTimeoutMs: 60000,
            keepAliveIntervalMs: 25000,     // Mantener WebSocket vivo y prevenir socket zombie
            retryRequestDelayMs: 250,       // Reintento rápido (default de Baileys, estable en v2.2.2)
            maxMsgRetryCount: 5,
            markOnlineOnConnect: false,     // AHORRO GB: No emitir presencia "en línea" global a toda la libreta
            syncFullHistory: false,         // AHORRO GB: No sincronizar historial pasado
            shouldSyncHistoryMessage: () => false, // AHORRO GB: Rechazar paquetes de mensajes históricos
            fireInitQueries: false,         // AHORRO GB: No descargar configuraciones de privacidad ni contactos
            generateHighQualityLinkPreview: false, // AHORRO GB: No descargar previsualizaciones de imágenes
            shouldIgnoreJid: (jid) => {
                if (!jid) return true;
                if (jid.endsWith('@g.us')) return true;          // Ignorar grupos para ahorrar ancho de banda
                if (jid.includes('broadcast')) return true;      // Ignorar estados / historias
                if (jid.includes('newsletter')) return true;     // Ignorar canales
                if (jid.endsWith('@call')) return true;          // Ignorar llamadas
                // Permitir @s.whatsapp.net y @lid (indispensable para intercambio de claves Signal y evitar "Esperando el mensaje")
                return false;
            },
            msgRetryCounterCache,
            getMessage: async (msgKey) => {
                if (msgKey && msgKey.id) {
                    const idStr = String(msgKey.id);
                    if (messageStore.has(idStr)) {
                        return messageStore.get(idStr);
                    }
                    try {
                        const filePath = getMessageStorePath(key);
                        if (fs.existsSync(filePath)) {
                            const raw = JSON.parse(fs.readFileSync(filePath, 'utf8'));
                            if (raw && raw[idStr]) {
                                messageStore.set(idStr, raw[idStr]);
                                return raw[idStr];
                            }
                        }
                    } catch(_e) {}
                }
                return undefined;
            }
        });

        session.sock.ev.on('creds.update', async () => {
            await saveCreds();
            syncSessionToFlask(key, userAuthDir);
        });

        session.sock.ev.on('connection.update', async (update) => {
            const { connection, lastDisconnect, qr } = update;

            if (qr) {
                session.currentQR = await QRCode.toDataURL(qr);
                session.connectionStatus = 'qr_ready';
                console.log(`[User ${key}] Nuevo Código QR de WhatsApp generado.`);
            }

            if (connection === 'connecting') {
                session.connectionStatus = 'connecting';
            }

            if (connection === 'open') {
                session.connectionStatus = 'connected';
                session.currentQR = null;
                const rawId = session.sock.user ? (session.sock.user.id || session.sock.user.jid || '') : '';
                session.connectedPhone = rawId ? rawId.split(':')[0].replace(/@.*/, '') : 'Conectado';
                console.log(`[User ${key}] ✅ WhatsApp Web Conectado Exitosamente: ${session.connectedPhone}`);
                // Sincronizar credenciales recién logueadas a la BD
                syncSessionToFlask(key, userAuthDir);
            }

            if (connection === 'close') {
                const statusCode = lastDisconnect?.error?.output?.statusCode;
                // DisconnectReason.loggedOut = 401
                const isExplicitLogout = statusCode === DisconnectReason.loggedOut || statusCode === 401;
                console.log(`[User ${key}] ⚠️ Conexión cerrada. Código: ${statusCode}. Reconectando: ${!isExplicitLogout}`);
                
                if (isExplicitLogout) {
                    // Sesión cerrada desde el teléfono o revocada por WhatsApp → limpiar todo
                    session.connectionStatus = 'disconnected';
                    session.connectedPhone = null;
                    session.currentQR = null;
                    if (fs.existsSync(userAuthDir)) {
                        try { fs.rmSync(userAuthDir, { recursive: true, force: true }); } catch(e) {}
                    }
                    await clearSessionFromFlask(key);
                } else {
                    // Desconexión temporal (515 restartRequired, 408 timedOut, etc.) → reconectar rápido
                    session.connectionStatus = 'connecting';
                    session.currentQR = null;
                    setTimeout(() => connectToWhatsAppUser(key, false), 1500);
                }
            }
        });

        // Escuchar mensajes entrantes de pacientes para este psicólogo específico (SOLO chats directos)
        session.sock.ev.on('messages.upsert', async (m) => {
            for (const msg of (m.messages || [])) {
                const rJid = msg.key?.remoteJid;
                if (!rJid || (!rJid.endsWith('@s.whatsapp.net') && !rJid.endsWith('@lid'))) continue;
                if (msg.key && msg.key.id && msg.message) {
                    storeMessage(msg.key.id, msg.message, key);
                }
            }
            if (m.type !== 'notify') return;

            for (const msg of m.messages) {
                if (!msg.message || msg.key.fromMe) continue;

                const remoteJid = msg.key.remoteJid;
                if (!remoteJid || (!remoteJid.endsWith('@s.whatsapp.net') && !remoteJid.includes('@s.whatsapp.net'))) continue;

                const phone = remoteJid.split('@')[0].split(':')[0].replace(/[^0-9]/g, '');

                // Desempaquetar cualquier tipo de mensaje (efímero, viewOnce, respuesta a botones, texto normal)
                let innerMsg = msg.message.ephemeralMessage?.message ||
                               msg.message.viewOnceMessage?.message ||
                               msg.message.viewOnceMessageV2?.message ||
                               msg.message;

                const text = innerMsg.conversation ||
                             innerMsg.extendedTextMessage?.text ||
                             innerMsg.buttonsResponseMessage?.selectedButtonId ||
                             innerMsg.buttonsResponseMessage?.selectedDisplayText ||
                             innerMsg.listResponseMessage?.singleSelectReply?.selectedRowId ||
                             innerMsg.templateButtonReplyMessage?.selectedId ||
                             innerMsg.templateButtonReplyMessage?.selectedDisplayText ||
                             innerMsg.interactiveResponseMessage?.body?.text ||
                             '';

                if (!text || !text.trim()) continue;

                console.log(`📩 [User ${key}] Mensaje recibido de ${phone}: "${text}"`);

                const payload = {
                    user_id: parseInt(key, 10),
                    phone: phone,
                    text: text.trim(),
                    pushName: msg.pushName || ''
                };

                try {
                    await axios.post(FLASK_WEBHOOK_URL, payload, { timeout: 6000 });
                } catch (err) {
                    console.error(`[User ${key}] Error enviando Webhook a ${FLASK_WEBHOOK_URL}:`, err.message);
                    if (FLASK_WEBHOOK_URL.includes('127.0.0.1') || FLASK_WEBHOOK_URL.includes('localhost')) {
                        try {
                            const prodUrl = 'https://espacioterapeutico.net/api/whatsapp/webhook';
                            await axios.post(prodUrl, payload, { timeout: 6000 });
                            console.log(`[User ${key}] Webhook enviado exitosamente a producción (${prodUrl})`);
                        } catch (e2) {
                            console.error(`[User ${key}] Error enviando fallback webhook a producción:`, e2.message);
                        }
                    }
                }
            }
        });

    } catch (err) {
        console.error(`[User ${key}] Error iniciando cliente Baileys:`, err);
        session.connectionStatus = 'disconnected';
    }
}

// API Endpoints Multitenant (Aceptan user_id por query, headers o body)
app.get('/', (req, res) => {
    res.json({
        status: 'ok',
        service: 'Espacio Terapéutico WhatsApp Microservice',
        timestamp: new Date().toISOString()
    });
});

app.get('/status', (req, res) => {
    const userId = req.query.user_id || req.headers['x-user-id'] || '1';
    const session = getSessionObj(userId);
    
    // Auto-arrancar la sesión si está desconectada y no hay socket
    if (session.connectionStatus === 'disconnected' && !session.sock) {
        connectToWhatsAppUser(userId, false);
    }
    
    res.json({
        user_id: userId,
        status: session.connectionStatus,
        phone: session.connectedPhone,
        has_qr: !!session.currentQR,
        bot_version: '7.2.0-stable'
    });
});

app.get('/qr', (req, res) => {
    const userId = req.query.user_id || req.headers['x-user-id'] || '1';
    const session = getSessionObj(userId);
    
    // Si la sesión no ha arrancado, arrancarla
    if (session.connectionStatus === 'disconnected' && !session.sock) {
        connectToWhatsAppUser(userId, false);
    }

    res.json({
        user_id: userId,
        status: session.connectionStatus,
        qr: session.currentQR,
        phone: session.connectedPhone
    });
});

app.post('/force-qr', async (req, res) => {
    const userId = req.body?.user_id || req.query.user_id || req.headers['x-user-id'] || '1';
    console.log(`⚠️ [User ${userId}] Petición para forzar generación de nuevo Código QR...`);
    try {
        await connectToWhatsAppUser(userId, true);
        res.json({ success: true, message: `Generando nuevo QR para el usuario ${userId}...` });
    } catch(err) {
        console.error(`Error en /force-qr para usuario ${userId}:`, err);
        res.status(500).json({ error: err.message });
    }
});

app.post('/pairing-code', async (req, res) => {
    const userId = req.body?.user_id || req.query.user_id || req.headers['x-user-id'] || '1';
    const rawPhone = req.body?.phone || '';
    let cleanPhone = String(rawPhone).replace(/\D/g, '');
    if (cleanPhone.startsWith('04') && cleanPhone.length === 11) {
        cleanPhone = '58' + cleanPhone.substring(1);
    } else if (cleanPhone.startsWith('4') && cleanPhone.length === 10) {
        cleanPhone = '58' + cleanPhone;
    }

    if (!cleanPhone || cleanPhone.length < 10) {
        return res.status(400).json({ error: 'Ingresa un número válido con código de país (ej: 584121234567).' });
    }

    console.log(`📲 [User ${userId}] Solicitando Pairing Code de 8 dígitos para +${cleanPhone}...`);
    try {
        await connectToWhatsAppUser(userId, true);
        const session = getSessionObj(userId);

        // Esperar brevemente a que el socket esté listo para emitir el pairing code
        for (let i = 0; i < 20; i++) {
            if (session.sock && (session.connectionStatus === 'qr_ready' || session.connectionStatus === 'connecting')) {
                break;
            }
            await new Promise(r => setTimeout(r, 300));
        }

        if (!session.sock) {
            return res.status(500).json({ error: 'No se pudo inicializar el socket de WhatsApp. Intenta nuevamente.' });
        }

        // Pequeña pausa adicional para asegurar handshake inicial antes de requestPairingCode
        await new Promise(r => setTimeout(r, 1200));

        const rawCode = await session.sock.requestPairingCode(cleanPhone);
        const codeStr = String(rawCode || '').trim().toUpperCase();
        const formattedCode = codeStr.length === 8 ? `${codeStr.slice(0, 4)}-${codeStr.slice(4)}` : codeStr;

        console.log(`✅ [User ${userId}] Pairing Code generado exitosamente para +${cleanPhone}`);
        return res.json({
            success: true,
            code: formattedCode,
            raw_code: codeStr,
            phone: cleanPhone
        });
    } catch (err) {
        console.error(`[User ${userId}] Error generando Pairing Code:`, err);
        return res.status(500).json({ error: `No se pudo generar el código: ${err.message || 'Intenta nuevamente'}` });
    }
});

app.post('/send', async (req, res) => {
    const { phone, text, user_id } = req.body || {};
    const userId = user_id || req.query.user_id || req.headers['x-user-id'] || '1';
    
    if (!phone || !text) {
        return res.status(400).json({ error: 'Faltan parámetros phone o text' });
    }

    const session = getSessionObj(userId);
    if (session.connectionStatus !== 'connected' || !session.sock) {
        return res.status(400).json({ error: `El WhatsApp del psicólogo (ID ${userId}) no está conectado` });
    }

    try {
        let cleanPhone = phone.toString().replace(/\D/g, '');
        if (cleanPhone.startsWith('04') && cleanPhone.length === 11) {
            cleanPhone = '58' + cleanPhone.substring(1);
        } else if (cleanPhone.startsWith('4') && cleanPhone.length === 10) {
            cleanPhone = '58' + cleanPhone;
        }

        if (cleanPhone.length < 10) {
            return res.status(400).json({ error: `El número '${phone}' es inválido` });
        }

        let targetJid = cleanPhone.endsWith('@s.whatsapp.net') ? cleanPhone : `${cleanPhone}@s.whatsapp.net`;
        let altFoundJid = null;
        const rawNum = cleanPhone.replace('@s.whatsapp.net', '');
        
        try {
            const onWa = await session.sock.onWhatsApp(rawNum);
            if (Array.isArray(onWa) && onWa.length > 0 && onWa[0].exists) {
                const foundJid = onWa[0].jid;
                if (foundJid && foundJid.endsWith('@s.whatsapp.net')) {
                    targetJid = foundJid;
                } else {
                    targetJid = `${cleanPhone}@s.whatsapp.net`;
                    if (foundJid && foundJid !== targetJid) altFoundJid = foundJid;
                }
            } else {
                return res.status(400).json({ error: `El número ${phone} (+${rawNum}) no está registrado en WhatsApp.` });
            }
        } catch (eWa) {
            console.warn(`[User ${userId}] ADVERTENCIA en onWhatsApp check:`, eWa.message);
        }

        if (!session.sock.ws || !session.sock.ws.isOpen) {
            return res.status(400).json({ error: `Socket cerrado o zombi. Intente de nuevo en unos segundos.` });
        }

        // Negociar presencia y sesión de claves criptográficas antes del envío para evitar 'Esperando mensaje'
        const _negotiatePresence = async (jidToUse) => {
            try {
                await session.sock.presenceSubscribe(jidToUse).catch(() => {});
                await session.sock.sendPresenceUpdate('composing', jidToUse).catch(() => {});
                await new Promise(resolve => setTimeout(resolve, 1200));
                await session.sock.sendPresenceUpdate('paused', jidToUse).catch(() => {});
            } catch (_presErr) {}
        };
        await _negotiatePresence(targetJid);

        // Envío con reintentos automáticos si falla por error de claves (protocolo Signal) o bad-request con JID alternativo
        let sentMsg = null;
        let lastSendErr = null;
        let currentJid = targetJid;
        const MAX_SEND_RETRIES = 2;
        for (let attempt = 0; attempt <= MAX_SEND_RETRIES; attempt++) {
            try {
                sentMsg = await session.sock.sendMessage(currentJid, { text: text });
                lastSendErr = null;
                break; // Éxito → salir del loop
            } catch (sendErr) {
                lastSendErr = sendErr;
                const errMsg = String(sendErr?.message || '').toLowerCase();
                console.error(`[User ${userId}] Error sendMessage (intento ${attempt + 1}, jid=${currentJid}):`, sendErr?.message, sendErr?.data || '');
                const isKeyError = errMsg.includes('key') || errMsg.includes('decrypt') || errMsg.includes('session') || errMsg.includes('signal');
                const isBadReq = errMsg.includes('bad-request');
                if (attempt < MAX_SEND_RETRIES && isBadReq && !currentJid.endsWith('@lid')) {
                    let lidCandidate = altFoundJid;
                    if (!lidCandidate) {
                        try {
                            const cachedLid = await session.sock.signalRepository?.lidMapping?.getLIDForPN?.(rawNum);
                            if (cachedLid) lidCandidate = String(cachedLid).includes('@') ? String(cachedLid) : `${cachedLid}@lid`;
                        } catch (_) {}
                    }
                    if (lidCandidate && lidCandidate !== currentJid) {
                        console.warn(`[User ${userId}] Reintentando con JID LID: ${lidCandidate}`);
                        currentJid = lidCandidate;
                        await _negotiatePresence(currentJid);
                        continue;
                    }
                }
                if (attempt < MAX_SEND_RETRIES && (isKeyError || isBadReq)) {
                    console.warn(`[User ${userId}] Reintento ${attempt + 1}/${MAX_SEND_RETRIES} por ${sendErr.message}`);
                    await _negotiatePresence(currentJid);
                    await new Promise(resolve => setTimeout(resolve, 2500));
                } else {
                    break;
                }
            }
        }

        if (lastSendErr) throw lastSendErr;

        if (sentMsg && sentMsg.key && sentMsg.key.id && sentMsg.message) {
            storeMessage(sentMsg.key.id, sentMsg.message, userId);
        }
        res.json({ success: true, message: `Mensaje enviado a ${phone} (${targetJid}) desde cuenta de usuario ${userId}` });
    } catch (err) {
        console.error(`[User ${userId}] Error enviando mensaje por WhatsApp:`, err);
        res.status(500).json({ error: `Error al enviar mensaje: ${err.message}` });
    }
});

app.post('/clear-contact-session', async (req, res) => {
    const { phone, user_id } = req.body || {};
    const userId = user_id || req.query.user_id || req.headers['x-user-id'] || '1';
    if (!phone) return res.status(400).json({ error: 'Falta parámetro phone' });
    try {
        let cleanPhone = phone.toString().replace(/\D/g, '');
        if (cleanPhone.startsWith('04') && cleanPhone.length === 11) {
            cleanPhone = '58' + cleanPhone.substring(1);
        } else if (cleanPhone.startsWith('4') && cleanPhone.length === 10) {
            cleanPhone = '58' + cleanPhone;
        }
        const userAuthDir = getUserAuthDir(userId);
        let deleted = 0;
        if (fs.existsSync(userAuthDir)) {
            const files = fs.readdirSync(userAuthDir);
            for (const f of files) {
                if (f.includes(cleanPhone)) {
                    try {
                        fs.unlinkSync(path.join(userAuthDir, f));
                        deleted++;
                    } catch(e) {}
                }
            }
        }
        console.log(`[User ${userId}] 🔄 Sesión E2EE purgada para ${cleanPhone} (${deleted} archivos eliminados).`);
        res.json({ success: true, message: `Sesión de claves purgada para ${cleanPhone} (${deleted} archivos). El próximo mensaje negociará claves nuevas.` });
    } catch (err) {
        res.status(500).json({ error: err.message });
    }
});

app.post('/logout', async (req, res) => {
    const userId = req.body?.user_id || req.query.user_id || req.headers['x-user-id'] || '1';
    const session = getSessionObj(userId);
    try {
        if (session.sock) {
            try { await session.sock.logout(); } catch(e) {}
        }
        const userAuthDir = getUserAuthDir(userId);
        if (fs.existsSync(userAuthDir)) {
            try { fs.rmSync(userAuthDir, { recursive: true, force: true }); } catch(e) {}
        }
        await clearSessionFromFlask(userId);
        session.connectionStatus = 'disconnected';
        session.connectedPhone = null;
        session.currentQR = null;
        session.sock = null;
        res.json({ success: true, message: `Sesión de WhatsApp del usuario ${userId} cerrada exitosamente.` });
    } catch (err) {
        res.status(500).json({ error: err.message });
    }
});

// Manejadores globales de errores
process.on('uncaughtException', (err) => {
    console.error('❌ Error no capturado en proceso WhatsApp:', err);
});

process.on('unhandledRejection', (reason, promise) => {
    console.error('❌ Promesa rechazada no manejada:', reason);
});

ensureBaileysLoaded().then(() => {
    app.listen(PORT, () => {
        console.log(`🚀 Microservicio WhatsApp Multi-Tenant (Baileys 7.2.0) corriendo en puerto ${PORT}`);
    // Conectar sesiones existentes en disco
    try {
        if (fs.existsSync(AUTH_BASE_DIR)) {
            const dirs = fs.readdirSync(AUTH_BASE_DIR);
            for (const d of dirs) {
                if (d.startsWith('user_')) {
                    const uId = d.replace('user_', '');
                    if (uId) connectToWhatsAppUser(uId, false);
                }
            }
        }
    } catch(e) {}
    // Garantizar que la sesión 1 siempre inicie
    connectToWhatsAppUser('1', false);

    // Keep-alive interno para evitar hibernación en Render Free Tier
    const SELF_URL = process.env.RENDER_EXTERNAL_URL || 'https://espacio-terapeutico-whatsapp.onrender.com';
    setInterval(async () => {
        try {
            await axios.get(`${SELF_URL.replace(/\/+$/, '')}/status?user_id=1`, { timeout: 10000 });
        } catch(e) {}
    }, 4 * 60 * 1000); // Ping cada 4 minutos
    });
}).catch((err) => {
    console.error('❌ Error fatal cargando @whiskeysockets/baileys 7.2.0:', err);
    process.exit(1);
});
