import streamlit as st

from gpl_core import (carburanti_disponibili, filtra_carburante, geocode,
                      prepara_dati, trova_migliore, unita_carburante)

st.set_page_config(page_title="Fuel Route", page_icon="⛽", layout="centered")

try:
    from streamlit_geolocation import streamlit_geolocation
    HAS_GEO = True
except ImportError:
    HAS_GEO = False

# consumi indicativi (per 100 km) usati come valore iniziale, modificabili
CONSUMO_DEFAULT = {"GPL": 9.0, "BENZINA": 7.0, "GASOLIO": 5.5, "METANO": 4.5}


# ---------- password (opzionale: se APP_PASSWORD e' nei segreti) ----------
password = st.secrets.get("APP_PASSWORD")
if password and not st.session_state.get("ok"):
    inserita = st.text_input("Password", type="password")
    if inserita:
        if inserita == password:
            st.session_state["ok"] = True
            st.rerun()
        else:
            st.error("Password errata")
    st.stop()

KEY = st.secrets["ORS_KEY"]


@st.cache_data(ttl=6 * 3600, show_spinner="Scarico i prezzi aggiornati dal MIMIT...")
def dati():
    return prepara_dati()


# ---------- interfaccia ----------
st.title("⛽ Fuel Route")
st.caption("Trova il distributore più conveniente lungo il tuo percorso.")

try:
    tutti = dati()
except Exception as e:
    st.error(f"Non riesco a scaricare i prezzi dal MIMIT: {e}")
    st.stop()

elenco = carburanti_disponibili(tutti)
carburante = st.selectbox("Carburante", elenco, index=0)
unita = unita_carburante(carburante)

A = None
usa_pos = False
if HAS_GEO:
    usa_pos = st.checkbox("Usa la mia posizione come partenza")

if usa_pos:
    pos = streamlit_geolocation()
    if pos and pos.get("latitude") and pos.get("longitude"):
        A = [pos["longitude"], pos["latitude"]]
        st.success("Posizione acquisita")
    else:
        st.info("Tocca l'icona qui sopra e consenti l'accesso alla posizione.")
    partenza = None
else:
    partenza = st.text_input("Partenza", placeholder="es. Verona")

arrivo = st.text_input("Arrivo", placeholder="es. Milano")

c1, c2 = st.columns(2)
quantita = c1.number_input(f"Da fare ({unita})", min_value=1, max_value=100, value=25,
                           key=f"q_{carburante}")
consumo = c2.number_input(f"Consumo ({unita}/100 km)", min_value=1.0, max_value=30.0,
                          value=CONSUMO_DEFAULT.get(carburante.upper(), 7.0), step=0.5,
                          key=f"c_{carburante}")
evita_pedaggi = st.checkbox("Evita i pedaggi", value=True)

with st.expander("Opzioni avanzate"):
    corridoio = st.slider("Distanza massima dal percorso (km)", 1, 15, 5)
    n_cand = st.slider("Distributori da valutare", 5, 25, 15)
    scarta_sx = st.checkbox("Scarta i distributori sul lato sinistro", value=True)
    filtra_eta = st.checkbox("Ignora i prezzi comunicati da troppo tempo", value=False)
    max_eta = st.slider("Giorni massimi dalla comunicazione del prezzo", 1, 60, 14,
                        disabled=not filtra_eta)
    st.caption("I gestori di norma comunicano il prezzo quando lo cambiano: "
               "una data lontana non significa per forza che sia sbagliato.")

if st.button("Cerca distributore", type="primary", width="stretch"):
    try:
        if usa_pos and A is None:
            st.warning("Posizione non ancora disponibile.")
            st.stop()
        if not usa_pos and not partenza:
            st.warning("Inserisci la partenza.")
            st.stop()
        if not arrivo:
            st.warning("Inserisci l'arrivo.")
            st.stop()

        df = filtra_carburante(tutti, carburante, max_eta if filtra_eta else None)
        if df.empty:
            raise ValueError("Nessun distributore con questi criteri "
                             "(prova ad allargare il filtro sui giorni).")
        if A is None:
            A = geocode(partenza, KEY)
        B = geocode(arrivo, KEY)

        barra = st.progress(0.0, text="Calcolo le deviazioni...")
        risultato = trova_migliore(
            df, A, B, KEY, quantita=quantita, consumo_100km=consumo,
            evita_pedaggi=evita_pedaggi, corridoio_km=corridoio,
            n_candidati=n_cand, scarta_sinistro=scarta_sx,
            progress=lambda p: barra.progress(p, text="Calcolo le deviazioni..."))
        barra.empty()
        st.session_state["risultato"] = risultato
        st.session_state["unita"] = unita
        st.session_state["carburante"] = carburante
        st.session_state["errore"] = None
    except Exception as e:
        st.session_state["risultato"] = None
        st.session_state["errore"] = str(e)

# ---------- risultati ----------
if st.session_state.get("errore"):
    st.error(f"Errore: {st.session_state['errore']}")

ris = st.session_state.get("risultato")
if ris is not None:
    u = st.session_state.get("unita", "l")
    best = ris["best"]
    st.success(f"**{best['Bandiera']}** - {best['Indirizzo']}, {best['Comune']}")
    m1, m2, m3 = st.columns(3)
    m1.metric(f"Prezzo {st.session_state.get('carburante', '')}",
              f"{best['prezzo']:.3f} €/{u}")
    m2.metric("Km in più", f"{max(best['extra_km'], 0):.1f}")
    m3.metric("Percorso base", f"{ris['km_base']:.0f} km")

    eta = best["eta_giorni"]
    if best["comunicato"] == "n.d." or eta != eta:       # eta != eta -> NaN
        st.caption("📅 Data di comunicazione del prezzo non disponibile")
    else:
        st.caption(f"📅 Prezzo comunicato il {best['comunicato']} "
                   f"({int(eta)} giorni fa)")
        if eta >= 7:
            st.info("Il prezzo del distributore scelto non è recentissimo: "
                    "conviene verificarlo prima di fare la deviazione.")

    st.link_button("Apri in Google Maps", ris["link_coord"],
                   width="stretch", type="primary")
    st.link_button("Apri con l'indirizzo (se il punto sembra spostato)",
                   ris["link_indirizzo"], width="stretch")

    st.caption(f"Distributori nel corridoio: {ris['n_corridoio']} - "
               f"scartati per il lato sinistro: {ris['n_scartati']}")
    top = ris["top"][["Bandiera", "Comune", "Indirizzo", "prezzo", "comunicato",
                      "extra_km", "lato", "costo"]].copy()
    top.columns = ["Marchio", "Comune", "Indirizzo", f"€/{u}", "Prezzo del",
                   "Km extra", "Lato", "Costo"]
    st.dataframe(top.round(3), hide_index=True, width="stretch")
elif "risultato" in st.session_state and st.session_state.get("errore") is None:
    st.warning("Nessun distributore adatto trovato lungo il percorso.")
