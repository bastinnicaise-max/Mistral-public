// =====================================================================
// micro:bit "TOUR"  -  Telecommande de la tour antiX
// A coller dans MakeCode (vue JavaScript) d'un projet micro:bit V2.
// AVANT de coller : ajouter l'extension LCD :
//   Extensions -> coller https://github.com/makecode-extensions/i2cLCD1602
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
//  - LCD I2C 16x2 :
//      * Accueil : etat PC ("PC allume", "PC eteint", en cours
//        d'allumage), heure, CPU / RAM, qualite radio, taches
//      * Options rapides (bouton A ou B) : voir les taches, allumer le
//        PC, eteindre le PC (confirmation), infos supplementaires
//        (temperatures, qualite connexion, uptime, details taches)
//      * Retroeclairage eteint apres 5 min ; un appui sur A, B ou le
//        logo le rallume
//  - Planificateur : allume la tour a l'heure demandee puis envoie la
//    commande au daemon
// Boutons : A = suivant (menu / infos), B = valider, logo = reveil.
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

// Vitesse radio adaptative (limites et valeurs de depart) :
let FRAG_PAUSE = 12           // pause entre deux fragments (ms)
let FRAG_PAUSE_MIN = 4
let FRAG_PAUSE_MAX = 40
let ATTENTE_ACK = 350         // attente d'un accuse de reception (ms)
let ATTENTE_ACK_MIN = 100
let ATTENTE_ACK_MAX = 700
let TENTATIVES = 4

let SEUIL_VIVANT = 45000      // sans nouvelle du daemon depuis autant de ms => OFF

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
let msgTemp = ""
let msgTempFin = 0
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

// Ecran : modes
let MODE_ACCUEIL = 0
let MODE_MENU = 1
let MODE_TACHES = 2
let MODE_INFOS = 3
let modeEcran = 0
let modeFin = 0
let menuIndex = 0
let pageAccueil = 0
let pageAccueilFin = 0
let pageInfo = 0
let confirmFin = 0
let derniereActivite = 0
let menuItems = ["Fermer", "Voir les taches", "Allumer le PC", "Eteindre le PC", "Infos supp."]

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
// Le HD44780 doit etre re-initialise si son alimentation arrive apres
// celle de la micro:bit ou apres un micro-coupure : on re-initialise
// donc l'ecran periodiquement (toutes les 60 s) et a chaque reveil.
// ATTENTION : plusieurs fibers (boucle d'affichage, boutons, relais,
// serie, planificateur...) veulent ecrire sur l'ecran. Chaque sequence
// de commandes contient des pauses : sans protection, deux sequences
// s'entrelacent, le HD44780 se desynchronise et l'ecran se fige.
// Toutes les operations LCD passent donc par un verrou.
let compteurInit = 0
let lcdOccupe = false
let ecranEnVeille = false
function lcdVerrouiller() {
    while (lcdOccupe) basic.pause(5)
    lcdOccupe = true
}
function lcdLiberer() {
    lcdOccupe = false
}
function initLCDInterne() {
    I2C_LCD1602.LcdInit(0)
    if (ecranEnVeille) {
        I2C_LCD1602.off()
    } else {
        I2C_LCD1602.BacklightOn()
    }
    I2C_LCD1602.clear()
    basic.pause(2)
    majLCDInterne()
}
function initLCD() {
    lcdVerrouiller()
    initLCDInterne()
    lcdLiberer()
}
function afficherTemporaire(msg: string, ms: number) {
    msgTemp = msg
    msgTempFin = input.runningTime() + ms
}
function reveillerEcran() {
    derniereActivite = input.runningTime()
    ecranEnVeille = false
    initLCD()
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
function majLCDInterne() {
    if (modeEcran == MODE_MENU) {
        let item = menuItems[menuIndex]
        if (menuIndex == 3 && input.runningTime() < confirmFin) item = "Confirmer : B"
        I2C_LCD1602.ShowString(pad16("Options rapides"), 0, 0)
        I2C_LCD1602.ShowString(pad16("> " + item), 0, 1)
        return
    }
    if (modeEcran == MODE_TACHES) {
        let t = prochaineTache()
        I2C_LCD1602.ShowString(pad16("Taches en att:" + nbTachesEnAttente()), 0, 0)
        I2C_LCD1602.ShowString(pad16(t >= 0 ? "1re: " + tacheCourte(t) : "Aucune tache"), 0, 1)
        return
    }
    if (modeEcran == MODE_INFOS) {
        if (pageInfo == 0) {
            I2C_LCD1602.ShowString(pad16("CPU:" + cpuVal + "% RAM:" + ramVal + "%"), 0, 0)
            I2C_LCD1602.ShowString(pad16("Uptime " + uptimeTexte()), 0, 1)
        } else if (pageInfo == 1) {
            I2C_LCD1602.ShowString(pad16(temp1Val > 0 ? "Temp 1: " + temp1Val + " C" : "Temp 1: n/a"), 0, 0)
            I2C_LCD1602.ShowString(pad16(temp2Val > 0 ? "Temp 2: " + temp2Val + " C" : "Temp 2: n/a"), 0, 1)
        } else {
            I2C_LCD1602.ShowString(pad16("Connexion radio:"), 0, 0)
            I2C_LCD1602.ShowString(pad16(radioQual + "%  recus:" + compteurRadio), 0, 1)
        }
        return
    }
    // MODE_ACCUEIL (avec messages temporaires comme ALLUMAGE...)
    let l1 = ligneAccueil1()
    let l2 = ligneAccueil2()
    if (input.runningTime() < msgTempFin) l2 = msgTemp
    I2C_LCD1602.ShowString(pad16(l1), 0, 0)
    I2C_LCD1602.ShowString(pad16(l2), 0, 1)
}
function majLCD() {
    lcdVerrouiller()
    majLCDInterne()
    lcdLiberer()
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
    if (ligne == "@BOOT?") {
        serial.writeLine("@ALIVE")
        return
    }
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
        majLCD()
    } else if (l == "@BYE") {
        dernierSigneVie = 0
        eteintVolontaire = true
        majLCD()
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
        appuyerBouton(TPS_ALLUMAGE)
        repondre("@STAT|" + etatTour() + "|" + heureCourte())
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

// ------------------------------ Relais ---------------------------------
function appuyerBouton(ms: number) {
    control.inBackground(function () {
        if (ms >= 5000) {
            afficherTemporaire("EXTINCTION...", 4000)
        } else {
            afficherTemporaire("ALLUMAGE...", 4000)
        }
        majLCD()
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 0 : 1)
        basic.pause(ms)
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 1 : 0)
        // L'appel de courant du relais fait planter le LCD : on le
        // re-initialise une seconde apres le relachement du relais.
        basic.pause(1000)
        initLCD()
        if (ms >= 5000) {
            dernierSigneVie = 0
            enBoot = false
            eteintVolontaire = true
        } else {
            enBoot = true
            echeanceBoot = input.runningTime() + 300000
        }
        majLCD()
    })
}

// ------------------------------ Options rapides ------------------------
function ouvrirMenu() {
    modeEcran = MODE_MENU
    menuIndex = 0
    confirmFin = 0
    modeFin = input.runningTime() + 30000
}
function validerMenu() {
    if (menuIndex == 0) {
        modeEcran = MODE_ACCUEIL
    } else if (menuIndex == 1) {
        modeEcran = MODE_TACHES
        modeFin = input.runningTime() + 10000
    } else if (menuIndex == 2) {
        modeEcran = MODE_ACCUEIL
        appuyerBouton(TPS_ALLUMAGE)
    } else if (menuIndex == 3) {
        if (input.runningTime() < confirmFin) {
            confirmFin = 0
            modeEcran = MODE_ACCUEIL
            appuyerBouton(TPS_FORCAGE)
        } else {
            confirmFin = input.runningTime() + 5000
            modeFin = input.runningTime() + 30000
        }
    } else if (menuIndex == 4) {
        modeEcran = MODE_INFOS
        pageInfo = 0
        modeFin = input.runningTime() + 20000
    }
    majLCD()
}
function boutonAppuye() {
    let ecranEteint = input.runningTime() - derniereActivite > DELAI_ECRAN
    reveillerEcran()
    return !ecranEteint
}
input.onButtonPressed(Button.A, function () {
    if (!boutonAppuye()) {
        majLCD()
        return
    }
    if (modeEcran == MODE_ACCUEIL) {
        ouvrirMenu()
    } else if (modeEcran == MODE_MENU) {
        menuIndex = (menuIndex + 1) % menuItems.length
        confirmFin = 0
        modeFin = input.runningTime() + 30000
    } else if (modeEcran == MODE_INFOS) {
        pageInfo = (pageInfo + 1) % 3
        modeFin = input.runningTime() + 20000
    }
    majLCD()
})
input.onButtonPressed(Button.B, function () {
    if (!boutonAppuye()) {
        majLCD()
        return
    }
    if (modeEcran == MODE_ACCUEIL) {
        ouvrirMenu()
    } else if (modeEcran == MODE_MENU) {
        validerMenu()
    } else {
        modeEcran = MODE_MENU
        modeFin = input.runningTime() + 30000
    }
    majLCD()
})
input.onLogoEvent(TouchTargetEvent.Touched, function () {
    reveillerEcran()
})

// ------------------------------ Planificateur --------------------------
function executerTache(cmd: string) {
    afficherTemporaire("TACHE:" + partie(cmd, 0, 10), 8000)
    majLCD()
    if (etatTour() != "ON") {
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 0 : 1)
        basic.pause(TPS_ALLUMAGE)
        pins.digitalWritePin(PIN_RELAIS, RELAIS_INVERSE ? 1 : 0)
        basic.pause(1000)
        initLCD()
        enBoot = true
        echeanceBoot = input.runningTime() + 300000
        let attente = 0
        while (etatTour() != "ON" && attente < 300000) {
            basic.pause(2000)
            attente += 2000
        }
    }
    if (etatTour() == "ON") {
        cmdEnAttente = ""
        serial.writeLine("EXEC|" + cmd)
    } else {
        cmdEnAttente = "EXEC|" + cmd
    }
    majLCD()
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
// Au demarrage de la micro:bit (reflash, changement de piles...) :
//  - si le PC est deja allume : rien a faire
//  - sinon on l'allume uniquement pour recevoir l'heure du daemon
//  - tache prevue dans les 5 min => on reste allume et on l'execute
//    a l'heure prevue
//  - sinon on re-eteint le PC (arret propre ; extinction forcee en
//    secours si le daemon n'arrive pas a eteindre)
function sequenceMiseAHeure() {
    let attente = 0
    while (dernierSigneVie == 0 && attente < 20000) {
        basic.pause(500)
        attente += 500
    }
    if (dernierSigneVie > 0 || enBoot) return
    afficherTemporaire("SYNCHRO: ALLUMAGE", 5000)
    appuyerBouton(TPS_ALLUMAGE)
    attente = 0
    while (etatTour() != "ON" && attente < 300000) {
        basic.pause(2000)
        attente += 2000
    }
    if (etatTour() != "ON") return
    attente = 0
    while (maintenant() == 0 && attente < 60000) {
        basic.pause(1000)
        attente += 1000
    }
    if (maintenant() == 0) {
        afficherTemporaire("HEURE NON RECUE", 5000)
        return
    }
    afficherTemporaire("SYNCHRO OK", 5000)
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
control.inBackground(function () {
    basic.pause(3000)
    sequenceMiseAHeure()
})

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
                afficherTemporaire("RADIO PERDU", 3000)
            }
        } else {
            basic.pause(5)
        }
    }
})

// ------------------------------ Boucle ecran ---------------------------
basic.forever(function () {
    if (modeEcran != MODE_ACCUEIL && input.runningTime() > modeFin) {
        modeEcran = MODE_ACCUEIL
    }
    if (input.runningTime() > pageAccueilFin) {
        pageAccueil = 1 - pageAccueil
        pageAccueilFin = input.runningTime() + 5000
    }
    if (input.runningTime() - derniereActivite > DELAI_ECRAN) {
        if (!ecranEnVeille) {
            ecranEnVeille = true
            lcdVerrouiller()
            I2C_LCD1602.BacklightOff()
            lcdLiberer()
        }
    } else {
        ecranEnVeille = false
    }
    compteurInit += 1
    if (compteurInit >= 60) {
        compteurInit = 0
        initLCD()
    } else {
        majLCD()
    }
    basic.pause(1000)
})

// ------------------------------ Demarrage ------------------------------
radio.setGroup(GROUPE_RADIO)
radio.setTransmitPower(7)
radio.setTransmitSerialNumber(false)
serial.setBaudRate(115200)
// On laisse le temps a l'ecran de s'alimenter, puis on tente plusieurs
// initialisations au cas ou le 5V du LCD arrive en retard.
basic.pause(100)
for (let i = 0; i < 3; i++) {
    initLCD()
    basic.pause(400)
}
I2C_LCD1602.ShowString(pad16("micro:bit TOUR"), 0, 0)
I2C_LCD1602.ShowString(pad16("pret"), 0, 1)
derniereActivite = input.runningTime()
