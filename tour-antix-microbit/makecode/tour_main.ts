// =====================================================================
// micro:bit "TOUR"  -  Telecommande de la tour antiX
// A coller dans MakeCode (vue JavaScript) d'un projet micro:bit V2.
// AVANT de coller : ajouter l'extension LCD :
//   Extensions -> coller https://github.com/makecode-packages/i2cLCD1602
// ---------------------------------------------------------------------
// Role :
//  - Relais sur P1 = bouton power de la tour (impulsion 1 s = allumer,
//    appui maintenu 6 s = forcer l'extinction)
//  - Radio avec le micro:bit "TELECOMMANDE" branche au PC, vitesse
//    d'envoi ADAPTATIVE (delais ajustes selon le taux d'echec)
//  - Lien USB serie avec le daemon Python de la tour (115200 bauds) :
//    "@ALIVE", "@TIME|date|heure", "@STATS|cpu|ram|t1|t2|uptime"
//  - Detection de fin de demarrage : envoie "@BOOT?" en USB toutes les
//    2 s jusqu'a ce que le daemon reponde "@ALIVE"
//  - LCD I2C 16x2 : UNE SEULE boucle ecrit sur l'ecran (basic.forever),
//    et elle ne reecrit que les caracteres qui changent (sauf juste
//    apres une initialisation). Accueil, options rapides, taches,
//    infos (CPU, RAM, temperatures, uptime, qualite radio), veille du
//    retroeclairage apres 5 min.
//  - Boutons : A = suivant, B = retour, A + B (en meme temps) =
//    valider, logo = reveil de l'ecran. Le combo A+B est reconnu comme
//    un seul appui (fenetre 250 ms), donc plus de selection par erreur.
//  - MEMOIRE RADIO : le probleme USB -> quand un PC est eteint, son
//    port USB ne donne que du courant et ne presente PAS la micro:bit ;
//    meme apres l'allumage du PC, la micro:bit n'est pas enumeree tant
//    qu'elle n'a pas ete re-initialisee. Solution :
//      1. au demarrage, si le PC ne repond pas, on contacte
//         l'autre micro:bit par radio ; impossible -> message
//         "Allumez le PC avant micro:bit" et on n'agit pas ;
//      2. on lui confie notre intention (MEMOIRE : synchronisation,
//         allumage manuel ou tache a executer), puis on allume le PC ;
//      3. si l'USB ne s'enumere pas, on se RE-INITIALISE (control.reset)
//         toutes les 5 s ; ap chaque reset, on demande par radio
//         "qu'etais-je en train de faire ?" -> si la memoire dit qu'on
//         etait en train de booter, on ne rallume PAS le PC, on se
//         contente de se re-reset apres 5 s, jusqu'a ce que l'USB
//         s'enumere (le daemon repond) ;
//      4. ensuite on finit ce qu'on avait memorise (synchro de l'heure,
//         execution de la tache, extinction apres synchro).
//      Les taches planifiees suivent la meme regle : PC eteint +
//      telecommande injoignable = rien faire (message a l'ecran).
// =====================================================================

// ------------------------------ Reglages ------------------------------
let GROUPE_RADIO = 7          // identique sur les deux micro:bits
let PIN_RELAIS = DigitalPin.P1
let RELAIS_INVERSE = false    // mettre true si le module relais est a logique inverse
let TPS_ALLUMAGE = 1000       // impulsion pour allumer (ms)
let TPS_FORCAGE = 6000        // appui maintenu pour forcer l'extinction (ms)
let NB_TACHES = 10
let FRAG = 9                  // caracteres utiles par paquet radio
let DELAI_ECRAN = 300000      // extinction du retroeclairage (5 min)
let ATTENTE_BOOT_PC = 35000   // attente apres l'impulsion power (ms)
let PERIODE_RESET_USB = 5000  // re-initialisation USB toutes les 5 s

// Vitesse radio adaptative (limites et valeurs de depart) :
let FRAG_PAUSE = 12           // pause entre deux fragments (ms)
let FRAG_PAUSE_MIN = 4
let FRAG_PAUSE_MAX = 40
let ATTENTE_ACK = 350         // attente d'un accuse de reception (ms)
let ATTENTE_ACK_MIN = 100
let ATTENTE_ACK_MAX = 700
let TENTATIVES = 4

let SEUIL_VIVANT = 45000      // sans nouvelle du daemon depuis autant de ms => plus vivant

// ------------------------------ Etat ----------------------------------
let txId = 0
let ackRecu = false
let lastDelivered = -1
let rxId = -1
let rxCount = 0
let rxMax = -1
let rxParts: string[] = []
let rxSeen: boolean[] = []
let fileSortie: string[] = []
let compteurRadio = 0
let radioQual = 100           // taux de succes des envois (moyenne glissante)
let dernierSigneVie = 0
let enBoot = false
let echeanceBoot = 0
let eteintVolontaire = false   // @BYE ou extinction forcee : on SAIT que le PC est eteint
let epoqueBase = 0
let runBase = 0
let cmdEnAttente = ""
let datesTaches: number[] = []
let cmdTaches: string[] = []
let fait: boolean[] = []
for (let i = 0; i < NB_TACHES; i++) {
    datesTaches.push(-1)
    cmdTaches.push("")
    fait.push(false)
}

// Stats systeme envoyees par le daemon (PC allume uniquement)
let cpuVal = 0
let ramVal = 0
let temp1Val = 0
let temp2Val = 0
let uptimeMin = 0

// Memoire radio (tenue par la telecommande, 15 min)
let memRecue = false          // une reponse @MEM... vient d'arriver
let memReponse = 0            // 1 = OUI, 2 = NON, 3 = OK (acquittement MEMSET/MEMCLR)
let memType = ""              // S = synchro, A = allumage manuel, T = tache
let memCmd = ""
let memEnCours = false        // une seule demande de memoire a la fois
let danseEnCours = false      // sequence allumage + reset USB en cours

// Ecran : modes
let MODE_ACCUEIL = 0
let MODE_MENU = 1
let MODE_TACHES = 2
let MODE_INFOS = 3
let MODE_MSG = 4
let modeEcran = 0
let modeFin = 0
let menuIndex = 0
let pageAccueil = 0
let pageAccueilFin = 0
let pageInfo = 0
let confirmFin = 0
let derniereActivite = 0
let menuItems = ["Fermer", "Voir les taches", "Allumer le PC", "Eteindre le PC", "Infos supp."]

// LCD : contenu desire et contenu suppose affiche (mise a jour differentielle)
let lcdCur1 = "----------------"
let lcdCur2 = "----------------"
let compteurInit = 0
let ecranEnVeille = false
let reinitDemandee = false
let reinitQuand = 0
let msgL1 = ""
let msgL2 = ""
let msgFin = 0
let lcdPret = false

// ------------------------------ Outils texte ---------------------------
function partie(s: string, debut: number, lon: number): string {
    let r = ""
    for (let i = 0; i < lon; i++) {
        let c = s.charAt(debut + i)
        if (c.length == 0) break
        r += c
    }
    return r
}
function depuis(s: string, debut: number): string {
    return partie(s, debut, s.length)
}
function joindre(p: string[], debut: number): string {
    let r = ""
    for (let i = debut; i < p.length; i++) {
        if (r.length > 0) r += "|"
        r += p[i]
    }
    return r
}
function pad2(n: number): string {
    let s = "" + n
    while (s.length < 2) s = "0" + s
    return s
}
function pad3(n: number): string {
    let s = "" + n
    while (s.length < 3) s = "0" + s
    return s
}
function pad16(s: string): string {
    let r = s
    while (r.length < 16) r += " "
    return partie(r, 0, 16)
}

// ------------------------------ Horloge --------------------------------
function joursCivils(y: number, m: number, d: number): number {
    let yy = y
    if (m <= 2) yy -= 1
    let era = Math.floor(yy / 400)
    let yoe = yy - era * 400
    let mp = (m + 9) % 12
    let doy = Math.floor((153 * mp + 2) / 5) + d - 1
    let doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468
}
function civilFromDays(z: number): number[] {
    let z2 = z + 719468
    let era = Math.floor(z2 / 146097)
    let doe = z2 - era * 146097
    let yoe = Math.floor((doe - Math.floor(doe / 1460) + Math.floor(doe / 36524) - Math.floor(doe / 146096)) / 365)
    let y = yoe + era * 400
    let doy = doe - (365 * yoe + Math.floor(yoe / 4) - Math.floor(yoe / 100))
    let mp = Math.floor((5 * doy + 2) / 153)
    let d = doy - Math.floor((153 * mp + 2) / 5) + 1
    let m = mp < 10 ? mp + 3 : mp - 9
    if (m <= 2) y += 1
    let r: number[] = []
    r.push(y)
    r.push(m)
    r.push(d)
    return r
}
function epochDe(dateStr: string, heureStr: string): number {
    let d = dateStr.split("-")
    let h = heureStr.split(":")
    if (d.length < 3 || h.length < 2) return -1
    let an = parseInt(d[0])
    let mo = parseInt(d[1])
    let jr = parseInt(d[2])
    let hh = parseInt(h[0])
    let mm = parseInt(h[1])
    let ss = h.length >= 3 ? parseInt(h[2]) : 0
    return joursCivils(an, mo, jr) * 86400 + hh * 3600 + mm * 60 + ss
}
function reglerHorloge(dateStr: string, heureStr: string) {
    let e = epochDe(dateStr, heureStr)
    if (e > 0) {
        epoqueBase = e
        runBase = input.runningTime()
    }
}
function maintenant(): number {
    if (epoqueBase == 0) return 0
    return epoqueBase + Math.floor((input.runningTime() - runBase) / 1000)
}
function heureCourte(): string {
    let e = maintenant()
    if (e == 0) return "--:--"
    let sj = ((e % 86400) + 86400) % 86400
    return pad2(Math.floor(sj / 3600)) + ":" + pad2(Math.floor((sj % 3600) / 60))
}
function heureLongue(e: number): string {
    let sj = ((e % 86400) + 86400) % 86400
    return pad2(Math.floor(sj / 3600)) + ":" + pad2(Math.floor((sj % 3600) / 60)) + ":" + pad2(sj % 60)
}
function dateTexte(e: number): string {
    let c = civilFromDays(Math.floor(e / 86400))
    return "" + c[0] + "-" + pad2(c[1]) + "-" + pad2(c[2])
}
function tacheCourte(e: number): string {
    let c = civilFromDays(Math.floor(e / 86400))
    let sj = ((e % 86400) + 86400) % 86400
    return pad2(c[1]) + "-" + pad2(c[2]) + " " + pad2(Math.floor(sj / 3600)) + ":" + pad2(Math.floor((sj % 3600) / 60))
}
function uptimeTexte(): string {
    if (uptimeMin <= 0) return "-"
    let j = Math.floor(uptimeMin / 1440)
    let h = Math.floor((uptimeMin % 1440) / 60)
    let m = uptimeMin % 60
    if (j > 0) return j + "j " + pad2(h) + "h"
    if (h > 0) return h + "h " + pad2(m) + "m"
    return m + "m"
}

// ------------------------------ Etat tour ------------------------------
function etatTour(): string {
    if (dernierSigneVie > 0 && input.runningTime() - dernierSigneVie < SEUIL_VIVANT) return "ON"
    if (enBoot && input.runningTime() < echeanceBoot) return "BOOT"
    if (eteintVolontaire) return "OFF"
    return "INCONNU"
}
function prochaineTache(): number {
    let e = maintenant()
    let best = -1
    for (let i = 0; i < NB_TACHES; i++) {
        if (datesTaches[i] >= 0 && !fait[i] && (best == -1 || datesTaches[i] < best)) best = datesTaches[i]
    }
    if (best >= 0 && e > 0 && best < e) return -1
    return best
}
function nbTachesEnAttente(): number {
    let e = maintenant()
    let n = 0
    for (let i = 0; i < NB_TACHES; i++) {
        if (datesTaches[i] >= 0 && !fait[i] && (e == 0 || datesTaches[i] >= e)) n++
    }
    return n
}

// ------------------------------ LCD ------------------------------------
// UNE SEULE boucle (basic.forever) ecrit sur l'ecran. Toutes les autres
// fibers (boutons, relais, radio, planificateur, serie) ne font que
// changer des variables : plus aucun entrelacement possible, donc plus
// d'ecran fige. En plus, on ne reecrit que les caracteres qui ont
// change (sauf juste apres une initialisation, qui reecrit tout).
function ecrireLigneDiff(desiree: string, y: number, actuelle: string): string {
    let i = 0
    while (i < 16) {
        if (partie(desiree, i, 1) != partie(actuelle, i, 1)) {
            let j = i + 1
            while (j < 16 && partie(desiree, j, 1) != partie(actuelle, j, 1)) j++
            I2C_LCD1602.ShowString(partie(desiree, i, j - i), i, y)
            i = j
        } else {
            i++
        }
    }
    return desiree
}
function initialiserLCD() {
    I2C_LCD1602.LcdInit(0)
    if (ecranEnVeille) {
        I2C_LCD1602.off()
    } else {
        I2C_LCD1602.BacklightOn()
    }
    I2C_LCD1602.clear()
    basic.pause(2)
    compteurInit = 0
    lcdCur1 = "----------------"
    lcdCur2 = "----------------"
    lcdCur1 = ecrireLigneDiff(contenuLigne1(), 0, lcdCur1)
    lcdCur2 = ecrireLigneDiff(contenuLigne2(), 1, lcdCur2)
}
function demanderReinit(delaiMs: number) {
    reinitDemandee = true
    reinitQuand = input.runningTime() + delaiMs
}
function afficherMessage(l1: string, l2: string, ms: number) {
    msgL1 = l1
    msgL2 = l2
    modeEcran = MODE_MSG
    modeFin = 0
    msgFin = ms > 0 ? input.runningTime() + ms : 0
}
function reveillerEcran() {
    derniereActivite = input.runningTime()
    if (ecranEnVeille) {
        ecranEnVeille = false
        demanderReinit(0)
    }
}
function ligneAccueil1(): string {
    let etat = etatTour()
    if (etat == "ON") return "PC allume " + heureCourte()
    if (etat == "BOOT") return "En cours"
    if (etat == "INCONNU") return "PC ? " + heureCourte()
    return "PC eteint " + heureCourte()
}
function ligneAccueil2(): string {
    let etat = etatTour()
    if (etat == "BOOT") return "d'allumage..."
    if (etat != "ON") {
        let t = prochaineTache()
        if (t >= 0) return "Proch.: " + tacheCourte(t)
        return "R:" + pad2(compteurRadio % 100) + " taches:" + nbTachesEnAttente()
    }
    if (pageAccueil == 0) {
        return "CPU:" + cpuVal + "% RAM:" + ramVal + "%"
    }
    let t = prochaineTache()
    let nbT = nbTachesEnAttente()
    if (t >= 0) return "Tache " + tacheCourte(t)
    return "Radio:" + radioQual + "% T:" + nbT
}
function contenuInfos1(): string {
    if (pageInfo == 0) return "CPU:" + cpuVal + "% RAM:" + ramVal + "%"
    if (pageInfo == 1) return temp1Val > 0 ? "Temp 1: " + temp1Val + " C" : "Temp 1: n/a"
    return "Connexion radio:"
}
function contenuInfos2(): string {
    if (pageInfo == 0) return "Uptime " + uptimeTexte()
    if (pageInfo == 1) return temp2Val > 0 ? "Temp 2: " + temp2Val + " C" : "Temp 2: n/a"
    return radioQual + "%  recus:" + compteurRadio
}
function contenuLigne1(): string {
    if (modeEcran == MODE_MENU) return "Options rapides"
    if (modeEcran == MODE_TACHES) return "Taches en att:" + nbTachesEnAttente()
    if (modeEcran == MODE_INFOS) return contenuInfos1()
    if (modeEcran == MODE_MSG) return msgL1
    return ligneAccueil1()
}
function contenuLigne2(): string {
    if (modeEcran == MODE_MENU) {
        let item = menuItems[menuIndex]
        if (menuIndex == 3 && input.runningTime() < confirmFin) item = "Confirmer : A+B"
        return "> " + item
    }
    if (modeEcran == MODE_TACHES) {
        let t = prochaineTache()
        return t >= 0 ? "1re: " + tacheCourte(t) : "Aucune tache"
    }
    if (modeEcran == MODE_INFOS) return contenuInfos2()
    if (modeEcran == MODE_MSG) return msgL2
    return ligneAccueil2()
}

// ------------------------------ Boutons --------------------------------
// A = suivant, B = retour, A + B = valider. Le combo est reconnu comme
// un seul appui : le premier bouton ouvre une fenetre de 250 ms et si
// l'autre bouton est presse pendant cette fenetre, on valide au lieu
// d'executer l'action du premier bouton.
let enAttente = 0
input.onButtonPressed(Button.A, function () {
    reveillerEcran()
    if (enAttente == 2) {
        enAttente = 0
        validerSelection()
        return
    }
    enAttente = 1
    let combo = false
    let t = 0
    while (t < 250) {
        basic.pause(25)
        t += 25
        if (input.buttonIsPressed(Button.B)) {
            combo = true
            break
        }
    }
    if (enAttente == 1) {
        enAttente = 0
        if (combo) {
            validerSelection()
        } else {
            actionA()
        }
    }
})
input.onButtonPressed(Button.B, function () {
    reveillerEcran()
    if (enAttente == 1) return
    enAttente = 2
    let combo = false
    let t = 0
    while (t < 250) {
        basic.pause(25)
        t += 25
        if (input.buttonIsPressed(Button.A)) {
            combo = true
            break
        }
    }
    if (enAttente == 2) {
        enAttente = 0
        if (combo) {
            validerSelection()
        } else {
            actionB()
        }
    }
})
input.onLogoEvent(TouchTargetEvent.Touched, function () {
    reveillerEcran()
})
function ouvrirMenu() {
    modeEcran = MODE_MENU
    menuIndex = 0
    confirmFin = 0
    modeFin = input.runningTime() + 30000
}
function actionA() {
    if (modeEcran == MODE_ACCUEIL || modeEcran == MODE_MSG) {
        ouvrirMenu()
        return
    }
    if (modeEcran == MODE_MENU) {
        menuIndex = (menuIndex + 1) % menuItems.length
        confirmFin = 0
        modeFin = input.runningTime() + 30000
        return
    }
    if (modeEcran == MODE_INFOS) {
        pageInfo = (pageInfo + 1) % 3
        modeFin = input.runningTime() + 20000
        return
    }
    ouvrirMenu()
}
function actionB() {
    if (modeEcran == MODE_ACCUEIL || modeEcran == MODE_MSG) {
        ouvrirMenu()
        return
    }
    if (modeEcran == MODE_MENU) {
        modeEcran = MODE_ACCUEIL
        return
    }
    ouvrirMenu()
}
function validerSelection() {
    if (modeEcran == MODE_MENU) {
        validerMenu()
    } else {
        ouvrirMenu()
    }
}
function validerMenu() {
    if (menuIndex == 0) {
        modeEcran = MODE_ACCUEIL
    } else if (menuIndex == 1) {
        modeEcran = MODE_TACHES
        modeFin = input.runningTime() + 10000
    } else if (menuIndex == 2) {
        modeEcran = MODE_ACCUEIL
        control.inBackground(function () {
            allumerPCManuel()
        })
    } else if (menuIndex == 3) {
        if (input.runningTime() < confirmFin) {
            confirmFin = 0
            modeEcran = MODE_ACCUEIL
            appuyerBouton(TPS_FORCAGE)
        } else {
            confirmFin = input.runningTime() + 6000
            modeFin = input.runningTime() + 30000
        }
    } else if (menuIndex == 4) {
        modeEcran = MODE_INFOS
        pageInfo = 0
        modeFin = input.runningTime() + 20000
    }
}

// ------------------------------ Radio fiable ---------------------------
// Transport avec fragments + accuses de reception + retransmissions.
// Tour -> telecommande : paquets "D|iii|ss|donnees", accuse "A|iii"
// Telecommande -> tour : paquets "E|iii|ss|donnees", accuse "B|iii"
// La vitesse est adaptative : en cas d'echecs (pertes radio) les delais
// augmentent, si tout se passe bien ils se resserrent.
function ajusterVitesse(ok: boolean) {
    if (ok) {
        radioQual = Math.floor((radioQual * 9 + 10) / 10)
        FRAG_PAUSE = Math.max(FRAG_PAUSE_MIN, FRAG_PAUSE - 2)
        ATTENTE_ACK = Math.max(ATTENTE_ACK_MIN, ATTENTE_ACK - 30)
    } else {
        radioQual = Math.floor((radioQual * 9) / 10)
        FRAG_PAUSE = Math.min(FRAG_PAUSE_MAX, FRAG_PAUSE + 5)
        ATTENTE_ACK = Math.min(ATTENTE_ACK_MAX, ATTENTE_ACK + 100)
    }
}
function envoyerMessage(payload: string): boolean {
    txId = (txId + 1) % 1000
    let id = txId
    let nb = Math.floor((payload.length + FRAG - 1) / FRAG)
    if (nb == 0) nb = 1
    let ok = false
    for (let essai = 0; essai < TENTATIVES; essai++) {
        ackRecu = false
        for (let i = 0; i < nb; i++) {
            let morceau = partie(payload, i * FRAG, FRAG)
            radio.sendString("D|" + pad3(id) + "|" + pad2(i) + "|" + morceau)
            basic.pause(FRAG_PAUSE)
        }
        let att = 0
        while (!ackRecu && att < ATTENTE_ACK) {
            basic.pause(10)
            att += 10
        }
        if (ackRecu) {
            ok = true
            break
        }
    }
    ajusterVitesse(ok)
    return ok
}
function repondre(msg: string) {
    fileSortie.push(msg)
}
radio.onReceivedString(function (paquet: string) {
    if (paquet.length == 5 && partie(paquet, 0, 1) == "A") {
        if (parseInt(depuis(paquet, 2)) == txId) ackRecu = true
        return
    }
    if (paquet.length >= 9 && partie(paquet, 0, 1) == "E") {
        recevoirPaquet(paquet)
    }
})
function recevoirPaquet(p: string) {
    let id = parseInt(partie(p, 2, 3))
    let seq = parseInt(partie(p, 6, 2))
    if (isNaN(id) || isNaN(seq) || seq >= 100) return
    let data = depuis(p, 9)
    if (id == lastDelivered) {
        radio.sendString("B|" + pad3(id))
        return
    }
    if (id != rxId) {
        rxId = id
        rxParts = []
        rxSeen = []
        rxCount = 0
        rxMax = -1
    }
    if (!rxSeen[seq]) {
        rxSeen[seq] = true
        rxCount++
    }
    rxParts[seq] = data
    if (seq > rxMax) rxMax = seq
    if (rxCount == rxMax + 1) {
        let complet = ""
        for (let i = 0; i <= rxMax; i++) complet += rxParts[i]
        lastDelivered = id
        rxId = -1
        radio.sendString("B|" + pad3(id))
        compteurRadio++
        traiterMessageRecu(complet)
    }
}

// ------------------------------ Liaison USB ----------------------------
serial.onDataReceived(serial.delimiters(Delimiters.NewLine), function () {
    let ligne = serial.readLine()
    if (ligne.length == 0) return
    if (partie(ligne, 0, 1) == "@") {
        gererLigneSysteme(ligne)
        return
    }
    fileSortie.push(ligne)
})
function gererLigneSysteme(l: string) {
    if (l == "@ALIVE") {
        dernierSigneVie = input.runningTime()
        enBoot = false
        eteintVolontaire = false
        if (cmdEnAttente.length > 0) {
            let c = cmdEnAttente
            cmdEnAttente = ""
            serial.writeLine(c)
        }
    } else if (l == "@BYE") {
        dernierSigneVie = 0
        eteintVolontaire = true
    } else if (partie(l, 0, 6) == "@TIME|") {
        dernierSigneVie = input.runningTime()
        eteintVolontaire = false
        let p = l.split("|")
        if (p.length >= 3) reglerHorloge(p[1], p[2])
    } else if (partie(l, 0, 7) == "@STATS|") {
        dernierSigneVie = input.runningTime()
        let p = l.split("|")
        if (p.length >= 6) {
            cpuVal = parseInt(p[1])
            ramVal = parseInt(p[2])
            temp1Val = parseInt(p[3])
            temp2Val = parseInt(p[4])
            uptimeMin = parseInt(p[5])
        }
    }
}

// ------------------------------ Memoire radio --------------------------
// La memoire est tenue par l'autre micro:bit (la telecommande). Elle
// survit a nos re-initialisations (control.reset), c'est elle qui nous
// rappelle ce qu'on etait en train de faire apres la danse USB.
function demanderMemoireSet(typeEtCmd: string): boolean {
    while (memEnCours) basic.pause(50)
    memEnCours = true
    memRecue = false
    memReponse = 0
    repondre("@MEMSET|" + typeEtCmd)
    let attente = 0
    while (!memRecue && attente < 4000) {
        basic.pause(100)
        attente += 100
    }
    memEnCours = false
    return memRecue && memReponse == 3
}
function demanderMemoireEtat(): number {
    while (memEnCours) basic.pause(50)
    memEnCours = true
    let r = 0
    for (let essai = 0; essai < 2 && r == 0; essai++) {
        memRecue = false
        memReponse = 0
        repondre("@MEM?")
        let attente = 0
        while (!memRecue && attente < 4000) {
            basic.pause(100)
            attente += 100
        }
        if (memRecue) r = memReponse
    }
    memEnCours = false
    return r
}

// ------------------------------ Danse USB ------------------------------
// 1. on confie notre intention a la memoire radio (fait par l'appelant)
// 2. impulsion power
// 3. on attend la fin du boot (le daemon repond) pendant 35 s
// 4. pas de reponse -> la memoire radio est-elle toujours la ?
//      non  -> echec (radio perdue), message et abandon
//      oui  -> on etait en train de booter : on ne rallume PAS le PC,
//              on se re-initialise (control.reset) apres 5 s ; apres le
//              reset, sequenceMiseAHeure retrouve la memoire par radio
//              et continue, jusqu'a ce que l'USB s'enumere.
function danserEtAllumer(): boolean {
    danseEnCours = true
    afficherMessage("Allumage du PC", "en cours...", 0)
    appuyerBouton(TPS_ALLUMAGE)
    let attente = 0
    while (etatTour() != "ON" && attente < ATTENTE_BOOT_PC) {
        basic.pause(500)
        attente += 500
    }
    danseEnCours = false
    if (etatTour() == "ON") return true
    let r = demanderMemoireEtat()
    if (r != 1) {
        repondre("@MEMCLR")
        afficherMessage("Echec synchro", "PC laisse allume", 12000)
        return false
    }
    afficherMessage("Reinitialisation", "micro:bit USB", 0)
    basic.pause(PERIODE_RESET_USB)
    control.reset()
    return false
}
function finirSynchro() {
    repondre("@MEMCLR")
    let attente = 0
    while (maintenant() == 0 && attente < 60000) {
        basic.pause(1000)
        attente += 1000
    }
    if (maintenant() == 0) {
        afficherMessage("Heure non recue", "", 8000)
        return
    }
    afficherMessage("SYNCHRO OK", "", 6000)
    let t = prochaineTache()
    if (t >= 0 && t <= maintenant() + 300) {
        let idx = -1
        for (let i = 0; i < NB_TACHES; i++) {
            if (datesTaches[i] == t && !fait[i]) {
                idx = i
                break
            }
        }
        if (idx >= 0) {
            fait[idx] = true
            while (maintenant() < t) {
                basic.pause(2000)
            }
            executerTache(cmdTaches[idx])
        }
    } else {
        serial.writeLine("HALT")
        attente = 0
        while (attente < 90000) {
            basic.pause(2000)
            attente += 2000
            if (etatTour() == "ON") break
        }
        if (etatTour() == "ON") {
            appuyerBouton(TPS_FORCAGE)
        }
    }
}
function reprendreTache() {
    let cmd = memCmd
    repondre("@MEMCLR")
    let attente = 0
    while (maintenant() == 0 && attente < 30000) {
        basic.pause(1000)
        attente += 1000
    }
    if (cmd.length > 0) {
        afficherMessage("TACHE:" + partie(cmd, 0, 10), "", 8000)
        serial.writeLine("EXEC|" + cmd)
    }
}

// ------------------------------ Relais ---------------------------------
function appuyerBouton(ms: number) {
    control.inBackground(function () {
        if (ms >= 5000) {
            afficherMessage("EXTINCTION...", "", 8000)
        } else {
            afficherMessage("ALLUMAGE...", "", 8000)
        }
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 0 : 1)
        basic.pause(ms)
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 1 : 0)
        // L'appel de courant du relais fait planter le LCD : la
        // re-initialisation est demandee 1 s apres le relachement, elle
        // sera faite par la boucle d'affichage (seul acces a l'ecran).
        basic.pause(1000)
        demanderReinit(0)
        if (ms >= 5000) {
            dernierSigneVie = 0
            enBoot = false
            eteintVolontaire = true
        } else {
            enBoot = true
            echeanceBoot = input.runningTime() + 300000
        }
    })
}
function allumerPCManuel() {
    if (danseEnCours) return
    if (etatTour() == "ON") return
    if (demanderMemoireSet("A")) {
        if (danserEtAllumer()) {
            repondre("@MEMCLR")
            modeEcran = MODE_ACCUEIL
        }
    } else {
        appuyerBouton(TPS_ALLUMAGE)
    }
}

// ------------------------------ Commandes radio ------------------------
function traiterMessageRecu(m: string) {
    if (partie(m, 0, 1) == "@") {
        gererCommande(m)
    } else {
        serial.writeLine(m)
    }
}
function gererCommande(c: string) {
    let p = c.split("|")
    let cmd = p[0]
    if (cmd == "@PWR1") {
        repondre("@STAT|" + etatTour() + "|" + heureCourte())
        control.inBackground(function () {
            allumerPCManuel()
        })
    } else if (cmd == "@PWR0") {
        appuyerBouton(TPS_FORCAGE)
        dernierSigneVie = 0
        enBoot = false
        eteintVolontaire = true
        repondre("@STAT|OFF|" + heureCourte())
    } else if (cmd == "@STAT") {
        let t = prochaineTache()
        repondre("@STAT|" + etatTour() + "|" + heureCourte() + "|" + (t >= 0 ? tacheCourte(t) : "-"))
    } else if (cmd == "@TIME" && p.length >= 3) {
        reglerHorloge(p[1], p[2])
        repondre("@OKTIME")
    } else if (cmd == "@TASKS?") {
        for (let i = 0; i < NB_TACHES; i++) {
            if (datesTaches[i] >= 0) {
                repondre("@TASK|" + i + "|" + (fait[i] ? "1" : "0") + "|" + dateTexte(datesTaches[i]) + "|" + heureLongue(datesTaches[i]) + "|" + cmdTaches[i])
            }
        }
        repondre("@TASKSFIN")
    } else if (partie(cmd, 0, 5) == "@TASK") {
        gererTache(c)
    } else if (cmd == "@MEMOK") {
        memRecue = true
        memReponse = 3
    } else if (cmd == "@MEMOUI") {
        memType = p.length >= 2 ? p[1] : ""
        memCmd = joindre(p, 2)
        memRecue = true
        memReponse = 1
    } else if (cmd == "@MEMNON") {
        memRecue = true
        memReponse = 2
    }
}
function gererTache(c: string) {
    let idx = parseInt(partie(c, 5, 1))
    if (isNaN(idx) || idx < 0 || idx >= NB_TACHES) return
    let reste = depuis(c, 7)
    let p = reste.split("|")
    if (p.length >= 3 && p[0].length == 10) {
        let e = epochDe(p[0], p[1])
        if (e > 0) {
            let cmdTxt = p[2]
            for (let k = 3; k < p.length; k++) cmdTxt += "|" + p[k]
            datesTaches[idx] = e
            cmdTaches[idx] = cmdTxt
            fait[idx] = false
            repondre("@TASKOK|" + idx)
            return
        }
    }
    datesTaches[idx] = -1
    cmdTaches[idx] = ""
    fait[idx] = false
    repondre("@TASKOK|" + idx)
}

// ------------------------------ Taches planifiees ----------------------
function executerTache(cmd: string) {
    afficherMessage("TACHE:" + partie(cmd, 0, 10), "", 8000)
    if (etatTour() == "ON") {
        serial.writeLine("EXEC|" + cmd)
        return
    }
    if (danseEnCours) {
        cmdEnAttente = "EXEC|" + cmd
        return
    }
    if (etatTour() == "BOOT") {
        let attente = 0
        while (etatTour() == "BOOT" && attente < 300000) {
            basic.pause(2000)
            attente += 2000
        }
        if (etatTour() == "ON") {
            serial.writeLine("EXEC|" + cmd)
        } else {
            cmdEnAttente = "EXEC|" + cmd
        }
        return
    }
    if (demanderMemoireSet("T|" + cmd)) {
        if (danserEtAllumer()) {
            repondre("@MEMCLR")
            serial.writeLine("EXEC|" + cmd)
        }
    } else {
        afficherMessage("Allumez le PC", "avant micro:bit", 15000)
    }
}
control.inBackground(function () {
    while (true) {
        basic.pause(20000)
        let e = maintenant()
        if (e > 0) {
            for (let i = 0; i < NB_TACHES; i++) {
                if (datesTaches[i] >= 0 && !fait[i] && e >= datesTaches[i]) {
                    fait[i] = true
                    executerTache(cmdTaches[i])
                }
            }
        }
    }
})

// ------------------------------ Mise a l'heure au demarrage ------------
// Au demarrage de la micro:bit (reflash, changement de piles, reset de
// la danse USB) :
//  - memoire radio presente -> on etait en train de faire quelque chose
//      * le daemon repond : on finit (synchro / tache / rien)
//      * pas de reponse : on etait en train de booter, on ne rallume
//        PAS le PC, on se re-reset apres 5 s
//  - pas de memoire, daemon muet, telecommande injoignable -> on ne fait
//    rien et on affiche "Allumez le PC avant micro:bit"
//  - pas de memoire, daemon muet, telecommande la -> memoire S, on
//    allume le PC (danse USB), puis synchro de l'heure :
//      * tache prevue dans les 5 min -> on l'execute a l'heure dite
//      * sinon -> arret propre du PC (force en secours)
function sequenceMiseAHeure() {
    if (enBoot) return
    let r = demanderMemoireEtat()
    if (r == 1) {
        let attente = 0
        while (dernierSigneVie == 0 && attente < 20000) {
            basic.pause(500)
            attente += 500
        }
        if (dernierSigneVie > 0) {
            if (memType == "S") {
                finirSynchro()
            } else if (memType == "T") {
                reprendreTache()
            } else {
                repondre("@MEMCLR")
            }
        } else {
            afficherMessage("Reinitialisation", "micro:bit USB", 0)
            basic.pause(PERIODE_RESET_USB)
            control.reset()
        }
        return
    }
    let attente = 0
    while (dernierSigneVie == 0 && attente < 20000) {
        basic.pause(500)
        attente += 500
        if (enBoot) return
    }
    if (enBoot) return
    if (dernierSigneVie > 0) return
    if (!demanderMemoireSet("S")) {
        afficherMessage("Allumez le PC", "avant micro:bit", 15000)
        return
    }
    danserEtAllumer()
    if (etatTour() == "ON") {
        finirSynchro()
    }
}

// Detection de fin de demarrage : on sollicite l'USB en permanence tant
// que le daemon ne repond pas (y compris pendant le boot et quand l'etat
// est inconnu) ; sinon la micro:bit se tait pendant tout le demarrage et
// le lien USB ne se reveille jamais.
control.inBackground(function () {
    while (true) {
        if (etatTour() != "ON") {
            serial.writeLine("@BOOT?")
        }
        basic.pause(2000)
    }
})

// Emission des messages en attente (file, un a la fois).
control.inBackground(function () {
    while (true) {
        if (fileSortie.length > 0) {
            let m = fileSortie.shift()
            if (!envoyerMessage(m)) {
                afficherMessage("RADIO PERDU", "", 3000)
            }
        } else {
            basic.pause(5)
        }
    }
})

// ------------------------------ Boucle ecran ---------------------------
// Seule cette boucle accede au LCD (periode 200 ms). Veille apres 5 min,
// re-initialisations demandees par les autres fibers, re-initialisation
// preventive toutes les 60 s, ecriture differentielle des deux lignes.
basic.forever(function () {
    if (!lcdPret) {
        basic.pause(100)
        return
    }
    let t = input.runningTime()
    if (modeEcran == MODE_MSG) {
        if (msgFin > 0 && t > msgFin) {
            modeEcran = MODE_ACCUEIL
        }
    } else if (modeEcran != MODE_ACCUEIL && t > modeFin) {
        modeEcran = MODE_ACCUEIL
    }
    if (t > pageAccueilFin) {
        pageAccueil = 1 - pageAccueil
        pageAccueilFin = t + 5000
    }
    if (!ecranEnVeille && t - derniereActivite > DELAI_ECRAN) {
        ecranEnVeille = true
        I2C_LCD1602.BacklightOff()
    }
    if (reinitDemandee && t >= reinitQuand) {
        reinitDemandee = false
        initialiserLCD()
    } else {
        compteurInit += 1
        if (compteurInit >= 300) {
            initialiserLCD()
        }
    }
    if (!ecranEnVeille) {
        lcdCur1 = ecrireLigneDiff(contenuLigne1(), 0, lcdCur1)
        lcdCur2 = ecrireLigneDiff(contenuLigne2(), 1, lcdCur2)
    }
    basic.pause(200)
})

// ------------------------------ Demarrage ------------------------------
radio.setGroup(GROUPE_RADIO)
radio.setTransmitPower(7)
radio.setTransmitSerialNumber(false)
serial.setBaudRate(115200)
// On laisse le temps a l'ecran de s'alimenter, puis on tente plusieurs
// initialisations au cas ou le 5V du LCD arrive en retard. La boucle
// d'affichage attend lcdPret pour ne jamais ecrire en meme temps.
basic.pause(100)
for (let i = 0; i < 3; i++) {
    initialiserLCD()
    basic.pause(400)
}
lcdPret = true
derniereActivite = input.runningTime()
pageAccueilFin = derniereActivite + 5000
control.inBackground(function () {
    basic.pause(1000)
    sequenceMiseAHeure()
})
