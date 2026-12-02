import json
import math
import os

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

# ==========================================================
# SIMULATEUR DE CAPACITÉ ENTREPÔT - ZIGGY
# Combien de personnes mettre à quel poste, heure par heure,
# pour sortir le volume de commandes du jour ?
# ==========================================================

st.set_page_config(page_title="Simulateur Capacité - Ziggy", layout="wide")

# --- COULEURS ZIGGY ---
VERT_ZIGGY = "#1a4d2e"
VIOLET_OBJ = "#8b008b"
ROUGE = "#8b0000"
VERT_OK = "#2e7d32"
C_PICK = "#e67e22"   # picking : orange
C_MULTI = "#5dade2"  # packing multi : bleu ciel
C_BULK = "#1f4e9c"   # packing bulk : bleu foncé
C_PAL = "#9b59b6"    # palettisation : violet

# --- POSTES DE LA GRILLE ---
POSTES = ["picking", "multi", "bulk", "pal", "ge", "ce", "resp"]
POSTES_LABELS = {
    "picking": "🛒 Picking",
    "multi": "📦 Packing multi",
    "bulk": "🛍️ Bulk (mono)",
    "pal": "🧱 Palettisation + TA",
    "ge": "GE",
    "ce": "CE",
    "resp": "Responsable",
}
LABEL_TO_POSTE = {v: k for k, v in POSTES_LABELS.items()}
TOUTES_HEURES = list(range(6, 17))  # créneaux possibles : 6h-7h ... 16h-17h


def lbl_heure(h):
    return f"{h}h-{h + 1}h"


# --- VALEURS PAR DÉFAUT (reprises du fichier Excel) ---
def grille_defaut():
    g = {p: {str(h): 0.0 for h in TOUTES_HEURES} for p in POSTES}
    journee = range(7, 16)
    for h in journee:
        if h == 12:  # heure de pause
            continue
        g["picking"][str(h)] = 4.0 if h == 7 else 2.0
        g["pal"][str(h)] = 1.0
        for p in ("ge", "ce", "resp"):
            g[p][str(h)] = 1.0
    for h, v in zip(journee, [3, 5, 5, 5, 5.5, 0, 6, 6, 6]):
        g["multi"][str(h)] = float(v)
    for h, v in zip(journee, [1, 1, 1, 1, 0.5, 0, 0, 0, 0]):
        g["bulk"][str(h)] = float(v)
    return g


DEFAULTS = {
    "cad_picking": 85.0,
    "cad_multi": 36.0,
    "cad_bulk_decart": 114.0,
    "cad_bulk_carton": 60.0,   # à confirmer sur le terrain
    "cad_pal": 293.0,
    "nb_cmd": 2000,
    "pct_bulk": 25.0,
    "bulk_type": "Sac décartonné",
    "add_before": False,
    "add_after": False,
    "pause_h": "12h-13h",
}

# ==========================================================
# SAUVEGARDE PERSISTANTE
# - Si GITHUB_TOKEN + GIST_ID sont renseignés dans les "Secrets" Streamlit :
#   la config est stockée dans un Gist GitHub privé -> conservée pour toujours.
# - Sinon : fichier local config_capa_ziggy.json (sur Streamlit Cloud, ce fichier
#   peut être effacé quand l'application redémarre).
# ==========================================================
CONFIG_FILE = "config_capa_ziggy.json"
GIST_FILE = "config_capa_ziggy.json"


def _secret(name):
    try:
        return st.secrets.get(name)
    except Exception:
        return None


GH_TOKEN = _secret("GITHUB_TOKEN")
GIST_ID = _secret("GIST_ID")
USE_GIST = bool(GH_TOKEN and GIST_ID)
GH_HEADERS = {
    "Authorization": f"Bearer {GH_TOKEN}",
    "Accept": "application/vnd.github+json",
}


def load_config():
    if USE_GIST:
        try:
            r = requests.get(f"https://api.github.com/gists/{GIST_ID}", headers=GH_HEADERS, timeout=10)
            r.raise_for_status()
            files = r.json().get("files", {})
            if GIST_FILE in files and files[GIST_FILE].get("content"):
                return json.loads(files[GIST_FILE]["content"]), "gist"
        except Exception as e:
            st.session_state["_save_error"] = f"Lecture du Gist impossible : {e}"
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f), "local"
        except Exception:
            pass
    return {}, "défaut"


def write_config(cfg_json):
    ok = True
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            f.write(cfg_json)
    except Exception:
        ok = False
    if USE_GIST:
        try:
            r = requests.patch(
                f"https://api.github.com/gists/{GIST_ID}",
                headers=GH_HEADERS,
                json={"files": {GIST_FILE: {"content": cfg_json}}},
                timeout=10,
            )
            r.raise_for_status()
            st.session_state.pop("_save_error", None)
        except Exception as e:
            st.session_state["_save_error"] = f"Sauvegarde Gist impossible : {e}"
            ok = False
    return ok


def apply_config(cfg):
    """Charge une config (fichier, Gist ou import) dans la mémoire de l'application."""
    for k, v in DEFAULTS.items():
        val = cfg.get(k, v)
        try:
            val = type(v)(val)  # garde le bon type (int, float, bool, texte)
        except (TypeError, ValueError):
            val = v
        st.session_state[k] = val
    g = grille_defaut()
    for p in POSTES:
        for h in TOUTES_HEURES:
            try:
                g[p][str(h)] = float(cfg.get("grid", {}).get(p, {}).get(str(h), g[p][str(h)]))
            except (TypeError, ValueError):
                pass
    st.session_state.grid = g
    st.session_state.grid_version = st.session_state.get("grid_version", 0) + 1
    # Les simulations enregistrées sont conservées (sauf si la config chargée en contient)
    if isinstance(cfg.get("scenarios"), dict):
        st.session_state.scenarios = cfg["scenarios"]
    elif "scenarios" not in st.session_state:
        st.session_state.scenarios = {}


def current_config(avec_scenarios=True):
    cfg = {k: st.session_state.get(k, v) for k, v in DEFAULTS.items()}
    cfg["grid"] = json.loads(json.dumps(st.session_state.grid))
    if avec_scenarios:
        cfg["scenarios"] = st.session_state.get("scenarios", {})
    return cfg


# --- Simulations enregistrées (versions nommées : tout l'écran + les cadences) ---
def enregistrer_simulation(nom):
    nom = (nom or "").strip() or f"Simulation {st.session_state.nb_cmd}"
    st.session_state.scenarios = {**st.session_state.get("scenarios", {}), nom: current_config(avec_scenarios=False)}
    st.session_state._msg_scenario = f"✅ « {nom} » enregistrée."


def charger_simulation(nom):
    sc = st.session_state.get("scenarios", {}).get(nom)
    if sc:
        apply_config(sc)
        st.session_state._msg_scenario = f"↩️ « {nom} » rechargée."


def supprimer_simulation(nom):
    st.session_state.scenarios = {k: v for k, v in st.session_state.get("scenarios", {}).items() if k != nom}
    st.session_state._msg_scenario = f"🗑️ « {nom} » supprimée."


if "grid" not in st.session_state:
    cfg_init, source = load_config()
    apply_config(cfg_init)
    st.session_state._config_source = source
    st.session_state._last_saved = json.dumps(current_config(), ensure_ascii=False, sort_keys=True, indent=2)


# ==========================================================
# DESIGN
# ==========================================================
st.markdown(f"""
    <style>
    .main {{ background-color: #f7f9f6; }}
    .main-title-banner {{
        background-color: {VERT_ZIGGY}; color: white; padding: 20px; border-radius: 12px;
        text-align: center; font-size: 2.2em; font-weight: bold; margin-bottom: 25px;
        box-shadow: 0 4px 6px rgba(0,0,0,0.1); font-family: 'Helvetica Neue', sans-serif;
    }}
    .title-highlight {{
        background-color: rgba(26, 77, 46, 0.15); color: {VERT_ZIGGY}; padding: 6px 14px;
        border-radius: 6px; font-size: 1.5em; font-weight: bold; display: inline-block;
        margin: 10px 0 15px 0; font-family: 'Helvetica Neue', sans-serif;
    }}
    .card-header {{
        background-color: {VERT_ZIGGY}; color: white; padding: 8px 10px; font-weight: bold;
        border-radius: 5px; margin-bottom: 8px;
    }}
    .big-num {{ font-size: 2.0em; font-weight: bold; text-align: center; margin: 0; }}
    .small-note {{ color: #666; font-size: 0.85em; text-align: center; margin: 0; }}
    h2, h3 {{ color: {VERT_ZIGGY} !important; font-family: 'Helvetica Neue', sans-serif; }}
    .stButton>button {{ background-color: {VERT_ZIGGY}; color: white; border-radius: 8px; }}
    .st-key-grille [data-testid="stNumberInput"] button {{ display: none; }}
    .st-key-grille [data-testid="stVerticalBlock"] {{ gap: 0.25rem; }}
    .st-key-grille [data-testid="stHorizontalBlock"] {{ align-items: center; }}
    .st-key-grille input {{ text-align: right; font-size: 0.95em; padding-right: 8px; }}
    .st-key-grille [data-testid="stNumberInputContainer"] {{ border-radius: 6px; }}
    .grid-head {{ background: {VERT_ZIGGY}; color: white; font-weight: bold; font-size: 0.78em; text-align: center;
                  padding: 6px 2px; border-radius: 5px; white-space: nowrap; overflow: hidden; }}
    .grid-cell {{ height: 40px; display: flex; align-items: center; font-size: 0.92em; color: #222; }}
    .side-rapide .grid-cell {{ height: 30px; }}
    .grid-poste {{ font-weight: bold; color: {VERT_ZIGGY}; white-space: nowrap; font-size: 0.88em; }}
    </style>
""", unsafe_allow_html=True)


def header(txt, bg=VERT_ZIGGY):
    st.markdown(f"<div class='card-header' style='background-color:{bg};'>{txt}</div>", unsafe_allow_html=True)


def fmt_heure(x):
    if x is None:
        return "—"
    h = int(x)
    m = int(round((x - h) * 60))
    if m == 60:
        h, m = h + 1, 0
    return f"{h}h{m:02d}"


def fmt_n(x, d=0):
    s = f"{x:,.{d}f}".replace(",", " ")
    return s.replace(".", ",") if d else s


st.markdown('<div class="main-title-banner">🐾 Simulateur de Capacité Entrepôt - Ziggy</div>', unsafe_allow_html=True)

# ==========================================================
# BARRE LATÉRALE : CADENCES (mémorisées) + SAUVEGARDE
# ==========================================================
with st.sidebar:
    st.header("⚙️ Cadences (colis / h / pers.)")
    st.caption("Modifiables. Toute modification est enregistrée et reprise à la prochaine ouverture.")

    # Import d'une config (avant les champs, pour qu'ils prennent les valeurs importées)
    up = st.file_uploader("📂 Importer une configuration (.json)", type=["json"], key="cfg_upload")
    if up is not None and st.session_state.get("_last_import") != up.file_id:
        try:
            apply_config(json.load(up))
            st.session_state._last_import = up.file_id
            st.success("Configuration importée.")
        except Exception as e:
            st.error(f"Fichier illisible : {e}")

    st.number_input("🛒 Picking", min_value=1.0, step=1.0, key="cad_picking")
    st.number_input("📦 Packing multi", min_value=1.0, step=1.0, key="cad_multi")
    st.number_input("🛍️ Bulk - sac décartonné", min_value=1.0, step=1.0, key="cad_bulk_decart")
    st.number_input("🛍️ Bulk - sac en carton", min_value=1.0, step=1.0, key="cad_bulk_carton",
                    help="Cadence à confirmer sur le terrain.")
    st.number_input("🧱 Palettisation + tâches annexes", min_value=1.0, step=1.0, key="cad_pal")
    st.caption("ℹ️ Le picking ne concerne que le multi (le bulk a son propre prélèvement).")

    st.markdown("---")
    st.subheader("💾 Sauvegarde")
    if USE_GIST:
        st.success("Sauvegarde permanente active (GitHub Gist).")
    else:
        st.warning("Sauvegarde locale uniquement : sur Streamlit Cloud elle peut être perdue au redémarrage "
                   "de l'application. Voir le guide pour activer la sauvegarde permanente.")
    if st.session_state.get("_save_error"):
        st.error(st.session_state["_save_error"])
    st.download_button(
        "⬇️ Télécharger la configuration",
        data=json.dumps(current_config(), ensure_ascii=False, indent=2),
        file_name="config_capa_ziggy.json",
        mime="application/json",
        width="stretch",
    )
    st.button("♻️ Remettre les valeurs par défaut", width="stretch",
              on_click=apply_config, args=({},))

    st.markdown("---")
    st.subheader("📌 Simulations enregistrées")
    st.caption("Enregistre tout : commandes, % bulk, type de bulk, horaires, pause, effectifs et cadences.")
    nom_sim = st.text_input("Nom de la simulation", value=f"Simulation {st.session_state.nb_cmd}",
                            help="Si le nom existe déjà, l'ancienne version est remplacée.")
    st.button("💾 Enregistrer cette simulation", width="stretch", on_click=enregistrer_simulation, args=(nom_sim,))
    if st.session_state.get("_msg_scenario"):
        st.success(st.session_state.pop("_msg_scenario"))
    scen = st.session_state.get("scenarios", {})
    if not scen:
        st.caption("Aucune simulation enregistrée pour l'instant.")
    for i, nom in enumerate(sorted(scen)):
        c_nom, c_load, c_del = st.columns([3, 1, 1], vertical_alignment="center")
        c_nom.markdown(f"**{nom}**<br><span style='font-size:0.8em;color:#666;'>"
                       f"{fmt_n(int(scen[nom].get('nb_cmd', 0)))} cdes · {scen[nom].get('pct_bulk', 0):g} % bulk</span>",
                       unsafe_allow_html=True)
        c_load.button("↩️", key=f"load_sc_{i}", help=f"Recharger « {nom} »", on_click=charger_simulation, args=(nom,))
        c_del.button("🗑️", key=f"del_sc_{i}", help=f"Supprimer « {nom} »", on_click=supprimer_simulation, args=(nom,))

# ==========================================================
# 1. DONNÉES DU JOUR
# ==========================================================
st.markdown('<div class="title-highlight">📋 Données du jour</div>', unsafe_allow_html=True)

d1, d2, d3, d4 = st.columns([1, 1, 1.2, 1.6])
with d1:
    with st.container(border=True):
        header("📥 Commandes du jour")
        st.number_input("Nombre de commandes", min_value=0, step=50, key="nb_cmd", label_visibility="collapsed")
with d2:
    with st.container(border=True):
        header("🛍️ % Bulk (mono-produit)")
        st.number_input("% bulk", min_value=0.0, max_value=100.0, step=1.0, key="pct_bulk", label_visibility="collapsed")
with d3:
    with st.container(border=True):
        header("📦 Type de bulk du jour")
        st.radio("Type de bulk", ["Sac décartonné", "Sac en carton"], key="bulk_type",
                 horizontal=True, label_visibility="collapsed")

NB_CMD = int(st.session_state.nb_cmd)
NB_BULK = int(round(NB_CMD * st.session_state.pct_bulk / 100))
NB_MULTI = NB_CMD - NB_BULK
CAD_PICK = float(st.session_state.cad_picking)
CAD_MULTI = float(st.session_state.cad_multi)
CAD_BULK = float(st.session_state.cad_bulk_decart if st.session_state.bulk_type == "Sac décartonné"
                 else st.session_state.cad_bulk_carton)
CAD_PAL = float(st.session_state.cad_pal)
BULK_VIA_PICK = False  # le picking ne sert que le multi ; le bulk a son propre prélèvement

with d4:
    with st.container(border=True):
        header("🔀 Répartition")
        r1, r2 = st.columns(2)
        r1.markdown(f"<p class='big-num' style='color:{VERT_ZIGGY};'>{fmt_n(NB_MULTI)}</p>"
                    f"<p class='small-note'>multi-produits · {CAD_MULTI:g} colis/h/pers.</p>", unsafe_allow_html=True)
        r2.markdown(f"<p class='big-num' style='color:{VERT_ZIGGY};'>{fmt_n(NB_BULK)}</p>"
                    f"<p class='small-note'>bulk ({st.session_state.bulk_type.lower()}) · {CAD_BULK:g} colis/h/pers.</p>",
                    unsafe_allow_html=True)

# --- Horaires ---
h1, h2, h3 = st.columns([1, 1, 2])
h1.checkbox("➕ Ajouter 6h-7h (1h avant)", key="add_before")
h2.checkbox("➕ Ajouter 16h-17h (1h après)", key="add_after")
HEURES = [h for h in TOUTES_HEURES
          if (h >= 7 or st.session_state.add_before) and (h <= 15 or st.session_state.add_after)]
options_pause = ["Aucune"] + [lbl_heure(h) for h in HEURES]
if st.session_state.pause_h not in options_pause:
    st.session_state.pause_h = "Aucune"
with h3:
    st.selectbox("⏸️ Heure de pause (aucune production sur ce créneau)", options_pause, key="pause_h")
PAUSE = None if st.session_state.pause_h == "Aucune" else int(st.session_state.pause_h.split("h")[0])

# ==========================================================
# 2. GRILLE DES EFFECTIFS HEURE PAR HEURE
# ==========================================================
st.markdown('<div class="title-highlight">👥 Effectifs heure par heure (ETP)</div>', unsafe_allow_html=True)
st.caption("Cliquez sur une case pour changer le nombre de personnes (décimales autorisées, ex. 5,5). "
           "La colonne ⏸️ correspond à la pause : rien n'y est produit.")


# --- Couleurs très légères des barres de données (comme dans Excel) ---
COUL_LEGER = {
    "picking": "#fde6cc",   # orange très léger
    "multi": "#d4ebf8",     # bleu ciel très léger
    "bulk": "#c8d5ec",      # bleu foncé très léger
    "pal": "#eadcf2",       # violet très léger
    "ge": "#e3ece6", "ce": "#e3ece6", "resp": "#e3ece6",
}
COUL_POSTE = {"picking": C_PICK, "multi": C_MULTI, "bulk": C_BULK, "pal": C_PAL}
TOLERANCE_TROP = 0.05  # au-delà de +5 % de capacité, on considère qu'il y a trop de monde


def camembert_html(capa, cible, couleur_poste):
    """Camembert capacité des effectifs / volume à faire."""
    if cible <= 0:
        coul = ROUGE if capa > 0.5 else "#999"
        return (f"<div class='grid-cell' style='color:{coul};font-size:0.8em;'>"
                f"{'trop : rien à faire' if capa > 0.5 else 'rien à faire'}</div>")
    pct = max(0.0, min(100.0, capa / cible * 100))
    if capa < cible - 0.5:
        coul, etat, txt_coul = ROUGE, "▼ manque", ROUGE
    elif capa > cible * (1 + TOLERANCE_TROP):
        coul, etat, txt_coul = VERT_OK, "▲ trop", ROUGE
    else:
        coul, etat, txt_coul = VERT_OK, "✅", VERT_OK
    return (
        f"<div class='grid-cell' title='Capacité des effectifs : {fmt_n(capa)} colis pour {fmt_n(cible)} à faire' "
        f"style='gap:6px;'>"
        f"<div style='width:26px;height:26px;border-radius:50%;flex:0 0 26px;"
        f"background:conic-gradient({coul} {pct:.1f}%, #e6e6e6 0);box-shadow:0 0 0 2px {couleur_poste};'></div>"
        f"<span style='font-weight:bold;font-size:0.8em;color:#333;white-space:nowrap;'>"
        f"<span style='color:{txt_coul};'>{fmt_n(capa)}</span> / {fmt_n(cible)} "
        f"<span style='color:{txt_coul};'>{etat}</span></span></div>"
    )


def barre_html(v, vmax, coul, gras=True):
    """Case non modifiable avec barre de données (totaux)."""
    if v <= 0:
        return "<div class='grid-cell' style='justify-content:flex-end;color:#d9d9d9;'>0</div>"
    w = max(4.0, min(100.0, v / vmax * 100)) if vmax else 0
    return (f"<div class='grid-cell' style='justify-content:flex-end;padding-right:8px;border-radius:6px;"
            f"background:linear-gradient(90deg,{coul} {w:.0f}%,transparent {w:.0f}%);"
            f"{'font-weight:bold;' if gras else ''}'>{fmt_n(v, 1)}</div>")


def on_cell_change(poste, h, key):
    try:
        st.session_state.grid[poste][str(h)] = max(0.0, float(st.session_state[key] or 0))
    except (TypeError, ValueError):
        pass


g = st.session_state.grid
v = st.session_state.grid_version
vmax_cell = max([g[p][str(h)] for p in POSTES for h in HEURES if h != PAUSE] + [1])
tot_poste = {p: sum(g[p][str(h)] for h in HEURES if h != PAUSE) for p in POSTES}
vmax_tot = max(list(tot_poste.values()) + [1])
capa = {
    "picking": sum(g["picking"][str(h)] for h in HEURES if h != PAUSE) * CAD_PICK,
    "multi": sum(g["multi"][str(h)] for h in HEURES if h != PAUSE) * CAD_MULTI,
    "bulk": sum(g["bulk"][str(h)] for h in HEURES if h != PAUSE) * CAD_BULK,
    "pal": sum(g["pal"][str(h)] for h in HEURES if h != PAUSE) * CAD_PAL,
}
cibles = {"picking": NB_MULTI, "multi": NB_MULTI, "bulk": NB_BULK, "pal": NB_CMD}

# Style de chaque case : barre de données proportionnelle + 0 en filigrane
css = []
for p in POSTES:
    for h in HEURES:
        k = f"cell_{v}_{p}_{h}"
        val = g[p][str(h)]
        if h == PAUSE:
            bg, fg = "#f3f3f3", "#d9d9d9"
        elif val <= 0:
            bg, fg = "white", "#d9d9d9"
        else:
            w = max(4.0, min(100.0, val / vmax_cell * 100))
            bg, fg = f"linear-gradient(90deg,{COUL_LEGER[p]} {w:.0f}%,white {w:.0f}%)", "#222"
        css.append(f".st-key-{k} [data-testid='stNumberInputContainer'] {{ background: {bg} !important; }}"
                   f".st-key-{k} input {{ color: {fg} !important; -webkit-text-fill-color: {fg} !important; }}")
st.markdown("<style>" + "\n".join(css) + "</style>", unsafe_allow_html=True)

st.toggle("✏️ Mode saisie rapide : tirer une valeur vers la droite ou la gauche, copier-coller (comme dans Excel)",
          key="mode_rapide",
          help="Activé : tableau type Excel. Cliquez sur une case, puis tirez le petit carré en bas à droite de la case "
               "pour recopier la valeur. Désactivé : tableau visuel avec les barres de données.")
mode_rapide = st.session_state.get("mode_rapide", False)

if not mode_rapide:
    largeurs = [1.9] + [1] * len(HEURES) + [1.1, 1.9]
    with st.container(key="grille"):
        # En-tête
        cols = st.columns(largeurs, gap="small")
        cols[0].markdown("<div class='grid-head' style='text-align:left;'>Poste</div>", unsafe_allow_html=True)
        for c, h in zip(cols[1:], HEURES):
            c.markdown(f"<div class='grid-head'>{'⏸️ ' if h == PAUSE else ''}{lbl_heure(h)}</div>", unsafe_allow_html=True)
        cols[-2].markdown("<div class='grid-head'>Σ pers.·h</div>", unsafe_allow_html=True)
        cols[-1].markdown("<div class='grid-head'>Capacité / à faire</div>", unsafe_allow_html=True)

        # Une ligne par poste
        for p in POSTES:
            cols = st.columns(largeurs, gap="small")
            cols[0].markdown(f"<div class='grid-cell grid-poste'>{POSTES_LABELS[p]}</div>", unsafe_allow_html=True)
            for c, h in zip(cols[1:], HEURES):
                k = f"cell_{v}_{p}_{h}"
                c.number_input(lbl_heure(h), min_value=0.0, step=0.5, format="%.1f", value=float(g[p][str(h)]),
                               key=k, label_visibility="collapsed", disabled=(h == PAUSE),
                               on_change=on_cell_change, args=(p, h, k))
            cols[-2].markdown(barre_html(tot_poste[p], vmax_tot, COUL_LEGER[p]), unsafe_allow_html=True)
            if p in cibles:
                cols[-1].markdown(camembert_html(capa[p], cibles[p], COUL_POSTE[p]), unsafe_allow_html=True)

        # Ligne total personnes
        tot_h = {h: sum(g[p][str(h)] for p in POSTES) for h in HEURES}
        vmax_h = max(list(tot_h.values()) + [1])
        cols = st.columns(largeurs, gap="small")
        cols[0].markdown("<div class='grid-cell grid-poste'>Σ Total personnes</div>", unsafe_allow_html=True)
        for c, h in zip(cols[1:], HEURES):
            c.markdown(barre_html(0 if h == PAUSE else tot_h[h], vmax_h, "#dfe8e2"), unsafe_allow_html=True)
        cols[-2].markdown(barre_html(sum(tot_poste.values()), sum(tot_poste.values()) or 1, "#dfe8e2"),
                          unsafe_allow_html=True)
else:
    # --- MODE SAISIE RAPIDE : tableau type Excel (poignée de recopie, copier-coller) ---
    def grid_df():
        return pd.DataFrame(
            {lbl_heure(h): [g[p][str(h)] for p in POSTES] for h in HEURES},
            index=[POSTES_LABELS[p] for p in POSTES],
        )

    def on_grid_edit():
        key = f"grid_editor_{st.session_state.grid_version}"
        edits = st.session_state.get(key, {}).get("edited_rows", {})
        for row_idx, changes in edits.items():
            poste = POSTES[int(row_idx)]
            for col, val in changes.items():
                h = int(str(col).split("h")[0])
                try:
                    st.session_state.grid[poste][str(h)] = max(0.0, float(val or 0))
                except (TypeError, ValueError):
                    pass
        st.session_state.grid_version += 1

    ed_col, side_col = st.columns([6, 1.7])
    with ed_col:
        st.data_editor(
            grid_df(),
            key=f"grid_editor_{v}",
            column_config={
                lbl_heure(h): st.column_config.NumberColumn(
                    label=(f"⏸️ {lbl_heure(h)}" if h == PAUSE else lbl_heure(h)),
                    min_value=0.0, step=0.1, format="%.1f", width=68)
                for h in HEURES
            },
            on_change=on_grid_edit,
            width="stretch",
        )
        tot_h = {h: sum(g[p][str(h)] for p in POSTES) for h in HEURES}
        st.dataframe(
            pd.DataFrame({lbl_heure(h): [0 if h == PAUSE else tot_h[h]] for h in HEURES}, index=["Σ Total personnes"]),
            column_config={lbl_heure(h): st.column_config.NumberColumn(
                label=(f"⏸️ {lbl_heure(h)}" if h == PAUSE else lbl_heure(h)), format="%.1f", width=68)
                for h in HEURES},
            width="stretch",
        )
    with side_col:
        # Colonne de droite alignée sur les lignes du tableau (35 px par ligne)
        html_s = ("<div style='height:35px;display:flex;align-items:center;gap:8px;font-weight:bold;"
                  f"font-size:0.78em;color:{VERT_ZIGGY};'><div style='width:70px;'>Σ pers.·h</div>"
                  "<div>Capacité / à faire</div></div>")
        for p in POSTES:
            bar = barre_html(tot_poste[p], vmax_tot, COUL_LEGER[p])
            pie = camembert_html(capa[p], cibles[p], COUL_POSTE[p]) if p in cibles else ""
            html_s += (f"<div style='height:35px;display:flex;align-items:center;gap:8px;'>"
                       f"<div style='width:70px;height:30px;'>{bar}</div><div>{pie}</div></div>")
        st.markdown(f"<div class='side-rapide' style='margin-top:1px;'>{html_s}</div>", unsafe_allow_html=True)


# ==========================================================
# 3. SIMULATION
# ==========================================================
def simulate(grid):
    """Simule la journée heure par heure. Le packing ne peut pas dépasser ce qui a été pické."""
    to_pick = NB_MULTI + (NB_BULK if BULK_VIA_PICK else 0)
    cum_pick = cum_m = cum_b = cum_pal = 0.0
    backlog = 0.0  # colis packés en attente de palettisation
    fin = {"pick": None, "pack": None, "pal": None, "multi": None, "bulk": None}
    rows = []

    def crossing(key, before, after, target, h):
        if fin[key] is None and target > 0 and after >= target - 1e-6 and after > before:
            fin[key] = h + (target - before) / (after - before)

    if to_pick <= 0:
        fin["pick"] = HEURES[0] if HEURES else None
    if NB_MULTI <= 0:
        fin["multi"] = HEURES[0] if HEURES else None
    if NB_BULK <= 0:
        fin["bulk"] = HEURES[0] if HEURES else None

    for h in HEURES:
        e = {p: float(grid[p][str(h)]) for p in POSTES}
        pause = (h == PAUSE)
        k = 0.0 if pause else 1.0

        # --- Picking ---
        pick = min(e["picking"] * CAD_PICK * k, to_pick - cum_pick)
        b_pick = cum_pick
        cum_pick += pick
        crossing("pick", b_pick, cum_pick, to_pick, h)

        # --- Packing (limité par le stock pické) ---
        dem_m = min(e["multi"] * CAD_MULTI * k, NB_MULTI - cum_m)
        dem_b = min(e["bulk"] * CAD_BULK * k, NB_BULK - cum_b)
        packed_from_pick = cum_m + (cum_b if BULK_VIA_PICK else 0)
        stock_dispo = max(0.0, cum_pick - packed_from_pick)
        stock_avant_pick = max(0.0, b_pick - packed_from_pick)
        dem_via_pick = dem_m + (dem_b if BULK_VIA_PICK else 0)
        if dem_via_pick > stock_dispo + 1e-9:
            ratio = stock_dispo / dem_via_pick if dem_via_pick else 0
            pack_m = dem_m * ratio
            pack_b = dem_b * ratio if BULK_VIA_PICK else dem_b
        else:
            pack_m, pack_b = dem_m, dem_b
        bride = (dem_m + dem_b) - (pack_m + pack_b)
        b_pack = cum_m + cum_b
        crossing("multi", cum_m, cum_m + pack_m, NB_MULTI, h)
        crossing("bulk", cum_b, cum_b + pack_b, NB_BULK, h)
        cum_m += pack_m
        cum_b += pack_b
        crossing("pack", b_pack, cum_m + cum_b, NB_CMD, h)

        # --- Palettisation ---
        backlog_avant = backlog
        cap_pal = e["pal"] * CAD_PAL * k
        a_pal = backlog + pack_m + pack_b
        pal = min(cap_pal, a_pal)
        backlog = a_pal - pal
        b_pal = cum_pal
        cum_pal += pal
        crossing("pal", b_pal, cum_pal, NB_CMD, h)

        # --- Recommandations (ETP utiles / nécessaires sur ce créneau) ---
        if pause:
            reco = {"picking": 0.0, "multi": 0.0, "bulk": 0.0, "pal": 0.0}
        else:
            besoin_pick = max(0.0, dem_via_pick - stock_avant_pick)
            besoin_pick = min(besoin_pick, to_pick - b_pick)
            reco = {
                "picking": besoin_pick / CAD_PICK,
                "multi": pack_m / CAD_MULTI,
                "bulk": pack_b / CAD_BULK,
                "pal": (pack_m + pack_b + backlog_avant) / CAD_PAL,
            }
        reco = {p: math.ceil(v * 10 - 1e-6) / 10 for p, v in reco.items()}

        rows.append({
            "h": h, "pause": pause, "etp": e,
            "pick": pick, "cum_pick": cum_pick,
            "pack_m": pack_m, "pack_b": pack_b, "cum_m": cum_m, "cum_b": cum_b, "pack": pack_m + pack_b, "cum_pack": cum_m + cum_b,
            "bride": bride, "cap_pal": cap_pal, "pal": pal, "cum_pal": cum_pal, "backlog": backlog,
            "reco": reco,
        })
    totals = {"to_pick": to_pick, "cum_pick": cum_pick, "cum_m": cum_m, "cum_b": cum_b, "cum_pal": cum_pal}
    return rows, fin, totals


rows, fin, tot = simulate(st.session_state.grid)
cum_pack_fin = tot["cum_m"] + tot["cum_b"]
heures_prod = [r["h"] for r in rows if not r["pause"]]
HEURE_FIN = HEURES[-1] + 1 if HEURES else 16

# --- Besoin d'intérimaires ---
# a) Volume non réalisé en fin de journée -> heures de travail manquantes
manque_h = 0.0
if NB_CMD > 0:
    manque_h += max(0.0, tot["to_pick"] - tot["cum_pick"]) / CAD_PICK
    manque_h += max(0.0, NB_MULTI - tot["cum_m"]) / CAD_MULTI
    manque_h += max(0.0, NB_BULK - tot["cum_b"]) / CAD_BULK
    manque_h += max(0.0, NB_CMD - tot["cum_pal"]) / CAD_PAL
# (moins d'1 heure de travail manquante = petit dépassement, pas besoin d'intérimaire)
interim_volume = math.ceil(manque_h / len(heures_prod) - 1e-6) if heures_prod and manque_h > 1.0 else 0
# b) Créneaux où il manque du monde même en déplaçant les personnes inoccupées
renfort_par_heure = {}
for r in rows:
    if r["pause"]:
        continue
    prevu = sum(r["etp"][p] for p in ("picking", "multi", "bulk", "pal"))
    conseil = sum(r["reco"].values())
    manque = r["reco"]["picking"] - r["etp"]["picking"] + r["reco"]["pal"] - r["etp"]["pal"]
    renfort_par_heure[r["h"]] = max(0.0, min(manque, conseil - prevu))
interim_pic = math.ceil(max(renfort_par_heure.values(), default=0) - 1e-6) if renfort_par_heure else 0
NB_INTERIM = max(interim_volume, interim_pic)

# ==========================================================
# 5. GRAPHIQUES
# ==========================================================
x_lbl = [f"{HEURES[0]}h"] + [f"{r['h'] + 1}h" for r in rows]
x_num = [HEURES[0]] + [r["h"] + 1 for r in rows]

g1, g2 = st.columns([1.4, 1])
with g1:
    with st.container(border=True):
        header("📈 Cumul de la journée : pické vs packé (multi + bulk) vs palettisé")
        xb = [r["h"] + 1 for r in rows]
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=xb, y=[r["cum_m"] for r in rows], name="Σ packés multi", marker_color=C_MULTI, width=0.6,
            marker_line=dict(color="white", width=1), hovertemplate="%{y:,.0f} multi packés<extra></extra>"))
        fig.add_trace(go.Bar(
            x=xb, y=[r["cum_b"] for r in rows], name="Σ packés bulk", marker_color=C_BULK, width=0.6,
            marker_line=dict(color="white", width=1), hovertemplate="%{y:,.0f} bulk packés<extra></extra>"))
        fig.add_trace(go.Scatter(
            x=x_num, y=[0] + [r["cum_pick"] for r in rows], name="Σ pickés (multi)", mode="lines+markers",
            line=dict(color=C_PICK, width=3), marker=dict(size=9, symbol="diamond", line=dict(color="white", width=1)),
            hovertemplate="%{y:,.0f} pickés<extra></extra>"))
        fig.add_trace(go.Scatter(
            x=x_num, y=[0] + [r["cum_pal"] for r in rows], name="Σ palettisés", mode="lines+markers",
            line=dict(color=C_PAL, width=3, dash="dot"), marker=dict(size=8, symbol="square", line=dict(color="white", width=1)),
            hovertemplate="%{y:,.0f} palettisés<extra></extra>"))
        brides = [r for r in rows if r["bride"] > 0.5]
        if brides:
            fig.add_trace(go.Scatter(
                x=[r["h"] + 1 for r in brides], y=[r["cum_m"] for r in brides], mode="markers",
                name="⚠️ Packers multi en attente du picking",
                marker=dict(color=ROUGE, size=14, symbol="x", line=dict(color="white", width=2)),
                hovertemplate="Picking insuffisant : %{customdata:,.0f} colis non packés<extra></extra>",
                customdata=[r["bride"] for r in brides]))
        # Objectifs : total du jour (violet Ziggy) et picking = volume multi (orange)
        fig.add_hline(y=NB_CMD, line=dict(color=VIOLET_OBJ, width=3),
                      annotation_text=f"Objectif du jour {fmt_n(NB_CMD)}", annotation_position="top left",
                      annotation_font=dict(color=VIOLET_OBJ, size=12))
        if 0 < NB_MULTI != NB_CMD:
            fig.add_hline(y=NB_MULTI, line=dict(color=C_PICK, width=2, dash="dash"),
                          annotation_text=f"Objectif picking = multi {fmt_n(NB_MULTI)}", annotation_position="top left",
                          annotation_font=dict(color="#a04000", size=12))
        # 🎯 Cible dessinée dès que le multi / le bulk est terminé
        decal = {}
        for nom, key, nb, coul_c in (("Multi", "multi", NB_MULTI, C_MULTI), ("Bulk", "bulk", NB_BULK, C_BULK)):
            v = fin[key]
            if v is None or nb <= 0 or not xb:
                continue
            h_bar = min(max(int(math.ceil(v - 1e-9)), xb[0]), xb[-1])
            top = next((r["cum_pack"] for r in rows if r["h"] + 1 == h_bar), cum_pack_fin)
            n = decal.get(h_bar, 0)
            decal[h_bar] = n + 1
            fig.add_annotation(
                x=h_bar, y=top, yshift=22 + 28 * n, showarrow=False,
                text=f"🎯 <b>{nom} terminé {fmt_heure(v)}</b>",
                font=dict(size=12, color="#222"), bgcolor="rgba(255,255,255,0.9)",
                bordercolor=coul_c, borderwidth=2, borderpad=3)
        if PAUSE is not None:
            fig.add_vrect(x0=PAUSE, x1=PAUSE + 1, fillcolor="#bbbbbb", opacity=0.2, line_width=0,
                          annotation_text="pause", annotation_position="top")
        fig.update_layout(
            barmode="stack", height=460, plot_bgcolor="white", paper_bgcolor="white", hovermode="x unified",
            margin=dict(t=30, b=20, l=20, r=20), separators=", ",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            xaxis=dict(tickvals=x_num, ticktext=x_lbl, showgrid=False),
            yaxis=dict(gridcolor="#eeeeee", rangemode="tozero", title="colis"),
        )
        st.plotly_chart(fig, width="stretch")

with g2:
    with st.container(border=True):
        header("🧱 La palettisation suit-elle le packing ?")
        hx = [lbl_heure(r["h"]) for r in rows]
        fig2 = go.Figure()
        pm = [r["pack_m"] for r in rows]
        fig2.add_trace(go.Bar(x=hx, y=pm, name="Packés multi / h", offsetgroup="pack",
                              marker_color=C_MULTI, hovertemplate="%{y:,.0f} multi<extra></extra>"))
        fig2.add_trace(go.Bar(x=hx, y=[r["pack_b"] for r in rows], base=pm, name="Packés bulk / h", offsetgroup="pack",
                              marker_color=C_BULK, hovertemplate="%{y:,.0f} bulk<extra></extra>"))
        fig2.add_trace(go.Bar(x=hx, y=[r["cap_pal"] for r in rows], name="Capacité palettisation / h",
                              offsetgroup="pal", marker_color=C_PAL, hovertemplate="capacité %{y:,.0f}<extra></extra>"))
        fig2.add_trace(go.Scatter(x=hx, y=[r["backlog"] for r in rows], name="Colis en attente sur convoyeur",
                                  mode="lines+markers", line=dict(color=ROUGE, width=2),
                                  marker=dict(size=8), hovertemplate="%{y:,.0f} en attente<extra></extra>"))
        fig2.update_layout(
            barmode="group", bargap=0.25, bargroupgap=0.05, height=460, plot_bgcolor="white",
            paper_bgcolor="white", hovermode="x unified", margin=dict(t=30, b=20, l=20, r=20), separators=", ",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            yaxis=dict(gridcolor="#eeeeee", title="colis"), xaxis=dict(showgrid=False),
        )
        st.plotly_chart(fig2, width="stretch")

# ==========================================================
# 4. RÉSULTATS : INDICATEURS CLÉS
# ==========================================================
st.markdown('<div class="title-highlight">📊 Résultat de la journée</div>', unsafe_allow_html=True)

k1, k2, k3, k4, k5 = st.columns([1.4, 1, 1, 1, 1])
atteint = NB_CMD > 0 and cum_pack_fin >= NB_CMD - 0.5
with k1:
    with st.container(border=True):
        header("🎯 Objectif du jour (colis packés)")
        coul = VERT_OK if atteint else ROUGE
        pct = cum_pack_fin / NB_CMD * 100 if NB_CMD else 0
        vmax = max(NB_CMD, cum_pack_fin, 1) * 1.1
        fig_g = go.Figure(go.Indicator(
            mode="gauge+number", value=cum_pack_fin,
            number={"valueformat": ",.0f", "font": {"color": coul, "size": 26}},
            title={"text": f"<span style='font-size:12px;color:gray;'>{pct:.0f} % de l'objectif ({fmt_n(NB_CMD)})</span>"},
            gauge={
                "axis": {"range": [0, vmax], "tickwidth": 1, "tickcolor": "gray"},
                "bar": {"color": coul}, "bgcolor": "white",
                "steps": [{"range": [0, NB_CMD], "color": "#ffebee"}, {"range": [NB_CMD, vmax], "color": "#e8f5e9"}],
                "threshold": {"line": {"color": VIOLET_OBJ, "width": 4}, "thickness": 0.8, "value": NB_CMD},
            },
        ))
        fig_g.update_layout(height=150, margin=dict(t=30, b=0, l=30, r=40), separators=", ")
        st.plotly_chart(fig_g, width="stretch")


def kpi_fin(col, titre, val, total_fait, total_cible, couleur, note=""):
    with col:
        with st.container(border=True):
            header(titre, couleur)
            if val is not None:
                st.markdown(f"<p class='big-num' style='color:{VERT_OK};'>✅ {fmt_heure(val)}</p>"
                            f"<p class='small-note'>heure estimée de fin</p>", unsafe_allow_html=True)
            else:
                reste = max(0, total_cible - total_fait)
                st.markdown(f"<p class='big-num' style='color:{ROUGE};'>❌ Non fini</p>"
                            f"<p class='small-note'>reste {fmt_n(reste)} colis à {HEURE_FIN}h</p>", unsafe_allow_html=True)
            if total_cible > 0:
                pct_k = min(100.0, total_fait / total_cible * 100)
                st.markdown(
                    f"<div style='background:#eeeeee;border-radius:4px;height:10px;margin:6px 0 2px 0;'>"
                    f"<div style='background:{couleur};width:{pct_k:.0f}%;height:10px;border-radius:4px;'></div></div>"
                    f"<p class='small-note'>{fmt_n(min(total_fait, total_cible))} / {fmt_n(total_cible)} {note}</p>",
                    unsafe_allow_html=True)


def note_fin(nom, v):
    return f"{nom} {fmt_heure(v)}" if v is not None else f"{nom} non fini"


kpi_fin(k2, "🛒 Fin du picking (multi)", fin["pick"], tot["cum_pick"], tot["to_pick"], C_PICK, "colis multi pickés")
kpi_fin(k3, "📦 Fin du packing", fin["pack"], cum_pack_fin, NB_CMD, C_BULK,
        f"packés<br>{note_fin('multi', fin['multi'])} · {note_fin('bulk', fin['bulk'])}")
kpi_fin(k4, "🧱 Fin palettisation", fin["pal"], tot["cum_pal"], NB_CMD, C_PAL, "palettisés")
with k5:
    with st.container(border=True):
        bg = ROUGE if NB_INTERIM > 0 else VERT_ZIGGY
        header("🧑‍🔧 Intérimaires conseillés", bg)
        st.markdown(f"<p class='big-num' style='color:{bg};'>{NB_INTERIM}</p>"
                    f"<p class='small-note'>{'renfort extérieur à prévoir' if NB_INTERIM else 'équipe suffisante'}</p>",
                    unsafe_allow_html=True)

# ==========================================================
# 6. ALERTES
# ==========================================================
alertes = []
h_bride = [r for r in rows if r["bride"] > 0.5]
if h_bride:
    alertes.append(("error", "**Le picking ne suit pas le packing** sur "
                    + ", ".join(lbl_heure(r["h"]) for r in h_bride)
                    + f" : {fmt_n(sum(r['bride'] for r in h_bride))} colis n'ont pas pu être packés faute de "
                      "produits pickés (packers en attente). Ajoutez des pickers sur ces créneaux."))
h_pal = [r for r in rows if r["backlog"] >= 10]  # on ignore quelques colis isolés
if h_pal:
    pire = max(h_pal, key=lambda r: r["backlog"])
    alertes.append(("warning", "**La palettisation ne suit pas** sur "
                    + ", ".join(lbl_heure(r["h"]) for r in h_pal)
                    + f" : jusqu'à {fmt_n(pire['backlog'])} colis en attente sur le convoyeur "
                      f"(à {pire['h'] + 1}h). Ajoutez du monde en palettisation."))
if not atteint and NB_CMD > 0 and interim_volume == 0:
    alertes.insert(0, ("warning", f"**Objectif presque atteint** : il reste {fmt_n(NB_CMD - cum_pack_fin)} colis "
                                  f"à {HEURE_FIN}h (environ {fmt_n(manque_h * 60)} min de travail en plus)."))
elif not atteint and NB_CMD > 0:
    alertes.insert(0, ("error", f"**Objectif non atteint** : il manque {fmt_n(NB_CMD - cum_pack_fin)} colis packés à "
                                f"{HEURE_FIN}h, soit environ {fmt_n(manque_h, 1)} heures de travail "
                                f"→ {interim_volume} personne(s) en plus sur la journée."))
if interim_pic > 0:
    h_pic = max(renfort_par_heure, key=renfort_par_heure.get)
    alertes.append(("warning", f"**Pic de besoin à {lbl_heure(h_pic)}** : même en déplaçant les personnes "
                               f"inoccupées, il manque {renfort_par_heure[h_pic]:.1f} ETP → {interim_pic} renfort(s)."))

with st.expander(f"🚨 Alertes ({len(alertes)})", expanded=bool(alertes)):
    if not alertes:
        st.success("✅ Aucune alerte : le flux picking → packing → palettisation est équilibré.")
    for niveau, txt in alertes:
        (st.error if niveau == "error" else st.warning)(txt)

# ==========================================================
# 7. TAUX D'OCCUPATION DES POSTES (donuts)
# Part occupée dans la couleur du poste, temps inoccupé en rouge foncé
# ==========================================================
st.markdown('<div class="title-highlight">⏱️ Taux d\'occupation des postes sur la journée</div>', unsafe_allow_html=True)
st.caption("Part du temps où les personnes prévues travaillent vraiment (colis produits ÷ capacité des effectifs). "
           "Le rouge foncé correspond au temps inoccupé (attente ou trop de monde).")


def occupation(prod_key, poste, cad):
    cap = sum(r["etp"][poste] * cad for r in rows if not r["pause"])
    prod = sum(r[prod_key] for r in rows)
    return min(100.0, prod / cap * 100) if cap else None


def donut(titre, pct, couleur):
    with st.container(border=True):
        header(titre)
        if pct is None:
            st.markdown("<p class='small-note' style='padding:40px 0;'>Personne de prévu sur ce poste</p>",
                        unsafe_allow_html=True)
            return
        fig_d = go.Figure(go.Pie(
            values=[pct, 100 - pct], labels=["Occupé", "Inoccupé"], hole=0.62, sort=False,
            direction="clockwise", rotation=0, marker=dict(colors=[couleur, ROUGE], line=dict(color="white", width=2)),
            textinfo="none", hovertemplate="%{label} : %{value:.0f} %<extra></extra>"))
        fig_d.update_layout(
            height=200, margin=dict(t=5, b=5, l=5, r=5), showlegend=False, paper_bgcolor="white",
            annotations=[dict(text=f"<b>{pct:.0f} %</b>", x=0.5, y=0.5, showarrow=False,
                              font=dict(size=24, color="#222"))])
        st.plotly_chart(fig_d, width="stretch")


o1, o2, o3, o4 = st.columns(4)
with o1:
    donut("🛒 Picking", occupation("pick", "picking", CAD_PICK), C_PICK)
with o2:
    donut("📦 Packing multi", occupation("pack_m", "multi", CAD_MULTI), C_MULTI)
with o3:
    donut("🛍️ Bulk", occupation("pack_b", "bulk", CAD_BULK), C_BULK)
with o4:
    donut("🧱 Palettisation", occupation("pal", "pal", CAD_PAL), C_PAL)

# --- Détail chiffré (vue tableau) ---
with st.expander("🔎 Détail chiffré heure par heure"):
    det = pd.DataFrame({
        "Créneau": [lbl_heure(r["h"]) + (" ⏸️" if r["pause"] else "") for r in rows],
        "Pickés /h": [round(r["pick"]) for r in rows],
        "Σ pickés": [round(r["cum_pick"]) for r in rows],
        "Packés multi /h": [round(r["pack_m"]) for r in rows],
        "Packés bulk /h": [round(r["pack_b"]) for r in rows],
        "Σ packés": [round(r["cum_pack"]) for r in rows],
        "Non packés (picking insuffisant)": [round(r["bride"]) for r in rows],
        "Capacité palettisation /h": [round(r["cap_pal"]) for r in rows],
        "Σ palettisés": [round(r["cum_pal"]) for r in rows],
        "En attente convoyeur": [round(r["backlog"]) for r in rows],
    })
    st.dataframe(det, hide_index=True, width="stretch")
    st.caption("Hypothèses : 1 commande = 1 colis ; le picking ne concerne que le multi ; à la pause, aucun poste ne produit ; "
               "le packing d'une heure peut utiliser ce qui a été pické dans la même heure.")

# ==========================================================
# SAUVEGARDE AUTOMATIQUE (uniquement si quelque chose a changé)
# ==========================================================
cfg_json = json.dumps(current_config(), ensure_ascii=False, sort_keys=True, indent=2)
if cfg_json != st.session_state.get("_last_saved"):
    if write_config(cfg_json):
        st.session_state._last_saved = cfg_json
        st.toast("💾 Paramètres enregistrés")
