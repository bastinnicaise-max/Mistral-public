// ============================================================
//  NAS Power Controller — ESP32-S3-DevKitC-1 (N16R8)
//  - Surveille le PC (NAS antiX) toutes les 5 s via WiFi/HTTP
//  - Allume le PC : impulsion relais sur les pins PWR_SW
//  - Séquence : appui -> 10 min -> 2e appui -> 5 min -> arrêt forcé 6 s -> erreur
//  - Arrêt propre : demande au serveur de finir ses tâches puis s'éteindre
//  - Réveil programmé (7h00) si des tâches attendent, horloge NTP
//  - Portail de configuration si le WiFi échoue (AP "NAS-Power")
// ============================================================

#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <WebServer.h>
#include <HTTPClient.h>
// HTTPUpload est declare dans WebServer.h (deja inclus) — pas d'en-tete separe
#include <Update.h>
#include <Preferences.h>
#include <time.h>

#include "config.h"

// ---------------- état global ----------------

Preferences prefs;
WebServer server(80);

char wifiSsid[65], wifiPass[65], pcUrl[128], pcToken[65];
char adminPass[65], espIp[16], espGw[16], espSn[16];
// vrai drapeau « identifiants WiFi saisis via le portail » (persisté en NVS) :
// on ne peut PAS se fier à ssid != DEFAULT_WIFI_SSID, car l'utilisateur peut
// avoir mis son vrai réseau dans config.h
bool wifiConfigured = false;

enum PcState { PC_OFF, PC_ON, PC_BOOTING, PC_ERROR };
PcState pcState = PC_OFF;

enum BootPhase { BOOT_NONE, BOOT_WAIT1, BOOT_WAIT2, BOOT_FORCE };
BootPhase bootPhase = BOOT_NONE;
uint32_t bootDeadline = 0;
uint32_t lastPoll = 0;
// apprentissage du temps de démarrage du PC : durée des 3 derniers allumages
// (déclenchés par l'ESP32), moyenne + 1 min de marge = attente avant rappui
int bootSamples[3] = {0, 0, 0};
int bootSampleCount = 0;
uint32_t bootStartMs = 0;   // heure du dernier appui (chrono affiché sur la page)
int bootTotalSec = 0;       // attente totale retenue pour l'essai en cours
uint32_t lastWakeCheck = 0;
int lastTriggerDay = -1;
String lastRegisteredIP;

#define PORTAL_SCAN_MAX 20

bool portalMode = false;
String portalNote;
// résultats du dernier scan WiFi, remplis HORS mode AP : un scan synchrone
// pendant que l'AP est actif déconnecte les clients du portail (le téléphone
// repart sur son propre réseau avant que le formulaire ne soit envoyé)
String cachedNetworks[PORTAL_SCAN_MAX];
int cachedCount = 0;
bool wakeEnabled = false;
int wakeHour = DEFAULT_WAKE_HOUR, wakeMin = DEFAULT_WAKE_MIN;

int pcTasksRunning = 0, pcTasksWaiting = 0;
uint32_t lastMdnsTry = 0;
int lastPcHttp = 0;   // code HTTP du dernier contact avec le PC (0 = injoignable)
bool otaAuthed = false;   // jeton validé au début d'un transfert OTA
bool maintenance = false; // mode maintenance (posé par le NAS) : pas d'allumage
bool pcPoweroff = false;  // le PC annonce une extinction en cours (fraîcheur = dernier ping)
bool updating = false;      // mise à jour logicielle en cours (posé par le NAS)
uint32_t updatingUntil = 0; // garde-fou : l'état retombe tout seul (30 min)
// persistance NVS de l'état « Mise à jour » : si la carte redémarre pendant
// l'installation (coupure, reset), l'état est restauré au boot (epoch Unix,
// expire tout seul après 30 min — une installation dure ~2-5 min)
uint32_t updUntilEpoch = 0;
// cool-down après une extinction détectée (60 s max) : on ne laisse pas des
// utilisateurs impatients rallumer le PC pendant qu'il finit de s'éteindre
bool pcWasUp = false;
uint32_t downCooldownUntil = 0;
// ---- veille anti-crash : rallume le PC après une extinction NON voulue ----
// (crash, coupure, extinction sauvage) pendant la fenêtre de travail, hors
// maintenance/mise à jour, et JAMAIS pour un arrêt demandé par le serveur.
int winStart = 7, winEnd = 18;    // fenêtre de travail (posée par le serveur)
uint32_t voluntaryUntil = 0;      // le serveur a annoncé une extinction volontaire
bool wdVoluntary = false;         // cette chute est un arrêt volontaire
uint32_t wdDownSince = 0;         // début de la chute constatée
int wdTries = 0;                  // tentatives de rallumage (max 3)
bool wdBlocked = false;           // abandon pour cet incident
// démarrage différé armé par le serveur (test du relais) : quand l'heure
// vient, on n'appuie QUE si le PC est bien éteint (jamais sur un PC allumé)
bool bootDelayArmed = false;
uint32_t bootDelayAt = 0;

// ---------------- relais ----------------

inline void relayOn() { digitalWrite(RELAY_PIN, RELAY_ACTIVE_LOW ? LOW : HIGH); }
inline void relayOff() { digitalWrite(RELAY_PIN, RELAY_ACTIVE_LOW ? HIGH : LOW); }

void pressPower(uint32_t ms) {
  relayOn();
  delay(ms);
  relayOff();
}

// ---------------- configuration (NVS) ----------------

void loadConfig() {
  if (!prefs.begin("nas", true)) {
    Serial.println("[config] NVS illisible (premier boot ?) -> valeurs d'usine");
    return;
  }
  strlcpy(wifiSsid, prefs.getString("ssid", DEFAULT_WIFI_SSID).c_str(), sizeof(wifiSsid));
  strlcpy(wifiPass, prefs.getString("pass", DEFAULT_WIFI_PASS).c_str(), sizeof(wifiPass));
  strlcpy(pcUrl, prefs.getString("pcurl", DEFAULT_PC_URL).c_str(), sizeof(pcUrl));
  strlcpy(pcToken, prefs.getString("token", DEFAULT_PC_TOKEN).c_str(), sizeof(pcToken));
  strlcpy(adminPass, prefs.getString("apass", DEFAULT_ADMIN_PASS).c_str(), sizeof(adminPass));
  strlcpy(espIp, prefs.getString("espip", DEFAULT_ESP_IP).c_str(), sizeof(espIp));
  strlcpy(espGw, prefs.getString("espgw", DEFAULT_ESP_GW).c_str(), sizeof(espGw));
  strlcpy(espSn, prefs.getString("espsn", DEFAULT_ESP_SN).c_str(), sizeof(espSn));
  wakeEnabled = prefs.getBool("wakeEn", false);
  wakeHour = prefs.getInt("wakeH", DEFAULT_WAKE_HOUR);
  wakeMin = prefs.getInt("wakeM", DEFAULT_WAKE_MIN);
  wifiConfigured = prefs.getBool("cfg", false);
  bootSampleCount = (int)prefs.getUChar("btN", 0);
  if (bootSampleCount < 0 || bootSampleCount > 3) bootSampleCount = 0;
  for (int i = 0; i < bootSampleCount; i++) {
    char k[8];
    snprintf(k, sizeof(k), "bt%d", i);
    bootSamples[i] = prefs.getInt(k, 0);
  }
  updUntilEpoch = prefs.getUInt("updUntil", 0);
  if (updUntilEpoch) {
    Serial.printf("[config] état « Mise à jour » restauré depuis la NVS (expire à %u)\n",
                  (unsigned)updUntilEpoch);
  }
  prefs.end();
  Serial.printf("[config] ssid='%s' espip='%s' admin pass=%d caractères\n",
                wifiSsid, espIp, (int)strlen(adminPass));
}

bool saveConfig() {
  if (!prefs.begin("nas", false)) {
    Serial.println("[config] ERREUR : ouverture NVS en écriture impossible !");
    return false;
  }
  prefs.putString("ssid", wifiSsid);
  prefs.putString("pass", wifiPass);
  prefs.putString("pcurl", pcUrl);
  prefs.putString("token", pcToken);
  prefs.putString("apass", adminPass);
  prefs.putString("espip", espIp);
  prefs.putString("espgw", espGw);
  prefs.putString("espsn", espSn);
  prefs.putBool("wakeEn", wakeEnabled);
  prefs.putInt("wakeH", wakeHour);
  prefs.putInt("wakeM", wakeMin);
  prefs.putBool("cfg", wifiConfigured);
  prefs.end();
  return true;
}

bool verifyConfig() {
  Preferences chk;
  if (!chk.begin("nas", true)) return false;
  bool ok = chk.getString("ssid", "") == String(wifiSsid) &&
            chk.getString("pass", "") == String(wifiPass) &&
            chk.getString("espip", "") == String(espIp);
  chk.end();
  return ok;
}

// ---------------- interrogation du PC ----------------

void registerWithPc() {
  // annonce notre adresse au serveur : il met à jour tout seul l'URL de
  // l'ESP32 dans ses réglages (utile en DHCP où l'IP peut changer)
  HTTPClient http;
  String url = String(pcUrl) + "/esp32/register";
  http.setConnectTimeout(1500);
  http.setTimeout(2500);
  http.begin(url);
  http.addHeader("X-ESP-Token", pcToken);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST("{\"ip\":\"" + WiFi.localIP().toString() + "\"}");
  http.end();
  if (code == 200) {
    lastRegisteredIP = WiFi.localIP().toString();
    Serial.printf("[register] adresse %s annoncée au serveur\n", lastRegisteredIP.c_str());
  }
}

// Teste une simple connexion TCP vers host:port du serveur (sans HTTP).
// Le noyau Linux accepte la connexion meme si l'application serveur est
// figee : si ce test reussit, le PC est NECESSAIREMENT allume. Utilise par
// la veille anti-crash pour ne JAMAIS appuyer sur le bouton d'un PC en
// marche (sur ce cablage, l'appui eteint le PC).
bool pcTcpReachable() {
  // extrait host et port de pcUrl (ex: "http://192.168.1.50:8000")
  String url = String(pcUrl);
  int p = url.indexOf("://");
  if (p < 0) return false;
  String rest = url.substring(p + 3);
  int slash = rest.indexOf('/');
  if (slash >= 0) rest = rest.substring(0, slash);
  String host = rest;
  uint16_t port = 8000;
  int colon = rest.lastIndexOf(':');
  if (colon >= 0) {
    host = rest.substring(0, colon);
    port = (uint16_t)rest.substring(colon + 1).toInt();
    if (port == 0) port = 8000;
  }
  WiFiClient cl;
  bool ok = cl.connect(host.c_str(), port);
  cl.stop();
  return ok;
}

bool checkPc() {
  HTTPClient http;
  String url = String(pcUrl) + "/esp32/ping";
  http.setConnectTimeout(1500);
  http.setTimeout(2500);
  http.begin(url);
  http.addHeader("X-ESP-Token", pcToken);
  bool up = false;
  int code = http.GET();
  lastPcHttp = code;
  pcPoweroff = false;   // fraîcheur : l'annonce ne vaut que pour CE ping
  if (code == 200) {
    String body = http.getString();
    up = body.indexOf("\"ok\":true") >= 0 || body.indexOf("\"ok\": true") >= 0;
    if (up) {
      int i = body.indexOf("\"tasks_running\":");
      if (i > 0) pcTasksRunning = body.substring(i + 16).toInt();
      i = body.indexOf("\"tasks_waiting\":");
      if (i > 0) pcTasksWaiting = body.substring(i + 16).toInt();
      // veille anti-crash : extinction volontaire annoncée + fenêtre de travail
      if (body.indexOf("\"poweroff\":true") >= 0) {
        voluntaryUntil = millis() + 600000UL;
        pcPoweroff = true;   // le serveur va s'éteindre (ou redémarrer)
      }
      i = body.indexOf("\"win_start\":");
      if (i > 0) winStart = body.substring(i + 12).toInt();
      i = body.indexOf("\"win_end\":");
      if (i > 0) winEnd = body.substring(i + 10).toInt();
    }
  }
  http.end();
  if (!up) Serial.printf("[pc] ping echoue : HTTP %d (403 = jeton refuse)\n", code);
  return up;
}

void askPcShutdown(bool force) {
  HTTPClient http;
  String url = String(pcUrl) + "/esp32/shutdown" + (force ? "?force=1" : "");
  http.setConnectTimeout(1500);
  http.setTimeout(2500);
  http.begin(url);
  http.addHeader("X-ESP-Token", pcToken);
  http.POST("");
  http.end();
}

// ---------------- découverte du serveur NAS (mDNS) ----------------

// Le PC annonce un service mDNS « _nas-server._tcp » (fichier avahi statique
// posé par l'installateur). L'ESP32 n'a donc BESOIN de connaître l'adresse
// du PC ni à la compilation ni au provisionnement : il la découvre lui-même.
bool discoverPcViaMdns() {
  Serial.println("[mdns] recherche du serveur NAS sur le réseau (_nas-server._tcp)...");
  int n = MDNS.queryService("nas-server", "tcp");
  for (int i = 0; i < n; i++) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
    IPAddress ip = MDNS.address(i);   // core 3.x : IP() renommee address()
#else
    IPAddress ip = MDNS.IP(i);        // core 2.x
#endif
    int port = MDNS.port(i);
    if (ip == IPAddress(0, 0, 0, 0) || !port) continue;
    String url = "http://" + ip.toString() + ":" + String(port);
    if (url != String(pcUrl)) {
      strlcpy(pcUrl, url.c_str(), sizeof(pcUrl));
      if (!saveConfig()) Serial.println("[mdns] ERREUR : écriture NVS impossible");
      lastRegisteredIP = "";   // force une re-annonce au nouveau serveur
      Serial.printf("[mdns] serveur NAS trouvé : %s (enregistré)\n", pcUrl);
    } else {
      Serial.printf("[mdns] serveur NAS trouvé : %s (déjà connu)\n", pcUrl);
    }
    return true;
  }
  Serial.println("[mdns] aucun serveur NAS annoncé sur le réseau (la tour doit avoir "
                 "avahi + /etc/avahi/services/nas-server.service)");
  return false;
}

// ---------------- séquence de démarrage ----------------

int expectedBootSec() {
  // sans historique : ancien comportement (10 min) + 1 min de marge ;
  // sinon : moyenne des 3 derniers démarrages + 1 min, bornée 3-30 min
  if (bootSampleCount <= 0) return BOOT_WAIT_1_MIN * 60 + 60;
  long sum = 0;
  for (int i = 0; i < bootSampleCount && i < 3; i++) sum += bootSamples[i];
  int avg = (int)(sum / (bootSampleCount < 3 ? bootSampleCount : 3));
  int v = avg + 60;
  if (v < 180) v = 180;
  if (v > 1800) v = 1800;
  return v;
}

void recordBootSample(int secs) {
  if (secs < 15 || secs > 3600) return;   // mesure aberrante : ignorée
  for (int i = 2; i > 0; i--) bootSamples[i] = bootSamples[i - 1];
  bootSamples[0] = secs;
  if (bootSampleCount < 3) bootSampleCount++;
  if (prefs.begin("nas", false)) {
    for (int i = 0; i < 3; i++) {
      char k[8];
      snprintf(k, sizeof(k), "bt%d", i);
      prefs.putInt(k, bootSamples[i]);
    }
    prefs.putUChar("btN", (uint8_t)bootSampleCount);
    prefs.end();
  }
  Serial.printf("[boot] temps demarrage retenu : %d s -> attente %d s (moyenne + 60 s)\n",
                secs, expectedBootSec());
}

void startBootSequence() {
  if (bootPhase != BOOT_NONE) return;
  Serial.println("[boot] appui bouton (impulsion)");
  pressPower(PRESS_MS);
  bootStartMs = millis();
  bootTotalSec = expectedBootSec();
  bootPhase = BOOT_WAIT1;
  bootDeadline = bootStartMs + (uint32_t)bootTotalSec * 1000UL;
  pcState = PC_BOOTING;
}

void tickBootSequence(bool pcUp) {
  if (bootPhase == BOOT_NONE) return;
  if (pcUp) {
    int secs = (int)((millis() - bootStartMs) / 1000UL);
    Serial.println("[boot] PC allume");
    recordBootSample(secs);
    bootPhase = BOOT_NONE;
    pcState = PC_ON;
    return;
  }
  if (millis() < bootDeadline) return;

  if (bootPhase == BOOT_WAIT1) {
    Serial.printf("[boot] essai 1/2 echec apres %d s -> 2e impulsion\n", bootTotalSec);
    pressPower(PRESS_MS);
    bootPhase = BOOT_WAIT2;
    bootStartMs = millis();          // le chrono affiché repart pour l'essai 2
    bootTotalSec = expectedBootSec();
    bootDeadline = bootStartMs + (uint32_t)bootTotalSec * 1000UL;
  } else if (bootPhase == BOOT_WAIT2) {
    Serial.println("[boot] echec essai 2/2 -> arret force 6 s");
    pressPower(HOLD_MS);
    bootPhase = BOOT_NONE;
    pcState = PC_ERROR;
  }
}

// ---------------- veille anti-crash ----------------

bool inWorkWindow() {
  time_t t = time(nullptr);
  struct tm lt;
  localtime_r(&t, &lt);
  float h = lt.tm_hour + lt.tm_min / 60.0f;
  return (float)winStart <= h && h < (float)winEnd;
}

void tickWatchdog(bool up, uint32_t now) {
  if (up) {
    if (wdDownSince || wdTries)
      Serial.printf("[watchdog] PC de retour (apres %d tentative(s)) : remise a zero\n", wdTries);
    wdDownSince = 0; wdTries = 0; wdVoluntary = false; wdBlocked = false;
    return;
  }
  if (bootPhase != BOOT_NONE) return;   // démarrage déjà en cours
  if (maintenance || updating || bootDelayArmed) return;
  if (wdVoluntary) return;              // arrêt demandé par le serveur : jamais
  if (!inWorkWindow()) { wdBlocked = false; return; }   // hors 7h-18h : on ne fait rien
  if (wdDownSince == 0) { wdDownSince = now; return; }  // on note la chute
  // on attend 4 min après la chute (le cool-down de 60 s couvre l'extinction
  // en cours ; les 4 min couvrent aussi l'auto-redémarrage du serveur après
  // un figeage : selfcheck + cron ~2 min, annoncé en plus par /api/restarting),
  // puis 3 min entre chaque tentative (boot + échec constaté)
  uint32_t wait = (wdTries == 0) ? 240000UL : 180000UL;
  if (now - wdDownSince < wait) return;
  if (wdTries >= 3) {
    wdBlocked = true;
    Serial.println("[watchdog] 3 tentatives echouees : abandon pour cet incident");
    return;
  }
  // GARDE-FOU DECISIF : avant d'appuyer, on teste une simple connexion TCP
  // vers le port du serveur. Si elle aboutit, le PC est ENCORE ALLUME (le
  // noyau Linux repond meme si l'application est figee) — or sur ce cablage,
  // un appui pendant que le PC tourne l'ETEINT. On n'appuie donc JAMAIS
  // dans ce cas : le serveur se relance tout seul (selfcheck + cron).
  if (pcTcpReachable()) {
    static uint32_t lastTcpNote = 0;
    if (now - lastTcpNote > 30000UL) {
      lastTcpNote = now;
      Serial.println("[watchdog] le port du serveur repond encore : PC ALLUME, pas d'appui (serveur fige, auto-redemarrage en cours)");
    }
    return;
  }
  wdTries++;
  wdDownSince = now;
  Serial.printf("[watchdog] extinction non voulue pendant la fenetre %dh-%dh : rallumage (essai %d/3)\n",
                winStart, winEnd, wdTries);
  startBootSequence();
}

// ---------------- réveil programmé ----------------

void tickWakeSchedule() {
  // maintenance/mise a jour : AUCUN allumage automatique (l'admin garde la main)
  if (maintenance || updating || bootDelayArmed) return;
  if (!wakeEnabled || millis() - lastWakeCheck < 30000UL) return;
  lastWakeCheck = millis();
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  if (lt.tm_hour == wakeHour && lt.tm_min == wakeMin && lt.tm_mday != lastTriggerDay) {
    bool pcUp = checkPc();
    if (!pcUp && bootPhase == BOOT_NONE) {
      Serial.println("[wake] heure de reveil -> demarrage du PC");
      lastTriggerDay = lt.tm_mday;
      startBootSequence();
    } else if (pcUp) {
      lastTriggerDay = lt.tm_mday;
    }
  }
}

// ---------------- portail de configuration (AP) ----------------

void doScan() {
  cachedCount = 0;
  Serial.println("[scan] recherche des réseaux WiFi (2,4 GHz)...");
  int n = WiFi.scanNetworks();
  for (int i = 0; i < n && cachedCount < PORTAL_SCAN_MAX; i++) {
    String s = WiFi.SSID(i);
    if (!s.length()) continue;   // réseau masqué : non sélectionnable
    const char* sec = "?";
    switch (WiFi.encryptionType(i)) {
      case WIFI_AUTH_OPEN: sec = "ouvert"; break;
      case WIFI_AUTH_WEP: sec = "WEP (non supporté)"; break;
      case WIFI_AUTH_WPA_PSK: sec = "WPA"; break;
      case WIFI_AUTH_WPA2_PSK: sec = "WPA2"; break;
      case WIFI_AUTH_WPA_WPA2_PSK: sec = "WPA/WPA2"; break;
      case WIFI_AUTH_WPA2_ENTERPRISE: sec = "WPA2-entreprise"; break;
      case WIFI_AUTH_WPA3_PSK: sec = "WPA3 seul"; break;
      case WIFI_AUTH_WPA2_WPA3_PSK: sec = "WPA2/WPA3"; break;
      default: break;
    }
    Serial.printf("[scan] %2d) '%s' canal=%d %s rssi=%d\n", cachedCount + 1,
                  s.c_str(), WiFi.channel(i), sec, WiFi.RSSI(i));
    cachedNetworks[cachedCount++] = s;
  }
  WiFi.scanDelete();
  Serial.printf("[scan] %d réseau(x) nommé(s) trouvé(s)\n", cachedCount);
}

bool ssidInCache(const char* ssid) {
  for (int i = 0; i < cachedCount; i++) {
    if (cachedNetworks[i] == ssid) return true;
  }
  return false;
}

const char PORTAL_HTML[] PROGMEM = R"rawliteral(<!DOCTYPE html><html lang="fr"><head>
<meta charset="utf-8"><title>NAS-Power — Configuration</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font-family:sans-serif;background:#12141a;color:#eee;padding:20px}
input{width:100%;padding:8px;margin:4px 0 12px}button{padding:10px 20px}</style></head><body>
<h1>NAS-Power : configuration</h1>
<p id="note" style="color:#ffb020">%NOTE%</p>
<form method="POST" action="/save">
<label>SSID WiFi<input name="ssid" list="nets" value="%SSID%"></label>
<datalist id="nets"></datalist>
<label>Mot de passe WiFi<input name="pass" type="password" value="%PASS%"></label>
<label>IP statique (laisser vide = automatique, recommandé)<input name="espip" value="%ESPIP%" placeholder="automatique"></label>
<label>Passerelle (la box) — seulement si IP statique<input name="espgw" value="%ESPGW%" placeholder="automatique"></label>
<label>Masque — seulement si IP statique<input name="espsn" value="%ESPSN%" placeholder="automatique"></label>
<label>Mot de passe admin (identique au NAS)<input name="apass" value="%APASS%"></label>
<button>Enregistrer et redémarrer</button>
<p style="color:#9aa2b5;font-size:13px">L'URL du NAS et le jeton sont envoyés automatiquement par le PC au démarrage : inutile de les saisir.</p></form>
<script>fetch("/scan").then(r=>r.json()).then(l=>{document.getElementById("nets").innerHTML=l.map(s=>'<option value="'+s+'">').join("")});</script></body></html>)rawliteral";

void handleSave() {
  String ssid = server.arg("ssid");
  ssid.trim();
  String pass = server.arg("pass");
  String ip = server.arg("espip");
  String gw = server.arg("espgw");
  String sn = server.arg("espsn");
  ip.trim(); gw.trim(); sn.trim();
  server.sendHeader("Cache-Control", "no-store");
  if (!ssid.length()) {
    Serial.println("[save] REFUS : SSID vide (formulaire reçu sans nom de réseau)");
    server.send(400, "text/html",
      "<html><body><p style='color:#ff5d5d'>ERREUR : le nom du réseau (SSID) est vide. "
      "Rien n'a été enregistré. Retournez au portail et choisissez votre réseau dans "
      "la liste.</p><p><a href='/'>Retour</a></p></body></html>");
    return;
  }
  if (ip.length() && !(gw.length() && sn.length())) {
    Serial.println("[save] REFUS : IP statique sans passerelle/masque");
    server.send(400, "text/html",
      "<html><body><p style='color:#ff5d5d'>ERREUR : IP statique demandée mais la "
      "passerelle ou le masque manque. Rien n'a été enregistré. Remplissez les trois "
      "champs, ou laissez-les tous vides (automatique, recommandé).</p>"
      "<p><a href='/'>Retour</a></p></body></html>");
    return;
  }
  strlcpy(wifiSsid, ssid.c_str(), sizeof(wifiSsid));
  strlcpy(wifiPass, pass.c_str(), sizeof(wifiPass));
  strlcpy(espIp, ip.c_str(), sizeof(espIp));
  strlcpy(espGw, gw.c_str(), sizeof(espGw));
  strlcpy(espSn, sn.c_str(), sizeof(espSn));
  strlcpy(adminPass, server.arg("apass").c_str(), sizeof(adminPass));
  wifiConfigured = true;
  bool saved = saveConfig() && verifyConfig();
  Serial.printf("[save] ssid='%s' pass=%d caractères espip='%s' -> écriture NVS %s\n",
                wifiSsid, (int)strlen(wifiPass), espIp, saved ? "OK (vérifiée)" : "ÉCHOUÉE");
  if (!saved) {
    server.send(500, "text/html",
      "<html><body><p style='color:#ff5d5d'>ERREUR : l'écriture en mémoire a échoué. "
      "La configuration n'est PAS enregistrée. Réessayez ; si cela persiste, "
      "reflasher avec « pio run -t erase » puis « pio run -t upload ».</p>"
      "<p><a href='/'>Retour</a></p></body></html>");
    return;
  }
  server.send(200, "text/html",
    "<html><body><p style='color:#3ecf7a'><b>Enregistré et vérifié</b> (SSID « " +
    String(wifiSsid) + " »).</p>"
    "<p>Le réseau « NAS-Power » va s'éteindre dans quelques secondes : c'est "
    "<b>normal</b>, l'ESP32 rejoint votre box.</p>"
    "<p>Ensuite, reconnectez votre téléphone au WiFi de la box et retrouvez "
    "l'ESP32 sur <b>http://nas-power.local</b>. Si le portail « NAS-Power » "
    "réapparaît dans ~30 s, c'est que la connexion a échoué : rouvrez la page, "
    "elle affichera pourquoi (mot de passe erroné, réseau 5 GHz, etc.).</p>"
    "</body></html>");
  delay(1500);
  ESP.restart();
}

void startPortal() {
  // scanner AVANT de passer en mode AP : en WIFI_AP, un scan déconnecte les
  // clients (c'était la cause du formulaire jamais envoyé) ; ici on est
  // encore en STA (ou au premier boot), donc sans risque
  if (!cachedCount) doScan();
  // couper proprement la tentative STA : un scan/connect en cours empêche
  // les beacons de l'AP d'être émis (le SSID n'apparaît jamais sinon)
  WiFi.disconnect(true, true);
  delay(200);
  WiFi.mode(WIFI_AP);
  delay(200);
  if (!WiFi.softAP("NAS-Power", "config1234")) {
    Serial.println("[portal] ERREUR : softAP a échoué !");
  }
  Serial.print("[portal] AP « NAS-Power » actif (mot de passe config1234), ouvrez http://");
  Serial.println(WiFi.softAPIP());
  if (MDNS.begin("nas-power")) {
    MDNS.addService("http", "tcp", 80);
  }
  portalMode = true;
  server.on("/", []() {
    String html = PORTAL_HTML;
    html.replace("%NOTE%", portalNote.length() ? portalNote : "Configurez le WiFi de l'ESP32.");
    html.replace("%SSID%", wifiSsid);
    html.replace("%PASS%", wifiPass);
    html.replace("%ESPIP%", espIp);
    html.replace("%ESPGW%", espGw);
    html.replace("%ESPSN%", espSn);
    html.replace("%APASS%", adminPass);
    server.sendHeader("Cache-Control", "no-store");
    server.send(200, "text/html", html);
  });
  server.on("/scan", HTTP_GET, []() {
    // servi depuis le cache rempli au démarrage du portail : réponse
    // instantanée, aucun balayage radio qui ferait tomber la connexion
    String json = "[";
    for (int i = 0; i < cachedCount; i++) {
      if (i) json += ",";
      String s = cachedNetworks[i];
      s.replace("\\", "'");
      s.replace("\"", "'");
      json += "\"" + s + "\"";
    }
    json += "]";
    server.sendHeader("Cache-Control", "no-store");
    server.send(200, "application/json", json);
  });
  server.on("/save", HTTP_POST, handleSave);
  server.on("/favicon.ico", HTTP_GET, []() { server.send(204, "text/plain", ""); });
  server.begin();
}

// ---------------- interface web principale ----------------

const char INDEX_HTML[] PROGMEM = R"rawliteral(<!DOCTYPE html><html lang="fr"><head>
<meta charset="utf-8"><title>NAS-Power</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;background:#12141a;color:#eee;margin:0;padding:16px;max-width:520px;margin:auto}
.card{background:#1b1e27;border:1px solid #333848;border-radius:12px;padding:18px;margin-bottom:14px}
#state{font-size:22px;font-weight:700;margin:6px 0}
button{background:#232735;color:#eee;border:1px solid #4f8cff;border-radius:8px;padding:10px 16px;font-size:15px;cursor:pointer;margin:4px 4px 4px 0;width:100%}
button.danger{border-color:#ff5d5d;color:#ff5d5d}
button:disabled{opacity:.45;cursor:not-allowed;border-color:#9aa2b5}
.muted{color:#9aa2b5;font-size:13px}
#msg{margin-top:8px;min-height:20px}
input{width:100%;padding:8px;margin:4px 0}
.hidden{display:none}
a{color:#4f8cff}
.spin{display:inline-block;width:16px;height:16px;border:3px solid #ffb020;border-top-color:transparent;border-radius:50%;animation:sp 1s linear infinite;vertical-align:-3px;margin-right:6px}
@keyframes sp{to{transform:rotate(360deg)}}
</style></head><body>
<h1>🖥️ NAS-Power</h1>
<div class="card">
  <div id="state">⏳ vérification…</div>
  <div class="muted" id="tasks"></div>
  <button id="btnGo" class="hidden" onclick="location.href='%PCURL%'">➡️ Ouvrir le NAS</button>
  <button id="btnBoot" class="hidden" onclick="boot()">⚡ Allumer le PC (~1 min)</button>
  <button id="btnCancel" class="hidden" onclick="location.reload()">🔄 Actualiser</button>
  <div id="msg" class="muted"></div>
</div>
<div class="card">
  <div class="muted">Dépannage</div>
  <input id="pwd" type="password" placeholder="mot de passe admin ESP32">
  <button class="danger" onclick="forceOff()">🔨 Arrêt forcé (PC bloqué, 6 s)</button>
  <div class="muted">Réveil programmé : <span id="wake"></span></div>
</div>
<script>
let st="unknown", timer=null, waitStart=0, redirected=false;
const PCURL="%PCURL%";
async function poll(){
  const r=await fetch("/api/status"); const d=await r.json(); st=d.pc;
  const s=document.getElementById("state");
  // extinction annoncée par le serveur : JAMAIS de redirection vers le PC —
  // il répond encore quelques secondes pendant qu'il s'éteint, renvoyer les
  // gens vers lui faisait une boucle (PC « s'éteint » -> ESP32 -> PC -> …)
  if(d.poweroff) st="shutting";
  // PC déjà allumé : redirection immédiate vers le NAS, sans question
  // (#stay dans l'URL pour garder la page de contrôle ouverte)
  if(st=="on" && !redirected && location.hash!=="#stay" && PCURL && !PCURL.startsWith("http://192.168.1.60")){
    redirected=true; location.replace(PCURL); return;
  }
  const boot=document.getElementById("btnBoot"), go=document.getElementById("btnGo"),
        ca=document.getElementById("btnCancel");
  boot.classList.add("hidden"); go.classList.add("hidden");
  ca.classList.add("hidden");
  boot.disabled=false; boot.textContent="⚡ Allumer le PC (~1 min)";
  document.getElementById("wake").textContent = d.wake_enabled ? ("tous les jours à "+d.wake_hour+"h"+String(d.wake_min).padStart(2,"0")) : "désactivé";
  if(st=="shutting"){
    s.textContent="🔵 Le PC s'éteint… veuillez patienter"; s.style.color="#ffb020";
    document.getElementById("tasks").textContent="Le NAS est en train de s'éteindre ou de redémarrer. Cette page se met à jour toute seule : le bouton réapparaîtra dès que le PC sera éteint.";
    if(!timer) timer=setInterval(poll,2000); }
  else if(st=="on"){ s.textContent="🟢 Le PC est allumé"; s.style.color="#3ecf7a";
    go.classList.remove("hidden");
    document.getElementById("tasks").textContent = d.tasks_running+" tâche(s) en cours, "+d.tasks_waiting+" en attente";
    if(timer){clearInterval(timer); timer=null;} }
  else if(st=="booting"){
    const f=t=>String(Math.floor(t/60)).padStart(2,"0")+":"+String(Math.floor(t%60)).padStart(2,"0");
    const tot=d.boot_total||0, el=Math.min(d.boot_s||0,tot), tr=d.boot_try||1;
    s.innerHTML='<span class="spin"></span> Démarrage en cours… <b>'+f(el)+' / '+f(tot)+'</b>';
    s.style.color="#ffb020";
    ca.classList.remove("hidden");
    document.getElementById("tasks").textContent = tr>=2 ?
      "⚠️ Échec, essai 1/2 — nouvel appui effectué, nouvelle attente en cours" :
      "Le chrono s'ajuste tout seul : l'ESP32 apprend la durée réelle de démarrage";
    if(!timer) timer=setInterval(poll,3000); }
  else if(st=="error"){ s.textContent="🔴 Échec du démarrage"; s.style.color="#ff5d5d";
    document.getElementById("msg").textContent="Le PC n'a pas répondu. Il a été forcé à l'extinction. Vous pouvez réessayer.";
    boot.classList.remove("hidden"); if(timer){clearInterval(timer); timer=null;} }
  else if(d.updating){
    // mise à jour logicielle : bouton grisé, message dédié
    s.textContent="⏳ Mise à jour du NAS en cours — veuillez patienter"; s.style.color="#ffb020";
    boot.disabled=true; boot.textContent="⏳ Mise à jour en cours — veuillez patienter";
    boot.classList.remove("hidden");
    document.getElementById("tasks").textContent="Le serveur installe une nouvelle version. Cette page redeviendra normale dans quelques minutes.";
    if(timer){clearInterval(timer); timer=null;} }
  else if(d.maintenance){
    // maintenance (test complet, mise à jour ou admin) : bouton grisé
    s.textContent="🛠️ Maintenance en cours — réessayez plus tard"; s.style.color="#ffb020";
    boot.disabled=true; boot.textContent="🛠️ Maintenance en cours — réessayez plus tard";
    boot.classList.remove("hidden");
    document.getElementById("tasks").textContent="Le NAS est en maintenance (test, mise à jour ou opération admin).";
    if(timer){clearInterval(timer); timer=null;} }
  else if(d.cooldown_s > 0){
    // extinction toute récente : on laisse le PC finir de s'éteindre
    s.textContent="🔵 Le PC s'éteint… veuillez patienter"; s.style.color="#ffb020";
    boot.disabled=true; boot.textContent="⏳ Extinction en cours — réessayez dans "+d.cooldown_s+" s";
    boot.classList.remove("hidden");
    document.getElementById("tasks").textContent="Le PC vient de s'éteindre : on attend qu'il soit complètement arrêté (1 min max) avant de permettre un nouvel allumage.";
    if(timer){clearInterval(timer); timer=null;} }
  else { s.textContent="⚫ Le PC est éteint"; s.style.color="#9aa2b5";
    boot.disabled=false; boot.textContent="⚡ Allumer le PC (~1 min)";
    boot.classList.remove("hidden");
    document.getElementById("tasks").textContent = d.pc_http==403 ?
      "⚠️ Le PC répond mais refuse le jeton : cliquez « Synchroniser l'ESP32 » dans l'admin du NAS." : "";
    if(timer){clearInterval(timer); timer=null;} }
}
async function boot(){
  document.getElementById("msg").textContent="Appui sur le bouton… le PC démarre.";
  await fetch("/api/boot",{method:"POST"}); poll(); if(!timer) timer=setInterval(poll,3000);
}
async function forceOff(){
  const p=document.getElementById("pwd").value;
  if(!confirm("Forcer l'extinction ? (uniquement si le PC est bloqué)")) return;
  const r=await fetch("/api/force_off",{method:"POST",headers:{"X-Admin-Pass":p}});
  document.getElementById("msg").textContent = r.ok ? "Arrêt forcé envoyé." : "Mot de passe refusé.";
}
poll(); setInterval(poll,5000);
</script></body></html>)rawliteral";

bool checkAdminPass() {
  String p = server.header("X-Admin-Pass");
  if (p.length() && p == adminPass) return true;
  if (server.arg("pass") == adminPass) return true;
  return pcToken[0] != '\0' && server.header("X-ESP-Token") == pcToken;
}

bool checkEspToken() {
  return server.header("X-ESP-Token") == pcToken;
}

String jsonStr(const String& body, const char* key) {
  int i = body.indexOf(String("\"") + key + "\"");
  if (i < 0) return "";
  i = body.indexOf(':', i);
  if (i < 0) return "";
  i++;
  while (i < (int)body.length() && body[i] == ' ') i++;
  if (i >= (int)body.length() || body[i] != '"') return "";
  i++;
  String out;
  while (i < (int)body.length() && body[i] != '"') {
    if (body[i] == '\\' && i + 1 < (int)body.length()) i++;
    out += body[i++];
  }
  return out;
}

String jsonArg(const String& body, const char* key) {
  int i = body.indexOf(String("\"") + key + "\"");
  if (i < 0) return "";
  i = body.indexOf(':', i);
  if (i < 0) return "";
  i++;
  while (i < (int)body.length() && (body[i] == ' ' || body[i] == '\t')) i++;
  int j = i;
  while (j < (int)body.length() && (isDigit(body[j]) || body[j] == '-')) j++;
  if (j > i) return body.substring(i, j);
  if (body.startsWith("true", i)) return "true";
  if (body.startsWith("false", i)) return "false";
  return "";
}

void handleStatus() {
  int bootS = (bootPhase == BOOT_NONE) ? 0 : (int)((millis() - bootStartMs) / 1000UL);
  if (bootS < 0) bootS = 0;
  if (bootS > bootTotalSec) bootS = bootTotalSec;
  uint32_t coolS = (millis() < downCooldownUntil) ? (downCooldownUntil - millis()) / 1000UL : 0;
  if (coolS > 60) coolS = 60;
  String json = String("{\"pc\":\"") +
                (pcState == PC_ON ? "on" : pcState == PC_BOOTING ? "booting" :
                 pcState == PC_ERROR ? "error" : "off") + "\"," +
                "\"tasks_running\":" + pcTasksRunning + "," +
                "\"tasks_waiting\":" + pcTasksWaiting + "," +
                "\"pc_http\":" + lastPcHttp + "," +
                "\"boot_s\":" + bootS + "," +
                "\"boot_total\":" + (bootPhase == BOOT_NONE ? 0 : bootTotalSec) + "," +
                "\"boot_try\":" + (bootPhase == BOOT_WAIT2 ? 2 : 1) + "," +
                "\"wake_enabled\":" + (wakeEnabled ? "true" : "false") + "," +
                "\"maintenance\":" + (maintenance ? "true" : "false") + "," +
                "\"updating\":" + (updating ? "true" : "false") + "," +
                "\"poweroff\":" + (pcPoweroff ? "true" : "false") + "," +
                "\"cooldown_s\":" + (int)coolS + "," +
                "\"wake_hour\":" + wakeHour + ",\"wake_min\":" + wakeMin + "}";
  server.send(200, "application/json", json);
}

void registerRoutes() {
  server.on("/", HTTP_GET, []() {
    String html = INDEX_HTML;
    html.replace("%PCURL%", pcUrl);
    server.send(200, "text/html", html);
  });
  server.on("/favicon.ico", HTTP_GET, []() { server.send(204, "text/plain", ""); });
  server.on("/api/status", HTTP_GET, handleStatus);
  server.on("/api/boot", HTTP_POST, []() {
    if (maintenance || updating) {
      server.send(503, "application/json",
                  String("{\"ok\":false,\"error\":\"") +
                  (updating ? "updating" : "maintenance") + "\"}");
      return;
    }
    if (pcPoweroff) {
      // extinction annoncée par le serveur : appuyer maintenant (PC encore
      // alimenté) ÉTEINDRAIT le PC — refus
      server.send(503, "application/json", "{\"ok\":false,\"error\":\"poweroff\"}");
      return;
    }
    if (millis() < downCooldownUntil) {
      // extinction toute récente : le PC finit peut-être de s'éteindre
      server.send(503, "application/json", "{\"ok\":false,\"error\":\"cooldown\"}");
      return;
    }
    if (pcState == PC_ON) { server.send(200, "application/json", "{\"ok\":true,\"note\":\"deja allume\"}"); return; }
    bootPhase = BOOT_NONE; pcState = PC_OFF;   // réinitialise une éventuelle erreur
    startBootSequence();
    server.send(200, "application/json", "{\"ok\":true}");
  });
  // Mode maintenance (posé par le NAS avant un test complet, une mise à jour
  // ou depuis l'admin) : la page affiche « Maintenance en cours » et refuse
  // d'allumer le PC — les utilisateurs ne peuvent pas interférer.
  server.on("/api/maintenance", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    String body = server.hasArg("plain") ? server.arg("plain") : String("");
    maintenance = (jsonArg(body, "enabled") == "true");
    Serial.printf("[maintenance] %s\n", maintenance ? "ON" : "OFF");
    server.send(200, "application/json", "{\"ok\":true}");
  });
  // Mise à jour logicielle (posé par le NAS pendant l'installation) : la
  // page affiche « Mise à jour en cours » et refuse d'allumer le PC.
  server.on("/api/update", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    String body = server.hasArg("plain") ? server.arg("plain") : String("");
    updating = (jsonArg(body, "on") == "true");
    // garde-fou : si le serveur plante avant de retirer l'état, il retombe
    // tout seul au bout de 30 min (une installation dure ~2-5 min)
    updatingUntil = updating ? millis() + 30UL * 60UL * 1000UL : 0;
    // persistance : l'état survit au redémarrage de la carte (NVS, epoch
    // Unix, 30 min max). Si l'horloge NTP n'est pas encore à l'heure, on
    // garde la RAM seule (mieux que rien).
    uint32_t tn = (uint32_t)time(nullptr);
    if (prefs.begin("nas", false)) {
      updUntilEpoch = (updating && tn > 1700000000U) ? tn + 30UL * 60UL : 0;
      prefs.putUInt("updUntil", updUntilEpoch);
      prefs.end();
    }
    Serial.printf("[update] %s\n", updating ? "ON" : "OFF");
    server.send(200, "application/json", "{\"ok\":true}");
  });
  server.on("/api/boot_delay", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    String body = server.hasArg("plain") ? server.arg("plain") : String("");
    long delay_s = jsonArg(body, "delay").toInt();
    if (delay_s < 5) delay_s = 5;
    if (delay_s > 3600) delay_s = 3600;
    bootDelayArmed = true;
    bootDelayAt = millis() + (uint32_t)delay_s * 1000UL;
    Serial.printf("[boot] demarrage differe arme : appui dans %ld s (seulement si le PC est eteint)\n", delay_s);
    server.send(200, "application/json", "{\"ok\":true}");
  });
  server.on("/api/shutdown", HTTP_POST, []() {
    askPcShutdown(false);
    server.send(200, "application/json", "{\"ok\":true,\"note\":\"demande envoyee au PC\"}");
  });
  server.on("/api/force_off", HTTP_POST, []() {
    if (!checkAdminPass()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    server.send(200, "application/json", "{\"ok\":true}");
    // extinction VOLONTAIRE (admin, PC bloqué) : sans ça, la veille anti-crash
    // rallumait le PC 90 s après l'arrêt forcé !
    voluntaryUntil = millis() + 600000UL;
    wdVoluntary = true;
    delay(300);
    pressPower(HOLD_MS);
    pcState = PC_OFF;
  });
  // extinction/redémarrage MANUEL du PC (bouton, interface graphique, sudo
  // poweroff/reboot) : annoncé par le hook d'arrêt du serveur (/etc/rc0.d),
  // pendant que le réseau est encore debout. Sans ça, la veille anti-crash
  // considérait chaque extinction manuelle comme un crash et rallumait le PC.
  server.on("/api/manual_off", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    voluntaryUntil = millis() + 600000UL;
    wdVoluntary = true;
    Serial.println("[watchdog] extinction MANUELLE announcee par le PC : pas de rallumage");
    server.send(200, "application/json", "{\"ok\":true}");
  });
  server.on("/api/ping", HTTP_GET, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    server.send(200, "application/json", "{\"ok\":true}");
  });
  // le serveur annonce son PROPRE redemarrage (selfcheck anti-figeage :
  // il se tue et le cron le relance ~2 min). Ce n'est PAS une extinction :
  // la veille anti-crash ne doit pas prendre ce trou pour un crash (sinon
  // elle appuierait sur le bouton... et eteindrait un PC allume).
  server.on("/api/restarting", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    voluntaryUntil = millis() + 300000UL;
    wdVoluntary = true;
    Serial.println("[watchdog] auto-redemarrage du serveur annonce : pas de rallumage pendant 5 min");
    server.send(200, "application/json", "{\"ok\":true}");
  });
  // OTA : la tour envoie le firmware compilé par la CI GitHub (multipart) ;
  // la carte écrit dans le slot inactif, vérifie, puis redémarre toute seule.
  server.on("/api/ota", HTTP_POST,
    []() {
      if (!otaAuthed) { server.send(403, "application/json", "{\"ok\":false}"); return; }
      bool ok = !Update.hasError();
      server.send(ok ? 200 : 500, "application/json",
                  String("{\"ok\":") + (ok ? "true" : "false") + "}");
      if (ok) {
        Serial.println("[ota] firmware valide -> redemarrage");
        delay(400);
        ESP.restart();
      } else {
        Update.printError(Serial);
      }
    },
    []() {
      HTTPUpload& up = server.upload();
      if (up.status == UPLOAD_FILE_START) {
        otaAuthed = checkEspToken() && bootPhase == BOOT_NONE;   // jamais pendant un démarrage
        if (!otaAuthed) { Serial.println("[ota] refus : jeton invalide ou demarrage en cours"); return; }
        Serial.println("[ota] reception du firmware…");
        if (!Update.begin(UPDATE_SIZE_UNKNOWN)) Update.printError(Serial);
      } else if (up.status == UPLOAD_FILE_WRITE) {
        if (otaAuthed && Update.write(up.buf, up.currentSize) != up.currentSize)
          Update.printError(Serial);
      } else if (up.status == UPLOAD_FILE_END) {
        if (otaAuthed && Update.end(true))
          Serial.printf("[ota] firmware recu et verifie : %u octets\n", (unsigned)up.totalSize);
        else if (otaAuthed)
          Update.printError(Serial);
      }
    });
  server.on("/api/wake", HTTP_POST, []() {
    if (!checkEspToken()) { server.send(403, "application/json", "{\"ok\":false}"); return; }
    String body = server.hasArg("plain") ? server.arg("plain") : String("");
    wakeEnabled = jsonArg(body, "enabled") == "true";
    String h = jsonArg(body, "hour"), m = jsonArg(body, "minute");
    if (h.length()) wakeHour = h.toInt();
    if (m.length()) wakeMin = m.toInt();
    if (!saveConfig()) Serial.println("[wake] ERREUR : écriture NVS impossible");
    Serial.printf("[wake] programmation : %s %02d:%02d\n", wakeEnabled ? "ON" : "OFF", wakeHour, wakeMin);
    server.send(200, "application/json", "{\"ok\":true}");
  });
  server.on("/api/provision", HTTP_POST, []() {
    String tok = server.header("X-ESP-Token");
    // accepté avec : le jeton courant, le jeton d'usine (carte neuve), ou le
    // mot de passe admin commun (réappariement si les jetons se désalignent)
    bool auth = (tok == pcToken) || (tok == DEFAULT_PC_TOKEN) || checkAdminPass();
    if (!auth) {
      server.send(403, "application/json", "{\"ok\":false}");
      return;
    }
    String body = server.arg("plain");
    bool changed = false;
    String url = jsonStr(body, "pcurl");
    String newtok = jsonStr(body, "token");
    String apass = jsonStr(body, "adminpass");
    if (url.length()) { strlcpy(pcUrl, url.c_str(), sizeof(pcUrl)); changed = true; }
    if (newtok.length()) { strlcpy(pcToken, newtok.c_str(), sizeof(pcToken)); changed = true; }
    if (apass.length()) { strlcpy(adminPass, apass.c_str(), sizeof(adminPass)); changed = true; }
    if (changed) {
      if (!saveConfig()) Serial.println("[provision] ERREUR : écriture NVS impossible");
      Serial.printf("[provision] config recue du PC : url=%s (jeton et mot de passe admin mis a jour)\n", pcUrl);
    }
    server.send(200, "application/json", "{\"ok\":true}");
  });
  server.onNotFound([]() { server.send(404, "application/json", "{\"ok\":false}"); });
}

// ---------------- setup / loop ----------------

void setup() {
  // relais au repos AVANT TOUT : jamais d'appui parasite, même au démarrage
  pinMode(RELAY_PIN, OUTPUT);
  relayOff();
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);

  loadConfig();

  if (!wifiConfigured || !strlen(wifiSsid)) {
    // jamais configuré : portail immédiat, sans attendre une connexion vouée
    // à l'échec avec les identifiants d'usine
    Serial.println("[wifi] aucun identifiant configuré -> portail de configuration");
    portalNote = "Premier démarrage : choisissez votre réseau WiFi ci-dessous.";
    startPortal();
    return;
  }

  Serial.printf("[wifi] connexion a %s\n", wifiSsid);
  WiFi.mode(WIFI_STA);
  IPAddress ip, gw, sn;
  if (ip.fromString(espIp) && gw.fromString(espGw) && sn.fromString(espSn) &&
      ip != IPAddress(0, 0, 0, 0)) {
    WiFi.config(ip, gw, sn);
    Serial.printf("[wifi] IP statique : %s (passerelle %s)\n", espIp, espGw);
  }
  WiFi.begin(wifiSsid, wifiPass);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) {
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    delay(120);
  }
  digitalWrite(LED_PIN, LOW);

  if (WiFi.status() != WL_CONNECTED) {
    Serial.printf("[wifi] connexion échouée (statut %d) -> diagnostic\n", WiFi.status());
    doScan();   // on est encore en STA : scan sans risque pour personne
    bool seen = ssidInCache(wifiSsid);
    Serial.printf("[wifi] SSID enregistré '%s' %s du scan\n",
                  wifiSsid, seen ? "VISIBLE" : "ABSENT");
    if (seen) {
      portalNote = String("Connexion à « ") + wifiSsid +
                   " » refusée : le réseau est pourtant bien détecté. Le mot de "
                   "passe est donc probablement erroné, ou la box est en "
                   "WPA3 seul / WEP (non supporté). Vérifiez le mot de passe "
                   "ci-dessous, puis enregistrez.";
    } else {
      portalNote = String("Connexion à « ") + wifiSsid +
                   " » échouée et réseau INVISIBLE depuis l'ESP32 : hors de "
                   "portée, ou réseau 5 GHz seul (l'ESP32 ne voit que le "
                   "2,4 GHz). Rapprochez la tour de la box ou activez le "
                   "2,4 GHz, puis enregistrez.";
    }
    Serial.println("[wifi] -> portail");
    startPortal();
    return;   // le portail tourne seul jusqu'à reconfiguration
  }

  Serial.print("[wifi] IP : ");
  Serial.println(WiFi.localIP());
  if (MDNS.begin("nas-power")) {
    MDNS.addService("http", "tcp", 80);
    Serial.println("[mdns] joignable sous http://nas-power.local/");
  }
  configTzTime(TZ_INFO, "pool.ntp.org", "time.nist.gov", "time.google.com");

  registerRoutes();
  static const char* kHeaders[] = {"X-Admin-Pass", "X-ESP-Token"};
  server.collectHeaders(kHeaders, 2);
  server.begin();

  // état initial du PC ; s'il est injoignable, on cherche son adresse
  // par mDNS (le PC n'a pas l'IP d'usine supposée dans config.h)
  pcState = checkPc() ? PC_ON : PC_OFF;
  if (pcState == PC_OFF) {
    lastMdnsTry = millis();
    if (discoverPcViaMdns()) pcState = checkPc() ? PC_ON : PC_OFF;
  }
  registerWithPc();
}

void loop() {
  server.handleClient();
  uint32_t now = millis();

  // garde-fou état « Mise à jour » : retombe tout seul après le délai
  if (updating && updatingUntil && now >= updatingUntil) {
    updating = false;
    updatingUntil = 0;
    if (updUntilEpoch) {
      updUntilEpoch = 0;
      if (prefs.begin("nas", false)) { prefs.putUInt("updUntil", 0); prefs.end(); }
    }
    Serial.println("[update] OFF (timeout garde-fou)");
  }
  // restauration depuis la NVS : la carte a redémarré pendant l'installation,
  // on ré-arme l'état « Mise à jour » (epoch Unix valide et non expiré). Si
  // l'horloge NTP n'est pas encore synchronisée on ne touche à rien : la
  // restauration se fera à un tour suivant de loop().
  uint32_t tnow = (uint32_t)time(nullptr);
  if (!updating && updUntilEpoch) {
    if (tnow > 1700000000U && tnow < updUntilEpoch) {
      updating = true;
      updatingUntil = millis() + 30UL * 60UL * 1000UL;
      Serial.println("[update] ON (restauré depuis la NVS après redémarrage)");
    } else if (tnow > 1700000000U) {
      updUntilEpoch = 0;
      if (prefs.begin("nas", false)) { prefs.putUInt("updUntil", 0); prefs.end(); }
      Serial.println("[update] état NVS expiré, nettoyé");
    }
  }

  if (portalMode) {
    // clignotement lent = mode portail (AP en attente de configuration)
    digitalWrite(LED_PIN, (now / 800) % 2 ? HIGH : LOW);
    return;
  }

  if (WiFi.status() == WL_CONNECTED && now - lastPoll >= PC_POLL_MS) {
    lastPoll = now;
    bool up = checkPc();
    if (!up && pcState != PC_ON && now - lastMdnsTry >= 60000UL) {
      // PC injoignable depuis un moment : peut-être que son IP a changé
      // (DHCP) -> on relance la découverte mDNS toutes les 60 s
      lastMdnsTry = now;
      if (discoverPcViaMdns()) up = checkPc();
    }
    if (!up && pcWasUp && bootPhase == BOOT_NONE) {
      // le PC vient de s'éteindre : cool-down avant un nouvel allumage, et
      // la veille anti-crash note si cet arrêt était volontaire ou non
      downCooldownUntil = millis() + 60000UL;
      wdVoluntary = (millis() < voluntaryUntil);
      Serial.printf("[cooldown] extinction detectee : allumage bloque 60 s (%s)\n",
                    wdVoluntary ? "arret volontaire" : "cause inconnue");
    }
    pcWasUp = up;
    tickWatchdog(up, now);
    if (bootPhase == BOOT_NONE) pcState = up ? PC_ON : PC_OFF;
    tickBootSequence(up);
    if (bootDelayArmed && now >= bootDelayAt) {
      if (!up && bootPhase == BOOT_NONE && pcState != PC_ON) {
        bootDelayArmed = false;
        Serial.println("[boot] demarrage differe : appui relais");
        startBootSequence();
      } else if (now >= bootDelayAt + 120000UL) {
        // le PC est encore allumé 2 min après l'heure prévue : l'extinction
        // a échoué, on n'appuie JAMAIS le bouton sur un PC en marche
        bootDelayArmed = false;
        Serial.println("[boot] demarrage differe annule (PC encore allume)");
      }
    }
    digitalWrite(LED_PIN, up ? HIGH : LOW);
    // l'IP a changé (bail DHCP renouvelé autrement) -> on la re-annonce
    if (String(pcUrl) != DEFAULT_PC_URL && lastRegisteredIP != WiFi.localIP().toString()) {
      registerWithPc();
    }
  }
  tickWakeSchedule();
}
