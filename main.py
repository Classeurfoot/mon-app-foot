import streamlit as st
import pandas as pd
import os
from pathlib import Path
from datetime import datetime
import unicodedata
import re
import base64
import urllib.parse
import json
import plotly.express as px
import smtplib
from email.mime.text import MIMEText

# 1. Configuration de la page (Optimisée SEO)
st.set_page_config(page_title="Le Grenier du Football | Archives & Matchs de Foot Rétro en Vidéo", layout="wide")

# --- LECTURE DU LOGO LGF ---
@st.cache_data
def get_base64_image(image_path):
    try:
        with open(image_path, "rb") as img_file:
            return base64.b64encode(img_file.read()).decode()
    except Exception:
        return ""

logo_b64 = get_base64_image("logo.png")
# ---------------------------

# ==========================================
# ⚙️ GESTION DE LA NAVIGATION & PANIER
# ==========================================
if 'page' not in st.session_state: st.session_state.page = 'accueil'
if 'chemin' not in st.session_state: st.session_state.chemin = []
if 'edition_choisie' not in st.session_state: st.session_state.edition_choisie = None
if 'recherche_equipe_cible' not in st.session_state: st.session_state.recherche_equipe_cible = None
if 'recherche_comp_cible' not in st.session_state: st.session_state.recherche_comp_cible = None
if 'panier' not in st.session_state: st.session_state.panier = []

def go_home():
    st.session_state.page = 'accueil'
    st.session_state.chemin = []
    st.session_state.edition_choisie = None
    st.session_state.recherche_equipe_cible = None
    st.session_state.recherche_comp_cible = None

# ==========================================
# ⚙️ FONCTIONS DES POP-UPS (INFORMATIONS)
# ==========================================

# --- POP-UPS : FEUILLES DE MATCH V7 ---
BASE_DIR = Path(__file__).resolve().parent
FICHES_DIR = BASE_DIR / "fiches_match_v7"
CAPTURES_DIR = BASE_DIR / "captures"


def extraire_tm_id(url):
    """Extrait l'identifiant numérique situé après /spielbericht/ dans une URL Transfermarkt."""
    if pd.isna(url) or not str(url).strip():
        return None

    match = re.search(r"spielbericht/(\d+)", str(url))
    return match.group(1) if match else None


def get_match_sheet_path(lien_tm):
    """
    Retourne le chemin de la fiche PNG V7 si elle existe.
    Sinon retourne None.
    """
    tm_id = extraire_tm_id(lien_tm)

    if not tm_id:
        return None

    image_path = FICHES_DIR / f"{tm_id}.png"
    return image_path if image_path.is_file() else None



def normaliser_element_capture(valeur):
    """
    Normalise une valeur pour comparer les noms de captures :
    accents, espaces, tirets, underscores et ponctuation sont ignorés.
    """
    if pd.isna(valeur):
        return ""

    texte = str(valeur).strip().lower()
    texte = "".join(
        c for c in unicodedata.normalize("NFD", texte)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"[^a-z0-9]", "", texte)


ALIASES_EQUIPES_FILE = BASE_DIR / "clubs_complet.json"


@st.cache_data
def charger_aliases_equipes():
    """
    Charge clubs_complet.json et construit :
        alias normalisé -> équipe/pays canonique normalisé

    Les alias ambigus sont ignorés pour éviter les faux rapprochements.
    """
    if not ALIASES_EQUIPES_FILE.is_file():
        return {}

    try:
        with open(ALIASES_EQUIPES_FILE, "r", encoding="utf-8-sig") as f:
            donnees = json.load(f)
    except Exception:
        return {}

    candidats = {}

    for canonique, variantes in donnees.items():
        canonique_n = normaliser_element_capture(canonique)
        if not canonique_n:
            continue

        toutes_variantes = [canonique]
        if isinstance(variantes, list):
            toutes_variantes.extend(variantes)

        for variante in toutes_variantes:
            variante_n = normaliser_element_capture(variante)
            if variante_n:
                candidats.setdefault(variante_n, set()).add(canonique_n)

    return {
        variante_n: next(iter(cibles))
        for variante_n, cibles in candidats.items()
        if len(cibles) == 1
    }


ALIASES_EQUIPES = charger_aliases_equipes()


def normaliser_equipe_capture(valeur):
    """
    Normalise le nom puis applique les alias de clubs/sélections.
    """
    valeur_n = normaliser_element_capture(valeur)
    return ALIASES_EQUIPES.get(valeur_n, valeur_n)


def date_capture_iso(valeur):
    """Convertit une date du CSV (ex. 21/02/2004) en 2004-02-21 si possible."""
    if pd.isna(valeur) or not str(valeur).strip():
        return ""

    texte = str(valeur).strip()

    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texte, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass

    return ""


@st.cache_data(ttl=300)
def lister_fichiers_captures():
    """
    Liste les images du dossier captures.
    Le cache est actualisé toutes les 5 minutes.
    """
    if not CAPTURES_DIR.is_dir():
        return []

    extensions = {".jpg", ".jpeg", ".png", ".webp"}
    return sorted(
        str(p)
        for p in CAPTURES_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in extensions
    )


def get_match_capture_paths(row):
    """
    Retourne toutes les captures correspondant au match.

    Conventions reconnues notamment :
      2003-2004__serie-a__milan__inter.jpg
      2003-2004__serie-a__milan__inter__2.jpg

    Le code accepte aussi une convention enrichie avec date/diffuseur :
      2003-2004__serie-a__2004-02-21__milan__inter__sky.jpg

    Une petite tolérance est prévue pour les anciens noms où un séparateur
    simple '_' aurait été utilisé à la place de '__'.
    """
    saison = str(row.get("Saison", "") or "").strip()
    competition = str(row.get("Compétition", "") or "").strip()
    domicile = str(row.get("Domicile", "") or "").strip()
    exterieur = str(row.get("Extérieur", "") or "").strip()
    date_match = date_capture_iso(row.get("Date", ""))

    if not all([saison, competition, domicile, exterieur]):
        return []

    saison_n = normaliser_element_capture(saison)
    competition_n = normaliser_element_capture(competition)
    domicile_n = normaliser_equipe_capture(domicile)
    exterieur_n = normaliser_equipe_capture(exterieur)

    # Clé de secours pour la convention simple actuelle.
    cle_simple = saison_n + competition_n + domicile_n + exterieur_n

    resultats = []

    for chemin_str in lister_fichiers_captures():
        chemin = Path(chemin_str)
        stem = chemin.stem
        parties = stem.split("__")

        trouve = False

        # Convention structurée avec "__"
        if len(parties) >= 4:
            fichier_saison = normaliser_element_capture(parties[0])
            fichier_comp = normaliser_element_capture(parties[1])

            if fichier_saison == saison_n and fichier_comp == competition_n:
                # Avec date ISO dans le nom.
                if len(parties) >= 5 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parties[2]):
                    fichier_date = parties[2]
                    fichier_dom = normaliser_equipe_capture(parties[3])
                    fichier_ext = normaliser_equipe_capture(parties[4])

                    if (
                        fichier_dom == domicile_n
                        and fichier_ext == exterieur_n
                        and (not date_match or fichier_date == date_match)
                    ):
                        trouve = True

                # Convention actuelle : saison__competition__domicile__exterieur
                else:
                    fichier_dom = normaliser_equipe_capture(parties[2])
                    fichier_ext = normaliser_equipe_capture(parties[3])

                    if fichier_dom == domicile_n and fichier_ext == exterieur_n:
                        trouve = True

        # Tolérance : compare le nom entier sans séparateurs.
        # Permet notamment de retrouver "brescia_juventus" même si un "__" manque.
        if not trouve:
            stem_n = normaliser_element_capture(stem)

            if stem_n == cle_simple:
                trouve = True
            elif stem_n.startswith(cle_simple):
                reste = stem_n[len(cle_simple):]
                if reste.isdigit():
                    trouve = True

        if trouve:
            resultats.append(chemin)

    # Évite les doublons éventuels et conserve un ordre stable.
    return sorted(set(resultats), key=lambda p: p.name.lower())


def contenu_fiche_manquante():
    """Contenu visuel commun du message 'fiche manquante'."""
    st.markdown(
        """
        <div style="
            text-align: center;
            padding: 30px 12px 35px 12px;
        ">
            <div style="
                font-size: 42px;
                margin-bottom: 12px;
            ">
                📄
            </div>

            <div style="
                font-size: 22px;
                font-weight: 700;
                margin-bottom: 8px;
            ">
                Fiche de match indisponible
            </div>

            <div style="
                font-size: 15px;
                color: #9ca3af;
                line-height: 1.5;
            ">
                Cette fiche n'a pas encore été créée.
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )


@st.dialog("🎫 Feuille de match")
def popup_fiche_manquante():
    """
    Pop-up affiché lorsqu'aucun PNG V7 n'existe encore pour le match.
    """
    contenu_fiche_manquante()


@st.dialog("🎫 Feuille de match", width="large")
def popup_details_match(row):
    """
    Affiche la fiche graphique V7 lorsqu'elle existe.
    Les captures sont recherchées et affichées même si la fiche de composition
    n'existe pas encore.
    """
    lien_tm = row.get("Lien Transfermarkt", "")
    image_path = get_match_sheet_path(lien_tm)

    if image_path:
        st.image(str(image_path), use_container_width=True)
    else:
        contenu_fiche_manquante()

    # --- CAPTURES DU MATCH ---
    captures = get_match_capture_paths(row)

    if captures:
        st.divider()

        titre_capture = "📺 Capture du match" if len(captures) == 1 else "📺 Captures du match"
        st.markdown(
            f"<h4 style='text-align:center; margin: 4px 0 12px 0;'>{titre_capture}</h4>",
            unsafe_allow_html=True
        )

        for capture_path in captures:
            st.image(
                str(capture_path),
                use_container_width=True
            )

    # Lien vers la source Transfermarkt, uniquement lorsque la fiche existe.
    if pd.notna(lien_tm) and str(lien_tm).strip():
        tm_url = str(lien_tm).strip()

        if not tm_url.startswith("http"):
            tm_url = "https://" + tm_url

        st.markdown(
            f"""
            <div style="text-align: center; margin-top: 10px;">
                <a href="{tm_url}" target="_blank" style="
                    display: inline-block;
                    background-color: #001A4D;
                    color: white;
                    padding: 10px 20px;
                    border-radius: 6px;
                    text-decoration: none;
                    font-weight: bold;
                    font-family: sans-serif;
                    border: 1px solid #003399;
                ">
                    🔎 Voir sur Transfermarkt
                </a>
            </div>
            """,
            unsafe_allow_html=True
        )

    return

# ----------------------------------------------

@st.dialog("🧭 Guide & Contenu")
def popup_guide_contenu():
    st.markdown("""
    **Bienvenue dans l'antre du Grenier du Football !** Près de 5000 matchs au chaud : des classiques, des raretés, des “je l’avais oublié celui-là !”. Du foot vintage, numérisé à partir de VHS, aux saisons plus récentes… et on n’a pas fini de fouiller.
    
    **Dans ce catalogue :**
    * 🌍 Des **matchs de clubs** et de **sélections nationales**.
    * 🏆 Les grandes **compétitions internationales** : Coupe du Monde, Euro, Copa America, Jeux Olympiques...
    * ✨ Les **Coupes d'Europe** : Ligue des Champions, Coupe UEFA, Coupe des Coupes...
    * 🥇 Les **grands championnats** : Ligue 1, Serie A, Liga, Premier League...
    * 🕰️ Des matchs **amicaux, historiques et rares**.
    * 🎬 Des **documentaires et émissions d'époque**.
    ---
    ### 🛠️ Mode d'emploi : Comment fouiller les archives ?
    
    Pour explorer ce catalogue massif, deux affichages s'offrent à vous (sélectionnables juste au-dessus des listes de matchs) :
    
    * 📊 **Le Tableau classique :** Idéal pour une recherche rapide. C'est une vue condensée qui vous permet de trier facilement les colonnes (par année, compétition, etc.).
    * 📇 **Les Fiches détaillées :** La vue parfaite pour les puristes ! Plongez dans les détails de chaque match de manière beaucoup plus visuelle et aérée.
    
    💡 **L'astuce secrète :** Dans la vue "Fiches détaillées", **les petites étiquettes des clubs et compétitions sont interactives !** Cliquez simplement sur "Marseille" ou "Coupe du Monde" sur une fiche, et le site filtrera instantanément tout l'historique de cette équipe ou de ce tournoi. Bonne fouille !
    """)

@st.dialog("💾 Formats & Organisation")
def popup_formats():
    st.markdown("### 🗂️ Données répertoriées")
    st.markdown("""
    * #️⃣ Numéro du match dans le grenier
    * 🗓️ Date et saison du match
    * 🏆 Compétition et phase
    * 🏟️ Lieu et stade
    * 📺 Diffuseur d'origine (TF1, Canal+, etc.)
    * 🎙️ Langue des commentaires
    * 📼 Qualité (DVD, MP4,...)
        """)
    st.divider()
    st.markdown("### 📼 Formats disponibles")
    st.markdown("""
    * 💻 **Numérique :** formats courants (.mp4, .avi, .mkv) – parfaits pour ordinateur, tablette ou TV.
    * 💿 **DVD :** fichiers .VOB stockés sur disque dur.
    * 📼 **VHS :** pour les puristes, quelques exemplaires disponibles au format original.
    """)

@st.dialog("💶 Tarifs & Offres")
def popup_tarifs():
    st.markdown("### 💰 Grille Tarifaire")
    st.markdown("""
    * 💿 **1 Match au format DVD** = **5 €**
      *(⚠️ Note : Pour les formats DVD, vous recevez les fichiers informatiques originaux (.VOB), il n'y a pas d'envoi de DVD physique)*
    * 💻 **1 Match au format Numérique** (mp4, mkv...) = **3 €**
    * 🎬 **1 Documentaire / Émission** = **2 €**
    """)
    st.divider()
    st.markdown("### 🎁 Offres & Réductions")
    st.markdown("""
    * 🆓 **1 article offert** tous les 10 articles achetés (l'article le moins cher de votre sélection est automatiquement déduit à partir du 11ème).
    * 🩹 **Remise "Archive Imparfaite" (-1 €) :** Si un match présente un défaut lié à l'usure du temps (qualité altérée, fichier incomplet...), une remise de 1€ est automatiquement déduite dans votre panier.
    * 🔄 **Offre cumulable :** 2 offerts pour 20 achetés, 3 pour 30, etc.
    """)

@st.dialog("✉️ Contact & Commandes")
def popup_contact_commandes():
    st.markdown("""
    **Comment valider votre commande ?**
    * 🛒 **Le Panier :** Une fois votre sélection terminée, envoyez simplement le récapitulatif de votre panier par e-mail à **legrenierdufootball@hotmail.com** ou en Message Privé sur Instagram **[@legrenierdufootball](https://www.instagram.com/legrenierdufootball/)**.
    * 💳 **Le Paiement :** À réception de votre message, je vous répondrai avec les instructions pour procéder au paiement sécurisé via **PayPal**.
    * 🚀 **La Livraison :** Dès validation du paiement, vos matchs sont envoyés rapidement et en toute sécurité via des plateformes de téléchargement.
    
    ---
    **Une question spécifique ?** Vous cherchez un match qui n'est pas (encore) dans le catalogue ? N'hésitez pas à m'écrire par e-mail ou via Instagram, je vous répondrai avec plaisir !
    """)

@st.dialog("🤝 Proposer un Échange")
def popup_echanges():
    st.markdown("""
    **Faisons grandir Le Grenier ensemble !** Je suis continuellement à la recherche de nouvelles archives pour sauvegarder le patrimoine footballistique. Si vous possédez vos propres enregistrements sur disques durs, DVD ou VHS, je suis très ouvert aux échanges !
    
    **Comment procéder ?**
    * 🔎 Consultez la section **"Mes Recherches"** dans le menu pour découvrir mes projets prioritaires actuels.
    * 📋 Envoyez-moi votre liste de matchs ou vos propositions par e-mail à **legrenierdufootball@hotmail.com** ou sur Instagram **[@legrenierdufootball](https://www.instagram.com/legrenierdufootball/)**.
    * 🔄 Nous pourrons alors convenir d'un échange équitable de fichiers numériques.
    """)

@st.dialog("📱 Le Grenier sur mobile")
def popup_raccourci_mobile():
    st.markdown("""
    ### Gardez le Grenier à portée de main !
    Vous pouvez ajouter un raccourci de ce site directement sur l'écran d'accueil de votre téléphone. Cela créera une icône pour y accéder en un clic.
    
    🍎 **Sur iPhone (Safari) :**
    1. Appuyez sur l'icône **Partager** (le carré avec une flèche vers le haut, en bas de l'écran).
    2. Faites défiler vers le bas et appuyez sur **Sur l'écran d'accueil**.
    3. Confirmez en appuyant sur **Ajouter**.

    🤖 **Sur Android (Chrome) :**
    1. Appuyez sur les **trois petits points** (en haut à droite).
    2. Appuyez sur **Ajouter à l'écran d'accueil**.
    3. Confirmez en appuyant sur **Ajouter**.
    """)

# ==========================================
# ⚙️ FONCTION MAGIQUE POUR LES NOMS D'ÉQUIPES
# ==========================================
def nettoyer_nom_equipe(nom):
    if pd.isna(nom): return ""
    nom_sans_accents = ''.join(c for c in unicodedata.normalize('NFD', str(nom)) if unicodedata.category(c) != 'Mn')
    nom_propre = re.sub(r'[^a-z0-9]', '', nom_sans_accents.lower())
    return nom_propre

def supprimer_accents(texte):
    if pd.isna(texte): return ""
    return ''.join(c for c in unicodedata.normalize('NFD', str(texte)) if unicodedata.category(c) != 'Mn')

# ==========================================
# 🔍 SCANNER AUTOMATIQUE DE LOGOS
# ==========================================
@st.cache_data
def charger_dictionnaire_logos(dossier_racine="Logos"):
    dict_logos = {}
    if os.path.exists(dossier_racine):
        for root, dirs, files in os.walk(dossier_racine):
            for file in files:
                if file.lower().endswith(('.png', '.jpg', '.jpeg')):
                    nom_equipe = os.path.splitext(file)[0]
                    cle = nettoyer_nom_equipe(nom_equipe)
                    dict_logos[cle] = os.path.join(root, file)
    return dict_logos

DICTIONNAIRE_LOGOS_EQUIPES = charger_dictionnaire_logos("Logos")

MENU_ARBO = {
    "Nations": {
        "Coupe du Monde": {
            "Phase finale": "FILTER_CDM_FINALE",
            "Eliminatoires": "FILTER_CDM_ELIM"
        },
        "Championnat d'Europe": {
            "Phase finale": "FILTER_EURO_FINALE",
            "Eliminatoires": "FILTER_EURO_ELIM"
        },
        "Ligue des Nations": "Ligue des Nations",
        "Copa America": "Copa America",
        "Coupe des Confédérations": "Coupe des Confédérations",
        "Jeux Olympiques": "Jeux Olympiques"
    },
    "Coupes d'Europe": {
        "C1": ["Coupe d'Europe des clubs champions", "Champions League"],
        "C2": ["Coupe des Coupes"],
        "C3": ["Coupe Intertoto", "Coupe UEFA", "Europa League"],
        "C4": ["Europa Conference"],
        "Supercoupe d'Europe": "Supercoupe d'Europe"
    },
    "Championnats & Coupes": {
        "Tournois internationaux clubs": {
            "Coupe Intercontinentale": "Coupe intercontinentale",
            "Coupe du Monde des clubs de la FIFA": "Coupe du Monde des clubs de la FIFA",
            "Coupe du Monde des Clubs 2025": "Coupe du Monde des Clubs 2025"
        },
        "Championnat de France": ["Division 1", "Ligue 1", "Division 2", "Ligue 2"],
        "Coupe Nationale": ["Coupe de France", "Coupe de la Ligue", "Trophée des Champions"],
        "Championnats étrangers": {
            "Italie": ["Serie A", "Coppa Italia"],
            "Espagne": ["Liga", "Copa del Rey"],
            "Angleterre": ["Premier League", "FA Cup"],
            "Allemagne": ["Bundesliga"]
        }
    },
    "Amicaux Internationaux": {
        "Amical": ["Amical", "Opel Master Cup"],
        "Tournoi international": ["Tournoi Hassan II", "Kirin Cup"]
    }
}

# 3. Chargement des données MATCHS (BLINDÉ)
@st.cache_data(ttl=600)
def load_data():
    try:
        # Détection intelligente du séparateur (point-virgule ou virgule)
        try:
            df = pd.read_csv("matchs.csv", sep=";", encoding="utf-8-sig", dtype={'Score': str})
            if 'Saison' not in df.columns:
                df = pd.read_csv("matchs.csv", sep=",", encoding="utf-8-sig", dtype={'Score': str})
        except:
            df = pd.read_csv("matchs.csv", sep=",", encoding="utf-8-sig", dtype={'Score': str})

        df.columns = df.columns.str.strip()

        # Sécurisation des vérifications de colonnes
        if 'Saison' in df.columns and 'Compétition' in df.columns:
            df = df.dropna(subset=['Saison', 'Compétition'], how='all')
        
        if 'Domicile' in df.columns: df['Domicile'] = df['Domicile'].fillna("Multiplex / Divers")
        if 'Extérieur' in df.columns: df['Extérieur'] = df['Extérieur'].fillna("-")
        if 'Score' in df.columns: df['Score'] = df['Score'].fillna("-")
        if 'Stade' in df.columns: df['Stade'] = df['Stade'].fillna("Plusieurs stades")
        
        if 'Domicile' in df.columns and 'Extérieur' in df.columns:
            df = df.dropna(subset=['Domicile', 'Extérieur'])
            
        if 'Date' in df.columns:
            dates_numeriques = pd.to_numeric(df['Date'], errors='coerce')
            masque_excel = dates_numeriques.notna()
            dates_converties = pd.to_datetime(dates_numeriques[masque_excel], unit='D', origin='1899-12-30')
            df.loc[masque_excel, 'Date'] = dates_converties.dt.strftime('%d/%m/%Y')
        return df
    except Exception as e:
        st.error(f"Erreur de lecture matchs : {e}")
        return pd.DataFrame()

df = load_data()
colonnes_possibles = ['Match','Saison', 'Compétition', 'Phase', 'Date', 'Horaire', 'Journée', 'Domicile', 'Score', 'Extérieur', 'Buteurs', 'Stade', 'Diffuseur', 'Langue', 'Qualité', 'Commentaires sur fichier']
colonnes_presentes = [c for c in colonnes_possibles if c in df.columns]

# 4. Chargement des données DOCUMENTAIRES (BLINDÉ)
@st.cache_data(ttl=600)
def load_docus():
    try:
        # Détection intelligente du séparateur
        try:
            df_doc = pd.read_csv("docus.csv", sep=";", encoding="utf-8-sig")
            if len(df_doc.columns) < 3:
                df_doc = pd.read_csv("docus.csv", sep=",", encoding="utf-8-sig")
        except:
            df_doc = pd.read_csv("docus.csv", sep=",", encoding="utf-8-sig")
        
        nouvelles_colonnes = {}
        for col in df_doc.columns:
            nom_propre = re.sub(r'[^\w\s-]', '', col).strip()
            if col == '⏳ Durée (min)': nom_propre = 'Durée (min)'
            elif col == '🏟️ Club-sélection': nom_propre = 'Club-sélection'
            elif col == '🎞️ Série-Collection': nom_propre = 'Série-Collection'
            nouvelles_colonnes[col] = nom_propre
            
        df_doc = df_doc.rename(columns=nouvelles_colonnes)
        df_doc = df_doc.fillna("")
        
        if 'Durée (min)' in df_doc.columns:
            df_doc['Durée (min)'] = pd.to_numeric(df_doc['Durée (min)'], errors='coerce').fillna(0).astype(int)
            
        return df_doc
    except Exception as e:
        st.error(f"Erreur de lecture documentaires : {e}")
        return pd.DataFrame()

df_docus = load_docus()

# --- OUTIL : FICHES DE MATCHS ---
def afficher_resultats(df_resultats):
    if df_resultats.empty:
        st.warning("Aucun match trouvé.")
        return
        
    # --- BOUTON TOUT AJOUTER ---
    col_metrique, col_ajout_tout = st.columns([1, 1])
    
    with col_metrique:
        st.metric("Matchs trouvés", len(df_resultats))
        
    with col_ajout_tout:
        st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
        if st.button(f"🛒 Ajouter la totalité des {len(df_resultats)} matchs au panier", use_container_width=True, type="primary"):
            for _, row in df_resultats.iterrows():
                match_dict = {k: ("" if pd.isna(v) else v) for k, v in row.to_dict().items() if k != "Sélection"}
                match_id = f"{match_dict.get('Date', '')}_{match_dict.get('Domicile', '')}_{match_dict.get('Extérieur', '')}"
                in_cart = any(f"{m.get('Date', '')}_{m.get('Domicile', '')}_{m.get('Extérieur', '')}" == match_id for m in st.session_state.panier)
                
                if not in_cart:
                    q = str(match_dict.get('Qualité', '')).lower()
                    match_dict['format_choisi'] = 'DVD' if 'dvd' in q or 'vob' in q else 'Numérique'
                    match_dict['type_produit'] = 'match'
                    st.session_state.panier.append(match_dict)
            st.rerun()
    
    mode = st.radio("Mode d'affichage :", ["📊 Tableau classique", "🃏 Fiches détaillées"], horizontal=True)
    
    if mode == "📊 Tableau classique":
        st.markdown(
            "<p style='color: gray; font-size:14px;'>"
            "☑️ Cochez les matchs dans la première colonne pour les ajouter au panier. "
            "Le bouton <b>🎫 Infos</b> permet d’ouvrir directement la feuille de match "
            "et, lorsqu’elle existe, la capture vidéo associée."
            "</p>",
            unsafe_allow_html=True
        )

        bouton_placeholder = st.empty()

        # On repart d'un ordre de lignes propre afin que le clic dans la colonne
        # "Infos match" corresponde exactement à la bonne ligne de df_resultats.
        df_resultats_table = df_resultats.reset_index(drop=True)
        df_display = df_resultats_table[colonnes_presentes].copy()
        df_display.insert(0, "Sélection", False)

        # Streamlit récent : vraie colonne avec bouton cliquable.
        # Un fallback en case à cocher est conservé pour éviter de casser le site
        # si l'environnement Streamlit est momentanément plus ancien.
        button_column_disponible = hasattr(st.column_config, "ButtonColumn")

        # Clé stable et spécifique au tableau actuellement affiché.
        contexte_table = (
            f"{st.session_state.get('page', 'page')}_"
            f"{len(df_resultats_table)}_"
            f"{str(df_resultats_table.iloc[0].get('Date', '')) if len(df_resultats_table) else 'vide'}_"
            f"{str(df_resultats_table.iloc[-1].get('Date', '')) if len(df_resultats_table) else 'vide'}"
        )
        contexte_table = re.sub(r"[^a-zA-Z0-9_]+", "_", contexte_table)
        info_click_key = f"info_match_click_{contexte_table}"

        if button_column_disponible:
            df_display.insert(1, "Infos match", "🎫 Infos")
            config_infos = st.column_config.ButtonColumn(
                "Infos match",
                width="small",
                help="Ouvrir la feuille de match et les captures disponibles",
                type="secondary",
                key=info_click_key,
            )
        else:
            df_display.insert(1, "Infos match", False)
            config_infos = st.column_config.CheckboxColumn(
                "🎫 Infos",
                default=False,
                help="Ouvrir la feuille de match et les captures disponibles",
            )

        edited_df = st.data_editor(
            df_display,
            column_config={
                "Sélection": st.column_config.CheckboxColumn(
                    "🛒 Ajouter",
                    default=False,
                    width="small",
                ),
                "Infos match": config_infos,
            },
            disabled=colonnes_presentes,
            hide_index=True,
            use_container_width=True,
            height=400
        )

        # --- OUVERTURE DU POP-UP DEPUIS LE TABLEAU CLASSIQUE ---
        ligne_infos = None

        if button_column_disponible:
            click_infos = st.session_state.get(info_click_key)
            if click_infos is not None:
                try:
                    position = int(click_infos["row"])
                    if 0 <= position < len(df_resultats_table):
                        ligne_infos = df_resultats_table.iloc[position]
                except (TypeError, ValueError, KeyError, IndexError):
                    ligne_infos = None
        else:
            # Fallback pour une ancienne version de Streamlit :
            # la première case "Infos" cochée ouvre le même pop-up.
            lignes_infos = edited_df[edited_df["Infos match"] == True]
            if not lignes_infos.empty:
                try:
                    position = int(lignes_infos.index[0])
                    if 0 <= position < len(df_resultats_table):
                        ligne_infos = df_resultats_table.iloc[position]
                except (TypeError, ValueError, IndexError):
                    ligne_infos = None

        if ligne_infos is not None:
            popup_details_match(ligne_infos)

        selected_rows = edited_df[edited_df["Sélection"] == True]

        if len(selected_rows) > 0:
            with bouton_placeholder:
                if st.button(
                    f"🛒 Ajouter les {len(selected_rows)} match(s) sélectionné(s) au panier",
                    type="primary",
                    use_container_width=True
                ):
                    for _, row in selected_rows.iterrows():
                        match_dict = {
                            k: ("" if pd.isna(v) else v)
                            for k, v in row.to_dict().items()
                            if k not in {"Sélection", "Infos match"}
                        }
                        match_id = f"{match_dict.get('Date', '')}_{match_dict.get('Domicile', '')}_{match_dict.get('Extérieur', '')}"
                        in_cart = any(
                            f"{m.get('Date', '')}_{m.get('Domicile', '')}_{m.get('Extérieur', '')}" == match_id
                            for m in st.session_state.panier
                        )

                        if not in_cart:
                            q = str(match_dict.get('Qualité', '')).lower()
                            match_dict['format_choisi'] = 'DVD' if 'dvd' in q or 'vob' in q else 'Numérique'
                            match_dict['type_produit'] = 'match'
                            st.session_state.panier.append(match_dict)

                    st.rerun()

    else:
        st.write("---")
        cols = st.columns(2)
        
        jours_fr = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
        mois_fr = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

        for i, (index, row) in enumerate(df_resultats.iterrows()):
            with cols[i % 2]:
                with st.container(border=True):
                    
                    date_brute = row.get('Date', '')
                    date_formatee = date_brute
                    if pd.notna(date_brute) and date_brute:
                        try:
                            dt = datetime.strptime(date_brute, "%d/%m/%Y")
                            date_formatee = f"{jours_fr[dt.weekday()]} {dt.day} {mois_fr[dt.month - 1]} {dt.year}"
                        except ValueError:
                            pass

                    horaire = row.get('Horaire', '')
                    horaire_str = f" à {horaire}" if pd.notna(horaire) and str(horaire).strip() not in ['', '-', 'nan'] else ""

                    stade = row.get('Stade', 'Stade inconnu')
                    if pd.isna(stade) or not str(stade).strip(): stade = "Stade inconnu"
                    val_phase = str(row.get('Phase', '')).strip() if pd.notna(row.get('Phase')) else ""
                    comp_name = str(row.get('Compétition', '')).strip()
                    
                    stade_str = stade
                    if val_phase: stade_str += f" - {val_phase}"
                    
                    st.caption(f"🗓️ {date_formatee.capitalize()}{horaire_str} | 🏟️ {stade_str}")
                    
                    if comp_name:
                        if st.button(f"🏆 {comp_name}", key=f"btn_comp_{index}_{i}", use_container_width=True):
                            st.session_state.recherche_comp_cible = comp_name
                            st.session_state.page = 'recherche_avancee'
                            st.rerun()
                    
                    dom = row.get('Domicile', '')
                    ext = row.get('Extérieur', '')
                    score = row.get('Score', '-')
                    
                    logo_dom = DICTIONNAIRE_LOGOS_EQUIPES.get(nettoyer_nom_equipe(dom))
                    logo_ext = DICTIONNAIRE_LOGOS_EQUIPES.get(nettoyer_nom_equipe(ext))
                    
                    c_dom, c_score, c_ext = st.columns([1, 1, 1])
                    
                    with c_dom:
                        if logo_dom and os.path.exists(logo_dom):
                            try:
                                with open(logo_dom, "rb") as image_file:
                                    img_b64 = base64.b64encode(image_file.read()).decode()
                                html_dom = f"<div style='text-align:center;'><img src='data:image/png;base64,{img_b64}' style='width:60px; margin-bottom:5px;'></div>"
                                st.markdown(html_dom, unsafe_allow_html=True)
                            except Exception: pass
                        if st.button(dom, key=f"btn_dom_{index}_{i}", use_container_width=True):
                            st.session_state.recherche_equipe_cible = dom
                            st.session_state.page = 'recherche_equipe'
                            st.rerun()
                        
                    with c_score:
                        st.markdown(f"<h2 style='text-align: center; margin-top: 15px;'>{score}</h2>", unsafe_allow_html=True)
                        
                    with c_ext:
                        if logo_ext and os.path.exists(logo_ext):
                            try:
                                with open(logo_ext, "rb") as image_file:
                                    img_b64 = base64.b64encode(image_file.read()).decode()
                                html_ext = f"<div style='text-align:center;'><img src='data:image/png;base64,{img_b64}' style='width:60px; margin-bottom:5px;'></div>"
                                st.markdown(html_ext, unsafe_allow_html=True)
                            except Exception: pass
                        if st.button(ext, key=f"btn_ext_{index}_{i}", use_container_width=True):
                            st.session_state.recherche_equipe_cible = ext
                            st.session_state.page = 'recherche_equipe'
                            st.rerun()

                    buteurs = row.get('Buteurs', '')
                    if pd.notna(buteurs) and str(buteurs).strip() not in ['', '-', 'nan']:
                        st.markdown(f"""
                            <div style='text-align: center; background-color: #1e1e24; border-radius: 8px; padding: 6px 12px; margin: 10px 0; border: 0.5px solid #2d2d34;'>
                                <span style='font-size: 13px; color: #e2e8f0; font-style: italic;'>⚽ {buteurs}</span>
                            </div>
                        """, unsafe_allow_html=True)
                    
                    diffuseur = row.get('Diffuseur', '')
                    qualite = row.get('Qualité', '')
                    has_diff = pd.notna(diffuseur) and str(diffuseur).strip() != ""
                    has_qual = pd.notna(qualite) and str(qualite).strip() != ""
                    
                    if has_diff or has_qual:
                        html_footer = "<div style='text-align: center; margin-top:12px; border-top: 0.5px solid #444; padding-top:8px;'>"
                        if has_diff:
                            html_footer += f"<span style='background-color:#1E3A8A; color:white; padding: 4px 10px; border-radius: 12px; font-size:12px; margin-right:8px; font-weight:500;'>📺 {diffuseur}</span>"
                        if has_qual:
                            couleur_q = "#8B5A2B" if "dvd" in qualite.lower() or "vob" in qualite.lower() else "#4B5563"
                            html_footer += f"<span style='background-color:{couleur_q}; color:white; padding: 4px 10px; border-radius: 12px; font-size:12px; font-weight:500;'>💾 {qualite}</span>"
                        html_footer += "</div>"
                        st.markdown(html_footer, unsafe_allow_html=True)
                        
                    st.write("") 
                    
                    # --- NOUVELLE LOGIQUE DES BOUTONS (DÉTAILS + PANIER) ---
                    lien_tm = row.get('Lien Transfermarkt', '')
                    match_id = f"{date_brute}_{dom}_{ext}"
                    in_cart = any(f"{m.get('Date', '')}_{m.get('Domicile', '')}_{m.get('Extérieur', '')}" == match_id for m in st.session_state.panier)
                    
                    col_btn_info, col_btn_cart = st.columns(2)
                    
                    with col_btn_info:
                        if st.button("🎫 Feuille de match", key=f"info_{index}_{i}", use_container_width=True):
                            popup_details_match(row)
                            
                    with col_btn_cart:
                        if in_cart:
                            if st.button("✅ Ajouté", key=f"cart_{index}_{i}", use_container_width=True):
                                st.session_state.panier = [m for m in st.session_state.panier if f"{m.get('Date', '')}_{m.get('Domicile', '')}_{m.get('Extérieur', '')}" != match_id]
                                st.rerun()
                        else:
                            if st.button("🛒 Ajouter", key=f"cart_{index}_{i}", type="primary", use_container_width=True):
                                match_dict = {k: ("" if pd.isna(v) else v) for k, v in row.to_dict().items()}
                                q = str(match_dict.get('Qualité', '')).lower()
                                if 'dvd' in q or 'vob' in q:
                                    match_dict['format_choisi'] = 'DVD'
                                else:
                                    match_dict['format_choisi'] = 'Numérique'
                                match_dict['type_produit'] = 'match'
                                    
                                st.session_state.panier.append(match_dict)
                                st.rerun()

# ==========================================
# 🧭 BARRE LATÉRALE PERSISTANTE
# ==========================================
with st.sidebar:
    st.markdown("<h2 style='text-align: center;'>📺 Menu Rapide</h2>", unsafe_allow_html=True)
    st.write("")
    
    if st.button("🏠 Accueil", use_container_width=True):
        go_home()
        st.rerun()
                
    if st.button("❓ F.A.Q & Infos", use_container_width=True):
        st.session_state.page = 'faq'
        st.rerun()

    if st.button("📱 Le Grenier sur mobile", use_container_width=True):
        popup_raccourci_mobile() 

    st.markdown("""
        <a href="https://www.instagram.com/legrenierdufootball/" target="_blank" style="
            display: flex;
            align-items: center;
            justify-content: center;
            background-color: transparent;
            border: 1px solid #555;
            border-radius: 8px;
            color: #fafafa;
            padding: 10px;
            text-decoration: none;
            font-size: 15px;
            font-weight: 500;
            margin-bottom: 10px;
            transition: 0.2s;
        " onmouseover="this.style.borderColor='#E1306C'; this.style.color='#E1306C';" onmouseout="this.style.borderColor='#555'; this.style.color='#fafafa';">
            <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right: 8px;">
                <rect x="2" y="2" width="20" height="20" rx="5" ry="5"></rect>
                <path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z"></path>
                <line x1="17.5" y1="6.5" x2="17.51" y2="6.5"></line>
            </svg>
            Rejoignez le Grenier
        </a>
    """, unsafe_allow_html=True)
        
    st.divider()
                      
    nb_articles = len(st.session_state.panier)
    
    if nb_articles > 0:
        if st.button(f"🛒 Mon Panier ({nb_articles})", use_container_width=True, type="primary"):
            st.session_state.page = 'panier'
            st.rerun()
    else:
        if st.button("🛒 Mon Panier (0)", use_container_width=True):
            st.session_state.page = 'panier'
            st.rerun()
            
    reste = nb_articles % 11
    
    if nb_articles == 0:
        msg_jauge = "🎁 1 article offert tous les 10 achetés !"
        val_jauge = 0.0
    elif reste == 0:
        nb_gratuits = nb_articles // 11
        pluriel = "s" if nb_gratuits > 1 else ""
        msg_jauge = f"🎉 {nb_gratuits} article{pluriel} offert{pluriel} ! (Encore 11 pour le prochain)"
        val_jauge = 1.0
    elif reste == 10:
        msg_jauge = "🚨 Plus qu'un article pour débloquer votre cadeau !"
        val_jauge = reste / 11.0
    else:
        manquant = 11 - reste
        msg_jauge = f"🔥 Plus que {manquant} articles pour en avoir 1 offert !"
        val_jauge = reste / 11.0

    st.markdown(f"<p style='text-align: center; font-size: 13px; color: #d97706; margin-bottom: 5px; font-weight: 600;'>{msg_jauge}</p>", unsafe_allow_html=True)
    st.progress(val_jauge)
            
    st.divider()
    st.markdown("""
    <h3 style='margin-bottom: -10px;'>📂 Catégories</h3>
    
    <style>
    div.element-container:has(.css-nations) + div.element-container button {
        background-color: #b8860b !important; border-color: #b8860b !important;
    }
    div.element-container:has(.css-nations) + div.element-container button:hover {
        background-color: #8b6508 !important; border-color: #8b6508 !important;
    }
    div.element-container:has(.css-nations) + div.element-container button p { color: white !important; font-weight: 500;}

    div.element-container:has(.css-europe) + div.element-container button {
        background-color: #1a2b4c !important; border-color: #1a2b4c !important;
    }
    div.element-container:has(.css-europe) + div.element-container button:hover {
        background-color: #101a2e !important; border-color: #101a2e !important;
    }
    div.element-container:has(.css-europe) + div.element-container button p { color: white !important; font-weight: 500;}

    div.element-container:has(.css-champ) + div.element-container button {
        background-color: #722f37 !important; border-color: #722f37 !important;
    }
    div.element-container:has(.css-champ) + div.element-container button:hover {
        background-color: #4a1e23 !important; border-color: #4a1e23 !important;
    }
    div.element-container:has(.css-champ) + div.element-container button p { color: white !important; font-weight: 500;}

    div.element-container:has(.css-amicaux) + div.element-container button {
        background-color: #5b7c6c !important; border-color: #5b7c6c !important;
    }
    div.element-container:has(.css-amicaux) + div.element-container button:hover {
        background-color: #435b4f !important; border-color: #435b4f !important;
    }
    div.element-container:has(.css-amicaux) + div.element-container button p { color: white !important; font-weight: 500;}
    </style>
    """, unsafe_allow_html=True)

    st.markdown('<div class="css-nations" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
    if st.button("🌍 Nations (Mondial, Euro...)", use_container_width=True):
        st.session_state.page = 'arborescence'
        st.session_state.chemin = ['Nations']
        st.rerun()
        
    st.markdown('<div class="css-europe" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
    if st.button("🏆 Coupes d'Europe (LDC...)", use_container_width=True):
        st.session_state.page = 'arborescence'
        st.session_state.chemin = ["Coupes d'Europe"]
        st.rerun()
        
    st.markdown('<div class="css-champ" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
    if st.button("🏟️ Championnats & Coupes", use_container_width=True):
        st.session_state.page = 'arborescence'
        st.session_state.chemin = ['Championnats & Coupes']
        st.rerun()
        
    st.markdown('<div class="css-amicaux" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
    if st.button("🤝 Amicaux Internationaux", use_container_width=True):
        st.session_state.page = 'arborescence'
        st.session_state.chemin = ['Amicaux Internationaux']
        st.rerun()
        
    st.divider()
    st.markdown("### 📼 Vidéothèque")
    if st.button("🎞️ Docus & Émissions", use_container_width=True):
        st.session_state.page = 'documentaires'
        st.rerun()

    st.divider()
    st.markdown("### 🌟 Nouveautés")
    if st.button("✨ Archives Dépoussiérées", use_container_width=True):
        st.session_state.page = 'pepites'
        st.rerun()
    if st.button("⭐ Ma sélection personnelle", use_container_width=True):
        st.session_state.page = 'selection_personnelle'
        st.rerun()
        
    st.divider()
    st.markdown("### 🤝 Échanges & Requêtes")
    if st.button("🔎 Mes Recherches", use_container_width=True):
        st.session_state.page = 'mes_recherches'
        st.rerun()
        
    st.divider()
    st.markdown("### 🔍 Outils")
    if st.button("📖 Catalogue Complet", use_container_width=True):
        st.session_state.page = 'catalogue'
        st.rerun()
    if st.button("📊 Statistiques", use_container_width=True):
        st.session_state.page = 'statistiques'
        st.rerun()
    if st.button("🛡️ Par Équipe", use_container_width=True):
        st.session_state.page = 'recherche_equipe'
        st.rerun()
    if st.button("⚔️ Face-à-Face", use_container_width=True):
        st.session_state.page = 'face_a_face'
        st.rerun()
    if st.button("🕵️ Recherche Avancée", use_container_width=True):
        st.session_state.page = 'recherche_avancee'
        st.rerun()

# ==========================================
# PAGE : ACCUEIL
# ==========================================
if st.session_state.page == 'accueil':

    st.markdown("""
    <style>
    @media (max-width: 768px) {
        h1 { 
            flex-direction: column !important; 
            gap: 10px; 
        }
        h1 img { 
            width: 80px !important; 
            margin-right: 0 !important; 
        }
        h1 span { 
            font-size: 26px !important; 
            text-align: center; 
            white-space: normal !important;
        }
        div[style*="max-width: 850px"] { 
            font-size: 14px !important; 
            padding: 0 10px; 
        }
        div[data-testid="stVerticalBlock"] > div:has(button) {
            padding-bottom: 0px !important;
        }
    }
    </style>
    """, unsafe_allow_html=True)
    
    if logo_b64:
        logo_html = f"<img src='data:image/png;base64,{logo_b64}' style='width: 120px; vertical-align: middle; margin-right: 0px; border-radius: 80%;'>"
    else:
        logo_html = "⚽ "

    st.markdown(f"""
        <div style='text-align: center; margin-bottom: 10px;'>
            <h1 style='margin-bottom: 0px; display: flex; align-items: center; justify-content: center; line-height: 1;'>
                {logo_html}
                <span>Le Grenier du Football</span>
            </h1>
            <div style='max-width: 850px; margin: 0 auto; line-height: 1.6; font-size: 16px; color: #fafafa; margin-top: 15px;'>
                Découvrez un grand choix d'<b>archives de matchs de football rétro</b>. Explorez un catalogue interactif de près de <b>5000 matchs classiques</b>, numérisés à partir de véritables <b>cassettes VHS et DVD</b>.<br><br>
                Revivez en vidéo les rencontres historiques de la <i>Coupe du Monde</i>, de la <i>Ligue des Champions</i> et des grands championnats européens. De l'Équipe de France aux clubs de légende, l'Histoire du foot est ici.<br><br>
                <b>Téléchargez vos matchs vintage préférés, complétez votre collection, ou proposez vos propres vidéos pour un échange entre passionnés.</b>
            </div>
        </div>
    """, unsafe_allow_html=True)
    
    
    st.write("---")

    # --- BANNIÈRE D'ACCUEIL, SOUS LE TEXTE DE PRÉSENTATION ---
    banniere_accueil = BASE_DIR / "banniere_accueil.png"
    if banniere_accueil.is_file():
        st.image(str(banniere_accueil), use_container_width=True)

    st.write("")

    # --- 🔍 BARRE DE RECHERCHE RAPIDE MISE À JOUR (SANS ACCENTS) ---
    recherche_rapide = st.text_input("🔍 Recherche Rapide (Matchs)", placeholder="Tapez une équipe, une compétition, un joueur, une année, un stade...")
    if recherche_rapide:
        recherche_norm = supprimer_accents(recherche_rapide).lower()
        
        def mask_sans_accents(colonne):
            return df[colonne].astype(str).apply(supprimer_accents).str.lower().str.contains(recherche_norm, na=False)

        mask = (
            mask_sans_accents('Domicile') |
            mask_sans_accents('Extérieur') |
            mask_sans_accents('Compétition')
        )
        for col in ['Phase', 'Stade', 'Saison', 'Date', 'Buteurs', 'Horaire']:
            if col in df.columns:
                mask = mask | mask_sans_accents(col)
                
        df_trouve = df[mask]
        st.write(f"**Résultats trouvés pour :** '{recherche_rapide}'")
        afficher_resultats(df_trouve)
        st.write("---")
    # ---------------------------------------------------------------------

    st.markdown("""
    <style>
    div[data-testid="stHorizontalBlock"] > div:nth-child(4) button {
        background-color: #2e7d32 !important; border-color: #2e7d32 !important; transition: all 0.3s ease;
    }
    div[data-testid="stHorizontalBlock"] > div:nth-child(4) button p { color: #ffffff !important; font-weight: 600 !important; }
    div[data-testid="stHorizontalBlock"] > div:nth-child(4) button:hover {
        background-color: #1b5e20 !important; border-color: #1b5e20 !important; transform: scale(1.02);
    }
    div[data-testid="stHorizontalBlock"] > div:nth-child(5) button {
        background-color: #1565c0 !important; border-color: #1565c0 !important; transition: all 0.3s ease;
    }
    div[data-testid="stHorizontalBlock"] > div:nth-child(5) button p { color: #ffffff !important; font-weight: 600 !important; }
    div[data-testid="stHorizontalBlock"] > div:nth-child(5) button:hover {
        background-color: #0d47a1 !important; border-color: #0d47a1 !important; transform: scale(1.02);
    }
    </style>
    """, unsafe_allow_html=True)

    col_btn1, col_btn2, col_btn3, col_btn4, col_btn5 = st.columns(5)
    with col_btn1:
        if st.button("🧭 Guide & Contenu", use_container_width=True): popup_guide_contenu()
    with col_btn2:
        if st.button("💾 Formats", use_container_width=True): popup_formats()
    with col_btn3:
        if st.button("💶 Tarifs", use_container_width=True): popup_tarifs()
    with col_btn4:
        if st.button("✉️ Commandes", use_container_width=True): popup_contact_commandes()
    with col_btn5:
        if st.button("🤝 Échanges", use_container_width=True): popup_echanges()
            
    st.write("---")
    
    # Autres collections en vente sur la page d'accueil
    st.markdown("""
    <style>
    .lgf-collections {display:flex;flex-wrap:wrap;gap:1rem}
    .lgf-collections article {flex:1 1 270px;min-width:0;padding:1rem;border:1px solid #bca262;border-radius:12px;background:#1a1d23;color:#fafafa}
    .lgf-collections article h4 {padding:0 0 .45rem;color:#efd292;font-size:1.12rem}
    .lgf-contacts {display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:.65rem;margin-top:1rem}
    .lgf-contacts a {display:inline-block;padding:.55rem 1rem;border-radius:8px;background:#efd292;color:#191919!important;font-weight:600;text-decoration:none}
    .lgf-contacts a:hover,.lgf-contacts a:focus-visible {background:#ffe5ac;text-decoration:underline}
    </style>
    <h3>Dans les autres cartons du Grenier…</h3>
    <div class="lgf-collections">
    <article><h4>📺 Archives vidéo multisports</h4>
    Autre que le football, de nombreuses vidéos de rugby, de cyclisme, d’athlétisme, de Jeux olympiques et d’autres disciplines sont disponibles. Vous pouvez demander les listes.</article>
    <article><h4>📰 Anciens numéros de L’Équipe</h4>
    Vous pouvez aussi retrouver d'anciens numéros du journal <em>L’Équipe</em>. Demandez le catalogue pour consulter les dates disponibles et les tarifs.</article>
    </div>
    <div class="lgf-contacts">
    <span>Pour en savoir plus, rendez-vous sur Instagram ou e-mail.</span>
    <a href="https://www.instagram.com/legrenierdufootball/" target="_blank" rel="noopener noreferrer">Instagram</a>
    <a href="mailto:legrenierdufootball@hotmail.com">E-mail</a>
    </div>
    """, unsafe_allow_html=True)
    st.write("---")

    with st.container(border=True):
        c_txt, c_btn = st.columns([3, 1])
        with c_txt:
            st.markdown("<h4 style='margin-top:0px; margin-bottom:5px;'>🚨 Vous possédez vos propres archives ?</h4>", unsafe_allow_html=True)
            st.markdown("Je suis constamment à la recherche de nouveaux matchs pour compléter le Grenier. Découvrez ma liste de recherches et proposons-nous des échanges !")
        with c_btn:
            st.write("") 
            if st.button("🔎 Voir mes recherches", use_container_width=True, type="primary"):
                st.session_state.page = 'mes_recherches'
                st.rerun()
                
    st.write("---")
    
    st.markdown("### 📂 Explorer le Grenier")
    
    col_cat1, col_cat2 = st.columns(2)
    with col_cat1:
        st.markdown('<div class="css-nations" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
        if st.button("🌍 Nations (Mondial, Euro...)", use_container_width=True, key="btn_acc_nat"):
            st.session_state.page = 'arborescence'
            st.session_state.chemin = ['Nations']
            st.rerun()
            
        st.markdown('<div class="css-europe" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
        if st.button("🏆 Coupes d'Europe (LDC...)", use_container_width=True, key="btn_acc_eur"):
            st.session_state.page = 'arborescence'
            st.session_state.chemin = ["Coupes d'Europe"]
            st.rerun()

    with col_cat2:
        st.markdown('<div class="css-champ" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
        if st.button("🏟️ Championnats & Coupes", use_container_width=True, key="btn_acc_champ"):
            st.session_state.page = 'arborescence'
            st.session_state.chemin = ['Championnats & Coupes']
            st.rerun()
            
        st.markdown('<div class="css-amicaux" style="margin-bottom: -15px;"></div>', unsafe_allow_html=True)
        if st.button("🤝 Amicaux Internationaux", use_container_width=True, key="btn_acc_ami"):
            st.session_state.page = 'arborescence'
            st.session_state.chemin = ['Amicaux Internationaux']
            st.rerun()

    st.write("---")

    col_cat, col_eph = st.columns(2)
    with col_cat:
        st.markdown("### 📖 Tout voir d'un coup")
        st.markdown("<p style='color: gray;'>Vous préférez flâner ? Affichez la liste complète de tous les matchs disponibles.</p>", unsafe_allow_html=True)
        if st.button("Afficher le Catalogue Complet", use_container_width=True):
            st.session_state.page = 'catalogue'
            st.rerun()
            
    with col_eph:
        st.markdown("### 📅 L'Éphéméride")
        aujourdhui = datetime.now()
        mois_francais = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
        date_affichee = f"{aujourdhui.day} {mois_francais[aujourdhui.month - 1]}"
        
        nb_matchs_jour = 0
        if 'Date' in df.columns:
            motif_date = r'^0?' + str(aujourdhui.day) + r'/0?' + str(aujourdhui.month) + r'/'
            nb_matchs_jour = len(df[df['Date'].astype(str).str.contains(motif_date, na=False, regex=True)])

        if nb_matchs_jour > 0:
            st.success(f"🔥 **{nb_matchs_jour} matchs** se sont joués un {date_affichee} !")
            if st.button("Voir les matchs du jour", use_container_width=True):
                st.session_state.page = 'ephemeride'
                st.rerun()
        else:
            st.info(f"Que s'est-il passé un {date_affichee} ?")
            if st.button("Chercher autre date", use_container_width=True):
                st.session_state.page = 'recherche_date'
                st.rerun()

    st.write("---")
    
    with st.container(border=True):
        st.markdown("<h3 style='text-align: center; color: #d97706; margin-bottom: 5px;'>🏟️ Le Graal est peut-être au fond du Grenier...</h3>", unsafe_allow_html=True)
        
        st.markdown("""
        <p style='text-align: center; font-style: italic; color: #a1a1aa; font-size: 16px;'>
        « Tu te souviens de ce match précis ? Celui de ton enfance, avec les maillots trop larges, les pubs Kodak et la prise d'antenne TF1 à la descente du bus ? »
        </p>
        <p style='text-align: center; font-size: 15px;'>
        On fouille les archives 24h/24 pour exhumer des trésors. Si le match que tu cherches n'est pas encore dans le catalogue, ne le laisse pas s'échapper une deuxième fois. Laisse ton contact et je te préviendrai personnellement. <b>Zéro spam, promis.</b>
        </p>
        """, unsafe_allow_html=True)
        
        st.write("") 
        
        col_form1, col_form2 = st.columns(2)
        with col_form1:
            email_alerte = st.text_input("✉️ Ton Email :", placeholder="Le maillot au fond du sac...")
        with col_form2:
            match_alerte = st.text_input("📼 Le match que tu cherches :", placeholder="Ex : Nantes-Juventus 96, un vieux derby...")
            
        st.write("")
        
        if st.button("🚨 ALERTE-MOI DÈS QU'IL SORT DU GRENIER", use_container_width=True, type="primary"):
            if email_alerte and match_alerte:
                try:
                    sujet = "🚨 ALERTE GRAAL : Nouvelle recherche sur le site"
                    corps = f"Salut l'Archiviste,\n\nUn collectionneur cherche une pépite :\n\n- E-mail du contact : {email_alerte}\n- Match recherché : {match_alerte}\n\nÀ toi de jouer !"

                    msg = MIMEText(corps)
                    msg['Subject'] = sujet
                    msg['From'] = st.secrets["email_archiviste"]
                    msg['To'] = st.secrets["email_reception"]

                    with smtplib.SMTP_SSL('smtp.gmail.com', 465) as serveur:
                        serveur.login(st.secrets["email_archiviste"], st.secrets["mdp_archiviste"])
                        serveur.send_message(msg)

                    st.success("✅ C'est bien noté ! Je pars fouiller les cartons. Tu seras le premier prévenu dès que je mets la main dessus !")
                    st.balloons()

                except Exception as e:
                    st.error(f"⚠️ Oups, une erreur s'est produite lors de l'envoi de l'alerte. Veuillez me contacter directement sur legrenierdufootball@hotmail.com.")
            else:
                st.warning("⚠️ Oups, n'oublie pas de remplir ton e-mail et le match que tu cherches pour que je puisse te recontacter !")

# ==========================================
# PAGE : LE PANIER MAGIQUE (PRIX & CHOIX)
# ==========================================
elif st.session_state.page == 'panier':
    st.header("🛒 Mon Panier")
    
    if len(st.session_state.panier) == 0:
        st.info("Votre panier est vide pour le moment. Naviguez dans le catalogue pour ajouter des matchs ou des documentaires !")
        if st.button("Retourner à l'accueil"):
            st.session_state.page = 'accueil' 
            st.rerun()
    else:
        st.markdown(f"**Vous avez sélectionné {len(st.session_state.panier)} article(s).**")
        st.write("---")
        
        total_prix_base = 0
        total_remise_defauts = 0
        liste_prix = []
        items_a_supprimer = []
        
        for i, article in enumerate(st.session_state.panier):
            col_info, col_fmt, col_btn = st.columns([5, 2, 1])
            
            is_doc = article.get('type_produit') == 'documentaire'
            
            if is_doc:
                titre = article.get('Titre', '')
                annee = article.get('Année', '')
                titre_affiche = f"{titre} ({int(float(annee))})" if annee and str(annee).strip() != "" else titre
                
                with col_info:
                    st.markdown(f"🎬 **{titre_affiche}**<br><span style='color: gray; font-size: 14px;'>🏷️ Documentaire / Émission</span>", unsafe_allow_html=True)
                
                with col_fmt:
                    st.markdown(f"<div style='margin-top: 15px; font-weight: 500; font-size: 15px;'>💻 Numérique (2€)</div>", unsafe_allow_html=True)
                    
                with col_btn:
                    st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)
                    if st.button("❌ Retirer", key=f"del_cart_{i}"):
                        items_a_supprimer.append(i)
                
                prix_final = 2
                total_prix_base += 2
                liste_prix.append(prix_final)
                
            else:
                # Logique Matchs existante
                date_m = article.get('Date', '?')
                comp_m = article.get('Compétition', '?')
                dom_m = article.get('Domicile', '')
                ext_m = article.get('Extérieur', '')
                
                qual_m = str(article.get('Qualité', '')).lower()
                has_dvd = 'dvd' in qual_m or 'vob' in qual_m
                has_num = any(ext in qual_m for ext in ['mp4', 'mkv', 'avi', 'ts', 'numérique', 'mpeg', 'wmv', 'divx'])
                
                if not has_dvd and not has_num:
                    has_num = True
                
                commentaire = str(article.get('Commentaires sur fichier', '')).strip()
                a_defaut = bool(commentaire and commentaire.lower() not in ['nan', 'none', ''])
                
                with col_info:
                    st.markdown(f"🗓️ **{date_m}** | 🏆 {comp_m}<br>⚔️ **{dom_m} - {ext_m}**", unsafe_allow_html=True)
                    if a_defaut:
                        st.markdown(f"<span style='color: #d97706; font-size: 13px;'>🩹 <i>Archive imparfaite : {commentaire}</i></span>", unsafe_allow_html=True)
                
                with col_fmt:
                    p_dvd = 4 if a_defaut else 5
                    p_num = 2 if a_defaut else 3
                    lbl_dvd = f"💿 DVD ({p_dvd}€ au lieu de 5€)" if a_defaut else "💿 DVD (5€)"
                    lbl_num = f"💻 Numérique ({p_num}€ au lieu de 3€)" if a_defaut else "💻 Numérique (3€)"

                    if has_dvd and has_num:
                        idx_actuel = 0 if article.get('format_choisi') == 'DVD' else 1
                        choix_fmt = st.selectbox("Format :", [lbl_dvd, lbl_num], key=f"fmt_sel_{i}", index=idx_actuel)
                        article['format_choisi'] = 'DVD' if 'DVD' in choix_fmt else 'Numérique'
                    elif has_dvd and not has_num:
                        st.markdown(f"<div style='margin-top: 30px; font-weight: 500; font-size: 15px;'>{lbl_dvd}</div>", unsafe_allow_html=True)
                        article['format_choisi'] = 'DVD'
                    else:
                        st.markdown(f"<div style='margin-top: 30px; font-weight: 500; font-size: 15px;'>{lbl_num}</div>", unsafe_allow_html=True)
                        article['format_choisi'] = 'Numérique'
                        
                with col_btn:
                    st.markdown("<div style='margin-top: 25px;'></div>", unsafe_allow_html=True)
                    if st.button("❌ Retirer", key=f"del_cart_{i}"):
                        items_a_supprimer.append(i)
                
                prix_base = 5 if article['format_choisi'] == 'DVD' else 3
                prix_final_match = prix_base - 1 if a_defaut else prix_base
                
                total_prix_base += prix_base
                if a_defaut:
                    total_remise_defauts += 1
                    
                liste_prix.append(prix_final_match)

            st.divider()
                
        if items_a_supprimer:
            for idx in sorted(items_a_supprimer, reverse=True):
                st.session_state.panier.pop(idx)
            st.rerun()
            
        nb_articles = len(st.session_state.panier)
        nb_gratuits = nb_articles // 11
        reduction_gratuits = 0
        
        if nb_gratuits > 0:
            liste_prix.sort()
            reduction_gratuits = sum(liste_prix[:nb_gratuits])
            
        total_final = total_prix_base - total_remise_defauts - reduction_gratuits
        
        st.subheader("💳 Récapitulatif")
        st.markdown(f"**Sous-total brut :** {total_prix_base} €")
        
        if total_remise_defauts > 0:
            st.info(f"🩹 **Archive Imparfaite :** Une remise a été appliquée pour compenser l'usure du temps sur vos bandes. (-{total_remise_defauts} €)")
            
        if reduction_gratuits > 0:
            st.success(f"🎁 **Offre Spéciale :** La valeur de vos {nb_gratuits} article(s) offert(s) a été déduite ! (-{reduction_gratuits} €)")
            
        st.markdown(f"### **Total à payer : {total_final} €**")
        st.write("---")
        
        st.write("---")
        st.subheader("📩 Valider ma commande")
        st.markdown("Choisissez votre méthode préférée pour m'envoyer votre sélection :")
        
        texte_recap = "Bonjour, je souhaite commander ces archives vues dans Le Grenier :\n\n"
        for article in st.session_state.panier:
            if article.get('type_produit') == 'documentaire':
                texte_recap += f"- [Numérique] 🎬 {article.get('Titre', '')} ({article.get('Année', '')})\n"
            else:
                fmt_r = article.get('format_choisi', 'Numérique')
                commentaire_mail = str(article.get('Commentaires sur fichier', '')).strip()
                a_defaut_mail = bool(commentaire_mail and commentaire_mail.lower() not in ['nan', 'none', ''])
                txt_defaut = " [Archive Imparfaite]" if a_defaut_mail else ""
                texte_recap += f"- [{fmt_r}]{txt_defaut} {article.get('Date', '?')} | {article.get('Domicile', '')} vs {article.get('Extérieur', '')} ({article.get('Compétition', '?')})\n"
        
        texte_recap += f"\nTotal d'articles : {nb_articles}"
        if total_remise_defauts > 0:
            texte_recap += f"\nRemise Archive Imparfaite : -{total_remise_defauts}€"
        if reduction_gratuits > 0:
            texte_recap += f"\nRéduction appliquée (11ème offert) : -{reduction_gratuits}€"
        texte_recap += f"\nMontant Total : {total_final}€"
        texte_recap += "\n\nMerci de me donner les détails pour le paiement !"

        col_mail, col_copy = st.columns(2)
        
        with col_mail:
            with st.container(border=True):
                st.markdown("<h4 style='text-align: center;'>📧 Option 1 : Par E-mail</h4>", unsafe_allow_html=True)
                st.markdown("<p style='text-align: center; color: gray; font-size: 14px;'>Votre application d'e-mail va s'ouvrir automatiquement avec le récapitulatif.</p>", unsafe_allow_html=True)
                
                sujet_mail = "Nouvelle commande - Le Grenier du Football"
                lien_mailto = f"mailto:legrenierdufootball@hotmail.com?subject={urllib.parse.quote(sujet_mail)}&body={urllib.parse.quote(texte_recap)}"
                
                st.link_button("🚀 Envoyer ma commande par E-mail", lien_mailto, use_container_width=True)

        with col_copy:
            with st.container(border=True):
                st.markdown("<h4 style='text-align: center;'>💬 Option 2 : Par Message Privé</h4>", unsafe_allow_html=True)
                st.markdown("<p style='text-align: center; color: gray; font-size: 14px;'>Copiez le texte ci-dessous et envoyez-le moi sur les réseaux sociaux.</p>", unsafe_allow_html=True)
                st.code(texte_recap, language="text")
                
        st.write("")
        if st.button("🗑️ Vider tout le panier", type="secondary"):
            st.session_state.panier = []
            st.rerun()

# ==========================================
# PAGE : F.A.Q (FOIRE AUX QUESTIONS)
# ==========================================
elif st.session_state.page == 'faq':
    st.header("❓ Foire Aux Questions & Informations")
    st.markdown("<p style='color: gray; font-size:16px;'>Vous trouverez ici toutes les réponses concernant le fonctionnement du Grenier, la qualité des vidéos et les modalités de commande.</p>", unsafe_allow_html=True)
    st.write("---")

    with st.expander("📺 D'où proviennent toutes ces archives ?"):
        st.markdown("""
        Ces matchs sont le fruit de plusieurs années de passion, de numérisations personnelles (anciennes cassettes VHS, enregistrements TV d'époque) et d'échanges avec d'autres collectionneurs à travers le monde. Le Grenier du Football est avant tout un véritable travail de sauvegarde du patrimoine footballistique !
        """)

    with st.expander("🎞️ Quelle est la qualité vidéo des matchs ? Sont-ils en HD ?"):
        st.markdown("""
        L'honnêteté avant tout : la grande majorité des matchs d'avant 2005-2010 conservent le charme et le "grain" typique de leur époque. Il s'agit de diffusions standard (SD), de numérisations VHS ou de premiers DVD. Ce n'est pas de la 4K, c'est de l'Histoire pure dans son jus d'origine ! Les matchs plus récents sont, bien entendu, dans des résolutions supérieures.
        
        💡 **À savoir (DVD vs Numérique) :** Lorsqu'un match vous est proposé à la fois en format DVD et en format Numérique, **le format DVD offrira toujours la meilleure qualité d'image brute**, même pour les archives les plus anciennes. Le format numérique (mp4, mkv...) implique une compression vidéo pour réduire le poids du fichier, ce qui n'est pas le cas du format DVD (.VOB) qui conserve le flux vidéo intact.
        """)

    with st.expander("🎙️ Un match a plusieurs diffuseurs ou langues. Comment faire le bon choix ?"):
        st.markdown("""
        Il est fréquent qu'un match mythique soit disponible avec plusieurs choix de diffuseurs (TF1, Canal+, RAI...) et de langues de commentaires. 
        
        ⚠️ **Attention : ces versions ne sont pas toujours de la même qualité !** L'une peut provenir d'un DVD irréprochable avec des commentaires étrangers, tandis que l'autre peut être une numérisation VHS avec une image plus modeste, conservée uniquement pour la nostalgie des commentaires français d'époque.
        
        ✉️ **Mon conseil :** Pour éviter toute méprise, n'hésitez pas à me contacter par message avant de valider votre commande. Je pourrai vous renseigner précisément sur le trio **Diffuseur - Qualité - Langue** pour chaque version !
        """)

    with st.expander("🤝 Comment fonctionne un échange de matchs ?"):
        st.markdown("""
        C'est très simple ! Si vous avez des archives qui pourraient m'intéresser (jetez un œil à la rubrique **Mes Recherches**), envoyez-moi votre liste. Nous comparons nos catalogues, nous nous mettons d'accord sur un échange équitable (1 match contre 1 match, par exemple), et nous nous transmettons les fichiers numériques via des plateformes sécurisées.
        """)

    with st.expander("💳 Comment se passe le paiement pour une commande directe ? Est-ce sécurisé ?"):
        st.markdown("""
        Absolument. Une fois votre sélection faite via le panier, vous m'envoyez le récapitulatif. Je vous confirme rapidement la disponibilité de vos fichiers. Le règlement s'effectue ensuite de manière 100% sécurisée via **PayPal**. 
        """)

    with st.expander("⏳ Dans quel délai vais-je recevoir mes matchs après le paiement ?"):
        st.markdown("""
        Le Grenier du Football est géré par un passionné, il n'y a pas de robot d'envoi automatisé ! Une fois votre paiement validé, je prépare vos fichiers manuellement et vous envoie votre lien de téléchargement privé dans un délai très rapide, généralement **entre 24h et 48h maximum**.
        """)

    with st.expander("🔗 Combien de temps mes liens de téléchargement sont-ils valables ?"):
        st.markdown("""
        Les transferts se font via des plateformes sécurisées (*SwissTransfer, WeTransfer, GrosFichiers...*). Ces plateformes suppriment automatiquement les fichiers au bout d'un certain temps (généralement **entre 7 et 30 jours**). Il est donc indispensable de télécharger vos matchs rapidement à réception du lien et de les sauvegarder précieusement sur votre propre disque dur !
        """)
        
    st.write("---")
    st.info("💡 **Vous n'avez pas trouvé votre réponse ?** N'hésitez pas à me contacter directement par e-mail ou sur Instagram !")

# ==========================================
# PAGE : MES RECHERCHES (WANTED)
# ==========================================
elif st.session_state.page == 'mes_recherches':
    st.header("🔎 Mes Recherches Actuelles")
    st.markdown("<p style='color: gray; font-size:16px;'>Vous avez ces trésors dans vos disques durs ou vos cartons ? Contactez-moi pour un échange !</p>", unsafe_allow_html=True)
    st.divider()

    col_milan, col_france = st.columns(2)

    with col_milan:
        st.markdown("""
        <div style='background-color: #2b1111; padding: 25px; border-radius: 15px; border: 2px solid #e32221; box-shadow: 2px 2px 10px rgba(0,0,0,0.5);'>
            <div style='text-align: center;'>
                <h2 style='color: #ffffff; margin-bottom: 5px; font-weight: 800;'>🔴⚫ AC Milan</h2>
            </div>
            <hr style='border-color: #e32221; margin-top: 15px; margin-bottom: 20px;'>
            <div style='color: white; line-height: 1.8; font-size: 15px;'>
                <p><b>🔴⚫ Tifoso du Milan</b> (plus de 600 matchs dans ma collection)</p>
                <p>Je cherche en continu de nouvelles vidéos pour étoffer ma collection : matchs complets toutes compétitions confondues (versions française ou italienne uniquement).</p>
                <p>🎥 Si vous possédez des enregistrements du Milan, je suis preneur.</p>
                <p>📩 Contactez-moi en DM pour proposer un échange ou une vente.</p>
            </div>
        </div>
        """, unsafe_allow_html=True)

    with col_france:
        st.markdown("""
        <div style='background-color: #0b2340; padding: 25px; border-radius: 15px; border: 2px solid #1a5fb4; box-shadow: 2px 2px 10px rgba(0,0,0,0.5);'>
            <div style='text-align: center;'>
                <h2 style='color: #ffffff; margin-bottom: 5px; font-weight: 800;'>Mondial 1998 (France 98)</h2>
            </div>
            <hr style='border-color: #1a5fb4; margin-top: 15px; margin-bottom: 20px;'>
            <div style='color: white; line-height: 1.8; font-size: 15px;'>
                <p><b>✨ Projet France 98 :</b> construire l’archive idéale.</p>
                <p>Mon but : je cherche à réunir les 64 matchs du tournoi en meilleure qualité possible, avec toutes les versions TV françaises (TF1, France TV, Canal+, Eurosport...). Il m'en manque encore !!!</p>
                <p>🎞️ Matchs complets, résumés, magazines : tout m’intéresse.</p>
                <p>🗂️ Je recherche aussi les avant/après-match et émissions spéciales.</p>
                <p>📩 Contactez-moi en DM pour proposer un échange ou une vente.</p>
            </div>
        </div>
        """, unsafe_allow_html=True)

# ==========================================
# PAGE : ARCHIVES DÉPOUSSIÉRÉES
# ==========================================
elif st.session_state.page == 'pepites':
    st.header("✨ Les Archives Dépoussiérées")
    st.markdown("<p style='color: gray; font-size:16px;'>Voici les 200 derniers matchs fraîchement exhumés des cartons et ajoutés au catalogue !</p>", unsafe_allow_html=True)
    st.write("---")
    
    if 'Match' in df.columns:
        df_pepites = df.sort_values(by='Match', ascending=False).head(200)
    else:
        df_pepites = df.tail(200).iloc[::-1]
        
    afficher_resultats(df_pepites)

# ==========================================
# PAGE : MA SÉLECTION PERSONNELLE
# ==========================================
elif st.session_state.page == 'selection_personnelle':
    selection_personnelle_texte = "Ma sélection personnelle\nIl y a des matchs qu'on regarde, d'autres qu'on oublie… et puis il y a ceux qui restent gravés dans notre mémoire.\nCette sélection n'a pas vocation à réunir les plus beaux matchs de l'histoire du football. Ce sont simplement des rencontres qui, pour une raison ou une autre, ont marqué ma passion. Un exploit individuel, un scénario improbable, une soirée européenne, une émotion particulière ou un souvenir vécu dans les tribunes.\nCertains choix paraîtront évidents, d'autres beaucoup moins. Et c'est justement ce qui fait tout l'intérêt de cette sélection : elle est entièrement subjective. Ce ne sont pas nécessairement les plus grands matchs de l'histoire. Ce sont ceux qui ont marqué la mienne.\n________________________________________\nAC Milan 4–0 FC Barcelone\nLigue des champions 1993-1994 · Finale · 18 mai 1994\nLe match qui a tout commencé.\nLe Milan de Capello face à la Dream Team de Cruyff. Sur le papier, une finale de rêve. Sur le terrain, une démonstration rossonera. Un doublé de Massaro, un lob génial de Savićević et Desailly pour parachever le chef-d'œuvre. Quatre buts, une leçon de football et un Barcelone complètement dépassé.\nMais au-delà du résultat, ce match occupe une place à part dans mes souvenirs. C'est le premier grand rendez-vous de football dont je garde une véritable image à la télévision. Celui qui ouvre, en quelque sorte, mon histoire de passionné. Et difficile d'imaginer plus belle entrée en matière qu'un Milan triomphant sur la scène européenne.\n________________________________________\nAC Milan 3–0 Manchester United\nLigue des champions 2006-2007 · Demi-finale retour · 2 mai 2007\nUne nuit de pluie, un San Siro incandescent et un Milan irrésistible.\nAprès la défaite 3-2 à Old Trafford, le Milan doit renverser Manchester United pour retrouver la finale de la Ligue des champions. Sous une pluie battante, les Rossoneri livrent une prestation magistrale. Kaká ouvre le score, Seedorf double la mise et Gilardino parachève la démonstration. Le Manchester de Cristiano Ronaldo, Rooney et Ferguson est complètement étouffé.\nCe qui rend cette rencontre si particulière à mes yeux, c'est cette impression de perfection collective. Le Milan d'Ancelotti joue avec une maîtrise impressionnante, porté par un Kaká au sommet de son art. L'ambiance, la pluie, la tension et la qualité du football proposé font de cette soirée l'une des plus belles démonstrations européennes que j'associe au Milan.\n________________________________________\nFrance 2–1 Italie\nEuro 2000 · Finale · 2 juillet 2000 · Après prolongation, but en or\nQuelques secondes qui changent tout.\nL'Italie tient son titre européen. Delvecchio a ouvert le score et les Azzurri se rapprochent du sacre. Del Piero manque notamment un face-à-face qui aurait probablement scellé la rencontre. Puis, dans les ultimes secondes du temps réglementaire, Wiltord surgit pour arracher une prolongation que plus personne n'attendait. Quelques minutes plus tard, Trezeguet reprend magistralement un centre de Pirès et offre le titre à la France d'une volée du gauche.\nJ'étais encore jeune à l'époque, mais les images de cette finale sont restées gravées dans ma mémoire. Ce sentiment de voir la victoire s'échapper, puis cette explosion de joie complètement folle sur le but en or de Trezeguet… Ce but reste, aujourd'hui encore, l'un de ceux qui m'ont procuré le plus d'émotions dans toute ma vie de passionné de football.\n________________________________________\nArgentine 2–2 Angleterre (4–3 t.a.b.)\nCoupe du monde 1998 · Huitième de finale · 30 juin 1998\nDu génie, de la tension et une rivalité légendaire.\nCe huitième de finale possède absolument tout ce que j'aime dans le football. Deux grandes nations, une rivalité historique et un scénario complètement fou. Quatre buts en première période, dont cette chevauchée fantastique de Michael Owen, seulement 18 ans, qui traverse la défense argentine pour inscrire l'un des plus beaux buts du Mondial. Sans oublier l'égalisation de Zanetti sur une combinaison de coup franc parfaitement exécutée.\nEt puis il y a ce moment qui fait basculer la rencontre : l'expulsion de David Beckham, coupable d'un geste d'humeur sur Diego Simeone. Réduite à dix, l'Angleterre résiste jusqu'aux tirs au but, où l'Argentine finit par s'imposer.\nCe match représente pour moi tout ce qui rend une Coupe du monde fascinante : du talent, des gestes exceptionnels, de la tension, de la controverse et une issue dramatique. Une rencontre dont on se souvient aussi bien pour les exploits individuels que pour les moments qui ont changé son histoire.\n________________________________________\nRoumanie 3–2 Argentine\nCoupe du monde 1994 · Huitième de finale · 3 juillet 1994\nLe football romantique des années 90 dans toute sa splendeur.\nLa Roumanie de Gheorghe Hagi face à l'Argentine de Batistuta et Simeone. Une rencontre ouverte, spectaculaire, où la créativité prend souvent le pas sur les calculs tactiques. Ilie Dumitrescu inscrit un doublé, Hagi ajoute un troisième but et les Roumains éliminent l'une des grandes nations du football mondial.\nCe match, c'est aussi une certaine idée du football des années 90. Des numéros 10 inspirés, des équipes capables de se projeter rapidement vers l'avant et cette liberté qui pouvait rendre une rencontre totalement imprévisible. La Roumanie de cette époque reste une équipe fascinante, et ce succès face à l'Argentine en est probablement la plus belle illustration. Un match qui donne envie de replonger dans les archives du Mondial américain.\n________________________________________\nAC Milan 3–0 Inter Milan\nSerie A 2010-2011 · 31e journée · 2 avril 2011\nUn derby, trois buts et cette fois, j'étais dans les tribunes.\nCertains matchs marquent par leur scénario. D'autres par la qualité du spectacle. Celui-ci occupe une place à part pour une raison beaucoup plus personnelle : j'étais à San Siro pour assister à ce Derby della Madonnina.\nLe Milan joue une grande partie de sa saison face à son rival intériste. Pato ouvre le score presque immédiatement, inscrit un doublé en seconde période, puis Cassano transforme un penalty pour sceller une victoire éclatante. Les Rossoneri prennent une option importante dans la course au Scudetto, qu'ils remporteront quelques semaines plus tard.\nMais au-delà du résultat, il y a l'expérience d'un derby milanais vécu de l'intérieur. L'ambiance de San Siro, la rivalité, les chants et le bonheur de voir le Milan dominer l'Inter. Un souvenir forcément différent des autres : celui-là, je ne l'ai pas seulement regardé, je l'ai vécu.\n________________________________________\nManchester United 4–3 Real Madrid\nLigue des champions 2002-2003 · Quart de finale retour · 23 avril 2003\nLe soir où Ronaldo a conquis Old Trafford.\nIl existe des matchs où le résultat devient presque secondaire. Celui-ci en fait partie. Manchester United s'impose 4-3, mais c'est le Real Madrid qui se qualifie après sa victoire 3-1 à l'aller. Et au milieu de cette soirée folle, un homme attire toute la lumière : Ronaldo.\nLe Brésilien inscrit un triplé d'une classe exceptionnelle, au point de recevoir une ovation du public d'Old Trafford lorsqu'il quitte la pelouse. Voir les supporters adverses saluer une telle performance, c'est aussi cela, la grandeur du football.\nEntre le talent de Ronaldo, les buts de Beckham, les occasions et la qualité des joueurs présents sur le terrain, ce quart de finale reste à mes yeux l'une des plus belles affiches européennes des années 2000. Une rencontre qui rappelle pourquoi cette époque des Galactiques me fascine autant.\n________________________________________\nBrésil 1–7 Allemagne\nCoupe du monde 2014 · Demi-finale · 8 juillet 2014\nLe match auquel personne ne voulait croire.\nUne demi-finale de Coupe du monde. Le Brésil joue à domicile, devant un pays entier qui rêve d'une sixième étoile. En face, une Allemagne redoutablement organisée. On s'attend à un choc historique. On assiste à quelque chose d'absolument inimaginable.\nCinq buts allemands en moins d'une demi-heure, une Seleção totalement dépassée et un stade plongé dans la stupeur. Müller, Klose, Kroos, Khedira puis Schürrle participent à une démonstration qui dépasse l'entendement.\nCe match n'est pas dans ma sélection pour sa beauté technique ou son suspense. Il y figure parce qu'il défie toute logique. Même avec les années, revoir ce tableau d'affichage provoque la même incrédulité. C'est l'une de ces rencontres qui rappellent que le football peut parfois produire des scénarios qu'aucun scénariste n'oserait imaginer.\n________________________________________\nAS Monaco 3–1 Real Madrid\nLigue des champions 2003-2004 · Quart de finale retour · 6 avril 2004\nLe soir où Monaco a fait tomber les Galactiques.\nBattue 4-2 au stade Santiago-Bernabéu, l'AS Monaco semble condamnée face au Real Madrid des Zidane, Ronaldo, Figo et Raúl. Lorsque ce dernier ouvre le score au Louis-II, la mission paraît impossible. Pourtant, les Monégasques vont renverser la montagne madrilène. Giuly égalise avant la pause, Morientes, prêté par le Real, marque contre son ancien club, puis Giuly inscrit le but d'une qualification historique.\nCe qui me plaît dans cette rencontre, c'est ce contraste entre deux mondes. D'un côté, les stars et les millions du Real Madrid. De l'autre, une équipe monégasque pleine d'audace, portée par un collectif remarquable. Et au milieu, Morientes, dont l'histoire ajoute une dimension presque romanesque à cette confrontation. Une de ces soirées où le football rappelle que rien n'est jamais écrit à l'avance.\n________________________________________\nAC Milan 3–2 Inter Milan\nSerie A 2003-2004 · 21e journée · 21 février 2004\nMené 2-0 dans le derby, le Milan a choisi de renverser l'histoire.\nUn Derby della Madonnina ne ressemble jamais à un autre. Mais celui du 21 février 2004 possède ce supplément de folie qui le rend inoubliable. À la pause, l'Inter mène 2-0 grâce à Stanković et Cristiano Zanetti. Pour le Milan d'Ancelotti, la soirée tourne au cauchemar.\nPuis tout bascule. Tomasson réduit le score, Kaká égalise dans la foulée et Seedorf libère San Siro d'une frappe lointaine extraordinaire. En une mi-temps, le Milan transforme une défaite annoncée en victoire mémorable.\nJ'aime particulièrement ce match parce qu'il réunit tout ce qui fait la saveur d'un derby : la rivalité, la tension, la frustration et cette explosion de joie lorsque le scénario devient improbable. Et forcément, voir le Milan retourner une telle situation face à l'Inter, cela donne encore plus de saveur au souvenir.\n________________________________________\nEspagne 1–3 France\nCoupe du monde 2006 · Huitième de finale · 27 juin 2006\n« Vas-y mon petit ! »\nLa France arrive en huitième de finale après un premier tour laborieux. Face à elle, une Espagne séduisante, jeune et ambitieuse, qui semble prête à tourner la page d'une génération française vieillissante. Lorsque David Villa ouvre le score, les doutes réapparaissent.\nPuis vient cette accélération de Franck Ribéry, lancé dans la profondeur par Patrick Vieira. Et surtout, cette envolée de Thierry Gilardi aux commentaires : « Vas-y mon petit ! » Quelques secondes plus tard, Ribéry élimine Casillas et égalise. Une action devenue indissociable de la voix et de l'enthousiasme de Gilardi.\nVieira donne ensuite l'avantage aux Bleus avant que Zidane ne scelle la qualification d'un dernier geste plein de classe.\nCe match marque pour moi le véritable début de l'épopée française de 2006. Et impossible de revoir le but de Ribéry sans entendre immédiatement la voix de Thierry Gilardi. Certaines actions restent dans les mémoires autant pour leur beauté que pour les commentaires qui les accompagnent.\n________________________________________\nManchester United 2–1 Bayern Munich\nLigue des champions 1998-1999 · Finale · 26 mai 1999\nDeux minutes pour entrer dans l'éternité.\nIl reste quelques instants à jouer au Camp Nou. Le Bayern Munich mène depuis la sixième minute grâce à Mario Basler et se dirige vers le titre européen. Les Allemands ont même touché les montants au cours de la seconde période. Manchester United semble battu.\nEt puis survient l'invraisemblable. Sheringham égalise dans le temps additionnel. Quelques secondes plus tard, Solskjær surgit pour offrir la victoire aux Red Devils. Le Bayern passe du rêve au cauchemar sans même avoir le temps de comprendre ce qui lui arrive.\nCe match illustre parfaitement ce qui me fascine dans le football : cette capacité à faire basculer des destins en quelques secondes. Pendant 90 minutes, une histoire s'écrit. Puis, en deux corners, tout est effacé. Impossible de ne pas garder une place pour une finale pareille dans une collection de souvenirs.\n________________________________________\nCorée du Sud 2–1 Italie\nCoupe du monde 2002 · Huitième de finale · 18 juin 2002 · Après prolongation, but en or\nUn match dont la controverse n'a jamais vraiment disparu.\nLa Coupe du monde 2002 réserve son lot de surprises, mais ce Corée du Sud–Italie reste probablement l'une des rencontres les plus controversées de la compétition. Vieri ouvre le score pour les Azzurri, qui semblent maîtriser leur destin. La Corée égalise en fin de match avant que la prolongation ne vire au chaos. Totti est expulsé, plusieurs décisions de l'arbitre Byron Moreno suscitent la colère des Italiens et Ahn Jung-hwan finit par éliminer l'Italie d'un but en or.\nCe match n'est pas ici pour sa qualité de jeu. Il représente une autre facette du football, celle des injustices ressenties, des polémiques interminables et des rencontres qui continuent de faire débat des décennies plus tard. Une soirée qui laisse un goût amer aux amoureux du football italien, mais qui mérite sa place tant elle a marqué l'histoire des Coupes du monde.\n________________________________________\nReal Madrid 2–1 Bayer Leverkusen\nLigue des champions 2001-2002 · Finale · 15 mai 2002\nLe plus beau but de ma vie de passionné.\nIl y a des gestes qui traversent les époques et que l'on pourrait regarder des centaines de fois sans jamais s'en lasser. Cette reprise de volée de Zinédine Zidane en fait partie. En finale de la Ligue des champions, alors que le Real Madrid et le Bayer Leverkusen sont à égalité, Roberto Carlos adresse un centre aérien vers l'entrée de la surface. Zidane ajuste ses appuis et déclenche une volée du gauche absolument parfaite, qui vient se loger dans la lucarne de Hans-Jörg Butt.\nLa coordination, la pureté du geste, la trajectoire du ballon, le contexte d'une finale européenne… Tout est exceptionnel.\nPour moi, c'est tout simplement le plus beau but que j'aie vu dans ma vie de passionné de football. Plus de vingt ans après, je ne me lasse toujours pas de revoir cette merveille. Un instant de grâce qui suffit à lui seul à rendre cette finale éternelle.\n________________________________________\nPortugal 1–0 Pays-Bas\nCoupe du monde 2006 · Huitième de finale · 25 juin 2006\nLe match où le football a perdu les pédales.\nIl y a des rencontres mémorables pour leur beauté, d'autres pour leur scénario. Et puis il y a Portugal–Pays-Bas 2006. Un match devenu célèbre sous le surnom de « Bataille de Nuremberg ».\nManiche inscrit l'unique but de la rencontre, mais le score passe presque au second plan. Les fautes se multiplient, les provocations aussi, les joueurs s'affrontent et l'arbitre russe Valentin Ivanov distribue pas moins de seize cartons jaunes et quatre rouges. Costinha, Deco, Boulahrouz et Van Bronckhorst sont expulsés.\nPourquoi retenir un tel match ? Justement parce qu'il ne ressemble à aucun autre. C'est une rencontre complètement excessive, parfois absurde, où la tension prend progressivement le dessus sur le jeu. Pas forcément une grande publicité pour le football, mais un spectacle tellement invraisemblable qu'il en devient impossible à oublier.\n________________________________________\nCette sélection est évidemment incomplète, et elle le restera sans doute toujours. Parce qu'avec le football, les souvenirs s'accumulent, les émotions se renouvellent et il y a toujours un nouveau match qui mérite une place dans le Grenier.\nEt vous, quels sont les matchs qui ont marqué votre histoire avec le football ?"

    blocs_selection = [
        bloc.strip()
        for bloc in selection_personnelle_texte.split("________________________________________")
        if bloc.strip()
    ]

    intro = blocs_selection[0].splitlines()
    st.header("⭐ " + intro[0])

    if len(intro) > 1:
        st.markdown(
            f"<p style='font-size:18px; font-style:italic; color:#d1d5db;'>{intro[1]}</p>",
            unsafe_allow_html=True
        )

    for paragraphe in intro[2:]:
        st.write(paragraphe)

    st.write("")

    for bloc in blocs_selection[1:-1]:
        lignes_bloc = [ligne.strip() for ligne in bloc.splitlines() if ligne.strip()]
        if not lignes_bloc:
            continue

        with st.container(border=True):
            st.subheader(lignes_bloc[0])

            if len(lignes_bloc) > 1:
                st.caption(lignes_bloc[1])

            if len(lignes_bloc) > 2:
                st.markdown(f"**{lignes_bloc[2]}**")

            for paragraphe in lignes_bloc[3:]:
                st.write(paragraphe)

    if len(blocs_selection) > 1:
        st.write("")
        st.divider()

        conclusion = [
            ligne.strip()
            for ligne in blocs_selection[-1].splitlines()
            if ligne.strip()
        ]

        for paragraphe in conclusion:
            st.write(paragraphe)

# ==========================================
# PAGE : CATALOGUE COMPLET
# ==========================================
elif st.session_state.page == 'catalogue':
    st.header("📚 Catalogue Complet (Matchs)")
    
    df_catalogue = df.copy()
    
    st.write("---")
    
    if df_catalogue.empty:
        st.warning("⚠️ Impossible d'afficher le catalogue : le fichier des matchs est introuvable ou en cours de mise à jour.")
    else:
        col_saison, col_equipe = st.columns(2)
        
        # Détection intelligente de la colonne des années
        col_saison_nom = 'Saison' if 'Saison' in df_catalogue.columns else ('Année' if 'Année' in df_catalogue.columns else None)
        
        if col_saison_nom:
            liste_saisons = ["Toutes les saisons"] + sorted(df_catalogue[col_saison_nom].dropna().unique().astype(str).tolist(), reverse=True)
        else:
            liste_saisons = ["Toutes les saisons"]
            
        with col_saison:
            saison_choisie = st.selectbox("📅 Filtrer par Saison :", liste_saisons)
            
        # Extraction sécurisée des équipes
        equipes_dom = set(df_catalogue['Domicile'].dropna().unique()) if 'Domicile' in df_catalogue.columns else set()
        equipes_ext = set(df_catalogue['Extérieur'].dropna().unique()) if 'Extérieur' in df_catalogue.columns else set()
        equipes = equipes_dom.union(equipes_ext)
        liste_equipes = ["Toutes les équipes"] + sorted(list(equipes))
        
        with col_equipe:
            equipe_choisie = st.selectbox("⚽ Filtrer par Équipe :", liste_equipes)
        
        if saison_choisie != "Toutes les saisons" and col_saison_nom:
            df_catalogue = df_catalogue[df_catalogue[col_saison_nom].astype(str) == saison_choisie]
            
        if equipe_choisie != "Toutes les équipes":
            # Sécurité au cas où les colonnes auraient sauté
            mask = pd.Series(False, index=df_catalogue.index)
            if 'Domicile' in df_catalogue.columns:
                mask = mask | (df_catalogue['Domicile'] == equipe_choisie)
            if 'Extérieur' in df_catalogue.columns:
                mask = mask | (df_catalogue['Extérieur'] == equipe_choisie)
            df_catalogue = df_catalogue[mask]
        
        st.markdown(f"**🎯 {len(df_catalogue)} match(s) trouvé(s)**")
        st.write("---")
        
        afficher_resultats(df_catalogue)

elif st.session_state.page == 'ephemeride':
    aujourdhui = datetime.now()
    mois_francais = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
    date_texte = f"{aujourdhui.day} {mois_francais[aujourdhui.month - 1]}"
    st.header(f"📅 Ça s'est joué un {date_texte}")
    if 'Date' in df.columns:
        motif_date = r'^0?' + str(aujourdhui.day) + r'/0?' + str(aujourdhui.month) + r'/'
        df_ephem = df[df['Date'].astype(str).str.contains(motif_date, na=False, regex=True)]
        afficher_resultats(df_ephem)

elif st.session_state.page == 'recherche_date':
    st.header("🔎 Recherche par Date")
    c1, c2 = st.columns(2)
    jours_possibles = [str(i) for i in range(1, 32)]
    mois_francais = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
    with c1: jour_choisi = st.selectbox("Jour", jours_possibles)
    with c2: mois_choisi = st.selectbox("Mois", mois_francais)
    mois_num = mois_francais.index(mois_choisi) + 1
    if 'Date' in df.columns:
        motif_date = r'^0?' + str(jour_choisi) + r'/0?' + str(mois_num) + r'/'
        df_date = df[df['Date'].astype(str).str.contains(motif_date, na=False, regex=True)]
        st.write("---")
        afficher_resultats(df_date)

elif st.session_state.page == 'recherche_equipe':
    st.header("🛡️ Recherche par Équipe")
    toutes_les_equipes = sorted(pd.concat([df['Domicile'], df['Extérieur']]).dropna().unique())
    
    idx_defaut = 0
    cible = st.session_state.get('recherche_equipe_cible')
    if cible and cible in toutes_les_equipes:
        idx_defaut = toutes_les_equipes.index(cible)
        
    choix = st.selectbox("Sélectionne une équipe :", toutes_les_equipes, index=idx_defaut)
    st.session_state.recherche_equipe_cible = choix 
    
    df_filtre = df[(df['Domicile'] == choix) | (df['Extérieur'] == choix)]
    afficher_resultats(df_filtre)

elif st.session_state.page == 'face_a_face':
    st.header("⚔️ Face-à-Face")
    toutes_les_equipes = sorted(pd.concat([df['Domicile'], df['Extérieur']]).dropna().unique())
    colA, colB = st.columns(2)
    with colA: eq1 = st.selectbox("Équipe A", toutes_les_equipes, index=0)
    with colB: eq2 = st.selectbox("Équipe B", toutes_les_equipes, index=1 if len(toutes_les_equipes)>1 else 0)
    df_face = df[((df['Domicile'] == eq1) & (df['Extérieur'] == eq2)) | ((df['Domicile'] == eq2) & (df['Extérieur'] == eq1))]
    afficher_resultats(df_face)

# --- RECHERCHE AVANCÉE AVEC FILTRE QUALITÉ ET BUTEURS ---
elif st.session_state.page == 'recherche_avancee':
    st.header("🕵️ Recherche Avancée (Matchs)")
    
    toutes_les_equipes = sorted(pd.concat([df['Domicile'], df['Extérieur']]).dropna().astype(str).unique())
    competitions = sorted(df['Compétition'].dropna().astype(str).unique()) if 'Compétition' in df.columns else []
    phases = sorted(df['Phase'].dropna().astype(str).unique()) if 'Phase' in df.columns else []
    stades = sorted(df['Stade'].dropna().astype(str).unique()) if 'Stade' in df.columns else []
    saisons = sorted(df['Saison'].dropna().astype(str).unique(), reverse=True) if 'Saison' in df.columns else []
    
    def_comp = []
    cible_comp = st.session_state.get('recherche_comp_cible')
    if cible_comp and cible_comp in competitions:
        def_comp = [cible_comp]
        
    # --- BARRE DE RECHERCHE BUTEUR ---
    f_buteur = st.text_input("⚽ Rechercher un buteur (ex: Zidane, Shevchenko...) :", placeholder="Tapez le nom d'un joueur...")
    st.write("") 
    
    col1, col2 = st.columns(2)
    with col1:
        f_equipes = st.multiselect("🛡️ Équipes impliquées :", toutes_les_equipes)
    with col2:
        f_comps = st.multiselect("🏆 Compétitions :", competitions, default=def_comp)
        
    col3, col4, col5, col6 = st.columns(4)
    with col3:
        f_phases = st.multiselect("⏱️ Phase :", phases) if phases else []
    with col4:
        f_stades = st.multiselect("🏟️ Stade :", stades) if stades else []
    with col5:
        f_saisons = st.multiselect("🗓️ Saisons :", saisons) if saisons else []
    with col6:
        qualites_dispo = ["Toutes", "DVD/VOB", "Numérique (MP4, AVI...)"]
        choix_qualite = st.selectbox("💾 Qualité vidéo :", qualites_dispo)
        
    df_filtre = df.copy()
    
    # --- APPLICATION DU FILTRE BUTEUR SANS ACCENT ---
    if f_buteur:
        buteur_norm = supprimer_accents(f_buteur).lower()
        if 'Buteurs' in df_filtre.columns:
            df_filtre = df_filtre[df_filtre['Buteurs'].astype(str).apply(supprimer_accents).str.lower().str.contains(buteur_norm, na=False)]
    
    if f_equipes: df_filtre = df_filtre[df_filtre['Domicile'].isin(f_equipes) | df_filtre['Extérieur'].isin(f_equipes)]
    if f_comps: df_filtre = df_filtre[df_filtre['Compétition'].isin(f_comps)]
    if f_phases: df_filtre = df_filtre[df_filtre['Phase'].isin(f_phases)]
    if f_stades: df_filtre = df_filtre[df_filtre['Stade'].isin(f_stades)]
    if f_saisons: df_filtre = df_filtre[df_filtre['Saison'].isin(f_saisons)]
    
    if choix_qualite == "DVD/VOB":
        df_filtre = df_filtre[df_filtre['Qualité'].str.contains('DVD|VOB', case=False, na=False)]
    elif choix_qualite == "Numérique (MP4, AVI...)":
        df_filtre = df_filtre[~df_filtre['Qualité'].str.contains('DVD|VOB', case=False, na=False)]
        
    st.write("---")
    afficher_resultats(df_filtre)

elif st.session_state.page == 'statistiques':
    st.header("📊 Le Grenier en chiffres")
    st.markdown(
        "<p style='color: gray; font-size:16px;'>Une vue simple de la collection : époques, compétitions, équipes, grandes affiches, diffuseurs et formats.</p>",
        unsafe_allow_html=True
    )

    # ---------------------------------------------------------
    # OUTILS LOCAUX DE LA PAGE STATISTIQUES
    # ---------------------------------------------------------
    df_stats = df.copy()

    def saison_debut(valeur):
        """Extrait l'année de début d'une saison (ex. 1995-1996 -> 1995)."""
        if pd.isna(valeur):
            return None
        match_saison = re.search(r'((?:19|20)\d{2})', str(valeur))
        return int(match_saison.group(1)) if match_saison else None

    def style_graphe(fig, hauteur=390):
        """Style commun, lisible et cohérent avec le thème sombre du site."""
        fig.update_layout(
            template="plotly_dark",
            height=hauteur,
            margin=dict(l=15, r=25, t=25, b=35),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(size=13),
            hoverlabel=dict(font_size=13),
            coloraxis_showscale=False,
            showlegend=False,
        )
        fig.update_xaxes(gridcolor="rgba(255,255,255,0.08)")
        fig.update_yaxes(gridcolor="rgba(255,255,255,0.05)")
        return fig

    def top_horizontal(dataframe, x, y, couleur="#c7772b", hauteur=390):
        fig = px.bar(dataframe, x=x, y=y, orientation='h', text=x)
        fig.update_traces(
            marker_color=couleur,
            textposition='outside',
            cliponaxis=False,
            hovertemplate=f"<b>%{{y}}</b><br>{x} : %{{x}}<extra></extra>"
        )
        fig.update_layout(yaxis={'categoryorder': 'total ascending'}, yaxis_title="", xaxis_title="")
        return style_graphe(fig, hauteur)

    # ---------------------------------------------------------
    # 1. CHIFFRES CLES
    # ---------------------------------------------------------
    equipes_total = pd.concat([
        df_stats['Domicile'] if 'Domicile' in df_stats.columns else pd.Series(dtype=str),
        df_stats['Extérieur'] if 'Extérieur' in df_stats.columns else pd.Series(dtype=str)
    ], ignore_index=True)
    equipes_total = equipes_total.dropna().astype(str).str.strip()
    equipes_total = equipes_total[~equipes_total.isin(["", "-", "Multiplex / Divers"])]

    nb_matchs = len(df_stats)
    nb_equipes = equipes_total.nunique()
    nb_competitions = (
        df_stats['Compétition'].dropna().astype(str).str.strip().replace('', pd.NA).dropna().nunique()
        if 'Compétition' in df_stats.columns else 0
    )

    saisons_info = []
    if 'Saison' in df_stats.columns:
        for saison in df_stats['Saison'].dropna().astype(str).unique():
            annee = saison_debut(saison)
            if annee is not None:
                saisons_info.append((annee, saison))

    if saisons_info:
        saisons_info = sorted(set(saisons_info), key=lambda x: x[0])
        periode = f"{saisons_info[0][1]} → {saisons_info[-1][1]}"
    else:
        periode = "—"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("🎬 Matchs archivés", f"{nb_matchs:,}".replace(',', ' '))
    k2.metric("🛡️ Équipes représentées", f"{nb_equipes:,}".replace(',', ' '))
    k3.metric("🏆 Compétitions", f"{nb_competitions:,}".replace(',', ' '))
    k4.metric("📅 Période couverte", periode)

    st.write("")

    # ---------------------------------------------------------
    # 2. LES EPOQUES DU GRENIER : DECENNIE + SAISON
    # ---------------------------------------------------------
    with st.container(border=True):
        st.markdown("### ⏳ Les Époques du Grenier")
        st.caption("Explorez la répartition des matchs par décennie, puis affinez jusqu'à une saison précise.")

        df_epoques = df_stats.copy()
        df_epoques['_annee_debut'] = df_epoques['Saison'].apply(saison_debut)
        df_epoques = df_epoques.dropna(subset=['_annee_debut']).copy()
        df_epoques['_annee_debut'] = df_epoques['_annee_debut'].astype(int)
        df_epoques['_decennie_num'] = (df_epoques['_annee_debut'] // 10) * 10
        df_epoques['_decennie'] = df_epoques['_decennie_num'].apply(lambda x: f"{x}-{x + 9}")

        decennies = sorted(df_epoques['_decennie_num'].unique().tolist())
        options_decennies = ["Toutes les décennies"] + [f"{d}-{d + 9}" for d in decennies]

        col_filtre_dec, col_filtre_saison = st.columns(2)

        with col_filtre_dec:
            choix_decennie = st.selectbox(
                "Décennie",
                options_decennies,
                key="stats_decennie"
            )

        if choix_decennie == "Toutes les décennies":
            df_decennie = df_epoques.copy()
        else:
            debut_dec = int(choix_decennie[:4])
            df_decennie = df_epoques[df_epoques['_decennie_num'] == debut_dec].copy()

        saisons_disponibles = sorted(
            df_decennie['Saison'].dropna().astype(str).unique().tolist(),
            key=lambda s: saison_debut(s) or 9999
        )

        with col_filtre_saison:
            choix_saison = st.selectbox(
                "Saison / année",
                ["Toutes les saisons"] + saisons_disponibles,
                key=f"stats_saison_{choix_decennie}"
            )

        if choix_saison != "Toutes les saisons":
            df_periode = df_decennie[df_decennie['Saison'].astype(str) == choix_saison].copy()
        else:
            df_periode = df_decennie.copy()

        if choix_decennie == "Toutes les décennies" and choix_saison == "Toutes les saisons":
            df_graph_epoque = (
                df_epoques.groupby(['_decennie_num', '_decennie'])
                .size()
                .reset_index(name='Matchs')
                .sort_values('_decennie_num')
            )
            fig_epoque = px.bar(df_graph_epoque, x='_decennie', y='Matchs', text='Matchs')
            fig_epoque.update_traces(
                marker_color="#b46a28",
                textposition='outside',
                hovertemplate="<b>%{x}</b><br>Matchs : %{y}<extra></extra>"
            )
            fig_epoque.update_layout(xaxis_title="", yaxis_title="Nombre de matchs")
        else:
            df_graph_epoque = (
                df_decennie.groupby('Saison')
                .size()
                .reset_index(name='Matchs')
            )
            df_graph_epoque['_ordre'] = df_graph_epoque['Saison'].apply(lambda s: saison_debut(s) or 9999)
            df_graph_epoque = df_graph_epoque.sort_values('_ordre')

            if choix_saison != "Toutes les saisons":
                df_graph_epoque = df_graph_epoque[df_graph_epoque['Saison'] == choix_saison]

            fig_epoque = px.bar(df_graph_epoque, x='Saison', y='Matchs', text='Matchs')
            fig_epoque.update_traces(
                marker_color="#b46a28",
                textposition='outside',
                hovertemplate="<b>%{x}</b><br>Matchs : %{y}<extra></extra>"
            )
            fig_epoque.update_layout(xaxis_title="", yaxis_title="Nombre de matchs")

        style_graphe(fig_epoque, 390)
        st.plotly_chart(fig_epoque, use_container_width=True, config={'displayModeBar': False})

        # Petit résumé contextuel uniquement lorsque l'utilisateur filtre.
        if choix_decennie != "Toutes les décennies" or choix_saison != "Toutes les saisons":
            r1, r2, r3 = st.columns(3)
            r1.metric("Matchs dans la sélection", f"{len(df_periode):,}".replace(',', ' '))

            if not df_periode.empty and 'Compétition' in df_periode.columns:
                comp_sel = df_periode['Compétition'].dropna().astype(str).str.strip()
                comp_sel = comp_sel[comp_sel != '']
                if not comp_sel.empty:
                    r2.metric("Compétition la plus présente", comp_sel.value_counts().index[0])
                    r3.metric("Nombre de compétitions", comp_sel.nunique())
                else:
                    r2.metric("Compétition la plus présente", "—")
                    r3.metric("Nombre de compétitions", 0)

    st.write("")

    # ---------------------------------------------------------
    # 3. COMPETITIONS + EQUIPES
    # ---------------------------------------------------------
    c1, c2 = st.columns(2)

    with c1:
        with st.container(border=True):
            st.markdown("### 🏆 Les Compétitions du Grenier")
            st.caption("Les 10 compétitions les plus représentées dans la collection.")

            if 'Compétition' in df_stats.columns:
                serie_comp = df_stats['Compétition'].dropna().astype(str).str.strip()
                serie_comp = serie_comp[serie_comp != '']
                df_comp = serie_comp.value_counts().head(10).reset_index()
                df_comp.columns = ['Compétition', 'Matchs']
                fig_comp = top_horizontal(df_comp, 'Matchs', 'Compétition', "#b46a28")
                st.plotly_chart(fig_comp, use_container_width=True, config={'displayModeBar': False})

    with c2:
        with st.container(border=True):
            st.markdown("### 🛡️ Les Locataires du Grenier")
            st.caption("Les 10 équipes ou sélections les plus présentes.")

            df_equipes = equipes_total.value_counts().head(10).reset_index()
            df_equipes.columns = ['Équipe', 'Apparitions']
            fig_equipes = top_horizontal(df_equipes, 'Apparitions', 'Équipe', "#9a5a24")
            st.plotly_chart(fig_equipes, use_container_width=True, config={'displayModeBar': False})

    st.write("")

    # ---------------------------------------------------------
    # 4. GRANDES AFFICHES + DIFFUSEURS
    # ---------------------------------------------------------
    c3, c4 = st.columns(2)

    def generer_affiche_stats(row):
        dom = str(row.get('Domicile', '') or '').strip()
        ext = str(row.get('Extérieur', '') or '').strip()
        if dom in ["Multiplex / Divers", "-", ""] or ext in ["Multiplex / Divers", "-", ""]:
            return None
        equipes_triees = sorted([dom, ext], key=lambda x: supprimer_accents(x).lower())
        return f"{equipes_triees[0]} - {equipes_triees[1]}"

    df_affiche_source = df_stats.copy()
    df_affiche_source['_Affiche_stats'] = df_affiche_source.apply(generer_affiche_stats, axis=1)
    df_affiches = df_affiche_source['_Affiche_stats'].dropna().value_counts().head(10).reset_index()
    df_affiches.columns = ['Affiche', 'Rencontres']

    with c3:
        with st.container(border=True):
            st.markdown("### ⚔️ Les Grandes Affiches")
            st.caption("Les 10 confrontations les plus présentes, domicile et extérieur confondus.")
            fig_affiches = top_horizontal(df_affiches, 'Rencontres', 'Affiche', "#a83d32")
            st.plotly_chart(fig_affiches, use_container_width=True, config={'displayModeBar': False})

    # Les diffuseurs séparés par virgule/point-virgule sont comptés individuellement.
    diffuseurs = []
    if 'Diffuseur' in df_stats.columns:
        for valeur in df_stats['Diffuseur'].dropna().astype(str):
            for diffuseur in re.split(r'\s*[,;]\s*', valeur):
                diffuseur = diffuseur.strip()
                if diffuseur and diffuseur not in ['-', 'nan']:
                    diffuseurs.append(diffuseur)

    df_diff = pd.Series(diffuseurs, dtype=str).value_counts().head(10).reset_index()
    df_diff.columns = ['Diffuseur', 'Matchs']

    with c4:
        with st.container(border=True):
            st.markdown("### 📺 Les Chaînes du Grenier")
            st.caption("Les 10 diffuseurs les plus représentés.")
            if not df_diff.empty:
                fig_diff = top_horizontal(df_diff, 'Matchs', 'Diffuseur', "#556f8f")
                st.plotly_chart(fig_diff, use_container_width=True, config={'displayModeBar': False})
            else:
                st.info("Aucune donnée diffuseur disponible.")

    st.write("")

    # ---------------------------------------------------------
    # 5. FORMATS + RECORDS
    # ---------------------------------------------------------
    c5, c6 = st.columns([1.25, 1])

    df_qual = pd.DataFrame(columns=['Format', 'Quantité'])
    if 'Qualité' in df_stats.columns:
        serie_qual = df_stats['Qualité'].dropna().astype(str).str.strip()
        serie_qual = serie_qual[~serie_qual.isin(['', '-', 'nan'])]
        total_qualites = len(serie_qual)
        df_qual = serie_qual.value_counts().head(8).reset_index()
        df_qual.columns = ['Format', 'Quantité']

    with c5:
        with st.container(border=True):
            st.markdown("### 📼 Les Formats de la Collection")
            st.caption("Les principaux formats et supports de conservation.")
            if not df_qual.empty:
                total_formats = total_qualites if 'total_qualites' in locals() and total_qualites else df_qual['Quantité'].sum()
                df_qual['Part'] = (df_qual['Quantité'] / total_formats * 100).round(1)
                df_qual['Libellé'] = df_qual.apply(
                    lambda r: f"{int(r['Quantité'])}  ·  {r['Part']:.1f}%",
                    axis=1
                )
                fig_qual = px.bar(df_qual, x='Quantité', y='Format', orientation='h', text='Libellé')
                fig_qual.update_traces(
                    marker_color="#707070",
                    textposition='outside',
                    cliponaxis=False,
                    hovertemplate="<b>%{y}</b><br>Quantité : %{x}<extra></extra>"
                )
                fig_qual.update_layout(yaxis={'categoryorder': 'total ascending'}, xaxis_title="", yaxis_title="")
                style_graphe(fig_qual, 390)
                st.plotly_chart(fig_qual, use_container_width=True, config={'displayModeBar': False})
            else:
                st.info("Aucune donnée de format disponible.")

    with c6:
        with st.container(border=True):
            st.markdown("### 🏅 Les Records du Grenier")
            st.caption("Quelques repères rapides sur la collection.")

            comp_record = "—"
            comp_record_nb = 0
            if 'Compétition' in df_stats.columns:
                s = df_stats['Compétition'].dropna().astype(str).str.strip()
                s = s[s != '']
                if not s.empty:
                    comp_record = s.value_counts().index[0]
                    comp_record_nb = int(s.value_counts().iloc[0])

            equipe_record = "—"
            equipe_record_nb = 0
            if not equipes_total.empty:
                equipe_record = equipes_total.value_counts().index[0]
                equipe_record_nb = int(equipes_total.value_counts().iloc[0])

            affiche_record = "—"
            affiche_record_nb = 0
            if not df_affiches.empty:
                affiche_record = str(df_affiches.iloc[0]['Affiche'])
                affiche_record_nb = int(df_affiches.iloc[0]['Rencontres'])

            diff_record = "—"
            diff_record_nb = 0
            if not df_diff.empty:
                diff_record = str(df_diff.iloc[0]['Diffuseur'])
                diff_record_nb = int(df_diff.iloc[0]['Matchs'])

            format_record = "—"
            format_record_nb = 0
            if not df_qual.empty:
                format_record = str(df_qual.iloc[0]['Format'])
                format_record_nb = int(df_qual.iloc[0]['Quantité'])

            records = [
                ("🏆 Compétition n°1", comp_record, f"{comp_record_nb} matchs"),
                ("🛡️ Équipe n°1", equipe_record, f"{equipe_record_nb} apparitions"),
                ("⚔️ Affiche n°1", affiche_record, f"{affiche_record_nb} rencontres"),
                ("📺 Diffuseur n°1", diff_record, f"{diff_record_nb} matchs"),
                ("📼 Format n°1", format_record, f"{format_record_nb} fichiers"),
            ]

            for titre, valeur, detail in records:
                st.markdown(
                    f"""
                    <div style='padding:10px 12px; margin:7px 0; border:1px solid rgba(255,255,255,0.10); border-radius:9px; background:rgba(255,255,255,0.025);'>
                        <div style='font-size:12px; color:#9ca3af; margin-bottom:2px;'>{titre}</div>
                        <div style='font-size:16px; font-weight:700; line-height:1.25;'>{valeur}</div>
                        <div style='font-size:12px; color:#c7c7c7; margin-top:2px;'>{detail}</div>
                    </div>
                    """,
                    unsafe_allow_html=True
                )

# ==========================================
# PAGE ARBORESCENCE (NAVIGATION DYNAMIQUE)
# ==========================================
elif st.session_state.page == 'arborescence':
    
    if len(st.session_state.chemin) > 0:
        cat_principale = st.session_state.chemin[0]
        
        couleur_fond = "#333333" 
        couleur_survol = "#222222"
        
        if cat_principale == "Nations":
            couleur_fond, couleur_survol = "#b8860b", "#8b6508"
        elif cat_principale == "Coupes d'Europe":
            couleur_fond, couleur_survol = "#1a2b4c", "#101a2e"
        elif cat_principale == "Championnats & Coupes":
            couleur_fond, couleur_survol = "#722f37", "#4a1e23"
        elif cat_principale == "Amicaux Internationaux":
            couleur_fond, couleur_survol = "#5b7c6c", "#435b4f"

        st.markdown(f"""
        <style>
        div[data-testid="column"] div.stButton > button {{
            background-color: {couleur_fond} !important;
            border-color: {couleur_fond} !important;
            transition: all 0.2s ease;
        }}
        div[data-testid="column"] div.stButton > button p {{
            color: #ffffff !important;
            font-weight: 500;
        }}
        div[data-testid="column"] div.stButton > button:hover {{
            background-color: {couleur_survol} !important;
            border-color: {couleur_survol} !important;
            transform: scale(1.02);
        }}
        </style>
        """, unsafe_allow_html=True)
    
    noeud_actuel = MENU_ARBO
    for etape in st.session_state.chemin:
        if isinstance(noeud_actuel, dict): noeud_actuel = noeud_actuel[etape]
        elif isinstance(noeud_actuel, list): noeud_actuel = etape

    fil_ariane = " > ".join(st.session_state.chemin)
    st.caption(f"📂 Chemin : {fil_ariane}")
    
    if st.button("⬅️ Retour"):
        if st.session_state.edition_choisie is not None:
            st.session_state.edition_choisie = None
        else:
            st.session_state.chemin.pop()
            if len(st.session_state.chemin) == 0:
                st.session_state.page = 'accueil'
        st.rerun()
        
    st.divider()
    
    if isinstance(noeud_actuel, dict):
        cles = list(noeud_actuel.keys())
        for i in range(0, len(cles), 3):
            cols = st.columns(3)
            for j in range(3):
                if i + j < len(cles):
                    cle = cles[i + j]
                    with cols[j]:
                        if st.button(cle, use_container_width=True):
                            st.session_state.chemin.append(cle)
                            st.rerun()

    elif isinstance(noeud_actuel, list):
        for i in range(0, len(noeud_actuel), 3):
            cols = st.columns(3)
            for j in range(3):
                if i + j < len(noeud_actuel):
                    element = noeud_actuel[i + j]
                    with cols[j]:
                        if st.button(element, use_container_width=True):
                            st.session_state.chemin.append(element)
                            st.rerun()

    elif isinstance(noeud_actuel, str):
        if noeud_actuel.startswith("FILTER_"):
            if noeud_actuel == "FILTER_CDM_FINALE": mask = df['Compétition'].str.contains("Coupe du Monde", na=False, case=False) & ~df['Compétition'].str.contains("Eliminatoires", na=False, case=False)
            elif noeud_actuel == "FILTER_CDM_ELIM": mask = df['Compétition'].str.contains("Eliminatoires Coupe du Monde", na=False, case=False)
            elif noeud_actuel == "FILTER_EURO_FINALE": mask = df['Compétition'].str.contains(r"\bEuro\b|Championnat d'Europe", na=False, case=False, regex=True) & ~df['Compétition'].str.contains("Eliminatoires|Europa|Coupe d'Europe", na=False, case=False, regex=True)
            elif noeud_actuel == "FILTER_EURO_ELIM": mask = df['Compétition'].str.contains(r"Eliminatoires \bEuro\b|Eliminatoires Championnat d'Europe", na=False, case=False, regex=True)
            
            if st.session_state.edition_choisie is None:
                editions = sorted(df[mask]['Compétition'].dropna().unique(), reverse=True)
                if editions:
                    st.subheader("🗓️ Choisissez l'édition :")
                    
                    for i in range(0, len(editions), 4):
                        cols = st.columns(4) 
                        for j in range(4):
                            if i + j < len(editions):
                                ed = editions[i + j]
                                with cols[j]:
                                    if st.button(str(ed), use_container_width=True, key=f"btn_ed_{i+j}"):
                                        st.session_state.edition_choisie = ed
                                        st.rerun()
                else:
                    st.warning("Aucune édition trouvée pour ce choix.")
            else:
                c1, c2 = st.columns([4, 1])
                with c1: st.header(f"📍 {st.session_state.edition_choisie}")
                with c2:
                    cle_logo = nettoyer_nom_equipe(st.session_state.edition_choisie)
                    chemin_logo = DICTIONNAIRE_LOGOS_EQUIPES.get(cle_logo)
                    if chemin_logo and os.path.exists(chemin_logo):
                        st.image(chemin_logo, width=100)
                        
                df_final = df[df['Compétition'] == st.session_state.edition_choisie]
                afficher_resultats(df_final)
        else:
            c1, c2 = st.columns([4, 1])
            with c1: st.header(f"🏆 {noeud_actuel}")
            with c2:
                cle_logo = nettoyer_nom_equipe(noeud_actuel)
                chemin_logo = DICTIONNAIRE_LOGOS_EQUIPES.get(cle_logo)
                if chemin_logo and os.path.exists(chemin_logo):
                    st.image(chemin_logo, width=100)
                    
            mask = df['Compétition'].str.contains(noeud_actuel, na=False, case=False)
            df_final = df[mask].copy()

            st.write("---")
            
            col_saison, col_equipe = st.columns(2)
            
            col_saison_nom = 'Saison' if 'Saison' in df_final.columns else ('Année' if 'Année' in df_final.columns else None)
            
            if col_saison_nom:
                liste_saisons = ["Toutes les saisons"] + sorted(df_final[col_saison_nom].dropna().unique().tolist(), reverse=True)
            else:
                try:
                    df_final['Annee_Extrait'] = df_final['Date'].astype(str).str.extract(r'(\d{4})')
                    liste_saisons = ["Toutes les saisons"] + sorted(df_final['Annee_Extrait'].dropna().unique().tolist(), reverse=True)
                    col_saison_nom = 'Annee_Extrait'
                except:
                    liste_saisons = ["Toutes les saisons"]

            with col_saison:
                saison_choisie = st.selectbox("📅 Filtrer par Saison :", liste_saisons, label_visibility="collapsed")
            
            equipes_presentes = set(df_final['Domicile'].dropna().unique()).union(set(df_final['Extérieur'].dropna().unique()))
            liste_equipes = ["Toutes les équipes"] + sorted(list(equipes_presentes))
            
            with col_equipe:
                equipe_choisie = st.selectbox("⚽ Filtrer par Équipe :", liste_equipes, label_visibility="collapsed")
            
            if saison_choisie != "Toutes les saisons" and col_saison_nom:
                df_final = df_final[df_final[col_saison_nom] == saison_choisie]
                
            if equipe_choisie != "Toutes les équipes":
                df_final = df_final[(df_final['Domicile'] == equipe_choisie) | (df_final['Extérieur'] == equipe_choisie)]
            
            st.markdown(f"<p style='color: #d97706; font-weight: bold; margin-top: 5px;'>🎯 {len(df_final)} match(s) disponible(s) avec ces filtres</p>", unsafe_allow_html=True)
            st.write("---")

            afficher_resultats(df_final)

# ==========================================
# PAGE : DOCUMENTAIRES & ÉMISSIONS
# ==========================================
elif st.session_state.page == 'documentaires':
    st.header("🎞️ Documentaires & Émissions")
    st.markdown("<p style='color: gray; font-size:16px;'>Plongez dans l'histoire à travers les reportages, magazines et documentaires du Grenier.</p>", unsafe_allow_html=True)
    st.write("---")

    if df_docus.empty:
        st.warning("Le catalogue documentaire est actuellement vide ou en cours de chargement.")
    else:
        # --- 🔍 MOTEUR DE RECHERCHE INTUITIF ---
        recherche_doc = st.text_input("🔍 Recherche par mot-clé :", placeholder="Ex: Zidane, Coupe du Monde, Téléfoot, 1998...")
        
        # Filtres avancés
        col_f1, col_f2, col_f3 = st.columns(3)
        
        # Extraction intelligente des listes pour les menus (en gérant les virgules)
        def extraire_liste_unique(colonne):
            valeurs = df_docus[colonne].astype(str).str.split(',').explode().str.strip()
            return sorted([v for v in valeurs.unique() if v != ""])
            
        liste_types = extraire_liste_unique('Type') if 'Type' in df_docus.columns else []
        liste_themes = extraire_liste_unique('Thème') if 'Thème' in df_docus.columns else []
        liste_cibles = extraire_liste_unique('Club-sélection') if 'Club-sélection' in df_docus.columns else []

        with col_f1: f_type = st.multiselect("🏷️ Type :", liste_types)
        with col_f2: f_theme = st.multiselect("🎯 Thème :", liste_themes)
        with col_f3: f_cible = st.multiselect("🏟️ Sujet (Club/Sélection) :", liste_cibles)
        
        st.write("---")
        
        # Application des filtres
        df_docus_filtre = df_docus.copy()
        
        # Filtre texte global
        if recherche_doc:
            recherche_norm = supprimer_accents(recherche_doc).lower()
            mask_doc = pd.Series(False, index=df_docus_filtre.index)
            for col in df_docus_filtre.columns:
                mask_doc = mask_doc | df_docus_filtre[col].astype(str).apply(supprimer_accents).str.lower().str.contains(recherche_norm, na=False)
            df_docus_filtre = df_docus_filtre[mask_doc]
            
        # Filtres déroulants (recherche à l'intérieur des tags)
        if f_type:
            mask_type = df_docus_filtre['Type'].astype(str).apply(lambda x: any(t in x for t in f_type))
            df_docus_filtre = df_docus_filtre[mask_type]
        if f_theme:
            mask_theme = df_docus_filtre['Thème'].astype(str).apply(lambda x: any(t in x for t in f_theme))
            df_docus_filtre = df_docus_filtre[mask_theme]
        if f_cible:
            mask_cible = df_docus_filtre['Club-sélection'].astype(str).apply(lambda x: any(c in x for c in f_cible))
            df_docus_filtre = df_docus_filtre[mask_cible]

        # --- AFFICHAGE DES RÉSULTATS EN TABLEAU CLASSIQUE ---
        st.markdown(f"**🎯 {len(df_docus_filtre)} documentaire(s) trouvé(s)**")
        
        if not df_docus_filtre.empty:
            st.markdown("<p style='color: gray; font-size:14px;'>☑️ Cochez les documentaires dans la première colonne, puis cliquez sur le bouton bleu apparu juste au-dessus du tableau pour les ajouter au panier (2€ / unité).</p>", unsafe_allow_html=True)
            
            bouton_placeholder_doc = st.empty()
            
            # Sélection des colonnes les plus pertinentes à afficher dans le tableau
            colonnes_docus_afficher = [c for c in ['Titre', 'Année', 'Type', 'Thème', 'Club-sélection', 'Personnages clés', 'Diffuseur', 'Durée (min)'] if c in df_docus_filtre.columns]
            
            df_doc_display = df_docus_filtre[colonnes_docus_afficher].copy()
            df_doc_display.insert(0, "Sélection", False)
            
            # Nettoyage visuel de l'année (robuste)
            def nettoyer_annee(val):
                if pd.isna(val): return ""
                val_str = str(val).strip()
                if not val_str or val_str.lower() == 'nan': return ""
                try:
                    # Tente de convertir en nombre entier pour éviter '1998.0'
                    return str(int(float(val_str)))
                except ValueError:
                    # Si c'est du texte (ex: "Années 90"), on l'affiche tel quel
                    return val_str

            if 'Année' in df_doc_display.columns:
                df_doc_display['Année'] = df_doc_display['Année'].apply(nettoyer_annee)
            
            # Génération du tableau interactif
            edited_df_doc = st.data_editor(
                df_doc_display,
                column_config={
                    "Sélection": st.column_config.CheckboxColumn("🛒 Ajouter", default=False)
                },
                disabled=colonnes_docus_afficher,
                hide_index=True,
                use_container_width=True,
                height=500
            )
            
            # Récupération des lignes cochées par l'utilisateur
            selected_docs = edited_df_doc[edited_df_doc["Sélection"] == True]
            
            if len(selected_docs) > 0:
                with bouton_placeholder_doc:
                    if st.button(f"🛒 Ajouter les {len(selected_docs)} documentaire(s) sélectionné(s) au panier", type="primary", use_container_width=True):
                        for index, row in selected_docs.iterrows():
                            titre = str(row.get('Titre', ''))
                            annee = str(row.get('Année', ''))
                            
                            doc_id = f"doc_{titre}_{annee}"
                            in_cart = any(m.get('id_produit') == doc_id for m in st.session_state.panier)
                            
                            if not in_cart:
                                doc_dict = {
                                    'id_produit': doc_id,
                                    'type_produit': 'documentaire',
                                    'Titre': titre,
                                    'Année': annee,
                                    'format_choisi': 'Numérique',
                                    'prix': 2
                                }
                                st.session_state.panier.append(doc_dict)
                        
                        st.rerun()

# ==========================================
# 🛑 PIED DE PAGE (FOOTER GLOBAL)
# ==========================================
st.write("---")

foot_a, foot_b = st.columns([1, 1])

with foot_a:
    st.markdown("<br><p style='color: gray; font-size: 14px;'>© 2026 - Le Grenier du Football<br><i>Archives pour passionnés.</i></p>", unsafe_allow_html=True)

with foot_b:
    st.markdown("**Le Bureau de l'Archiviste**")
    st.markdown("✉️ [legrenierdufootball@hotmail.com](mailto:legrenierdufootball@hotmail.com)")
    
    st.markdown("""
        <div style="display: flex; gap: 15px; margin-top: 10px; align-items: center;">
            <a href="https://www.instagram.com/legrenierdufootball/" target="_blank">
                <img src="https://upload.wikimedia.org/wikipedia/commons/a/a5/Instagram_icon.png" width="30" alt="Instagram">
            </a>
            <a href="https://www.facebook.com/profile.php?id=61584405236853" target="_blank">
                <img src="https://upload.wikimedia.org/wikipedia/commons/b/b8/2021_Facebook_icon.svg" width="30" alt="Facebook">
            </a>
        </div>
    """, unsafe_allow_html=True)