"""
Brani per Swing Count:
  • Storico   — database locale (storico.db) dei brani ascoltati e del loro tempo;
  • MusicWatcher — legge da Apple Music il brano in corso (solo lettura, via AppleScript);
  • cerca_bpm — chiede il tempo a GetSongBPM.com (serve una chiave gratuita).
"""
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "storico.db")


# ---------------------------------------------------------------- nomi
_JUNK = re.compile(r"\s*[\(\[][^\)\]]*(remaster|version|versione|mono|stereo|live|take|edit|mix|feat|ft\.)"
                   r"[^\)\]]*[\)\]]|\s+-\s+.*(remaster|version|mono|stereo|live|take|edit|mix).*$", re.I)


def clean_title(s):
    """Toglie "(Remastered 2009)", "- Mono Version" e simili, che i database scrivono in modi diversi."""
    return _JUNK.sub("", s or "").strip()


def norm(s):
    s = unicodedata.normalize("NFKD", clean_title(s)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(feat|ft|featuring|and|the|his|her|orchestra|&)\b", " ", s)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def same_artist(a, b):
    a, b = set(norm(a).split()), set(norm(b).split())
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.5


# ---------------------------------------------------------------- storico
class Storico:
    """Un brano = artista + titolo (+ durata entro 3 s, per distinguere versioni diverse)."""

    def __init__(self, path=None):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path or DB, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS brani(
            id INTEGER PRIMARY KEY,
            artista TEXT, titolo TEXT, album TEXT, durata REAL,
            n_artista TEXT, n_titolo TEXT,
            bpm REAL,               -- tempo con cui contarlo (comprese le tue correzioni ÷2/×2)
            fonte TEXT,             -- 'analisi' oppure 'tuo' (÷2, ×2, tap)
            bpm_servizio REAL,      -- GetSongBPM (NULL = non trovato)
            servizio_ok INTEGER DEFAULT 0,
            ascolti INTEGER DEFAULT 0,
            primo TEXT, ultimo TEXT)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_nome ON brani(n_artista, n_titolo)")
        self.db.commit()

    def find(self, info):
        with self.lock:
            rows = self.db.execute("SELECT * FROM brani WHERE n_artista=? AND n_titolo=?",
                                   (norm(info["artista"]), norm(info["titolo"]))).fetchall()
        rows = [r for r in rows if not info.get("durata") or not r["durata"]
                or abs(r["durata"] - info["durata"]) < 3]
        return dict(rows[0]) if rows else None

    def played(self, info):
        """Segna un ascolto e ritorna la riga (creandola se è la prima volta)."""
        now = time.strftime("%Y-%m-%d %H:%M")
        row = self.find(info)
        with self.lock:
            if row:
                self.db.execute("UPDATE brani SET ascolti=ascolti+1, ultimo=? WHERE id=?", (now, row["id"]))
                row["ascolti"] += 1
            else:
                cur = self.db.execute(
                    "INSERT INTO brani(artista,titolo,album,durata,n_artista,n_titolo,ascolti,primo,ultimo)"
                    " VALUES(?,?,?,?,?,?,1,?,?)",
                    (info["artista"], info["titolo"], info.get("album"), info.get("durata"),
                     norm(info["artista"]), norm(info["titolo"]), now, now))
                row = {k: info.get(k) for k in ("artista", "titolo", "album", "durata")}
                row.update(id=cur.lastrowid, bpm=None, fonte=None, bpm_servizio=None, servizio_ok=0, ascolti=1)
            self.db.commit()
        return row

    def set_bpm(self, rid, bpm, fonte):
        """Le tue correzioni vincono: l'analisi può solo affinarle (entro il 3%), non ribaltarle."""
        with self.lock:
            r = self.db.execute("SELECT bpm, fonte FROM brani WHERE id=?", (rid,)).fetchone()
            if r is None:
                return
            if fonte == "analisi" and r["fonte"] == "tuo":
                if abs(bpm / r["bpm"] - 1) > 0.03:
                    return
                fonte = "tuo"
            self.db.execute("UPDATE brani SET bpm=?, fonte=? WHERE id=?", (round(bpm, 2), fonte, rid))
            self.db.commit()

    def set_service(self, rid, bpm):
        with self.lock:
            self.db.execute("UPDATE brani SET bpm_servizio=?, servizio_ok=1 WHERE id=?", (bpm, rid))
            self.db.commit()

    def all(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM brani ORDER BY ultimo DESC")]

    def delete(self, rid):
        with self.lock:
            self.db.execute("DELETE FROM brani WHERE id=?", (rid,))
            self.db.commit()


# ---------------------------------------------------------------- Apple Music
_SCRIPT = '''
set sep to character id 31
if application id "com.apple.Music" is running then
	tell application id "com.apple.Music"
		set ps to player state as string
		if ps is "stopped" then return "stopped"
		try
			set t to current track
			return ps & sep & (name of t) & sep & (artist of t) & sep & (album of t) & sep & ¬
				(round ((duration of t) * 1000)) & sep & (round ((player position) * 1000)) & sep & (bpm of t)
		on error
			return ps
		end try
	end tell
else
	return "off"
end if
'''


def parse_music(out):
    """Testo di osascript → dict con stato, titolo, artista, album, durata, pos, bpm."""
    p = out.strip().split("\x1f")
    st = p[0].strip()
    if len(p) < 7:
        return {"stato": st}
    def num(x, k=1.0):
        try:
            return float(x.strip().replace(",", ".")) / k
        except ValueError:
            return 0.0
    return {"stato": st, "titolo": p[1], "artista": p[2], "album": p[3],
            "durata": num(p[4], 1000), "pos": num(p[5], 1000), "bpm": num(p[6])}


class MusicWatcher:
    """Chiede ad Apple Music cosa suona, due volte al secondo, e passa il risultato a `on_state`.
    La prima volta macOS chiede il permesso (Automazione → Musica)."""

    def __init__(self, on_state, every=0.5):
        self.on_state, self.every = on_state, every
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.running:
            wait = self.every
            try:
                r = subprocess.run(["osascript", "-e", _SCRIPT], capture_output=True, text=True, timeout=5)
                if r.returncode == 0:
                    self.on_state(parse_music(r.stdout))
                elif "-1743" in r.stderr or "not authori" in r.stderr.lower() or "non autorizz" in r.stderr.lower():
                    self.on_state({"stato": "negato"})
                    wait = 10
                else:
                    self.on_state({"stato": "errore", "msg": r.stderr.strip()[:120]})
                    wait = 3
            except Exception as e:                  # osascript bloccato o assente
                self.on_state({"stato": "errore", "msg": str(e)[:120]})
                wait = 5
            time.sleep(wait)

    def stop(self):
        self.running = False


# ---------------------------------------------------------------- GetSongBPM
API = "https://api.getsong.co/search/"


class ServiceError(Exception):
    pass


def _get(params):
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "SwingCount/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error", "")
        except Exception:
            msg = ""
        raise ServiceError(f"GetSongBPM {e.code}: {msg or e.reason}")
    except Exception as e:
        raise ServiceError(f"GetSongBPM non raggiungibile: {e}")


def pick(results, artist, title):
    """Il risultato che corrisponde davvero a titolo e artista (o None)."""
    if not isinstance(results, list):
        return None
    nt = norm(title)
    for it in results:
        if not isinstance(it, dict):
            continue
        t = it.get("title") or it.get("song_title") or ""
        a = it.get("artist") or {}
        a = a.get("name", "") if isinstance(a, dict) else str(a)
        try:
            bpm = float(it.get("tempo") or 0)
        except (TypeError, ValueError):
            bpm = 0
        n = norm(t)
        if bpm > 0 and n and (n == nt or n in nt or nt in n) and same_artist(a, artist):
            return bpm
    return None


def cerca_bpm(key, artist, title):
    """BPM secondo GetSongBPM, oppure None se il brano non c'è. ServiceError se chiave/rete non vanno.
    Invia al servizio solo titolo e artista del brano."""
    t = clean_title(title)
    data = _get({"api_key": key, "type": "both", "lookup": f"song:{t} artist:{artist}"})
    bpm = pick(data.get("search"), artist, title)
    if bpm is None:          # ricerca per solo titolo, filtrando l'artista qui
        data = _get({"api_key": key, "type": "song", "lookup": t, "limit": 50})
        bpm = pick(data.get("search"), artist, title)
    return bpm
