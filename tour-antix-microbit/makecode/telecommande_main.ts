// =====================================================================
// micro:bit "TELECOMMANDE"  -  branche en USB au PC (Windows / Mint)
// A coller dans MakeCode (vue JavaScript) d'un projet micro:bit V2.
// (pas d'extension necessaire)
// ---------------------------------------------------------------------
// Role : pont transparent entre le port USB (le programme Python du PC
// parle ici, 115200 bauds) et la radio vers le micro:bit de la tour.
// Transport fiable : fragments + accusés de reception + retransmissions,
// avec vitesse ADAPTATIVE (delais ajustes selon le taux d'echec).
//   PC -> tour : lignes serie -> paquets "E|iii|ss|donnees" (accuse "B|iii")
//   tour -> PC : paquets "D|iii|ss|donnees" (accuse "A|iii") -> lignes serie
// MEMOIRE RADIO : quand le PC de la tour est eteint, son USB ne presente
// pas la micro:bit (puissance seule). La micro:bit de la tour se fait
// donc re-initialiser plusieurs fois pendant le boot ; pour ne pas
// perdre le fil, elle confie ici son intention avant d'allumer le PC :
//   @MEMSET|S|cmd / @MEMSET|A / @MEMSET|T|cmd -> @MEMOK
//   @MEM?  -> @MEMOUI|type|cmd (memoire de moins de 15 min) ou @MEMNON
//   @MEMCLR -> @MEMOK
// Types : S = synchro de l'heure, A = allumage manuel, T = tache.
// Ces messages sont traits ici et ne vont JAMAIS au port serie.
// =====================================================================

// ------------------------------ Reglages ------------------------------
let GROUPE_RADIO = 7          // identique sur les deux micro:bits
let FRAG = 9

// Vitesse radio adaptative (limites et valeurs de depart) :
let FRAG_PAUSE = 12           // pause entre deux fragments (ms)
let FRAG_PAUSE_MIN = 4
let FRAG_PAUSE_MAX = 40
let ATTENTE_ACK = 350         // attente d'un accuse de reception (ms)
let ATTENTE_ACK_MIN = 100
let ATTENTE_ACK_MAX = 700
let TENTATIVES = 4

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
let pixelAllume = false
let compteurRadio = 0
let memoireQuand = 0
let memoireType = ""
let memoireCmd = ""
let MEMOIRE_DUREE = 900000     // 15 min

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

// ------------------------------ Transport radio ------------------------
// Vitesse adaptative : en cas d'echecs (pertes radio) les delais
// augmentent, si tout se passe bien ils se resserrent.
function ajusterVitesse(ok: boolean) {
    if (ok) {
        FRAG_PAUSE = Math.max(FRAG_PAUSE_MIN, FRAG_PAUSE - 2)
        ATTENTE_ACK = Math.max(ATTENTE_ACK_MIN, ATTENTE_ACK - 30)
    } else {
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
            radio.sendString("E|" + pad3(id) + "|" + pad2(i) + "|" + morceau)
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
radio.onReceivedString(function (paquet: string) {
    if (paquet.length == 5 && partie(paquet, 0, 1) == "B") {
        if (parseInt(depuis(paquet, 2)) == txId) ackRecu = true
        return
    }
    if (paquet.length >= 9 && partie(paquet, 0, 1) == "D") {
        recevoirPaquet(paquet)
    }
})
function recevoirPaquet(p: string) {
    let id = parseInt(partie(p, 2, 3))
    let seq = parseInt(partie(p, 6, 2))
    if (isNaN(id) || isNaN(seq) || seq >= 100) return
    let data = depuis(p, 9)
    if (id == lastDelivered) {
        radio.sendString("A|" + pad3(id))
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
        radio.sendString("A|" + pad3(id))
        compteurRadio++
        traiterMessageRecu(complet)
    }
}
function traiterMessageRecu(m: string) {
    let p = m.split("|")
    if (p[0] == "@MEMSET") {
        memoireQuand = input.runningTime()
        memoireType = p.length >= 2 ? p[1] : "S"
        memoireCmd = joindre(p, 2)
        fileSortie.push("@MEMOK")
        return
    }
    if (p[0] == "@MEM?") {
        if (memoireQuand > 0 && input.runningTime() - memoireQuand < MEMOIRE_DUREE) {
            if (memoireCmd.length > 0) {
                fileSortie.push("@MEMOUI|" + memoireType + "|" + memoireCmd)
            } else {
                fileSortie.push("@MEMOUI|" + memoireType)
            }
        } else {
            memoireQuand = 0
            fileSortie.push("@MEMNON")
        }
        return
    }
    if (p[0] == "@MEMCLR") {
        memoireQuand = 0
        memoireType = ""
        memoireCmd = ""
        fileSortie.push("@MEMOK")
        return
    }
    serial.writeLine(m)
    clignote()
}
function clignote() {
    pixelAllume = !pixelAllume
    if (pixelAllume) {
        led.plot(2, 2)
    } else {
        led.unplot(2, 2)
    }
}

// ------------------------------ Pont serie -----------------------------
serial.onDataReceived(serial.delimiters(Delimiters.NewLine), function () {
    let ligne = serial.readLine()
    if (ligne.length > 0) {
        fileSortie.push(ligne)
    }
})
control.inBackground(function () {
    while (true) {
        if (fileSortie.length > 0) {
            let m = fileSortie.shift()
            if (!envoyerMessage(m)) {
                serial.writeLine("N|RADIO PERDU|" + partie(m, 0, 40))
            }
        } else {
            basic.pause(5)
        }
    }
})

// Bouton A : demander le statut a la tour (test sans le logiciel PC)
input.onButtonPressed(Button.A, function () {
    fileSortie.push("@STAT")
})

// ------------------------------ Demarrage ------------------------------
radio.setGroup(GROUPE_RADIO)
radio.setTransmitPower(7)
radio.setTransmitSerialNumber(false)
serial.setBaudRate(115200)
basic.showIcon(IconNames.Happy)
