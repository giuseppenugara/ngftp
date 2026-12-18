#!/usr/bin/env python3
"""Ngftp – carica e scarica file dai tuoi server FTP / FTPS.

Solo libreria standard di Python (3.9+). Lo avvia e lo spegne Ngftp.app (mac/main.swift).
Sicurezza:
- ascolta su 127.0.0.1, su una porta scelta dal sistema a ogni avvio;
- ogni chiamata /api/ richiede un gettone casuale, diverso a ogni avvio, che l'app
  passa su stdin (mai in argomenti o variabili d'ambiente);
- le password stanno nel Portachiavi e le legge solo Ngftp.app: qui arrivano su stdin,
  quando servono, e restano soltanto in memoria.
"""
import ftplib
import hmac
import json
import logging
import os
import posixpath
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from socket import gaierror as socket_gaierror
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTA = 0                # la sceglie il sistema in main()
GETTONE = ""             # arriva da Ngftp.app in main()
HOST = "127.0.0.1"
BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DATI = os.environ.get("NGFTP_DATI") or os.path.expanduser("~/Library/Application Support/Ngftp")
FILE_CONN = os.path.join(DATI, "connessioni.json")
FILE_PREF = os.path.join(DATI, "preferenze.json")
TMP = ""                 # cartella privata (0700) creata in main()
os.umask(0o077)          # tutto ciò che scrivo è leggibile solo dal mio utente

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
class Portachiavi:
    """Chiede le password a Ngftp.app: una richiesta JSON per riga su stdout,
    una risposta per riga su stdin."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition()
        self.risposte = {}
        self.n = 0

    def ascolta(self):
        for riga in sys.stdin:
            try:
                r = json.loads(riga)
            except ValueError:
                continue
            with self.cond:
                self.risposte[r.get("n")] = r
                self.cond.notify_all()
        # stdin chiuso: l'app è uscita (anche per un arresto improvviso)
        shutil.rmtree(TMP, ignore_errors=True)
        os._exit(0)

    def chiedi(self, op, **dati):
        with self.lock:
            self.n += 1
            n = self.n
            invia({"n": n, "op": op, **dati})
            with self.cond:
                # il Mac può chiedere una conferma all'utente: lascia il tempo
                if not self.cond.wait_for(lambda: n in self.risposte, timeout=120):
                    raise RuntimeError("Il Portachiavi non risponde.")
                r = self.risposte.pop(n)
        if not r.get("ok"):
            raise RuntimeError("Il Portachiavi non ha permesso l'operazione. Riprova e, se il Mac "
                               "chiede il permesso, scegli Consenti.")
        return r


def invia(d):
    sys.stdout.write(json.dumps(d) + "\n")
    sys.stdout.flush()


CHIAVI = Portachiavi()


def pw_salva(cid, nome, pw):
    CHIAVI.chiedi("salva", id=cid, nome=nome, pw=pw)


def pw_leggi(cid):
    return CHIAVI.chiedi("leggi", id=cid).get("pw")


def pw_elimina(cid):
    CHIAVI.chiedi("elimina", id=cid)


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
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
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


def nome_valido(nome):
    """Un server ostile può mandare nomi con / o caratteri di controllo: li ignoro."""
    return nome not in ("", ".", "..") and "/" not in nome and not any(ord(c) < 32 or ord(c) == 127 for c in nome)


def percorso_remoto(p):
    """Percorso assoluto sul server, senza caratteri di controllo e senza "..";
    None se non va bene."""
    if not isinstance(p, str) or not p.startswith("/") or any(ord(c) < 32 or ord(c) == 127 for c in p):
        return None
    parti = [x for x in p.split("/") if x]
    if any(x in (".", "..") for x in parti):
        return None
    return "/" + "/".join(parti)


def elenca(f, percorso):
    voci = []
    try:
        for nome, fatti in f.mlsd(percorso, facts=["type", "size", "modify"]):
            tipo = fatti.get("type", "").lower()
            if tipo in ("cdir", "pdir") or not nome_valido(nome):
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
            if not nome_valido(m.group(4)):
                continue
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
        if not nome_valido(nome):
            continue
        voci.append({"nome": nome, "cartella": perm.startswith("d"), "link": link,
                     "dimensione": int(parti[4]) if parti[4].isdigit() and not perm.startswith("d") else None,
                     "modificato": " ".join(parti[5:8])})
    return voci


def esamina_cartelle(f, base, cartelle):
    """Che cosa c'è già sul server: {cartella relativa: {nome: voce}}, oppure None se la
    cartella manca. "" è la cartella base. Solleva Rifiutato se un file occupa il posto
    di una cartella."""
    trovate = {"": {v["nome"]: v for v in elenca(f, base)}}
    for rel in cartelle:   # le cartelle madri vengono sempre prima
        madre = trovate[posixpath.dirname(rel)]
        voce = (madre or {}).get(posixpath.basename(rel))
        if voce is None:
            trovate[rel] = None
        elif voce["cartella"] or voce["link"]:
            trovate[rel] = {v["nome"]: v for v in elenca(f, posixpath.join(base, rel))}
        else:
            raise Rifiutato(f"Sul server c'è già un file chiamato \"{rel}\": non posso creare la cartella.")
    return trovate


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
            # sempre un percorso assoluto, anche se la cartella è scritta senza / iniziale
            return posixpath.join(home, (c.get("cartella") or "").strip())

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


class Rifiutato(Exception):
    """Operazione rifiutata da Ngftp stesso: il messaggio è già per l'utente."""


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

    def annulla(self, lid, tutti=False):
        with self.lock:
            for l in self.lavori:
                if (tutti and l["stato"] in ("attesa", "in corso")) or l["id"] == lid:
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
                if l["tipo"] == "su" and isinstance(e, ftplib.error_perm) and str(e).startswith(("550", "553")):
                    self._fine(l, "errore", "Il server non permette di scrivere in "
                                            f"{posixpath.dirname(l['remoto'])} ({str(e)[4:]})")
                else:
                    self._fine(l, "errore", messaggio_errore(e))

    def _connessione(self, l):
        c = l["conn"]
        chiave = (c["id"], c["host"], c["porta"], c["protocollo"], c["utente"], c.get("noVerifica"), l["pw"])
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
            if not nome_valido(l["nome"]):
                raise RuntimeError("Nome del file non valido.")
            parte = os.path.join(l["cartella"], "." + uuid.uuid4().hex + ".part")
            try:
                # O_EXCL + O_NOFOLLOW: non scrivo mai sopra file o collegamenti già presenti
                fd = os.open(parte, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    def scrivi(b):
                        fh.write(b)
                        avanza(b)
                    f.retrbinary("RETR " + l["remoto"], scrivi, blocksize=65536)
                # quarantena: Gatekeeper controlla i programmi scaricati, come dal browser
                subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine",
                                f"0081;{int(time.time()):08x};Ngftp;", parte], check=True, capture_output=True)
                dest = libero(os.path.join(l["cartella"], l["nome"]))
                os.replace(parte, dest)
                l["locale"] = dest
            finally:
                if os.path.exists(parte):
                    os.remove(parte)


def libero(percorso):
    """Non sovrascrive: "foto.jpg" diventa "foto (1).jpg" se esiste già."""
    if not os.path.lexists(percorso):
        return percorso
    radice, est = os.path.splitext(percorso)
    n = 1
    while os.path.lexists(f"{radice} ({n}){est}"):
        n += 1
    return f"{radice} ({n}){est}"


TRASF = Trasferimenti()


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
        return self.headers.get("Host", "") == f"{HOST}:{PORTA}"

    def _api_ok(self):
        # gettone segreto: né altri programmi né altri utenti del Mac possono usare l'app
        dato = self.headers.get("X-Ngftp", "").encode("utf-8", "replace")
        origine = self.headers.get("Origin")
        return (self._host_ok() and bool(GETTONE) and hmac.compare_digest(dato, GETTONE.encode())
                and origine in (None, f"http://{HOST}:{PORTA}"))

    # --- GET
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if not self._host_ok():
            return self._errore("host non valido", 403)
        if url.path in ("/", "/index.html"):
            return self._statico("index.html", "text/html; charset=utf-8")
        if not url.path.startswith("/api/"):
            return self._errore("non trovato", 404)
        if not self._api_ok():
            return self._errore("richiesta non permessa", 403)
        try:
            if url.path == "/api/ping":
                return self._json({"app": "ngftp", "collegato": bool(SESSIONE.conn),
                                   "trasferimenti": TRASF.elenco()})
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
        nonce = secrets.token_urlsafe(16)
        corpo = corpo.replace(b"<script>", b'<script nonce="' + nonce.encode() + b'">')
        self.send_response(200)
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                         "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    # --- POST
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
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
            if not isinstance(e, Rifiutato):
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
        # la password salvata vale solo per il server per cui l'hai scritta: se cambia la
        # destinazione o la protezione diminuisce, va riscritta
        rimossa = False
        if vecchia and vecchia.get("haPassword") and not d.get("password"):
            if (any(vecchia.get(k) != c[k] for k in ("host", "porta", "utente"))
                    or (vecchia.get("protocollo") == "ftps" and c["protocollo"] == "ftp")
                    or (c["noVerifica"] and not vecchia.get("noVerifica"))):
                pw_elimina(cid)
                c["haPassword"] = False
                rimossa = True
        if d.get("password"):
            pw_salva(cid, c["nome"], d["password"])
            c["haPassword"] = True
        elif d.get("dimenticaPassword"):
            pw_elimina(cid)
            c["haPassword"] = False
        lista = [x for x in lista if x["id"] != cid] + [c] if not vecchia else \
            [c if x["id"] == cid else x for x in lista]
        scrivi_json(FILE_CONN, lista)
        return self._json({**c, "passwordRimossa": rimossa})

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
        if c["protocollo"] == "ftp" and c["utente"].lower() not in ("", "anonymous") and not d.get("inChiaro"):
            return self._errore("Con FTP semplice la password viaggia in chiaro: serve la tua conferma.")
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
        cartella = percorso_remoto(q.get("cartella") or "/")
        if not cartella or not nome_valido(nome):
            return self._errore("Nome del file o della cartella non valido.")
        remoto = posixpath.join(cartella, nome)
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

    def _cartelle_da_caricare(self, d):
        """Cartella di arrivo e sottocartelle relative, controllate e con le madri prima."""
        base = percorso_remoto(d.get("cartella"))
        cartelle = set()
        for rel in d.get("cartelle") or []:
            if not isinstance(rel, str) or not all(nome_valido(x) for x in rel.split("/")):
                raise Rifiutato(f"Nome di cartella non valido: {rel!r}")
            parti = rel.split("/")
            cartelle.update("/".join(parti[:i]) for i in range(1, len(parti) + 1))
        if not base:
            raise Rifiutato("Percorso non valido.")
        return base, sorted(cartelle, key=lambda x: x.split("/"))

    def _p_confronta(self, d):
        """Prima di caricare una cartella: quali file ci sono già sul server?"""
        base, cartelle = self._cartelle_da_caricare(d)
        trovate = SESSIONE.esegui(lambda f: esamina_cartelle(f, base, cartelle))
        esistenti = []
        for rel in d.get("file") or []:
            voce = (trovate.get(posixpath.dirname(rel)) or {}).get(posixpath.basename(rel))
            if voce and voce["cartella"]:
                raise Rifiutato(f"Sul server c'è già una cartella chiamata \"{rel}\": non posso caricare il file.")
            if voce:
                esistenti.append(rel)
        return self._json({"esistenti": esistenti})

    def _p_crea_cartelle(self, d):
        base, cartelle = self._cartelle_da_caricare(d)

        def lavora(f):
            # ricontrolla ogni volta: così va bene anche se la connessione cade a metà
            trovate = esamina_cartelle(f, base, cartelle)
            for rel in cartelle:
                if trovate[rel] is None:
                    try:
                        f.mkd(posixpath.join(base, rel))
                    except ftplib.error_perm as e:
                        raise Rifiutato(f"Il server non permette di creare la cartella \"{rel}\" in {base} ({str(e)[4:]}).")
        SESSIONE.esegui(lavora)
        return self._json({"ok": True})

    def _p_elimina(self, d):
        """Elimina file e cartelle vuote. Le cartelle piene non si toccano: niente
        cancellazioni a cascata con un clic."""
        voci = d.get("voci") or []
        if not SESSIONE.conn:
            return self._errore("Non sei collegato a nessun server.")
        if not voci:
            return self._errore("Nessun file scelto.")
        fatti, errori = [], []

        def lavora(f):
            for v in voci:
                p = percorso_remoto(v.get("percorso"))
                if not p or p == "/":
                    errori.append(f"{v.get('percorso')}: percorso non valido.")
                    continue
                if v["percorso"] in fatti:
                    continue
                try:
                    f.rmd(p) if v.get("cartella") else f.delete(p)
                    fatti.append(v["percorso"])
                except (ftplib.error_perm, ftplib.error_temp) as e:
                    if v.get("cartella") and str(e).startswith("550"):
                        errori.append(f"{posixpath.basename(p)}: la cartella non è vuota o non hai il permesso.")
                    else:
                        errori.append(f"{posixpath.basename(p)}: {messaggio_errore(e)}")
        SESSIONE.esegui(lavora)
        return self._json({"eliminati": fatti, "errori": errori})

    def _p_rinomina(self, d):
        if not SESSIONE.conn:
            return self._errore("Non sei collegato a nessun server.")
        vecchio = percorso_remoto(d.get("percorso"))
        nuovo = (d.get("nuovo") or "").strip()
        if not vecchio or vecchio == "/":
            return self._errore("Percorso non valido.")
        if not nome_valido(nuovo):
            return self._errore("Il nuovo nome non è valido: non può essere vuoto né contenere /.")
        cartella = posixpath.dirname(vecchio)
        dest = posixpath.join(cartella, nuovo)
        if dest == vecchio:
            return self._json({"percorso": dest})

        def lavora(f):
            # molti server sovrascrivono senza avvisare: controllo prima io
            presenti = {v["nome"] for v in elenca(f, cartella)}
            if nuovo in presenti and nuovo.casefold() != posixpath.basename(vecchio).casefold():
                raise Rifiutato(f"In questa cartella c'è già un elemento chiamato \"{nuovo}\".")
            f.rename(vecchio, dest)
        SESSIONE.esegui(lavora)
        return self._json({"percorso": dest})

    def _p_annulla(self, d):
        TRASF.annulla(d.get("id"), d.get("tutti") is True)
        return self._json({"ok": True})

    def _p_pulisci(self, d):
        TRASF.pulisci()
        return self._json({"ok": True})

    def _p_scegli_cartella(self, d):
        attuale = preferenze()["cartellaDownload"]
        # il percorso passa come argomento, non dentro il codice AppleScript
        script = ["-e", "on run argv", "-e", "activate", "-e",
                  'return POSIX path of (choose folder with prompt "Dove salvo i file scaricati?" '
                  "default location (POSIX file (item 1 of argv)))", "-e", "end run", attuale]
        r = subprocess.run(["/usr/bin/osascript", *script], capture_output=True, text=True)
        if r.returncode != 0:
            return self._json({"annullato": True})
        p = preferenze()
        p["cartellaDownload"] = r.stdout.strip().rstrip("/") or "/"
        scrivi_json(FILE_PREF, p)
        return self._json(p)

    def _p_tema(self, d):
        p = preferenze()
        p["tema"] = "light" if d.get("tema") == "light" else "dark"
        scrivi_json(FILE_PREF, p)
        return self._json({"ok": True})

    def _p_apri_cartella(self, d):
        subprocess.run(["/usr/bin/open", preferenze()["cartellaDownload"]])
        return self._json({"ok": True})

    def _p_mostra(self, d):
        p = d.get("percorso") or ""
        if os.path.exists(p):
            subprocess.run(["/usr/bin/open", "-R", p])
        return self._json({"ok": True})


def main():
    global PORTA, GETTONE, TMP
    try:
        GETTONE = json.loads(sys.stdin.readline())["gettone"]
    except (ValueError, KeyError, TypeError):
        sys.exit("Ngftp si avvia aprendo Ngftp.app.")
    if len(GETTONE) < 32:
        sys.exit("gettone non valido")
    os.makedirs(DATI, exist_ok=True)
    os.chmod(DATI, 0o700)
    for p in (FILE_CONN, FILE_CONN + ".bak", FILE_PREF, FILE_PREF + ".bak"):
        if os.path.exists(p):
            os.chmod(p, 0o600)
    shutil.rmtree(os.path.join(DATI, "tmp"), ignore_errors=True)   # versioni precedenti
    TMP = tempfile.mkdtemp(prefix="ngftp-")
    threading.Thread(target=CHIAVI.ascolta, daemon=True).start()
    try:
        # sposta nel Portachiavi protetto le password salvate dalle versioni precedenti
        CHIAVI.chiedi("migra", ids=[c["id"] for c in connessioni() if c.get("haPassword")])
    except RuntimeError as e:
        log.warning("migrazione password: %s", e)
    server = ThreadingHTTPServer((HOST, 0), Gestore)
    server.daemon_threads = True
    PORTA = server.server_address[1]
    invia({"op": "pronto", "porta": PORTA})
    server.serve_forever()


if __name__ == "__main__":
    main()
