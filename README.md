<p align="center">
  <img src="risorse/icona.svg.png" alt="Icona di Ngftp" width="120">
</p>

<h1 align="center">Ngftp</h1>

<p align="center">
  Client FTP e FTPS per macOS, semplice e leggero.<br>
  Un'alternativa essenziale a FileZilla per caricare e scaricare file dal proprio hosting.
</p>

---

## Perché

Per aggiornare un sito su un hosting condiviso servono poche operazioni: collegarsi, entrare
in una cartella, caricare o scaricare qualche file. Ngftp fa queste cose con un'interfaccia
pulita, senza i pannelli e le opzioni di un client completo.

## Funzionalità

- **Connessioni salvate** FTP e FTPS (con riuso della sessione TLS sul canale dati)
- **Caricamento** con pulsante o trascinando i file nella lista, con conferma prima di sovrascrivere
- **Scaricamento** singolo, con doppio clic o di più file insieme; non sovrascrive mai i file sul Mac
- **Coda dei trasferimenti** con avanzamento e annullamento
- **App nativa** con icona nel Dock, menu e scorciatoie (`⌘R` aggiorna, `⌫` / `⌘↑` cartella superiore)
- Conferma prima di chiudere se c'è un trasferimento in corso

## Sicurezza

- **Password nel Portachiavi di macOS**, mai salvate in file
- Il motore ascolta solo su `127.0.0.1`
- Le chiamate all'API locale richiedono un'intestazione personalizzata e un `Host` valido:
  così le pagine web aperte nel browser non possono usare l'app (protezione da CSRF e DNS rebinding)
- **FTPS** con verifica del certificato attiva per impostazione predefinita
- Solo libreria standard di Python: nessuna dipendenza esterna da aggiornare

## Architettura

```
Ngftp.app
├── finestra nativa (Swift + WKWebView)   mac/main.swift
│     avvia e chiude il motore, gestisce Dock, menu e scelta dei file
├── motore FTP (Python, ftplib)            server.py
│     server HTTP locale su 127.0.0.1, coda dei trasferimenti, Portachiavi via `security`
└── interfaccia (HTML, CSS, JavaScript)    static/index.html
```

## Installazione

Requisiti: macOS 12 o successivo, Python 3, Strumenti da riga di comando di Xcode.

```
git clone git@github.com:giuseppenugara/ngftp.git
cd ngftp
./crea-app.sh
```

Lo script compila la finestra nativa, crea l'icona e assembla `Ngftp.app`.
Trascinala in Applicazioni e aprila con un doppio clic.

> L'app è firmata solo localmente: al primo avvio macOS potrebbe chiedere conferma
> (tasto destro sull'app → Apri).

La guida d'uso completa è in [LEGGIMI.md](LEGGIMI.md).

## Limiti

- Niente SFTP (richiederebbe una libreria esterna)
- Si caricano file singoli, non cartelle intere

## Tecnologie

Swift · WebKit · Python (`ftplib`, `ssl`, `http.server`) · HTML/CSS/JavaScript · Portachiavi di macOS

## Autore

**Giuseppe Nugara** · [nglab.it](https://www.nglab.it) · [Profilo GitHub](https://github.com/giuseppenugara)
