# Ngftp

Carica e scarica file dai tuoi server FTP e FTPS. Stile NgLab, colori Passatore Notte.

## Avvio
Doppio clic su **Ngftp.app**. È una normale app del Mac: ha la sua icona nel Dock, si chiude con ⌘Q
o chiudendo la finestra. Se c'è un trasferimento in corso, prima di chiudere chiede conferma.
Puoi trascinare Ngftp.app in Applicazioni e tenerla nel Dock (tasto destro sull'icona → Opzioni → Mantieni nel Dock).

## Uso
- **+ Nuova connessione**: inserisci indirizzo, porta, utente e password. Usa FTPS; scegli FTP solo se il server non lo accetta (l'app ti avvisa).
- Clicca una connessione per collegarti. La matita ✎ serve per modificarla o eliminarla.
- **Caricare**: usa "Carica…" oppure trascina file e cartelle nella lista. Vanno nella cartella che stai guardando.
  Le cartelle si caricano intere, con tutte le sottocartelle. "Annulla tutti" ferma la coda.
  Se un file esiste già sul server, l'app chiede prima di sostituirlo.
- **Scaricare**: usa "Scarica" sulla riga, oppure doppio clic sul file, oppure spunta più file e premi "Scarica N file".
  I file vanno nella cartella indicata a destra (all'inizio Download). Con "Cambia…" scegli un'altra cartella.
  Se un file con lo stesso nome c'è già sul Mac, l'app non lo sovrascrive: salva "nome (1)".
- **Rinominare**: matita ✎ sulla riga. Se il nome è già usato in quella cartella, l'app non sovrascrive.
- **Eliminare**: cestino sulla riga, oppure spunta più file e premi "Elimina N file". Chiede sempre conferma
  e non si può annullare: sul server non c'è un cestino. Le cartelle si eliminano solo se sono vuote.
- Tasti: ⌫ oppure ⌘↑ per la cartella superiore, ⌘R per aggiornare.

## Dove finiscono i dati
- Connessioni: `~/Library/Application Support/Ngftp/connessioni.json`
- Password: nel **Portachiavi** di macOS, servizio "it.nglab.ngftp". Non stanno mai in un file.
  Dopo aver ricostruito l'app il Mac può chiedere il permesso di leggerle: scegli **Consenti sempre**.
- Registro degli errori: `~/Library/Logs/Ngftp.log`

## Modificare l'app
- `server.py`: il motore FTP (Python, solo librerie già incluse)
- `static/index.html`: l'interfaccia
- `mac/main.swift`: la finestra nativa (icona nel Dock, menu, scelta dei file)
- `risorse/icona.svg`: l'icona

Dopo una modifica lancia `./crea-app.sh` per ricostruire Ngftp.app.

## Limiti
- Niente SFTP (quello via SSH). Servirebbe una libreria esterna.
- Caricando una cartella, i file nascosti al suo interno (come `.htaccess`) e i collegamenti vengono saltati.
  Se servono, trascina i singoli file.
- Si scaricano solo file, non cartelle intere.

## Problemi comuni
- **"Il certificato del server non è valido"** (FTPS): capita con alcuni hosting.
  Prova prima l'indirizzo scritto nel certificato (chiedilo all'hosting). "Non controllare il certificato"
  è l'ultima scelta: un finto server potrebbe ricevere la password, che infatti va riscritta.
- **La finestra non si apre**: guarda `~/Library/Logs/Ngftp.log`.
