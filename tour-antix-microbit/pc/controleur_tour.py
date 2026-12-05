#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Controleur de la tour antiX, cote PC (Windows ou Linux Mint).

Necessite : Python 3 + pyserial  (pip install pyserial)
Le micro:bit "TELECOMMANDE" doit etre branche en USB a ce PC ; il relaie
par radio vers le micro:bit "TOUR" de la tour, lui-meme relie en USB au
daemon Python (tour/daemon.py).

Fonctions :
  - Explorateur de fichiers distant (liste, telechargement, envoi,
    suppression, nouveau dossier, renommage)
  - Terminal a distance (les commandes "cd" sont memorisees sur la tour)
  - Allumage / extinction forcee / arret propre
  - Taches planifiees (la micro:bit de la tour allume la machine et
    lance la commande a l'heure demandee, meme si le PC est eteint)
"""

import base64
import json
import os
import queue
import sys
import threading
import time
import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    print("Module pyserial manquant. Installez-le avec :  pip install pyserial")
    sys.exit(1)

CHUNK = 128
FICHIER_TACHES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "taches.json")
FICHIER_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


class TourErreur(Exception):
    pass


class Lien:
    """Liaison serie avec le micro:bit telecommande + protocole de commande."""

    def __init__(self):
        self.ser = None
        self.verrou = threading.Lock()
        self.file_lect = queue.Queue()
        self.evenements = queue.Queue()
        self.connecte = False
        self.fil_lecture = None

    def ports_disponibles(self):
        return sorted(p.device for p in list_ports.comports())

    def connecter(self, port):
        self.ser = serial.Serial(port, 115200, timeout=0.1)
        self.connecte = True
        self.fil_lecture = threading.Thread(target=self.boucle_lecture, daemon=True)
        self.fil_lecture.start()

    def deconnecter(self):
        self.connecte = False
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def envoyer(self, ligne):
        if not self.connecte:
            raise TourErreur("Non connecte")
        with self.verrou:
            try:
                self.ser.write((ligne + "\n").encode("utf-8", errors="replace"))
                self.ser.flush()
            except Exception as e:
                raise TourErreur("Liaison serie perdue : %s" % e)

    def boucle_lecture(self):
        while self.connecte:
            try:
                brut = self.ser.readline()
            except Exception:
                self.evenements.put(("deconnecte", "Liaison serie perdue"))
                return
            if not brut:
                continue
            ligne = brut.decode("utf-8", errors="replace").strip()
            if not ligne:
                continue
            if ligne.startswith("@"):
                self.traiter_microbit(ligne)
            else:
                self.file_lect.put(ligne)

    def traiter_microbit(self, ligne):
        p = ligne.split("|")
        if p[0] == "@STAT":
            etat = p[1] if len(p) > 1 else "?"
            heure = p[2] if len(p) > 2 else ""
            self.evenements.put(("stat", (etat, heure)))
        else:
            self.evenements.put(("log", ligne))

    def purger(self):
        while True:
            try:
                l = self.file_lect.get_nowait()
                self.evenements.put(("log", "? " + l[:80]))
            except queue.Empty:
                return

    def commande(self, op, ligne, inactivite=6.0, essais=3):
        """Envoie une commande, collecte les DAT| jusqu'a OK|<op>|... 
        Timeout d'inactivite (une reponse relance le chronometre) puis
        retransmission. Retourne (liste des DAT, reste de la ligne OK)."""
        for _ in range(essais):
            self.purger()
            self.envoyer(ligne)
            datas = []
            dernier = time.time()
            while time.time() - dernier < inactivite:
                try:
                    l = self.file_lect.get(timeout=0.2)
                except queue.Empty:
                    continue
                dernier = time.time()
                p = l.split("|")
                if p[0] == "DAT":
                    datas.append("|".join(p[1:]))
                    continue
                if p[0] == "OK" and len(p) >= 2 and p[1] == op:
                    return datas, "|".join(p[2:])
                if p[0] == "ERR" and len(p) >= 2 and p[1] == op:
                    raise TourErreur("|".join(p[2:]) or "erreur inconnue")
                self.evenements.put(("log", "? " + l[:80]))
        raise TourErreur("Pas de reponse de la tour (verifiez le micro:bit de la tour)")


class Application(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Controleur de tour antiX (micro:bit)")
        self.geometry("980x640")
        self.lien = Lien()
        self.chemin_distant = "~"
        self.chemin_local = os.path.expanduser("~")
        self.entrees_distantes = []
        self.entrees_locales = []
        self.taches = self.charger_taches()
        self.statut_var = tk.StringVar(value="Deconnecte")
        self.etat_tour = "?"

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)
        self.creer_onglet_fichiers()
        self.creer_onglet_terminal()
        self.creer_onglet_alimentation()
        self.creer_onglet_taches()
        self.creer_barre()

        self.after(100, self.pomper_evenements)
        threading.Thread(target=self.boucle_statut, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self.fermer)

    # ------------------------------------------------------------------
    # Barre de connexion
    # ------------------------------------------------------------------
    def creer_barre(self):
        barre = ttk.Frame(self)
        barre.pack(side="bottom", fill="x")
        ttk.Label(barre, text="Port du micro:bit :").pack(side="left", padx=4)
        self.combo_port = ttk.Combobox(barre, width=14, values=self.lien.ports_disponibles())
        dernier = self.charger_config().get("port")
        if dernier:
            self.combo_port.set(dernier)
        elif self.combo_port["values"]:
            self.combo_port.set(self.combo_port["values"][0])
        self.combo_port.pack(side="left", padx=2)
        ttk.Button(barre, text="Actualiser", width=10,
                   command=lambda: self.combo_port.configure(values=self.lien.ports_disponibles())).pack(side="left", padx=2)
        self.bouton_connexion = ttk.Button(barre, text="Connexion", width=12, command=self.basculer_connexion)
        self.bouton_connexion.pack(side="left", padx=2)
        self.label_statut = ttk.Label(barre, textvariable=self.statut_var, anchor="w")
        self.label_statut.pack(side="left", fill="x", expand=True, padx=8)

    def basculer_connexion(self):
        if self.lien.connecte:
            self.lien.deconnecter()
            self.statut_var.set("Deconnecte")
            self.bouton_connexion.configure(text="Connexion")
            return
        port = self.combo_port.get().strip()
        if not port:
            messagebox.showwarning("Port", "Choisissez d'abord le port du micro:bit.")
            return
        try:
            self.lien.connecter(port)
            self.sauver_config({"port": port})
            self.bouton_connexion.configure(text="Deconnexion")
            self.statut_var.set("Connexion a %s..." % port)
            threading.Thread(target=self.initialiser_connexion, daemon=True).start()
        except Exception as e:
            messagebox.showerror("Erreur", "Impossible d'ouvrir %s :\n%s" % (port, e))

    def initialiser_connexion(self):
        try:
            self.lien.commande("PING", "PING", inactivite=8)
            _, reste = self.lien.commande("INFO", "INFO", inactivite=8)
            champs = reste.split("|")
            if len(champs) >= 2:
                self.evenements.put(("chemin", champs[1]))
            now = datetime.datetime.now()
            self.lien.envoyer("@TIME|%s|%s" % (now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S")))
            self.envoyer_taches()
            self.evenements.put(("log", "Connecte a la tour"))
            self.evenements.put(("refresh_distant", None))
        except TourErreur as e:
            self.evenements.put(("erreur", "Connexion incomplete : %s" % e))

    def boucle_statut(self):
        while True:
            time.sleep(5)
            if self.lien.connecte:
                try:
                    self.lien.envoyer("@STAT")
                except TourErreur:
                    pass

    # ------------------------------------------------------------------
    # Onglet Fichiers
    # ------------------------------------------------------------------
    def creer_onglet_fichiers(self):
        onglet = ttk.Frame(self.notebook)
        self.notebook.add(onglet, text="Fichiers")
        onglet.columnconfigure(0, weight=1)
        onglet.columnconfigure(1, weight=1)
        onglet.rowconfigure(1, weight=1)

        cadre_d = ttk.LabelFrame(onglet, text="Tour (distant)")
        cadre_d.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=6, pady=6)
        cadre_d.rowconfigure(1, weight=1)
        cadre_d.columnconfigure(0, weight=1)
        self.entry_distant = ttk.Entry(cadre_d)
        self.entry_distant.insert(0, self.chemin_distant)
        self.entry_distant.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(cadre_d, text="Lister", command=self.lister_distant).grid(row=0, column=1, padx=4)
        self.liste_distant = tk.Listbox(cadre_d, activestyle="dotbox")
        self.liste_distant.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=4)
        asc_d = ttk.Scrollbar(cadre_d, command=self.liste_distant.yview)
        asc_d.grid(row=1, column=2, sticky="ns")
        self.liste_distant.configure(yscrollcommand=asc_d.set)
        self.liste_distant.bind("<Double-Button-1>", self.ouvrir_distant)
        boutons_d = ttk.Frame(cadre_d)
        boutons_d.grid(row=2, column=0, columnspan=3, sticky="ew", pady=4)
        for texte, cmd in (
            ("Dossier parent", self.parent_distant),
            ("Telecharger", self.telecharger),
            ("Envoyer fichier ici", self.envoyer_fichier),
            ("Nouveau dossier", self.creer_dossier),
            ("Renommer", self.renommer),
            ("Supprimer", self.supprimer_distant),
        ):
            ttk.Button(boutons_d, text=texte, command=cmd).pack(side="left", padx=2, pady=2)

        cadre_l = ttk.LabelFrame(onglet, text="Ce PC (local)")
        cadre_l.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=6, pady=6)
        cadre_l.rowconfigure(1, weight=1)
        cadre_l.columnconfigure(0, weight=1)
        self.entry_local = ttk.Entry(cadre_l)
        self.entry_local.insert(0, self.chemin_local)
        self.entry_local.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(cadre_l, text="Lister", command=self.lister_local).grid(row=0, column=1, padx=4)
        self.liste_local = tk.Listbox(cadre_l)
        self.liste_local.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=4)
        asc_l = ttk.Scrollbar(cadre_l, command=self.liste_local.yview)
        asc_l.grid(row=1, column=2, sticky="ns")
        self.liste_local.configure(yscrollcommand=asc_l.set)
        self.liste_local.bind("<Double-Button-1>", self.ouvrir_local)
        boutons_l = ttk.Frame(cadre_l)
        boutons_l.grid(row=2, column=0, columnspan=3, sticky="ew", pady=4)
        ttk.Button(boutons_l, text="Dossier parent", command=self.parent_local).pack(side="left", padx=2, pady=2)
        ttk.Button(boutons_l, text="Telecharger ici", command=self.telecharger).pack(side="left", padx=2, pady=2)

        self.remplir_local()

    # ---- local
    def remplir_local(self):
        self.entry_local.delete(0, "end")
        self.entry_local.insert(0, self.chemin_local)
        self.liste_local.delete(0, "end")
        self.entrees_locales = []
        try:
            noms = sorted(os.listdir(self.chemin_local), key=str.lower)
        except Exception as e:
            self.statut_var.set("Local : %s" % e)
            return
        for nom in noms:
            complet = os.path.join(self.chemin_local, nom)
            if os.path.isdir(complet):
                self.liste_local.insert("end", "[DIR]  %s" % nom)
                self.entrees_locales.append((nom, "d"))
            else:
                self.liste_local.insert("end", "       %s" % nom)
                self.entrees_locales.append((nom, "f"))

    def ouvrir_local(self, _evt):
        i = self.liste_local.curselection()
        if not i:
            return
        nom, typ = self.entrees_locales[i[0]]
        if typ == "d":
            self.chemin_local = os.path.join(self.chemin_local, nom)
            self.remplir_local()

    def parent_local(self):
        self.chemin_local = os.path.dirname(self.chemin_local.rstrip("/\\")) or self.chemin_local
        self.remplir_local()

    def lister_local(self):
        self.chemin_local = self.entry_local.get().strip() or self.chemin_local
        self.remplir_local()

    # ---- distant
    def lister_distant(self, chemin=None):
        if chemin is None:
            chemin = self.entry_distant.get().strip() or self.chemin_distant
        chemin = chemin.replace("\\", "/")

        def travail():
            try:
                datas, _ = self.lien.commande("LIST", "LIST|%s" % chemin, inactivite=8)
                self.evenements.put(("liste_distant", (chemin, datas)))
            except TourErreur as e:
                self.evenements.put(("erreur", str(e)))

        threading.Thread(target=travail, daemon=True).start()

    def remplir_distant(self, chemin, datas):
        self.chemin_distant = chemin
        self.entry_distant.delete(0, "end")
        self.entry_distant.insert(0, chemin)
        self.liste_distant.delete(0, "end")
        self.entrees_distantes = []
        for d in datas:
            champs = d.split("|")
            if len(champs) < 3:
                continue
            nom, typ, taille = champs[0], champs[1], champs[2]
            self.entrees_distantes.append((nom, typ, taille))
            if typ == "d":
                self.liste_distant.insert("end", "[DIR]  %s" % nom)
            else:
                self.liste_distant.insert("end", "       %s  (%s o)" % (nom, taille))

    def ouvrir_distant(self, _evt):
        i = self.liste_distant.curselection()
        if not i:
            return
        nom, typ, _t = self.entrees_distantes[i[0]]
        if typ == "d":
            self.lister_distant(self.joindre_distant(nom))

    def parent_distant(self):
        base = self.chemin_distant.rstrip("/")
        if base in ("", "~", "/"):
            return
        parent = base.rsplit("/", 1)[0]
        self.lister_distant(parent or "/")

    def selection_distant(self):
        i = self.liste_distant.curselection()
        if not i:
            messagebox.showinfo("Selection", "Selectionnez d'abord un element dans la liste de la tour.")
            return None
        return self.entrees_distantes[i[0]]

    def selection_locale(self):
        i = self.liste_local.curselection()
        if not i:
            messagebox.showinfo("Selection", "Selectionnez d'abord un fichier dans la liste locale.")
            return None
        return self.entrees_locales[i[0]]

    def telecharger(self):
        sel = self.selection_distant()
        if not sel:
            return
        nom, typ, _t = sel
        if typ != "f":
            messagebox.showinfo("Telechargement", "Ce n'est pas un fichier.")
            return
        chemin_distant = self.joindre_distant(nom)
        chemin_local = os.path.join(self.chemin_local, nom)
        if os.path.exists(chemin_local):
            if not messagebox.askyesno("Ecraser ?", "%s existe deja localement. L'ecraser ?" % nom):
                return
        self.statut_var.set("Telechargement de %s..." % nom)

        def travail():
            try:
                off = 0
                with open(chemin_local, "wb"):
                    pass
                while True:
                    _d, reste = self.lien.commande(
                        "READ", "READ|%s|%d|%d" % (chemin_distant, off, CHUNK), inactivite=10)
                    data = base64.b64decode(reste) if reste else b""
                    if not data:
                        break
                    with open(chemin_local, "ab") as f:
                        f.write(data)
                    off += len(data)
                    self.statut_var.set("Telechargement de %s : %d octets" % (nom, off))
                    if len(data) < CHUNK:
                        break
                self.evenements.put(("log", "Telechargement termine : %s (%d octets)" % (nom, off)))
                self.evenements.put(("refresh_local", None))
            except TourErreur as e:
                self.evenements.put(("erreur", "Telechargement : %s" % e))

        threading.Thread(target=travail, daemon=True).start()

    def envoyer_fichier(self):
        sel = self.selection_locale()
        if not sel:
            return
        nom, typ = sel
        if typ != "f":
            messagebox.showinfo("Envoi", "Ce n'est pas un fichier.")
            return
        chemin_local = os.path.join(self.chemin_local, nom)
        chemin_distant = self.joindre_distant(nom)
        self.statut_var.set("Envoi de %s..." % nom)

        def travail():
            try:
                taille = os.path.getsize(chemin_local)
                off = 0
                with open(chemin_local, "rb") as f:
                    while True:
                        data = f.read(CHUNK)
                        if not data:
                            break
                        b64 = base64.b64encode(data).decode("ascii")
                        self.lien.commande(
                            "WRITE", "WRITE|%s|%d|%s" % (chemin_distant, off, b64), inactivite=10)
                        off += len(data)
                        self.statut_var.set("Envoi de %s : %d / %d octets" % (nom, off, taille))
                self.evenements.put(("log", "Envoi termine : %s (%d octets)" % (nom, taille)))
                self.evenements.put(("refresh_distant", None))
            except TourErreur as e:
                self.evenements.put(("erreur", "Envoi : %s" % e))

        threading.Thread(target=travail, daemon=True).start()

    def supprimer_distant(self):
        sel = self.selection_distant()
        if not sel:
            return
        nom, typ, _t = sel
        if not messagebox.askyesno(
                "Supprimer", "Supprimer %s sur la tour%s ?"
                % (nom, " (dossier entier !)" if typ == "d" else "")):
            return
        chemin = self.joindre_distant(nom)
        try:
            self.lien.commande("DELETE", "DELETE|%s" % chemin, inactivite=10)
            self.evenements.put(("log", "Supprime : %s" % chemin))
            self.evenements.put(("refresh_distant", None))
        except TourErreur as e:
            messagebox.showerror("Suppression", str(e))

    def creer_dossier(self):
        nom = simpledialog.askstring("Nouveau dossier", "Nom du dossier a creer sur la tour :")
        if not nom:
            return
        try:
            self.lien.commande("MKDIR", "MKDIR|%s" % self.joindre_distant(nom), inactivite=10)
            self.evenements.put(("refresh_distant", None))
        except TourErreur as e:
            messagebox.showerror("Nouveau dossier", str(e))

    def renommer(self):
        sel = self.selection_distant()
        if not sel:
            return
        nom = sel[0]
        nouveau = simpledialog.askstring("Renommer", "Nouveau nom pour %s :" % nom, initialvalue=nom)
        if not nouveau or nouveau == nom:
            return
        try:
            self.lien.commande(
                "REN", "REN|%s|%s" % (self.joindre_distant(nom), self.joindre_distant(nouveau)),
                inactivite=10)
            self.evenements.put(("refresh_distant", None))
        except TourErreur as e:
            messagebox.showerror("Renommer", str(e))

    def joindre_distant(self, nom):
        base = self.chemin_distant.rstrip("/")
        if base in ("", "~"):
            return base + "/" + nom
        return base + "/" + nom

    # ------------------------------------------------------------------
    # Onglet Terminal
    # ------------------------------------------------------------------
    def creer_onglet_terminal(self):
        onglet = ttk.Frame(self.notebook)
        self.notebook.add(onglet, text="Terminal")
        onglet.rowconfigure(0, weight=1)
        onglet.columnconfigure(0, weight=1)
        self.zone_terminal = tk.Text(onglet, height=20, wrap="word", state="disabled",
                                     bg="black", fg="#40ff70")
        self.zone_terminal.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=6, pady=6)
        asc = ttk.Scrollbar(onglet, command=self.zone_terminal.yview)
        asc.grid(row=0, column=2, sticky="ns")
        self.zone_terminal.configure(yscrollcommand=asc.set)
        self.entry_cmd = ttk.Entry(onglet)
        self.entry_cmd.grid(row=1, column=0, sticky="ew", padx=6, pady=4)
        self.entry_cmd.bind("<Return>", lambda e: self.envoyer_commande())
        self.entry_cmd.bind("<Up>", self.historique_haut)
        ttk.Button(onglet, text="Envoyer", command=self.envoyer_commande).grid(row=1, column=1, padx=6)
        self.historique = []
        self.ajout_terminal("(Terminal de la tour. Les commandes 'cd' sont memorisees sur la tour.)\n")

    def ajout_terminal(self, texte):
        self.zone_terminal.configure(state="normal")
        self.zone_terminal.insert("end", texte)
        self.zone_terminal.see("end")
        self.zone_terminal.configure(state="disabled")

    def historique_haut(self, _evt):
        if self.historique:
            self.entry_cmd.delete(0, "end")
            self.entry_cmd.insert(0, self.historique[-1])

    def envoyer_commande(self):
        cmd = self.entry_cmd.get().strip()
        if not cmd:
            return
        self.entry_cmd.delete(0, "end")
        self.historique.append(cmd)
        self.ajout_terminal("\n> %s\n" % cmd)

        def travail():
            try:
                datas, reste = self.lien.commande("EXEC", "EXEC|%s" % cmd, inactivite=8, essais=2)
                for l in datas:
                    self.evenements.put(("term", l + "\n"))
                self.evenements.put(("term", "[code retour %s]\n" % reste))
            except TourErreur as e:
                self.evenements.put(("term", "[erreur] %s\n" % e))

        threading.Thread(target=travail, daemon=True).start()

    # ------------------------------------------------------------------
    # Onglet Alimentation
    # ------------------------------------------------------------------
    def creer_onglet_alimentation(self):
        onglet = ttk.Frame(self.notebook)
        self.notebook.add(onglet, text="Alimentation")
        cadre = ttk.LabelFrame(onglet, text="Etat de la tour")
        cadre.pack(fill="x", padx=10, pady=10)
        self.label_etat = ttk.Label(cadre, text="ETAT : ?   ", font=("TkDefaultFont", 22, "bold"))
        self.label_etat.pack(pady=6)
        self.label_etat_heure = ttk.Label(cadre, text="Heure tour : -")
        self.label_etat_heure.pack(pady=2)

        boutons = ttk.Frame(onglet)
        boutons.pack(pady=8)
        ttk.Button(boutons, text="Allumer (impulsion 1 s)", width=26,
                   command=self.allumer).pack(side="left", padx=6)
        ttk.Button(boutons, text="FORCER l'extinction (6 s)", width=26,
                   command=self.forcer_extinction).pack(side="left", padx=6)
        ttk.Button(boutons, text="Arret propre (logiciel)", width=26,
                   command=self.arret_propre).pack(side="left", padx=6)
        ttk.Button(boutons, text="Rafraichir l'etat", width=26,
                   command=self.demander_statut).pack(side="left", padx=6)

        cadre_log = ttk.LabelFrame(onglet, text="Journal")
        cadre_log.pack(fill="both", expand=True, padx=10, pady=10)
        self.zone_log = tk.Text(cadre_log, height=12, wrap="word", state="disabled")
        self.zone_log.pack(fill="both", expand=True, padx=4, pady=4)

    def maj_etat(self, etat, heure):
        self.etat_tour = etat
        texte = {"ON": "ALLUMEE", "OFF": "ETEINTE", "BOOT": "DEMARRAGE...",
                 "INCONNU": "INCONNUE"}.get(etat, etat)
        self.label_etat.configure(text="ETAT : %s" % texte)
        self.label_etat_heure.configure(text="Heure tour : %s" % heure)

    def allumer(self):
        try:
            self.lien.envoyer("@PWR1")
            self.ajout_log("Commande d'allumage envoyee (impulsion 1 s)")
        except TourErreur as e:
            messagebox.showerror("Allumage", str(e))

    def forcer_extinction(self):
        if not messagebox.askyesno(
                "Forcer l'extinction",
                "La micro:bit va maintenir le bouton power 6 secondes.\n"
                "Donnees non enregistrees perdues. Continuer ?"):
            return
        try:
            self.lien.envoyer("@PWR0")
            self.ajout_log("Extinction forcee envoyee (appui 6 s)")
        except TourErreur as e:
            messagebox.showerror("Extinction", str(e))

    def arret_propre(self):
        if not messagebox.askyesno("Arret propre", "Demander l'arret de la tour (logiciel) ?"):
            return

        def travail():
            try:
                self.lien.commande("HALT", "HALT", inactivite=10, essais=1)
                self.evenements.put(("log", "Arret propre demande"))
            except TourErreur as e:
                self.evenements.put(("erreur", "Arret propre : %s" % e))

        threading.Thread(target=travail, daemon=True).start()

    def demander_statut(self):
        try:
            self.lien.envoyer("@STAT")
        except TourErreur as e:
            self.statut_var.set(str(e))

    def ajout_log(self, texte):
        self.zone_log.configure(state="normal")
        self.zone_log.insert("end", time.strftime("[%H:%M:%S] ") + texte + "\n")
        self.zone_log.see("end")
        self.zone_log.configure(state="disabled")

    # ------------------------------------------------------------------
    # Onglet Taches planifiees
    # ------------------------------------------------------------------
    def creer_onglet_taches(self):
        onglet = ttk.Frame(self.notebook)
        self.notebook.add(onglet, text="Taches")
        cols = ("date", "heure", "commande")
        self.arbre_taches = ttk.Treeview(onglet, columns=cols, show="headings", height=12)
        self.arbre_taches.heading("date", text="Date (AAAA-MM-JJ)")
        self.arbre_taches.heading("heure", text="Heure (HH:MM)")
        self.arbre_taches.heading("commande", text="Commande a lancer sur la tour")
        self.arbre_taches.column("date", width=130)
        self.arbre_taches.column("heure", width=90)
        self.arbre_taches.column("commande", width=560)
        self.arbre_taches.pack(fill="both", expand=True, padx=10, pady=8)

        cadre = ttk.Frame(onglet)
        cadre.pack(fill="x", padx=10)
        ttk.Label(cadre, text="Date :").pack(side="left")
        self.entry_date = ttk.Entry(cadre, width=12)
        self.entry_date.pack(side="left", padx=4)
        ttk.Label(cadre, text="Heure :").pack(side="left")
        self.entry_heure = ttk.Entry(cadre, width=8)
        self.entry_heure.pack(side="left", padx=4)
        ttk.Label(cadre, text="Commande :").pack(side="left")
        self.entry_tache_cmd = ttk.Entry(cadre)
        self.entry_tache_cmd.pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(cadre, text="Ajouter", command=self.ajouter_tache).pack(side="left", padx=2)
        ttk.Button(cadre, text="Supprimer", command=self.supprimer_tache).pack(side="left", padx=2)
        boutons = ttk.Frame(onglet)
        boutons.pack(fill="x", padx=10, pady=6)
        ttk.Button(boutons, text="Envoyer les taches a la micro:bit",
                   command=self.envoyer_taches_ui).pack(side="left", padx=2)
        ttk.Label(boutons, text="(10 taches max ; la commande ne doit pas contenir de '|')"
                  ).pack(side="left", padx=10)
        self.remplir_taches()

    def charger_taches(self):
        try:
            with open(FICHIER_TACHES, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def sauver_taches(self):
        try:
            with open(FICHIER_TACHES, "w", encoding="utf-8") as f:
                json.dump(self.taches, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.statut_var.set("Sauvegarde des taches : %s" % e)

    def remplir_taches(self):
        for i in self.arbre_taches.get_children():
            self.arbre_taches.delete(i)
        for i, t in enumerate(self.taches):
            self.arbre_taches.insert("", "end", iid=str(i), values=(t.get("date", ""), t.get("heure", ""), t.get("cmd", "")))

    def ajouter_tache(self):
        date = self.entry_date.get().strip()
        heure = self.entry_heure.get().strip()
        cmd = self.entry_tache_cmd.get().strip()
        try:
            datetime.datetime.strptime(date, "%Y-%m-%d")
            datetime.datetime.strptime(heure, "%H:%M")
        except ValueError:
            messagebox.showwarning("Format", "Date AAAA-MM-JJ et heure HH:MM attendues.")
            return
        if not cmd or "|" in cmd:
            messagebox.showwarning("Commande", "Commande vide ou contenant '|'.")
            return
        if len(self.taches) >= 10:
            messagebox.showwarning("Limite", "10 taches maximum.")
            return
        self.taches.append({"date": date, "heure": heure, "cmd": cmd})
        self.sauver_taches()
        self.remplir_taches()
        self.entry_date.delete(0, "end")
        self.entry_heure.delete(0, "end")
        self.entry_tache_cmd.delete(0, "end")

    def supprimer_tache(self):
        sel = self.arbre_taches.selection()
        if not sel:
            return
        idx = int(sel[0])
        del self.taches[idx]
        self.sauver_taches()
        self.remplir_taches()

    def envoyer_taches_ui(self):
        threading.Thread(target=self.envoyer_taches, daemon=True).start()

    def envoyer_taches(self):
        if not self.lien.connecte:
            return
        now = datetime.datetime.now()
        try:
            self.lien.envoyer("@TIME|%s|%s" % (now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S")))
            for i in range(10):
                if i < len(self.taches):
                    t = self.taches[i]
                    ligne = "@TASK%d|%s|%s|%s" % (i, t["date"], t["heure"], t["cmd"])
                else:
                    ligne = "@TASK%d||" % i
                self.lien.envoyer(ligne)
                time.sleep(1.5)
            self.evenements.put(("log", "%d tache(s) envoyee(s) a la micro:bit" % len(self.taches)))
        except TourErreur as e:
            self.evenements.put(("erreur", "Envoi des taches : %s" % e))

    # ------------------------------------------------------------------
    # Pompe d'evenements (du fil de lecture vers l'interface)
    # ------------------------------------------------------------------
    def pomper_evenements(self):
        try:
            while True:
                typ, donnee = self.lien.evenements.get_nowait()
                if typ == "stat":
                    self.maj_etat(donnee[0], donnee[1])
                elif typ == "log":
                    self.ajout_log(str(donnee))
                    self.statut_var.set(str(donnee))
                elif typ == "term":
                    self.ajout_terminal(str(donnee))
                elif typ == "erreur":
                    self.ajout_log("ERREUR : %s" % donnee)
                    self.statut_var.set("ERREUR : %s" % donnee)
                elif typ == "liste_distant":
                    self.remplir_distant(donnee[0], donnee[1])
                elif typ == "refresh_distant":
                    self.lister_distant(self.chemin_distant)
                elif typ == "refresh_local":
                    self.remplir_local()
                elif typ == "chemin":
                    self.chemin_distant = str(donnee)
                    self.entry_distant.delete(0, "end")
                    self.entry_distant.insert(0, self.chemin_distant)
                elif typ == "deconnecte":
                    self.lien.deconnecter()
                    self.bouton_connexion.configure(text="Connexion")
                    self.statut_var.set(str(donnee or "Deconnecte"))
        except queue.Empty:
            pass
        self.after(100, self.pomper_evenements)

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------
    def charger_config(self):
        try:
            with open(FICHIER_CONFIG, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def sauver_config(self, d):
        cfg = self.charger_config()
        cfg.update(d)
        try:
            with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
        except Exception:
            pass

    def fermer(self):
        self.lien.deconnecter()
        self.destroy()


if __name__ == "__main__":
    Application().mainloop()
