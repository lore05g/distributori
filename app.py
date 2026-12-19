import streamlit as st

from gpl_core import geocode, prepara_dati, trova_migliore

st.set_page_config(page_title="GPL Route", page_icon="⛽", layout="centered")

try:
    from streamlit_geolocation import streamlit_geolocation
    HAS_GEO = True
except ImportError:
    HAS_GEO = False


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
st.title("⛽ GPL Route")
st.caption("Trova il distributore GPL più conveniente lungo il tuo percorso.")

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
litri = c1.number_input("Litri da fare", min_value=1, max_value=100, value=25)
consumo = c2.number_input("Consumo (l/100 km)", min_value=3.0, max_value=25.0,
                          value=9.0, step=0.5)
evita_pedaggi = st.checkbox("Evita i pedaggi", value=True)

with st.expander("Opzioni avanzate"):
    corridoio = st.slider("Distanza massima dal percorso (km)", 1, 15, 5)
    n_cand = st.slider("Distributori da valutare", 5, 25, 15)
    scarta_sx = st.checkbox("Scarta i distributori sul lato sinistro", value=True)

if st.button("Cerca distributore", type="primary", use_container_width=True):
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

        df = dati()
        if A is None:
            A = geocode(partenza, KEY)
        B = geocode(arrivo, KEY)

        barra = st.progress(0.0, text="Calcolo le deviazioni...")
        risultato = trova_migliore(
            df, A, B, KEY, litri=litri, consumo_l_100km=consumo,
            evita_pedaggi=evita_pedaggi, corridoio_km=corridoio,
            n_candidati=n_cand, scarta_sinistro=scarta_sx,
            progress=lambda p: barra.progress(p, text="Calcolo le deviazioni..."))
        barra.empty()
        st.session_state["risultato"] = risultato
        st.session_state["errore"] = None
    except Exception as e:
        st.session_state["risultato"] = None
        st.session_state["errore"] = str(e)

# ---------- risultati ----------
if st.session_state.get("errore"):
    st.error(f"Errore: {st.session_state['errore']}")

ris = st.session_state.get("risultato")
if ris is not None:
    best = ris["best"]
    st.success(f"**{best['Bandiera']}** - {best['Indirizzo']}, {best['Comune']}")
    m1, m2, m3 = st.columns(3)
    m1.metric("Prezzo GPL", f"{best['prezzo']:.3f} €/l")
    m2.metric("Km in più", f"{max(best['extra_km'], 0):.1f}")
    m3.metric("Percorso base", f"{ris['km_base']:.0f} km")

    st.link_button("Apri in Google Maps", ris["link_coord"],
                   use_container_width=True, type="primary")
    st.link_button("Apri con l'indirizzo (se il punto sembra spostato)",
                   ris["link_indirizzo"], use_container_width=True)

    st.caption(f"Distributori nel corridoio: {ris['n_corridoio']} - "
               f"scartati per il lato sinistro: {ris['n_scartati']}")
    top = ris["top"][["Bandiera", "Comune", "Indirizzo", "prezzo",
                      "extra_km", "lato", "costo"]].copy()
    top.columns = ["Marchio", "Comune", "Indirizzo", "€/l", "Km extra", "Lato", "Costo"]
    st.dataframe(top.round(3), hide_index=True, use_container_width=True)
elif st.session_state.get("risultato") is None and st.session_state.get("errore") is None \
        and "risultato" in st.session_state:
    st.warning("Nessun distributore GPL adatto trovato lungo il percorso.")
