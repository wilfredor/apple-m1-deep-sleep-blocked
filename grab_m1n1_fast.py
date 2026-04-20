"""Fast m1n1 proxy grabber: pre-imports + parallel ACM0/ACM1 threads."""
import sys, os, time, threading, glob
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
os.chdir("/home/wilfredor/m1n1/proxyclient")

from m1n1.proxy import UartInterface, M1N1Proxy

print("[grabber] armed, preimports done", flush=True)

held_lock = threading.Lock()
held = {"owner": None, "iface": None, "proxy": None}
stop_event = threading.Event()


def try_port(port):
    while not stop_event.is_set():
        with held_lock:
            if held["owner"] is not None:
                return
        if not os.path.exists(port):
            time.sleep(0.05)
            continue
        try:
            iface = UartInterface(device=port, debug=False)
            proxy = M1N1Proxy(iface, debug=False)
            proxy.nop()
        except Exception as e:
            time.sleep(0.05)
            continue
        with held_lock:
            if held["owner"] is None:
                held["owner"] = port
                held["iface"] = iface
                held["proxy"] = proxy
                print(f"[grabber] GRABBED {port}", flush=True)
                return
        try:
            iface.dev.close()
        except Exception:
            pass
        return


tried_ports = set()
threads = []


def spawn_thread_for(port):
    t = threading.Thread(target=try_port, args=(port,), daemon=True)
    t.start()
    threads.append(t)


def scan_and_spawn():
    ports = sorted(glob.glob("/dev/ttyACM*"))
    for port in ports:
        if port not in tried_ports:
            tried_ports.add(port)
            print(f"[grabber] scanning new port {port}", flush=True)
            spawn_thread_for(port)


scan_and_spawn()

try:
    n = 0
    while True:
        with held_lock:
            owner = held["owner"]
            proxy = held["proxy"]
        if owner is None:
            scan_and_spawn()
            time.sleep(0.1)
            continue
        try:
            proxy.nop()
            n += 1
            if n % 20 == 0:
                print(f"[grabber] NOP x{n} alive on {owner}", flush=True)
            time.sleep(0.25)
        except Exception as e:
            print(f"[grabber] LOST {owner}: {e}", flush=True)
            with held_lock:
                held["owner"] = None
                held["iface"] = None
                held["proxy"] = None
            stop_event.clear()
            tried_ports.clear()
            scan_and_spawn()
except KeyboardInterrupt:
    stop_event.set()
