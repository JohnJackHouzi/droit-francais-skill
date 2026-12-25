import argparse
import functools
import os
import re
import sqlite3
import sys
import unicodedata
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from juri_common import norm_numero
import eu_common as ec
import legi_common as lc
from search_legi import link_texte
from datetime import date

DATA_DIR = os.path.expanduser(os.environ.get("DROIT_DATA", "~/droit-francais-data"))
LEGI = os.path.join(DATA_DIR, "legi.sqlite")
JURI = os.path.join(DATA_DIR, "juri.sqlite")
EU = os.path.join(DATA_DIR, "eu.sqlite")

ARTICLE_URL = "https://www.legifrance.gouv.fr/codes/article_lc/"
JURI_URL = {"CETATEXT": "https://www.legifrance.gouv.fr/ceta/id/", "CONSTEXT": "https://www.legifrance.gouv.fr/cons/id/", "CNILTEXT": "https://www.legifrance.gouv.fr/cnil/id/"}
EN_VIGUEUR = ("VIGUEUR", "VIGUEUR_DIFF", "VIGUEUR_ETEN", "VIGUEUR_NON_ETEN")
NUM_FREQUENT = 500
TEXTES_AMBIGUS = 20
NATURES = {"code", "loi", "organique", "constitutionnelle", "ordonnance", "decret", "arrete", "decision", "circulaire"}
# L'astérisque fait partie du numéro : « R*194-1 » (décret en Conseil d'État). « LO141 » : loi organique.
NUM_ARTICLE = r"\*{0,2}(?:L\.?\s?O|[LRDA])?\.?\s?\*{0,2}\s?\d[\w\-\. ]*"
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")
ABROGATION_NOTA = re.compile(r"abrog\w*\s+(?:à compter du|à partir du|au|le)\s+(\d{1,2})(?:\s?er)?\s+(%s)\s+(\d{4})" % "|".join(MOIS), re.I)


def connect(path):
    if not os.path.exists(path):
        sys.exit(f"Base absente : {path}")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[‘’«»“”\"'`]", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def norm_num(num):
    s = (num or "").lower().strip()
    s = re.sub(r"^(article|art)\.?\s*", "", s)
    return s.replace(" ", "").replace(" ", "").replace(".", "").replace("º", "").replace("°", "")


def date_fr(d):
    return "/".join(reversed(d.split("-")))


def date_fin_nota(nota):
    """Date d'abrogation écrite dans la Nota (la base n'a pas toujours de date de fin). None s'il y en a plusieurs."""
    dates = {"%s-%02d-%02d" % (a, MOIS.index(m.lower()) + 1, int(j)) for j, m, a in ABROGATION_NOTA.findall(nota or "")}
    return dates.pop() if len(dates) == 1 else None


def statut_article(r, jour):
    """(statut, précision) d'une version d'article à la date de lecture."""
    etat = r["etat"] or ""
    if "MORT_NE" in etat:
        return "ATTENTION version jamais entrée en vigueur", None
    if r["date_debut"] is None and etat == "VIGUEUR_DIFF":
        return "ATTENTION entrée en vigueur différée, date non fixée", "ne s'applique pas encore"
    if r["date_debut"] and r["date_debut"] > jour:
        return (f"ATTENTION entre en vigueur le {date_fr(r['date_debut'])}",
                "ne s'applique pas encore : à citer avec cette date d'entrée en vigueur")
    fin, source = r["date_fin"], ""
    if not fin and etat == "ABROGE_DIFF":
        fin = date_fin_nota(r["nota"])
        source = " d'après la Nota de l'article, à lire : elle peut prévoir des exceptions"
    if fin and fin <= jour:
        return f"ATTENTION plus en vigueur depuis le {date_fr(fin)}", "ne pas citer comme droit en vigueur" + (source and "," + source)
    if etat == "ABROGE_DIFF":
        if fin:
            return "OK", f"en vigueur, abrogation prévue le {date_fr(fin)}{source}"
        return "ATTENTION abrogation programmée, date absente de la base", "lire la Nota de l'article avant de le citer"
    if jour == date.today().isoformat() and etat not in EN_VIGUEUR:
        return "ATTENTION non en vigueur aujourd'hui", None
    return "OK", None


def statut_texte(r, jour):
    """(statut, précision) d'un texte entier. Un texte abrogé « en différé » sans date garde des articles applicables."""
    if r["base"] == "jorf":
        return "OK", "texte publié au Journal officiel : la base ne dit pas s'il est encore en vigueur"
    if r["etat"] == "ABROGE_DIFF" and not r["date_fin"]:
        return "ATTENTION abrogation partielle ou programmée", "des articles peuvent rester applicables : contrôler l'article visé"
    return statut_article(r, jour)


def periode(r, jour):
    if not r["date_debut"]:
        return f"jusqu'au {r['date_fin']}" if r["date_fin"] else "date de début non précisée"
    if r["date_fin"]:
        return f"du {r['date_debut']} au {r['date_fin']}"
    if r["date_debut"] and r["date_debut"] > jour:
        return f"à partir du {r['date_debut']}"
    return f"du {r['date_debut']} à ce jour"


def texte_line(r, jour):
    detail = f"{periode(r, jour)}, {r['etat']}" if r["base"] != "jorf" else f"publié le {date_fr(r['date_publi'])}" if r["date_publi"] else "Journal officiel"
    return f"{r['titrefull'] or r['titre']} ({detail}) [{r['id']}] {link_texte(r['id'], r['base'], r['nature'])}"


def article_line(r, jour):
    legi = ARTICLE_URL if (r["texte_nature"] or "CODE").upper() == "CODE" else "https://www.legifrance.gouv.fr/loda/article_lc/"
    lien = {"LEGIARTI": legi, "JORFARTI": "https://www.legifrance.gouv.fr/loda/article_lc/",
            "KALIARTI": "https://www.legifrance.gouv.fr/conv_coll/article/"}.get(r["id"][:8], "") + r["id"]
    return (f"{r['texte_titre']}, art. {r['num']} (version {periode(r, jour)}, "
            f"{r['etat']}) [{r['id']}] {lien}").strip()


@functools.lru_cache(maxsize=64)
def codes_legi(con, code):
    return [r[0] for r in con.execute(
        "select distinct coalesce(cid, id) from textes indexed by ix_txt_nature where base='legi' and nature='CODE' and titre like ?",
        (f"{code}%",))]


def versions_article(con, code, num, suite="", jour=None):
    """Versions d'un numéro dans les textes dont le titre est `code` (ou commence par `code` si suite vaut « % »)."""
    filtre, params = "and base='legi' and texte_titre like ? ", [code + suite]
    if jour:
        filtre += "and date_debut<=? and (date_fin is null or date_fin>?) "
        params += [jour, jour]
    filtre += "order by date_debut desc"
    if con.execute("select count(*) from articles where num_norm=?", (num,)).fetchone()[0] <= NUM_FREQUENT:
        return con.execute("select * from articles indexed by ix_art_num where num_norm=? " + filtre, (num, *params)).fetchall()
    # Numéro très fréquent (« Code civil 9 ») : passer par les codes et l'index (texte_id, num_norm),
    # sinon des dizaines de milliers d'articles sont lus et le serveur dépasse son délai.
    ids = codes_legi(con, code)
    if not ids:
        return []
    return con.execute(
        "select * from articles indexed by ix_art_texte_num where texte_id in (%s) and num_norm=? %s"
        % (",".join("?" * len(ids)), filtre), (*ids, num, *params)).fetchall()


def versions_par_texte(con, nom, num):
    """Versions d'un numéro dans la loi, le décret... que `nom` désigne. Rien si le nom est trop vague pour le savoir."""
    ids = list({r["cid"] or r["id"] for r in lc.textes_par_titre(con, nom, ("legi",), strict=True)})
    if not ids or len(ids) > TEXTES_AMBIGUS:
        return []
    return con.execute("select * from articles indexed by ix_art_texte_num where texte_id in (%s) and num_norm=? and +base='legi' "
                       "order by date_debut desc" % ",".join("?" * len(ids)), (*ids, num)).fetchall()


def texte_puis_article(ref):
    """« article 8 de la loi n° 78-17 » devient « loi n° 78-17, article 8 », la forme lue par la suite."""
    m = re.match(r"^(?:l['\u2019]\s?)?art(?:icle)?\.?\s*(%s?)\s+(?:du|de la|des|de l['\u2019]|d['\u2019])\s*(.+)$" % NUM_ARTICLE, ref.strip(), re.I)
    return f"{m.group(2)}, article {m.group(1)}" if m else ref


def find_article(con, ref, jour):
    """(versions applicables à la date, autres versions connues quand aucune ne l'est)."""
    if re.fullmatch(r"(LEGIARTI|JORFARTI|KALIARTI)\d+", ref):
        return con.execute("select * from articles where id=?", (ref,)).fetchall(), []
    # « article » écrit en toutes lettres sépare le texte du numéro ; sinon, le premier numéro qui suit le nom.
    m = (re.match(r"^(.+)[\s,]+art(?:icle)?\.?\s*(%s)$" % NUM_ARTICLE, ref.strip(), re.I)
         or re.match(r"^(.*?)[\s,]+(%s)$" % NUM_ARTICLE, ref.strip(), re.I))
    if not m:
        return [], []
    nom, num = m.group(1).strip(" ,"), norm_num(m.group(2))
    if set(lc.mots_titre(nom)) <= NATURES:  # « Loi, article 8 » : laquelle ?
        return [], []
    code = re.sub("['\u2018\u2019\u02bc]", "_", nom)  # « _ » de LIKE : apostrophe droite ou courbe, dans la référence comme dans la base
    # Le texte nommé d'abord : « Code général des impôts 256 » ne doit pas tomber sur l'article 256 de l'annexe III.
    versions = versions_article(con, code, num)
    if not versions:
        arts = versions_article(con, code, num, "%", jour)
        if arts:
            return arts, []
        versions = versions_article(con, code, num, "%") or versions_par_texte(con, nom, num)
    arts = [r for r in versions if r["date_debut"] and r["date_debut"] <= jour and (not r["date_fin"] or r["date_fin"] > jour)]
    return arts, [] if arts else versions


def textes_cites(con, ref):
    """Textes que `ref` désigne en entier (« Loi n° 78-17 du 6 janvier 1978 », « Code civil ») : une ligne par texte."""
    ref = ref.strip()
    if re.fullmatch(r"(?:LEGI|JORF|KALI)TEXT\d{12}", ref):
        return con.execute("select * from textes where id=?", (ref,)).fetchall()
    mots = lc.mots_titre(ref)
    # Un numéro final qui n'est ni l'année ni le numéro du texte vise un article, déjà cherché : ne pas répondre « OK » pour le texte.
    dernier = re.search(r"[\s,]((?:L\.?\s?O|[LRDA])?\.?\s?\d[\w\-.]*)$", ref, re.I)
    if set(mots) <= NATURES or dernier and not re.fullmatch(r"\d{4}", dernier.group(1)) and dernier.group(1) != lc.numero_propre(ref)[0]:
        return []
    rows = [(lc.mots_titre(r["titrefull"] or r["titre"]), r) for r in lc.textes_par_titre(con, ref, ("legi", "jorf"), strict=True)]
    if re.search(r"\bart(?:icle)?\b", ref, re.I):  # « article » ne passe que s'il est dans le titre, à la même place
        rows = [(titre, r) for titre, r in rows if titre[:len(mots)] == mots]
    rows = [(titre, r) for titre, r in rows if titre == mots] or rows
    textes = {}
    for titre, r in rows:  # version consolidée, publication au Journal officiel et rectificatifs : un seul texte
        textes.setdefault((titre[0], r["num"]) if r["num"] else r["cid"] or r["id"], r)
    return list(textes.values())


def version_la_plus_proche(versions, jour):
    """Hors période : la prochaine version à venir, sinon la dernière à avoir été en vigueur."""
    reelles = [r for r in versions if "MORT_NE" not in (r["etat"] or "")]
    a_venir = [r for r in reelles if r["date_debut"] and r["date_debut"] > jour]
    if a_venir:
        return min(a_venir, key=lambda r: r["date_debut"])
    passees = [r for r in reelles if r["date_fin"] and r["date_fin"] <= jour]
    if passees:
        return max(passees, key=lambda r: r["date_fin"])
    return next((r for r in reelles if r["date_debut"] is None and r["etat"] == "VIGUEUR_DIFF"), None)


def find_decision(con, ref):
    if re.fullmatch(r"(JURITEXT|CETATEXT|CONSTEXT|CNILTEXT)\d+", ref):
        return con.execute("select * from decisions where id=?", (ref,)).fetchall()
    if ref.upper().startswith("ECLI:"):
        return con.execute("select * from decisions where ecli=?", (ref.upper(),)).fetchall()
    ref = re.sub(r"^(?:d[ée]cision|arr[êe]t|pourvoi|requ[êe]te)?\s*(?:n[o°]\.?\s*)?", "", ref.strip(), flags=re.I) or ref
    ids = [r[0] for r in con.execute("select id from numeros where num=?", (norm_numero(ref),)).fetchall()]
    court = re.sub(r"\s+(QPC|DC|LP|LOM|L|FNR|ELEC|AN|SEN|D|I|REF|ORGA|PDR|REP)$", "", ref.strip(), flags=re.I)
    if not ids and court != ref.strip():
        ids = [r[0] for r in con.execute("select id from numeros where num=?", (norm_numero(court),)).fetchall()]
    rows = []
    for i in ids[:10]:
        rows += con.execute("select * from decisions where id=?", (i,)).fetchall()
    return rows


def decision_line(r):
    prefix = re.match(r"[A-Z]+", r["id"]).group(0)
    lien = JURI_URL.get(prefix, "https://www.legifrance.gouv.fr/juri/id/") + r["id"]
    parts = [r["juridiction"], r["formation"], r["date"], f"n° {r['numero']}" if r["numero"] else None, r["ecli"]]
    return f"{', '.join(p for p in parts if p)} [{r['id']}] {lien}"


EU_REF = re.compile(r"^(?:ECLI:EU:|[CTF]-\d+/\d{2}\b|[0-9]\d{4}[A-Z]{1,2}\d{4}|1\d{4}[A-Z]/TXT)", re.I)


def find_eu(con, ref):
    """Retourne (doc, partie, num) pour une référence UE, (None, None, None) si ce n'en est pas une."""
    r = ref.strip()
    m = re.match(r"^(.*?)[\s,]+(?:art(?:icle)?\.?\s*)(premier|\d+[a-z]?(?:\s?bis)?)$", r, re.I)
    doc_ref, num = (m.group(1).strip(" ,"), m.group(2)) if m else (r, None)
    celex = ec.celex_de(doc_ref)
    if celex and re.search(r"(r[eè]glement|directive|d[eé]cision)", doc_ref, re.I) and not re.search(
            r"\((UE|CE|CEE|Euratom|PESC)\)|/(UE|CE|CEE)\b", doc_ref, re.I):
        celex = None
    if not celex and not EU_REF.match(doc_ref):
        for c in ec.candidats_numero(doc_ref):
            if con.execute("SELECT 1 FROM docs WHERE celex=?", (c,)).fetchone():
                celex = c
                break
        else:
            return None, None, None
    d = con.execute("SELECT * FROM docs WHERE celex=? OR ecli=? OR affaire=?",
                    (celex or doc_ref.upper(), doc_ref.upper(), doc_ref.upper())).fetchone()
    if d is None:
        return "absent", None, num
    p = None
    if num:
        p = con.execute("SELECT * FROM parties WHERE celex=? AND num_norm=?", (d["celex"], ec.norm_num(num))).fetchone()
    return d, p, num


def eu_line(d, p):
    titre = " ".join((d["titre"] or d["celex"]).split())
    if len(titre) > 140:
        titre = titre[:137] + "..."
    parts = [titre]
    if p is not None:
        parts.append(p["num"] + (" (" + p["titre"] + ")" if p["titre"] else ""))
    if d["affaire"]:
        parts.append("affaire " + d["affaire"])
    if d["ecli"]:
        parts.append(d["ecli"])
    version = " version consolidée au %s," % d["date_version"] if d["date_version"] else ""
    return "%s (%s%s) [CELEX %s] %s" % (", ".join(parts), version.strip(" ,") + ", " if version else "",
                                        d["date"] or "", d["celex"], ec.lien(d["celex"]))


def check_quote(text, quote):
    return fold(quote) in fold(text)


def main():
    ap = argparse.ArgumentParser(
        description="Vérifie que chaque référence juridique citée existe dans les bases locales et imprime la citation canonique.")
    ap.add_argument("refs", nargs="+", help='"Code civil 1240", LEGIARTI..., JURITEXT..., ECLI:..., "21-21.185", "RGPD art. 17", "C-131/12"')
    ap.add_argument("--date", default=date.today().isoformat(), help="date de référence AAAA-MM-JJ (défaut : aujourd'hui)")
    ap.add_argument("--quote", action="append", default=[], help="extrait censé figurer dans la référence (vérifié mot pour mot, accents et casse ignorés)")
    args = ap.parse_args()

    legi, juri = connect(LEGI), (connect(JURI) if os.path.exists(JURI) else None)
    eu = connect(EU) if os.path.exists(EU) else None
    echec = False
    for i, ref in enumerate(args.refs):
        quote = (args.quote[i] if i < len(args.quote) else None) or None
        citee, ref = ref, texte_puis_article(ref)
        if eu is not None:
            d, p, num = find_eu(eu, ref)
            if d == "absent" or (d is not None and num and p is None):
                print(f"[INTROUVABLE] {citee} : absent de la base UE, ne pas citer cette référence")
                echec = True
                continue
            if d is not None:
                print(f"[OK] {eu_line(d, p)}")
                if quote is not None:
                    if p is not None:
                        texte = p["contenu"]
                    else:
                        texte = "\n".join(r[0] for r in eu.execute("SELECT contenu FROM parties WHERE celex=?", (d["celex"],)))
                    ok = check_quote(texte, quote)
                    print(f"       citation {'TROUVÉE' if ok else 'ABSENTE'}")
                    echec |= not ok
                continue
        arts, autres = find_article(legi, ref, args.date)
        decs = [] if arts or juri is None else find_decision(juri, ref)
        if not arts and not decs:
            proche = version_la_plus_proche(autres, args.date)
            arts = [proche] if proche else []
        textes = [] if arts or decs else textes_cites(legi, ref)
        if arts:
            r = arts[0]
            statut, precision = statut_article(r, args.date)
            print(f"[{statut}] {article_line(r, args.date)}")
            if precision:
                print(f"       {precision}")
            echec |= "plus en vigueur" in statut
            if len(arts) > 1:
                print(f"       {len(arts)} articles correspondent, vérifier le texte visé : {', '.join(a['texte_titre'] for a in arts[:4])}")
            if quote is not None:
                ok = check_quote(r["contenu"], quote)
                print(f"       citation {'TROUVÉE' if ok else 'ABSENTE'} dans l'article")
                echec |= not ok
        elif textes:
            if len(textes) > 1:
                print(f"[ATTENTION {len(textes)} textes correspondent] {citee} : préciser le numéro ou le titre")
                for r in textes[:4]:
                    print(f"       {texte_line(r, args.date)}")
                echec = True
                continue
            r = textes[0]
            statut, precision = statut_texte(r, args.date)
            print(f"[{statut}] {texte_line(r, args.date)}")
            if precision:
                print(f"       {precision}")
            echec |= "plus en vigueur" in statut
            if quote is not None:
                print("       citation NON CONTRÔLÉE : préciser l'article d'où elle vient")
                echec = True
        elif decs:
            r = decs[0]
            print(f"[OK] {decision_line(r)}")
            if quote is not None:
                ok = check_quote(f"{r['sommaire'] or ''} {r['contenu'] or ''}", quote)
                print(f"       citation {'TROUVÉE' if ok else 'ABSENTE'} dans la décision")
                echec |= not ok
        else:
            print(f"[INTROUVABLE] {citee} : ne pas citer cette référence")
            echec = True
    sys.exit(1 if echec else 0)


if __name__ == "__main__":
    main()
