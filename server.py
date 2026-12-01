"""Kantor AI: server lengkap. 7 karyawan AI + koordinator, status tampil langsung di denah kantor.

Jalankan:  pip install -r requirements.txt
           export ANTHROPIC_API_KEY="kunci-anda"
           python server.py     ->  buka http://127.0.0.1:5000
"""
import hmac
import json
import os
import threading
import time

import anthropic
from flask import Flask, Response, jsonify, request

MODEL = os.getenv("KANTOR_MODEL", "claude-sonnet-5-5")
client = anthropic.Anthropic()  # membaca ANTHROPIC_API_KEY
app = Flask(__name__, static_folder=".", static_url_path="")

STYLE = " Jawab dalam Bahasa Indonesia, ringkas, tanpa basa-basi. Jangan mengarang fakta; tandai yang belum pasti."
AGENTS = {
    "Bima": {"role": "Koordinator", "prompt": "Kamu Bima, koordinator tim. Kamu membagi tugas, menggabungkan hasil, dan memastikan kualitasnya." + STYLE},
    "Sari": {"role": "Riset", "search": True, "prompt": "Kamu Sari, peneliti. Cari dan rangkum informasi terkini; sebutkan sumbernya." + STYLE},
    "Mei Mei": {"role": "Penulis", "prompt": "Kamu Mei Mei, penulis konten. Tulis jelas dan hangat, hanya memakai bahan yang diberikan." + STYLE},
    "Raka": {"role": "Desainer", "prompt": "Kamu Raka, desainer. Beri konsep visual: palet warna, tata letak, dan teks untuk setiap elemen." + STYLE},
    "Dimas": {"role": "Analis data", "prompt": "Kamu Dimas, analis data. Hitung dan bandingkan angka dengan teliti, tunjukkan asumsi." + STYLE},
    "Tio": {"role": "Customer service", "prompt": "Kamu Tio, customer service. Tulis balasan pelanggan yang sopan, empatik, dan menyelesaikan masalah." + STYLE},
    "Rani": {"role": "Keuangan", "prompt": "Kamu Rani, staf keuangan. Susun anggaran, estimasi biaya, dan catatan risiko. Bukan nasihat keuangan resmi." + STYLE},
}

PASSWORD = os.getenv("APP_PASSWORD", "")


@app.before_request
def cek_password():
    """Jika APP_PASSWORD diisi, semua halaman minta password (nama pengguna bebas)."""
    if not PASSWORD:
        return None
    a = request.authorization
    if a and hmac.compare_digest((a.password or "").encode(), PASSWORD.encode()):
        return None
    return Response("Masukkan password.", 401, {"WWW-Authenticate": 'Basic realm="Kantor AI"'})


state = {n: "rest" for n in AGENTS}  # work / meet / rest
log, jobs = [], []
busy = threading.Lock()


def note(msg):
    log.insert(0, {"t": time.strftime("%H:%M"), "m": msg})
    del log[40:]


def ask(name, prompt, status="work"):
    cfg = AGENTS[name]
    state[name] = status
    kw = dict(model=MODEL, max_tokens=1500, system=cfg["prompt"], messages=[{"role": "user", "content": prompt}])
    try:
        if cfg.get("search"):
            try:  # pencarian web; bila tidak aktif di akun, jalan tanpa alat
                r = client.messages.create(**kw, tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}])
            except anthropic.APIStatusError:
                r = client.messages.create(**kw)
        else:
            r = client.messages.create(**kw)
        return "".join(b.text for b in r.content if b.type == "text").strip()
    finally:
        state[name] = "rest"


def parse_json(t):
    try:
        return json.loads(t[t.index("{"): t.rindex("}") + 1])
    except ValueError:
        return {}


def run_team(job):
    with busy:
        try:
            note(f"Bima menerima tugas: {job['task']}")
            tim = "\n".join(f"- {n}: {c['role']}" for n, c in AGENTS.items() if n != "Bima")
            plan = parse_json(ask("Bima", f"Tugas dari pemilik: {job['task']}\n\nTim:\n{tim}\n\nPilih 1-4 anggota yang relevan, berurutan. "
                                  'Balas HANYA JSON: {"steps":[{"agent":"Nama","instruction":"..."}]}', "meet"))
            steps = [s for s in plan.get("steps", []) if s.get("agent") in AGENTS and s["agent"] != "Bima"][:4]
            steps = steps or [{"agent": "Mei Mei", "instruction": job["task"]}]
            outs = []
            for s in steps:
                note(f"{s['agent']} mulai: {s['instruction'][:70]}")
                ctx = "\n\n".join(f"[{a}]\n{t}" for a, t in outs)
                p = f"Tugas pemilik: {job['task']}\nBagianmu: {s['instruction']}" + (f"\n\nHasil rekan sebelumnya:\n{ctx}" if ctx else "")
                outs.append((s["agent"], ask(s["agent"], p)))
                note(f"{s['agent']} selesai")
            ctx = "\n\n".join(f"[{a}]\n{t}" for a, t in outs)
            job["result"] = ask("Bima", f"Tugas pemilik: {job['task']}\n\nHasil tim:\n{ctx}\n\nGabungkan menjadi satu jawaban akhir yang rapi, periksa konsistensi, dan sebutkan hal yang perlu dicek manusia.", "meet")
            job["status"] = "selesai"
            note("Bima menyerahkan hasil akhir")
        except Exception as e:  # noqa: BLE001
            job.update(status="gagal", result=f"Gagal: {e}")
            note(f"Terjadi kesalahan: {e}")


def run_solo(job, name):
    with busy:
        try:
            note(f"{name} mulai: {job['task'][:70]}")
            job["result"] = ask(name, job["task"])
            job["status"] = "selesai"
            note(f"{name} selesai")
        except Exception as e:  # noqa: BLE001
            job.update(status="gagal", result=f"Gagal: {e}")
            note(f"Terjadi kesalahan: {e}")


def start(task, target):
    task = (task or "").strip()[:2000]
    if not task:
        return jsonify(error="Tugas kosong."), 400
    if busy.locked():
        return jsonify(error="Tim masih bekerja. Tunggu sebentar."), 409
    job = {"id": int(time.time() * 1000), "task": task, "status": "berjalan", "result": "", "to": target or "Tim"}
    jobs.insert(0, job)
    del jobs[10:]
    fn = (lambda: run_solo(job, target)) if target else (lambda: run_team(job))
    threading.Thread(target=fn, daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/task")
def api_task():
    return start((request.get_json(silent=True) or {}).get("task"), None)


@app.post("/api/agent/<name>")
def api_agent(name):
    if name not in AGENTS:
        return jsonify(error="Karyawan tidak ditemukan."), 404
    return start((request.get_json(silent=True) or {}).get("task"), name)


@app.get("/api/state")
def api_state():
    return jsonify(agents=[{"n": n, "s": s} for n, s in state.items()], log=log, job=jobs[0] if jobs else None)


@app.get("/")
def index():
    return app.send_static_file("index.html")


if __name__ == "__main__":
    # Dengan password -> boleh diakses dari luar (hosting). Tanpa password -> hanya lokal.
    app.run(host="0.0.0.0" if PASSWORD else "127.0.0.1", port=int(os.getenv("PORT", 5000)))
