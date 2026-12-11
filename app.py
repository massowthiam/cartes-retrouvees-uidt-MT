"""
Cartes retrouvées - UIDT (Université Iba Der Thiam de Thiès)
Site Flask : déclarer une carte d'étudiant trouvée, chercher la sienne, la récupérer.
Lancer :  python app.py   puis ouvrir http://127.0.0.1:5000
"""
import json
import os
import re
import secrets
import sqlite3
import unicodedata
from datetime import date, datetime

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)

BASE = os.path.dirname(os.path.abspath(__file__))
# Dossier où la base est gardée. Sur un hébergeur qui efface le disque à chaque
# redémarrage, pointe DATA_DIR vers un dossier persistant (disque/volume).
DATA_DIR = os.environ.get("DATA_DIR", BASE)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cartes.db")
CHAMPS_SAUVEGARDE = ("nom", "numero", "ufr", "lieu", "date_trouvee", "finder_nom",
                     "finder_tel", "remarque", "statut", "cree_le")

app = Flask(__name__)
# À changer avant de mettre le site en ligne (variables d'environnement)
app.secret_key = os.environ.get("SECRET_KEY", "change-moi-avant-la-mise-en-ligne")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "uidt-admin")


# ---------- Base de données ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def fermer_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cartes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL,
            numero TEXT,
            ufr TEXT,
            lieu TEXT NOT NULL,
            date_trouvee TEXT NOT NULL,
            finder_nom TEXT,
            finder_tel TEXT NOT NULL,
            remarque TEXT,
            statut TEXT NOT NULL DEFAULT 'trouvee',
            cree_le TEXT NOT NULL
        )"""
    )
    conn.commit()
    conn.close()


# ---------- Sécurité simple (jeton CSRF) ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def verifier_csrf():
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
        abort(400)


# ---------- Filtres d'affichage ----------
@app.template_filter("masque")
def masque(numero):
    """Cache le numéro de carte sauf les 3 derniers caractères."""
    if not numero:
        return "non lisible"
    if len(numero) <= 3:
        return numero
    return "•" * (len(numero) - 3) + numero[-3:]


@app.template_filter("jour")
def jour(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return iso


# ---------- Outils ----------
def normaliser(texte):
    texte = unicodedata.normalize("NFD", texte or "")
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return texte.lower().strip()


def chiffres(tel):
    return re.sub(r"\D", "", tel or "")


def lien_whatsapp(tel):
    d = chiffres(tel)
    if len(d) == 9:
        d = "221" + d
    return f"https://wa.me/{d}"


app.jinja_env.globals["lien_whatsapp"] = lien_whatsapp


def rechercher(q):
    lignes = db().execute(
        "SELECT * FROM cartes WHERE statut = 'trouvee' ORDER BY date_trouvee DESC, id DESC"
    ).fetchall()
    mots = normaliser(q).split()
    if not mots:
        return lignes
    resultat = []
    for c in lignes:
        meule = normaliser(f"{c['nom']} {c['numero'] or ''} {c['ufr'] or ''}")
        if all(m in meule for m in mots):
            resultat.append(c)
    return resultat


# ---------- Pages publiques ----------
@app.route("/")
def accueil():
    q = request.args.get("q", "").strip()
    cartes = rechercher(q)
    total = db().execute("SELECT COUNT(*) FROM cartes WHERE statut='trouvee'").fetchone()[0]
    return render_template("accueil.html", q=q, cartes=cartes[:60], total=total)


@app.route("/declarer", methods=["GET", "POST"])
def declarer():
    champs = {k: "" for k in ("nom", "numero", "ufr", "lieu", "finder_nom", "finder_tel", "remarque")}
    champs["date_trouvee"] = date.today().isoformat()
    erreurs = []
    if request.method == "POST":
        for k in list(champs):
            champs[k] = request.form.get(k, "").strip()[:200]
        if len(champs["nom"]) < 3:
            erreurs.append("Écris le nom complet tel qu'il apparaît sur la carte.")
        if not champs["lieu"]:
            erreurs.append("Indique où tu as trouvé la carte.")
        if len(chiffres(champs["finder_tel"])) < 9:
            erreurs.append("Entre un numéro de téléphone valide (9 chiffres au moins).")
        try:
            if datetime.strptime(champs["date_trouvee"], "%Y-%m-%d").date() > date.today():
                erreurs.append("La date ne peut pas être dans le futur.")
        except ValueError:
            erreurs.append("La date n'est pas valide.")
        if not erreurs:
            cur = db().execute(
                """INSERT INTO cartes (nom, numero, ufr, lieu, date_trouvee, finder_nom,
                   finder_tel, remarque, cree_le) VALUES (?,?,?,?,?,?,?,?,?)""",
                (champs["nom"], champs["numero"], champs["ufr"], champs["lieu"],
                 champs["date_trouvee"], champs["finder_nom"], champs["finder_tel"],
                 champs["remarque"], datetime.now().isoformat(timespec="seconds")),
            )
            db().commit()
            flash("Merci ! La carte est publiée, son propriétaire pourra te contacter.", "ok")
            return redirect(url_for("carte", carte_id=cur.lastrowid))
    return render_template("declarer.html", c=champs, erreurs=erreurs, aujourdhui=date.today().isoformat())


@app.route("/carte/<int:carte_id>")
def carte(carte_id):
    c = db().execute("SELECT * FROM cartes WHERE id = ?", (carte_id,)).fetchone()
    if c is None:
        abort(404)
    return render_template("carte.html", c=c)


# ---------- Administration ----------
def admin_requis():
    if not session.get("admin"):
        abort(403)


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST" and not session.get("admin"):
        if secrets.compare_digest(request.form.get("mot_de_passe", ""), ADMIN_PASSWORD):
            session["admin"] = True
            return redirect(url_for("admin"))
        flash("Mot de passe incorrect.", "erreur")
    if not session.get("admin"):
        return render_template("admin_connexion.html")
    cartes = db().execute("SELECT * FROM cartes ORDER BY statut, id DESC").fetchall()
    return render_template("admin.html", cartes=cartes)


@app.post("/admin/deconnexion")
def deconnexion():
    session.pop("admin", None)
    return redirect(url_for("accueil"))


@app.post("/admin/carte/<int:carte_id>/rendue")
def marquer_rendue(carte_id):
    admin_requis()
    db().execute("UPDATE cartes SET statut='rendue' WHERE id=?", (carte_id,))
    db().commit()
    flash("Carte marquée comme rendue.", "ok")
    return redirect(url_for("admin"))


@app.post("/admin/carte/<int:carte_id>/supprimer")
def supprimer(carte_id):
    admin_requis()
    db().execute("DELETE FROM cartes WHERE id=?", (carte_id,))
    db().commit()
    flash("Annonce supprimée.", "ok")
    return redirect(url_for("admin"))


@app.get("/admin/export")
def exporter():
    """Télécharge toutes les cartes (sauvegarde JSON)."""
    admin_requis()
    lignes = db().execute("SELECT * FROM cartes ORDER BY id").fetchall()
    donnees = [{k: l[k] for k in CHAMPS_SAUVEGARDE} for l in lignes]
    return Response(
        json.dumps(donnees, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=cartes-sauvegarde.json"},
    )


@app.post("/admin/import")
def importer():
    """Remet des cartes depuis une sauvegarde JSON (sans créer de doublons)."""
    admin_requis()
    fichier = request.files.get("sauvegarde")
    try:
        donnees = json.loads(fichier.read().decode("utf-8"))
        assert isinstance(donnees, list)
    except Exception:
        flash("Fichier de sauvegarde invalide.", "erreur")
        return redirect(url_for("admin"))
    ajoutees = 0
    for d in donnees:
        if not isinstance(d, dict) or not d.get("nom") or not d.get("finder_tel"):
            continue
        deja = db().execute(
            "SELECT 1 FROM cartes WHERE nom=? AND finder_tel=? AND cree_le=?",
            (d.get("nom"), d.get("finder_tel"), d.get("cree_le")),
        ).fetchone()
        if deja:
            continue
        valeurs = [str(d.get(k) or "")[:200] for k in CHAMPS_SAUVEGARDE]
        valeurs[CHAMPS_SAUVEGARDE.index("statut")] = (
            "rendue" if d.get("statut") == "rendue" else "trouvee")
        valeurs[CHAMPS_SAUVEGARDE.index("lieu")] = valeurs[CHAMPS_SAUVEGARDE.index("lieu")] or "—"
        valeurs[CHAMPS_SAUVEGARDE.index("date_trouvee")] = (
            valeurs[CHAMPS_SAUVEGARDE.index("date_trouvee")] or date.today().isoformat())
        valeurs[CHAMPS_SAUVEGARDE.index("cree_le")] = (
            valeurs[CHAMPS_SAUVEGARDE.index("cree_le")] or datetime.now().isoformat(timespec="seconds"))
        db().execute(
            f"INSERT INTO cartes ({','.join(CHAMPS_SAUVEGARDE)}) VALUES ({','.join('?' * len(CHAMPS_SAUVEGARDE))})",
            valeurs,
        )
        ajoutees += 1
    db().commit()
    flash(f"{ajoutees} carte(s) remise(s) en ligne.", "ok")
    return redirect(url_for("admin"))


@app.errorhandler(404)
def page_introuvable(_e):
    return render_template("erreur.html", titre="Page introuvable",
                           texte="Cette page n'existe pas ou la carte a été supprimée."), 404


@app.errorhandler(403)
def interdit(_e):
    return render_template("erreur.html", titre="Accès refusé",
                           texte="Connecte-toi d'abord à l'espace d'administration."), 403


@app.errorhandler(400)
def requete_invalide(_e):
    return render_template("erreur.html", titre="Formulaire expiré",
                           texte="Recharge la page puis réessaie."), 400


init_db()

if __name__ == "__main__":
    app.run(debug=True)
