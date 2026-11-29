#!/usr/bin/env python3
"""Ngftp – carica e scarica file dai tuoi server FTP / FTPS.

Solo libreria standard di Python. Il server ascolta su 127.0.0.1. Lo avvia e lo spegne Ngftp.app (mac/main.swift);
lanciato a mano (python3 server.py --apri) si chiude da solo quando chiudi la pagina.
Le connessioni stanno in ~/Library/Application Support/Ngftp/connessioni.json,
le password nel Portachiavi di macOS (servizio "Ngftp").
"""
import ftplib
import json
import logging
import os
import posixpath
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTA = int(os.environ.get("NGFTP_PORTA", 8791))
HOST = "127.0.0.1"
BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DATI = os.environ.get("NGFTP_DATI") or os.path.expanduser("~/Library/Application Support/Ngftp")
TMP = os.path.join(DATI, "tmp")
FILE_CONN = os.path.join(DATI, "connessioni.json")
FILE_PREF = os.path.join(DATI, "preferenze.json")
SERVIZIO = os.environ.get("NGFTP_SERVIZIO", "Ngftp")
TIMEOUT_INATTIVO = 150   # secondi senza segnali dalla finestra prima di chiudere
TIMEOUT_CIAO = 6         # secondi dopo la chiusura della finestra

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("ngftp")


# ------------------------------------------------------------------ file dati
def leggi_json(percorso, predefinito):
    try:
        with open(percorso, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return predefinito


def scrivi_json(percorso, dati):
    os.makedirs(os.path.dirname(percorso), exist_ok=True)
    tmp = percorso + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dati, f, ensure_ascii=False, indent=2)
    if os.path.exists(percorso):
        shutil.copyfile(percorso, percorso + ".bak")
    os.replace(tmp, percorso)


def connessioni():
    return leggi_json(FILE_CONN, [])


def preferenze():
    p = leggi_json(FILE_PREF, {})
    p.setdefault("cartellaDownload", os.path.expanduser("~/Downloads"))
    return p


# ------------------------------------------------------------ Portachiavi
def pw_salva(cid, nome, pw):
    subprocess.run(["security", "add-generic-password", "-U", "-s", SERVIZIO, "-a", cid,
                    "-l", f"Ngftp – {nome}", "-w", pw], check=True, capture_output=True)


def pw_leggi(cid):
    r = subprocess.run(["security", "find-generic-password", "-s", SERVIZIO, "-a", cid, "-w"],
                       capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def pw_elimina(cid):
    subprocess.run(["security", "delete-generic-password", "-s", SERVIZIO, "-a", cid],
                   capture_output=True)


# ------------------------------------------------------------------- FTP
class FTPTLSRiuso(ftplib.FTP_TLS):
    """FTPS che riusa la sessione TLS anche sul canale dati (lo chiedono vsftpd,
    FileZilla Server e molti hosting: senza dà l'errore 522)."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host,
                                            session=self.sock.session)
        return conn, size


def apri_ftp(c, pw):
    ftps = c.get("protocollo") == "ftps"
    if ftps:
        ctx = ssl.create_default_context()
        if c.get("noVerifica"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        f = FTPTLSRiuso(context=ctx, timeout=30)
    else:
        f = ftplib.FTP(timeout=30)
    f.encoding = "utf-8"
    f.connect(c["host"].strip(), int(c.get("porta") or 21))
    f.login((c.get("utente") or "anonymous").strip(), pw or "")
    if ftps:
        f.prot_p()
    f.set_pasv(True)
    try:
        f.sendcmd("OPTS UTF8 ON")
    except ftplib.all_errors:
        pass
    return f


def chiudi_ftp(f):
    if not f:
        return
    try:
        f.quit()
    except Exception:
        try:
            f.close()
        except Exception:
            pass


def data_mlsd(s):
    if not s or len(s) < 12:
        return ""
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"


RE_DOS = re.compile(r"^(\d\d-\d\d-\d\d\d?\d?)\s+(\d\d:\d\d[AP]M)\s+(<DIR>|\d+)\s+(.+)$", re.I)


def elenca(f, percorso):
    voci = []
    try:
        for nome, fatti in f.mlsd(percorso, facts=["type", "size", "modify"]):
            tipo = fatti.get("type", "").lower()
            if tipo in ("cdir", "pdir") or nome in (".", ".."):
                continue
            link = "slink" in tipo
            voci.append({
                "nome": nome,
                "cartella": tipo == "dir",
                "link": link,
                "dimensione": int(fatti["size"]) if fatti.get("size", "").isdigit() else None,
                "modificato": data_mlsd(fatti.get("modify")),
            })
    except ftplib.error_perm as e:
        if not str(e).startswith(("500", "501", "502", "504")):
            raise
        voci = elenca_list(f, percorso)
    voci.sort(key=lambda v: (not v["cartella"], v["nome"].casefold()))
    return voci


def elenca_list(f, percorso):
    righe = []
    f.cwd(percorso)
    f.retrlines("LIST", righe.append)
    voci = []
    for r in righe:
        m = RE_DOS.match(r)
        if m:
            d = m.group(3)
            voci.append({"nome": m.group(4), "cartella": d.upper() == "<DIR>", "link": False,
                         "dimensione": None if d.upper() == "<DIR>" else int(d),
                         "modificato": f"{m.group(1)} {m.group(2)}"})
            continue
        parti = r.split(None, 8)
        if len(parti) < 9 or r.startswith("total"):
            continue
        perm, nome = parti[0], parti[8]
        link = perm.startswith("l")
        if link:
            nome = nome.split(" -> ")[0]
        if nome in (".", ".."):
            continue
        voci.append({"nome": nome, "cartella": perm.startswith("d"), "link": link,
                     "dimensione": int(parti[4]) if parti[4].isdigit() and not perm.startswith("d") else None,
                     "modificato": " ".join(parti[5:8])})
    return voci


def messaggio_errore(e):
    s = str(e)
    if isinstance(e, ftplib.error_perm) and s.startswith("530"):
        return "Utente o password non accettati dal server."
    if isinstance(e, ssl.SSLCertVerificationError):
        return ("Il certificato del server non è valido per questo indirizzo. Se ti fidi del server, "
                "modifica la connessione e spunta \"Non controllare il certificato\".")
    if isinstance(e, ssl.SSLError):
        return f"Problema con la connessione protetta (FTPS): {s}"
    if isinstance(e, socket_gaierror):
        return "Indirizzo del server non trovato. Controlla di averlo scritto bene."
    if isinstance(e, ConnectionRefusedError):
        return "Il server ha rifiutato la connessione. Controlla indirizzo e porta."
    if isinstance(e, TimeoutError):
        return "Il server non risponde (tempo scaduto). Controlla indirizzo, porta e connessione a internet."
    if isinstance(e, ftplib.error_perm) and s.startswith("550"):
        return f"Il server non lo permette o il file non esiste: {s[4:]}"
    return s or e.__class__.__name__


from socket import gaierror as socket_gaierror  # noqa: E402


# ------------------------------------------------------- sessione di navigazione
class Sessione:
    def __init__(self):
        self.lock = threading.Lock()
        self.conn = None
        self.pw = None
        self.ftp = None

    def apri(self, c, pw):
        with self.lock:
            chiudi_ftp(self.ftp)
            self.ftp = None
            f = apri_ftp(c, pw)
            self.conn, self.pw, self.ftp = c, pw, f
            try:
                home = f.pwd()
            except ftplib.all_errors:
                home = "/"
            return (c.get("cartella") or "").strip() or home

    def chiudi(self):
        with self.lock:
            chiudi_ftp(self.ftp)
            self.ftp = self.conn = self.pw = None

    def esegui(self, fn):
        """Esegue fn(ftp); se la connessione è caduta (succede dopo qualche minuto
        di inattività) si ricollega una volta e riprova."""
        with self.lock:
            if not self.conn:
                raise RuntimeError("Non sei collegato a nessun server.")
            for tentativo in (1, 2):
                try:
                    if self.ftp is None:
                        self.ftp = apri_ftp(self.conn, self.pw)
                    return fn(self.ftp)
                except (OSError, EOFError, ftplib.error_temp, ftplib.error_reply) as e:
                    if isinstance(e, ftplib.error_temp) and not str(e).startswith("421"):
                        raise
                    chiudi_ftp(self.ftp)
                    self.ftp = None
                    if tentativo == 2:
                        raise


SESSIONE = Sessione()


# ------------------------------------------------------------ trasferimenti
class Annullato(Exception):
    pass


class Trasferimenti:
    def __init__(self):
        self.lock = threading.Condition()
        self.lavori = []
        self.ftp = None
        self.ftp_chiave = None
        threading.Thread(target=self._ciclo, daemon=True).start()

    def aggiungi(self, **kw):
        lav = {"id": uuid.uuid4().hex[:10], "stato": "attesa", "fatto": 0, "totale": None,
               "errore": "", "annulla": False, **kw}
        with self.lock:
            self.lavori.append(lav)
            self.lock.notify()
        return lav

    def elenco(self):
        with self.lock:
            return [{k: v for k, v in l.items() if k not in ("conn", "pw", "tmp", "annulla")}
                    for l in self.lavori]

    def attivi(self):
        with self.lock:
            return any(l["stato"] in ("attesa", "in corso") for l in self.lavori)

    def annulla(self, lid):
        with self.lock:
            for l in self.lavori:
                if l["id"] == lid:
                    l["annulla"] = True
                    if l["stato"] == "attesa":
                        self._fine(l, "annullato")

    def pulisci(self):
        with self.lock:
            self.lavori = [l for l in self.lavori if l["stato"] in ("attesa", "in corso")]

    def _fine(self, l, stato, errore=""):
        l["stato"], l["errore"] = stato, errore
        tmp = l.get("tmp")
        if tmp and os.path.exists(tmp):
            os.remove(tmp)

    def _ciclo(self):
        while True:
            with self.lock:
                while not any(l["stato"] == "attesa" for l in self.lavori):
                    self.lock.wait(30)
                    if not any(l["stato"] == "attesa" for l in self.lavori) and self.ftp:
                        chiudi_ftp(self.ftp)   # nessun lavoro: libera la connessione
                        self.ftp = None
                l = next(l for l in self.lavori if l["stato"] == "attesa")
                l["stato"] = "in corso"
            try:
                self._esegui(l)
                self._fine(l, "fatto")
            except Annullato:
                chiudi_ftp(self.ftp)
                self.ftp = None
                self._fine(l, "annullato")
            except Exception as e:  # noqa: BLE001
                log.exception("trasferimento fallito")
                chiudi_ftp(self.ftp)
                self.ftp = None
                self._fine(l, "errore", messaggio_errore(e))

    def _connessione(self, l):
        chiave = (l["conn"]["id"], l["conn"].get("host"))
        if self.ftp and self.ftp_chiave == chiave:
            try:
                self.ftp.voidcmd("NOOP")
                return self.ftp
            except Exception:
                chiudi_ftp(self.ftp)
        self.ftp = apri_ftp(l["conn"], l["pw"])
        self.ftp_chiave = chiave
        return self.ftp

    def _esegui(self, l):
        f = self._connessione(l)
        f.voidcmd("TYPE I")

        def avanza(blocco):
            if l["annulla"]:
                raise Annullato()
            l["fatto"] += len(blocco)

        if l["tipo"] == "su":
            l["totale"] = os.path.getsize(l["tmp"])
            with open(l["tmp"], "rb") as fh:
                f.storbinary("STOR " + l["remoto"], fh, blocksize=65536,
                             callback=avanza)
        else:
            try:
                l["totale"] = f.size(l["remoto"])
            except ftplib.all_errors:
                pass
            dest = libero(os.path.join(l["cartella"], l["nome"]))
            parte = dest + ".part"
            try:
                with open(parte, "wb") as fh:
                    def scrivi(b):
                        fh.write(b)
                        avanza(b)
                    f.retrbinary("RETR " + l["remoto"], scrivi, blocksize=65536)
                os.replace(parte, dest)
                l["locale"] = dest
            finally:
                if os.path.exists(parte):
                    os.remove(parte)


def libero(percorso):
    """Non sovrascrive: "foto.jpg" diventa "foto (1).jpg" se esiste già."""
    if not os.path.exists(percorso):
        return percorso
    radice, est = os.path.splitext(percorso)
    n = 1
    while os.path.exists(f"{radice} ({n}){est}"):
        n += 1
    return f"{radice} ({n}){est}"


TRASF = Trasferimenti()


# ------------------------------------------------------------- vita del server
ULTIMO_SEGNALE = time.time()
CIAO_A = None


def sorveglia(server):
    global CIAO_A
    nativo = os.environ.get("NGFTP_NATIVO") == "1"
    while True:
        time.sleep(2)
        if nativo:
            # aperto da Ngftp.app: è la finestra nativa a spegnermi; esco da solo
            # solo se l'app è sparita senza salutare (es. chiusura forzata)
            if os.getppid() == 1:
                log.info("app chiusa: esco")
                SESSIONE.chiudi()
                os._exit(0)
            continue
        if TRASF.attivi():
            continue
        ora = time.time()
        finestra_chiusa = CIAO_A and ora - CIAO_A > TIMEOUT_CIAO and ULTIMO_SEGNALE < CIAO_A
        if finestra_chiusa or ora - ULTIMO_SEGNALE > TIMEOUT_INATTIVO:
            log.info("finestra chiusa: esco")
            SESSIONE.chiudi()
            shutil.rmtree(TMP, ignore_errors=True)
            os._exit(0)


# ------------------------------------------------------------------- HTTP
class Gestore(BaseHTTPRequestHandler):
    server_version = "Ngftp"

    def log_message(self, fmt, *args):
        pass

    # --- risposte
    def _json(self, dati, codice=200):
        corpo = json.dumps(dati, ensure_ascii=False).encode()
        self.send_response(codice)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _errore(self, msg, codice=400):
        self._json({"errore": msg}, codice)

    def _corpo_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORTA}", f"localhost:{PORTA}")

    def _api_ok(self):
        # l'intestazione personalizzata impedisce ad altri siti aperti nel browser
        # di chiamare l'app (servirebbe un permesso CORS che non diamo)
        return self._host_ok() and self.headers.get("X-Ngftp") == "1"

    # --- GET
    def do_GET(self):
        global ULTIMO_SEGNALE
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if not self._host_ok():
            return self._errore("host non valido", 403)
        if url.path in ("/", "/index.html"):
            return self._statico("index.html", "text/html; charset=utf-8")
        if url.path == "/icona.png":
            return self._statico("icona.png", "image/png")
        if not url.path.startswith("/api/"):
            return self._errore("non trovato", 404)
        if url.path == "/api/ping" and self.headers.get("X-Ngftp") == "1":
            ULTIMO_SEGNALE = time.time()
            return self._json({"app": "ngftp", "collegato": bool(SESSIONE.conn),
                               "trasferimenti": TRASF.elenco()})
        if not self._api_ok():
            return self._errore("richiesta non permessa", 403)
        try:
            if url.path == "/api/connessioni":
                lista = connessioni()
                return self._json([{**c, "haPassword": bool(c.get("haPassword"))} for c in lista])
            if url.path == "/api/preferenze":
                return self._json(preferenze())
            if url.path == "/api/lista":
                percorso = q.get("percorso") or "/"
                voci = SESSIONE.esegui(lambda f: elenca(f, percorso))
                return self._json({"percorso": percorso, "voci": voci})
            if url.path == "/api/trasferimenti":
                return self._json(TRASF.elenco())
        except Exception as e:  # noqa: BLE001
            log.exception("errore GET")
            return self._errore(messaggio_errore(e), 500)
        return self._errore("non trovato", 404)

    def _statico(self, nome, tipo):
        p = os.path.join(STATIC, nome)
        try:
            with open(p, "rb") as f:
                corpo = f.read()
        except OSError:
            return self._errore("non trovato", 404)
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    # --- POST
    def do_POST(self):
        global CIAO_A
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path == "/api/ciao" and self._host_ok():   # finestra chiusa (sendBeacon)
            CIAO_A = time.time()
            self.send_response(204)
            self.end_headers()
            return
        if not self._api_ok():
            return self._errore("richiesta non permessa", 403)
        try:
            if url.path == "/api/carica":
                return self._carica(q)
            d = self._corpo_json()
            fn = getattr(self, "_p_" + url.path[5:].replace("-", "_"), None)
            if not fn:
                return self._errore("non trovato", 404)
            return fn(d)
        except Exception as e:  # noqa: BLE001
            log.exception("errore POST")
            return self._errore(messaggio_errore(e), 500)

    def _p_salva_connessione(self, d):
        lista = connessioni()
        cid = d.get("id") or uuid.uuid4().hex[:12]
        vecchia = next((c for c in lista if c["id"] == cid), {})
        host = (d.get("host") or "").strip()
        for pref in ("ftp://", "ftps://", "sftp://"):
            if host.lower().startswith(pref):
                host = host[len(pref):]
        host = host.rstrip("/")
        if not host:
            return self._errore("Scrivi l'indirizzo del server.")
        c = {
            "id": cid,
            "nome": (d.get("nome") or "").strip() or host,
            "host": host,
            "porta": int(d.get("porta") or 21),
            "protocollo": "ftps" if d.get("protocollo") == "ftps" else "ftp",
            "utente": (d.get("utente") or "").strip(),
            "cartella": (d.get("cartella") or "").strip(),
            "noVerifica": bool(d.get("noVerifica")),
            "haPassword": vecchia.get("haPassword", False),
        }
        if d.get("password"):
            pw_salva(cid, c["nome"], d["password"])
            c["haPassword"] = True
        elif d.get("dimenticaPassword"):
            pw_elimina(cid)
            c["haPassword"] = False
        lista = [x for x in lista if x["id"] != cid] + [c] if not vecchia else \
            [c if x["id"] == cid else x for x in lista]
        scrivi_json(FILE_CONN, lista)
        return self._json(c)

    def _p_elimina_connessione(self, d):
        cid = d.get("id")
        scrivi_json(FILE_CONN, [c for c in connessioni() if c["id"] != cid])
        pw_elimina(cid)
        return self._json({"ok": True})

    def _p_ordina_connessioni(self, d):
        ordine = d.get("ordine") or []
        lista = connessioni()
        lista.sort(key=lambda c: ordine.index(c["id"]) if c["id"] in ordine else 1e9)
        scrivi_json(FILE_CONN, lista)
        return self._json({"ok": True})

    def _p_connetti(self, d):
        c = next((x for x in connessioni() if x["id"] == d.get("id")), None)
        if not c:
            return self._errore("Connessione non trovata.", 404)
        pw = d.get("password") or (pw_leggi(c["id"]) if c.get("haPassword") else "") or ""
        cartella = SESSIONE.apri(c, pw)
        return self._json({"connessione": c, "cartella": cartella})

    def _p_disconnetti(self, d):
        SESSIONE.chiudi()
        return self._json({"ok": True})

    def _p_scarica(self, d):
        if not SESSIONE.conn:
            return self._errore("Non sei collegato a nessun server.")
        cartella = preferenze()["cartellaDownload"]
        os.makedirs(cartella, exist_ok=True)
        creati = []
        for remoto in d.get("percorsi") or []:
            lav = TRASF.aggiungi(tipo="giu", nome=posixpath.basename(remoto), remoto=remoto,
                                 cartella=cartella, conn=SESSIONE.conn, pw=SESSIONE.pw)
            creati.append(lav["id"])
        return self._json({"ok": True, "lavori": creati})

    def _carica(self, q):
        if not SESSIONE.conn:
            return self._errore("Non sei collegato a nessun server.")
        nome = posixpath.basename((q.get("nome") or "").replace("\\", "/"))
        if not nome:
            return self._errore("Nome del file mancante.")
        remoto = posixpath.join(q.get("cartella") or "/", nome)
        n = int(self.headers.get("Content-Length") or 0)
        os.makedirs(TMP, exist_ok=True)
        tmp = os.path.join(TMP, uuid.uuid4().hex)
        with open(tmp, "wb") as fh:
            resto = n
            while resto > 0:
                blocco = self.rfile.read(min(1 << 20, resto))
                if not blocco:
                    break
                fh.write(blocco)
                resto -= len(blocco)
        if resto > 0:
            os.remove(tmp)
            return self._errore("Il file non è arrivato per intero.")
        lav = TRASF.aggiungi(tipo="su", nome=nome, remoto=remoto, tmp=tmp, totale=n,
                             conn=SESSIONE.conn, pw=SESSIONE.pw)
        return self._json({"ok": True, "lavoro": lav["id"]})

    def _p_annulla(self, d):
        TRASF.annulla(d.get("id"))
        return self._json({"ok": True})

    def _p_pulisci(self, d):
        TRASF.pulisci()
        return self._json({"ok": True})

    def _p_scegli_cartella(self, d):
        attuale = preferenze()["cartellaDownload"]
        script = ['-e', 'activate', '-e',
                  'POSIX path of (choose folder with prompt "Dove salvo i file scaricati?" '
                  f'default location (POSIX file "{attuale}"))']
        r = subprocess.run(["osascript", *script], capture_output=True, text=True)
        if r.returncode != 0:
            return self._json({"annullato": True})
        p = preferenze()
        p["cartellaDownload"] = r.stdout.strip().rstrip("/") or "/"
        scrivi_json(FILE_PREF, p)
        return self._json(p)

    def _p_apri_cartella(self, d):
        subprocess.run(["open", preferenze()["cartellaDownload"]])
        return self._json({"ok": True})

    def _p_mostra(self, d):
        p = d.get("percorso") or ""
        if os.path.exists(p):
            subprocess.run(["open", "-R", p])
        return self._json({"ok": True})


def main():
    os.makedirs(DATI, exist_ok=True)
    shutil.rmtree(TMP, ignore_errors=True)
    try:
        server = ThreadingHTTPServer((HOST, PORTA), Gestore)
    except OSError:
        log.info("Ngftp è già aperto sulla porta %s", PORTA)
        sys.exit(0)
    server.daemon_threads = True
    threading.Thread(target=sorveglia, args=(server,), daemon=True).start()
    log.info("Ngftp su http://%s:%s/", HOST, PORTA)
    if "--apri" in sys.argv:
        subprocess.Popen(["open", f"http://{HOST}:{PORTA}/"])
    server.serve_forever()


if __name__ == "__main__":
    main()
