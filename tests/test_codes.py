"""Garde la liste des codes et le plan d'un code : mêmes réponses, sans relire le contenu de tous les articles.

Le Code général des impôts a plus de 23 000 versions d'articles : les relire prenait 31 s, et lister_codes dépassait 40 s.
"""
import contextlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_verify as tv
import install
import legi_common as lc
import search_legi

CGI, TRAVAIL = "LEGITEXT000006069577", "LEGITEXT000006072050"


class Codes(tv.BaseEssai):
    def setUp(self):
        super().setUp()
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier_test = dossier.name
        self.base = os.path.join(dossier.name, "legi.sqlite")
        with contextlib.closing(sqlite3.connect(self.legi)) as source, contextlib.closing(sqlite3.connect(self.base)) as copie:
            source.backup(copie)
            # Même numéro dans deux sections, article abrogé, article à venir : l'ordre et le tri par date comptent.
            for i, (num, chemin, debut, fin) in enumerate((
                    ("2", "Livre II > Titre I", "2000-01-01", None), ("1", "Livre I > Titre I > Chapitre 1", "2000-01-01", None),
                    ("10", "Livre I > Titre II", "2000-01-01", None), ("1", "Annexe > Titre I", "2000-01-01", None),
                    (None, None, None, None), ("3", "Livre II > Titre I", "2000-01-01", "2010-01-01"), ("4", "Livre II > Titre I", "2099-01-01", None))):
                copie.execute("insert into articles(id, base, texte_id, texte_titre, texte_nature, num, num_norm, contenu, date_debut, date_fin, etat, chemin) "
                              "values (?,'legi',?,'Code général des impôts','CODE',?,?,'x',?,?,'VIGUEUR',?)",
                              (f"LEGIARTI9{i:011d}", CGI, num, lc.norm_num(num), debut, fin, chemin))
            copie.commit()

    def lancer(self, *args):
        sortie = io.StringIO()
        with mock.patch.object(sys, "argv", ["search_legi.py", "--db", self.base, *args]), contextlib.redirect_stdout(sortie):
            search_legi.main()
        return sortie.getvalue()

    def requetes(self, *args):
        vues, connecter = [], lc.connect

        def espion(*a, **k):
            con = connecter(*a, **k)
            con.set_trace_callback(vues.append)
            return con
        with mock.patch.object(lc, "connect", espion):
            self.lancer(*args)
        return vues

    def sans_index(self):
        with contextlib.closing(sqlite3.connect(self.base)) as con:
            con.execute("drop index ix_art_plan")
            con.commit()

    def index_present(self):
        with contextlib.closing(sqlite3.connect(self.base)) as con:
            return con.execute("select 1 from sqlite_master where name='ix_art_plan'").fetchone() is not None

    def test_liste_des_codes(self):
        sortie = self.lancer("codes")
        self.assertIn(f"{CGI} | Code général des impôts | état : VIGUEUR", sortie)
        self.assertIn(f"https://www.legifrance.gouv.fr/codes/texte_lc/{TRAVAIL}", sortie)
        self.assertNotIn("Loi n°", sortie)
        self.assertEqual([q for q in self.requetes("codes") if "articles" in q], [])
        self.assertNotIn(TRAVAIL, self.lancer("codes", "impôts"))

    def test_plan_identique_avec_et_sans_index(self):
        self.assertTrue(self.index_present())
        for args in ((CGI,), (TRAVAIL,), (CGI, "--date", "2005-01-01"), (CGI, "--profondeur", "1"), ("LEGITEXT000006068624", "--premier")):
            with self.subTest(args):
                avec = self.lancer("texte", *args)
                self.assertIn("article(s) applicable(s)", avec)
                with contextlib.closing(sqlite3.connect(self.base)) as con:
                    con.execute("drop index ix_art_plan")
                    con.commit()
                    self.assertEqual(avec, self.lancer("texte", *args))
                    con.execute(lc.INDEX_PLAN)
                    con.commit()

    def test_plan_exact(self):
        """Attendus relevés sur la version d'avant l'index : ordre des sections et articles applicables à la date."""
        communs = ["Livre I > Titre I  [1 art. : 1]", "Annexe > Titre I  [1 art. : 1]"]
        for date, nombre, plan in (
                ("2005-01-01", 6, ["(sans section)  [1 art. : None]", *communs, "Livre II > Titre I  [2 art. : 2 à 3]", "Livre I > Titre II  [1 art. : 10]"]),
                ("2026-12-25", 8, ["(sans section)  [4 art. : None à 283]", *communs, "Livre II > Titre I  [1 art. : 2]", "Livre I > Titre II  [1 art. : 10]"])):
            with self.subTest(date):
                sortie = self.lancer("texte", CGI, "--date", date)
                self.assertIn(f"{nombre} article(s) applicable(s) le {date} (10 versions", sortie)
                self.assertEqual([l[4:] for l in sortie.splitlines() if l.startswith("  - ")], plan)

    def test_plan_lu_dans_l_index_seulement(self):
        with contextlib.closing(sqlite3.connect(self.base)) as con:
            lues = [q for q in self.requetes("texte", CGI) if "FROM articles" in q]
            self.assertEqual(len(lues), 2)
            for q in lues:
                self.assertRegex(con.execute("explain query plan " + q).fetchone()[3], r"USING COVERING INDEX \S+ \(texte_id=\?", q)

    def test_index_cree_la_nuit_pas_au_demarrage(self):
        script = os.path.join(os.path.dirname(search_legi.__file__), "update_legi.py")
        cmd = [sys.executable, "-I", script, "--db", self.base, "--bases", "aucune", "--cache", self.dossier_test + "/cache", "--workers", "1"]
        self.sans_index()
        subprocess.run(cmd + ["--sans-index"], check=True, capture_output=True)
        self.assertFalse(self.index_present())
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertTrue(self.index_present())
        for demarrage, attendu in ((True, ("--sans-index",)), (False, ())):
            with mock.patch.object(install, "run") as run, mock.patch.object(install.subprocess, "run"):
                install.mettre_a_jour(demarrage)
            self.assertEqual(run.call_args_list[0].args, ("update_legi.py", *attendu))


if __name__ == "__main__":
    unittest.main()
