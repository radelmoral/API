"""
api/main.py — API Flask para el VPS
=====================================
Expone:
  POST /api/upload/ventas   → recibe fichero ventas y lo guarda en DATA_DIR
  POST /api/upload/stock    → recibe fichero stock y lo guarda en DATA_DIR
  POST /api/download/stock  → descarga el stock desde URL ERP + session cookie
  GET  /api/status          → info de los ficheros disponibles

Todas las rutas requieren la cabecera: X-API-Token: <API_TOKEN>

Instalar: pip install flask requests
Ejecutar en desarrollo: python main.py
En producción (Docker): gunicorn -w 2 -b 0.0.0.0:5001 main:app
"""

import os
import json
import logging
from datetime import datetime
from pathlib import Path

import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

# ── CONFIG ────────────────────────────────────────────────────────────────────
API_TOKEN = os.getenv("API_TOKEN", "CAMBIA_ESTE_TOKEN")
DATA_DIR  = Path(os.getenv("DATA_DIR", "/data/top20"))
PORT      = int(os.getenv("PORT", 5001))

DATA_DIR.mkdir(parents=True, exist_ok=True)

# ─────────────────────────────────────────────────────────────────────────────

app = Flask(__name__)
CORS(app, origins="*")  # Ajusta a tu dominio en producción

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("api")

ALLOWED_EXTENSIONS = {".xlsx", ".xls"}


def check_token():
    token = request.headers.get("X-API-Token") or request.args.get("token")
    if token != API_TOKEN:
        return jsonify({"error": "Token inválido"}), 401
    return None


def save_meta(filename: str, original_name: str, source: str = "upload"):
    meta_path = DATA_DIR / f"{filename}.meta.json"
    meta = {
        "original_name": original_name,
        "saved_at": datetime.now().isoformat(),
        "source": source,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2))


def read_meta(filename: str) -> dict:
    meta_path = DATA_DIR / f"{filename}.meta.json"
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text())
        except Exception:
            pass
    return {}


# ── UPLOAD VENTAS ──────────────────────────────────────────────────────────────

@app.route("/api/upload/ventas", methods=["POST"])
def upload_ventas():
    err = check_token()
    if err:
        return err
    if "file" not in request.files:
        return jsonify({"error": "No se recibió ningún fichero"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "Nombre de fichero vacío"}), 400
    ext = Path(f.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"Extensión no permitida: {ext}"}), 400

    dest = DATA_DIR / "ventas.xlsx"
    f.save(str(dest))
    save_meta("ventas.xlsx", f.filename, source="upload_mac")
    log.info(f"Ventas guardadas: {f.filename} → {dest}")
    return jsonify({"message": f"Ventas guardadas ({f.filename})", "path": str(dest)})


# ── UPLOAD STOCK MANUAL ────────────────────────────────────────────────────────

@app.route("/api/upload/stock", methods=["POST"])
def upload_stock():
    err = check_token()
    if err:
        return err
    if "file" not in request.files:
        return jsonify({"error": "No se recibió ningún fichero"}), 400
    f = request.files["file"]
    ext = Path(f.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"Extensión no permitida: {ext}"}), 400

    dest = DATA_DIR / "stock.xlsx"
    f.save(str(dest))
    save_meta("stock.xlsx", f.filename, source="upload_manual")
    log.info(f"Stock guardado: {f.filename} → {dest}")
    return jsonify({"message": f"Stock guardado ({f.filename})", "path": str(dest)})


# ── DOWNLOAD STOCK DESDE URL ERP ───────────────────────────────────────────────

@app.route("/api/download/stock", methods=["POST"])
def download_stock():
    """
    Body JSON: {
      "url": "https://erp.empresa.com/export/stock?...",
      "cookies": {"session": "abc123", ...},  // opcional
      "headers": {"Authorization": "Bearer xxx"}  // opcional
    }
    """
    err = check_token()
    if err:
        return err

    body = request.get_json(silent=True) or {}
    url = body.get("url", "").strip()
    if not url:
        return jsonify({"error": "Falta el campo 'url'"}), 400

    cookies = body.get("cookies", {})
    extra_headers = body.get("headers", {})

    log.info(f"Descargando stock desde: {url[:80]}...")
    try:
        r = requests.get(
            url,
            cookies=cookies,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
                **extra_headers,
            },
            timeout=60,
            allow_redirects=True,
        )
        if not r.ok:
            return jsonify({"error": f"Error al descargar: HTTP {r.status_code}"}), 502

        content_type = r.headers.get("Content-Type", "")
        if "html" in content_type and len(r.content) < 50000:
            # Probablemente nos devolvió una página de login
            return jsonify({
                "error": "La URL devolvió HTML en lugar del Excel. Comprueba las cookies de sesión.",
                "content_type": content_type,
            }), 502

        dest = DATA_DIR / "stock.xlsx"
        dest.write_bytes(r.content)

        # Intentar extraer nombre del fichero del header Content-Disposition
        cd = r.headers.get("Content-Disposition", "")
        import re
        m = re.search(r'filename[*]?=["\']?([^"\';\n]+)', cd)
        original_name = m.group(1).strip() if m else "stock_erp.xlsx"

        save_meta("stock.xlsx", original_name, source="download_erp")
        log.info(f"Stock descargado: {len(r.content)} bytes → {dest}")
        return jsonify({
            "message": f"Stock descargado ({original_name})",
            "bytes": len(r.content),
            "original_name": original_name,
        })

    except requests.Timeout:
        return jsonify({"error": "Timeout al descargar el fichero"}), 504
    except Exception as e:
        log.error(f"Error descargando stock: {e}")
        return jsonify({"error": str(e)}), 500


# ── STATUS ─────────────────────────────────────────────────────────────────────

@app.route("/api/status", methods=["GET"])
def status():
    err = check_token()
    if err:
        return err

    def file_info(name):
        p = DATA_DIR / name
        if not p.exists():
            return None
        meta = read_meta(name)
        return {
            "exists": True,
            "size_kb": round(p.stat().st_size / 1024, 1),
            "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
            **meta,
        }

    return jsonify({
        "ventas": file_info("ventas.xlsx"),
        "stock":  file_info("stock.xlsx"),
        "data_dir": str(DATA_DIR),
    })


# ── SERVIR FICHEROS (para desarrollo; en producción nginx los sirve) ───────────

@app.route("/data/top20/<path:filename>", methods=["GET"])
def serve_file(filename):
    # En producción, configura nginx para servir DATA_DIR directamente
    # Esta ruta es sólo para desarrollo/testing
    return send_from_directory(str(DATA_DIR), filename)


if __name__ == "__main__":
    log.info(f"API iniciada en puerto {PORT}")
    log.info(f"Datos en: {DATA_DIR}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
