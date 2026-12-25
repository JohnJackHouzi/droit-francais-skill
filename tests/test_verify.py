"""Garde les réponses de scripts/verify.py (outil verifier_references).

Lancer : python3 -m unittest discover tests
Petite base construite avec les vrais identifiants, dates, états et Notas de Légifrance, relevés le 25/12/2026.
La date du jour est figée : le test donne le même résultat après le 01/01/2027.
"""
import contextlib
import datetime
import io
import os
import sqlite3
import sys
import tempfile
import unittest
import warnings
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import legi_common as lc
import verify

CGI, CGI3 = ("LEGITEXT000006069577", "Code général des impôts"), ("LEGITEXT000006069574", "Code général des impôts, annexe III")
LPF = ("LEGITEXT000006069583", "Livre des procédures fiscales")
CIBS = ("LEGITEXT000044595989", "Code des impositions sur les biens et services")
TRAVAIL = ("LEGITEXT000006072050", "Code du travail")
ELECTORAL, URBANISME = ("LEGITEXT000006070239", "Code électoral"), ("LEGITEXT000006074075", "Code de l'urbanisme")
# Lois et décrets : (texte d'origine, titre), puis leur numéro dans LOIS.
LOI78 = ("JORFTEXT000000886460", "Loi n° 78-17 du 6 janvier 1978 relative à l'informatique, aux fichiers et aux libertés")
LOI89 = ("JORFTEXT000000509310", "Loi n° 89-462 du 6 juillet 1989 tendant à améliorer les rapports locatifs et portant modification de la loi n° 86-1290 du 23 décembre 1986")
CONSTITUTION = ("JORFTEXT000000571356", "Constitution du 4 octobre 1958")
LOIS = [
    # texte, identifiant consolidé, nature, numéro
    (LOI78, "LEGITEXT000006068624", "LOI", "78-17"),
    (LOI89, "LEGITEXT000006069108", "LOI", "89-462"),
    (CONSTITUTION, "LEGITEXT000006071194", "CONSTITUTION", None),
]
NOTA_283 = ("Conformément à l'article 1 du Décret n° 2026-177 du 11 mars 2026, ces dispositions entrent en vigueur le lendemain "
            "de la publication dudit décret, soit le 14 mars 2026.\nConformément au 27° de l’article 9, à l'article 15 et à "
            "l’article 49 de l’ordonnance n° 2025-1247 du 17 décembre 2025, ces dispositions, à l’exception de celles "
            "mentionnées à la première colonne du tableau de l’article 15, sont abrogées à compter du 1er janvier 2027.")

ARTICLES = [
    # texte, numéro, identifiant, début, fin, état, Nota, extrait
    (CGI, "283", "LEGIARTI000051214570", "2026-03-14", None, "ABROGE_DIFF", NOTA_283, "la taxe est acquittée par le preneur."),
    (CGI, "259 B", "LEGIARTI000023412175", "2011-01-01", "2027-01-01", "ABROGE_DIFF", None, "Prestations de publicité ;"),
    (CGI, "256", "LEGIARTI000044983615", "2022-01-01", "2027-01-01", "ABROGE_DIFF", None, "Sont soumises à la taxe"),
    (CGI3, "256", "LEGIARTI000026849599", "2013-01-01", None, "VIGUEUR", None, "annexe"),
    (LPF, "R*194-1", "LEGIARTI000006316300", "2004-06-01", None, "VIGUEUR", None, "en démontrant son caractère exagéré."),
    (LPF, "R*57-1", "LEGIARTI000019271343", "2008-08-01", None, "VIGUEUR", None, "dans un délai de trente jours"),
    (CIBS, "L211-96", "LEGIARTI000053105173", "2026-09-01", "2026-07-29", "MODIFIE_MORT_NE", None, "version mort-née"),
    (CIBS, "L211-96", "LEGIARTI000054526688", "2027-01-01", None, "VIGUEUR_DIFF", None, "situé en territoire tiers."),
    (TRAVAIL, "L122-4", "LEGIARTI000006646841", "1974-09-29", "1991-01-20", "MODIFIE", None, "ancienne version"),
    (TRAVAIL, "L122-4", "LEGIARTI000006646842", "1991-01-20", "2008-05-01", "ABROGE", None, "dernière version"),
    (ELECTORAL, "LO141", "LEGIARTI000052081098", "2026-01-01", None, "VIGUEUR", None, "mandat"),
    (LOI78, "8", "LEGIARTI000054142440", "2026-05-28", "2029-01-01", "ABROGE_DIFF", None, "La Commission nationale de l'informatique et des libertés"),
    (LOI89, "25-8", "LEGIARTI000047900072", "2023-07-29", None, "VIGUEUR", None, "logements meublés"),
    (CONSTITUTION, "8", "LEGIARTI000006527467", "1958-10-05", None, "VIGUEUR", None, "Le Président de la République nomme le Premier ministre."),
    (URBANISME, "L111-1", "LEGIARTI000031210169", "2016-01-01", None, "VIGUEUR", None, "règlement national d'urbanisme"),
]


class Jour(datetime.date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 25)


class BaseEssai(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dossier = tempfile.TemporaryDirectory()
        cls.legi = os.path.join(cls.dossier.name, "legi.sqlite")
        con = sqlite3.connect(cls.legi)
        con.executescript(lc.SCHEMA + lc.INDEXES)
        lois = {t for t, _, _, _ in LOIS}
        natures = {t[0]: nature for t, _, nature, _ in LOIS}
        for tid, titre in {a[0] for a in ARTICLES} - lois:
            con.execute("insert into textes(id, cid, base, nature, titre, titrefull, etat) values (?,?,'legi','CODE',?,?,'VIGUEUR')", (tid, tid, titre, titre))
        for (cid, titre), consolide, nature, num in LOIS:
            for tid, base, etat in ((consolide, "legi", "VIGUEUR"), (cid, "jorf", None)):
                con.execute("insert into textes(id, cid, base, nature, titre, titrefull, num, etat) values (?,?,?,?,?,?,?,?)",
                            (tid, cid, base, nature, titre, titre, num, etat))
        for (tid, titre), num, aid, debut, fin, etat, nota, contenu in ARTICLES:
            con.execute("insert into articles(id, base, texte_id, texte_titre, texte_nature, num, num_norm, contenu, nota, date_debut, date_fin, etat) "
                        "values (?,'legi',?,?,?,?,?,?,?,?,?,?)",
                        (aid, tid, titre, natures.get(tid, "CODE"), num, lc.norm_num(num), contenu, nota, debut, fin, etat))
        lc.finalize(con)
        con.commit()
        con.close()

    @classmethod
    def tearDownClass(cls):
        cls.dossier.cleanup()

    def setUp(self):
        warnings.simplefilter("ignore", ResourceWarning)


class VerifierReferences(BaseEssai):
    def verifier(self, *args):
        """(sortie, code retour) de la commande, telle que le serveur la lance."""
        absente = os.path.join(self.dossier.name, "absente.sqlite")
        sortie = io.StringIO()
        with mock.patch.multiple(verify, LEGI=self.legi, JURI=absente, EU=absente, date=Jour), \
                mock.patch.object(sys, "argv", ["verify.py", *args]), contextlib.redirect_stdout(sortie), \
                self.assertRaises(SystemExit) as fin:
            verify.main()
        return sortie.getvalue(), fin.exception.code

    def test_abrogation_a_venir_encore_applicable(self):
        for ref, aid in (("Code général des impôts 283", "LEGIARTI000051214570"), ("Code général des impôts 259 B", "LEGIARTI000023412175")):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertTrue(sortie.startswith("[OK] Code général des impôts, art. "), sortie)
                self.assertIn(aid, sortie)
                self.assertIn("abrogation prévue le 01/01/2027", sortie)
                self.assertEqual(code, 0)

    def test_abrogation_echue(self):
        for ref in ("Code général des impôts 283", "Code général des impôts 259 B", "Code général des impôts 256"):
            for jour in ("2027-01-01", "2027-02-01"):
                with self.subTest(ref, jour=jour):
                    sortie, code = self.verifier(ref, "--date", jour)
                    self.assertIn("[ATTENTION plus en vigueur depuis le 01/01/2027] Code général des impôts, art.", sortie)
                    self.assertEqual(code, 1)

    def test_asterisque(self):
        for ref in ("Livre des procédures fiscales R*194-1", "Livre des procédures fiscales, art. R* 194-1",
                    "Livre des procédures fiscales R.*194-1", "Livre des procédures fiscales R*57-1"):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertTrue(sortie.startswith("[OK] Livre des procédures fiscales, art. R*"), sortie)
                self.assertEqual(code, 0)

    def test_article_de_loi_organique(self):
        for ref in ("Code électoral LO141", "Code électoral L.O. 141", "Code électoral, article LO 141"):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertTrue(sortie.startswith("[OK] Code électoral, art. LO141 "), sortie)
                self.assertEqual(code, 0)
        # L141 et LO141 sont deux numéros différents : l'un ne vaut pas pour l'autre.
        self.assertIn("INTROUVABLE", self.verifier("Code électoral L141")[0])

    def test_apostrophe_courbe(self):
        for ref in ("Code de l\u2019urbanisme L111-1", "Code de l'urbanisme L111-1"):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertTrue(sortie.startswith("[OK] Code de l'urbanisme, art. L111-1 "), sortie)
                self.assertEqual(code, 0)

    def test_pas_encore_en_vigueur(self):
        ref = "Code des impositions sur les biens et services L211-96"
        sortie, code = self.verifier(ref, "--quote", "situé en territoire tiers")
        self.assertIn("[ATTENTION entre en vigueur le 01/01/2027]", sortie)
        self.assertIn("LEGIARTI000054526688", sortie)
        self.assertIn("citation TROUVÉE", sortie)
        self.assertNotIn("INTROUVABLE", sortie)
        self.assertEqual(code, 0)
        self.assertTrue(self.verifier(ref, "--date", "2027-01-01")[0].startswith("[OK]"))

    def test_reference_inventee(self):
        for ref in ("Code du travail L9999-99", "Livre des procédures fiscales R*999-1", "Code imaginaire 283",
                    "Code électoral LO9999", "Code de l\u2019urbanisme L9999-1"):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertEqual(sortie, f"[INTROUVABLE] {ref} : ne pas citer cette référence\n")
                self.assertEqual(code, 1)

    def test_article_abroge(self):
        sortie, code = self.verifier("Code du travail L122-4")
        self.assertIn("[ATTENTION plus en vigueur depuis le 01/05/2008]", sortie)
        self.assertIn("LEGIARTI000006646842", sortie)
        self.assertIn("ne pas citer comme droit en vigueur", sortie)
        self.assertEqual(code, 1)
        self.assertTrue(self.verifier("Code du travail L122-4", "--date", "2000-01-01")[0].startswith("[OK]"))

    def test_article_de_loi(self):
        for ref in ("Loi n° 78-17 du 6 janvier 1978, article 8", "Loi n° 78-17 du 6 janvier 1978 article 8", "Loi 78-17, art. 8",
                    "article 8 de la loi n° 78-17 du 6 janvier 1978", "LOI n°78-17 du 6 janvier 1978 relative à l\u2019informatique, aux fichiers et aux libertés, article 8"):
            with self.subTest(ref):
                sortie, code = self.verifier(ref)
                self.assertTrue(sortie.startswith("[OK] Loi n° 78-17 du 6 janvier 1978"), sortie)
                self.assertIn("https://www.legifrance.gouv.fr/loda/article_lc/LEGIARTI000054142440", sortie)
                self.assertEqual(code, 0)
        for ref in ("Loi n° 89-462 du 6 juillet 1989 article 25-8", "Loi 89-462, article 25-8", "l'article 25-8 de la loi n° 89-462"):
            with self.subTest(ref):
                self.assertIn("LEGIARTI000047900072", self.verifier(ref)[0])
        self.assertTrue(self.verifier("Constitution, article 8")[0].startswith("[OK] Constitution du 4 octobre 1958"))

    def test_article_de_loi_invente(self):
        for ref in ("Loi n° 2099-1234 du 5 mars 2099, article 8", "Loi n° 78-17 du 12 mars 2004, article 8", "Décret n° 78-17, article 8",
                    "Loi n° 78-17 du 6 janvier 1978, article 999", "article 999 de la loi n° 78-17", "Loi, article 8"):
            with self.subTest(ref):
                self.assertEqual(self.verifier(ref), (f"[INTROUVABLE] {ref} : ne pas citer cette référence\n", 1))

    def test_article_avant_le_texte(self):
        for ref, aid in (("article 283 du Code général des impôts", "LEGIARTI000051214570"), ("l'article L111-1 du code de l'urbanisme", "LEGIARTI000031210169"),
                         ("article R*194-1 du Livre des procédures fiscales", "LEGIARTI000006316300")):
            with self.subTest(ref):
                self.assertIn(aid, self.verifier(ref)[0])

    def test_numero_frequent(self):
        with mock.patch.object(verify, "NUM_FREQUENT", 0):
            self.test_abrogation_a_venir_encore_applicable()
            self.test_abrogation_echue()
            self.test_article_de_loi_organique()
            self.test_apostrophe_courbe()
            self.test_article_de_loi()
            self.test_article_de_loi_invente()
            self.test_pas_encore_en_vigueur()
            self.test_reference_inventee()

    def test_date_de_la_nota(self):
        self.assertEqual(verify.date_fin_nota(NOTA_283), "2027-01-01")
        self.assertIsNone(verify.date_fin_nota("Le 3° est abrogé le 2 mars 2020. Article abrogé à compter du 1er janvier 2027."))
        self.assertIsNone(verify.date_fin_nota(None))


if __name__ == "__main__":
    unittest.main()
