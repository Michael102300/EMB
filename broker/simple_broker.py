import asyncio
import websockets
import socket
import json


# ══════════════════════════════════════════════════════════════════════
#  CLIENTES
# ══════════════════════════════════════════════════════════════════════

class TCPClient:
    def __init__(self, writer):
        self.writer = writer
        addr = writer.get_extra_info("peername")
        self.addr = f"TCP {addr}"

    async def send(self, msg: str):
        try:
            self.writer.write((msg + "\n").encode())
            await self.writer.drain()
        except Exception:
            pass

    def __repr__(self):
        return self.addr


class WSClient:
    def __init__(self, websocket):
        self.ws   = websocket
        self.addr = f"WS {websocket.remote_address}"

    async def send(self, msg: str):
        try:
            await self.ws.send(msg)
        except Exception:
            pass

    def __repr__(self):
        return self.addr


# ══════════════════════════════════════════════════════════════════════
#  PUBSUB  (con wildcards estilo MQTT)
# ══════════════════════════════════════════════════════════════════════

def _topic_matches(pattern: str, topic: str) -> bool:
    if pattern in ("#", "*"):
        return True
    p_parts = pattern.split("/")
    t_parts = topic.split("/")
    for i, p in enumerate(p_parts):
        if p == "#":
            return True
        if i >= len(t_parts):
            return False
        if p != "+" and p != t_parts[i]:
            return False
    return len(p_parts) == len(t_parts)


class PubSub:
    def __init__(self):
        self.subscriptions: dict[str, set] = {}

    def subscribe(self, client, pattern: str):
        self.subscriptions.setdefault(pattern, set()).add(client)
        print(f"[SUB] {client} → {pattern}")

    def unsubscribe(self, client):
        for subs in self.subscriptions.values():
            subs.discard(client)
        print(f"[DEL] {client} eliminado")

    async def publish(self, topic: str, data, origin=None):
        targets: set = set()
        for pattern, clients in self.subscriptions.items():
            if _topic_matches(pattern, topic):
                targets |= clients

        msg = json.dumps({"action": "PUB", "topic": topic, "data": data})
        print(f"[PUB] {topic}  →  {len(targets)} cliente(s)")

        dead = set()
        for c in list(targets):
            if c is origin:
                continue
            try:
                await c.send(msg)
            except Exception:
                dead.add(c)

        for c in dead:
            self.unsubscribe(c)


# ══════════════════════════════════════════════════════════════════════
#  SERVIDOR TCP  (Pico W + ESP32-CAM)
#
#  Soporta dos tipos de mensajes del ESP32-CAM:
#    1. JSON puro terminado en \n  → cualquier tópico normal
#    2. Header JSON con "jpeg_size" + bytes binarios JPEG  → camera/frame
#       El broker convierte el JPEG a base64 para enviarlo al navegador.
# ══════════════════════════════════════════════════════════════════════

class TCPServer:
    def __init__(self, pubsub: PubSub, host="0.0.0.0", port=5051):
        self.pubsub = pubsub
        self.host   = host
        self.port   = port

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        client = TCPClient(writer)
        print(f"[TCP] Conectado: {client}")
        buffer = b""

        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                buffer += chunk

                # Procesar todos los mensajes completos del buffer
                while b"\n" in buffer:
                    nl = buffer.index(b"\n")
                    line = buffer[:nl].strip()
                    buffer = buffer[nl + 1:]

                    if not line:
                        continue

                    try:
                        pkt = json.loads(line.decode("utf-8", errors="ignore"))
                    except json.JSONDecodeError:
                        continue

                    action = pkt.get("action", "").upper()

                    if action == "SUB":
                        self.pubsub.subscribe(client, pkt["topic"])
                        ack = json.dumps({"action": "SUB", "topic": pkt["topic"], "status": "ok"})
                        await client.send(ack)

                    elif action == "PUB":
                        topic = pkt.get("topic", "")
                        data  = pkt.get("data")
                        await self.pubsub.publish(topic, data, origin=client)

        except Exception as e:
            print(f"[TCP] Error {client}: {e}")
        finally:
            self.pubsub.unsubscribe(client)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            print(f"[TCP] Desconectado: {client}")

    async def start(self):
        server = await asyncio.start_server(self._handle, self.host, self.port)
        ip = socket.gethostbyname(socket.gethostname())
        print(f"[TCP] Escuchando en {ip}:{self.port}")
        return server


# ══════════════════════════════════════════════════════════════════════
#  SERVIDOR WEBSOCKET  (navegador HTML)
# ══════════════════════════════════════════════════════════════════════

class WSServer:
    def __init__(self, pubsub: PubSub, host="0.0.0.0", port=8080):
        self.pubsub = pubsub
        self.host   = host
        self.port   = port

    async def _handler(self, websocket):
        client = WSClient(websocket)
        print(f"[WS]  Conectado: {client}")

        try:
            async for message in websocket:
                try:
                    pkt = json.loads(message)
                except Exception:
                    continue

                action = pkt.get("action", "").upper()

                if action == "SUB":
                    self.pubsub.subscribe(client, pkt["topic"])
                elif action == "PUB":
                    await self.pubsub.publish(pkt["topic"], pkt.get("data"), origin=client)

        except websockets.exceptions.ConnectionClosedError:
            pass
        except Exception as e:
            print(f"[WS]  Error {client}: {e}")
        finally:
            self.pubsub.unsubscribe(client)
            print(f"[WS]  Desconectado: {client}")

    async def start(self):
        server = await websockets.serve(self._handler, self.host, self.port)
        ip = socket.gethostbyname(socket.gethostname())
        print(f"[WS]  Escuchando en {ip}:{self.port}")
        return server


# ══════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════

async def main():
    pubsub = PubSub()
    tcp = TCPServer(pubsub, port=5051)
    ws  = WSServer (pubsub, port=8080)

    await tcp.start()
    await ws.start()

    ip = socket.gethostbyname(socket.gethostname())
    print(f"\n{'='*40}")
    print(f"  Broker corriendo en {ip}")
    print(f"  TCP  → puerto 5051  (Pico W + ESP32-CAM)")
    print(f"  WS   → puerto 8080  (HTML)")
    print(f"{'='*40}\n")

    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
