"""Logica del tool: dati MIMIT, routing OpenRouteService, scelta del distributore GPL."""
import io
import time
from urllib.parse import quote

import numpy as np
import pandas as pd
import requests

API = "https://api.heigit.org"
MIMIT = "https://www.mimit.gov.it/images/exportCSV/"


# ---------------------------------------------------------------------
# DATI MIMIT
# ---------------------------------------------------------------------
def carica(nome):
    r = requests.get(MIMIT + nome, timeout=60)
    r.raise_for_status()
    # separatore "|"; si salta la prima riga "Estrazione del ..."
    return pd.read_csv(io.StringIO(r.text), sep="|", skiprows=1,
                       quoting=3, dtype=str, on_bad_lines="skip")


def prepara_dati():
    anagrafica = carica("anagrafica_impianti_attivi.csv")
    prezzi = carica("prezzo_alle_8.csv")

    prezzi["prezzo"] = pd.to_numeric(prezzi["prezzo"], errors="coerce")
    prezzi = prezzi.dropna(subset=["prezzo"])

    gpl = prezzi[prezzi["descCarburante"].str.upper() == "GPL"]
    # se un impianto ha piu' prezzi GPL (self/servito) tieni il piu' basso
    gpl = gpl.sort_values("prezzo").groupby("idImpianto", as_index=False).first()

    df = gpl.merge(anagrafica, on="idImpianto")
    df["lat"] = pd.to_numeric(df["Latitudine"], errors="coerce")
    df["lon"] = pd.to_numeric(df["Longitudine"], errors="coerce")
    df = df.dropna(subset=["lat", "lon"])
    # scarta coordinate fuori dall'Italia (inserite a mano dai gestori)
    df = df[df["lat"].between(35, 48) & df["lon"].between(6, 19)]
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------
# ROUTING
# ---------------------------------------------------------------------
def _headers(key):
    return {"Authorization": key, "Content-Type": "application/json"}


def geocode(testo, key):
    r = requests.get(f"{API}/pelias/v1/search",
                     params={"api_key": key, "text": testo,
                             "boundary.country": "IT", "size": 1},
                     timeout=30)
    r.raise_for_status()
    feats = r.json().get("features", [])
    if not feats:
        raise ValueError(f"Indirizzo non trovato: {testo}")
    lon, lat = feats[0]["geometry"]["coordinates"]
    return [lon, lat]


def _richiesta_percorso(punti, key, evita_pedaggi):
    corpo = {"coordinates": punti}
    if evita_pedaggi:
        corpo["options"] = {"avoid_features": ["tollways"]}
    for _ in range(3):
        r = requests.post(f"{API}/openrouteservice/v2/directions/driving-car/geojson",
                          headers=_headers(key), json=corpo, timeout=60)
        if r.status_code == 429:      # troppe richieste: aspetta e riprova
            time.sleep(20)
            continue
        break
    return r


def percorso(punti, key, evita_pedaggi=False):
    r = _richiesta_percorso(punti, key, evita_pedaggi)
    r.raise_for_status()
    f = r.json()["features"][0]
    return f["geometry"]["coordinates"], f["properties"]["summary"]


def distanza_km(punti, key, evita_pedaggi=False):
    """Distanza (km) del percorso che tocca tutti i punti, o None se non esiste."""
    r = _richiesta_percorso(punti, key, evita_pedaggi)
    if r.status_code != 200:
        return None
    return r.json()["features"][0]["properties"]["summary"]["distance"] / 1000


def haversine_km(lat1, lon1, lat2, lon2):
    p = np.pi / 180
    a = (np.sin((lat2 - lat1) * p / 2) ** 2 +
         np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * np.arcsin(np.sqrt(a))


def nel_corridoio(d, tracciato, km):
    pts = np.array(tracciato)[::3]
    mask = [haversine_km(s.lat, s.lon, pts[:, 1], pts[:, 0]).min() <= km
            for s in d.itertuples()]
    return d[mask]


def lato_e_distanza(lat, lon, pts):
    """Ritorna ('destra'|'sinistra', distanza in km) rispetto al verso di marcia."""
    d = haversine_km(lat, lon, pts[:, 1], pts[:, 0])
    i = int(d.argmin())
    if i == len(pts) - 1:
        i -= 1
    k = np.cos(np.radians(lat))
    sx, sy = (pts[i + 1, 0] - pts[i, 0]) * k, pts[i + 1, 1] - pts[i, 1]
    px, py = (lon - pts[i, 0]) * k, lat - pts[i, 1]
    cross = sx * py - sy * px
    return ("sinistra" if cross > 0 else "destra"), d[i]


# ---------------------------------------------------------------------
# SCELTA DEL DISTRIBUTORE
# ---------------------------------------------------------------------
def trova_migliore(df, A, B, key, litri=25, consumo_l_100km=9.0,
                   evita_pedaggi=False, corridoio_km=5, n_candidati=15,
                   scarta_sinistro=True, soglia_lato_km=0.3, progress=None):
    """A e B sono [lon, lat]. Ritorna un dizionario, oppure None se non c'e' nulla."""
    consumo = consumo_l_100km / 100
    tracciato, riepilogo = percorso([A, B], key, evita_pedaggi)
    base_km = riepilogo["distance"] / 1000

    cand = nel_corridoio(df, tracciato, corridoio_km).copy()
    n_corridoio = len(cand)
    if cand.empty:
        return None

    pts = np.array(tracciato)
    res = [lato_e_distanza(r.lat, r.lon, pts) for r in cand.itertuples()]
    cand["lato"] = [x[0] for x in res]
    cand["dist_strada_km"] = [x[1] for x in res]
    n_scartati = 0
    if scarta_sinistro:
        scartati = (cand["lato"] == "sinistra") & (cand["dist_strada_km"] < soglia_lato_km)
        n_scartati = int(scartati.sum())
        cand = cand[~scartati]
        if cand.empty:
            return None

    cand = cand.nsmallest(n_candidati, "prezzo").reset_index(drop=True)

    # deviazione reale di ogni candidato (Directions: supporta "evita pedaggi")
    extra = []
    for i, c in enumerate(cand.itertuples()):
        d = distanza_km([A, [c.lon, c.lat], B], key, evita_pedaggi)
        extra.append(np.nan if d is None else d - base_km)
        if progress:
            progress((i + 1) / len(cand))
        time.sleep(0.5)
    cand["extra_km"] = extra
    cand = cand.dropna(subset=["extra_km"])
    if cand.empty:
        return None

    cand["costo"] = (litri * cand["prezzo"] +
                     cand["extra_km"].clip(lower=0) * consumo * cand["prezzo"])
    cand = cand.sort_values("costo").reset_index(drop=True)
    best = cand.iloc[0]

    base_url = ("https://www.google.com/maps/dir/?api=1"
                f"&origin={A[1]},{A[0]}&destination={B[1]},{B[0]}&travelmode=driving")
    if evita_pedaggi:
        base_url += "&avoid=tolls"
    indirizzo = f"{best['Indirizzo']} {best['Comune']} {best['Provincia']}"
    return {
        "km_base": base_km,
        "n_corridoio": n_corridoio,
        "n_scartati": n_scartati,
        "best": best,
        "top": cand.head(5),
        "link_coord": base_url + f"&waypoints={best['lat']},{best['lon']}",
        "link_indirizzo": base_url + f"&waypoints={quote(indirizzo)}",
    }
