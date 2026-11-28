<p align="center">
  <img src="icon.png" width="180" alt="Swing Count: una paperella in frack">
</p>

<h1 align="center">🎺 Swing Count 🦆</h1>

<p align="center">
  <em>«It don't mean a thing if it ain't got that swing»</em> (Duke Ellington)<br>
  …e se non sai dov'è l'<strong>1</strong>, ci pensa la paperella.
</p>

<p align="center">
  <img src="docs/paperella-cappello.png" width="90" alt="">
  <img src="docs/paperella-tromba.png" width="112" alt="">
  <img src="docs/paperella-papillon.png" width="90" alt="">
</p>

---

**Swing Count** ascolta la musica che suona sul Mac e ti conta il tempo per allenarti nel ballo
swing. Conta **1 · 2**, **6 tempi** (Lindy) oppure **8 tempi** (Swing out), con il nome del passo
(*rock step*, *triple step*…). In più suona una **base di batteria swing** a tempo, mixata sopra
Apple Music. La musica non si ferma mai: l'app la ascolta soltanto.

Va bene per tutto, dalle ballate più lente a **60 BPM** fino al *balboa* indiavolato a **340 BPM**.

| 🎷 | Cosa fa |
|---|---|
| 🥁 | Trova il tempo in 5–10 secondi e lo tiene fisso per tutto il brano |
| 1️⃣ | Riconosce l'"1" della battuta (il rullante nello swing cade sul 2 e sul 4) |
| 🎶 | Suona una base: ride *"ding, ding-a ding"*, spazzola e charleston |
| 🍎 | Segue Apple Music: cambio brano, pausa, titolo e artista |
| 📒 | Si ricorda i brani già sentiti e le tue correzioni |

---

## 🎩 Prima del ballo: installazione (una volta sola)

<img src="docs/paperella-cuffie.png" width="100" align="right" alt="">

1. Apri il Terminale nella cartella `swingcount` e lancia:
   ```bash
   ./installa.sh
   ```
   Lo script installa Python 3.12, Tk, ffmpeg, BlackHole e le librerie, tra cui BeatNet,
   l'intelligenza artificiale che riconosce i battiti. Ci vogliono alcuni minuti.
   Se mancano, ti chiede prima di installare i Command Line Tools (`xcode-select --install`) e
   [Homebrew](https://brew.sh).
2. **Porta l'audio a BlackHole senza toglierlo alle casse.**
   1. Apri *Configurazione MIDI Audio*.
   2. Premi **+** e scegli *Crea dispositivo a uscita multipla*.
   3. Spunta **Altoparlanti** e **BlackHole 2ch**.
   4. In *Impostazioni › Suono › Uscita* scegli questo dispositivo.

   Con l'uscita multipla i tasti del volume del Mac non funzionano: regola il volume dall'app
   musicale. Quando hai finito di allenarti, rimetti l'uscita sugli altoparlanti.

   > 🦆 *Niente BlackHole?* Puoi usare il microfono del Mac. Funziona lo stesso, ma è meno preciso:
   > la paperella sente meglio con le cuffie.

## 💃 In pista: come si usa

Avvia l'app con un doppio clic su **Swing Count.command**. La prima volta macOS potrebbe chiedere
il permesso per il microfono: concedilo al Terminale.

### Il giro base

- **Ingresso**: scegli *BlackHole 2ch*, oppure il microfono. Poi premi **▶ Ascolta**.
  Dopo circa 5 secondi l'app si aggancia al tempo. Quando il tempo resta coerente per qualche
  secondo compare **● fisso per il brano**. Da lì il BPM non cambia più fino al brano successivo:
  l'app segue solo la fase e le piccole accelerazioni dell'orchestra.
- **1 · 2 / 6 tempi / 8 tempi**: il tipo di conteggio. Con *8 tempi* l'app sa dov'è l'1 della
  battuta ma non quale delle due battute apre la frase: premi **Questo è l'1** (tasto `1`) sul
  battito giusto.
- **Base**: *Batteria swing* (ride, spazzola e charleston sul 2 e sul 4, cassa leggera e uguale
  su tutti i battiti), *Batteria + voce*, *Voce* (una voce che conta *"one, two…"* seguendo il
  conteggio scelto: fino a *eight* con 8 tempi), *Click* (metronomo), oppure *Nessuna*. Come nello
  swing vero, **l'accento è sui pari** (2, 4, 6, 8): la voce li dice più forte e il click li suona
  più acuti. Regola il volume con **Volume**. La voce è quella inglese di macOS e si prepara da
  sola in pochi secondi all'avvio.
- **Uscita base**: dove suona la base. Scegli le **casse** o le **cuffie**, non BlackHole né
  l'uscita multipla, altrimenti l'app sentirebbe anche la sua stessa base. L'app la propone già
  così. Se ascolti col microfono, usa le cuffie per lo stesso motivo.
- **Motore**: *BeatNet (IA)* riconosce anche l'"1" della battuta. *Semplice* è più leggero e
  capisce l'1 dal rullante.

### Quando la paperella inciampa 🦆💫

- **÷2 / ×2**: se l'app ha preso il tempo doppio o dimezzato. Di solito lo corregge da sola:
  raddoppia quando aggancia metà tempo (swing veloce) e divide quando aggancia le terzine
  (ballate). Se sbaglia, premi tu: il tempo mostrato si dimezza o raddoppia subito e resta così
  per tutto il brano. L'app **impara dalle tue correzioni**: se dimezzi uno swing veloce (sopra
  150 BPM), ricorda che oltre quel tempo preferisci contare a metà. Un ×2 su un brano più
  veloce alza di nuovo il limite.
- **Tap tempo** (barra spaziatrice): batti almeno 3 volte a tempo per impostarlo a mano. Il tempo
  resta bloccato finché non togli *Blocca tempo*.
- **Inverti 1↔2** (tasto `F`): se l'1 e il 2 sono scambiati.
- **Anticipo**: se il numero o la base arrivano dopo il battito che senti, sposta il cursore verso
  destra.
- **↻ Nuovo brano** (tasto `N`): riparte da zero subito. Di solito non serve, perché l'app
  riparte da sola dopo una pausa di silenzio o quando Apple Music cambia brano.

### Il dietro le quinte della sala da ballo

<img src="docs/paperella-note.png" width="100" align="right" alt="">

- **Segui Apple Music** (attivo di default): l'app legge da Musica il brano in corso, senza
  modificare niente. La prima volta macOS chiede il permesso «Terminale vuole controllare Musica»:
  concedilo. Se lo neghi, puoi riattivarlo in *Impostazioni › Privacy e sicurezza › Automazione*.
  Con il permesso l'app:
  - riparte da zero esattamente quando cambia brano, anche col crossfade o se salti un brano;
  - ferma conteggio e base quando metti in pausa;
  - mostra in alto titolo e artista.
- **Storico brani** (`storico.db`): ogni brano agganciato viene ricordato con il suo tempo. Quando
  lo riascolti, il tempo è fissato in circa 4 secondi invece di 10 («● fisso dallo storico»).
  Se correggi un brano con ÷2/×2 o con il tap, l'app lo ricorda come **tuo** e l'ascolto non lo
  ribalta più. Da **Storico brani…** vedi l'elenco e puoi far dimenticare un brano.
- **GetSongBPM** (facoltativo): per i brani mai ascoltati l'app chiede il BPM a
  [GetSongBPM.com](https://getsongbpm.com). Lo usa solo per scegliere tra tempo doppio e metà,
  perché sullo swing il dato del servizio a volte è sbagliato di ×2. Serve una chiave gratuita:
  registrati su getsongbpm.com/api e incollala in **Chiave GetSongBPM…**.
- **Apri file…**: analizza in anticipo un MP3, M4A o WAV e lo riproduce. Così il conteggio è
  preciso fin dal primo battito.
- **Registro**: in `registro.txt` l'app annota cosa fa durante l'ascolto: tempo fissato, nuovo
  brano, raddoppi, tue correzioni. Se su un brano "impazzisce", annota l'ora: dal registro si
  capisce cosa è successo.

## 🎼 Scaletta dei tempi

Per orientarsi in sala:

| Stile | BPM tipici | La paperella dice |
|---|---|---|
| Ballata, *slow drag* | 60–90 | 🐢 «Respira, e conta piano» |
| Lindy hop | 120–180 | 🦆 «Rock step, triple step!» |
| Collegiate shag | 180–210 | 🐇 «Saltella!» |
| Balboa | 180–340 | 🔥 «Piedi piccoli, tempo grande» |

## 🔒 Privacy

L'app crea nella sua cartella alcuni file personali, esclusi dal repository (`.gitignore`):

- `preferenze.json`, con la chiave GetSongBPM;
- `storico.db`, con i brani ascoltati;
- `registro.txt`;
- la cartella `campioni/`, con i brani di prova per i test.

L'unico dato che esce dal Mac sono titolo e artista dei brani nuovi, inviati a GetSongBPM solo se
hai inserito una chiave.

## 🎤 Crediti

Dati BPM forniti da [GetSongBPM](https://getsongbpm.com).
Riconoscimento dei battiti: [BeatNet](https://github.com/mjhydri/BeatNet) e
[madmom](https://github.com/CPJKU/madmom).

---

<p align="center">
  <img src="docs/paperella.png" width="70" alt="">
  <img src="docs/paperella.png" width="55" alt="">
  <img src="docs/paperella.png" width="42" alt=""><br>
  <em>Fatto con 🦆 e tanto swing. Ora, tutti in pista!</em>
</p>
