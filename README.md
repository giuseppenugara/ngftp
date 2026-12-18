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
- **Caricamento** di file e cartelle intere, con pulsante o trascinandoli nella lista, con conferma prima di sovrascrivere
- **Scaricamento** singolo, con doppio clic o di più file insieme; non sovrascrive mai i file sul Mac
- **Elimina e rinomina** file e cartelle sul server, con conferma; le cartelle si eliminano solo se vuote e la rinomina non sovrascrive mai
- **Coda dei trasferimenti** con avanzamento e annullamento
- **App nativa** con icona nel Dock, menu e scorciatoie (`⌘R` aggiorna, `⌫` / `⌘↑` cartella superiore)
- Conferma prima di chiudere se c'è un trasferimento in corso

## Sicurezza

- **Password nel Portachiavi di macOS**, create da Ngftp.app: un altro programma che prova a leggerle
  fa comparire una richiesta di consenso. Mai in file, argomenti o variabili d'ambiente
- **API locale protetta**: solo `127.0.0.1`, porta scelta a ogni avvio, gettone casuale di 256 bit
  diverso a ogni avvio, controllo di `Host` e `Origin`, Content Security Policy
- **La password vale per un solo server**: se cambi indirizzo, porta o utente, o riduci la protezione,
  quella salvata viene eliminata
- **FTPS consigliato e predefinito** (TLS 1.2+, certificato verificato). Con FTP semplice l'app avvisa
  prima di collegarsi: la password viaggia in chiaro
- **File scaricati in quarantena**, come quelli del browser; nomi di file ostili rifiutati
- L'app non si apre se i suoi file non corrispondono alla firma; hardened runtime attivo

Limiti: la firma è locale (non c'è un account Apple Developer). Nessuna app può proteggere del tutto
le password da un malware già attivo con il tuo utente.

**Se hai usato la versione 1.0**: aggiorna e apri l'app (le password vengono spostate da sole).
Per prudenza cambia le password FTP salvate con quella versione.

## Architettura

```
Ngftp.app
├── finestra nativa (Swift + WKWebView)   mac/main.swift
│     avvia e chiude il motore, gestisce Portachiavi, Dock, menu e scelta dei file
├── motore FTP (Python, ftplib)            server.py
│     server HTTP locale su 127.0.0.1, coda dei trasferimenti, senza accesso diretto al Portachiavi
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
- Caricando una cartella, i file nascosti al suo interno (come `.htaccess`) e i collegamenti vengono saltati: si possono caricare da soli
- Si scaricano solo file, non cartelle intere

## Tecnologie

Swift · WebKit · Python (`ftplib`, `ssl`, `http.server`) · HTML/CSS/JavaScript · Portachiavi di macOS

## Autore

**Giuseppe Nugara** · [nglab.it](https://www.nglab.it) · [Profilo GitHub](https://github.com/giuseppenugara)
