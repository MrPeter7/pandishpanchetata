from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Body
import asyncio
import json
import sqlite3
from datetime import datetime
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

DB_PATH = "safehome.db"
TCP_PORT = 9000

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS rooms (
            family_id TEXT,
            room_code TEXT,
            occupied INTEGER,
            updated_at TEXT,
            PRIMARY KEY (family_id, room_code)
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            family_id TEXT,
            room_code TEXT,
            place TEXT,
            member_name TEXT,
            reason TEXT,
            active INTEGER,
            created_at TEXT
        )
    """)
    conn.commit()
    conn.close()

def get_family_state(family_id: str):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    rooms = {
        r["room_code"]: {"occupied": bool(r["occupied"]), "updated_at": r["updated_at"]}
        for r in c.execute("SELECT * FROM rooms WHERE family_id = ?", (family_id,))
    }
    events = [
        dict(e) for e in c.execute(
            "SELECT * FROM events WHERE family_id = ? ORDER BY id DESC LIMIT 20",
            (family_id,)
        )
    ]
    conn.close()
    return {"family_id": family_id, "rooms": rooms, "events": events}

def save_esp_packet(pkt: dict):
    family_id = pkt.get("family_id", "fam_01")
    room_code = str(pkt.get("room", "BEDROOM")).upper()
    place = pkt.get("place", room_code)
    status = pkt.get("status", "OK")
    occupied = 1 if pkt.get("occupied", False) else 0
    reason = pkt.get("reason", "")
    now = datetime.now().isoformat(timespec="seconds")

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        INSERT INTO rooms (family_id, room_code, occupied, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(family_id, room_code) DO UPDATE SET
            occupied = excluded.occupied,
            updated_at = excluded.updated_at
    """, (family_id, room_code, occupied, now))

    if status == "EMERGENCY":
        c.execute("""
            INSERT INTO events (family_id, room_code, place, member_name, reason, active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
        """, (family_id, room_code, place, "Домашни сензори", reason or "FALL", now))
    elif status == "OK":
        c.execute("UPDATE events SET active = 0 WHERE family_id = ? AND active = 1", (family_id,))

    conn.commit()
    conn.close()
    return family_id

class ConnectionManager:
    def __init__(self):
        self.clients: dict[str, list[WebSocket]] = {}

    async def connect(self, family_id: str, ws: WebSocket):
        await ws.accept()
        self.clients.setdefault(family_id, []).append(ws)
        await ws.send_json(get_family_state(family_id))

    def disconnect(self, family_id: str, ws: WebSocket):
        if family_id in self.clients and ws in self.clients[family_id]:
            self.clients[family_id].remove(ws)

    async def broadcast(self, family_id: str):
        state = get_family_state(family_id)
        dead = []
        for ws in self.clients.get(family_id, []):
            try:
                await ws.send_json(state)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(family_id, ws)

manager = ConnectionManager()

async def handle_esp_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    addr = writer.get_extra_info("peername")
    print(f"[ESP SOCKET] Connected: {addr}")
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="ignore").strip()
            if not text:
                continue
            print(f"[ESP -> API] {text}")
            try:
                pkt = json.loads(text)
                fam_id = save_esp_packet(pkt)
                await manager.broadcast(fam_id)
                writer.write(b"OK\n")
                await writer.drain()
            except Exception as ex:
                print("[ESP PARSE ERR]", ex)
    except Exception as ex:
        print("[ESP SOCKET ERR]", ex)
    finally:
        writer.close()
        await writer.wait_closed()
        print(f"[ESP SOCKET] Disconnected: {addr}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    server = await asyncio.start_server(handle_esp_client, "0.0.0.0", TCP_PORT)
    print(f"[TCP SOCKET] Listening for ESP32 on 0.0.0.0:{TCP_PORT}")
    try:
        yield
    finally:
        server.close()
        await server.wait_closed()

app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.websocket("/ws/{family_id}")
async def websocket_endpoint(ws: WebSocket, family_id: str):
    await manager.connect(family_id, ws)
    try:
        while True:
            msg = await ws.receive_text()
            if msg == "ack":
                save_esp_packet({"family_id": family_id, "status": "OK"})
                await manager.broadcast(family_id)
    except WebSocketDisconnect:
        manager.disconnect(family_id, ws)

@app.get("/families/{family_id}/state")
def api_get_state(family_id: str):
    return get_family_state(family_id)
@app.post("/families/{family_id}/rooms/{room_code}")
async def api_update_room(family_id: str, room_code: str, data: dict = Body(...)):
    save_esp_packet({
        "family_id": family_id,
        "room": room_code,
        "status": "OCCUPIED" if data.get("occupied") else "EMPTY",
        "occupied": bool(data.get("occupied", False)),
    })
    await manager.broadcast(family_id)
    return {"ok": True}

@app.post("/families/{family_id}/events")
async def api_create_event(family_id: str, data: dict = Body(...)):
    save_esp_packet({
        "family_id": family_id,
        "room": data.get("room_code", "BEDROOM"),
        "place": data.get("place", "Спалня"),
        "status": "EMERGENCY",
        "occupied": True,
        "reason": data.get("reason", "FALL"),
    })
    await manager.broadcast(family_id)
    return {"ok": True}

@app.post("/families/{family_id}/acknowledge")
async def api_ack(family_id: str, data: dict = Body(default={})):
    save_esp_packet({"family_id": family_id, "status": "OK"})
    await manager.broadcast(family_id)
    return {"ok": True}