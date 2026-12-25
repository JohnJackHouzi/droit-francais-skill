"""Garde la recherche d'un texte par son nom (lire_article, lire_texte, rechercher_loi) : bon texte, et jamais toute la table lue.

La table des textes contient tout le Journal officiel : la parcourir dépassait le délai de 40 s du serveur.
"""
import contextlib
import io
import os
import re
import sqlite3
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_verify as tv
import search_legi
import verify


class Textes(tv.BaseEssai):
    def setUp(self):
        super().setUp()
        self.con = sqlite3.connect(self.legi)
        self.con.row_factory = sqlite3.Row
        self.addCleanup(self.con.close)

    def ids(self, nom, bases=("legi", "kali", "jorf")):
        return [r["id"] for _, r in search_legi.resolve_textes(self.con, nom, bases)]

    def test_nom_de_loi(self):
        for nom in ("Loi n° 78-17 du 6 janvier 1978", "loi 78-17", "78-17", "loi n\u00ba 78\u201117", "Loi informatique et libertés", "loi informatique et liberté", "loi relative à l\u2019informatique",
                    "Loi n° 78-17 du 6 janvier 1978 relative à l'informatique, aux fichiers et aux libertés"):
            with self.subTest(nom):
                self.assertEqual(self.ids(nom), ["LEGITEXT000006068624", "JORFTEXT000000886460"])
        self.assertEqual(self.ids("Constitution")[0], "LEGITEXT000006071194")

    def test_nom_inconnu(self):
        for nom in ("Loi n° 2099-1234 du 5 mars 2099", "Loi n° 78-17 du 12 mars 2004", "Loi sur les licornes", "°", '"'):
            with self.subTest(nom):
                self.assertEqual(self.ids(nom), [])

    def test_codes_inchanges(self):
        self.assertEqual(self.ids("Code du travail"), ["LEGITEXT000006072050"])
        self.assertIn("LEGITEXT000006069577", self.ids("cgi"))

    def test_lire_article_de_loi(self):
        sortie = io.StringIO()
        with mock.patch.object(sys, "argv", ["search_legi.py", "--db", self.legi, "article", "Loi n° 78-17 du 6 janvier 1978", "8", "--date", "2026-12-25"]), \
                contextlib.redirect_stdout(sortie):
            search_legi.main()
        self.assertIn("LEGIARTI000054142440", sortie.getvalue())

    def test_jamais_toute_la_table(self):
        requetes = []
        self.con.set_trace_callback(requetes.append)
        for nom in ("Loi n° 78-17 du 6 janvier 1978", "Loi informatique et libertés", "Loi n° 2099-1234", "Loi sur les licornes", "Constitution"):
            search_legi.resolve_textes(self.con, nom, ("legi", "kali", "jorf"))
        for ref in ("Loi n° 78-17 du 6 janvier 1978, article 8", "Loi n° 2099-1234, article 8", "Loi 8", "Constitution, article 8", "Code civil 8"):
            with mock.patch.object(verify, "NUM_FREQUENT", 0):
                verify.find_article(self.con, ref, "2026-12-25")
        for ref in ("Loi n° 78-17 du 6 janvier 1978", "Loi n° 2099-1234", "Loi du 6 juillet 1989", "Code général des impôts", "Constitution", "LEGITEXT000006068624"):
            verify.textes_cites(self.con, ref)
        self.con.set_trace_callback(None)
        lectures = {q for q in requetes if re.match(r"\s*select", q, re.I) and not q.lstrip().startswith("--")}
        self.assertGreater(len(lectures), 5)
        for q in lectures:
            for ligne in self.con.execute("explain query plan " + q):
                # « (base=?) » seul : l'index ne trie que par base, donc toute la base est lue.
                self.assertNotRegex(ligne["detail"], r"^SCAN (textes|articles)( |$)(?!VIRTUAL)|\(base=\?\)", q)


if __name__ == "__main__":
    unittest.main()
